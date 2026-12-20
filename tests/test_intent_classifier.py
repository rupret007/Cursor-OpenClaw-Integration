from __future__ import annotations

import unittest

import pytest

from services.andrea_sync.intents import classify_intent_envelope


class TestIntentClassifier(unittest.TestCase):
    def test_openclaw_schedule_query_is_protected_direct(self) -> None:
        envelope = classify_intent_envelope("Ask @openclaw what do I have on my schedule today")
        self.assertEqual(envelope.explicit_lane, "openclaw")
        self.assertTrue(envelope.has_protected_assistant_intent)
        self.assertFalse(envelope.control_plane_flag)
        self.assertFalse(envelope.coalescing_eligible)
        self.assertEqual(envelope.intent_family, "personal_assistant")
        self.assertEqual(envelope.intents[0].action, "get_schedule_today")

    def test_cursor_cancel_all_jobs_is_control_plane(self) -> None:
        envelope = classify_intent_envelope("Ask @cursor to cancel all jobs")
        self.assertEqual(envelope.explicit_lane, "cursor")
        self.assertTrue(envelope.control_plane_flag)
        self.assertFalse(envelope.code_plane_flag)
        self.assertFalse(envelope.coalescing_eligible)
        self.assertEqual(envelope.intents[0].action, "cancel_jobs")

    def test_cancel_jobs_and_schedule_is_mixed_non_coalescing(self) -> None:
        envelope = classify_intent_envelope(
            "Cancel all jobs and tell me what's on my schedule today"
        )
        self.assertEqual(envelope.intent_family, "mixed_bundle")
        self.assertEqual(
            [intent.action for intent in envelope.intents],
            ["cancel_jobs", "get_schedule_today"],
        )
        self.assertFalse(envelope.coalescing_eligible)

    def test_openclaw_continue_task_is_continuation(self) -> None:
        envelope = classify_intent_envelope("@openclaw continue that task")
        self.assertEqual(envelope.explicit_lane, "openclaw")
        self.assertTrue(envelope.is_explicit_continuation)


@pytest.mark.parametrize(
    "text",
    [
        "please do not cancel all jobs",
        "don\u2019t stop all agents",
        "don't stop all agents",
        "never cancel all runs without asking",
        "no need to cancel all jobs",
    ],
)
def test_negated_cancel_emits_no_control_plane_intent(text: str) -> None:
    envelope = classify_intent_envelope(text)
    assert envelope.control_plane_flag is False
    assert "cancel_jobs" not in [intent.action for intent in envelope.intents]
    assert "cancel_jobs" in envelope.negated_actions
    assert envelope.to_dict()["negated_actions"] == ["cancel_jobs"]


@pytest.mark.parametrize(
    "text",
    ["cancel all jobs", "Don't wait, cancel all jobs", "stop all agents now"],
)
def test_affirmative_cancel_still_cancels(text: str) -> None:
    envelope = classify_intent_envelope(text)
    assert envelope.control_plane_flag is True
    assert envelope.action == "cancel_jobs"
    assert envelope.negated_actions == ()


@pytest.mark.parametrize(
    "text",
    [
        "rain check",
        "I need a rain check on dinner",
        "wind down",
        "let's wind down today",
        "time to wind up the meeting",
        "brainstorm ideas",
        "snowball fight later?",
    ],
)
def test_weather_false_positives_are_not_weather(text: str) -> None:
    envelope = classify_intent_envelope(text)
    assert "get_weather" not in [intent.action for intent in envelope.intents]
    assert envelope.protected_category != "weather"


@pytest.mark.parametrize(
    "text",
    [
        "will it rain tomorrow",
        "is it windy outside",
        "what's the weather like",
        "chance of snow today?",
        "what's the forecast",
    ],
)
def test_weather_frames_are_weather(text: str) -> None:
    envelope = classify_intent_envelope(text)
    assert envelope.action == "get_weather"
    assert envelope.protected_category == "weather"


@pytest.mark.parametrize(
    "text",
    ["edit the docs for the band flyer", "fix the prompt for my toast", "edit the file of photos"],
)
def test_generic_docs_file_prompt_without_repo_signal_is_not_code(text: str) -> None:
    envelope = classify_intent_envelope(text)
    assert envelope.intent_family != "repo_execute"
    assert envelope.code_plane_flag is False


@pytest.mark.parametrize(
    "text",
    [
        "edit docs/README.md in the repo",
        "update docs on the feature branch",
        "edit the `setup` prompt",
        "@cursor edit the docs",
    ],
)
def test_docs_with_repo_signal_is_code(text: str) -> None:
    envelope = classify_intent_envelope(text)
    assert envelope.intent_family == "repo_execute"
    assert envelope.action == "repo_execute"


@pytest.mark.parametrize(
    ("text", "target"),
    [
        ("what's on my schedule today", "today"),
        ("what's on my schedule tomorrow", "tomorrow"),
        ("what do I have tonight", "tonight"),
        ("what do i have this  afternoon", "this afternoon"),
        ("what's on my schedule on Friday", "on friday"),
        ("what are my plans for tomorrow", "tomorrow"),
        ("what's on the agenda", "today"),
    ],
)
def test_schedule_window_sets_target(text: str, target: str) -> None:
    envelope = classify_intent_envelope(text)
    assert envelope.action == "get_schedule_today"
    assert envelope.intents[0].target == target
    assert envelope.protected_category == "calendar"


def test_negated_actions_default_empty_in_dict() -> None:
    envelope = classify_intent_envelope("what's the weather")
    assert envelope.negated_actions == ()
    assert envelope.to_dict()["negated_actions"] == []


if __name__ == "__main__":
    unittest.main()
