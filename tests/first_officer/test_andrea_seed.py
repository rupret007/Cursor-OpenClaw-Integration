import os
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_seed as seed

TAG = "f"*24
PEERS = tuple(str(seed.pair.TAILNET[i]) for i in (1, 2))
PACKET = b"[1000,49]."+b"a"*64


@pytest.fixture
def locked(tmp_path, monkeypatch):
    monkeypatch.setattr(seed.window, "ROOT", tmp_path)
    monkeypatch.setattr(seed.window, "exclusive", Mock())
    monkeypatch.setattr(seed.attended, "ROOT_UID", os.getuid())
    monkeypatch.setattr(seed.audit, "held", lambda: os.open(tmp_path, os.O_DIRECTORY))
    monkeypatch.setattr(seed.audit, "worker", Mock(return_value=b"verified"))
    monkeypatch.setattr(seed.attended, "peer_check", lambda: PEERS)
    monkeypatch.setattr(seed.attended, "fenced", Mock())
    monkeypatch.setattr(seed.pair, "endpoints", lambda _: PEERS)
    monkeypatch.setattr(seed, "proofs", Mock())
    monkeypatch.setattr(seed, "isolated", Mock(side_effect=["123456", None]))
    monkeypatch.setattr(seed.getpass, "getpass", lambda _: "1234")
    monkeypatch.setattr("builtins.input", lambda _: "SEED")
    monkeypatch.setattr(seed.handoff, "fenced", Mock())
    monkeypatch.setattr(seed.handoff, "snapshot", Mock(return_value=b"snapshot"))
    monkeypatch.setattr(seed.handoff, "attest", Mock(return_value=PACKET))
    seed.confirm.publish_verified(tmp_path/("hold-"+TAG), f"{TAG} 123 test".encode(), 0o600)

    def stage(mode, props, packet):
        assert mode == "--seed" and packet == PACKET
        assert (tmp_path/("seeding-"+TAG)).exists()
        assert not (tmp_path/("hold-"+TAG)).exists()

    monkeypatch.setattr(seed.handoff, "stage", Mock(side_effect=stage))
    return tmp_path


def test_durable_transition_before_seed(locked):
    seed.prepare()
    assert (locked/("seeded-"+TAG)).exists()
    env = locked/("identity-"+TAG)
    assert env.stat().st_mode & 0o777 == 0o600
    assert env.read_text() == "ANDREA_TEXT_OWNER=1234\nANDREA_TELEGRAM_BOT_ID=123456\nPILOT_START_OFFSET=50\n"
    assert seed.isolated.call_args_list[-1].args == (PEERS,)
    with pytest.raises(ValueError):
        seed.prepare()
    seed.handoff.stage.assert_called_once()


@pytest.mark.parametrize("fault", ["worker", "peers", "proofs", "owner", "read", "decline", "attest",
                                   "gate", "crash", "retiring", "identity"])
def test_interruptions(locked, monkeypatch, fault):
    if fault == "worker":
        seed.audit.worker.return_value = b"invalid"
    elif fault == "peers":
        monkeypatch.setattr(seed.pair, "endpoints", lambda _: PEERS[::-1])
    elif fault == "proofs":
        seed.proofs.side_effect = ValueError
    elif fault == "owner":
        monkeypatch.setattr(seed.getpass, "getpass", Mock(side_effect=["1234", "1235"]))
    elif fault == "read":
        seed.isolated.side_effect = ["123456", ValueError]
    elif fault == "decline":
        monkeypatch.setattr("builtins.input", lambda _: "")
    elif fault == "attest":
        seed.handoff.attest.side_effect = ValueError
    elif fault == "gate":
        seed.attended.fenced.side_effect = [None, ValueError]
    elif fault == "crash":
        seed.handoff.stage.side_effect = TimeoutError
    else:
        (locked/(fault+"-"+TAG)).touch()
    with pytest.raises((ValueError, TimeoutError)):
        seed.prepare()
    assert not (locked/("seeded-"+TAG)).exists()
    if fault == "crash":
        assert (locked/("seeding-"+TAG)).exists()
        assert not (locked/("hold-"+TAG)).exists()
        with pytest.raises(ValueError):
            seed.prepare()
        seed.handoff.stage.assert_called_once()
    else:
        assert (locked/("hold-"+TAG)).exists()
        seed.handoff.stage.assert_not_called()


@pytest.mark.parametrize("owner,bot,packet", [
    ("123456", "123456", PACKET), ("1\nX=Y", "123456", PACKET),
    ("1", "123", PACKET), ("1", "123456", b"[1,2]"),
    ("1", "123456", b"[1,9007199254740991]."+b"0"*64),
])
def test_invalid_identity(owner, bot, packet):
    with pytest.raises(ValueError):
        seed.identity(owner, bot, packet)


def test_service_separation(monkeypatch):
    run = Mock(side_effect=[Mock(stdout=b"123456"), Mock(stdout=b"verified\n")])
    monkeypatch.setattr(seed.subprocess, "run", run)
    assert seed.isolated() == "123456"
    seed.isolated(PEERS)
    bot, reader = (call.args[0] for call in run.call_args_list)
    assert "PrivateNetwork=yes" in bot and "reader.json" not in str(bot)
    assert "telegram-local" not in str(reader) and "IPAddressDeny=any" in reader
    assert "IPAddressAllow="+PEERS[1]+"/32" in reader
    assert all("telegram-upstream" not in str(cmd) for cmd in (bot, reader))


def test_raw_seed_cli_refused(monkeypatch):
    monkeypatch.setattr(seed.os, "getuid", lambda: 0)
    monkeypatch.setattr(seed.os, "geteuid", lambda: 0)
    monkeypatch.setattr(seed.handoff.pwd, "getpwnam", lambda _: Mock(pw_uid=123))
    monkeypatch.setattr(seed.handoff, "transfer", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        seed.handoff.main(["--seed", "fixture"])


def test_no_bare_transfer(locked):
    with pytest.raises(ValueError):
        seed.handoff.transfer(123, True)
    seed.handoff.stage.assert_not_called()
