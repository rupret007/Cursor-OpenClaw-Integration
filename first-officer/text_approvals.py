"""Private Telegram draft approvals. No model or network access in this module."""

import asyncio
from contextlib import closing, contextmanager
from dataclasses import dataclass, field, replace
import hashlib
import re
import secrets
import sqlite3
import time

from acceptance import cycle
from standby import open_private, private_directory
from standby_telegram import positive_id


SIGNATURE = "– Andrea, Jeff's personal assistant"
TTL = 15 * 60


def digest(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def clean(value, limit):
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or len(value.encode("utf-8")) > limit
            or re.search(r"[\x00-\x09\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]", value)):
        raise ValueError("Invalid draft field")
    return value


def destination(title, chat, distinguish):
    if not distinguish:
        return title
    kind = "group" if chat.startswith("bb:iMessage;+;") else "contact"
    suffix = re.sub(r"[^A-Za-z0-9]", "", chat.split(";")[-1])[-4:]
    if not suffix:
        raise ValueError("No usable recipient distinction")
    return f"{title} ({kind} ending {suffix})"


@dataclass(frozen=True)
class Draft:
    approval: str
    chat: str = field(repr=False)
    title: str = field(repr=False)
    text: str = field(repr=False)
    expires: int
    card_id: int = field(default=0, compare=False, repr=False)
    message: int = field(default=0, compare=False, repr=False)
    approved_at: int = field(default=0, compare=False, repr=False)
    distinguish: bool = False

    def card(self):
        return f"To {destination(self.title, self.chat, self.distinguish)}\n\n{self.text}"

    def binding(self):
        return digest(cycle.canonical([self.approval, self.chat, self.card(), self.expires]))


class TextApprovals:
    """One active draft per private owner inbox. Inputs come only from the trusted adapter."""

    def __init__(self, directory, owner, audit_root, *, clock=time.time):
        if not positive_id(owner):
            raise ValueError("Invalid owner")
        self.directory, self.owner, self.audit_root, self.clock = directory, owner, audit_root, clock
        directory.mkdir(mode=0o700, exist_ok=True)
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS inbox(
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), owner INTEGER, watermark INTEGER)""")
            db.execute("INSERT OR IGNORE INTO inbox VALUES(1,?,0)", (owner,))
            db.execute("CREATE TABLE IF NOT EXISTS composing (binding TEXT PRIMARY KEY)")
            db.execute("""CREATE TABLE IF NOT EXISTS drafts(
                approval TEXT PRIMARY KEY, state TEXT NOT NULL, chat TEXT, title TEXT, body TEXT,
                expires INTEGER, binding TEXT, card_id INTEGER UNIQUE, distinguish INTEGER NOT NULL DEFAULT 0)""")
            if "distinguish" not in {row[1] for row in db.execute("PRAGMA table_info(drafts)")}:
                db.execute("ALTER TABLE drafts ADD COLUMN distinguish INTEGER NOT NULL DEFAULT 0")

    @contextmanager
    def transaction(self):
        private_directory(self.directory)
        name = "text-approvals.sqlite"
        with open_private(self.directory, name), closing(sqlite3.connect(self.directory / name, timeout=3)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA secure_delete=ON")
            db.execute("PRAGMA synchronous=FULL")
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='inbox'").fetchone():
                    if db.execute("SELECT owner FROM inbox").fetchone()[0] != self.owner:
                        raise ValueError("Owner mismatch")
                yield db

    def _advance(self, db, message):
        # Only original private Telegram messages can move the inbox forward.
        if not isinstance(message, dict) or any(k in message for k in (
                "edit_date", "forward_origin", "forward_date", "via_bot", "sender_chat", "business_connection_id")):
            return False
        author, chat = message.get("from"), message.get("chat")
        mid = message.get("message_id")
        if not (isinstance(author, dict) and isinstance(chat, dict) and chat.get("type") == "private"
                and positive_id(author.get("id")) and positive_id(chat.get("id"))
                and author["id"] == chat["id"] == self.owner and author.get("is_bot") is False
                and positive_id(mid) and positive_id(message.get("date"))
                and isinstance(message.get("text"), str)):
            return False
        return db.execute("UPDATE inbox SET watermark=? WHERE watermark<?", (mid, mid)).rowcount == 1

    @staticmethod
    def _close(db, state):
        db.execute("""UPDATE drafts SET state=?, chat=NULL, title=NULL, body=NULL
                      WHERE state IN ('preparing','shown')""", (state,))

    def retire_pending(self):
        """No in-flight card or model response survives a relay restart."""
        with self.transaction() as db:
            self._close(db, "interrupted")
            db.execute("DELETE FROM composing")

    @staticmethod
    def _composition(message, selected_request):
        return digest(cycle.canonical([message, selected_request]))

    def begin_change(self, message, *, selected_request=None):
        """Invalidate the card before doing any asynchronous lookup or revision."""
        with self.transaction() as db:
            if not self._advance(db, message):
                return False
            self._close(db, "superseded")
            if selected_request is not None:
                # A choice may inherit only the immediately preceding owner request.
                if not db.execute("SELECT 1 FROM composing WHERE binding=?",
                                  (self._composition(selected_request, None),)).fetchone():
                    db.execute("DELETE FROM composing")
                    return False
            db.execute("DELETE FROM composing")
            if not 0 <= int(self.clock()) - message["date"] < TTL:
                return False
            db.execute("INSERT INTO composing VALUES (?)", (self._composition(message, selected_request),))
            return True

    def propose(self, message, chat, title, body, *, started=False, distinguish=False, selected_request=None):
        """A replacement supersedes the old card even if the new card fails to post."""
        with self.transaction() as db:
            if started:
                if (db.execute("DELETE FROM composing WHERE binding=?",
                               (self._composition(message, selected_request),)).rowcount != 1
                        or db.execute("SELECT watermark FROM inbox").fetchone()[0] != message["message_id"]
                        or db.execute("SELECT 1 FROM drafts WHERE state IN ('preparing','shown')").fetchone()):
                    return None
            elif not self._advance(db, message):
                return None
            self._close(db, "superseded")
            now = int(self.clock())
            if not 0 <= now - message["date"] < TTL:
                return None
            try:
                clean(chat, 512)
                clean(title, 256)
                clean(body, 2800)
                if "\n" in title or "\n" in chat or not chat.startswith("bb:") or cycle.SECRET.search(body):
                    return None
            except ValueError:
                return None
            # Only the owner's instruction can opt out, never the generated prose.
            request = message["text"]
            if selected_request is not None:
                # Only the original verified DM can carry an opt-out across a numeric choice.
                if not (started and distinguish and request.strip().isascii() and request.strip().isdigit()):
                    return None
                request = selected_request["text"]
            unsigned = re.search(r"(?:^|[,.!?;]\s*)send as me[.!]?$", request.strip(), re.I)
            body = body.removesuffix(SIGNATURE).rstrip()
            if not body or SIGNATURE in body:
                return None
            text = body if unsigned else body + "\n" + SIGNATURE
            draft = Draft("txt-" + secrets.token_hex(16), chat, title, text, now + TTL, distinguish=distinguish)
            db.execute("INSERT INTO drafts VALUES(?, 'preparing', ?, ?, ?, ?, ?, NULL, ?)",
                       (draft.approval, chat, title, text, draft.expires, draft.binding(), int(draft.distinguish)))
            return draft

    def presented(self, draft, card_id, visible_text):
        """Called only from a successful owner-DM receipt for the exact rendered card."""
        if not positive_id(card_id) or visible_text != draft.card():
            return False
        with self.transaction() as db:
            now = int(self.clock())
            if not draft.expires - TTL <= now < draft.expires:
                return False
            return db.execute("""UPDATE drafts SET state='shown', card_id=?
                WHERE state='preparing' AND approval=? AND binding=?
                AND ? > (SELECT watermark FROM inbox)""",
                              (card_id, draft.approval, draft.binding(), card_id)).rowcount == 1

    def claim(self, message):
        """Commit consumption before audit and handoff. Failure cannot re-arm a send."""
        with self.transaction() as db:
            if not self._advance(db, message):
                return None
            row = db.execute("SELECT * FROM drafts WHERE state IN ('preparing','shown')").fetchone()
            if not row:
                return None
            now = int(self.clock())
            if not row["expires"] - TTL <= now < row["expires"]:
                self._close(db, "expired")
                return None
            # Decline is global to the owner's one active draft. A stale reply
            # target can never authorize a send, but must not defeat cancellation.
            command = message["text"].strip().casefold()
            if command in {"no", "cancel", "decline"}:
                self._close(db, "declined")
                return None
            reply = message.get("reply_to_message", {})
            if (row["state"] != "shown" or message["message_id"] <= row["card_id"]
                    or not row["expires"] - TTL <= message["date"] <= now
                    or not isinstance(reply, dict) or ("reply_to_message" in message and
                        reply.get("message_id") != row["card_id"])):
                return None
            if command != "send":
                return None
            draft = Draft(row["approval"], row["chat"], row["title"], row["body"], row["expires"],
                          distinguish=bool(row["distinguish"]))
            if draft.binding() != row["binding"]:
                self._close(db, "invalid")
                return None
            draft = replace(draft, card_id=row["card_id"], message=message["message_id"], approved_at=message["date"])
            self._close(db, "consumed")
        cycle.record_text_attempt(self.audit_root, draft.approval, digest(draft.chat), digest(draft.text), now)
        return draft if now <= int(self.clock()) < draft.expires else None


async def send_text(inbox, message, bridge):
    """Consume once, then poll only the returned provider receipt within one minute."""
    draft = inbox.claim(message)
    if draft is None:
        return None

    async def dispatch():
        # The bridge must also enforce expiry and deduplicate by approval before send.
        receipt = await bridge.submit(draft)
        if not isinstance(receipt, str) or not receipt.strip():
            return "not confirmed"
        while True:
            row = await bridge.lookup(draft.chat, receipt)
            if (isinstance(row, dict) and row.get("guid") == receipt and row.get("chat") == draft.chat
                    and row.get("isFromMe") is True and row.get("text") == draft.text):
                return "sent"
            await asyncio.sleep(1)

    try:
        return await asyncio.wait_for(dispatch(), timeout=60)
    except Exception:
        # The provider may have accepted a request before the connection failed.
        # Never put provider diagnostics or message content into Telegram.
        return "not confirmed"
