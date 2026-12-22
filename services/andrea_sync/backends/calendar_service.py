"""Local schedule lookup with bounded fallbacks."""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from ..store import list_day_reminders_for_principal


@dataclass(frozen=True)
class CalendarEvent:
    title: str
    start_at: dt.datetime
    end_at: dt.datetime | None = None
    source: str = "calendar"
    calendar_name: str = ""
    principal_id: str | None = None


def _resolve_timezone(timezone_name: str = "") -> dt.tzinfo | None:
    raw = str(timezone_name or "").strip()
    if raw:
        try:
            return ZoneInfo(raw)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            return None
    return dt.datetime.now().astimezone().tzinfo or dt.timezone.utc


# Local wall-clock hours, with an exclusive upper bound.
_WINDOW_HOURS = {
    "today": (0, 24),
    "tomorrow": (0, 24),
    "morning": (0, 12),
    "afternoon": (12, 18),
    "evening": (18, 24),
    "night": (18, 24),
    "tonight": (18, 24),
}


def _local_now(tz: dt.tzinfo) -> dt.datetime:
    return dt.datetime.now(tz)


def _offset_changes(value: dt.datetime) -> bool:
    return value.replace(fold=0).utcoffset() != value.replace(fold=1).utcoffset()


def _parse_iso_datetime(raw: Any, *, tz: dt.tzinfo) -> dt.datetime | None:
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None
    try:
        parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=tz)
        # Neither gaps nor repeated local hours identify a unique instant.
        if _offset_changes(parsed):
            return None
    try:
        return parsed.astimezone(tz)
    except OverflowError:
        return None


def _load_events_from_json_value(
    raw: Any, *, tz: dt.tzinfo, principal_id: str | None = None
) -> tuple[list[CalendarEvent], bool]:
    if not isinstance(raw, list):
        return [], False
    events: list[CalendarEvent] = []
    # Untagged feeds require an explicit owner at lookup. Even a malformed tag
    # disqualifies the entire feed from implicit ownership.
    scoped = any(isinstance(row, dict) and "principal_id" in row for row in raw)
    complete = True
    for item in raw:
        if not isinstance(item, dict):
            complete = False
            continue
        owner = item.get("principal_id")
        if scoped:
            if not isinstance(owner, str) or not owner.strip():
                complete = False
                continue
            owner = owner.strip()
            # A different owner's malformed dates must not affect this owner's answer.
            if principal_id is not None and owner != principal_id:
                continue
        start = _parse_iso_datetime(item.get("start") or item.get("start_at"), tz=tz)
        if start is None:
            complete = False
            continue
        raw_end = item.get("end")
        if raw_end in (None, ""):
            raw_end = item.get("end_at")
        end = _parse_iso_datetime(raw_end, tz=tz)
        # A bad end can hide an overnight event. Keep a usable start visible.
        if raw_end not in (None, "") and (end is None or end.timestamp() < start.timestamp()):
            complete = False
            end = None
        title = str(item.get("title") or item.get("summary") or "").strip() or "Untitled event"
        events.append(
            CalendarEvent(
                title=title,
                start_at=start,
                principal_id=owner,
                end_at=end,
                source=str(item.get("source") or "calendar").strip() or "calendar",
                calendar_name=str(item.get("calendar") or item.get("calendar_name") or "").strip(),
            )
        )
    # Measure completeness before filtering to the requested day.
    return events, complete and (not scoped or bool(events))


def _load_events_from_env(*, tz: dt.tzinfo, principal_id: str) -> tuple[list[CalendarEvent], bool] | None:
    """Only an unconfigured feed permits a different provider."""
    raw_json = os.environ.get("ANDREA_CALENDAR_EVENTS_JSON")
    raw_path = os.environ.get("ANDREA_CALENDAR_EVENTS_PATH")
    if raw_json is None and raw_path is None:
        return None
    try:
        if raw_json is not None:
            text = raw_json
        elif raw_path and raw_path.strip():
            text = Path(raw_path.strip()).expanduser().read_text(encoding="utf-8")
        else:
            return [], False
        payload = json.loads(text)
    except (OSError, ValueError, RuntimeError):
        return [], False
    return _load_events_from_json_value(payload, tz=tz, principal_id=principal_id)


def _load_events_from_macos_calendar(
    *, tz: dt.tzinfo, start: dt.datetime, end: dt.datetime
) -> tuple[list[CalendarEvent], bool]:
    if sys.platform != "darwin":
        return [], False
    if str(os.environ.get("ANDREA_CALENDAR_DISABLE_MACOS") or "").strip().lower() in {"1", "true", "yes"}:
        return [], False
    script = """
const app = Application('Calendar');
const calendars = app.calendars();
const start = new Date(START_MS);
const end = new Date(END_MS);
const events = [];
for (const cal of calendars) {
  for (const ev of cal.events()) {
    const startDate = ev.startDate();
    if (startDate < end) {
      const endDate = ev.endDate();
      if (!(startDate >= start || (endDate && endDate > start))) continue;
      events.push({
        title: ev.summary(),
        start: startDate.toISOString(),
        end: endDate ? endDate.toISOString() : '',
        calendar: cal.name(),
        source: 'macos_calendar'
      });
    }
  }
}
JSON.stringify(events);
""".strip()
    script = script.replace("START_MS", str(int(start.timestamp() * 1000)))
    script = script.replace("END_MS", str(int(end.timestamp() * 1000)))
    try:
        proc = subprocess.run(
            ["osascript", "-l", "JavaScript", "-e", script],
            text=True,
            capture_output=True,
            check=False,
            timeout=20,
        )
    except Exception:
        return [], False
    if proc.returncode != 0:
        return [], False
    try:
        payload = json.loads(proc.stdout or "")
    except (ValueError, RecursionError):
        return [], False
    return _load_events_from_json_value(payload, tz=tz)


def _format_clock(value: dt.datetime) -> str:
    label = value.strftime("%I:%M %p").lstrip("0") or value.strftime("%H:%M")
    return label + value.strftime(" %Z %z") if _offset_changes(value) else label


def _format_time_range(event: CalendarEvent) -> str:
    start = _format_clock(event.start_at)
    if event.end_at is None:
        return start
    if event.start_at.date() != event.end_at.date():
        return (
            f"{event.start_at.date()} {start} to "
            f"{event.end_at.date()} {_format_clock(event.end_at)}"
        )
    return f"{start} to {_format_clock(event.end_at)}"


def _load_window_reminders(
    conn: Any,
    *,
    principal_id: str,
    start: dt.datetime,
    end: dt.datetime,
    tz: dt.tzinfo,
) -> tuple[list[CalendarEvent], int]:
    reminders = list_day_reminders_for_principal(
        conn, principal_id, start_ts=start.timestamp(), end_ts=end.timestamp()
    )
    events: list[CalendarEvent] = []
    for item in reminders:
        due_at = float(item.get("due_at") or 0.0)
        if due_at <= 0:
            continue
        due = dt.datetime.fromtimestamp(due_at, tz=tz)
        if not start.timestamp() <= due_at < end.timestamp():
            continue
        title = str(item.get("message") or "").strip()
        if not title:
            continue
        events.append(CalendarEvent(title=title, start_at=due, source="reminder"))
    return events, int(reminders[0]["window_total"]) if reminders else 0


def build_today_schedule_reply(
    conn: Any,
    *,
    principal_id: str,
    timezone_name: str = "",
    now: dt.datetime | None = None,
) -> tuple[str, dict[str, Any]]:
    return build_schedule_reply(
        conn, principal_id=principal_id, window="today", timezone_name=timezone_name, now=now
    )


def build_schedule_reply(
    conn: Any,
    *,
    principal_id: str,
    window: str,
    timezone_name: str | None = None,
    now: dt.datetime | None = None,
) -> tuple[str, dict[str, Any]]:
    unavailable = {
        "provider_available": False,
        "calendar_event_count": 0,
        "reminder_event_count": 0,
        "timezone": "",
    }
    if not isinstance(principal_id, str) or not principal_id.strip():
        return "Calendar is unavailable. I can't verify whose schedule to check.", unavailable
    principal_id = principal_id.strip()
    if not isinstance(window, str):
        return "Which date and time range should I check?", unavailable
    if re.fullmatch(r"at (?:noon|midnight|[0-9]{1,2}(?::[0-9]{2})?(?: ?[ap]m)?)", window):
        return f"Which date should I check {window}?", unavailable
    weekday = re.fullmatch(
        r"(?:on )?((?:this |next )?)(monday|tuesday|wednesday|thursday|friday|saturday|sunday)"
        r"( morning| afternoon| evening| night)?", window
    )
    if weekday:
        qualifier, name, part = weekday.groups("")
        target = f"{qualifier}{name.title()}{part}"
        if qualifier:
            return f"What date do you mean by {target}?", unavailable
        return f"Which {target} do you mean? Please give the date.", unavailable
    if not re.fullmatch(r"today|tomorrow|tonight|(?:today|tomorrow|this) (?:morning|afternoon|evening|night)", window):
        return "Which date and time range should I check?", unavailable
    day_word, _, part = window.partition(" ")
    period = part or day_word
    tz = _resolve_timezone(timezone_name) if timezone_name is not None else None
    if tz is None:
        return f"Calendar is unavailable. Which time zone should I use for {window}?", unavailable
    if now is not None and (not isinstance(now, dt.datetime) or now.utcoffset() is None):
        return "I can't verify the current time for that calendar request.", unavailable
    day = (now.astimezone(tz) if now is not None else _local_now(tz)).date()
    if day_word == "tomorrow":
        day += dt.timedelta(days=1)
    midnight = dt.datetime.combine(day, dt.time.min, tz)
    first, last = _WINDOW_HOURS[period]
    # Normalize imaginary midnight through an instant. A civil date can be
    # skipped entirely, in which case querying the next date would be wrong.
    lower = (midnight + dt.timedelta(hours=first)).timestamp()
    upper = (midnight + dt.timedelta(hours=last)).timestamp()
    if lower >= upper:
        return f"That time range doesn't exist on {day} in {tz}. Which date should I check?", unavailable
    start = dt.datetime.fromtimestamp(lower, tz)
    end = dt.datetime.fromtimestamp(upper, tz)
    label = f"{window.capitalize()}, {day} ({start:%H:%M}–{last:02}:00 {tz})"
    # Only deployment configuration can bind an untagged local calendar.
    owner = os.environ.get("ANDREA_CALENDAR_OWNER_PRINCIPAL_ID", "").strip()
    feed = _load_events_from_env(tz=tz, principal_id=principal_id)
    if feed is None:
        feed = (_load_events_from_macos_calendar(tz=tz, start=start, end=end)
                if owner == principal_id else ([], False))
    provider_events, provider_available = feed
    if not any(event.principal_id for event in provider_events) and owner != principal_id:
        provider_events, provider_available = [], False
    if provider_events:
        provider_events = [
            event for event in provider_events if event.principal_id in (None, principal_id)
        ]
        if not provider_events:
            provider_available = False
    warning = ""
    if not provider_available:
        warning = (
            "Calendar coverage is incomplete. Some events may be missing."
            if provider_events
            else "Calendar is unavailable. Calendar coverage is unknown."
        )
    provider_events = [
        event for event in provider_events
        if event.start_at.timestamp() < upper
        and (event.start_at.timestamp() >= lower or (event.end_at is not None and event.end_at.timestamp() > lower))
    ]
    reminder_events, reminder_count = _load_window_reminders(
        conn, principal_id=principal_id, start=start, end=end, tz=tz
    )
    all_events = sorted(provider_events + reminder_events, key=lambda item: item.start_at.timestamp())
    metadata = {
        "provider_available": provider_available,
        "calendar_event_count": len(provider_events),
        "reminder_event_count": reminder_count,
        "timezone": str(getattr(tz, "key", tz)),
    }
    if not all_events:
        if provider_available:
            return f"{label}\nNothing scheduled on your calendar.", metadata
        return f"{label}\n{warning}", metadata
    lines = [label]
    if warning:
        lines.append(warning)
    lines.append(f"Here’s what you have {window}:")
    preview = all_events[:8]
    for event in preview:
        suffix = ""
        if event.source == "reminder":
            suffix = " (reminder)"
        elif event.calendar_name:
            suffix = f" ({event.calendar_name})"
        lines.append(f"- {_format_time_range(event)}: {event.title}{suffix}")
    remaining = len(provider_events) + reminder_count - len(preview)
    if remaining > 0:
        noun = "item" if remaining == 1 else "items"
        lines.append(f"- Plus {remaining} more {noun} in this window.")
    return "\n".join(lines), metadata
