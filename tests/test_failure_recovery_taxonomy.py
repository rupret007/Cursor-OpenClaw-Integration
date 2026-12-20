"""Regression tests for failure classification and the recovery advice it drives."""
import json
import socket
import ssl
from unittest.mock import patch

import pytest

from services.andrea_sync.failure_classifier import (
    _PATTERNS,
    classify_error,
    classify_error_detailed,
    classify_exception,
    failure_dict,
)
from services.andrea_sync.recovery_engine import (
    _RECOVERY_ACTIONS,
    recovery_branches_for_plan_step,
    recovery_plan_from_message,
    retry_policy,
    suggest_recovery,
)


@pytest.mark.parametrize(("message", "category"), [
    ("author not found", "unknown"),
    ("social network", "unknown"),
    ("1429 4010 1503 5000", "unknown"),
    ("", "unknown"),
    ("Too Many Requests", "rate_limit"),
    ("rate limit exceeded", "rate_limit"),
    ("rate_limit", "rate_limit"),
    ("rate-limit", "rate_limit"),
    ("ratelimit", "rate_limit"),
    ("HTTP 429", "rate_limit"),
    ("social network post blocked by rate limit 429", "rate_limit"),
    ("authentication failed: quota exceeded", "rate_limit"),
    ("HTTP 401 unauthorized", "auth"),
    ("401", "auth"),
    ("HTTP 403 token expired", "auth"),
    ("credentials rejected (403)", "auth"),
    ("HTTP 403 Forbidden", "policy"),
    ("unauthorised", "auth"),
    ("invalid_api_key", "auth"),
    ("invalid-token", "auth"),
    ("auth timeout", "auth"),
    ("authorization", "auth"),
    ("deadline exceeded", "transport_timeout"),
    ("connection reset after request timed out", "transport_timeout"),
    ("HTTP 502", "provider_unavailable"),
    ("HTTP 503 Service Unavailable", "provider_unavailable"),
    ("HTTP 504", "provider_unavailable"),
    ("bad gateway", "provider_unavailable"),
    ("Service unavailable", "provider_unavailable"),
    ("upstream overloaded", "provider_unavailable"),
    ("network error: 503", "provider_unavailable"),
    ("ECONNREFUSED", "transport_network"),
    ("ECONNRESET", "transport_network"),
    ("EAI_AGAIN", "transport_network"),
    ("connection refused", "transport_network"),
    ("connection reset", "transport_network"),
    ("network unreachable", "transport_network"),
    ("network error during validation", "transport_network"),
    ("blocked by schema validation", "schema"),
    ("invalid payload", "schema"),
    ("blocked by policy (500)", "policy"),
    ("HTTP 500", "provider_error"),
    ("internal server error", "provider_error"),
])
def test_failure_signals(message, category):
    assert classify_error(message) == category
    details = classify_error_detailed(message)
    assert details["category"] == category
    assert details["retryable"] is retry_policy(category)["retryable"]
    if category == "unknown":
        assert details["matched"] is None
    else:
        assert details["matched"] and details["matched"] in message


@pytest.mark.parametrize(("exc", "category"), [
    (TimeoutError(), "transport_timeout"),
    (socket.timeout(), "transport_timeout"),
    (ConnectionRefusedError(), "transport_network"),
    (ConnectionError("HTTP 429"), "transport_network"),
    (ssl.SSLError(), "transport_network"),
    (json.JSONDecodeError("timeout", "", 0), "schema"),
    (RuntimeError("Too Many Requests"), "rate_limit"),
])
def test_exception_type_precedes_message(exc, category):
    assert classify_exception(exc) == category


def test_diagnostics_only_report_winning_signal_and_preserve_failure_dict():
    message = "blocked by INVALID_API_KEY example-secret"
    assert classify_error_detailed(message) == {
        "category": "auth", "matched": "INVALID_API_KEY", "retryable": False,
    }
    assert failure_dict(message, context={"step": 1}) == {
        "category": "auth", "message": message, "context": {"step": 1},
    }


def test_every_category_has_explicit_recovery_actions():
    labels = {label for _, label in _PATTERNS}
    assert labels | {"unknown"} == set(_RECOVERY_ACTIONS)
    for label in labels:
        actions = suggest_recovery(label)
        assert actions and all(action != "inspect" for action, _ in actions)
        assert recovery_branches_for_plan_step(failure_category=label) == [
            {"action": action, "detail": detail} for action, detail in actions
        ]
    assert recovery_plan_from_message("author not found")["steps"][0]["action"] == "inspect"


@pytest.mark.parametrize("category", ["auth", "policy", "schema", "unknown", "unrecognized"])
def test_no_automatic_retries(category):
    assert retry_policy(category) == {"retryable": False, "max_attempts": 0, "base_delay_s": 0.0}


def test_retry_budgets_and_recovery_steps():
    for category in ("transport_timeout", "transport_network", "provider_unavailable"):
        retry = retry_policy(category)
        assert retry["retryable"] is True
        assert retry["max_attempts"] > 0 and retry["base_delay_s"] > 0
    assert retry_policy("provider_error") == {"retryable": True, "max_attempts": 1, "base_delay_s": 1.0}
    plan = recovery_plan_from_message("HTTP 503")
    assert [step["action"] for step in plan["steps"]] == ["backoff", "fallback"]
    assert plan["retry"] == retry_policy("provider_unavailable")


def test_rate_limit_plan_jitters_delay_and_preserves_steps():
    with patch("services.andrea_sync.recovery_engine.random.uniform", return_value=1.25):
        plan = recovery_plan_from_message("HTTP 429")
    assert plan["steps"] == [{"action": "backoff", "detail": "Wait and retry with jitter."}]
    assert plan["retry"]["retryable"] is True
    assert plan["retry"]["max_attempts"] >= 2
    assert plan["retry"]["base_delay_s"] == 1.25
