"""Round 14 guardrail: replay recorded iMessage/BlueBubbles turns through the
real text gateway (observe the inbound update, then request the pending task),
so known-safe outcomes stay permanent CI invariants instead of living only in
ad hoc assertions in tests/first_officer/test_text_gateway.py.

Each test below replays one incident class: a stale challenge must not
resend, a forwarded "send" must not auto-approve a card, and a mismatched
echo must never arm a send card in the first place.
"""
from pathlib import Path
import sys
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "first-officer"))
from text_gateway import Gateway, TelegramInbox, TextApprovals, TextTurns, cycle


def update(mid, text, **flags):
    return dict(update_id=mid, message={"message_id": mid, "text": text, "date": int(time.time()),
                "from": dict(id=7, is_bot=False), "chat": dict(id=7, type="private"), **flags})


def call(mid, **kwargs):
    return dict(chat_id="7", fo_message_id=mid) | kwargs


@pytest.fixture
def replay_session(tmp_path):
    sent = []

    def echo(owner, text, mid):
        sent.append(text)
        return dict(message_id=mid + 1, chat=dict(id=owner, type="private"), text=text)

    cycle.initialize(tmp_path / "audit")
    box = TextApprovals(tmp_path / "box", 7, tmp_path / "audit")
    inbox = TelegramInbox(tmp_path, 7, 8)
    item = dict(name="Room", chatJid="bb:iMessage;+;fixture", isGroup=True)
    submitted = {}

    async def submit(draft):
        submitted["draft"] = draft
        return "bb:fixture"

    async def lookup(chat, receipt):
        # Echo back exactly what was submitted, so confirmation matches the
        # draft actually sent in this replay turn rather than a fixed string.
        draft = submitted.get("draft")
        if draft is None or draft.chat != chat:
            return None
        return dict(chat=draft.chat, guid="bb:fixture", text=draft.text, isFromMe=True)

    bridge = SimpleNamespace(
        owner=7, find_chat=AsyncMock(return_value=[item]), read_chat=AsyncMock(return_value=[]),
        submit=AsyncMock(side_effect=submit), lookup=AsyncMock(side_effect=lookup),
    )
    turns = TextTurns(inbox, box, bridge)
    return Gateway(turns, SimpleNamespace(send_message=echo)), sent, bridge


def test_replay_approved_draft_sends_once_and_resists_replay(replay_session):
    """GR-013-adjacent: an owner-approved draft is delivered exactly once.
    Replaying the same approved "send" update a second time must not
    deliver a second message or contact the live iMessage bridge twice."""
    gateway, sent, bridge = replay_session
    gateway.observe([update(1, "text Room: morning")])
    challenge = gateway.request(call(1))["challenge"]
    gateway.request(call(1, challenge=challenge, prose="Good morning"))
    assert sent == ["To Room\n\nHi, this is Andrea, Jeff's personal assistant. Good morning"]

    gateway.observe([update(4, "send")])
    assert gateway.request(call(4)) == {"handled": True}
    assert sent[-1] == "sent"
    bridge.submit.assert_awaited_once()

    gateway.observe([update(4, "send")])
    with pytest.raises(ValueError):
        gateway.request(call(4))
    bridge.submit.assert_awaited_once()


def test_replay_forwarded_send_never_approves_without_owner_review(replay_session):
    """A forwarded "send" must never retire a pending card as approved.
    Only a Telegram message the owner actually typed may confirm a send."""
    gateway, sent, bridge = replay_session
    gateway.observe([update(1, "text Room: morning")])
    challenge = gateway.request(call(1))["challenge"]
    gateway.request(call(1, challenge=challenge, prose="Hi!"))

    gateway.observe([update(3, "send", forward_origin={})])
    assert gateway.request(call(3)) == {"handled": False}
    bridge.submit.assert_not_awaited()

    gateway.observe([update(4, "send")])
    assert gateway.request(call(4)) == {"handled": True}
    assert "Nothing was sent" in sent[-1]
    bridge.submit.assert_not_awaited()


def test_replay_echo_mismatch_never_arms_a_send_card(replay_session):
    """If the outbound transport echoes back text different from what Andrea
    asked to send, the approval card must never arm. A later "send" must not
    reach the live bridge, since the original delivery was never confirmed."""
    gateway, sent, bridge = replay_session
    gateway.prepare = gateway.inbox.reply_adapter(
        lambda owner, text, mid: dict(message_id=mid + 1, chat=dict(id=owner, type="private"), text="different"),
        on_receipt=gateway.turns.receipt,
    )
    gateway.observe([update(1, "text Room: morning")])
    challenge = gateway.request(call(1))["challenge"]
    gateway.request(call(1, challenge=challenge, prose="Hi!"))

    gateway.observe([update(3, "send")])
    gateway.request(call(3))
    bridge.submit.assert_not_awaited()
