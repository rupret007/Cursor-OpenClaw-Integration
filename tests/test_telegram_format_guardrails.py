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
