"""Synthetic private calendar follow-ups. No model or transport required."""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from unittest.mock import Mock, patch

import pytest

from services.andrea_sync.backends import calendar_service as calendar

NOW = dt.datetime.fromisoformat("2026-03-08T05:59:00Z")


def test_naive_clock_cannot_select_the_host_day():
    with patch.object(calendar, "_load_events_from_env", return_value=([], False)) as feed, patch.object(
        calendar, "_load_window_reminders", return_value=([], 0)
    ) as reminders:
        reply, meta = calendar.build_schedule_reply(
            Mock(), principal_id="owner", timezone_name="America/Chicago",
            window="tomorrow morning", now=NOW.replace(tzinfo=None),
        )
        feed.assert_not_called()
        reminders.assert_not_called()
        assert not meta["provider_available"] and "time" in reply.lower()

@pytest.fixture
def host():
    from services.andrea_sync.backends.calendar_followup import CalendarScope, CalendarFollowup

    scope = CalendarScope("owner", "account", "telegram", "private", "q1", "r1", "America/Chicago")
    current = Mock(return_value=scope)
    clock = Mock(return_value=NOW)
    return CalendarFollowup(current, clock), current, clock


@pytest.mark.parametrize("field", ["principal", "account", "channel", "session", "question",
                                   "grant_revision", "zone", None])
def test_scope_must_still_match(host, field):
    follow, current, _ = host
    assert follow.ask("morning")
    scope = current.return_value
    current.return_value = replace(scope, **{field: "UTC"}) if field else None
    with patch("services.andrea_sync.backends.calendar_followup.build_schedule_reply") as read:
        assert follow.answer(None, "today") is None
        current.return_value = scope
        assert follow.answer(None, "today") is None
        read.assert_not_called()


@pytest.mark.parametrize("change", [-1, 60, 300, None])
def test_no_time_travel_or_rollover(host, change):
    follow, _, clock = host
    if change == 300:
        clock.return_value = NOW - dt.timedelta(hours=1)
    assert follow.ask("afternoon")
    clock.return_value = (clock.return_value + dt.timedelta(seconds=change)
                          if change is not None else NOW.replace(tzinfo=None))
    assert follow.answer(None, "tomorrow") is None


def test_invalid_scope_and_period(host):
    follow, current, _ = host
    scope = current.return_value
    for bad in (None, replace(scope, zone=" "), replace(scope, zone="Missing/Zone"),
                replace(scope, session=""), replace(scope, principal=" owner")):
        current.return_value = bad
        assert follow.ask("morning") is None
    current.return_value = scope
    assert follow.ask("send") is None
    assert follow.ask("morning")
    assert follow.answer(None, {"day": "today", "principal": "other"}) is None
    assert follow.answer(None, "today") is None


def test_restart_cannot_resume(host):
    follow, current, clock = host
    assert follow.ask("morning")
    restarted = type(follow)(current, clock)
    assert restarted.answer(None, "today") is None


@pytest.mark.parametrize("change", ["revoked", "rollover", "superseded"])
def test_drop_inflight_result(host, change):
    follow, current, clock = host
    assert follow.ask("morning")

    def read(*args, **kwargs):
        if change == "revoked":
            current.return_value = None
        elif change == "rollover":
            clock.return_value = NOW + dt.timedelta(minutes=1)
        else:
            assert follow.ask("afternoon")
        return "discard this", {}

    with patch("services.andrea_sync.backends.calendar_followup.build_schedule_reply", read):
        assert follow.answer(None, "today") is None


def test_concurrent_replies_read_once(host):
    follow, _, _ = host
    assert follow.ask("afternoon")
    with patch("services.andrea_sync.backends.calendar_followup.build_schedule_reply",
               return_value=("ok", {})) as read, ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda _: follow.answer(None, "tomorrow"), range(16)))
        assert answers.count(("ok", {})) == 1
        read.assert_called_once_with(None, principal_id="owner", window="tomorrow afternoon",
                                     timezone_name="America/Chicago", now=NOW)


def test_provider_error_consumes_question(host):
    follow, _, _ = host
    assert follow.ask("morning")
    with patch("services.andrea_sync.backends.calendar_followup.build_schedule_reply",
               side_effect=OSError) as read:
        with pytest.raises(OSError):
            follow.answer(None, "tomorrow")
        assert follow.answer(None, "tomorrow") is None
        read.assert_called_once()


def test_calendar_and_partial_coverage(host, tmp_path, monkeypatch):
    from services.andrea_sync.store import connect, create_reminder, migrate

    follow, current, _ = host
    conn = connect(tmp_path / "synthetic.db")
    try:
        migrate(conn)
        create_reminder(conn, principal_id="owner", channel="test", delivery_target="fixture",
                        message="Known reminder",
                        due_at=dt.datetime.fromisoformat("2026-03-08T09:00-05:00").timestamp())
        conn.execute("PRAGMA query_only=ON")
        monkeypatch.setenv("ANDREA_CALENDAR_EVENTS_JSON", '['
            '{"principal_id":"owner","title":"Overlap","start":"2026-03-08T11:30","end":"2026-03-08T12:20"},'
            '{"principal_id":"other","title":"Foreign","start":"2026-03-08T14:00"}]')
        assert follow.ask("afternoon")
        text, meta = follow.answer(conn, "tomorrow")
        assert "Overlap" in text and "Foreign" not in text and "Known reminder" not in text
        assert meta["calendar_event_count"] == 1
        current.return_value = replace(current.return_value, question="q2")
        monkeypatch.setenv("ANDREA_CALENDAR_EVENTS_JSON", "unavailable")
        assert "Which day" in follow.ask("morning")
        text, meta = follow.answer(conn, "tomorrow")
        assert "coverage is unknown" in text and "9:00 AM: Known reminder" in text
        assert not meta["provider_available"]
        assert all(word not in text.lower() for word in ("free", "open", "nothing scheduled"))
    finally:
        conn.close()


def test_late_ask_cannot_overwrite_more_recent_question(host):
    follow, current, _ = host

    def slow_check():
        current.side_effect = None
        assert follow.ask("afternoon")
        return current.return_value

    current.side_effect = slow_check
    assert follow.ask("morning") is None
    with patch("services.andrea_sync.backends.calendar_followup.build_schedule_reply") as read:
        follow.answer(None, "today")
        assert read.call_args.kwargs["window"] == "today afternoon"


def test_dst_repeated_hour_uses_elapsed_time(host):
    follow, _, clock = host
    clock.return_value = dt.datetime.fromisoformat("2026-11-01T01:59:00-05:00")
    assert follow.ask("morning")
    clock.return_value = dt.datetime.fromisoformat("2026-11-01T01:01:00-06:00")
    with patch("services.andrea_sync.backends.calendar_followup.build_schedule_reply") as read:
        follow.answer(None, "today")
        read.assert_called_once()
