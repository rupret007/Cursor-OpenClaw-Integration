"""Linux bobserver has no macOS Calendar and no Google credentials wired into
the Sync stack. A schedule ask must say the calendar is unavailable, never an
invented empty day, and must never shell out to osascript on this platform.
"""

from __future__ import annotations

import datetime as dt
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services.andrea_sync.backends.calendar_service import build_today_schedule_reply
from services.andrea_sync.store import connect, create_reminder, migrate


class TestCalendarUnavailableOnLinux(unittest.TestCase):
    def setUp(self) -> None:
        self.assertNotEqual(sys.platform, "darwin", "this suite assumes a non-macOS host")
        self.enterContext(mock.patch.object(os, "environ", {}))
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self.db_path = Path(self._tmp.name)
        self.conn = connect(self.db_path)
        migrate(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.db_path.unlink(missing_ok=True)

    def test_no_provider_returns_explicit_unavailable_copy(self) -> None:
        with mock.patch.object(subprocess, "run") as run:
            reply, metadata = build_today_schedule_reply(self.conn, principal_id="owner-1")
            run.assert_not_called()
        self.assertFalse(metadata["provider_available"])
        self.assertIn("unavailable", reply.lower())
        self.assertNotIn("don't see anything", reply.lower())
        self.assertNotIn("nothing scheduled", reply.lower())

    def test_configured_provider_with_no_events_is_a_real_empty_day(self) -> None:
        os.environ["ANDREA_CALENDAR_EVENTS_JSON"] = "[]"
        reply, metadata = build_today_schedule_reply(self.conn, principal_id="owner-1")
        self.assertTrue(metadata["provider_available"])
        self.assertIn("nothing scheduled", reply.lower())

    def configured_reply(self, source, payload):
        path = self.db_path.with_suffix(".json")
        if source == "PATH":
            path.write_text(payload, encoding="utf-8")
            self.addCleanup(path.unlink, missing_ok=True)
        env = {"ANDREA_CALENDAR_EVENTS_" + source: str(path) if source == "PATH" else payload}
        with mock.patch.dict(os.environ, env), mock.patch(
            "services.andrea_sync.backends.calendar_service._load_events_from_macos_calendar",
            return_value=([], False),
        ) as mac:
            result = build_today_schedule_reply(
                self.conn, principal_id="owner-1", timezone_name="America/Chicago", now=self.now
            )
            mac.assert_not_called()
            return result

    now = dt.datetime(2026, 1, 5, 15, tzinfo=dt.timezone.utc)
    today = '{"title":"Show","start":"2026-01-06T02:00:00Z"}'
    tomorrow = '{"title":"Later","start":"2026-01-06T06:00:00Z"}'

    def test_invalid_feeds_never_confirm_an_empty_day(self):
        for source in ("JSON", "PATH"):
            for payload in (
                '{"error":"private failure"}', 'null', 'broken', '[false]', '[{}]',
                '[{"title":"Show","start":"invalid"}]',
                f'[{self.tomorrow}, {{"start":"invalid"}}]',
                f'[null, {self.tomorrow}]',
                '[{"start":20260106}]', '[{"start":"0001-01-01T00:00:00Z"}]',
            ):
                with self.subTest(source=source, payload=payload):
                    reply, meta = self.configured_reply(source, payload)
                    self.assertFalse(meta["provider_available"])
                    self.assertEqual(meta["calendar_event_count"], 0)
                    self.assertIn("incomplete" if self.tomorrow in payload else "unavailable", reply.lower())
                    self.assertNotIn("nothing scheduled", reply.lower())
                    self.assertNotIn("private failure", reply)

    def test_complete_feeds_respect_local_midnight(self):
        for source in ("JSON", "PATH"):
            for payload in ("[]", f"[{self.tomorrow}]"):
                reply, meta = self.configured_reply(source, payload)
                self.assertTrue(meta["provider_available"])
                self.assertIn("Nothing scheduled", reply)
            reply, meta = self.configured_reply(source, f"[{self.today}, {self.tomorrow}]")
            self.assertTrue(meta["provider_available"])
            self.assertIn("8:00 PM: Show", reply)
            self.assertNotIn("Later", reply)

    def test_partial_and_unavailable_coverage_with_reminders(self):
        create_reminder(
            self.conn, principal_id="owner-1", channel="test", delivery_target="fixture",
            message="Pack gear", due_at=self.now.timestamp() + 3600,
        )
        for source in ("JSON", "PATH"):
            reply, meta = self.configured_reply(source, f'[{self.today}, {{"start":"invalid"}}]')
            self.assertFalse(meta["provider_available"])
            self.assertIn("incomplete", reply.lower())
            self.assertIn("Show", reply)
            self.assertIn("Pack gear (reminder)", reply)
            reply, meta = self.configured_reply(source, '{"error":"private failure"}')
            self.assertFalse(meta["provider_available"])
            self.assertIn("unavailable", reply.lower())
            self.assertIn("Pack gear (reminder)", reply)
            self.assertNotIn("private failure", reply)

    def test_invalid_inline_feed_takes_precedence_over_valid_file(self):
        path = self.db_path.with_suffix(".json")
        path.write_text("[]", encoding="utf-8")
        self.addCleanup(path.unlink)
        with mock.patch.dict(os.environ, {"ANDREA_CALENDAR_EVENTS_PATH": str(path)}):
            for payload in ("broken", "", "  "):
                reply, meta = self.configured_reply("JSON", payload)
                self.assertFalse(meta["provider_available"])
                self.assertIn("unavailable", reply.lower())

    def test_blank_missing_and_deep_feeds(self):
        for source in ("JSON", "PATH"):
            for payload in ("", "  ", "[" * 100000 + "]" * 100000):
                reply, meta = self.configured_reply(source, payload)
                self.assertFalse(meta["provider_available"])
                self.assertIn("unavailable", reply)
        for path in (" ", str(self.db_path.with_suffix(".missing"))):
            with mock.patch.dict(os.environ, {"ANDREA_CALENDAR_EVENTS_PATH": path}), mock.patch(
                "services.andrea_sync.backends.calendar_service._load_events_from_macos_calendar"
            ) as mac:
                mac.return_value = ([], True)
                reply, meta = build_today_schedule_reply(self.conn, principal_id="owner-1")
                mac.assert_not_called()
                self.assertIn("unavailable", reply)

    def test_local_day_before_limit_and_principal_scope(self):
        midnight = self.now.timestamp() - 9 * 3600
        for i in range(12):
            self.reminder("Old", midnight - i - 1)
        self.reminder("First", midnight)
        self.reminder("Other", midnight, principal="other")
        self.reminder("Done", midnight, status="delivered")
        self.reminder("Tomorrow", midnight + 86400)
        reply, meta = self.configured_reply("JSON", "[]")
        self.assertEqual(meta["reminder_event_count"], 1)
        self.assertIn("First (reminder)", reply)

    def reminder(self, message, due, principal="owner-1", status="scheduled"):
        create_reminder(self.conn, principal_id=principal, channel="test", delivery_target="fixture",
                        message=message, due_at=due, status=status)

    def test_fall_back_late_reminder(self):
        self.now = dt.datetime(2026, 11, 1, 5, tzinfo=dt.timezone.utc)
        self.reminder("Late", self.now.timestamp() + 24.5 * 3600, status="awaiting_delivery_channel")
        reply, _ = self.configured_reply("JSON", "[]")
        self.assertIn("11:30 PM: Late", reply)

    def test_overlap_and_endpoint_dates(self):
        for source in ("JSON", "PATH"):
            reply, meta = self.configured_reply(source, """[
                {"title":"Overnight","start":"2026-01-04T22:00","end":"2026-01-05T02:00"},
                {"title":"Trip","start":"2026-01-03","end":"2026-01-07"},
                {"title":"Ended","start":"2026-01-04","end":"2026-01-05"},
                {"title":"Late","start":"2026-01-05T23:00","end":"2026-01-06T01:00"}
            ]""")
            self.assertEqual(meta["calendar_event_count"], 3)
            self.assertNotIn("Ended", reply)
            self.assertIn("2026-01-04 10:00 PM to 2026-01-05 2:00 AM: Overnight", reply)
            self.assertIn("2026-01-03 12:00 AM to 2026-01-07 12:00 AM: Trip", reply)
            self.assertIn("2026-01-06 1:00 AM: Late", reply)

    def test_invalid_zone_stops_before_provider(self):
        with mock.patch.object(subprocess, "run") as run, mock.patch.object(sys, "platform", "darwin"):
            for zone in ("Bad/Zone", "../private"):
                reply, meta = build_today_schedule_reply(self.conn, principal_id="owner-1", timezone_name=zone)
                self.assertFalse(meta["provider_available"])
                self.assertIn("unavailable", reply)
                self.assertNotIn(zone, reply)
            run.assert_not_called()

    def test_mock_adapter_uses_chicago_fall_back_bounds(self):
        with mock.patch.object(subprocess, "run") as run, mock.patch.object(sys, "platform", "darwin"):
            run.return_value = subprocess.CompletedProcess([], 0, stdout="[]")
            reply, meta = build_today_schedule_reply(
                self.conn, principal_id="owner-1", timezone_name="America/Chicago",
                now=dt.datetime(2026, 11, 1, 12, tzinfo=dt.timezone.utc),
            )
            self.assertTrue(meta["provider_available"])
            script = run.call_args.args[0][-1]
            for day, hour in ((1, 5), (2, 6)):
                instant = dt.datetime(2026, 11, day, hour, tzinfo=dt.timezone.utc)
                self.assertIn(f"new Date({int(instant.timestamp() * 1000)})", script)
            self.assertNotIn("America/Chicago", script)
            self.assertIn("endDate > start", script)
            self.assertLess(script.index("startDate < end"), script.index("ev.summary()"))

    def test_bad_end_cannot_rule_out_carry_over(self):
        for source in ("JSON", "PATH"):
            reply, meta = self.configured_reply(
                source, '[{"start":"2026-01-04","end":"bad"},{"start":"2026-01-05","title":"Show","end":"2026-01-04"}]'
            )
            self.assertFalse(meta["provider_available"])
            self.assertIn("incomplete", reply)
            self.assertIn("Show", reply)
            reply, _ = self.configured_reply(source, '[{"start":"2026-01-04","end":"bad"}]')
            self.assertIn("incomplete", reply)
