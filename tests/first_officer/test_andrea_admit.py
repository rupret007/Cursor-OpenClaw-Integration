import os
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"first-officer"))
import andrea_admit as admit

TAG = "c"*24
PEER = str(admit.pair.TAILNET[2])
IDENTITY = b"ANDREA_TEXT_OWNER=1001\nANDREA_TELEGRAM_BOT_ID=123456\nPILOT_START_OFFSET=51\n"


@pytest.fixture
def setup(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    monkeypatch.setattr(admit, "ROOT", tmp_path)
    monkeypatch.setattr(admit, "GATE", tmp_path/"runtime")
    monkeypatch.setattr(admit.attended, "ROOT_UID", os.getuid())
    monkeypatch.setattr(admit, "legacy_mask", Mock())
    monkeypatch.setattr(admit.seed, "isolated", Mock(return_value="123456"))
    monkeypatch.setattr(admit.handoff, "snapshot", Mock(return_value=b"fixture"))
    monkeypatch.setattr(admit.handoff, "attest", Mock(return_value=b"[1000,50]."+b"b"*64))
    monkeypatch.setattr(admit, "verify_offset", Mock())
    admit.confirm.publish_verified(tmp_path/("seeded-"+TAG), f"{TAG} 123 {'f'*64}".encode(), 0o600)
    admit.confirm.publish_verified(tmp_path/("identity-"+TAG), IDENTITY, 0o600)
    return tmp_path


def test_exact_checkpoint(setup):
    assert admit.checkpoint() == (TAG, 123, IDENTITY)
    admit.verify_offset.assert_called_once_with(b"51")
    admit.legacy_mask.assert_called_once_with(123)


@pytest.mark.parametrize("change", ["old", "extra", "owner", "bot", "writable", "missing", "hold",
                                    "pending", "admitting", "second", "mask", "stale"])
def test_unsafe_checkpoints(setup, change):
    identity = setup/("identity-"+TAG)
    if change == "old":
        identity.write_bytes(IDENTITY.replace(b"51", b"50"))
    elif change == "extra":
        identity.write_bytes(IDENTITY+b"OTHER=1\n")
    elif change == "owner":
        identity.write_bytes(IDENTITY.replace(b"1001", b"123456"))
    elif change == "bot":
        admit.seed.isolated.return_value = "234567"
    elif change == "writable":
        identity.chmod(0o660)
    elif change == "missing":
        identity.unlink()
    elif change == "mask":
        admit.legacy_mask.side_effect = ValueError
    elif change == "stale":
        admit.verify_offset.side_effect = ValueError
    else:
        name = "seeded-second" if change == "second" else "pending" if change == "pending" else change+"-tag"
        (setup/name).touch()
    with pytest.raises((ValueError, FileNotFoundError)):
        admit.checkpoint()
    assert not admit.GATE.exists()


def test_gate_order_and_no_reuse(setup, monkeypatch):
    writer = admit.confirm.publish_verified
    events = []
    def publish(path, data, mode):
        events.append(path.name)
        writer(path, data, mode)
    monkeypatch.setattr(admit.confirm, "publish_verified", publish)
    admit.gates(PEER, IDENTITY)
    assert events == ["network", "identity", "permit", "ready"]
    assert (admit.GATE/"poll").stat().st_mode & 0o777 == 0o711
    assert (admit.GATE/"identity").read_bytes() == IDENTITY
    assert (admit.GATE/"poll/permit").stat().st_size == 0
    with pytest.raises(FileExistsError):
        admit.gates(PEER, IDENTITY)


@pytest.mark.parametrize("fault", ["none", "inactive", "lost", "deadline", "start", "polling",
                                  "ambiguous", "restart", "late", "disarm", "stopped"])
def test_admission_order_and_revoke(setup, monkeypatch, fault):
    events = []
    def control(*args, **kwargs):
        if args[0] == "is-active":
            return b"inactive" if fault == "inactive" else b"active"
        if args[0] == "start":
            assert (setup/("admitting-"+TAG)).exists()
            assert (admit.GATE/"ready").exists()
            events.append("start")
            if fault == "start":
                raise TimeoutError
        if args[0] == "stop":
            assert (setup/("admitted-"+TAG)).exists()
            events.append("disarm")
            if fault == "disarm":
                raise TimeoutError
    monkeypatch.setattr(admit, "ctl", control)
    monkeypatch.setattr(admit.window, "run", lambda *a: events.append("timer"))
    monkeypatch.setattr(admit, "revoke", lambda: events.append("revoke"))
    monkeypatch.setattr(admit, "enabled", Mock(side_effect=ValueError if fault=="lost" else None))
    monkeypatch.setattr(admit, "healthy", Mock(side_effect=[True, fault!="late", fault!="stopped"]))
    monkeypatch.setattr(admit.window, "wait_for", Mock(side_effect=TimeoutError if fault=="polling" else
                                                       lambda f, _: f()))
    monkeypatch.setattr(admit, "invocations", Mock(side_effect=[1, 2 if fault=="restart" else 1, 1]))
    monkeypatch.setattr(admit, "receipt", Mock(side_effect=ValueError if fault=="ambiguous" else
                                               lambda: events.append("receipt")))
    if fault == "deadline":
        monkeypatch.setattr(admit.time, "monotonic", Mock(side_effect=[0, 1, 400]))
    if fault == "none":
        admit.admit(TAG, 123, IDENTITY, PEER)
        assert events == ["timer", "start", "receipt", "disarm"]
    else:
        with pytest.raises((ValueError, TimeoutError)):
            admit.admit(TAG, 123, IDENTITY, PEER)
        assert events[0] == "timer" and events[-1] == "revoke"
        if fault not in ("stopped", "disarm"):
            assert "disarm" not in events


def test_drain_checks_both_units_after_revocation(monkeypatch):
    events = []
    monkeypatch.setattr(admit, "revoke", lambda: events.append("revoked"))
    monkeypatch.setattr(admit, "prop", lambda name, _: events.append(name) or b"active")
    monkeypatch.setattr(admit.window, "run", Mock(return_value=b"not verified"))
    with pytest.raises(ValueError):
        admit.drain()
    assert events == ["revoked", admit.SOCKET, admit.RELAY]
    assert "JoinsNamespaceOf="+admit.SOCKET in admit.window.run.call_args.args
