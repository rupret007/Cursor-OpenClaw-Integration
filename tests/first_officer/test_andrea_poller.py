from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys
import time
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_poller as pilot


@pytest.fixture
def store(tmp_path):
    root = tmp_path / "pilot"
    root.mkdir(mode=0o700)
    folder = root / "state"
    folder.mkdir(mode=0o700)
    path = folder / "openclaw.sqlite"
    token = b"123456:" + os.urandom(32).hex().encode()
    record = dict(lastUpdateId=101, botId="123456", version=3,
                  tokenFingerprint=hashlib.sha256(token).hexdigest()[:16])
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE plugin_state_entries(plugin_id,namespace,entry_key,value_json,created_at,expires_at)")
        db.execute("CREATE TABLE channel_ingress_events(channel_id,account_id,status)")
        db.execute("INSERT INTO plugin_state_entries VALUES ('telegram','telegram.update-offsets','default',?,?,NULL)",
                   (json.dumps(record), int(time.time() * 1000)))
    path.chmod(0o600)
    return root, path, token


def test_exact_local_identity_and_offset(store):
    root, _, token = store
    pilot.check_offset(root, token, "102")
    for offset in ("", "-1", "0", "101", "103", "102.0", "0102"):
        with pytest.raises(ValueError):
            pilot.check_offset(root, token, offset)
    with pytest.raises(ValueError):
        pilot.check_offset(root, token + b"x", "102")


@pytest.mark.parametrize("sql", [
    "DELETE FROM plugin_state_entries",
    "UPDATE plugin_state_entries SET entry_key='other'",
    "UPDATE plugin_state_entries SET expires_at=1",
    "UPDATE plugin_state_entries SET created_at=1",
    "UPDATE plugin_state_entries SET value_json='{}'",
    "UPDATE plugin_state_entries SET value_json=json_set(value_json,'$.version',2)",
    "UPDATE plugin_state_entries SET value_json=json_set(value_json,'$.lastUpdateId',102)",
    "INSERT INTO plugin_state_entries SELECT * FROM plugin_state_entries",
    "INSERT INTO channel_ingress_events VALUES ('telegram','default','failed')",
    "INSERT INTO channel_ingress_events VALUES ('telegram','default','pending')",
    "INSERT INTO channel_ingress_events VALUES ('telegram','other','completed')",
])
def test_no_start_from_unknown_or_undrained_state(store, sql):
    root, path, token = store
    with closing(sqlite3.connect(path)) as db, db:
        db.execute(sql)
    with pytest.raises(ValueError):
        pilot.check_offset(root, token, "102")


def test_refuse_shared_or_linked_state(store):
    root, path, token = store
    path.chmod(0o644)
    with pytest.raises(ValueError):
        pilot.check_offset(root, token, "102")
    path.chmod(0o600)
    os.link(path, root / "alias")
    with pytest.raises(ValueError):
        pilot.check_offset(root, token, "102")


def test_single_owner_and_no_provider_credentials():
    config = pilot.config("7", "/run/credentials/test.service/telegram-local")
    telegram = config["channels"]["telegram"]
    assert telegram["allowFrom"] == telegram["execApprovals"]["approvers"] == ["7"]
    assert not telegram["execApprovals"]["enabled"]
    assert telegram["groupPolicy"] == "disabled" and telegram["dmPolicy"] == "allowlist"
    assert "botToken" not in telegram and telegram["apiRoot"] == "http://127.0.0.1:38742"
    assert config["agents"]["defaults"]["model"] == dict(primary="openai/gpt-6-astra", fallbacks=[])
    assert config["tools"]["deny"] == ["*"] and config["logging"]["level"] == "silent"
    for bad in ("*", "0", "-7", "1,2", "9007199254740992"):
        with pytest.raises(ValueError):
            pilot.config(bad, "unused")


@pytest.mark.parametrize("payload", [
    b'{"ready":true,"polling":true}', b'{"ready":true}', b'{"ready":false,"polling":false}',
    b'{"ready":true,"polling":true,"polling":false}', b'{"ready":1,"polling":0}',
])
def test_fail_closed_when_relay_unavailable_or_polling(monkeypatch, payload):
    conn = Mock()
    conn.getresponse.return_value.status = 200
    conn.getresponse.return_value.read.return_value = payload
    monkeypatch.setattr(pilot.http.client, "HTTPConnection", Mock(return_value=conn))
    with pytest.raises(ValueError):
        pilot.relay_idle()
    conn.close.assert_called_once()


def test_reject_before_loading_credentials(monkeypatch):
    credential = Mock()
    monkeypatch.setattr(pilot, "check_boundary", Mock(side_effect=ValueError))
    monkeypatch.setattr(pilot, "service_credential", credential)
    with pytest.raises(ValueError):
        pilot.main()
    credential.assert_not_called()
