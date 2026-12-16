import hashlib
import io
import json
from pathlib import Path
import socket
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_audit as audit
import andrea_pair as pair


@pytest.mark.parametrize("bad", [b"", b"z"*64+b"\n", b"0"*65+b"\n", b"0"*64, b"0"*64+b"\r\n"])
def test_frame_is_exact(bad):
    with pytest.raises(ValueError):
        pair.line(io.BytesIO(bad), 64)


@pytest.mark.parametrize("role", ["bob", "mini"])
def test_peer_stopping_after_proofs_never_completes(role):
    own, other = b"1"*88, b"2"*88
    proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(own+b"\n"+b"3"*64+b"\nstaged\n"))
    proc.wait.return_value = 0
    a, b = socket.socketpair()
    with a, b:
        b.sendall(other+b"\n"+b"4"*64+b"\n")
        b.shutdown(socket.SHUT_WR)
        with pytest.raises(ValueError):
            pair.exchange(role, a, proc, lambda _: True)


def test_decline_precedes_pin_and_proof():
    proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"1"*88+b"\n"))
    a, b = socket.socketpair()
    with a, b:
        b.sendall(b"2"*88+b"\n")
        with pytest.raises(ValueError):
            pair.exchange("bob", a, proc, lambda _: False)
    assert not proc.stdin.getvalue()


def test_reflection_fails_before_comparison():
    proc = Mock(stdin=io.BytesIO(), stdout=io.BytesIO(b"1"*88+b"\n"))
    a, b = socket.socketpair()
    with a, b:
        b.sendall(b"1"*88+b"\n")
        with pytest.raises(ValueError):
            pair.exchange("bob", a, proc, Mock(side_effect=AssertionError))


def test_pairing_child_restrictions():
    _, options = pair.command("mini")
    assert options["user"] == options["group"] == 489 and options["extra_groups"] == []
    cmd, _ = pair.command("bob")
    assert "PrivateNetwork=yes" in cmd and "CapabilityBoundingSet=" in cmd
    assert "DynamicUser=yes" in cmd and not any("Credential" in s for s in cmd)


def test_preexisting_anchor_parent_blocks_initialization(monkeypatch, tmp_path):
    monkeypatch.setattr(audit, "worker", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        audit.initialize("fixture", tmp_path / "anchor")


@pytest.mark.parametrize("bad", [{"seq": 1}, {"seq": False}, {"root": "a"*64},
                                  {"mac": "x"*64}, {"extra": True}])
def test_invalid_seal_not_installed(monkeypatch, tmp_path, bad):
    root = hashlib.sha256(b"/var/lib/private/fixture/records/audit").hexdigest()
    data = dict(seq=0, root=root, mac="a"*64, digest="b"*64, key_id="c"*64)
    data.update(bad)
    monkeypatch.setattr(audit, "worker", Mock(return_value=json.dumps(data).encode()))
    anchor = tmp_path / "protected/anchor"
    with pytest.raises(ValueError):
        audit.initialize("fixture", anchor)
    assert not anchor.exists()


def test_post_install_verification_required(monkeypatch, tmp_path):
    root = hashlib.sha256(b"/var/lib/private/fixture/records/audit").hexdigest()
    data = dict(seq=0, root=root, mac="a"*64, digest="b"*64, key_id="c"*64)
    monkeypatch.setattr(audit, "worker", Mock(side_effect=[json.dumps(data).encode(), b"failure"]))
    anchor = tmp_path / "protected/anchor"
    with pytest.raises(ValueError):
        audit.initialize("fixture", anchor)
    assert anchor.is_file() and anchor.stat().st_mode & 0o777 == 0o444
    with pytest.raises(ValueError):
        audit.initialize("fixture", anchor)
    assert audit.worker.call_count == 2
