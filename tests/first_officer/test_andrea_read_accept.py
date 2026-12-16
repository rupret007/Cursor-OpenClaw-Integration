import json
from pathlib import Path
import sys
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"first-officer"))
import andrea_read_accept as accept
from text_bridge import TAILNET

PEERS = [str(TAILNET[1]), str(TAILNET[2])]
CONFIG = dict(ANDREA_BRIDGE_BIND=PEERS[0], ANDREA_BRIDGE_PEER=PEERS[1],
              ANDREA_BRIDGE_KEY="a"*64, ANDREA_BRIDGE_ENABLED="1",
              ANDREA_BRIDGE_CHATS="iMessage;-;user@example.invalid", ANDREA_SELF_CONTACT="Test")


def simulate(monkeypatch, fail=None):
    calls = []

    class Connection:
        def __init__(self, peer, port, *, source_address, timeout):
            assert (peer, port, source_address) == (PEERS[1], 38741, (PEERS[0], 0))
            self.index = len(calls)
            self.closed = False

        def request(self, method, path, body, headers):
            assert (method, path) == ("POST", "/v1/texts")
            calls.append((body, headers.copy(), self))
            self.mac = headers["X-Andrea-Mac"]
            valid = accept.sign("a"*64, "andrea/request/v1", method, path,
                                headers["X-Andrea-Time"], headers["X-Andrea-Nonce"], body.decode())
            assert (self.mac == valid) == (self.index != 2)
            self.status = 200 if self.index == 0 or fail == self.index else 403
            self.data = json.dumps({"value": {"connected": True, "writeConfigured": fail == "write"}})

        def getresponse(self):
            return self

        def getheader(self, key, default):
            if fail == "unsigned":
                return default
            return accept.sign("a"*64, "andrea/response/v1", self.mac, self.data)

        def read(self, size):
            if self.status == 403:
                return b"x" if fail == "body" else b""
            return self.data.encode()[:size]

        def close(self):
            self.closed = True

    monkeypatch.setattr(accept, "TailnetConnection", Connection)
    monkeypatch.setattr(accept.ReadBridge, "self_history", AsyncMock(return_value=[] if fail == "empty" else [{}]))
    return calls


def test_only_fixed_controls_and_one_scoped_read(monkeypatch, capsys):
    calls = simulate(monkeypatch)
    accept.verify(CONFIG, PEERS)
    assert len(calls) == 4 and calls[0][:2] == calls[1][:2]
    assert [json.loads(r[0])["op"] for r in calls] == ["health"]*3 + ["read_chat"]
    assert json.loads(calls[-1][0])["chat"].endswith("@example.invalid")
    assert all(r[2].closed for r in calls)
    accept.ReadBridge.self_history.assert_awaited_once()
    assert capsys.readouterr() == ("", "")


@pytest.mark.parametrize("fault", [1, 2, 3, "unsigned", "write", "body", "empty", "stale", "peer"])
def test_failed_control_blocks_checkpoint(monkeypatch, fault):
    calls = simulate(monkeypatch, fault)
    if fault == "stale":
        ticks = iter([1, 27])
        monkeypatch.setattr(accept.time, "monotonic", lambda: next(ticks))
    with pytest.raises(ValueError):
        accept.verify(CONFIG, PEERS[::-1] if fault == "peer" else PEERS)
    if fault != "empty":
        accept.ReadBridge.self_history.assert_not_awaited()
    assert all(r[2].closed for r in calls)
