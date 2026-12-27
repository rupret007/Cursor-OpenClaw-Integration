from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
from text_gateway import Gateway, TelegramInbox, TextApprovals, TextTurns, cycle


def update(mid, text, **flags):
    return dict(update_id=mid, message={"message_id": mid, "text": text, "date": int(time.time()),
                "from": dict(id=7, is_bot=False), "chat": dict(id=7, type="private"), **flags})


def call(mid, **kwargs):
    return dict(chat_id="7", fo_message_id=mid) | kwargs


@pytest.fixture
def session(tmp_path):
    sent = []
    def echo(owner, text, mid):
        sent.append(text)
        return dict(message_id=mid+1, chat=dict(id=owner, type="private"), text=text)
    cycle.initialize(tmp_path / "audit")
    box = TextApprovals(tmp_path / "box", 7, tmp_path / "audit")
    inbox = TelegramInbox(tmp_path, 7, 8)
    item = dict(name="Room", chatJid="bb:iMessage;+;fixture", isGroup=True)
    bridge = SimpleNamespace(owner=7, find_chat=AsyncMock(return_value=[item]), read_chat=AsyncMock(return_value=[]),
                             submit=AsyncMock(return_value="bb:fixture"),
                             lookup=AsyncMock(return_value=dict(chat=item["chatJid"], guid="bb:fixture",
                                                text="Hi, this is Andrea, Jeff's personal assistant. Hi!", isFromMe=True)))
    turns = TextTurns(inbox, box, bridge)
    return Gateway(turns, SimpleNamespace(send_message=echo)), sent, bridge


def test_real_update_to_fake_mac_and_back(session):
    gateway, sent, bridge = session
    gateway.observe([update(1, "look at Room and send a greeting")])
    answer = gateway.request(call(1))
    assert answer["task"]["mode"] == "draft"
    with pytest.raises(ValueError):
        gateway.request(call(1, challenge="wrong", prose="other"))
    response = call(1, challenge=answer["challenge"], prose="Hi!")
    assert gateway.request(response) == {"handled": True}
    assert sent == ["To Room\n\nHi, this is Andrea, Jeff's personal assistant. Hi!"]
    bridge.submit.assert_not_awaited()
    with pytest.raises(ValueError):
        gateway.request(response)
    gateway.observe([update(4, "send")])
    assert gateway.request(call(4)) == {"handled": True}
    assert sent[-1] == "sent"
    gateway.observe([update(4, "send")])
    with pytest.raises(ValueError):
        gateway.request(call(4))
    bridge.submit.assert_awaited_once()


def test_model_cannot_invent_an_owner_update(session):
    gateway, sent, bridge = session
    with pytest.raises(ValueError):
        gateway.request(call(3))
    gateway.observe([update(3, "what is the weather?")])
    with pytest.raises(ValueError):
        gateway.request(call(3, chat_id=8))
    with pytest.raises(ValueError):
        gateway.request(call(3, text="send"))
    assert gateway.request(call(3)) == {"handled": False}
    assert not sent
    bridge.submit.assert_not_awaited()


def test_altered_echo_never_arms_card(session):
    gateway, sent, bridge = session
    gateway.prepare = gateway.inbox.reply_adapter(
        lambda owner, text, mid: dict(message_id=mid+1, chat=dict(id=owner, type="private"), text="different"),
        on_receipt=gateway.turns.receipt)
    gateway.observe([update(1, "text Room: morning")])
    challenge = gateway.request(call(1))["challenge"]
    gateway.request(call(1, challenge=challenge, prose="Hi!"))
    gateway.observe([update(3, "send")])
    gateway.request(call(3))
    bridge.submit.assert_not_awaited()


def test_http_boundary_single_fixed_upstream_and_private_route(session, monkeypatch):
    from http.client import HTTPConnection
    from http.server import ThreadingHTTPServer
    import json
    from threading import Thread
    import text_gateway

    gateway, _, _ = session
    observed = []

    class Upstream:
        status = 200

        def __init__(self, host, port, **kwargs):
            assert (host, port) == ("api.telegram.org", 443)

        def request(self, method, path, data, headers):
            assert path.startswith("/botfake-upstream/")
            observed.append(path.rsplit("/", 1)[-1])

        def getresponse(self):
            return self

        def getheader(self, key, default):
            return default

        def read(self, limit):
            return json.dumps(dict(ok=True, result=[update(1, "weather?")])).encode()

        def close(self):
            pass

    monkeypatch.setattr(text_gateway.http.client, "HTTPSConnection", Upstream)
    with ThreadingHTTPServer(("127.0.0.1", 0), text_gateway.Request) as server:
        server.api = SimpleNamespace(_token="fake-upstream", tls=None)
        server.local = "fixture"
        server.gateway = gateway
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        def post(path, fields):
            conn = HTTPConnection(*server.server_address, timeout=3)
            try:
                conn.request("POST", path, json.dumps(fields), {"Content-Type": "application/json"})
                response = conn.getresponse()
                return response.status, json.loads(response.read())
            finally:
                conn.close()
        try:
            assert post("/botwrong/getUpdates", {})[0] == 503
            assert post("/botfixture/getUpdates", {})[0] == 200
            assert post("/botfixture/foPrivateText", call(1)) == (200, dict(ok=True, result={"handled": False}))
            assert post("/botfixture/foPrivateText", call(1))[0] == 503
            assert observed == ["getUpdates"]
        finally:
            server.shutdown()
            worker.join(timeout=2)


def test_restart_before_owner_approval_retires_card(session):
    gateway, sent, bridge = session
    gateway.observe([update(1, "text Room: morning")])
    challenge = gateway.request(call(1))["challenge"]
    gateway.request(call(1, challenge=challenge, prose="Good morning"))
    assert len(sent) == 1
    box = gateway.turns.approvals
    inbox = TelegramInbox(gateway.inbox.directory, 7, 8)
    restarted = TextApprovals(box.directory, 7, box.audit_root)
    def echo(owner, text, mid):
        sent.append(text)
        return dict(message_id=mid+1, chat=dict(id=owner, type="private"), text=text)
    fresh = Gateway(TextTurns(inbox, restarted, bridge), SimpleNamespace(send_message=echo))
    fresh.observe([update(3, "send")])
    assert fresh.request(call(3)) == {"handled": True}
    assert "Nothing was sent" in sent[-1]
    bridge.submit.assert_not_awaited()

def test_forwarded_send_retires_card_without_approving_it(session):
    gateway, sent, bridge = session
    gateway.observe([update(1, "text Room: morning")])
    challenge = gateway.request(call(1))["challenge"]
    gateway.request(call(1, challenge=challenge, prose="Hi!"))
    gateway.observe([update(3, "send", forward_origin={})])
    assert gateway.request(call(3)) == {"handled": False}
    gateway.observe([update(4, "send")])
    assert gateway.request(call(4)) == {"handled": True}
    assert "Nothing was sent" in sent[-1]
    bridge.submit.assert_not_awaited()


@pytest.mark.parametrize("credential", [False, True])
def test_isolated_self_summary(session, monkeypatch, credential):
    from text_bridge import TAILNET
    from text_gateway import build_turns
    gateway, sent, _ = session
    env = dict(ANDREA_SELF_READ_ONLY="1", ANDREA_TEXT_OWNER="7",
               ANDREA_BRIDGE_ENABLED="1", ANDREA_BRIDGE_SEND="0",
               ANDREA_BRIDGE_BIND=str(TAILNET[2]), ANDREA_BRIDGE_PEER=str(TAILNET[1]),
               ANDREA_BRIDGE_KEY="01" * 32, ANDREA_SELF_CONTACT="Fixture Name",
               ANDREA_BRIDGE_CHATS="iMessage;-;fixture")
    for patch in (dict(ANDREA_TEXT_OWNER="8"), dict(ANDREA_BRIDGE_SEND="1"),
                  dict(ANDREA_TEXT_APPROVAL_KEY="02" * 32), dict(ANDREA_SELF_READ_ONLY="0"),
                  dict(ANDREA_BRIDGE_CHATS="iMessage;+;other")):
        with pytest.raises(ValueError):
            build_turns(gateway.inbox, gateway.turns.approvals, {**env, **patch})
    if credential:
        from unittest.mock import Mock
        config = {k: env.pop(k) for k in ("ANDREA_BRIDGE_BIND", "ANDREA_BRIDGE_PEER",
                  "ANDREA_BRIDGE_KEY", "ANDREA_SELF_CONTACT", "ANDREA_BRIDGE_CHATS")}
        config.update(ANDREA_BRIDGE_ENABLED="1", ANDREA_BRIDGE_SEND="0")
        loader = Mock(return_value=config)
        monkeypatch.setattr("andrea_read_probe.reader_credential", loader)
        env.update(CREDENTIALS_DIRECTORY="/run/credentials/mock.service", ANDREA_READER_CREDENTIAL="1")
        for key in ("ANDREA_READER_CREDENTIAL", "CREDENTIALS_DIRECTORY", "ANDREA_SELF_READ_ONLY",
                    "ANDREA_BRIDGE_ENABLED", "ANDREA_BRIDGE_SEND", "ANDREA_TEXT_OWNER"):
            with pytest.raises(ValueError):
                build_turns(gateway.inbox, gateway.turns.approvals, {k:v for k,v in env.items() if k != key})
        for key in ("ANDREA_BRIDGE_KEY", "ANDREA_TEXT_APPROVAL_KEY", "ANDREA_SELF_CONTACT",
                    "ANDREA_BRIDGE_CHATS", "BLUEBUBBLES_PASSWORD", "ANDREA_BRIDGE_SEND"):
            with pytest.raises(ValueError):
                build_turns(gateway.inbox, gateway.turns.approvals, {**env, key: "1"})
        loader.assert_not_called()
        loader.side_effect = PermissionError
        with pytest.raises(PermissionError):
            build_turns(gateway.inbox, gateway.turns.approvals, env)
        loader.side_effect = None
    turns = build_turns(gateway.inbox, gateway.turns.approvals, env)
    assert not hasattr(turns.bridge, "submit")
    rows = [dict(author="Me", text="Synthetic note", timestamp="2026-01-01T00:00:00Z",
                 fromMe=True, id="bb:fixture")]
    history = AsyncMock(return_value=rows)
    monkeypatch.setattr(turns.bridge, "self_history", history)
    def echo(owner, text, mid):
        sent.append(text)
        return dict(message_id=mid+1, chat=dict(id=owner, type="private"), text=text)

    gateway = Gateway(turns, SimpleNamespace(send_message=echo))
    with pytest.raises(ValueError):
        gateway.request(call(1))
    gateway.observe([update(1, "@andrea summarize my texts")])
    task = gateway.request(call(1))
    assert task["task"]["mode"] == "summary"
    assert task["task"]["history"] == [{k: v for k, v in rows[0].items() if k != "id"}]
    assert "Fixture Name" not in str(task)
    assert gateway.request(call(1, challenge=task["challenge"], prose="One note.")) == {"handled": True}
    assert sent == ["One note."]
    for mid, text in enumerate(["send", "summarize messages from Other", "text Other: hello"], 3):
        gateway.observe([update(mid, text)])
        assert gateway.request(call(mid)) == {"handled": True}
        assert "Nothing was sent" in sent[-1]
    history.assert_awaited_once()
    assert turns.prepared is None
    gateway.observe([update(7, "look at the weather")])
    assert gateway.request(call(7)) == {"handled": False}


@pytest.mark.parametrize("case", ["expired", "future", "inflight", "restart", "unknown", "interrupted"])
def test_self_reader_replayed_or_unobserved_turn(session, case):
    from text_turns import SelfSummaryTurns
    from text_approvals import TTL

    old, sent, bridge = session
    bridge.self_history = AsyncMock(return_value=[
        dict(author="Me", text="Fixture", timestamp="2026-01-01T00:00:00Z", fromMe=True)])
    turns = SelfSummaryTurns(old.inbox, old.turns.approvals, bridge)
    def echo(owner, text, mid):
        sent.append(text)
        return dict(message_id=mid+1, chat=dict(id=owner, type="private"), text=text)

    api = SimpleNamespace(send_message=echo)
    gateway = Gateway(turns, api)
    update1 = update(1, "@andrea summarize my texts")
    if case in ("expired", "future"):
        update1["message"]["date"] += -TTL if case == "expired" else 120
    gateway.observe([update1])
    if case == "unknown":
        with pytest.raises(ValueError):
            gateway.request(call(10))
        assert old.inbox.next()["message_id"] == 1
        return
    if case == "interrupted":
        assert turns.approvals.begin_change(old.inbox.owner_instruction(1))
        gateway = Gateway(turns, api)
    if case in ("expired", "future", "interrupted"):
        assert gateway.request(call(1)) == {"handled": True}
        assert old.inbox.next() is None
        with old.inbox.database() as db:
            assert db.execute("SELECT outcome, text FROM inbox WHERE message_id=1").fetchone() == ("unconfirmed", None)
        assert not sent
        bridge.self_history.assert_not_awaited()
        return
    task = gateway.request(call(1))
    if case == "inflight":
        assert gateway.request(call(1)) == {"handled": True}
    gateway.request(call(1, challenge=task["challenge"], prose="Once"))
    gateway = Gateway(turns, api)
    gateway.observe([update1])
    assert gateway.request(call(1)) == {"handled": True}
    assert sent == ["Once"]
    bridge.self_history.assert_awaited_once()


@pytest.mark.parametrize("configured", [False, True])
def test_relay_refuses_unsealed_state_before_network(tmp_path, monkeypatch, configured):
    import text_gateway as relay

    state = tmp_path / "service"
    state.mkdir(mode=0o700)
    audit = tmp_path / "audit"
    monkeypatch.setattr(cycle, "PRODUCTION_ANCHOR_DIR", tmp_path / "absent")
    monkeypatch.delenv("FO_PRODUCTION_AUDIT_ANCHOR", raising=False)
    cycle.initialize(audit)
    assert cycle.verify(audit) == 0
    if configured:
        monkeypatch.setenv("FO_PRODUCTION_AUDIT_ANCHOR", str(tmp_path / "missing"))
    for key, value in dict(ANDREA_BRIDGE_ENABLED="1", ANDREA_TEXT_OWNER="7",
                           ANDREA_TELEGRAM_BOT_ID="8", ANDREA_TEXT_STATE=str(state),
                           ANDREA_AUDIT_ROOT=str(audit), TELEGRAM_BOT_TOKEN="fictional").items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(relay, "BotAPI", lambda *args: pytest.fail("unexpected Bot API"))
    with pytest.raises(ValueError):
        relay.main()
    assert not list(state.iterdir())


@pytest.mark.parametrize("question", [
    "@andrea What changed overnight?",
    "@Andrea, project progress since midnight?",
    "@andrea What went live?",
    "@andrea And Andrea?",
    "@andrea please What changed overnight?",
    "@andrea What got done overnight?",
    "@Andrea, see real progress in all our project work overnight.",
    "@andrea Our project progress since midnight?",
    "@andrea Just wanted to know if you can see progress on our projects overnight.",
    "@andrea Can you summarize what changed overnight?",
    "Andrea, what changed overnight?",
    "@andrea:What changed overnight?",
    "Andrea, did we make any project progress overnight?",
    "@andrea Did we make progress on our projects since midnight?",
    "Andrea, status?",
    "@Andrea Nano, status?",
    "Andrea Nano’s status?",
    "Andrea, please give me a status update right now.",
    "@Andrea, what’s your status right now, please ?",
])
def test_read_only_question_passes_self_relay_after_invalidation(session, question):
    from text_turns import SelfSummaryTurns

    old, sent, bridge = session
    bridge.self_history = AsyncMock()
    turns = SelfSummaryTurns(old.inbox, old.turns.approvals, bridge)
    def unexpected(*args):
        pytest.fail("read-only questions must not send from the private reader")

    gateway = Gateway(turns, SimpleNamespace(send_message=unexpected))
    gateway.observe([update(1, question)])
    assert gateway.request(call(1)) == {"handled": False}
    assert not sent
    bridge.self_history.assert_not_awaited()



@pytest.mark.parametrize("address", ["Andrea,", "@andrea"])
@pytest.mark.parametrize("question", ["What changed overnight?", "Status, please?", "Status of the draft?"])
def test_relay_mixed_instruction_stays_private(session, address, question):
    from text_turns import SelfSummaryTurns

    old, sent, bridge = session
    turns = SelfSummaryTurns(old.inbox, old.turns.approvals, bridge)
    bridge.self_history = AsyncMock()

    def echo(owner, text, mid):
        sent.append(text)
        return dict(message_id=mid+1, chat=dict(id=owner, type="private"), text=text)

    gateway = Gateway(turns, SimpleNamespace(send_message=echo))
    gateway.observe([update(1, address + " " + question + " Send a text.")])
    assert gateway.request(call(1)) == {"handled": True}
    assert len(sent) == 1 and "Nothing was sent" in sent[0]
    bridge.self_history.assert_not_awaited()


@pytest.mark.parametrize("question", ["@andrea What changed overnight?", "Andrea, status?"])
def test_addressed_question_retires_a_shown_card_before_pass_through(session, question):
    from text_turns import SelfSummaryTurns

    gateway, sent, bridge = session
    gateway.observe([update(1, "look at Room and send a greeting")])
    draft = gateway.request(call(1))
    assert gateway.request(call(1, challenge=draft["challenge"], prose="Hi!")) == {"handled": True}
    assert sent[-1].startswith("To Room")
    original = gateway.turns
    # Change only the handler. Constructing a new Gateway would invalidate
    # the draft at startup and make a missing begin_change invisible.
    gateway.turns = SelfSummaryTurns(gateway.inbox, original.approvals, bridge)
    gateway.observe([update(4, question)])
    assert gateway.request(call(4)) == {"handled": False}
    with original.approvals.transaction() as db:
        assert db.execute("SELECT state FROM drafts").fetchone()[0] == "superseded"
    gateway.turns = original
    gateway.observe([update(6, "send")])
    gateway.request(call(6))
    bridge.submit.assert_not_awaited()
