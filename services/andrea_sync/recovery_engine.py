"""Assistant-wide recovery suggestions (Phase 4; complements repair_orchestrator)."""
from __future__ import annotations

import random
from typing import Any, Dict, List, Tuple

from .failure_classifier import RETRYABLE_CATEGORIES, classify_error


RecoveryAction = Tuple[str, str]  # action, detail


_RECOVERY_ACTIONS: Dict[str, Tuple[RecoveryAction, ...]] = {
    "auth": (("reauth", "Refresh credentials or reconnect the integration."),),
    "transport_timeout": (
        ("retry", "Retry with backoff."),
        ("fallback", "Try alternate provider if configured."),
    ),
    "transport_network": (
        ("retry", "Check network connectivity."),
        ("degrade", "Return partial results if possible."),
    ),
    "rate_limit": (("backoff", "Wait and retry with jitter."),),
    "provider_unavailable": (
        ("backoff", "Wait for the provider to recover, then retry."),
        ("fallback", "Fail over to backup model/provider."),
    ),
    "schema": (("repair_payload", "Fix arguments and re-submit."),),
    "policy": (("escalate", "Request human approval or adjust policy."),),
    "provider_error": (("retry", "Retry once."), ("fallback", "Fail over to backup model/provider.")),
    "unknown": (("inspect", "Collect logs and classify further."),),
}


def suggest_recovery(category: str) -> List[RecoveryAction]:
    c = (category or "").strip().lower()
    return list(_RECOVERY_ACTIONS.get(c, _RECOVERY_ACTIONS["unknown"]))


def retry_policy(category: str) -> Dict[str, Any]:
    """Count automatic retries after the initial failure. Jitter each rate-limit plan."""
    c = (category or "").strip().lower()
    if c not in RETRYABLE_CATEGORIES:
        return {"retryable": False, "max_attempts": 0, "base_delay_s": 0.0}
    if c == "rate_limit":
        return {"retryable": True, "max_attempts": 3, "base_delay_s": random.uniform(1.0, 2.0)}
    return {"retryable": True, "max_attempts": 1 if c == "provider_error" else 2, "base_delay_s": 1.0}


def recovery_plan_from_message(message: str) -> Dict[str, Any]:
    cat = classify_error(message)
    steps = [{"action": a, "detail": d} for a, d in suggest_recovery(cat)]
    return {"category": cat, "steps": steps, "retry": retry_policy(cat)}


def record_recovery_attempt_event_payload(
    *,
    phase: str,
    action: str,
    detail: str,
) -> Dict[str, Any]:
    return {"phase": phase, "action": action, "detail": detail}


def recovery_branches_for_plan_step(*, failure_category: str) -> List[Dict[str, str]]:
    """Structured recovery options stored on plan steps / surfaced to operators."""
    return [{"action": a, "detail": d} for a, d in suggest_recovery(failure_category)]
