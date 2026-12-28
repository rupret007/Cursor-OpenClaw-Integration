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


@pytest.mark.parametrize("subject", ["", "Family 👨‍👩‍👧‍👦", "Lunch\u00a0plans", "News ", "a" * 321])
def test_unusual_subject_does_not_block_other_search_results(relay, tmp_path, subject):
    snapshot(tmp_path, dict(ROW, subject=subject), ROW)
    result = relay.ask(1, "Search my email for rehearsal")
    assert result["text"] == "2026-12-26 · Pat <pat@example.invalid> · Rehearsal"


@pytest.mark.parametrize("subject,display", [
    (None, "(no subject)"),
    ("Planning session\n on Thursday", "Planning session on Thursday"),
    ("Planning session\r\n\ton Thursday", "Planning session on Thursday"),
])
def test_missing_and_folded_subjects_are_searchable(tmp_path, subject, display):
    snapshot(tmp_path, {**ROW, "subject": subject, "from": "Jo"}, ROW)
    assert search_metadata(tmp_path, 7, "rehearsal") == "2026-12-26 · Pat <pat@example.invalid> · Rehearsal"
    assert search_metadata(tmp_path, 7, "Jo") == f"2026-12-26 · Jo · {display}"


def test_search_marks_blank_subjects_and_skips_undisplayable_matches(tmp_path):
    snapshot(tmp_path, dict(ROW, subject=""), dict(ROW, subject="a" * 321),
             dict(ROW, subject="a" * 321 + " ConsoleIQ"))
    assert search_metadata(tmp_path, 7, "pat").splitlines() == [
        "2026-12-26 · Pat <pat@example.invalid> · (no subject)",
        "1 protected match.",
        "I couldn’t display the headers for 1 match.",
    ]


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
    from text_bridge import ReadBridge, TAILNET
    from text_gateway import Gateway, TelegramInbox, TextApprovals, build_turns

    inbox = TelegramInbox(tmp_path, 7, 8)
    now = [1800000000]
    approvals = TextApprovals(tmp_path / "review", 7, tmp_path / "audit", clock=lambda: now[0])
    def unexpected(*args):
        raise AssertionError("Email must not call the private text bridge")

    monkeypatch.setattr(ReadBridge, "_exchange", unexpected)
    env = dict(ANDREA_SELF_READ_ONLY="1", ANDREA_TEXT_OWNER="7", ANDREA_BRIDGE_SEND="0",
               ANDREA_BRIDGE_ENABLED="1", ANDREA_BRIDGE_KEY="01" * 32,
               ANDREA_BRIDGE_BIND=str(TAILNET[2]), ANDREA_BRIDGE_PEER=str(TAILNET[1]),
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


@pytest.mark.parametrize("wrong", [
    {"message_id": 9}, {"text": None}, {"edit_date": 1800000001},
    {"chat": {"type": "group", "id": 7}}, {"chat": {"type": "private", "id": 9}},
    {"from": {"id": 9, "is_bot": True}}, {"from": {"id": 8, "is_bot": False}},
])
def test_original_card_in_this_private_bot_chat_is_required(relay, wrong):
    card = relay.ask(1, REQUEST, prose=BODY)
    assert relay.ask(3, "approve email", reply_to_message={**card, **wrong})["text"] != APPROVED


@pytest.mark.parametrize("flags", [{"forward_origin": {}}, {"edit_date": 1800000000}, {"quote": {"text": BODY}}])
def test_unverified_email_never_falls_through_to_ordinary_chat(relay, flags):
    card = relay.ask(1, REQUEST, prose=BODY)
    assert relay.ask(3, "approve email", reply_to_message=card, **flags)["text"] != APPROVED
    assert relay.ask(5, "approve email", reply_to_message=card)["text"] != APPROVED


@pytest.mark.parametrize("flags", [{"chat": {"id": 7, "type": "group"}}, {"from": {"id": 9, "is_bot": False}}])
def test_other_senders_and_groups_cannot_use_private_search(relay, flags):
    with pytest.raises(ValueError):
        relay.ask(1, "search my email for rehearsal", **flags)
    assert not relay.cards


@pytest.mark.parametrize("case", ["expired", "restart", "replaced", "unconfirmed", "no_reply", "intervening"])
def test_only_latest_confirmed_preview_can_be_approved(relay, case):
    from text_gateway import Gateway
    gateway = relay.gateway
    if case == "unconfirmed":
        def wrong_echo(*args):
            return dict(relay.api.send_message(*args), text="altered")
        gateway.prepare = gateway.inbox.reply_adapter(wrong_echo, on_receipt=gateway.turns.receipt)
    card = relay.ask(1, REQUEST, prose=BODY)
    if case == "expired":
        relay.now[0] += 900
    if case == "restart":
        Gateway(gateway.turns, relay.api)
    if case == "replaced":
        relay.ask(3, REQUEST, prose=BODY)
    if case == "intervening":
        relay.ask(3, "search email for rehearsal")
    reply = {} if case == "no_reply" else {"reply_to_message": card}
    assert relay.ask(5, "approve email", **reply)["text"] != APPROVED


def test_editing_request_recipient_requires_fresh_email_review(relay):
    card = relay.ask(1, REQUEST, prose=BODY)
    edit = {"message_id": 1, "date": relay.now[0], "edit_date": relay.now[0] + 1,
            "chat": card["chat"], "from": {"id": 7, "is_bot": False},
            "text": REQUEST.replace("pat@", "sam@")}
    relay.now[0] += 2
    relay.gateway.observe([dict(update_id=2, edited_message=edit)])
    assert relay.gateway.inbox.next() is None
    assert relay.ask(3, "approve email", reply_to_message=card)["text"] == "No matching email draft. Nothing was sent."
    fresh = relay.ask(5, edit["text"], prose=BODY)
    assert "To: sam@example.invalid" in fresh["text"]
    assert relay.ask(7, "approve email", reply_to_message=fresh)["text"] == APPROVED


def test_approval_edited_to_cancel_before_dispatch_is_refused(relay):
    card = relay.ask(1, REQUEST, prose=BODY)
    approval = {"message_id": 3, "date": relay.now[0], "chat": card["chat"],
                "from": {"id": 7, "is_bot": False}, "text": "approve email", "reply_to_message": card}
    relay.now[0] += 1
    relay.gateway.observe([dict(update_id=3, message=approval),
                           dict(update_id=4, edited_message=dict(approval, text="cancel", edit_date=relay.now[0]))])
    assert relay.gateway.request(dict(chat_id=7, fo_message_id=3)) == {"handled": True}
    assert relay.cards[-1]["text"] == "No matching email draft. Nothing was sent."


@pytest.mark.parametrize("media", [
    {"photo": [{"file_id": "fixture"}], "caption": "cancel"},
    {"voice": {"file_id": "fixture"}},
])
def test_owner_media_requires_fresh_email_review(relay, media):
    card = relay.ask(1, REQUEST, prose=BODY)
    message = {"message_id": 3, "date": relay.now[0], "chat": card["chat"],
               "from": {"id": 7, "is_bot": False}, **media}
    relay.gateway.observe([dict(update_id=3, message=message)])
    assert relay.gateway.inbox.next() is None
    assert relay.ask(4, "approve email", reply_to_message=card)["text"] == "No matching email draft. Nothing was sent."
    fresh = relay.ask(6, REQUEST, prose=BODY)
    assert relay.ask(8, "approve email", reply_to_message=fresh)["text"] == APPROVED


@pytest.mark.parametrize("flags", [{"chat": {"id": 7, "type": "group"}}, {"from": {"id": 9, "is_bot": False}}])
def test_unrelated_media_does_not_cancel_owner_review(relay, flags):
    card = relay.ask(1, REQUEST, prose=BODY)
    message = {"message_id": 3, "date": relay.now[0], "chat": card["chat"],
               "from": {"id": 7, "is_bot": False}, "photo": [{"file_id": "fixture"}], **flags}
    relay.gateway.observe([dict(update_id=3, message=message)])
    assert relay.ask(4, "approve email", reply_to_message=card)["text"] == APPROVED


@pytest.mark.parametrize("bad", ["pat@example.invalid,other@example.invalid", "Pat", "pat@example.invalid\nBcc: x",
                                 "pat@console-iq.example.com"])
def test_invalid_or_protected_destination_never_requests_prose(relay, bad):
    response = relay.ask(1, REQUEST.replace("pat@example.invalid", bad))
    assert not response["text"].startswith("Draft only")


@pytest.mark.parametrize("prose", ["To: other@example.invalid\nHi!", "Hi\nBcc: other@example.invalid",
                                   "ConsoleIQ update", "Hi\u202ePat", ""])
def test_misleading_headers_or_unsafe_prose_cannot_be_reviewed(relay, prose):
    card = relay.ask(1, REQUEST, prose=prose)
    assert not card["text"].startswith("Draft only")
    assert relay.ask(3, "approve email", reply_to_message=card)["text"] != APPROVED


def test_relay_stays_opt_in_and_read_only(relay):
    from text_gateway import build_turns, SelfSummaryTurns
    inbox, approvals = relay.gateway.inbox, relay.gateway.turns.approvals
    assert type(build_turns(inbox, approvals, {k: v for k, v in relay.env.items()
                                               if k != "ANDREA_EMAIL_DRAFTS"})) is SelfSummaryTurns
    for patch in [dict(ANDREA_BRIDGE_SEND="1"), dict(ANDREA_SELF_READ_ONLY="0"),
                  dict(ANDREA_EMAIL_DRAFTS="yes"), dict(CREDENTIALS_DIRECTORY="unavailable")]:
        with pytest.raises(ValueError):
            build_turns(inbox, approvals, {**relay.env, **patch})


def test_no_mail_transport_or_submission(relay):
    import ast
    import andrea_email

    module = ast.parse(Path(andrea_email.__file__).read_text())
    imports = {alias.name for node in ast.walk(module) if isinstance(node, ast.Import) for alias in node.names}
    imports.update(node.module for node in ast.walk(module) if isinstance(node, ast.ImportFrom))
    assert imports <= {"acceptance", "dataclasses", "hashlib", "json", "re", "standby", "unicodedata"}
    assert not hasattr(relay.gateway.turns.bridge, "submit")
    card = relay.ask(1, REQUEST, prose=BODY)
    for mid, cmd in [(3, "send"), (5, "send email"), (7, "approve email")]:
        assert "Nothing was sent" in relay.ask(mid, cmd, reply_to_message=card)["text"]
    assert all(reply["text"] != APPROVED for reply in relay.cards)
