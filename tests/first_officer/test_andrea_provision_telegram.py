from pathlib import Path
import hashlib
import json
import secrets
import subprocess
import sys
import time
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_provision_telegram as setup


def example():
    token = b"123456:" + secrets.token_hex(32).encode()
    body = json.dumps([time.time_ns() // 1000000, 101], separators=(",", ":"))
    fields = ["andrea/source/default/v1", body, "123456", hashlib.sha256(token).hexdigest()[:16]]
    proof = hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()
    return token, (body + "." + proof).encode()


def test_binding_is_token_specific():
    token, record = example()
    assert setup.check_binding(record, token) == "123456"
    for bad in [example()[0], token + b"\n", b"", token.replace(b"123456:", b"123457:")]:
        with pytest.raises(ValueError):
            setup.check_binding(record, bad)


def test_live_gateway_cannot_prompt(monkeypatch):
    monkeypatch.setattr(setup, "store_ready", Mock())
    monkeypatch.setattr(setup.handoff, "fenced", Mock(side_effect=ValueError))
    with pytest.raises(ValueError):
        setup.provision(123, Mock(side_effect=AssertionError))


def test_mask_and_listener_independently_required(tmp_path, monkeypatch):
    owner = Mock(pw_dir=str(tmp_path))
    path = tmp_path / ".config/systemd/user/openclaw-gateway.service"
    path.parent.mkdir(parents=True)
    with pytest.raises(ValueError):
        setup.check_mask(owner)
    path.symlink_to("/dev/null")
    monkeypatch.setattr(subprocess, "run", Mock(return_value=Mock(stdout=b"listener")))
    with pytest.raises(ValueError):
        setup.check_mask(owner)
    monkeypatch.setattr(subprocess, "run", Mock(return_value=Mock(stdout=b"")))
    setup.check_mask(owner)


@pytest.mark.parametrize("failure", ["binding", "encryption", "fence"])
def test_failure_before_publish_leaves_no_partial_pair(monkeypatch, tmp_path, failure):
    token, record = example()
    monkeypatch.setattr(setup.handoff, "STORE", tmp_path)
    monkeypatch.setattr(setup.handoff, "snapshot", lambda _: record)
    monkeypatch.setattr(setup.handoff, "fenced", Mock(side_effect=[
        None, None, ValueError if failure == "fence" else None]))
    monkeypatch.setattr(setup, "store_ready", Mock())
    monkeypatch.setattr(setup, "crypt", lambda mode, name, data:
                        b"bad" if mode == "decrypt" and failure == "encryption" else data[::-1])
    with pytest.raises(ValueError):
        setup.provision(123, lambda: example()[0] if failure == "binding" else token)
    assert not list(tmp_path.iterdir())


def test_secret_never_in_command_or_environment(monkeypatch):
    token, _ = example()
    run = Mock(return_value=Mock(stdout=b"fixture"))
    monkeypatch.setattr(subprocess, "run", run)
    setup.crypt("encrypt", "telegram-upstream", token)
    assert token.decode() not in str(run.call_args.args)
    assert run.call_args.kwargs["input"] == token
    assert run.call_args.kwargs["env"] == {"PATH": "/usr/bin:/bin"}
