"""Linux bobserver has no macOS Calendar and no Google credentials wired into
the Sync stack. A schedule ask must say the calendar is unavailable, never an
invented empty day, and must never shell out to osascript on this platform.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services.andrea_sync.backends.calendar_service import build_today_schedule_reply
from services.andrea_sync.store import connect, migrate


class TestCalendarUnavailableOnLinux(unittest.TestCase):
    def setUp(self) -> None:
        self.assertNotEqual(sys.platform, "darwin", "this suite assumes a non-macOS host")
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self.db_path = Path(self._tmp.name)
        self.conn = connect(self.db_path)
        migrate(self.conn)
        self._prev_json = os.environ.pop("ANDREA_CALENDAR_EVENTS_JSON", None)
        self._prev_path = os.environ.pop("ANDREA_CALENDAR_EVENTS_PATH", None)

    def tearDown(self) -> None:
        self.conn.close()
        self.db_path.unlink(missing_ok=True)
        if self._prev_json is not None:
            os.environ["ANDREA_CALENDAR_EVENTS_JSON"] = self._prev_json
        if self._prev_path is not None:
            os.environ["ANDREA_CALENDAR_EVENTS_PATH"] = self._prev_path

    def test_no_provider_returns_explicit_unavailable_copy(self) -> None:
        with mock.patch.object(subprocess, "run", side_effect=AssertionError("osascript must not run on Linux")):
            reply, metadata = build_today_schedule_reply(self.conn, principal_id="owner-1")
        self.assertFalse(metadata["provider_available"])
        self.assertIn("unavailable", reply.lower())
        self.assertNotIn("don't see anything", reply.lower())
        self.assertNotIn("nothing scheduled", reply.lower())

    def test_configured_provider_with_no_events_is_a_real_empty_day(self) -> None:
        os.environ["ANDREA_CALENDAR_EVENTS_JSON"] = "[]"
        self.addCleanup(lambda: os.environ.pop("ANDREA_CALENDAR_EVENTS_JSON", None))
        reply, metadata = build_today_schedule_reply(self.conn, principal_id="owner-1")
        self.assertTrue(metadata["provider_available"])
        self.assertIn("nothing scheduled", reply.lower())
