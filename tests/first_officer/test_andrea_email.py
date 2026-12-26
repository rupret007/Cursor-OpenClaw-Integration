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
