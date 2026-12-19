import asyncio
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import sys
import time

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import text_bridge as bridge
from text_approvals import TextApprovals, cycle, send_text

LOCAL = str(bridge.TAILNET[2])
PEER = str(bridge.TAILNET[1])
OUTSIDE = str(bridge.TAILNET.broadcast_address + 1)
ENV = dict(ANDREA_BRIDGE_ENABLED="1", ANDREA_BRIDGE_BIND=LOCAL,
           ANDREA_BRIDGE_PEER=PEER, ANDREA_BRIDGE_KEY="01" * 32,
           ANDREA_TEXT_APPROVAL_KEY="02" * 32)


@pytest.mark.parametrize("change", [
    dict(ANDREA_BRIDGE_ENABLED="0"), dict(ANDREA_BRIDGE_PEER="localhost"),
    dict(ANDREA_BRIDGE_BIND=OUTSIDE), dict(ANDREA_BRIDGE_PEER=LOCAL),
    dict(ANDREA_TEXT_APPROVAL_KEY="01" * 32), dict(ANDREA_BRIDGE_KEY=""),
])
def test_closed(change):
    with pytest.raises(ValueError):
        bridge.TextBridge(7, {**ENV, **change})


@pytest.mark.parametrize("failure", ["", "mac", "redirect", "size", "uncertain", "modified", "invalid"])
def test_node_vector_and_no_retry(monkeypatch, failure):
    calls = []
    monkeypatch.setattr(bridge.secrets, "token_hex", lambda count: "ab" * count)
    monkeypatch.setattr(bridge.time, "time", lambda: 1800000000)

    class Fake:
        status = 307 if failure == "redirect" else 200

        def __init__(self, host, port, **kwargs):
            assert (host, port) == (PEER, 38741)
            assert kwargs["source_address"] == (LOCAL, 0)

        def request(self, method, path, body, headers):
            calls.append(method)
            assert path == "/v1/texts" and body == b'{"op":"health"}'
            assert headers["X-Andrea-Mac"] == "04d1c289bb76b5cabd3aa0930cd0877bda8461fb786fef3f7cbb1f865e9d316c"
            if failure == "uncertain":
                raise OSError("sensitive diagnostics")

        def getresponse(self):
            return self

        def read(self, limit):
            if failure == "size":
                return b" " * limit
            if failure == "modified":
                return b'{"value":true}'
            if failure == "invalid":
                return b'{'
            return b'{"value":{"connected":true,"writeConfigured":false}}'

        def getheader(self, name, default):
            if failure == "invalid":
                mac = bridge.sign(ENV["ANDREA_BRIDGE_KEY"], "andrea/request/v1", "POST",
                                  bridge.PATH, "1800000000", "ab" * 16, '{"op":"health"}')
                return bridge.sign(ENV["ANDREA_BRIDGE_KEY"], "andrea/response/v1", mac, "{")
            return default if failure == "mac" else "9827480d8f2504d533af61f31451e37828b8b495098eb22a34a0b5f2d71060c9"

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(bridge, "TailnetConnection", Fake)
    client = bridge.TextBridge(7, ENV)
    if failure:
        with pytest.raises(RuntimeError, match="^Private bridge unavailable$"):
            client._exchange({"op": "health"})
    else:
        assert client._exchange({"op": "health"}) == dict(connected=True, writeConfigured=False)
    assert calls == ["POST", "closed"]


@pytest.mark.parametrize(("as_me", "legacy"), [(True, False), (False, False), (False, True)])
def test_consumed_owner_card_only(tmp_path, monkeypatch, as_me, legacy):
    root = tmp_path / "audit"
    cycle.initialize(root)
    box = TextApprovals(tmp_path / "private", 7, root)
    def dm(mid, text):
        return dict(chat=dict(type="private", id=7), date=int(time.time()), message_id=mid, text=text,
                    **{"from": dict(id=7, is_bot=False)})
    client = bridge.TextBridge(7, ENV)
    draft = box.propose(dm(1, "send as me" if as_me else "hello"),
                        "bb:iMessage;+;fixture", "Fixture", "Morning ☀")
    if legacy:
        # Recreate the old stored body and binding independently of Draft.card/binding.
        draft = replace(draft, text="Morning ☀\n– Andrea, Jeff's personal assistant")
        card = "To Fixture\n\n" + draft.text
        old = json.dumps([draft.approval, draft.chat, card, draft.expires], separators=(",", ":"))
        with box.transaction() as db:
            db.execute("UPDATE drafts SET body=?, binding=? WHERE approval=?",
                       (draft.text, hashlib.sha256(old.encode()).hexdigest(), draft.approval))
        assert draft.card() == card
    calls = []
    def exchange(request):
        calls.append(request["op"])
        if request["op"] == "send_text":
            payload = request["payload"]
            assert request["proof"] == bridge.sign("02" * 32, "andrea/send/v1", payload)
            item = json.loads(payload)
            assert item["owner"] == "7" and item["card"] == 2 and item["message"] == 3
            assert item["asMe"] is as_me and item["text"] == draft.text
            assert item["chat"] == draft.chat and item["approval"] == draft.approval
            return "bb:fixture"
        assert request == dict(op="read_chat", chat=draft.chat)
        return [dict(id="bb:fixture", fromMe=True, text=draft.text)]
    monkeypatch.setattr(client, "_exchange", exchange)
    with pytest.raises(ValueError):
        asyncio.run(client.submit(draft))
    assert not calls and box.presented(draft, 2, draft.card())
    assert asyncio.run(send_text(box, dm(3, "send"), client)) == "sent"
    assert asyncio.run(send_text(box, dm(4, "send"), client)) is None
    assert calls == ["send_text", "read_chat"]


PILOT = {k: v for k, v in ENV.items() if k != "ANDREA_TEXT_APPROVAL_KEY"}
PILOT.update(ANDREA_SELF_CONTACT="Avery Example", ANDREA_BRIDGE_CHATS="iMessage;-;fictional")
HIT = dict(name="Avery Example", chatJid="bb:iMessage;-;fictional", isGroup=False)
ROW = dict(id="bb:1", timestamp="2026-01-01T10:00:00Z", author="Avery Example",
           fromMe=False, text="Synthetic private fixture")


@pytest.mark.parametrize("change", [
    dict(ANDREA_TEXT_OWNER="7"), dict(ANDREA_TEXT_APPROVAL_KEY="02" * 32),
    dict(ANDREA_BRIDGE_SEND="1"),
])
def test_read_only_credentials(change):
    with pytest.raises(ValueError):
        bridge.ReadBridge({**PILOT, **change})


def test_read_scope_before_transport(monkeypatch):
    monkeypatch.setattr(bridge._Transport, "_exchange", lambda *a: pytest.fail("unexpected I/O"))
    client = bridge.ReadBridge(PILOT)
    assert not hasattr(client, "submit")
    for request in [dict(op="send_text"), dict(op="health", proof="extra"),
                    dict(op="read_chat", chat="bb:iMessage;+;other"),
                    dict(op="find_chat", query="other")]:
        with pytest.raises(ValueError):
            client._exchange(request)


@pytest.mark.parametrize("health,hits,rows", [
    ({"connected": True}, [HIT], [ROW]),
    ({"connected": True, "writeConfigured": True}, [HIT], [ROW]),
    ({"connected": False, "writeConfigured": False}, [HIT], [ROW]),
    (None, [HIT, HIT], [ROW]), (None, [dict(HIT, isGroup=True)], [ROW]),
    (None, [dict(HIT, name="Other")], [ROW]), (None, [dict(HIT, chatJid="bb:other")], [ROW]),
    (None, [HIT], [ROW, ROW]), (None, [HIT], [dict(ROW, author="")]),
    (None, [HIT], [ROW, dict(ROW, id="bb:2", timestamp="2025-01-01T00:00:00Z")]),
    (None, [HIT], [dict(ROW, id=f"bb:{n}") for n in range(31)]),
    (None, [HIT], []), (None, [HIT], [ROW]),
])
def test_probe_output(monkeypatch, capsys, health, hits, rows):
    for key in ("ANDREA_TEXT_OWNER", "ANDREA_TEXT_APPROVAL_KEY", "ANDREA_BRIDGE_SEND"):
        monkeypatch.delenv(key, raising=False)
    for key, val in PILOT.items():
        monkeypatch.setenv(key, val)
    calls = []

    def exchange(self, request):
        calls.append(request["op"])
        return {"health": health or {"connected": True, "writeConfigured": False},
                "find_chat": hits, "read_chat": rows}[request["op"]]

    monkeypatch.setattr(bridge._Transport, "_exchange", exchange)
    if health is None and hits == [HIT] and rows == [ROW]:
        bridge.probe(["--self-check"])
        assert capsys.readouterr().out.strip() == "connected; read-only; verified rows=1"
        assert calls == ["health", "find_chat", "read_chat"]
    else:
        with pytest.raises(ValueError):
            bridge.probe(["--self-check"])
        assert not capsys.readouterr().out
        if health or hits != [HIT]:
            assert "read_chat" not in calls
