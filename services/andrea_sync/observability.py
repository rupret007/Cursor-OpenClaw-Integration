"""Lightweight hooks for structured logs and metric-style lines (opt-in via env).

Round 14: every new call site names one of four event categories so an
operator can filter the opt-in log by what kind of thing happened, without
standing up a new backend. This does not rename existing event strings
scattered across the codebase; it gives new and future call sites a single
place to pick a consistent prefix instead of inventing their own.
"""
from __future__ import annotations

import json
import os
import time
from typing import Any, Dict

# The four kinds of thing worth a structured event: which path a turn took,
# whether a model call was gated by quota evidence, a local tool invocation,
# and whether a reply was actually delivered.
EVENT_CATEGORIES = ("route", "quota", "tool", "delivery")


def structured_log(event: str, **fields: Any) -> None:
    if os.environ.get("ANDREA_SYNC_STRUCTURED_LOG", "0") != "1":
        return
    row: Dict[str, Any] = {"event": event, "ts": time.time(), **fields}
    try:
        print(json.dumps(row, default=str), flush=True)
    except (TypeError, ValueError):
        print(f'{{"event":"{event}","error":"log_encode_failed"}}', flush=True)


def metric_log(name: str, **tags: Any) -> None:
    if os.environ.get("ANDREA_SYNC_METRICS_LOG", "0") != "1":
        return
    try:
        print(json.dumps({"metric": name, **tags}, default=str), flush=True)
    except (TypeError, ValueError):
        pass


def category_event(category: str, name: str, **fields: Any) -> None:
    """Log `category.name` through `structured_log`, so new call sites stay
    inside the four Round 14 event categories (see `EVENT_CATEGORIES`)
    instead of each picking its own free-form event string."""
    if category not in EVENT_CATEGORIES:
        raise ValueError(f"Unknown observability event category: {category!r}")
    structured_log(f"{category}.{name}", **fields)
