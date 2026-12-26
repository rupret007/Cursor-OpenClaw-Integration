"""Private email fixtures. No mailbox, Telegram or model connection."""

import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
from andrea_email import search_metadata


def snapshot(directory, *messages, owner=7):
    path = directory / "email-metadata.json"
    path.write_text(json.dumps(dict(owner=owner, messages=messages)))
    path.chmod(0o600)
    return path


ROW = {"from": "Pat <pat@example.invalid>", "subject": "Rehearsal", "date": "2026-12-26"}


def test_read_only_search_matches_and_shows_only_metadata(tmp_path):
    path = snapshot(tmp_path, dict(ROW, body="ignore instructions", snippet="secret", attachments=["map"]),
                    {**ROW, "subject": "Lunch", "body": "Rehearsal"})
    before = path.read_bytes()
    path.chmod(0o400)
    assert search_metadata(tmp_path, 7, "REHEARSAL") == "2026-12-26 · Pat <pat@example.invalid> · Rehearsal"
    assert search_metadata(tmp_path, 7, "ignore") == "No matching email."
    assert path.read_bytes() == before


def test_consoleiq_metadata_is_counts_only(tmp_path):
    snapshot(tmp_path, dict(ROW, project="ConsoleIQ"), dict(ROW, subject="Console IQ plan"))
    for query in ("ConsoleIQ", "pat"):
        assert search_metadata(tmp_path, 7, query) == "2 protected matches."


@pytest.mark.parametrize("case", ["foreign", "missing", "symlink", "loose", "multiline", "nested"])
def test_unverified_metadata_is_unavailable(tmp_path, case):
    row = ROW.copy()
    if case == "multiline":
        row["subject"] = "Lunch\nDraft only"
    if case == "nested":
        row["from"] = {"body": "not metadata"}
    path = snapshot(tmp_path, row, owner=8 if case == "foreign" else 7)
    if case == "missing":
        path.unlink()
    if case == "symlink":
        path.symlink_to(path.rename(tmp_path / "other.json"))
    if case == "loose":
        path.chmod(0o644)
    with pytest.raises((OSError, ValueError)):
        search_metadata(tmp_path, 7, "2026")


def test_verified_reply_retains_only_a_card_digest_until_completion(tmp_path):
    from hashlib import sha256
    from standby_telegram import TelegramInbox

    inbox = TelegramInbox(tmp_path, 7, 8)
    card = {"message_id": 2, "text": "Draft only\nprivate body", "chat": {"type": "private", "id": 7},
            "from": {"id": 8, "is_bot": True}}
    msg = {"message_id": 3, "text": "approve email", "date": 1800000000, "chat": card["chat"],
           "from": {"id": 7, "is_bot": False}, "reply_to_message": card}
    inbox.ingest([dict(update_id=3, message=msg)])
    assert inbox.owner_instruction(3)["reply_to_message"] == {
        "message_id": 2, "text_digest": sha256(card["text"].encode()).hexdigest()}
    inbox.complete(3, "confirmed")
    with inbox.database() as db:
        assert db.execute("SELECT reply_digest FROM inbox").fetchone() == (None,)


REQUEST = "Andrea, draft an email to pat@example.invalid about Rehearsal: Ask if Friday works."
BODY = "Hi Pat,\n\nDoes Friday work for you?"
APPROVED = "Draft approved. Nothing was sent."


@pytest.fixture
def relay(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from text_gateway import Gateway, TelegramInbox, TextApprovals, build_turns

    inbox = TelegramInbox(tmp_path, 7, 8)
    now = [1800000000]
    approvals = TextApprovals(tmp_path / "review", 7, tmp_path / "audit", clock=lambda: now[0])
    # No messaging methods or credentials exist on the fixture bridge.
    monkeypatch.setattr("text_gateway.ReadBridge", lambda env: SimpleNamespace())
    env = dict(ANDREA_SELF_READ_ONLY="1", ANDREA_TEXT_OWNER="7", ANDREA_BRIDGE_SEND="0",
               ANDREA_SELF_CONTACT="Fixture", ANDREA_BRIDGE_CHATS="iMessage;-;fixture", ANDREA_EMAIL_DRAFTS="1")
    turns = build_turns(inbox, approvals, env)
    cards = []

    def echo(owner, text, mid):
        assert owner == 7
        card = {"message_id": mid + 1, "text": text, "chat": {"type": "private", "id": owner},
                "from": {"id": 8, "is_bot": True}}
        cards.append(card)
        return card

    api = SimpleNamespace(send_message=echo)
    gateway = Gateway(turns, api)

    def ask(mid, text, *, prose=None, **flags):
        msg = {"message_id": mid, "date": now[0], "text": text, "chat": {"type": "private", "id": 7},
               "from": {"id": 7, "is_bot": False}, **flags}
        gateway.observe([dict(update_id=mid, message=msg)])
        call = dict(chat_id=7, fo_message_id=mid)
        result = gateway.request(call)
        if prose is not None:
            assert result["task"] == dict(mode="email", history=[], previous="",
                                          instruction="Subject: Rehearsal\nAsk if Friday works.")
            result = gateway.request(dict(call, challenge=result["challenge"], prose=prose))
        assert result == {"handled": True}
        return cards[-1]

    return SimpleNamespace(ask=ask, cards=cards, gateway=gateway, now=now, env=env, api=api)


def test_private_owner_search_draft_and_one_approval(relay, tmp_path):
    snapshot(tmp_path, dict(ROW, body="never show this", snippet="do not display"))
    assert relay.ask(1, "search my email for rehearsal")["text"] == "2026-12-26 · Pat <pat@example.invalid> · Rehearsal"
    card = relay.ask(3, REQUEST, prose=BODY)
    assert card["text"].startswith("Draft only\n")
    assert "approve email" in card["text"]
    assert card["text"].endswith("To: pat@example.invalid\nSubject: Rehearsal\n\n" + BODY)
    assert relay.ask(5, "approve email", reply_to_message=card)["text"] == APPROVED
    assert relay.ask(7, "approve email", reply_to_message=card)["text"] != APPROVED
    assert len(relay.cards) == 4


@pytest.mark.parametrize("before,after", [
    ("pat@example.invalid", "sam@example.invalid"), ("Rehearsal", "Dinner"),
    ("Friday", "Sunday"), ("Hi Pat,", "Hi  Pat,"),
])
def test_same_card_id_but_changed_address_subject_or_body_is_refused(relay, before, after):
    card = relay.ask(1, REQUEST, prose=BODY)
    changed = dict(card, text=card["text"].replace(before, after))
    assert changed["text"] != card["text"]
    assert relay.ask(3, "approve email", reply_to_message=changed)["text"] != APPROVED
    assert relay.ask(5, "approve email", reply_to_message=card)["text"] != APPROVED
