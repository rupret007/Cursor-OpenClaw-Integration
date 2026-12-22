"""Linux bobserver has no macOS Calendar and no Google credentials wired into
the Sync stack. A schedule ask must say the calendar is unavailable, never an
invented empty day, and must never shell out to osascript on this platform.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services.andrea_sync.backends.calendar_service import build_schedule_reply, build_today_schedule_reply
from services.andrea_sync.store import connect, create_reminder, migrate


class TestCalendarUnavailableOnLinux(unittest.TestCase):
    def setUp(self) -> None:
        self.assertNotEqual(sys.platform, "darwin", "this suite assumes a non-macOS host")
        self.enterContext(mock.patch.object(os, "environ", {"ANDREA_CALENDAR_OWNER_PRINCIPAL_ID": "owner-1"}))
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

    def schedule_reply(self, question, payload, instant="2026-01-06T04:00:00Z", *, principal="owner-1"):
        from services.andrea_sync.backends import calendar_service
        from services.andrea_sync.intents import classify_intent_envelope
        from services.andrea_sync.server import SyncServer

        envelope = classify_intent_envelope(question)
        self.assertEqual(envelope.protected_category, "calendar")
        self.assertEqual([i.action for i in envelope.intents], ["get_schedule_today"])
        server = mock.Mock(spec=SyncServer)
        server._task_principal_id.return_value = principal
        server._task_timezone_name.return_value = "America/Chicago"
        server.with_lock.side_effect = lambda fn: fn(self.conn)
        now = dt.datetime.fromisoformat(instant)
        with mock.patch.dict(os.environ, ANDREA_CALENDAR_EVENTS_JSON=payload), mock.patch.object(
            calendar_service, "_local_now", side_effect=lambda tz: now.astimezone(tz)
        ), mock.patch.object(calendar_service, "_load_events_from_macos_calendar") as mac:
            reply = SyncServer._direct_intent_bundle_reply(server, "fixture", envelope)
            mac.assert_not_called()
        return reply

    def test_calendar_alias_keeps_requested_local_day(self):
        for ask in ("What's on my calendar tomorrow?", "What’s on my calendar for tomorrow?",
                    "What do I have on my calendar tomorrow?"):
            with self.subTest(ask=ask):
                reply = self.schedule_reply(ask, "[]")
                self.assertIn("Tomorrow, 2026-01-06", reply)

    def test_task_schedule_cannot_borrow_a_stale_or_host_zone(self):
        from services.andrea_sync.backends import calendar_service
        from services.andrea_sync.intents import classify_intent_envelope
        from services.andrea_sync.server import SyncServer

        server = object.__new__(SyncServer)
        server._task_principal_id = lambda _: "owner-1"
        server.with_lock = lambda read: read(self.conn)
        ask = classify_intent_envelope("What's on my schedule tomorrow?")
        for prefs in ({}, {"timezone": None, "time_zone": "America/Chicago"},
                      {"timezone": "", "time_zone": "UTC"}, {"timezone": "localtime"},
                      {"timezone": "CST"}, {"timezone": "Unknown/Zone"}):
            with self.subTest(prefs=prefs), mock.patch.dict(os.environ, TZ="UTC"), mock.patch.object(
                calendar_service, "_load_events_from_env", return_value=([], True)
            ) as feed, mock.patch.object(calendar_service, "_load_events_from_macos_calendar") as mac:
                server._principal_preferences = lambda _: prefs
                reply = server._direct_intent_bundle_reply("fixture", ask)
                feed.assert_not_called()
                mac.assert_not_called()
                self.assertIn("time zone", reply)

    def test_handler_distinguishes_local_days_and_principals(self):
        feed = json.dumps([
            {"principal_id": "owner-1", "title": "Early show", "start": "2026-01-05T15:00"},
            {"principal_id": "owner-1", "title": "Overnight set", "start": "2026-01-05T23:00", "end": "2026-01-06T01:00"},
            {"title": "Late show", "start": "2026-01-06T20:00", "principal_id": "owner-1"},
            {"title": "Other show", "start": "2026-01-06T20:00", "principal_id": "other"},
        ])
        due = dt.datetime.fromisoformat("2026-01-06T06:00:00Z").timestamp()
        self.reminder("Load gear", due)
        self.reminder("Other reminder", due, principal="other")
        today = self.schedule_reply("What do I have today?", feed)
        tomorrow = self.schedule_reply("What's on my schedule tomorrow?", feed)
        self.assertEqual(today.splitlines()[0], "Today, 2026-01-05 (00:00–24:00 America/Chicago)")
        self.assertEqual(tomorrow.splitlines()[0], "Tomorrow, 2026-01-06 (00:00–24:00 America/Chicago)")
        self.assertIn("Early show", today)
        self.assertNotIn("Late show", today)
        self.assertNotIn("Load gear", today)
        self.assertIn("Late show", tomorrow)
        self.assertIn("Load gear (reminder)", tomorrow)
        self.assertNotIn("Other", tomorrow)
        self.assertNotIn("Early show", tomorrow)
        for reply in (today, tomorrow):
            self.assertEqual(reply.count("Overnight set"), 1)
            self.assertIn("2026-01-05 11:00 PM to 2026-01-06 1:00 AM", reply)

    def test_handler_tomorrow_ends_at_local_midnight_across_dst(self):
        for now, day, boundary in (
            ("2026-03-08T04:00:00Z", "2026-03-08", "2026-03-09T05:00:00Z"),
            ("2026-11-01T04:00:00Z", "2026-11-01", "2026-11-02T06:00:00Z"),
        ):
            with self.subTest(day=day):
                end = dt.datetime.fromisoformat(boundary).timestamp()
                self.reminder("Last minute", end - 60)
                self.reminder("Next day", end)
                reply = self.schedule_reply("What do I have tomorrow?", "[]", now)
                self.assertEqual(reply.splitlines()[0], f"Tomorrow, {day} (00:00–24:00 America/Chicago)")
                self.assertIn("Last minute", reply)
                self.assertNotIn("Next day", reply)

    def test_repeated_hour_orders_reminder_and_events_by_instant(self):
        self.reminder("Call", dt.datetime.fromisoformat("2026-11-01T07:01Z").timestamp())
        feed = json.dumps([
            {"title": "Second", "start": "2026-11-01T01:15:00-06:00"},
            {"title": "First", "start": "2026-11-01T01:15:00-05:00"},
            {"title": "Cross", "start": "2026-11-01T01:58:00-05:00",
             "end": "2026-11-01T01:02:00-06:00"},
        ])
        reply = self.schedule_reply("What do I have tomorrow morning?", feed, "2026-11-01T04:00Z")
        self.assertLess(reply.index("First"), reply.index("Cross"))
        self.assertLess(reply.index("Cross"), reply.index("Call"))
        self.assertLess(reply.index("Call"), reply.index("Second"))
        self.assertIn("1:58 AM CDT -0500 to 1:02 AM CST -0600", reply)
        self.assertIn("1:01 AM CST -0600: Call (reminder)", reply)

    def test_spring_afternoon_includes_overlap_and_scoped_reminders(self):
        # March 7 at 23:35 Chicago. The host UTC date is already March 8.
        self.reminder("Confirm room", dt.datetime.fromisoformat("2026-03-08T13:00-05:00").timestamp())
        self.reminder("Foreign reminder", dt.datetime.fromisoformat("2026-03-08T14:00-05:00").timestamp(),
                      principal="other")
        self.reminder("At cutoff", dt.datetime.fromisoformat("2026-03-08T18:00-05:00").timestamp())
        reply = self.schedule_reply(
            "What do I have tomorrow afternoon?",
            json.dumps([
                {"principal_id": "owner-1", "title": "Carry", "start": "2026-03-08T11:45", "end": "2026-03-08T12:15"},
                {"principal_id": "owner-1", "title": "Ends noon", "start": "2026-03-08T11:30", "end": "2026-03-08T12:00"},
                {"principal_id": "owner-1", "title": "Evening", "start": "2026-03-08T18:00"},
                {"principal_id": "other", "title": "Foreign event", "start": "2026-03-08T15:00"},
            ]), instant="2026-03-08T05:35:00Z",
        )
        self.assertIn("2026-03-08 (12:00–18:00 America/Chicago)", reply)
        self.assertIn("11:45 AM to 12:15 PM: Carry", reply)
        self.assertIn("1:00 PM: Confirm room (reminder)", reply)
        self.assertEqual(reply.count("\n- "), 2)
        for excluded in ("Foreign", "cutoff", "Ends noon", "Evening"):
            self.assertNotIn(excluded, reply)

    def test_unavailable_morning_retains_reminder_without_claiming_availability(self):
        self.reminder("Check room", self.now.timestamp())
        reply = self.schedule_reply("What do I have this morning?", "broken", instant=self.now.isoformat())
        self.assertIn("Calendar coverage is unknown", reply)
        self.assertIn("9:00 AM: Check room (reminder)", reply)
        self.assertNotRegex(reply.lower(), r"\b(free|open|nothing scheduled)\b")

    def test_busy_window_counts_hidden_items_after_scope_and_time_filters(self):
        due = self.now.timestamp()
        for i in range(15):
            self.reminder(f"Task {i:02}", due + i * 60)
        self.reminder("Other", due, principal="other")
        self.reminder("Later day", due + 86400)
        self.reminder("Cancelled", due, status="cancelled")
        self.reminder("Blank fixture", due - 60)
        self.conn.execute("UPDATE reminders SET message = ? WHERE message = ?", ("   ", "Blank fixture"))
        reply, meta = self.configured_reply("JSON", '[{"title":"Early","start":"2026-01-05T08:00"}]')
        self.assertEqual(meta["reminder_event_count"], 15)
        self.assertEqual(meta["calendar_event_count"], 1)
        self.assertIn("Early", reply)
        self.assertIn("Task 06", reply)
        self.assertIn("Plus 8 more items in this window.", reply)
        for excluded in ("Task 07", "Task 14", "Cancelled", "Other", "Later day"):
            self.assertNotIn(excluded, reply)

    def test_busy_unavailable_window_counts_only_known_reminders(self):
        for i in range(13):
            self.reminder(f"Task {i:02}", self.now.timestamp() + i * 60)
        reply, meta = self.configured_reply("JSON", "broken")
        self.assertFalse(meta["provider_available"])
        self.assertIn("coverage is unknown", reply)
        self.assertIn("Plus 5 more items in this window.", reply)
        self.assertEqual(meta["reminder_event_count"], 13)

    def test_handler_dayparts(self):
        feed = json.dumps([
            {"title": "Breakfast", "start": "2026-01-05T09:00"},
            {"title": "Lunch", "start": "2026-01-05T12:00"},
            {"title": "Dinner", "start": "2026-01-05T18:00"},
        ])
        for window, hours, title in (
            ("this morning", "00:00–12:00", "Breakfast"),
            ("this afternoon", "12:00–18:00", "Lunch"),
            ("this night", "18:00–24:00", "Dinner"),
            ("tonight", "18:00–24:00", "Dinner"),
            ("this evening", "18:00–24:00", "Dinner"),
        ):
            reply = self.schedule_reply(f"What do I have {window}?", feed)
            self.assertEqual(reply.splitlines()[0], f"{window.capitalize()}, 2026-01-05 ({hours} America/Chicago)")
            self.assertIn(title, reply)
            self.assertEqual(reply.count("\n- "), 1)

    def test_handler_tomorrow_afternoon_empty_window(self):
        reply = self.schedule_reply(
            "What do I have tomorrow afternoon?",
            '[{"title":"Morning show","start":"2026-01-06T11:00"}]',
        )
        self.assertEqual(reply, "Tomorrow afternoon, 2026-01-06 (12:00–18:00 America/Chicago)\n"
                                "Nothing scheduled on your calendar.")

    def test_handler_clarifies_before_lookup(self):
        with mock.patch("services.andrea_sync.backends.calendar_service._load_events_from_env") as feed:
            for question, expected in (
                ("What's on my schedule on Friday?", "Which Friday do you mean? Please give the date."),
                ("My agenda at 3pm?", "Which date should I check at 3pm?"),
            ):
                self.assertEqual(self.schedule_reply(question, "[]"), expected)
            feed.assert_not_called()

    def test_handler_broken_tomorrow_feed(self):
        self.reminder("Load gear", dt.datetime.fromisoformat("2026-01-06T08:00:00Z").timestamp())
        reply = self.schedule_reply("What do I have tomorrow?", "broken")
        self.assertEqual(reply.splitlines()[0], "Tomorrow, 2026-01-06 (00:00–24:00 America/Chicago)")
        self.assertIn("coverage is unknown", reply)
        self.assertIn("Load gear (reminder)", reply)
        self.assertNotIn("Nothing scheduled", reply)

    def test_partial_window_never_reads_an_unrequested_day(self):
        with mock.patch("services.andrea_sync.backends.calendar_service._load_events_from_env") as feed:
            for question in (
                "My agenda for tomorrow at 9",
                "What do I have tomorrow and Friday?",
                "What's on my schedule for tomorrow and what do I have tonight?",
                "My agenda for December 23",
                "What's on the agenda next week?",
                "What do I have at noon tomorrow?",
                "My agenda for the day after tomorrow",
            ):
                with self.subTest(question=question):
                    self.assertEqual(self.schedule_reply(question, "[]"), "Which date and time range should I check?")
            feed.assert_not_called()

    def test_trailing_dates_and_weekday_details(self):
        with mock.patch("services.andrea_sync.backends.calendar_service._load_events_from_env") as feed:
            for tail in ("tomorrow December 23", "today on the 23rd", "today or Jan 2",
                         "today at home and tomorrow", "today through the twenty-first"):
                with self.subTest(tail=tail):
                    self.assertEqual(self.schedule_reply(f"My agenda for {tail}?", "[]"),
                                     "Which date and time range should I check?")
            for target in ("Friday afternoon", "this Friday night", "next Friday morning"):
                reply = self.schedule_reply(f"What do I have {target}?", "[]")
                self.assertIn(target, reply)
                self.assertIn("date", reply)
            feed.assert_not_called()

    def test_worded_time_qualifiers_never_expand_to_a_whole_day(self):
        from services.andrea_sync.backends import calendar_service

        with mock.patch.object(calendar_service, "_load_events_from_env", return_value=([], True)) as feed, \
             mock.patch.object(calendar_service, "_load_window_reminders", return_value=[]) as reminders:
            for tail in ("tomorrow at eleven", "today around nine", "tomorrow from nine to five",
                         "today by lunch", "today in an hour", "today for the rest of the day",
                         "tomorrow at home after dinner", "tomorrow morning at eight please"):
                with self.subTest(tail=tail):
                    self.assertEqual(self.schedule_reply(f"What do I have {tail}?", "[]"),
                                     "Which date and time range should I check?")
            feed.assert_not_called()
            reminders.assert_not_called()

    def test_non_date_suffix_does_not_filter_or_echo(self):
        for suffix in ("at home", "at the office", "this is urgent"):
            reply = self.schedule_reply(f"What do I have today {suffix}?", "[]")
            self.assertIn("Nothing scheduled", reply)
            self.assertNotIn(suffix, reply)

    def test_mixed_feed_scopes_before_window_filtering(self):
        rows = [{"title": name, "principal_id": key, "start": "2026-01-05T10:00"}
                for name, key in (("Alpha", " owner-1 "), ("Beta", "other"))]
        rows.append({"title": "Unassigned", "start": "2026-01-05T11:00"})
        for principal, own, foreign in (("owner-1", "Alpha", "Beta"), ("other", "Beta", "Alpha")):
            reply = self.schedule_reply("My agenda today", json.dumps(rows), principal=principal)
            self.assertIn(own, reply)
            self.assertIn("incomplete", reply)
            self.assertNotIn(foreign, reply)
            self.assertNotIn("Unassigned", reply)

    def test_invalid_or_foreign_scope_cannot_establish_coverage(self):
        for key in (None, "", "  ", 1, False, [], {}, "other"):
            row = {"title": "Hidden", "principal_id": key, "start": "2026-01-05T10:00"}
            reply = self.schedule_reply("My agenda today", json.dumps([row]))
            self.assertIn("coverage is unknown", reply)
            self.assertNotIn("Hidden", reply)
            self.assertNotIn("Nothing scheduled", reply)

    def test_missing_principal_skips_lookup(self):
        with mock.patch("services.andrea_sync.backends.calendar_service._load_events_from_env") as feed:
            for principal in ("", "  ", None):
                self.assertIn("unavailable", self.schedule_reply("My agenda today", "[]", principal=principal))
            feed.assert_not_called()

    def test_invalid_tag_cannot_enable_implicit_ownership(self):
        payload = json.dumps([
            {"title": "Unassigned", "start": "2026-01-05T10:00"},
            {"title": "Malformed", "principal_id": None, "start": "bad"},
        ])
        reply = self.schedule_reply("My agenda today", payload)
        self.assertIn("coverage is unknown", reply)
        self.assertNotIn("Unassigned", reply)
        self.assertNotIn("Malformed", reply)

    def test_unbound_local_calendar_cannot_supply_titles(self):
        from services.andrea_sync.backends.calendar_service import CalendarEvent

        event = CalendarEvent(title="Local private event", start_at=self.now)
        with mock.patch("services.andrea_sync.backends.calendar_service._load_events_from_macos_calendar",
                        return_value=([event], True)), mock.patch.dict(os.environ, ANDREA_CALENDAR_OWNER_PRINCIPAL_ID=""):
            reply, meta = build_today_schedule_reply(
                self.conn, principal_id="owner-1", timezone_name="America/Chicago", now=self.now
            )
        self.assertFalse(meta["provider_available"])
        self.assertNotIn("Local private event", reply)
        self.assertIn("coverage is unknown", reply)

    def test_untagged_feed_needs_an_explicit_owner_even_when_empty(self):
        for payload in ("[]", "[" + self.today + "]"):
            for principal, owner in (("other", "owner-1"), ("owner-1", "")):
                with mock.patch.dict(os.environ, ANDREA_CALENDAR_OWNER_PRINCIPAL_ID=owner):
                    answer = self.schedule_reply("My agenda today", payload, principal=principal)
                    self.assertNotIn("Show", answer)
                    self.assertNotIn("Nothing scheduled", answer)
                    self.assertIn("coverage is unknown", answer)

    def test_only_bound_owner_can_start_local_adapter(self):
        with mock.patch("services.andrea_sync.backends.calendar_service._load_events_from_macos_calendar",
                        return_value=([], True)) as mac:
            _, meta = build_today_schedule_reply(self.conn, principal_id="other", now=self.now)
            mac.assert_not_called()
            self.assertFalse(meta["provider_available"])

    def test_foreign_date_errors_do_not_change_owner_coverage(self):
        own = {"title": "Practice", "principal_id": "owner-1", "start": "2026-01-05T13:00"}
        for question in ("My agenda today", "My agenda tomorrow"):
            expected = self.schedule_reply(question, json.dumps([own]))
            for bad in ({"start": "bad"}, {"end": "bad"}, {"end": "2026-01-04T00:00"}):
                with self.subTest(question=question, bad=bad):
                    other = dict(own, title="Private", principal_id="other", **bad)
                    self.assertEqual(self.schedule_reply(question, json.dumps([other, own])), expected)
                    same_owner = dict(other, principal_id="owner-1")
                    self.assertIn("incomplete", self.schedule_reply(question, json.dumps([same_owner, own])))

    def test_wrong_scope_cannot_turn_untagged_rows_into_owner_events(self):
        rows = [{"title": "Untagged", "start": "2026-01-05T12:00"},
                {"title": "Foreign", "principal_id": "other", "start": "bad"}]
        reply = self.schedule_reply("My agenda today", json.dumps(rows))
        self.assertIn("coverage is unknown", reply)
        self.assertNotIn("Untagged", reply)
        self.assertNotIn("Foreign", reply)

    def test_invalid_window_and_skipped_date_stop_before_read(self):
        for target in (None, [], "tomorrow"):
            with self.subTest(target=target), mock.patch(
                "services.andrea_sync.backends.calendar_service._load_events_from_env"
            ) as feed, mock.patch(
                "services.andrea_sync.backends.calendar_service._load_window_reminders"
            ) as reminders:
                reply, meta = build_schedule_reply(
                    self.conn, principal_id="owner-1", window=target,
                    timezone_name="Pacific/Apia", now=dt.datetime.fromisoformat("2011-12-29T22:00:00Z"),
                )
                self.assertFalse(meta["provider_available"])
                self.assertIn("?", reply)
                feed.assert_not_called()
                reminders.assert_not_called()

    def test_midnight_transition_windows_use_real_instants(self):
        for date, hours, label in (("2025-03-09", 23, "01:00"), ("2025-11-02", 25, "00:00")):
            with self.subTest(date=date), mock.patch(
                "services.andrea_sync.backends.calendar_service._load_events_from_env", return_value=None
            ), mock.patch(
                "services.andrea_sync.backends.calendar_service._load_events_from_macos_calendar",
                return_value=([], True),
            ) as adapter:
                reply, _ = build_schedule_reply(
                    self.conn, principal_id="owner-1", window="today", timezone_name="America/Havana",
                    now=dt.datetime.fromisoformat(date + "T17:00:00Z"),
                )
                bounds = adapter.call_args.kwargs
                self.assertEqual(bounds["end"].timestamp() - bounds["start"].timestamp(), hours * 3600)
                self.assertIn(f"({label}–24:00", reply)

    def test_other_valid_rows_do_not_change_a_principals_answer(self):
        own = {"title": "Practice", "principal_id": "owner-1", "start": "2026-01-05T13:00"}
        other = {"title": "Private", "principal_id": "other", "start": "2026-01-05T15:00"}
        for question in ("My agenda today", "My agenda tomorrow"):
            self.assertEqual(self.schedule_reply(question, json.dumps([own])),
                             self.schedule_reply(question, json.dumps([own, other])))


def test_naive_transition_times_cannot_prove_a_free_day():
    from services.andrea_sync.backends import calendar_service as cal
    zone = cal._resolve_timezone("America/Chicago")
    for value in ["2026-03-08T02:15:00", "2026-11-01T01:30:00"]:
        events, complete = cal._load_events_from_json_value([{"start":value}], tz=zone)
        assert not complete and not events
    assert cal._parse_iso_datetime("2026-11-01T02:15:00", tz=zone) is not None


def test_explicit_folds_sort_by_instant_with_one_overnight_carry(tmp_path, monkeypatch):
    import json
    from services.andrea_sync.backends import calendar_service as cal
    from contextlib import closing
    monkeypatch.setenv("ANDREA_CALENDAR_OWNER_PRINCIPAL_ID", "owner-a")
    monkeypatch.setenv("ANDREA_CALENDAR_EVENTS_JSON", json.dumps([
        {"title":"late-fold", "start":"2026-11-01T01:05:00-06:00"},
        {"title":"early-fold", "start":"2026-11-01T01:55:00-05:00"},
        {"title":"carry", "start":"2026-10-31T22:00:00-05:00", "end":"2026-11-02T03:00:00-06:00"},
        {"title":"excluded", "start":"2026-11-02T00:00:00-06:00"},
    ]))
    with closing(connect(tmp_path / 'calendar.db')) as conn:
        migrate(conn)
        response, meta = cal.build_today_schedule_reply(conn, principal_id="owner-a",
            timezone_name="America/Chicago", now=dt.datetime.fromisoformat("2026-11-01T12:00:00Z"))
        assert meta["calendar_event_count"] == 3 and response.count("carry") == 1
        assert "excluded" not in response
        assert response.index("early-fold") < response.index("late-fold")
        assert "CDT" in response and "CST" in response
