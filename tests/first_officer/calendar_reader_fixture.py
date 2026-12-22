"""Offline-only reader for the disposable OpenClaw tool test."""
import datetime as dt
import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from services.andrea_sync.backends import calendar_service
from services.andrea_sync.store import connect, create_reminder, migrate


def run(window):
    if window not in ("tomorrow afternoon", "today morning"):
        raise ValueError("Unexpected fixture window")
    afternoon = window == "tomorrow afternoon"
    clock = "2026-03-08T05:35:00Z" if afternoon else "2026-03-08T07:00:00-05:00"
    events = [
        dict(principal_id="owner", title="Overlap", start="2026-03-08T11:30", end="2026-03-08T12:20"),
        dict(principal_id="owner", title="Boundary", start="2026-03-08T18:00"),
        dict(principal_id="other", title="Foreign", start="2026-03-08T15:00"),
    ]
    with tempfile.TemporaryDirectory() as root, patch.dict(os.environ, {}, clear=True), patch.object(
        calendar_service, "_load_events_from_macos_calendar", side_effect=AssertionError
    ) as adapter:
        conn = connect(Path(root) / "synthetic.db")
        try:
            migrate(conn)
            for hour in ("09", "13"):
                due = dt.datetime.fromisoformat(f"2026-03-08T{hour}:00-05:00")
                create_reminder(conn, principal_id="owner", channel="test", delivery_target="fixture",
                                message="Known reminder", due_at=due.timestamp())
            conn.execute("PRAGMA query_only=ON")
            os.environ["ANDREA_CALENDAR_EVENTS_JSON"] = json.dumps(events) if afternoon else "unavailable"
            text, meta = calendar_service.build_schedule_reply(
                conn, principal_id="owner", window=window, timezone_name="America/Chicago",
                now=dt.datetime.fromisoformat(clock),
            )
            adapter.assert_not_called()
            assert meta["provider_available"] == afternoon
            assert meta["reminder_event_count"] == 1
            return text
        finally:
            conn.close()


if __name__ == "__main__":
    print(run(sys.argv[1]))
