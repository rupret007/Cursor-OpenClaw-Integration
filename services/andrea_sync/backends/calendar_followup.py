"""Single-use calendar clarification for a trusted, private host session.

The host owns one instance per session. It supplies fresh authorization for
the linked question (None on denial, STOP or error). Only period and day
come from structured language interpretation. No tool registration here.
"""
import datetime as dt
from collections.abc import Callable
from dataclasses import dataclass
from threading import Lock
from typing import Any

from .calendar_service import _resolve_timezone, build_schedule_reply


@dataclass(frozen=True)
class CalendarScope:
    principal: str
    account: str
    channel: str
    session: str
    question: str
    grant_revision: str
    zone: str


def _instant(clock):
    now = clock()
    if not isinstance(now, dt.datetime) or now.utcoffset() is None:
        return None
    return now.astimezone(dt.timezone.utc)


class CalendarFollowup:
    """A restart intentionally forgets pending questions and all prior reads."""

    def __init__(self, current: Callable[[], CalendarScope | None],
                 clock: Callable[[], dt.datetime]):
        self._current = current
        self._clock = clock
        self._lock = Lock()
        self._pending = None
        self._generation = 0

    def ask(self, period: str) -> str | None:
        with self._lock:
            self._generation += 1
            self._pending = None
            generation = self._generation
        scope = self._current()
        if not isinstance(scope, CalendarScope) or not all(
            isinstance(v, str) and v and v == v.strip() for v in vars(scope).values()
        ):
            return None
        zone = _resolve_timezone(scope.zone)
        issued = _instant(self._clock)
        if zone is None or issued is None or period not in ("morning", "afternoon"):
            return None
        with self._lock:
            if generation != self._generation:
                return None
            self._pending = (scope, issued, zone, period)
            return f"Which day should I check for the {period}?"

    def answer(self, conn: Any, day: str) -> tuple[str, dict[str, Any]] | None:
        """None means discard. Never retry or fall back to a different session."""
        with self._lock:
            generation = self._generation
            pending, self._pending = self._pending, None
        if pending is None or day not in ("today", "tomorrow"):
            return None
        scope, issued, zone, period = pending

        def verified_time(earliest):
            if self._current() != scope:
                return None
            now = _instant(self._clock)
            if now is None or now < earliest or now - issued >= dt.timedelta(minutes=5):
                return None
            if now.astimezone(zone).date() != issued.astimezone(zone).date():
                return None
            with self._lock:
                return now if generation == self._generation else None

        now = verified_time(issued)
        if now is None:
            return None
        result = build_schedule_reply(
            conn, principal_id=scope.principal, window=f"{day} {period}",
            timezone_name=scope.zone, now=now,
        )
        return result if verified_time(now) is not None else None
