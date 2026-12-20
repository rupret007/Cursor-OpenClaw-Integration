"""Deterministic failure / error taxonomy (Phase 4)."""
from __future__ import annotations

import json
import re
import socket
import ssl
from http import HTTPStatus
from typing import Any, Dict, List, Tuple

# First match wins, even if a lower-priority signal appears earlier in the message.
_PATTERNS: List[Tuple[str, str]] = [
    (
        rf"{HTTPStatus.TOO_MANY_REQUESTS.value}|rate[\s_-]?limit(?:ed|ing)?|too many requests|quota exceeded",
        "rate_limit",
    ),
    (
        rf"{HTTPStatus.UNAUTHORIZED.value}|unauthori[sz]ed|auth(?:entication|orization)?"
        r"|invalid[\s_-]?(?:api[\s_-]?)?(?:key|token)",
        "auth",
    ),
    (r"timeout|timed out|deadline", "transport_timeout"),
    (
        rf"{HTTPStatus.BAD_GATEWAY.value}|{HTTPStatus.SERVICE_UNAVAILABLE.value}|{HTTPStatus.GATEWAY_TIMEOUT.value}"
        r"|service unavailable|bad gateway|overloaded",
        "provider_unavailable",
    ),
    (
        r"econnrefused|econnreset|eai_again|connection (?:refused|reset)|network (?:error|unreachable)",
        "transport_network",
    ),
    (r"schema|validation|invalid payload", "schema"),
    (r"policy|forbidden|blocked", "policy"),
    (rf"{HTTPStatus.INTERNAL_SERVER_ERROR.value}|internal server error", "provider_error"),
]

RETRYABLE_CATEGORIES = frozenset(
    {"rate_limit", "transport_timeout", "provider_unavailable", "transport_network", "provider_error"}
)


def classify_error_detailed(message: str) -> Dict[str, Any]:
    """Report the winning signal without including the rest of the message."""
    message = message or ""
    for pattern, label in _PATTERNS:
        # A 403 can also mean a policy denial. Require credential evidence in either order.
        if label == "auth" and re.search(r"\b(?:token|credentials?)\b", message, re.I):
            pattern += rf"|{HTTPStatus.FORBIDDEN.value}"
        match = re.search(rf"\b(?:{pattern})\b", message, re.I)
        if match:
            return {"category": label, "matched": match.group(), "retryable": label in RETRYABLE_CATEGORIES}
    return {"category": "unknown", "matched": None, "retryable": False}


def classify_error(message: str) -> str:
    return classify_error_detailed(message)["category"]


def classify_exception(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, socket.timeout)):
        return "transport_timeout"
    if isinstance(exc, (ConnectionError, ssl.SSLError)):
        return "transport_network"
    if isinstance(exc, json.JSONDecodeError):
        return "schema"
    return classify_error(str(exc))


def failure_dict(message: str, *, context: Dict[str, Any] | None = None) -> Dict[str, Any]:
    return {
        "category": classify_error(message),
        "message": (message or "")[:2000],
        "context": context or {},
    }
