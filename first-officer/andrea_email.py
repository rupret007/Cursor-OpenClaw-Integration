"""Private email review. Read a metadata snapshot, never a mailbox or transport."""

from dataclasses import dataclass, replace
from hashlib import sha256
import json
import re
import unicodedata

from acceptance import cycle
from standby import open_private, private_directory


def protected(text):
    words = unicodedata.normalize("NFKC", text).casefold()
    return "consoleiq" in re.sub(r"[\W_]+", "", words)


def checked(value, limit, *, multiline=False):
    if (not isinstance(value, str) or not value.strip() or value != value.strip()
            or len(value.encode()) > limit or cycle.SECRET.search(value)
            or any(not char.isprintable() and not (multiline and char == "\n") for char in value)):
        raise ValueError("Invalid email field")
    return value


def header(value):
    if not isinstance(value, str):
        raise ValueError("Invalid email header")
    # Unfold only indented continuations. A new header or body line is invalid.
    value = re.sub(r"\r?\n[ \t]+", " ", value)
    if "\r" in value or "\n" in value:
        raise ValueError("Invalid email header")
    return value.replace("\u00a0", " ").strip(" ")


def search_metadata(directory, owner, query):
    """Search only the owner's bounded, read-only header index. Never inspect bodies."""
    term = checked(query, 200).casefold()
    counts_only = protected(query)
    private_directory(directory)
    with open_private(directory, "email-metadata.json", create=False) as source:
        raw = source.read(1_048_577)
    if len(raw) > 1_048_576:
        raise ValueError("Index too large")
    index = json.loads(raw)
    if (not isinstance(index, dict) or type(index.get("owner")) is not int or index["owner"] != owner
            or not isinstance(index.get("messages"), list)):
        raise ValueError("Invalid email index")

    lines = []
    hidden = skipped = 0
    for row in index["messages"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid email metadata")
        date = header(row.get("date"))
        sender = header(row.get("from"))
        subject = "" if row.get("subject") is None else header(row["subject"])
        project = checked(row["project"], 100) if "project" in row else ""
        fields = (date, sender, subject, project)
        restricted = any(protected(value) for value in fields)
        if not (any(term in value.casefold() for value in fields) or (term == "consoleiq" and restricted)):
            continue
        if restricted or counts_only:
            hidden += 1
        elif len(lines) < 5:
            # Display limits apply to individual matches, after checking the full headers.
            try:
                checked(date, 64)
                checked(sender, 240)
                subject = checked(subject or "(no subject)", 320)
            except ValueError:
                skipped += 1
                continue
            lines.append(f"{date} · {sender} · {subject}")
    if hidden:
        lines.append(f"{hidden} protected match{'es' if hidden != 1 else ''}.")
    if skipped:
        lines.append(f"I couldn’t display the headers for {skipped} match{'es' if skipped != 1 else ''}.")
    return "\n".join(lines) or "No matching email."


SEARCH = re.compile(r"search (?:my )?emails? for (.+)", re.I)
DRAFT = re.compile(r"draft (?:an )?email to (\S+) about ([^:\n]+): +(.+)", re.I)
ADDRESS = re.compile(r"[a-zA-Z0-9_+%-]+(?:\.[a-zA-Z0-9_+%-]+)*@"
                     r"(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}")
HELP = ("I can search email or draft for review only. Try “search my email for rehearsal” or "
        "“draft an email to pat@example.invalid about Rehearsal: Ask if Friday works.” Nothing was sent.")


def digest(card):
    return sha256(card.encode()).hexdigest()


@dataclass(frozen=True)
class Review:
    """One ephemeral preview. No recipient or body survives in approval state."""

    request: int
    text_digest: str
    created: int
    card_id: int = 0

    def presented(self, request, card_id, text):
        if request == self.request and card_id > request and digest(text) == self.text_digest:
            return replace(self, card_id=card_id)
        return None

    def matches(self, msg, now, ttl):
        reply = msg.get("reply_to_message", {})
        return (self.card_id > 0 and msg["message_id"] > self.card_id
                and self.created <= msg["date"] <= now < self.created + ttl
                and reply.get("message_id") == self.card_id
                and reply.get("text_digest") == self.text_digest)


async def review_email(msg, previous, inbox, render, clock, ttl):
    """Called only after the relay verifies and consumes an original owner instruction."""
    raw = msg["text"].strip()
    if raw.casefold() == "approve email":
        if (previous and previous.request > inbox.last_review_interruption_id
                and previous.matches(msg, int(clock()), ttl)):
            return "Draft approved. Nothing was sent.", None
        return "No matching email draft. Nothing was sent.", None

    ask = re.sub(r"^(?:@?andrea[, ]+)?(?:please )?", "", raw, flags=re.I)
    search = SEARCH.fullmatch(ask)
    if search:
        try:
            return search_metadata(inbox.directory, inbox.owner, search[1]), None
        except (OSError, ValueError, RecursionError):
            return "I couldn’t verify your email index.", None

    draft = DRAFT.fullmatch(ask)
    if not draft or protected(raw):
        return HELP, None
    to, subject, instruction = draft.groups()
    if (not ADDRESS.fullmatch(checked(to, 254)) or len(to.partition("@")[0]) > 64):
        return HELP, None
    checked(subject, 200)
    checked(instruction, 2000)
    # The private model supplies only prose. Neither mailbox data nor the address is needed.
    body = checked(await render("email", f"Subject: {subject}\n{instruction}", [], ""), 2800, multiline=True)
    if protected(body) or re.search(r"^ *(?:to|from|cc|bcc|reply-to|subject) *:", body, re.I | re.M):
        return "I can’t show that draft. Nothing was sent.", None
    card = ("Draft only\nReply “approve email” to this message to approve the wording and recipient. "
            f"Nothing will be sent.\n\nTo: {to}\nSubject: {subject}\n\n{body}")
    return card, Review(msg["message_id"], digest(card), int(clock()))
