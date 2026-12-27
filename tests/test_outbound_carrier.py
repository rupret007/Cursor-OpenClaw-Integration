"""The production outbox may record only a carrier confirmation.

These tests drive SyncServer and outbound.deliver. They do not replace the
delivery tool or the send method. A loopback carrier is the adapter.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import stat
import tempfile
import threading
from unittest import mock

import pytest


class Carrier(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0") or "0")
        raw = self.rfile.read(length) if length else b""
        self.server.seen.append(raw)
        if self.server.mode == "down":
            self.send_response(500)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        try:
            request = json.loads(raw)
        except json.JSONDecodeError:
            request = {}
        delivered = self.server.mode not in {"deny", "truncated", "contradictory"}
        payload = {
            "body": request.get("body"),
            "carrier": self.server.carrier_id,
            "delivered": delivered,
            "digest": request.get("digest"),
            "target": request.get("target"),
            "tool": request.get("tool"),
        }
        if self.server.mode == "inexact":
            payload["digest"] = "0" * 64
        elif self.server.mode == "incomplete":
            payload = {"delivered": False}
        elif self.server.mode == "oversize":
            payload["padding"] = "x" * 4096
        data = json.dumps(payload).encode()
        if self.server.mode == "contradictory":
            data = b'{"delivered": true, ' + data[1:]
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        if self.server.mode == "truncated":
            self.send_header("Content-Length", str(len(data) + 1))
            self.send_header("Connection", "close")
        else:
            self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        return


def serve(mode):
    server = ThreadingHTTPServer(("127.0.0.1", 0), Carrier)
    server.mode = mode
    server.seen = []
    server.carrier_id = "carrier-" + "a1b2c3d4"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def _server(db_path, monkeypatch):
    monkeypatch.setenv("ANDREA_SYNC_DB", str(db_path))
    monkeypatch.setenv("ANDREA_SYNC_TELEGRAM_NOTIFIER", "0")
    monkeypatch.setenv("ANDREA_SYNC_BACKGROUND_ENABLED", "0")
    monkeypatch.setenv("ANDREA_SYNC_TELEGRAM_WEBHOOK_AUTOFIX", "0")
    monkeypatch.setenv("ANDREA_SYNC_PUBLIC_BASE", "")
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("ANDREA_OUTBOUND_CARRIER", raising=False)
    from services.andrea_sync.server import SyncServer

    monkeypatch.setattr(SyncServer, "_run_queue", lambda self: None)
    return SyncServer()


def _submit(server, external_id, text, message_id):
    from services.andrea_sync.bus import handle_command
    from services.andrea_sync.schema import CommandType

    return str(handle_command(
        server.conn,
        {
            "command_type": CommandType.SUBMIT_USER_MESSAGE.value,
            "channel": "telegram",
            "external_id": external_id,
            "payload": {
                "text": text,
                "chat_id": 9104,
                "message_id": message_id,
                "from_user": 77,
            },
        },
    )["task_id"])


def _draft(server, external_id, message_id):
    drafted = _submit(server, external_id, "Tell Candace hi from you", message_id)
    with mock.patch.object(
        server,
        "_resolve_messaging_capability",
        return_value={
            "skill_key": "bluebubbles",
            "label": "text messaging",
            "truth": {"status": "verified_available"},
        },
    ):
        server._handle_task_followups(drafted)
    pending = server._load_pending_outbound_draft(drafted)
    assert pending.get("target") == "Candace"
    assert pending.get("message") == "Hi Candace, this is Andrea, Jeff's personal assistant. hi from you"
    return drafted, pending


def _confirm(server, external_id, message_id):
    from services.andrea_sync.projector import project_task_dict

    confirmed = _submit(server, external_id, "send it", message_id)
    server._handle_task_followups(confirmed)
    projection = project_task_dict(server.conn, confirmed, "telegram")
    assistant = projection["meta"]["assistant"]
    return confirmed, assistant["reason"], assistant["last_reply"]


def _stored(server):
    path = server.outbound_outbox
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def _successes(server):
    return [row for row in _stored(server) if row.get("delivered") is True]


def test_unconfirmed_delivery_is_not_recorded(tmp_path, monkeypatch):
    """No carrier, a refusal, and an HTTP failure must not look like a send."""
    db = Path(tempfile.mkstemp(suffix=".db")[1])
    try:
        server = _server(db, monkeypatch)
        assert server.outbound_delivery_tool.__func__.__name__ == "_deliver_outbound"
        drafted, pending = _draft(server, "tg-carrier-none", 901)
        from services.andrea_sync.outbound import deliver

        with pytest.raises(ValueError, match="carrier"):
            deliver(pending, server.outbound_outbox)
        _confirmed, reason, reply = _confirm(server, "tg-carrier-none-send", 902)
        assert reason != "outbound_message_sent"
        assert "I sent it" not in reply
        assert server._load_pending_outbound_draft(drafted).get("digest") == pending["digest"]
        assert _successes(server) == []

        denied = serve("deny")
        try:
            monkeypatch.setenv(
                "ANDREA_OUTBOUND_CARRIER",
                f"http://127.0.0.1:{denied.server_address[1]}/deliver",
            )
            with pytest.raises(ValueError, match="carrier"):
                deliver(pending, server.outbound_outbox)
            assert denied.seen
            request = json.loads(denied.seen[0])
            assert "delivered" not in request
            assert request.get("carrier") != denied.carrier_id
            _confirmed, reason, reply = _confirm(server, "tg-carrier-deny-send", 903)
            assert reason != "outbound_message_sent"
            assert "I sent it" not in reply
            assert server._load_pending_outbound_draft(drafted)
            assert _successes(server) == []
            assert len(denied.seen) == 2
        finally:
            denied.shutdown()

        down = serve("down")
        try:
            monkeypatch.setenv(
                "ANDREA_OUTBOUND_CARRIER",
                f"http://127.0.0.1:{down.server_address[1]}/deliver",
            )
            with pytest.raises(ValueError, match="carrier"):
                deliver(pending, server.outbound_outbox)
            assert down.seen
            assert _successes(server) == []
        finally:
            down.shutdown()
    finally:
        db.unlink(missing_ok=True)


def _bound_draft():
    from services.andrea_sync.outbound import bind_draft, new_nonce

    return bind_draft(
        target="Candace",
        body="hi from you",
        principal="principal-1",
        origin={"channel": "telegram", "chat_id": "9104", "message_id": "1"},
        expires_at=1_900_000_000,
        nonce=new_nonce(),
        skill_key="bluebubbles",
        label="text messaging",
        created_at=1.0,
    )


@pytest.mark.parametrize("mode", ["down", "oversize", "inexact", "incomplete", "truncated", "contradictory"])
def test_ambiguous_carrier_reply_keeps_confirmation_in_manual_check(tmp_path, monkeypatch, mode):
    server = _server(tmp_path / "sync.db", monkeypatch)
    carrier = serve(mode)
    try:
        monkeypatch.setenv(
            "ANDREA_OUTBOUND_CARRIER",
            f"http://127.0.0.1:{carrier.server_address[1]}/deliver",
        )
        drafted, draft = _draft(server, "tg-ambiguous-draft", 911)
        _, first_reason, first_reply = _confirm(server, "tg-ambiguous-first", 912)
        _, next_reason, next_reply = _confirm(server, "tg-ambiguous-repeat", 913)

        assert len(carrier.seen) == 1
        assert json.loads(carrier.seen[0])["digest"] == draft["digest"]
        assert first_reason == next_reason == "outbound_message_needs_check"
        assert "manual check" in first_reply and "manual check" in next_reply
        assert _stored(server) == []
        assert server._load_pending_outbound_draft(drafted)["digest"] == draft["digest"]
        pending = server.outbound_outbox.with_name(server.outbound_outbox.name + ".pending")
        assert json.loads(pending.read_text(encoding="utf-8"))[draft["digest"]]["state"] == "pending"
    finally:
        carrier.shutdown()
        carrier.server_close()
        server.conn.close()


def test_confirmed_send_is_not_retried_after_local_receipt_failure(tmp_path, monkeypatch):
    """A confirmed carrier response that is not durably recorded must not be sent again.

    This is the offline repro: the carrier returns one exact receipt, local
    serialization of that receipt raises, the serializer is restored, and the
    same draft is delivered again. The carrier must not be called twice.
    """
    import services.andrea_sync.outbound as outbound

    carrier = serve("confirm")
    try:
        monkeypatch.setenv(
            "ANDREA_OUTBOUND_CARRIER",
            f"http://127.0.0.1:{carrier.server_address[1]}/deliver",
        )
        draft = _bound_draft()
        outbox = tmp_path / "outbox.jsonl"
        real_dumps = outbound.json.dumps

        def dumps(payload, *args, **kwargs):
            if (isinstance(payload, dict) and payload.get("source") == "tool"
                    and payload.get("delivered") is True):
                raise RuntimeError("local receipt serialization failed")
            return real_dumps(payload, *args, **kwargs)

        monkeypatch.setattr(outbound.json, "dumps", dumps)
        with pytest.raises(outbound.DeliveryUncertain, match="manual check"):
            outbound.deliver(draft, outbox)
        monkeypatch.setattr(outbound.json, "dumps", real_dumps)
        pending_file = outbox.with_name(outbox.name + ".pending")
        assert draft["digest"] in pending_file.read_text(encoding="utf-8")
        assert stat.S_IMODE(pending_file.stat().st_mode) == 0o600
        assert len(carrier.seen) == 1
        with pytest.raises(outbound.DeliveryUncertain, match="manual check"):
            outbound.deliver(draft, outbox)
        assert len(carrier.seen) == 1
        request = json.loads(carrier.seen[0])
        assert request["digest"] == draft["digest"]
        assert "delivered" not in request
    finally:
        carrier.shutdown()


def test_a_pending_send_is_recorded_from_a_digest_query_without_another_post(tmp_path, monkeypatch):
    """When a later query can prove the digest, record that receipt and do not POST again."""
    import services.andrea_sync.outbound as outbound

    carrier = serve("confirm")
    try:
        monkeypatch.setenv(
            "ANDREA_OUTBOUND_CARRIER",
            f"http://127.0.0.1:{carrier.server_address[1]}/deliver",
        )
        draft = _bound_draft()
        outbox = tmp_path / "outbox.jsonl"
        real_dumps = outbound.json.dumps

        def dumps(payload, *args, **kwargs):
            if (isinstance(payload, dict) and payload.get("source") == "tool"
                    and payload.get("delivered") is True):
                raise RuntimeError("local receipt serialization failed")
            return real_dumps(payload, *args, **kwargs)

        monkeypatch.setattr(outbound.json, "dumps", dumps)
        with pytest.raises(outbound.DeliveryUncertain):
            outbound.deliver(draft, outbox)
        monkeypatch.setattr(outbound.json, "dumps", real_dumps)
        request = json.loads(carrier.seen[0])
        receipt = {
            "body": request["body"],
            "carrier": carrier.carrier_id,
            "delivered": True,
            "digest": request["digest"],
            "source": "tool",
            "target": request["target"],
            "tool": request["tool"],
        }
        monkeypatch.setattr(outbound, "_query_carrier", lambda _draft: receipt)
        found = outbound.deliver(draft, outbox)
        assert found["digest"] == draft["digest"]
        assert found["carrier"] == carrier.carrier_id
        assert len(carrier.seen) == 1
        again = outbound.deliver(draft, outbox)
        assert again["digest"] == draft["digest"]
        assert len(carrier.seen) == 1
    finally:
        carrier.shutdown()


def test_the_server_surfaces_an_unrecorded_confirmation_for_manual_check(tmp_path, monkeypatch):
    """The production confirmation path must not call the carrier again or say the message was sent."""
    import services.andrea_sync.outbound as outbound

    db = Path(tempfile.mkstemp(suffix=".db")[1])
    carrier = serve("confirm")
    try:
        server = _server(db, monkeypatch)
        monkeypatch.setenv(
            "ANDREA_OUTBOUND_CARRIER",
            f"http://127.0.0.1:{carrier.server_address[1]}/deliver",
        )
        drafted, _pending = _draft(server, "tg-uncertain", 921)
        real_dumps = outbound.json.dumps

        def dumps(payload, *args, **kwargs):
            if (isinstance(payload, dict) and payload.get("source") == "tool"
                    and payload.get("delivered") is True):
                raise RuntimeError("local receipt serialization failed")
            return real_dumps(payload, *args, **kwargs)

        monkeypatch.setattr(outbound.json, "dumps", dumps)
        _confirmed, reason, reply = _confirm(server, "tg-uncertain-send", 922)
        assert reason != "outbound_message_sent"
        assert "I sent it" not in reply
        assert "manual check" in reply
        assert server._load_pending_outbound_draft(drafted)
        assert len(carrier.seen) == 1
        monkeypatch.setattr(outbound.json, "dumps", real_dumps)
        _again, reason, reply = _confirm(server, "tg-uncertain-again", 923)
        assert reason != "outbound_message_sent"
        assert "I sent it" not in reply
        assert "manual check" in reply
        assert len(carrier.seen) == 1
        assert server._load_pending_outbound_draft(drafted)
    finally:
        carrier.shutdown()
        db.unlink(missing_ok=True)


def test_exact_confirmation_records_the_carrier_result_once(tmp_path, monkeypatch):
    """The stored receipt is the carrier response, and a second confirm does not send again."""
    db = Path(tempfile.mkstemp(suffix=".db")[1])
    carrier = serve("confirm")
    try:
        server = _server(db, monkeypatch)
        monkeypatch.setenv(
            "ANDREA_OUTBOUND_CARRIER",
            f"http://127.0.0.1:{carrier.server_address[1]}/deliver",
        )
        drafted, pending = _draft(server, "tg-carrier-yes", 911)
        from services.andrea_sync.outbound import receipt_matches

        confirmed, reason, reply = _confirm(server, "tg-carrier-yes-send", 912)
        assert reason == "outbound_message_sent"
        assert "Candace" in reply
        assert "I sent it" in reply
        assert server._load_pending_outbound_draft(confirmed) in (None, {})
        assert not server._load_pending_outbound_draft(drafted)
        stored = _stored(server)
        assert len(stored) == 1
        assert stored[0]["carrier"] == carrier.carrier_id
        assert stored[0]["delivered"] is True
        assert receipt_matches(pending, stored[0])
        request = json.loads(carrier.seen[0])
        assert request["body"] == "Hi Candace, this is Andrea, Jeff's personal assistant. hi from you"
        assert request["target"] == "Candace"
        assert request["digest"] == pending["digest"]
        assert "delivered" not in request
        assert request.get("carrier") != carrier.carrier_id
        again = server.outbound_delivery_tool(pending)
        assert again["carrier"] == carrier.carrier_id
        assert len(carrier.seen) == 1
        _confirm(server, "tg-carrier-yes-again", 913)
        assert _stored(server) == stored
        assert len(carrier.seen) == 1
    finally:
        carrier.shutdown()
        db.unlink(missing_ok=True)


def _update(mid, text, **extra):
    return {"update_id": mid, "message": {
        "message_id": mid, "from": {"id": 7, "is_bot": False},
        "chat": {"id": 7, "type": "private"}, "text": text, **extra,
    }}


def _telegram_turn(server, mid, text, *, verified=True, **extra):
    from services.andrea_sync.adapters.telegram import update_to_command
    from services.andrea_sync.bus import handle_command

    command = update_to_command(_update(mid, text, **extra))
    tid = handle_command(server.conn, command, verified_telegram=verified)["task_id"]
    with mock.patch.object(server, "_resolve_messaging_capability", return_value={
        "skill_key": "bluebubbles", "truth": {"status": "verified_available"},
    }):
        server._handle_task_followups(tid)
    return tid, server._task_snapshot(tid)["projection"]["meta"]["assistant"]


def test_exact_card_survives_projection_telegram_and_send(tmp_path, monkeypatch):
    from services.andrea_sync.adapters import telegram
    from services.andrea_sync.outbound import draft_binding_ok

    server = _server(tmp_path / "sync.db", monkeypatch)
    code = "\n```py\n  a - b  # @andrea — literal\n```\n"
    body = "Doors — 7–9." + code + "x" * 2100 + "."
    expected = "Hi Travis, this is Andrea, Jeff's personal assistant. Doors, 7–9." + code + "x" * 2100 + "."
    server.telegram_notifier_enabled = True
    server.telegram_bot_token = "fixture"
    tid, assistant = _telegram_turn(server, 1, "@Andrea Text Travis: " + body)
    draft = server._load_pending_outbound_draft(tid)
    assert draft_binding_ok(draft) and draft["message"] == expected
    assert assistant["last_reply"] == server._outbound_draft_reply(draft)
    with mock.patch.object(telegram.urllib.request, "urlopen") as send:
        send.return_value.__enter__.return_value.read.return_value = json.dumps({
            "ok": True, "result": {"chat": {"id": 7}, "text": assistant["last_reply"]},
        }).encode()
        server._handle_task_followups(tid)
        assert json.loads(send.call_args.args[0].data)["text"] == assistant["last_reply"]
    server.telegram_notifier_enabled = False
    server.outbound_delivery_tool = mock.Mock(return_value={
        "delivered": True, "tool": "bluebubbles", "source": "tool", "digest": draft["digest"],
        "target": "Travis", "body": expected,
    })
    _, result = _telegram_turn(server, 2, "send it")
    assert result["reason"] == "outbound_message_sent"
    server.outbound_delivery_tool.assert_called_once_with(draft)


def test_ordinary_telegram_reply_normalizes_only_prose_for_jeff(tmp_path, monkeypatch):
    from services.andrea_sync.adapters import telegram
    from services.andrea_sync.andrea_router import _finalize_direct_surface_reply
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "reply", "When is sound-check?", 8)
    text = "Sound-check — 7–9. Run `a - b`."
    expected = "Sound-check, 7–9. Run `a - b`."
    assert _finalize_direct_surface_reply(text, user_seed="When?") == expected
    server._append_task_event(tid, EventType.ASSISTANT_REPLIED, {
        "text": text, "route": "direct", "reason": "short_general_request",
    })
    server.telegram_notifier_enabled = True
    server.telegram_bot_token = "fixture"
    with mock.patch.object(telegram, "send_text_message") as send:
        server._handle_task_followups(tid)
        assert send.call_args.kwargs["text"] == expected
    assert server._task_snapshot(tid)["projection"]["meta"]["assistant"]["last_reply"] == text


def test_sender_change_uses_private_openclaw_owner_and_requires_new_confirmation(tmp_path, monkeypatch):
    from services.andrea_sync.adapters.telegram import update_to_command

    server = _server(tmp_path / "sync.db", monkeypatch)
    monkeypatch.delenv("ANDREA_TEXT_OWNER", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    config = tmp_path / "config.json"
    monkeypatch.setenv("OPENCLAW_CONFIG_PATH", str(config))
    update = _update(2, "send as me")
    assert not update_to_command(update)["payload"]["original_owner_dm"]
    settings = {"commands": {"ownerAllowFrom": ["telegram:7"]}, "channels": {"telegram": {
        "enabled": True, "dmPolicy": "allowlist", "groupPolicy": "disabled", "allowFrom": ["7"],
        "execApprovals": {"enabled": True, "approvers": ["7"]},
    }}}
    config.write_text(json.dumps(settings))
    server.outbound_delivery_tool = mock.Mock()
    tid, _ = _telegram_turn(server, 1, "Tell Travis Ready — come in!")
    first = server._load_pending_outbound_draft(tid)
    assert first["message"].startswith("Hi Travis, this is Andrea")
    _, rejected = _telegram_turn(server, 2, "send as me", verified=False)
    assert rejected["reason"] == "outbound_sender_unverified"
    assert server._load_pending_outbound_draft(tid) == first
    _, changed = _telegram_turn(server, 3, "@Andrea send as me")
    new = server._load_pending_outbound_draft(tid)
    assert new["message"] == "Ready, come in!" and new["digest"] != first["digest"]
    assert changed["last_reply"] == server._outbound_draft_reply(new)
    server.outbound_delivery_tool.assert_not_called()
    settings["commands"]["ownerAllowFrom"] = ["telegram:8"]
    config.write_text(json.dumps(settings))
    assert not update_to_command(update)["payload"]["original_owner_dm"]


@pytest.mark.parametrize("change", [
    {"forward_from": {}}, {"forward_origin": {}}, {"quote": {}}, {"via_bot": {}}, {"edit_date": 1},
    {"from": {"id": 7, "is_bot": True}}, {"from": {"id": 9, "is_bot": False}},
    {"chat": {"id": 7, "type": "group"}}, {"business_connection_id": "id"}, {"reply_to_message": {}},
])
def test_owner_verification_rejects_untrusted_metadata(monkeypatch, change):
    from services.andrea_sync.adapters.telegram import update_to_command

    monkeypatch.setenv("ANDREA_TEXT_OWNER", "7")
    update = _update(1, "Text Travis: Ready, send as me", **change)
    assert not update_to_command(update)["payload"]["original_owner_dm"]


def test_inline_owner_instruction_and_oversize_review(tmp_path, monkeypatch):
    server = _server(tmp_path / "sync.db", monkeypatch)
    monkeypatch.delenv("ANDREA_TEXT_OWNER", raising=False)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "7")
    tid, meta = _telegram_turn(server, 1, "Text Travis: Done - thanks. Send as me.")
    assert server._load_pending_outbound_draft(tid)["message"] == "Done, thanks."
    assert meta["reason"] == "outbound_message_drafted"
    _, meta = _telegram_turn(server, 2, "Tell Travis " + "🎸" * 2050)
    assert meta["reason"] == "outbound_message_too_long"
    assert not server._load_pending_outbound_draft(tid)


def test_pending_legacy_sync_draft_keeps_its_body_digest_and_visible_card(tmp_path, monkeypatch):
    import hashlib

    from services.andrea_sync.adapters import telegram
    from services.andrea_sync.outbound import draft_binding_ok
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "old", "Tell Travis Hi", 8)
    body = "Hi  —  `a - b`\n– Andrea, Jeff's personal assistant"
    fields = {
        "action": "send_message", "target": "Travis", "body": body, "expires_at": 2000000000,
        "nonce": "old-nonce", "principal": server._task_principal_id(tid),
        "origin": {"channel": "telegram", "chat_id": "9104", "message_id": "8"},
    }
    digest = hashlib.sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    old = {**fields, "digest": digest, "skill_key": "bluebubbles"}
    old["message"] = old.pop("body")
    server._save_pending_outbound_draft(tid, old)
    assert server._load_pending_outbound_draft(tid) == old
    assert not draft_binding_ok({**old, "message": body.replace("—", ",")})
    card = server._outbound_draft_reply(old)
    server._append_task_event(tid, EventType.ASSISTANT_REPLIED, {
        "text": card, "route": "direct", "reason": "outbound_message_drafted",
    })
    server.telegram_bot_token = "fixture"
    server.telegram_notifier_enabled = True
    with mock.patch.object(telegram.urllib.request, "urlopen") as send:
        send.return_value.__enter__.return_value.read.return_value = json.dumps({
            "ok": True, "result": {"chat": {"id": 9104}, "text": card},
        }).encode()
        server._handle_task_followups(tid)
        assert json.loads(send.call_args.args[0].data)["text"] == card
    server.outbound_delivery_tool = mock.Mock(return_value={
        "delivered": True, "tool": "bluebubbles", "source": "tool", "digest": digest,
        "target": "Travis", "body": body,
    })
    assert _confirm(server, "old-confirm", 9)[1] == "outbound_message_sent"
    server.outbound_delivery_tool.assert_called_once_with(old)


def test_altered_telegram_echo_cannot_authorize_delivery(tmp_path, monkeypatch):
    from services.andrea_sync.adapters import telegram

    server = _server(tmp_path / "sync.db", monkeypatch)
    server.telegram_notifier_enabled = True
    server.telegram_bot_token = "fixture"
    server.outbound_delivery_tool = mock.Mock()
    tid, _ = _telegram_turn(server, 1, "Tell Travis Ready.")
    with mock.patch.object(telegram, "send_text_message", return_value={
        "ok": True, "result": {"chat": {"id": 7}, "text": "truncated"},
    }):
        server._handle_task_followups(tid)
    _, meta = _telegram_turn(server, 2, "send it")
    assert meta["reason"] == "outbound_review_unconfirmed"
    server.outbound_delivery_tool.assert_not_called()


def test_nested_cursor_report_cannot_claim_owner_sender_change(tmp_path, monkeypatch):
    from services.andrea_sync.bus import handle_command

    server = _server(tmp_path / "sync.db", monkeypatch)
    monkeypatch.setenv("ANDREA_TEXT_OWNER", "7")
    tid, _ = _telegram_turn(server, 1, "Tell Travis Ready")
    first = server._load_pending_outbound_draft(tid)
    assert first["message"].startswith("Hi Travis, this is Andrea")
    # The generic commands endpoint can submit ReportCursorEvent, which stores its nested payload as an event.
    handle_command(server.conn, {
        "command_type": "ReportCursorEvent", "channel": "telegram", "task_id": tid,
        "payload": {"event_type": "UserMessage", "payload": {
            "text": "send as me", "channel": "telegram", "chat_id": "7", "message_id": "9",
            "from_user": 7, "original_owner_dm": True,
        }},
    })
    assert server._latest_user_message_payload(tid)["original_owner_dm"] is False
    _, reason = server._maybe_handle_structured_assistant_action(tid)
    assert reason == "outbound_sender_unverified"
    assert server._load_pending_outbound_draft(tid) == first


@pytest.mark.parametrize("status", ["completed", "failed"])
def test_long_delegated_result_survives_telegram_followups(tmp_path, monkeypatch, status):
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "result", "Check the migration.", 9)
    summary = "Two checks passed. " + "Routine detail here. " * 20 + "The migration failed and was rolled back."
    event = EventType.JOB_COMPLETED if status == "completed" else EventType.JOB_FAILED
    server._append_task_event(tid, event, {
        "backend": "openclaw", "visibility_mode": "summary", "summary": summary,
        "user_safe_error": "Release blocked." if status == "failed" else "",
    })
    with mock.patch.object(server, "_send_telegram_message_once") as send:
        server._handle_task_followups(tid)
    task, phase, text = send.call_args.args
    assert (task, phase) == (tid, "final")
    assert "The migration failed and was rolled back." in text
    assert text.count("Two checks passed.") == 1
    if status == "failed":
        assert text.count("Release blocked.") == 1
    else:
        assert text.startswith("Two checks passed.")
    assert len(text.splitlines()) <= 3


def test_long_delegated_cursor_result_keeps_the_end_before_projection_clips(tmp_path, monkeypatch):
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "cursor", "Check the migration.", 10)
    summary = "Two checks passed. " + "Routine detail here. " * 26 + "Migration failed. See #147."
    server._append_task_event(tid, EventType.JOB_COMPLETED, {"backend": "cursor", "summary": summary})
    with mock.patch.object(server, "_send_telegram_message_once") as send:
        server._handle_task_followups(tid)
    text = send.call_args.args[2]
    assert text.endswith("Migration failed. See #147.")
    assert text.startswith("Two checks passed.")


def test_failed_telegram_job_without_result_does_not_echo_the_request(tmp_path, monkeypatch):
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "failed", "Check the migration.", 11)
    server._append_task_event(tid, EventType.JOB_FAILED, {
        "backend": "cursor", "user_safe_error": "Deployment blocked.", "message": "private detail",
    })
    with mock.patch.object(server, "_send_telegram_message_once") as send:
        server._handle_task_followups(tid)
    text = send.call_args.args[2]
    assert text == "I could not complete your request.\nFailure: Deployment blocked."


def test_failed_telegram_job_without_safe_error_keeps_internal_text_private(tmp_path, monkeypatch):
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "unavailable", "Check the migration.", 12)
    server._append_task_event(tid, EventType.JOB_FAILED, {"backend": "cursor", "message": "private detail"})
    with mock.patch.object(server, "_send_telegram_message_once") as send:
        server._handle_task_followups(tid)
    assert send.call_args.args[2] == "I could not complete your request."


def test_long_delegated_progress_keeps_the_blocker_through_sync(tmp_path, monkeypatch):
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "progress", "Check the migration.", 13)
    server._append_task_event(tid, EventType.JOB_STARTED, {"backend": "cursor"})
    update = "Two checks passed. " + "Routine detail here. " * 26 + "Migration blocked."
    server._append_task_event(tid, EventType.JOB_PROGRESS, {"message": update, "force_telegram_note": True})
    with mock.patch.object(server, "_send_telegram_message_once") as send:
        server._handle_task_followups(tid)
    assert send.call_args.args[2].splitlines()[0] == update


@pytest.mark.parametrize("route", ["direct", "delegated"])
def test_telegram_preserves_requested_utc_iso_answer(tmp_path, monkeypatch, route):
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "timestamp", "When does it expire? Give the time in UTC ISO format.", 14)
    answer = "The certificate expires 2027-12-27T00:00:23.123456Z."
    raw = "Model fallback: fixture/other\n" + answer
    if route == "direct":
        server._append_task_event(tid, EventType.ASSISTANT_REPLIED, {"text": raw, "route": "direct"})
    else:
        server._append_task_event(tid, EventType.JOB_COMPLETED, {"backend": "cursor", "summary": raw})
    with mock.patch.object(server, "_send_telegram_message_once") as send:
        server._handle_task_followups(tid)
    assert send.call_args.args[2] == answer


def test_telegram_converts_a_bare_utc_answer_when_central_was_requested(tmp_path, monkeypatch):
    from services.andrea_sync.schema import EventType

    server = _server(tmp_path / "sync.db", monkeypatch)
    tid = _submit(server, "local-time", "Convert the UTC timestamp to Central time.", 15)
    server._append_task_event(tid, EventType.ASSISTANT_REPLIED, {"text": "2027-01-01T01:15:00Z", "route": "direct"})
    with mock.patch.object(server, "_send_telegram_message_once") as send:
        server._handle_task_followups(tid)
    assert send.call_args.args[2] == "Dec 31, 2026, 7:15 PM CT"


def _final_text(server, external_id, message_id, summary, *, status="completed", **payload):
    from services.andrea_sync.schema import EventType

    tid = _submit(server, external_id, "Check the migration.", message_id)
    event = EventType.JOB_COMPLETED if status == "completed" else EventType.JOB_FAILED
    server._append_task_event(tid, event, {
        "backend": "openclaw", "visibility_mode": "summary", "summary": summary, **payload,
    })
    with mock.patch.object(server, "_send_telegram_message_once") as send:
        server._handle_task_followups(tid)
    return send.call_args.args[2]


@pytest.mark.parametrize("status", ["completed", "failed"])
@pytest.mark.parametrize("notice", ["Model fallback: fixture/other\n", ""])
@pytest.mark.parametrize("heading", ["## Summary\n", "- ## Summary ##\n", "## Summary "])
def test_a_leading_heading_does_not_drop_the_result(tmp_path, monkeypatch, status, notice, heading):
    server = _server(tmp_path / "sync.db", monkeypatch)
    summary = notice + heading + "Two checks passed.\nMigration failed and was rolled back."
    text = _final_text(server, "heading", 16, summary, status=status)
    assert "Two checks passed." in text
    assert "Migration failed and was rolled back." in text
    assert "Summary" in text
    assert "#" not in text and "Model fallback" not in text
    assert "I don’t have a summary" not in text


def _mid_report_disaster(repeat):
    routine = [f"The {name} service was reviewed and its settings match the plan. " for name in (
        "billing", "catalog", "search", "email", "calendar", "gateway", "archive", "profile", "report", "queue",
    )] * repeat
    middle = len(routine) // 2
    return ("Two checks passed. " + "".join(routine[:middle]) + "Customer data was wiped from production. "
            + "".join(routine[middle:]) + "The change is ready for review.")


@pytest.mark.parametrize("status", ["completed", "failed"])
@pytest.mark.parametrize("repeat", [1, 6])
def test_sync_followup_keeps_a_mid_report_disaster(tmp_path, monkeypatch, status, repeat):
    server = _server(tmp_path / "sync.db", monkeypatch)
    summary = _mid_report_disaster(repeat)
    text = _final_text(server, "disaster", 17, summary, status=status)
    assert "Customer data was wiped from production." in text
    assert text.endswith("The change is ready for review.")
    if repeat == 1:
        assert 700 < len(summary) < 900
        assert summary in text
    else:
        assert len(summary) > 2000
        assert "omitted)" in text
        assert len(text) < 1100


def test_sync_followup_keeps_the_ending_of_a_result_over_2000_characters(tmp_path, monkeypatch):
    server = _server(tmp_path / "sync.db", monkeypatch)
    summary = "Two checks passed. " + "Routine detail here. " * 300 + "The database was deleted."
    text = _final_text(server, "ending", 18, summary)
    assert text.startswith("Two checks passed.")
    assert text.endswith("The database was deleted.")


@pytest.mark.parametrize(("summary", "lead", "finding"), [
    ("I looked at the service logs. I then compared the metrics with last week. The site is healthy.",
     "The site is healthy.", "I looked at the service logs."),
    (" ".join(f"Check {n} passed with 0 errors." for n in range(1, 41)) + " The database was deleted. Ready for review.",
     "Check 1 passed with 0 errors.", "The database was deleted."),
])
def test_worker_narrative_does_not_replace_the_hybrid_answer(tmp_path, monkeypatch, summary, lead, finding):
    from scripts.andrea_sync_openclaw_hybrid import run_openclaw_hybrid

    server = _server(tmp_path / "sync.db", monkeypatch)
    marker = "LOCKSTEP_JSON: " + json.dumps({"summary": summary, "status": "completed"})
    response = {"status": "completed", "result": {"payloads": [{"text": marker}]}}
    with mock.patch("subprocess.run", return_value=mock.Mock(returncode=0, stdout=json.dumps(response), stderr="")):
        result = run_openclaw_hybrid(
            task_id="demo", prompt="Is the site healthy?", repo_path=str(tmp_path), agent_id="main",
            session_id="", route_reason="test", collaboration_mode="auto", preferred_model_family="",
            preferred_model_label="", timeout_seconds=30, thinking="",
        )
    text = _final_text(server, "site", 19, result["summary"], user_summary=result["user_summary"],
                       execution_lane=result["execution_lane"])
    assert text.startswith(lead)
    assert finding in text
    assert len(text) <= 240
