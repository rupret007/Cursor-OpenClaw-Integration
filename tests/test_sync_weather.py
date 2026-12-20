"""get_weather direct reply for the Sync stack, using a stubbable NWS reader.

Covers services/andrea_sync/weather.py directly (stale/missing/invalid data,
today vs tomorrow) and the end-to-end path through
SyncServer._direct_intent_bundle_reply so an everyday weather question never
falls through to the grounded Brave lookup.
"""

from __future__ import annotations

import datetime as dt
import unittest
from unittest import mock

import pytest

from services.andrea_sync.weather import dallas_forecast_reply


def _period(date, start_hour, end_date, end_hour, is_daytime, temperature, short_forecast):
    return {
        "startTime": f"{date}T{start_hour}:00:00-06:00",
        "endTime": f"{end_date}T{end_hour}:00:00-06:00",
        "isDaytime": is_daytime,
        "temperature": temperature,
        "temperatureUnit": "F",
        "shortForecast": short_forecast,
    }


def _forecast_body(now: dt.datetime) -> dict:
    today = now.date()
    tomorrow = today + dt.timedelta(days=1)
    later = today + dt.timedelta(days=3)
    return {
        "properties": {
            "updateTime": (now - dt.timedelta(minutes=1)).isoformat(),
            "periods": [
                _period(today.isoformat(), "06", later.isoformat(), "18", True, 54, "Sunny"),
                _period(today.isoformat(), "18", later.isoformat(), "06", False, 38, "Clear"),
                _period(tomorrow.isoformat(), "06", later.isoformat(), "18", True, 61, "Partly Sunny"),
                _period(tomorrow.isoformat(), "18", later.isoformat(), "06", False, 41, "Mostly Clear"),
            ],
        }
    }


class TestDallasForecastReply(unittest.TestCase):
    def test_today_forecast_names_the_source_and_high(self) -> None:
        now = dt.datetime(2026, 12, 20, 18, 0, tzinfo=dt.timezone.utc)
        body = _forecast_body(now)
        calls: list[str] = []

        def reader(url: str) -> dict:
            calls.append(url)
            return body

        text = dallas_forecast_reply("today", now=now, reader=reader)
        self.assertIn("Dallas", text)
        self.assertIn("National Weather Service", text)
        self.assertIn("54°F", text)
        self.assertEqual(calls, ["https://api.weather.gov/gridpoints/FWD/89,104/forecast"])

    def test_tomorrow_forecast_uses_the_next_central_day(self) -> None:
        now = dt.datetime(2026, 12, 20, 18, 0, tzinfo=dt.timezone.utc)
        body = _forecast_body(now)
        text = dallas_forecast_reply("tomorrow", now=now, reader=lambda url: body)
        self.assertIn("61°F", text)

    def test_stale_forecast_raises(self) -> None:
        now = dt.datetime(2026, 12, 20, 18, 0, tzinfo=dt.timezone.utc)
        body = _forecast_body(now - dt.timedelta(days=2))
        with self.assertRaises(ValueError):
            dallas_forecast_reply("today", now=now, reader=lambda url: body)

    def test_missing_update_time_raises(self) -> None:
        with self.assertRaises(ValueError):
            dallas_forecast_reply("today", reader=lambda url: {"properties": {"periods": []}})

    def test_no_periods_for_date_raises(self) -> None:
        now = dt.datetime(2026, 12, 20, 18, 0, tzinfo=dt.timezone.utc)
        body = {"properties": {"updateTime": now.isoformat(), "periods": []}}
        with self.assertRaises(ValueError):
            dallas_forecast_reply("today", now=now, reader=lambda url: body)

    def test_invalid_temperature_unit_raises(self) -> None:
        now = dt.datetime(2026, 12, 20, 18, 0, tzinfo=dt.timezone.utc)
        bad = _forecast_body(now)
        bad["properties"]["periods"][0]["temperatureUnit"] = "C"
        with self.assertRaises(ValueError):
            dallas_forecast_reply("today", now=now, reader=lambda url: bad)


def _server(db_path, monkeypatch):
    monkeypatch.setenv("ANDREA_SYNC_DB", str(db_path))
    monkeypatch.setenv("ANDREA_SYNC_TELEGRAM_NOTIFIER", "0")
    monkeypatch.setenv("ANDREA_SYNC_BACKGROUND_ENABLED", "0")
    monkeypatch.setenv("ANDREA_SYNC_TELEGRAM_WEBHOOK_AUTOFIX", "0")
    monkeypatch.setenv("ANDREA_SYNC_PUBLIC_BASE", "")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    from services.andrea_sync.server import SyncServer

    monkeypatch.setattr(SyncServer, "_run_queue", lambda self: None)
    return SyncServer()


def _telegram_turn(server, mid, text):
    from services.andrea_sync.adapters.telegram import update_to_command
    from services.andrea_sync.bus import handle_command

    update = {
        "update_id": mid,
        "message": {
            "message_id": mid,
            "from": {"id": 7, "is_bot": False},
            "chat": {"id": 7, "type": "private"},
            "text": text,
        },
    }
    command = update_to_command(update)
    tid = handle_command(server.conn, command, verified_telegram=True)["task_id"]
    with mock.patch.object(
        server,
        "_resolve_messaging_capability",
        return_value={"skill_key": "bluebubbles", "truth": {"status": "verified_available"}},
    ):
        server._handle_task_followups(tid)
    return tid, server._task_snapshot(tid)["projection"]["meta"]["assistant"]


def test_get_weather_produces_a_direct_reply_with_a_stubbed_nws_reader(tmp_path, monkeypatch):
    server = _server(tmp_path / "sync.db", monkeypatch)
    with mock.patch(
        "services.andrea_sync.server.dallas_forecast_reply",
        return_value="Dallas, Sunday, Dec 20. Sunny, high 54°F. Source: National Weather Service.",
    ) as stub:
        _tid, assistant = _telegram_turn(server, 1, "What's the weather today?")
    stub.assert_called_once()
    assert "National Weather Service" in assistant["last_reply"]
    assert "Dallas" in assistant["last_reply"]


def test_get_weather_failure_is_explicit_not_invented(tmp_path, monkeypatch):
    server = _server(tmp_path / "sync.db", monkeypatch)
    with mock.patch(
        "services.andrea_sync.server.dallas_forecast_reply",
        side_effect=ValueError("Stale forecast"),
    ):
        _tid, assistant = _telegram_turn(server, 2, "What is the weather going to be like tomorrow?")
    assert "couldn't verify" in assistant["last_reply"].lower()
