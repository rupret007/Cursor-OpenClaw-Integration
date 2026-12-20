"""Permanent CI guardrail (Round 12): everyday weather and calendar phrasing on
the Sync stack always resolves through the direct intent path and never
reaches OpenClaw/Cursor model delegation or a quota read. See GUARDRAILS.md
GR-006.
"""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from services.andrea_sync.adapters import telegram as tg_adapt
from services.andrea_sync.bus import handle_command
from services.andrea_sync.server import SyncServer
from services.andrea_sync.store import connect, migrate

EVERYDAY_PHRASES = [
    "What's the weather today?",
    "What is the weather going to be like tomorrow?",
    "What's on my schedule today?",
    "What do I have today?",
]

_ENV_KEYS = (
    "ANDREA_SYNC_DB",
    "ANDREA_SYNC_BACKGROUND_ENABLED",
    "ANDREA_SYNC_TELEGRAM_NOTIFIER",
    "ANDREA_SYNC_PUBLIC_BASE",
    "ANDREA_SYNC_TELEGRAM_WEBHOOK_AUTOFIX",
    "ANDREA_CALENDAR_EVENTS_JSON",
    "ANDREA_CALENDAR_EVENTS_PATH",
)


class TestEverydayToolsStayLocal(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        self._tmp.close()
        self.db_path = Path(self._tmp.name)
        self._prev = {key: os.environ.pop(key, None) for key in _ENV_KEYS}
        os.environ["ANDREA_SYNC_DB"] = str(self.db_path)
        os.environ["ANDREA_SYNC_BACKGROUND_ENABLED"] = "0"
        os.environ["ANDREA_SYNC_TELEGRAM_NOTIFIER"] = "0"
        os.environ["ANDREA_SYNC_PUBLIC_BASE"] = ""
        os.environ["ANDREA_SYNC_TELEGRAM_WEBHOOK_AUTOFIX"] = "0"
        self.conn = connect(self.db_path)
        migrate(self.conn)
        self.server = SyncServer()

    def tearDown(self) -> None:
        self.server.shutdown_queue_worker()
        self.server.conn.close()
        self.conn.close()
        for key, value in self._prev.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        self.db_path.unlink(missing_ok=True)
        Path(str(self.db_path) + "-wal").unlink(missing_ok=True)
        Path(str(self.db_path) + "-shm").unlink(missing_ok=True)

    def _submit(self, update_id: int, text: str) -> str:
        cmd = tg_adapt.update_to_command(
            {
                "update_id": update_id,
                "message": {
                    "message_id": update_id,
                    "text": text,
                    "chat": {"id": 555, "type": "private"},
                    "from": {"id": 999, "username": "tester"},
                },
            }
        )
        assert cmd is not None
        result = handle_command(self.server.conn, cmd)
        self.assertTrue(result.get("ok"), result)
        return str(result["task_id"])

    def test_everyday_weather_and_calendar_phrases_route_direct_with_zero_model_calls(self) -> None:
        with mock.patch(
            "services.andrea_sync.server.dallas_forecast_reply",
            return_value="Dallas, Sunday, Dec 20. Sunny, high 54°F. Source: National Weather Service.",
        ):
            for index, text in enumerate(EVERYDAY_PHRASES):
                task_id = self._submit(4000 + index, text)
                decision, applied = self.server._route_task_with_decision(task_id, history=[], source="test")
                self.assertTrue(applied, text)
                assert decision is not None
                self.assertEqual(decision.mode, "direct", text)
                self.assertTrue(decision.reply_text.strip(), text)

    def test_calendar_question_without_a_provider_is_direct_and_explicit(self) -> None:
        task_id = self._submit(4100, "What do I have today?")
        decision, applied = self.server._route_task_with_decision(task_id, history=[], source="test")
        self.assertTrue(applied)
        assert decision is not None
        self.assertEqual(decision.mode, "direct")
        self.assertIn("unavailable", decision.reply_text.lower())
