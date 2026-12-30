"""Synthetic direct-intent clock regressions. Never consult the machine clock."""
import datetime as dt
from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from services.andrea_sync import server


def answer(preferences, question="What time is it?", stamp="2026-12-21T01:15Z", task="first"):
    instant = dt.datetime.fromisoformat(stamp)

    class Frozen(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.replace(tzinfo=None)

    stub = SimpleNamespace(_principal_preferences=preferences)
    envelope = server.classify_intent_envelope(question)
    assert "get_time" in [intent.action for intent in envelope.intents]
    with patch.object(server, "dt", SimpleNamespace(datetime=Frozen)):
        return server.SyncServer._direct_intent_bundle_reply(stub, task, envelope)


@pytest.mark.parametrize("stamp,zone,expected", [
    ("2026-12-21T01:15Z", "America/Chicago", "2026-12-20 7:15 PM CST -0600"),
    ("2026-12-21T20:30Z", "Asia/Tokyo", "2026-12-22 5:30 AM JST +0900"),
    ("2026-03-08T07:59Z", "America/Chicago", "2026-03-08 1:59 AM CST -0600"),
    ("2026-03-08T08:00Z", "America/Chicago", "2026-03-08 3:00 AM CDT -0500"),
    ("2026-11-01T06:30Z", "America/Chicago", "2026-11-01 1:30 AM CDT -0500"),
    ("2026-11-01T07:30Z", "America/Chicago", "2026-11-01 1:30 AM CST -0600"),
    ("2026-12-21T01:15Z", "UTC", "2026-12-21 1:15 AM UTC +0000"),
])
def test_local_date_and_offset(stamp, zone, expected):
    prefs = Mock(return_value={"timezone": zone})
    assert expected in answer(prefs, stamp=stamp)
    prefs.assert_called_once_with("first")


def test_task_isolation_and_revocation():
    zones = {"first": {"timezone": "Asia/Tokyo"}, "second": {"time_zone": "UTC"}}
    assert "JST" in answer(zones.get)
    assert "UTC" in answer(zones.get, task="second")
    zones.clear()
    assert "time zone" in answer(zones.get)


@pytest.mark.parametrize("zone", ["", None, "Invalid/Zone", "../UTC", "localtime", "CST", 12])
def test_missing_or_unsafe_zone_is_not_the_host(zone, monkeypatch):
    monkeypatch.setenv("TZ", "UTC")
    assert "time zone" in answer(lambda _: {"timezone": zone})


@pytest.mark.parametrize("text", [
    "What time is it in Tokyo?", "In Tokyo, what time is it?", "Current time in Paris or UTC?",
])
def test_place_requests_never_default_to_personal_time(text):
    prefs = Mock(return_value={"timezone": "America/Chicago"})
    assert "time zone" in answer(prefs, text)
    prefs.assert_not_called()


def test_explicit_utc_needs_no_profile():
    prefs = Mock()
    assert "1:15 AM UTC +0000" in answer(prefs, "Current time in UTC?")
    prefs.assert_not_called()


def test_other_intents_still_answered():
    with patch.object(server, "dallas_forecast_reply", return_value="Forecast fixture"):
        reply = answer(lambda _: {}, "What time is it and what's the weather in Dallas?")
    assert "Forecast fixture" in reply
    assert "time zone" in reply


@pytest.mark.parametrize("zone,question,expected", [
    ("America/Chicago", "What time is it now?", "7:15 PM CST -0600"),
    ("US/Central", "What time is it?", "7:15 PM CST -0600"),
    ("GMT", "Current time?", "1:15 AM GMT +0000"),
])
def test_alias_and_now(zone, question, expected):
    prefs = Mock(return_value={"timezone": zone})
    assert expected in answer(prefs, question)
    prefs.assert_called_once_with("first")


def test_time_complexity_does_not_trigger_clock():
    envelope = server.classify_intent_envelope("Summarize current time complexity of quicksort.")
    assert all(intent.action != "get_time" for intent in envelope.intents)


@pytest.mark.parametrize("text", ["I'll check the current time later.", "Show current time complexity.",
                                  "Don't tell me the current time.", "Review current time estimates."])
def test_incidental_phrases_do_not_claim_the_turn(text):
    envelope = server.classify_intent_envelope(text)
    assert "get_time" not in [intent.action for intent in envelope.intents]


@pytest.mark.parametrize("text", ["Hey, what time is it?", "What time is it please?"])
def test_polite_clock(text):
    assert "7:15 PM CST -0600" in answer(lambda _: {"timezone": "America/Chicago"}, text)


@pytest.mark.parametrize("text", ["What time is it in UTC now?", "What is the current time in UTC?"])
def test_utc_qualifiers(text):
    prefs = Mock()
    assert "1:15 AM UTC +0000" in answer(prefs, text)
    prefs.assert_not_called()


@pytest.mark.parametrize("name,clock", [("Japan", "10:15 AM JST"), ("Singapore", "9:15 AM +08"),
                                        ("US/Eastern", "8:15 PM EST")])
def test_legacy_zone_links(name, clock):
    assert clock in answer(lambda _: {"timezone": name})


def test_invalid_primary_must_not_resurrect_a_stale_secondary():
    assert "time zone" in answer(lambda _: {"timezone": "CST", "time_zone": "America/Chicago"})


@pytest.mark.parametrize("cleared", ["", None, False, 0, [], {}])
def test_explicitly_cleared_primary_does_not_restore_legacy_zone(cleared):
    prefs = {"timezone": cleared, "time_zone": "America/Chicago"}
    assert "time zone" in answer(lambda _: prefs)


def test_legacy_zone_only_when_primary_is_absent():
    assert "7:15 PM CST" in answer(lambda _: {"time_zone": "America/Chicago"})


def test_cleared_zone_survives_preference_store_reopen(tmp_path):
    from services.andrea_sync import store

    db = tmp_path / "synthetic.sqlite"
    conn = store.connect(db)
    try:
        store.migrate(conn)
        owner = store.resolve_principal_id(conn, channel="telegram", payload={})
        store.set_principal_preference(conn, owner, "time_zone", "America/Chicago")
        store.set_principal_preference(conn, owner, "timezone", "Asia/Tokyo")
        assert "JST" in answer(lambda _: store.get_principal_preferences(conn, owner))
        store.set_principal_preference(conn, owner, "timezone", None)
    finally:
        conn.close()
    conn = store.connect(db)
    try:
        prefs = store.get_principal_preferences(conn, owner)
        assert prefs["timezone"] is None
        assert "time zone" in answer(lambda _: prefs)
    finally:
        conn.close()


@pytest.mark.parametrize("text", [
    "Andrea, what time is it?", "Hey Andrea, what time is it?",
    "Quick question, what time is it?", "What’s the current time?",
    "Tell me what time it is", "Could you tell me what time it is?",
])
def test_addressed_clock_requests(text):
    assert "7:15 PM CST" in answer(lambda _: {"timezone": "America/Chicago"}, text)


@pytest.mark.parametrize("separator", ["? ", " and "])
def test_clock_before_a_separate_weather_question(separator):
    with patch.object(server, "dallas_forecast_reply", return_value="Forecast fixture"):
        reply = answer(lambda _: {"timezone": "America/Chicago"},
                       "What time is it" + separator + "what's the weather in Dallas?")
    assert "7:15 PM CST" in reply
    assert "Forecast fixture" in reply


def test_clock_keeps_location_before_weather_question():
    prefs = Mock()
    with patch.object(server, "dallas_forecast_reply", return_value="Forecast fixture"):
        reply = answer(prefs, "What time is it in Tokyo and what's the weather in Dallas?")
    assert "time zone" in reply
    assert "Forecast fixture" in reply
    prefs.assert_not_called()


def test_task_lookup_isolation_on_temporary_store(tmp_path):
    from services.andrea_sync import store

    conn = store.connect(tmp_path / "tasks.sqlite")
    try:
        store.migrate(conn)
        sync = object.__new__(server.SyncServer)
        sync.with_lock = lambda read: read(conn)
        sync._task_snapshot = lambda _: None
        for task, zone in [("first", "America/Chicago"), ("second", "Asia/Tokyo")]:
            store.create_task(conn, task, "telegram")
            owner = store.resolve_principal_id(conn, channel="telegram", payload={})
            store.link_task_principal(conn, task, owner, channel="telegram")
            store.set_principal_preference(conn, owner, "timezone", zone)
        assert "CST" in answer(sync._principal_preferences)
        assert "JST" in answer(sync._principal_preferences, task="second")
        assert "time zone" in answer(sync._principal_preferences, task="unknown")
    finally:
        conn.close()


def test_ambiguous_clock_qualifier_stays_out_of_weather_context():
    prefs = Mock()
    with patch.object(server, "dallas_forecast_reply", return_value="Forecast fixture"):
        reply = answer(prefs, "What's the weather in Dallas and what time is it?")
    assert "time zone" in reply
    assert "Forecast fixture" in reply
    prefs.assert_not_called()


def test_preference_store_outage_preserves_other_answers():
    prefs = Mock(side_effect=server.sqlite3.OperationalError("synthetic private detail"))
    with patch.object(server, "dallas_forecast_reply", return_value="Forecast fixture"):
        reply = answer(prefs, "What time is it and what's the weather in Dallas?")
    assert "saved time zone" in reply
    assert "Forecast fixture" in reply
    assert "synthetic" not in reply
    assert "UTC" in answer(prefs, "What time is it in UTC?")
    prefs.assert_called_once_with("first")


@pytest.mark.parametrize("stamp,clock,request_time,label,due", [
    ("2027-01-01T05:59:59.999Z", "2026-12-31 11:59 PM CST", "in 1 minute",
     "tomorrow at 12:00 AM", "2027-01-01T06:00:59.999Z"),
    ("2027-01-01T06:00:00.001Z", "2027-01-01 12:00 AM CST", "in 1 minute",
     "today at 12:01 AM", "2027-01-01T06:01:00.001Z"),
    ("2026-07-01T04:59:59.999Z", "2026-06-30 11:59 PM CDT", "tomorrow morning",
     "tomorrow at 9:00 AM", "2026-07-01T14:00Z"),
    ("2026-07-01T05:00:00.001Z", "2026-07-01 12:00 AM CDT", "tomorrow morning",
     "tomorrow at 9:00 AM", "2026-07-02T14:00Z"),
    ("2026-11-01T04:59:59.999Z", "2026-10-31 11:59 PM CDT", "in 3 hours",
     "tomorrow at 1:59 AM", "2026-11-01T07:59:59.999Z"),
])
def test_reminder_labels_follow_central_midnight(stamp, clock, request_time, label, due):
    instant = dt.datetime.fromisoformat(stamp)

    class Frozen(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return instant.astimezone(tz) if tz else instant.astimezone().replace(tzinfo=None)

    sync = object.__new__(server.SyncServer)
    sync._principal_preferences = lambda _: {"timezone": "America/Chicago"}
    sync._latest_user_message_payload = lambda _: {"text": f"Remind me {request_time} to stretch"}
    sync._load_pending_outbound_draft = lambda _: {}
    sync._resolve_runtime_skill = lambda *args, **kwargs: {}
    sync.with_lock = lambda run: run(None)
    with patch.object(server.dt, "datetime", Frozen), patch.object(
        server, "handle_command", return_value={"ok": True}
    ) as save:
        question = server.classify_intent_envelope("What time is it?")
        assert clock in sync._direct_intent_bundle_reply("first", question)
        reply, reason = sync._maybe_handle_structured_assistant_action("first")
    assert reason == "reminder_created"
    assert f"reminder for {label}:" in reply
    assert save.call_args.args[1]["payload"]["due_at"] == dt.datetime.fromisoformat(due).timestamp()
