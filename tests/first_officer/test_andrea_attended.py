import os
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_attended as tool

TAG = "a"*24
WIN = tool.window


@pytest.fixture
def setup(tmp_path, monkeypatch):
    tmp_path.chmod(0o700)
    store = tmp_path / "vault"
    store.mkdir(mode=0o700)
    monkeypatch.setattr(tool, "ROOT_UID", os.getuid())
    monkeypatch.setattr(tool, "POOLS", tuple(tmp_path/f"gate{i}" for i in range(3)))
    monkeypatch.setattr(tool, "READER", store/"reader")
    monkeypatch.setattr(tool.pair, "LINUX", tmp_path)
    monkeypatch.setattr(WIN, "ROOT", tmp_path)
    monkeypatch.setattr(WIN, "run", lambda *a: b"inactive" if "show" in a else b"")
    monkeypatch.setattr(WIN, "exclusive", Mock())
    monkeypatch.setattr(WIN, "state", lambda _: dict(LoadState="masked", ActiveState="inactive", MainPID="0"))
    monkeypatch.setattr(WIN, "restore", Mock())
    monkeypatch.setattr(tool.pwd, "getpwuid", lambda _: object())
    monkeypatch.setattr("builtins.input", lambda _: "OFFLINE")
    tool.confirm.publish_verified(tmp_path/("hold-"+TAG), f"{TAG} 1001 {'b'*64}\n".encode(), 0o600)
    return tmp_path


@pytest.mark.parametrize("published", [True, False])
def test_restore_preserves_state_and_is_single_use(setup, published):
    if published:
        tool.confirm.publish_verified(tool.READER, b"encrypted", 0o400)
        (setup/"scope.complete").touch()
    (setup/"anchor").write_text("seal")
    tool.recover(TAG)
    assert not tool.READER.exists() and (setup/("restored-"+TAG)).exists()
    assert (setup/"anchor").read_text() == "seal"
    if published:
        assert next(tool.READER.parent.glob(".andrea-reader.retired-*")).read_bytes() == b"encrypted"
    with pytest.raises(ValueError):
        tool.recover(TAG)
    WIN.restore.assert_called_once()


@pytest.mark.parametrize("fault", ["pending", "scope.complete", "gate0", "gate1", "gate2",
                                  "hold-extra", "retiring-extra", "decline", "reader", "wrong-id",
                                  "active", "worker", "late-gate"])
def test_refuses_ambiguous_or_active_windows(setup, monkeypatch, fault):
    if fault == "decline":
        monkeypatch.setattr("builtins.input", lambda _: "no")
    elif fault == "reader":
        tool.READER.symlink_to(setup/"absent")
    elif fault in ("active", "worker"):
        monkeypatch.setattr(WIN, "run", lambda *a: b"inactive" if fault=="worker" and "show" in a else b"active")
    elif fault == "late-gate":
        monkeypatch.setattr("builtins.input", lambda _: (setup/"gate0").touch() or "OFFLINE")
    else:
        (setup/fault).touch()
    with pytest.raises(ValueError):
        tool.recover("b"*24 if fault=="wrong-id" else TAG)
    assert (setup/("hold-"+TAG)).exists()
    WIN.restore.assert_not_called()


def test_resume_after_restore_interruption(setup):
    tool.confirm.publish_verified(tool.READER, b"secret-fixture", 0o400)
    WIN.restore.side_effect = [TimeoutError, None]
    with pytest.raises(TimeoutError):
        tool.recover(TAG)
    assert (setup/("retiring-"+TAG)).exists() and not tool.READER.exists()
    tool.recover(TAG)
    assert (setup/("restored-"+TAG)).exists()


def test_peer_files_idempotent_and_never_replaced(setup, monkeypatch):
    addresses = tuple(str(tool.pair.TAILNET[i]) for i in (4, 5))
    monkeypatch.setattr(tool, "peer_check", lambda: addresses)
    monkeypatch.setattr(tool.audit, "held", lambda: os.open(setup, os.O_DIRECTORY))
    monkeypatch.setattr(tool.audit, "worker", lambda *a: b"verified")
    monkeypatch.setattr(tool.pair, "endpoints", lambda p: tuple(p.read_text().splitlines()))
    tool.install_peers()
    path = setup/"peers"
    before = path.stat().st_ino
    tool.install_peers()
    assert path.stat().st_ino == before
    path.write_text("changed")
    with pytest.raises(ValueError):
        tool.install_peers()
    assert path.read_text() == "changed"


def test_no_operation_without_tty(monkeypatch):
    monkeypatch.setattr(tool.os, "isatty", lambda _: False)
    monkeypatch.setattr(tool.os, "getuid", lambda: 0)
    monkeypatch.setattr(tool.os, "geteuid", lambda: 0)
    monkeypatch.setattr(tool.os, "umask", Mock())
    monkeypatch.setattr(tool.resource, "setrlimit", Mock())
    monkeypatch.setattr(tool, "install_peers", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        tool.main(["--peers"])
