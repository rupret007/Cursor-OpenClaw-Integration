"""Today-schedule lookup with bounded fallbacks."""

from __future__ import annotations

import datetime as dt
import json
import os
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


def _resolve_timezone(timezone_name: str = "") -> dt.tzinfo | None:
    raw = str(timezone_name or "").strip()
    if raw:
        try:
            return ZoneInfo(raw)
        except (ZoneInfoNotFoundError, ValueError, OSError):
            return None
    return dt.datetime.now().astimezone().tzinfo or dt.timezone.utc


def _today_bounds(*, now: dt.datetime, tz: dt.tzinfo) -> tuple[dt.datetime, dt.datetime]:
    localized = now.astimezone(tz)
    start = localized.replace(fold=0, hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=1)
    return start, end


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
    try:
        return parsed.astimezone(tz)
    except OverflowError:
        return None


def _load_events_from_json_value(raw: Any, *, tz: dt.tzinfo) -> tuple[list[CalendarEvent], bool]:
    if not isinstance(raw, list):
        return [], False
    events: list[CalendarEvent] = []
    complete = True
    for item in raw:
        if not isinstance(item, dict):
            continue
        start = _parse_iso_datetime(item.get("start") or item.get("start_at"), tz=tz)
        if start is None:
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
                end_at=end,
                source=str(item.get("source") or "calendar").strip() or "calendar",
                calendar_name=str(item.get("calendar") or item.get("calendar_name") or "").strip(),
            )
        )
    # Measure completeness before filtering to the requested day.
    return events, complete and len(events) == len(raw)


def _load_events_from_env(*, tz: dt.tzinfo) -> tuple[list[CalendarEvent], bool] | None:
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
    return _load_events_from_json_value(payload, tz=tz)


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
    return value.strftime("%I:%M %p").lstrip("0") or value.strftime("%H:%M")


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


def _load_today_reminders(
    conn: Any,
    *,
    principal_id: str,
    start: dt.datetime,
    end: dt.datetime,
    tz: dt.tzinfo,
) -> list[CalendarEvent]:
    reminders = list_day_reminders_for_principal(
        conn, principal_id, start_ts=start.timestamp(), end_ts=end.timestamp()
    )
    events: list[CalendarEvent] = []
    for item in reminders:
        due_at = float(item.get("due_at") or 0.0)
        if due_at <= 0:
            continue
        due = dt.datetime.fromtimestamp(due_at, tz=tz)
        if due < start or due >= end:
            continue
        title = str(item.get("message") or "").strip()
        if not title:
            continue
        events.append(CalendarEvent(title=title, start_at=due, source="reminder"))
    return events


def build_today_schedule_reply(
    conn: Any,
    *,
    principal_id: str,
    timezone_name: str = "",
    now: dt.datetime | None = None,
) -> tuple[str, dict[str, Any]]:
    tz = _resolve_timezone(timezone_name)
    if tz is None:
        return "Calendar is unavailable because I can't verify today's time zone.", {
            "provider_available": False,
            "calendar_event_count": 0,
            "reminder_event_count": 0,
            "timezone": "",
        }
    current = now.astimezone(tz) if isinstance(now, dt.datetime) else dt.datetime.now(tz)
    start, end = _today_bounds(now=current, tz=tz)
    feed = _load_events_from_env(tz=tz)
    if feed is None:
        feed = _load_events_from_macos_calendar(tz=tz, start=start, end=end)
    provider_events, provider_available = feed
    warning = ""
    if not provider_available:
        warning = (
            "Calendar coverage is incomplete. Some events may be missing."
            if provider_events
            else "Calendar is unavailable here, so I can't check today's schedule."
        )
    provider_events = [
        event for event in provider_events
        if event.start_at < end
        and (event.start_at >= start or (event.end_at is not None and event.end_at > start))
    ]
    reminder_events = _load_today_reminders(
        conn, principal_id=principal_id, start=start, end=end, tz=tz
    )
    all_events = sorted(provider_events + reminder_events, key=lambda item: item.start_at)
    metadata = {
        "provider_available": provider_available,
        "calendar_event_count": len(provider_events),
        "reminder_event_count": len(reminder_events),
        "timezone": str(getattr(tz, "key", tz)),
    }
    if not all_events:
        if provider_available:
            return "Nothing scheduled on your calendar today.", metadata
        return warning, metadata
    lines = [warning] if warning else []
    lines.append("Here’s what you have today:")
    for event in all_events[:8]:
        suffix = ""
        if event.source == "reminder":
            suffix = " (reminder)"
        elif event.calendar_name:
            suffix = f" ({event.calendar_name})"
        lines.append(f"- {_format_time_range(event)}: {event.title}{suffix}")
    if len(all_events) > 8:
        lines.append(f"- Plus {len(all_events) - 8} more item(s) later today.")
    return "\n".join(lines), metadata
