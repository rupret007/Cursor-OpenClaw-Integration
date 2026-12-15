from pathlib import Path
import sqlite3
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
from standby_telegram import TelegramInbox


def update(mid, **extra):
    return {"update_id": mid, "message": {"from": {"id": 7, "is_bot": False},
            "chat": {"type": "private", "id": 7}, "message_id": mid,
            "text": "send", "date": 1800000000, **extra}}


@pytest.mark.parametrize("flags", [
    {"forward_origin": {}}, {"forward_date": 1}, {"forward_from": {}}, {"via_bot": {}},
    {"sender_chat": {}}, {"edit_date": 1}, {"external_reply": {}}, {"business_connection_id": "x"},
    {"reply_to_message": None}, {"reply_to_message": {"message_id": True}}, {"quote": {}},
])
def test_ordinary_inbox_does_not_promote_untrusted_command_on_replay(tmp_path, flags):
    inbox = TelegramInbox(tmp_path, 7, 8)
    inbox.ingest([update(3, **flags)])
    inbox.ingest([update(3)])
    assert inbox.next()["message_id"] == 3
    assert inbox.owner_instruction(3) is None


def test_current_original_only_and_no_reply_content(tmp_path):
    inbox = TelegramInbox(tmp_path, 7, 8)
    inbox.ingest([update(3, reply_to_message={"message_id": 2, "text": "discard"}), update(4)])
    assert inbox.owner_instruction(4) is None
    assert inbox.owner_instruction(3) == update(3, reply_to_message={"message_id": 2})["message"]
    inbox.complete(3, "confirmed")
    assert not inbox.owner_instruction(3)
    assert inbox.owner_instruction(4) == update(4)["message"]


def test_legacy_pending_rows_fail_closed(tmp_path):
    path = tmp_path / "telegram-inbox.sqlite"
    path.touch(mode=0o600)
    db = sqlite3.connect(path)
    db.execute("CREATE TABLE inbox (message_id INTEGER PRIMARY KEY, sent_at INTEGER, text TEXT, outcome TEXT)")
    db.execute("INSERT INTO inbox VALUES (3, 1, 'send', NULL)")
    db.commit()
    db.close()
    inbox = TelegramInbox(tmp_path, 7, 8)
    assert not inbox.owner_instruction(3)


def test_original_receipt_only(tmp_path):
    inbox = TelegramInbox(tmp_path, 7, 8)
    inbox.ingest([update(3)])
    seen = []
    receipt = dict(chat=dict(id=7, type="private"), message_id=4, text="changed")
    prepare = inbox.reply_adapter(lambda *_: receipt, on_receipt=lambda *args: seen.append(args))
    _, send = prepare(dict(message_id=3, phase="final", text="exact"))
    send()
    assert not seen
    receipt["text"] = "exact"
    send()
    assert seen == [(3, 4, "exact")]
