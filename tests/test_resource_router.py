"""Regression tests for independent lane scores and role-specific model slots."""

import os
from unittest.mock import patch

import pytest

from services.andrea_sync.model_router import model_for_role, validate_model_slots
from services.andrea_sync.resource_router import rank_execution_lanes, routing_explanation


@pytest.mark.parametrize(
    "text",
    ["band practice tonight?", "approve the quote", "print a photo", "what's the price?", "report back"],
)
def test_partial_keywords_do_not_signal_repo_work(text):
    assert rank_execution_lanes(text) == rank_execution_lanes("hello")


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Review PR #42", "openclaw_hybrid"),
        ("@cursor refactor services/x.py", "cursor"),
        ("Tell Cursor to edit the repo", "cursor"),
        ("@openclaw hello", "openclaw_hybrid"),
        ("@andrea explain this branch", "direct"),
        ("services/x.py", "openclaw_hybrid"),
        ("cancel all jobs", "direct"),
    ],
)
def test_top_lane(text, expected):
    assert rank_execution_lanes(text)[0][0] == expected


def test_control_overrides_code_mentions_and_hint():
    text = "Ask @cursor to cancel all jobs and then refactor the repo in services/x.py"
    ranks = rank_execution_lanes(text, routing_hint="cursor")
    assert ranks[0][0] == "direct"
    assert dict(ranks)["cursor"] == 0


def test_code_and_explicit_lane_weights():
    # The envelope recognizes this code action even without a file or path.
    ordinary = dict(rank_execution_lanes("a feature"))
    code = dict(rank_execution_lanes("edit a feature"))
    for lane in ("cursor", "openclaw_hybrid"):
        assert code[lane] == ordinary[lane] + 3
    explicit = dict(rank_execution_lanes("@cursor edit a feature", routing_hint="cursor"))
    assert explicit["cursor"] == code["cursor"] + 5


def test_chosen_lane_does_not_influence_scores_or_hide_disagreement():
    text = "how's it going?"
    assert rank_execution_lanes(text, chosen_lane="cursor") == rank_execution_lanes(text)
    explanation = routing_explanation(text, chosen_lane="cursor")
    assert explanation["chosen"] == "cursor"
    assert explanation["top_lane"] == explanation["lanes"][0]["lane"] == "direct"
    assert explanation["agreement"] is False
    assert routing_explanation(text, chosen_lane="direct")["agreement"] is True


def test_validate_only_configured_slots():
    with patch.dict(os.environ, {"ANDREA_MODEL_VERIFIER": "foo"}, clear=True):
        assert validate_model_slots({"gpt-6.3-astra"}) == ["verifier"]
        os.environ["ANDREA_MODEL_WORKER"] = " gpt-6.3-astra "
        assert validate_model_slots({"foo", "gpt-6.3-astra"}) == []
        assert validate_model_slots(set()) == ["worker", "verifier"]


def test_strict_mode_requires_nonblank_role_even_with_shared_model():
    with patch.dict(os.environ, {"ANDREA_MODEL_STRICT": "1"}, clear=True):
        with pytest.raises(ValueError, match="ANDREA_MODEL_VERIFIER"):
            model_for_role("verifier")
        os.environ.update(ANDREA_LITELLM_MODEL="shared", ANDREA_MODEL_VERIFIER=" ")
        with pytest.raises(ValueError, match="ANDREA_MODEL_VERIFIER"):
            model_for_role("verifier")
        os.environ["ANDREA_MODEL_VERIFIER"] = " verified "
        assert model_for_role("verifier") == "verified"


def test_default_model_fallback_order():
    with patch.dict(os.environ, {}, clear=True):
        assert model_for_role("worker") == "gpt-4o-mini"
        os.environ["ANDREA_DIRECT_OPENAI_MODEL"] = "direct"
        assert model_for_role("worker") == "direct"
        os.environ["ANDREA_LITELLM_MODEL"] = "shared"
        assert model_for_role("worker") == "shared"
        os.environ["ANDREA_MODEL_WORKER"] = "specific"
        assert model_for_role("worker") == "specific"
