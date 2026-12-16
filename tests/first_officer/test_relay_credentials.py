"""No external requests, service credentials or real chat data."""
import os
from pathlib import Path
import sys
from unittest.mock import Mock, patch

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_read_probe as probe
import text_gateway as relay


@pytest.fixture
def isolated(monkeypatch):
    values = {"telegram-upstream": b"123456:" + b"A" * 40,
              "telegram-local": b"123456:" + b"B" * 40}
    with patch.dict(os.environ, dict(ANDREA_READER_CREDENTIAL="1", ANDREA_SELF_READ_ONLY="1",
                                     ANDREA_BRIDGE_SEND="0", CREDENTIALS_DIRECTORY="/run/credentials/test.service"),
                    clear=True):
        monkeypatch.setattr(probe, "service_credential", values.__getitem__)
        yield values


def test_no_secret_environment(isolated):
    isolated["telegram-local"] += b"\n"
    before = dict(os.environ)
    first, second = relay.isolated_tokens(123456)
    assert first != second and second.endswith("B")
    assert os.environ == before


@pytest.mark.parametrize("field,value", [
    ("ANDREA_READER_CREDENTIAL", "0"), ("ANDREA_SELF_READ_ONLY", "0"),
    ("ANDREA_BRIDGE_SEND", "1"), ("CREDENTIALS_DIRECTORY", ""),
    ("ANDREA_TELEGRAM_LOCAL", ""), ("TELEGRAM_BOT_TOKEN", ""),
])
def test_no_environment_fallback(isolated, field, value):
    os.environ[field] = value
    with pytest.raises(ValueError):
        relay.isolated_tokens(123456)


@pytest.mark.parametrize("invalid", ["same", "wrong-bot", "short", "whitespace", "missing", "encoding"])
def test_wrong_pair_fails_closed(isolated, invalid):
    if invalid == "same":
        isolated["telegram-local"] = isolated["telegram-upstream"]
    elif invalid == "wrong-bot":
        isolated["telegram-local"] = b"123457:" + b"B" * 40
    elif invalid == "short":
        isolated["telegram-local"] = isolated["telegram-local"][:-1]
    elif invalid == "whitespace":
        isolated["telegram-upstream"] += b"\n\n"
    elif invalid == "missing":
        del isolated["telegram-upstream"]
    else:
        isolated["telegram-local"] += b"\xff"
    with pytest.raises((ValueError, KeyError)):
        relay.isolated_tokens(123456)


def test_invalid_pair_precedes_network_and_state_changes(isolated, tmp_path, monkeypatch):
    os.environ.update(ANDREA_BRIDGE_ENABLED="1", ANDREA_TEXT_OWNER="7",
                      ANDREA_TELEGRAM_BOT_ID="123457", ANDREA_TEXT_STATE=str(tmp_path),
                      ANDREA_AUDIT_ROOT=str(tmp_path))
    monkeypatch.setattr(relay, "private_directory", lambda _: None)
    monkeypatch.setattr(relay.cycle, "production_anchor_targets", lambda: True)
    monkeypatch.setattr(relay.cycle, "verify", lambda _: None)
    for name in ("BotAPI", "TelegramInbox", "Loopback"):
        monkeypatch.setattr(relay, name, Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        relay.main(["--isolated"])
    with pytest.raises(ValueError):
        relay.main(["--isolate"])
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("name", ["../reader.json", "/etc/passwd", "unknown", "telegram-local/other"])
def test_credential_filename_is_fixed(name):
    with pytest.raises(ValueError):
        probe.service_credential(name)
