from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import secrets
import socket
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_confirm as confirm
from andrea_read_probe import settings

CHAT = "iMessage;-;fixture@example.com"
BOB, MINI = (str(confirm.pair.TAILNET[i]) for i in (1, 2))


def exercise(fault):
    key = secrets.token_bytes(32)
    receipt = secrets.token_hex(32)
    a, b = socket.socketpair()
    published = []

    def side(role, link):
        bob = role == "bob"
        local, remote = (BOB, MINI) if bob else (MINI, BOB)
        def publish():
            if fault == "write" and bob:
                raise OSError()
            published.append(role)
        with link:
            try:
                return confirm.handshake(role, link,
                    bytes(32) if bob and fault == "key" else key,
                    "b"*64 if bob and fault == "receipt" else receipt,
                    CHAT + "x" if bob and fault == "scope" else CHAT,
                    MINI if bob and fault == "address" else local,
                    remote, publish)
            except (ValueError, OSError):
                return None
    with ThreadPoolExecutor(2) as pool:
        jobs = [pool.submit(side, "bob", a), pool.submit(side, "mini", b)]
        result = [job.result(timeout=4) for job in jobs]
    return result, published


def test_both_receipts_and_scopes_match():
    result, published = exercise(None)
    assert result[0] and result[0] == result[1]
    assert set(published) == {"bob", "mini"}


@pytest.mark.parametrize("fault", ["key", "receipt", "scope", "address", "write"])
def test_interrupt_or_mismatch_cannot_confirm(fault):
    result, published = exercise(fault)
    assert result == [None, None]
    if fault != "write":
        assert not published


@pytest.mark.parametrize("chat", ["iMessage;+;group", "SMS;-;local", CHAT+"\nX=1", CHAT+",other",
                                   "iMessage;-;abc", "iMessage;-; +1234567"])
def test_reject_noncanonical_or_injected(chat):
    with pytest.raises(ValueError):
        confirm.direct(chat)


def test_configs_read_only_with_opposite_endpoints():
    key = secrets.token_bytes(32)
    mac = dict(line.split("=", 1) for line in confirm.config("mini", MINI, BOB, key, CHAT, None).decode().splitlines())
    linux = settings(confirm.config("bob", BOB, MINI, key, CHAT, "Fixture"))
    for item in (mac, linux):
        assert item["ANDREA_BRIDGE_SEND"] == "0"
        assert item["ANDREA_BRIDGE_CHATS"] == CHAT
        assert not any(name.startswith("ANDREA_TEXT_") for name in item)
    assert linux["ANDREA_BRIDGE_BIND"] == mac["ANDREA_BRIDGE_PEER"]
    assert mac["ANDREA_BRIDGE_BIND"] == linux["ANDREA_BRIDGE_PEER"]


def test_write_once_never_follows_existing_link(tmp_path):
    dest = tmp_path / "private"
    confirm.write_once(dest, b"fixture", 0o600)
    assert dest.stat().st_mode & 0o777 == 0o600 and dest.stat().st_nlink == 1
    with pytest.raises(ValueError):
        confirm.write_once(dest, b"replacement", 0o600)
    link = tmp_path / "link"
    link.symlink_to(dest)
    with pytest.raises(ValueError):
        confirm.write_once(link, b"replacement", 0o600)
    assert dest.read_bytes() == b"fixture"


def test_status_rejects_incomplete_or_replaced_files(tmp_path):
    dest, marker = tmp_path/"dest", tmp_path/"marker"
    confirm.write_once(dest, b"fixture", 0o400)
    confirm.write_once(marker, b"f"*64+b"\n", 0o600)
    check = lambda: confirm.status(marker, dest, os.getuid(), 0o400)
    assert check() == "f"*64
    dest.chmod(0o644)
    with pytest.raises(ValueError):
        check()
    dest.chmod(0o400)
    marker.write_bytes(b"X"*64+b"\n")
    with pytest.raises(ValueError):
        check()
    marker.unlink()
    marker.symlink_to(dest)
    with pytest.raises(ValueError):
        check()


def test_readback_before_acknowledgment(tmp_path, monkeypatch):
    confirm.publish_verified(tmp_path/"ok", b"original", 0o400)
    real = confirm.write_once
    monkeypatch.setattr(confirm, "write_once", lambda path, data, mode: real(path, b"modified", mode))
    with pytest.raises(ValueError):
        confirm.publish_verified(tmp_path/"bad", b"original", 0o600)


def test_no_secret_in_command(monkeypatch):
    payload = secrets.token_bytes(48)
    run = Mock(side_effect=[Mock(stdout=b"encrypted"), Mock(stdout=payload)])
    monkeypatch.setattr(confirm.subprocess, "run", run)
    assert confirm.encrypted(payload) == b"encrypted"
    for call in run.call_args_list:
        assert "--name=reader.json" in call.args[0]
        assert payload not in call.args[0]
        assert "input" in call.kwargs
        assert call.kwargs["env"] == {"PATH": "/usr/bin:/bin"}
