import os
from pathlib import Path
import sqlite3
import sys
from unittest.mock import MagicMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_pilot_health as pilot


@pytest.mark.parametrize("status,body,ok", [
    (200, b'{"ready":true,"polling":true}', True),
    (200, b'{"ready":true,"polling":false}', False),
    (200, b'{"ready":true}', False),
    (200, b'{"ready":true,"polling":1}', False),
    (200, b'{"ready":true,"polling":true,"degraded":true}', False),
    (200, b'{"ready":true,"polling":false,"polling":true}', False),
    (200, b'{"ready":true,"polling":true}' + b' ' * 4096, False),
    (302, b'{"ready":true,"polling":true}', False),
    (200, b'broken', False),
])
def test_poll_status(monkeypatch, status, body, ok):
    client = MagicMock()
    monkeypatch.setattr(pilot.http.client, "HTTPConnection", client)
    response = client.return_value.getresponse.return_value
    response.status = status
    response.read.return_value = body
    assert pilot.ready(38742, relay=True) is ok
    client.assert_called_once_with("127.0.0.1", 38742, timeout=3)
    client.return_value.request.assert_called_once_with("GET", "/readyz")
    client.return_value.close.assert_called_once()


@pytest.mark.parametrize("port", ["0", "65536", "38742", "invalid"])
def test_invalid_port(monkeypatch, port):
    monkeypatch.setenv("PILOT_GATEWAY_PORT", port)
    assert pilot.main([]) == 2


@pytest.fixture
def inbox(tmp_path, monkeypatch):
    folder = tmp_path.resolve()
    folder.chmod(0o700)
    path = folder / "telegram-inbox.sqlite"
    writer = sqlite3.connect(path, isolation_level=None)
    path.chmod(0o600)
    writer.execute("CREATE TABLE inbox(message_id INTEGER PRIMARY KEY,sent_at INTEGER,text TEXT,outcome TEXT)")
    writer.execute("INSERT INTO inbox VALUES(1,100,NULL,'confirmed')")
    monkeypatch.setattr(pilot.time, "time", lambda: 200)
    monkeypatch.setenv("PILOT_GATEWAY_PORT", "18792")
    monkeypatch.setenv("ANDREA_TEXT_STATE", str(folder))
    try:
        yield folder, writer
    finally:
        writer.close()


@pytest.mark.skipif(os.name != "posix" or getattr(os, "getuid", lambda: 0)() == 0, reason="non-root Linux relay")
def test_permissions_and_read_only(inbox):
    folder, _ = inbox
    db = pilot.open_inbox(folder)
    try:
        with pytest.raises(sqlite3.OperationalError):
            db.execute("DELETE FROM inbox")
    finally:
        db.close()
    (folder / "telegram-inbox.sqlite").chmod(0o644)
    with pytest.raises(ValueError):
        pilot.open_inbox(folder)


@pytest.mark.parametrize("stamp,outcome,body,expected", [
    (200, "confirmed", None, "confirmed"),
    (200, "confirmed", "private-marker", "unconfirmed"),
    (200, "unconfirmed", None, "unconfirmed"),
    (199, "confirmed", None, "unconfirmed"),
    (201, "confirmed", None, "unconfirmed"),
    (200, None, "private-marker", "pending"),
])
def test_fresh_receipt(inbox, stamp, outcome, body, expected):
    _, db = inbox
    start = pilot.baseline(db)
    assert pilot.receipt(db, start) == "waiting"
    db.execute("INSERT INTO inbox VALUES(2,?,?,?)", (stamp, body, outcome))
    assert pilot.receipt(db, start) == expected
    db.execute("INSERT INTO inbox VALUES(3,200,NULL,'confirmed')")
    assert pilot.receipt(db, start) == "ambiguous"


@pytest.mark.skipif(os.name != "posix" or getattr(os, "getuid", lambda: 0)() == 0, reason="non-root Linux relay")
@pytest.mark.parametrize("mode", ["success", "stalled", "missing", "lost-poll", "duplicate"])
def test_watch_one(inbox, monkeypatch, capsys, mode):
    _, writer = inbox
    clock = [0]
    monkeypatch.setattr(pilot.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(pilot, "healthy", lambda port: not clock[0] or mode != "lost-poll")

    def advance(seconds):
        clock[0] += seconds
        if clock[0] == 1 and mode != "missing":
            writer.execute("INSERT INTO inbox VALUES(2,200,'private-marker',NULL)")
        if clock[0] == 2 and mode not in ("missing", "stalled"):
            writer.execute("UPDATE inbox SET text=NULL,outcome='confirmed' WHERE message_id=2")
            if mode == "duplicate":
                writer.execute("INSERT INTO inbox VALUES(3,200,NULL,'confirmed')")

    monkeypatch.setattr(pilot.time, "sleep", advance)
    assert pilot.main(["--watch-one"]) == (0 if mode == "success" else 1)
    output = capsys.readouterr().out
    assert "private-marker" not in output
    assert ("receipt confirmed" in output) == (mode == "success")
    if mode == "stalled":
        assert "no final receipt" in output
