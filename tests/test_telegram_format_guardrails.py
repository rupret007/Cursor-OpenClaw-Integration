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
            self.assertTrue(reply.startswith("Two checks passed at Dec 19, 6:00 PM CT."), reply)
        self.assertEqual(
            format_direct_message("Done at 2026-07-04T04:20:00.000+00:00."),
            "Done at Jul 3, 11:20 PM CT.",
        )
        literal = "Keep `at 2026-12-20T00:00:00Z` and https://example.org/2026-12-20T00:00:00Z."
        self.assertEqual(format_direct_message(literal), literal)
