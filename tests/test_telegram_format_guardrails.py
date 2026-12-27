"""Permanent CI guardrail (Round 12): owner Telegram replies never start with
"Andrea:". See GUARDRAILS.md GR-010.
"""

from __future__ import annotations

import unittest

from services.andrea_sync.telegram_format import (
    format_ack_message,
    format_alexa_session_summary,
    format_continuation_notice,
    format_direct_message,
    format_final_message,
    format_late_chunk_notice,
    format_progress_message,
    format_running_message,
)


class TestOwnerTelegramReplyHasNoAndreaPrefix(unittest.TestCase):
    def test_none_of_the_owner_facing_formatters_prefix_andrea(self) -> None:
        samples = [
            format_direct_message("Hi! I'm doing well and ready to help."),
            format_ack_message("tsk_demo"),
            format_ack_message("tsk_demo", worker_label="OpenClaw"),
            format_continuation_notice("tsk_demo"),
            format_late_chunk_notice("tsk_demo"),
            format_progress_message("tsk_demo", progress_text="Working on it."),
            format_running_message("tsk_demo"),
            format_final_message("tsk_demo", status="completed", summary="Done."),
            format_alexa_session_summary("tsk_demo", status="completed", request_text="What's the weather?"),
        ]
        for text in samples:
            self.assertFalse(text.startswith("Andrea:"), text)
            self.assertNotIn("\nAndrea:", text)

    def test_direct_reply_keeps_answer_without_routing_notices(self) -> None:
        answer = "An algorithm is a list of steps."
        notices = (
            "⚠️ Model fallback: fixture/other\n"
            "Quota gate closed: Model quota evidence is missing. No paid route was contacted."
        )
        self.assertEqual(format_direct_message(f"{notices}\n{answer}"), answer)
        self.assertEqual(format_direct_message(f"Andrea: {notices}\n{answer}"), answer)
        self.assertEqual(format_direct_message(notices), "I couldn’t answer that right now. Please try again later.")
        ordinary = "A fallback plan gives you another option."
        self.assertEqual(format_direct_message(ordinary), ordinary)

    def test_cleared_fallback_notice_does_not_lead_the_answer(self) -> None:
        notice = "↪️ Model Fallback cleared: fixture/primary (was fixture/backup)"
        raw = notice + "\nIt moves heat."
        self.assertEqual(format_direct_message(raw), "It moves heat.")
        self.assertEqual(
            format_final_message("tsk_demo", status="completed", summary=raw, visibility_mode="summary"),
            "It moves heat.",
        )

    def test_notices_removed_before_sync_collapses_the_answer(self) -> None:
        from services.andrea_sync.andrea_router import _finalize_direct_surface_reply

        answer = "An algorithm is a list of steps."
        raw = f"Model fallback: fixture/other\n{answer}\nNo paid route was contacted."
        clean = _finalize_direct_surface_reply(raw, user_seed="define an algorithm")
        self.assertEqual(format_direct_message(clean), answer)

    def test_task_updates_do_not_repeat_gateway_notices(self) -> None:
        raw = "Model fallback: fixture/other\nTwo checks passed."
        progress = format_progress_message("tsk_demo", progress_text=raw)
        final = format_final_message("tsk_demo", status="completed", summary=raw)
        failed = format_final_message("tsk_demo", status="failed", last_error="Model quota evidence is missing.")
        for reply in (progress, final):
            self.assertTrue(reply.startswith("Two checks passed."), reply)
            self.assertLessEqual(len(reply.splitlines()), 3)
            self.assertNotIn("Model fallback", reply)
        self.assertNotIn("quota evidence", failed)
        self.assertEqual(
            format_progress_message("tsk_demo", progress_text="Model fallback: fixture/other"),
            "I don’t have an update yet.",
        )

    def test_owner_status_converts_utc_before_shortening_the_reply(self) -> None:
        raw = "Two checks passed at 2026-12-20T00:00:00Z."
        for reply in (
            format_direct_message("Andrea: " + raw),
            format_progress_message("tsk_demo", progress_text=raw),
            format_final_message("tsk_demo", status="completed", summary=raw),
        ):
            self.assertTrue(reply.startswith("Two checks passed at Dec 19, 2026, 6:00 PM CT."), reply)
        self.assertEqual(
            format_direct_message("Done at 2026-07-04T04:20:00.000+00:00."),
            "Done at Jul 3, 2026, 11:20 PM CT.",
        )
        literal = "Keep `at 2026-12-20T00:00:00Z` and https://example.org/2026-12-20T00:00:00Z."
        self.assertEqual(format_direct_message(literal), literal)

    def test_utc_status_in_prose_and_punctuation(self) -> None:
        import json
        from datetime import datetime, timezone
        from pathlib import Path
        from unittest.mock import patch

        with patch("services.andrea_sync.telegram_format.datetime", wraps=datetime, create=True) as clock:
            clock.now.return_value = datetime(2026, 12, 27, tzinfo=timezone.utc)
            cases = Path(__file__).parent / "first_officer" / "fixtures" / "owner-status-times.json"
            for raw, expected in (
                *json.loads(cases.read_text()),
                ("It finished at 2026-12-27 03:15 UTC.", "It finished at Dec 26, 2026, 9:15 PM CT."),
                ("It finished at 03:15 UTC.", "It finished at 9:15 PM CT."),
                ("Last commit at 2026-12-27T03:15Z!", "Last commit at Dec 26, 2026, 9:15 PM CT!"),
                ("Healthy (2026-07-02T04:05:00Z).", "Healthy (Jul 1, 2026, 11:05 PM CT)."),
                ("At 2026-07-02T04:05:00Z; done.", "At Jul 1, 2026, 11:05 PM CT; done."),
            ):
                with self.subTest(raw=raw):
                    self.assertEqual(format_direct_message(raw), expected)
                    self.assertEqual(
                        format_final_message("demo", status="completed", summary=raw, visibility_mode="summary"),
                        expected,
                    )
                    self.assertEqual(format_direct_message(raw, request_text="Show the time in UTC"), raw)
        literal = "Invalid 2026-02-30 03:15 UTC. Keep `at 03:15 UTC`."
        self.assertEqual(format_direct_message(literal), literal)

    def test_queued_and_running_updates_are_short_and_keep_the_prelude_answer(self) -> None:
        raw = (
            "Andrea: Model fallback: fixture/other\n"
            "One check failed at 2026-12-19T23:00:00Z.\n"
            "Quota gate closed: Model quota evidence is missing."
        )
        for worker in ("Cursor", "OpenClaw"):
            queued = format_ack_message("tsk_demo", worker_label=worker, auto_start=False, prelude_reply_text=raw)
            self.assertTrue(queued.startswith("One check failed at Dec 19, 2026, 5:00 PM CT.\n"), queued)
            self.assertIn("queued and waiting to start", queued)
            self.assertNotIn("I started", queued)
            running = format_running_message("tsk_demo", worker_label=worker)
            self.assertTrue(running.startswith(f"{worker} is actively working"), running)
            for reply in (queued, running):
                self.assertNotRegex(reply.lower(), r"model fallback|quota (gate|evidence)")
                self.assertLessEqual(len(reply.splitlines()), 4, reply)
                self.assertTrue(all(len(line) <= 100 for line in reply.splitlines()), reply)

    def test_final_status_keeps_a_short_failure_after_the_first_sentence(self) -> None:
        raw = (
            "Model fallback: fixture/other\n"
            "Two checks passed. One failed at 2026-12-20T00:00:00Z.\n"
            "#147 still needs review."
        )
        for mode in ("", "summary"):
            reply = format_final_message(
                "tsk_demo", status="completed", summary=raw, visibility_mode=mode,
                provider="fixture", model="other",
            )
            self.assertTrue(reply.startswith("Two checks passed. One failed at Dec 19, 2026, 6:00 PM CT."), reply)
            self.assertIn("#147 still needs review.", reply)
            self.assertEqual(reply.count("Two checks passed."), 1)
            self.assertNotIn("Model fallback", reply)
            if mode == "summary":
                self.assertNotIn("fixture", reply)
                self.assertLessEqual(len(reply.splitlines()), 3, reply)

    def test_failed_status_does_not_promise_a_missing_failure_summary(self) -> None:
        reply = format_final_message(
            "tsk_demo", status="failed", last_error="Quota gate closed: Model quota evidence is missing.",
            visibility_mode="summary",
        )
        self.assertEqual(reply, "I could not complete your request.")

    def test_long_delegated_result_keeps_rollback_and_partial_work(self) -> None:
        summary = "Two checks passed. " + "Routine detail here. " * 15 + "The production migration failed."
        for status, error in (("completed", ""), ("failed", ""), ("failed", "The release was rolled back.")):
            with self.subTest(status=status, error=error):
                reply = format_final_message(
                    "tsk_demo", status=status, summary=summary, last_error=error, visibility_mode="summary",
                )
                self.assertIn("The production migration failed.", reply)
                self.assertEqual(reply.count("Two checks passed."), 1)
                if error:
                    self.assertEqual(reply.count(error), 1)
                self.assertTrue(reply.startswith("Two checks passed." if status == "completed"
                                                 else "I could not complete your request."), reply)
                self.assertLessEqual(len(reply.splitlines()), 3)
                self.assertLessEqual(len(reply), 240)

    def test_long_prelude_and_progress_keep_the_blocker(self) -> None:
        update = "The tests passed. " + "Routine detail here. " * 18 + "Deployment is blocked."
        raw = "Model fallback: fixture/other\n" + update
        for reply in (
            format_ack_message("tsk_demo", prelude_reply_text=raw),
            format_progress_message("tsk_demo", progress_text=raw),
        ):
            self.assertIn("Deployment is blocked.", reply)
            self.assertEqual(reply.splitlines()[0], update)
            self.assertLessEqual(len(reply.splitlines()), 3)

    def test_long_delegated_result_marks_omission_and_keeps_the_ending(self) -> None:
        raw = "Two checks passed. " + "Routine detail here. " * 48 + "Migration failed. See #147."
        reply = format_final_message("tsk_demo", status="completed", summary=raw, visibility_mode="summary")
        self.assertTrue(reply.startswith("Two checks passed."))
        self.assertIn("...", reply)
        self.assertTrue(reply.endswith("Migration failed. See #147."))
        self.assertLessEqual(len(reply), 700)

    def test_long_delegated_result_does_not_repeat_the_same_error(self) -> None:
        raw = "Release blocked. " + "Routine detail here. " * 12 + "One check failed."
        reply = format_final_message("tsk_demo", status="failed", summary=raw, last_error=raw, visibility_mode="summary")
        self.assertIn("One check failed.", reply)
        self.assertEqual(reply.count("Release blocked."), 1)

    def test_central_year_follows_the_local_date(self) -> None:
        for instant, expected in (
            ("2027-12-27T00:00:00Z", "Dec 26, 2027, 6:00 PM CT"),
            ("2025-01-01T01:15:00+00:00", "Dec 31, 2024, 7:15 PM CT"),
        ):
            raw = f"The certificate expires {instant}."
            for reply in (
                format_direct_message(raw),
                format_ack_message("tsk_demo", prelude_reply_text=raw),
                format_progress_message("tsk_demo", progress_text=raw),
                format_final_message("tsk_demo", status="completed", summary=raw, visibility_mode="summary"),
            ):
                self.assertEqual(reply.splitlines()[0], f"The certificate expires {expected}.")

    def test_iso_answer_stays_copyable(self) -> None:
        instant = "2027-12-27T00:00:23.123456Z"
        for answer in (instant, f"UTC: {instant}", f"ISO 8601: {instant}"):
            self.assertEqual(format_direct_message("Model fallback: fixture/other\n" + answer), answer)

    def test_long_delegated_result_keeps_mid_report_failure_and_final_pr(self) -> None:
        details = "".join(f"Check {n} passed. " for n in range(1, 33))
        extra = "".join(f"File {n} was reviewed. " for n in range(1, 20))
        raw = details + "Migration failed and was rolled back. " + extra + "See #147."
        reply = format_final_message("tsk_demo", status="completed", summary=raw, visibility_mode="summary")
        self.assertIn("Migration failed and was rolled back.", reply)
        self.assertTrue(reply.startswith("Check 1 passed."), reply)
        self.assertTrue(reply.endswith("See #147."), reply)
        self.assertLessEqual(len(reply), 240)

    def test_heading_words_survive_in_every_mode(self) -> None:
        for mode in ("", "summary"):
            for raw in ("## Migration failed\nTwo checks passed.", "## Migration failed Two checks passed."):
                reply = format_final_message("tsk_demo", status="completed", summary=raw, visibility_mode=mode)
                self.assertTrue(reply.startswith("Migration failed"), reply)
                self.assertIn("Two checks passed.", reply)
        reply = format_final_message("tsk_demo", status="completed", summary="#147 is ready.", visibility_mode="summary")
        self.assertEqual(reply, "#147 is ready.")

    def test_compaction_never_hides_reported_harm(self) -> None:
        names = ("billing", "catalog", "search", "email", "calendar", "gateway", "archive", "profile", "report", "queue")
        routine = [f"The {name} service was reviewed and its settings match the plan. " for name in names]
        for harm in (
            "Customer data was wiped from production.", "Two invoices were lost.", "The backups were deleted.",
            "The index is corrupted.", "There was a brief outage.", "The site is down.", "Login is broken.",
            "We found a regression.", "The release was rolled back.", "Tokens were leaked.",
        ):
            for repeat in (1, 5):
                with self.subTest(harm=harm, repeat=repeat):
                    raw = ("Two checks passed. " + "".join(routine * repeat) + harm + " "
                           + "".join(routine * repeat) + "Ready for review.")
                    for status in ("completed", "failed"):
                        reply = format_final_message("tsk_demo", status=status, summary=raw, visibility_mode="summary")
                        self.assertIn(harm, reply)
                        self.assertIn("omitted)", reply)
                        self.assertTrue(reply.endswith("Ready for review."), reply)

    def test_mid_report_harm_is_kept_whole_within_the_phone_budget(self) -> None:
        names = ("billing", "catalog", "search", "email", "calendar", "gateway", "archive", "profile", "report", "queue", "audit")
        routine = [f"The {name} service was reviewed and its settings match the plan. " for name in names]
        raw = ("Two checks passed. " + "".join(routine[:6]) + "Customer data was wiped from production. "
               + "".join(routine[6:]) + "The change is ready for review.")
        self.assertTrue(700 < len(raw) < 900, len(raw))
        self.assertEqual(format_final_message("tsk_demo", status="completed", summary=raw, visibility_mode="summary"), raw)

    def test_bullets_without_full_stops_keep_the_adverse_one(self) -> None:
        bullets = [f"- Reviewed the settings for service {chr(97 + n % 26)}{n}" for n in range(60)]
        bullets.insert(30, "- Customer data was wiped from production")
        reply = format_final_message("tsk_demo", status="completed", summary="\n".join(bullets), visibility_mode="summary")
        self.assertIn("Customer data was wiped from production", reply)
        self.assertIn("omitted", reply)

    def test_many_problems_fit_one_message_and_say_what_is_missing(self) -> None:
        raw = " ".join(f"Shard {n} failed and its rows were lost." for n in range(400))
        reply = format_final_message(
            "tsk_demo", status="failed", summary=raw, last_error=raw.replace("Shard", "Job"), visibility_mode="summary",
        )
        self.assertLess(len(reply), 4096)
        self.assertIn("omitted, including problems)", reply)
        self.assertTrue(reply.endswith("Shard 399 failed and its rows were lost."), reply)

    def test_routine_checks_passed_without_errors_do_not_crowd_out_harm(self) -> None:
        # Candace Codex review of #147 at edb5ac6e: 35 checks "passed without errors" were
        # counted as adverse and used up the room kept for "The database was deleted."
        checks = " ".join(f"Check {n} passed without errors." for n in range(1, 36))
        raw = "Report follows. " + checks + " The database was deleted. Ready for review."
        self.assertGreater(len(raw), 900, len(raw))
        for status in ("completed", "failed"):
            reply = format_final_message("tsk_demo", status=status, summary=raw, visibility_mode="summary")
            self.assertIn("The database was deleted.", reply)
            self.assertTrue(reply.endswith("Ready for review."), reply)
        from services.andrea_sync.telegram_format import _adverse
        for routine in ("Check 1 passed without errors.", "No errors found.", "All tests passed with no failures."):
            self.assertFalse(_adverse(routine), routine)
        for harm in ("Checks failed without warning.", "The database was deleted.", "Errors were not reported."):
            self.assertTrue(_adverse(harm), harm)

    def test_zero_error_counts_do_not_crowd_out_reported_harm(self) -> None:
        checks = " ".join(f"Check {n} passed with 0 errors." for n in range(1, 41))
        for problem in (
            "The database was deleted.",
            "Check 41 passed with 10 errors.",
            "Check 41 had 0 errors but 10 warnings.",
        ):
            with self.subTest(problem=problem):
                reply = format_final_message(
                    "tsk_demo", status="completed", visibility_mode="summary",
                    summary=f"{checks} {problem} Ready for review.",
                )
                self.assertIn(problem, reply)
                self.assertNotIn("including problems", reply)
                self.assertTrue(reply.endswith("Ready for review."), reply)
                self.assertLessEqual(len(reply), 240)

    def test_routine_sensor_reports_stay_short_without_inventing_problems(self) -> None:
        rooms = ("kitchen", "hall", "office", "garage", "bedroom", "attic", "porch", "den")
        for observation in ("did not need a new battery", "didn’t require maintenance", "was checked"):
            checks = " ".join(
                f"The {room} sensor {observation} and its last reading matched the one before it."
                for room in rooms * 4
            )
            for issue in ("", "The basement sensor did not respond."):
                with self.subTest(observation=observation, issue=issue):
                    reply = format_final_message(
                        "demo", status="completed", visibility_mode="summary",
                        summary=f"All sensors checked. {checks} {issue} Nothing else to do.",
                    )
                    self.assertTrue(reply.startswith("All sensors checked."), reply)
                    self.assertTrue(reply.endswith("Nothing else to do."), reply)
                    if issue:
                        self.assertIn(issue, reply)
                    self.assertNotIn("including problems", reply)
                    self.assertLessEqual(len(reply), 300)

    def test_worker_narrative_follows_the_answer(self) -> None:
        steps = "I looked at the service logs. I then compared the metrics with last week."
        for answer in ("The site is healthy.", "The site is down."):
            reply = format_final_message(
                "demo", status="completed", visibility_mode="summary", summary=f"{steps} {answer}",
            )
            self.assertTrue(reply.startswith(answer), reply)
            self.assertEqual(reply.count(answer), 1)
            self.assertIn(steps, reply)

        for raw in (
            "I checked the database and found errors. The site is healthy.",
            "I checked the logs. I reviewed the metrics.",
            "I checked the logs and found the cause. More details tomorrow.",
        ):
            reply = format_final_message("demo", status="completed", visibility_mode="summary", summary=raw)
            self.assertEqual(reply, raw)

    def test_worker_narrative_keeps_lists_and_steps_in_order(self) -> None:
        for steps in (
            "I opened the log files. I ran the health query twice.",
            "I looked at the logs and the metrics. I then compared them with last week.",
            "I looked at the logs. I then checked disk space, memory and CPU.",
            "Checked the logs. Reviewed the metrics.",
            "First, I looked at the logs. Then I checked the metrics.",
            "Let me check the logs.",
        ):
            with self.subTest(steps=steps):
                reply = format_final_message(
                    "demo", status="completed", visibility_mode="summary", summary=steps + " The site is healthy.",
                )
                self.assertEqual(reply, "The site is healthy. " + steps)

    def test_routine_sensor_reports_with_repeated_status_phrases(self) -> None:
        rooms = ("kitchen", "hall", "office", "garage", "bedroom", "attic", "porch", "den")
        for observation in (
            "battery has not dropped since the last visit.",
            "sensor is not due for service.",
            "alarm stopped at the normal time.",
        ):
            checks = " ".join(f"The {room} {observation}" for room in rooms * 4)
            with self.subTest(observation=observation):
                reply = format_final_message(
                    "demo", status="completed", visibility_mode="summary",
                    summary=f"All sensors work. {checks} Nothing else to do.",
                )
                self.assertTrue(reply.startswith("All sensors work."), reply)
                self.assertTrue(reply.endswith("Nothing else to do."), reply)
                self.assertNotIn("including problems", reply)
                self.assertLessEqual(len(reply), 300)
                damaged = format_final_message(
                    "demo", status="completed", visibility_mode="summary",
                    summary=f"Inspection complete. {checks} The database was dropped. Ready for review.",
                )
                self.assertIn("The database was dropped.", damaged)
                self.assertLessEqual(len(damaged), 300)

    def test_routine_sensor_repetition_does_not_hide_a_different_subject(self) -> None:
        for predicate in ("stopped.", "was not backed up."):
            checks = " ".join(f"The {chr(65 + i % 26)} sensor {predicate}" for i in range(70))
            problem = f"The database {predicate}"
            reply = format_final_message(
                "demo", status="completed", visibility_mode="summary",
                summary=f"Update. {checks} {problem} Ready for review.",
            )
            self.assertIn(problem, reply)

    def test_a_soft_failure_still_mentions_the_pr(self) -> None:
        reply = format_final_message(
            "tsk_demo", status="completed", summary="Could not complete the deploy. The fix is pushed.",
            pr_url="https://github.com/fixture/sample/pull/1", visibility_mode="summary",
        )
        self.assertTrue(reply.startswith("I could not complete your request."), reply)
        self.assertEqual(reply.count("A PR is available for review."), 1)
