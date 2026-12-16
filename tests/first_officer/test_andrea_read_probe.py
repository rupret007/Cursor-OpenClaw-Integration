import json
import os
import struct
from types import SimpleNamespace
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_read_probe as probe
from text_bridge import TAILNET

FIXTURE = dict(bind=str(TAILNET[2]), peer=str(TAILNET[1]), key="ab" * 32,
               chat="iMessage;-;synthetic", contact="Fixture")


@pytest.mark.parametrize("change", [
    {"send": True}, {"owner": "fixture"}, {"chat": "iMessage;+;group"},
    {"contact": " "}, {"contact": "a\nb"}, {"contact": None},
    {"peer": "localhost"}, {"key": "invalid"}, {"chat": "SMS;-;test"},
])
def test_rejects_invalid_reader(change):
    with pytest.raises(ValueError):
        probe.ReadBridge(probe.settings(json.dumps(FIXTURE | change).encode()))


def test_rejects_duplicate_or_oversized():
    data = json.dumps(FIXTURE).encode()
    for invalid in (b'{"peer":"invalid",' + data[1:], data + b' ' * 4096, b''):
        with pytest.raises(ValueError):
            probe.settings(invalid)


def test_only_count_leaves_reader(monkeypatch, capsys):
    monkeypatch.setattr(probe, "service_config", lambda: probe.settings(json.dumps(FIXTURE).encode()))

    async def offline(self):
        return [{"text": "synthetic"}]

    monkeypatch.setattr(probe.ReadBridge, "self_history", offline)
    probe.main(["--self-check"])
    assert capsys.readouterr().out == "connected; read-only; verified rows=1\n"
    with pytest.raises(ValueError):
        probe.main(["--send"])


def test_only_exact_reader_acl(monkeypatch):
    info = SimpleNamespace(st_uid=0, st_mode=0o440)
    acl = bytearray(struct.pack("<I", 2))
    for tag, perm in [(1, 4), (2, 4), (4, 0), (16, 4), (32, 0)]:
        acl.extend(struct.pack("<HHI", tag, perm, 61003 if tag == 2 else 0xffffffff))
    monkeypatch.setattr(os, "getxattr", lambda *_: bytes(acl), raising=False)
    assert probe.private_access(4, info, 61003, 4)
    assert not probe.private_access(4, info, 61004, 4)
    acl[22] = 4  # enable the owning group's read bit
    assert not probe.private_access(4, info, 61003, 4)
