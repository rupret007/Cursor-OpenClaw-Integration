"""Private email review. Read a metadata snapshot, never a mailbox or transport."""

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
    hidden = 0
    for row in index["messages"]:
        if not isinstance(row, dict):
            raise ValueError("Invalid email metadata")
        date = checked(row.get("date"), 64)
        sender = checked(row.get("from"), 240)
        subject = checked(row.get("subject"), 320)
        project = checked(row["project"], 100) if "project" in row else ""
        fields = (date, sender, subject, project)
        restricted = any(protected(value) for value in fields)
        if not (any(term in value.casefold() for value in fields) or (term == "consoleiq" and restricted)):
            continue
        if restricted or counts_only:
            hidden += 1
        elif len(lines) < 5:
            lines.append(f"{date} · {sender} · {subject}")
    if hidden:
        lines.append(f"{hidden} protected match{'es' if hidden != 1 else ''}.")
    return "\n".join(lines) or "No matching email."
