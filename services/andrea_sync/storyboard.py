"""Opt-in StoryBoard activity export. No discovery, disk writes or network access.

The payload builder below (activity_payload) always stays a pure schema
adapter with zero network I/O. The ingest client is a separate opt-in step:
it makes zero HTTP calls unless an operator sets ANDREA_STORYBOARD_INGEST=1,
and even then only against an operator-supplied https base URL. There is no
default BandDuder endpoint baked in here.
"""

from __future__ import annotations

import json
import os
from typing import Any, Callable
from urllib.request import Request, urlopen

_INGEST_ENABLED_ENV = "ANDREA_STORYBOARD_INGEST"
_BASE_URL_ENV = "ANDREA_STORYBOARD_BASE_URL"
_TOKEN_ENV = "ANDREA_STORYBOARD_TOKEN"


def activity_payload(*, activity_id: str, category: str, action: str, title: str,
                     summary: str, channel: str | None = None) -> dict:
    """Build one POST /audit-events/ingest body from caller-selected band activity.

    Reuse the same opaque activity_id on retry, e.g. a confirmed delivery's
    digest. Supply a shareable summary, never an entire draft or receipt.
    """
    def label(value: str, limit: int = 250) -> str:
        # StoryBoard's Zod schema counts JavaScript UTF-16 code units.
        if not isinstance(value, str) or not value.strip() or len(value.strip().encode("utf-16-le")) > 2 * limit:
            raise ValueError("Invalid StoryBoard activity field")
        return value.strip()

    if category not in ("outreach", "reply", "social", "booking", "system"):
        raise ValueError("Unknown StoryBoard activity category")
    payload = {
        "category": category,
        "action": label(action),
        "title": label(title),
        "summary": label(summary, 4000),
        "externalRef": label("andrea:" + label(activity_id)),
        "metadata": {"source": "andrea"},
    }
    if channel is not None:
        payload["channel"] = label(channel)
    return payload


def ingest_enabled() -> bool:
    return str(os.environ.get(_INGEST_ENABLED_ENV) or "").strip() == "1"


def _default_poster(url: str, payload: dict) -> dict[str, Any]:
    token = str(os.environ.get(_TOKEN_ENV) or "").strip()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, data=json.dumps(payload).encode("utf-8"), headers=headers, method="POST")
    with urlopen(request, timeout=10) as response:  # noqa: S310 - operator-configured https URL only
        body = response.read().decode("utf-8")
    return json.loads(body) if body else {}


def post_activity(
    payload: dict,
    *,
    poster: Callable[[str, dict], dict[str, Any]] = _default_poster,
) -> dict[str, Any] | None:
    """POST one activity_payload() body to BandDuder's ingest endpoint.

    Returns None and makes zero HTTP calls unless an operator has set
    ANDREA_STORYBOARD_INGEST=1 for this session. externalRef (andrea:<id>) is
    BandDuder's idempotency key, so retrying the same activity_id is safe.
    """
    if not ingest_enabled():
        return None
    if not isinstance(payload, dict) or not str(payload.get("externalRef") or "").startswith("andrea:"):
        raise ValueError("Invalid StoryBoard activity payload")
    base_url = str(os.environ.get(_BASE_URL_ENV) or "").strip()
    if not base_url.startswith("https://"):
        raise ValueError("ANDREA_STORYBOARD_BASE_URL must be an https URL when ingest is enabled")
    return poster(base_url.rstrip("/") + "/audit-events/ingest", payload)
