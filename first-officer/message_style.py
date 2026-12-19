"""Plain-text policy shared by the standalone relay and Andrea Sync."""

import re

# Consume literals first, including multiline Markdown fences and URLs.
_PARTS = re.compile(
    r"(?P<literal>```[\s\S]*?```|~~~[\s\S]*?~~~|``[^\n]*?``|`[^`\n]*`|(?:https?://|www\.)[^\s<>`]+)"
    r"|[ \t]*[\u2013\u2014][ \t]*|[ \t]+-[ \t]+", re.IGNORECASE,
)
_INTRO = re.compile(
    r"^(?:(?:hi|hey|hello)\b[^,!.?\n]{0,60}[,!.]?\s+)?"
    r"(?:(?:this is|it['’]s|i['’]m|i am)\s+)?Andrea\b[, ]+Jeff['’]s personal assistant\b[.!,:]?\s*",
    re.IGNORECASE,
)
_LEGACY = "\u2013 Andrea, Jeff's personal assistant"
_AS_ME = re.compile(r"(?:^|[,;]\s*|(?<=[.!?])\s+)(?:please )?send (?:it )?as (?:me|Jeff)[.!]?$", re.IGNORECASE)


def normalize_punctuation(text: str) -> str:
    """Replace punctuation in prose while leaving numeric ranges and literal data intact."""
    def replace(match):
        if match["literal"]:
            return match[0]
        before = text[match.start() - 1] if match.start() else ""
        after = text[match.end():match.end() + 1]
        if before.isdigit() and after.isdigit():
            return match[0].replace("\u2014", "-")
        if not before or before == "\n":
            return ""
        if not after or after in "\n.,!?;:":
            return "" if before in ".,!?;:" or after else "."
        return " " if before in ".,!?;:" else ", "

    return _PARTS.sub(replace, text)


def split_sender_instruction(request: str) -> tuple[str, bool]:
    """Identify an explicit final command. The caller must verify the original sender."""
    clean, count = _AS_ME.subn("", request.strip())
    return clean.rstrip(), bool(count)


def identifies_andrea(text: str) -> bool:
    # A pending pre-policy card retains its original body and bridge sender flag.
    return bool(_INTRO.match(text)) or text.endswith("\n" + _LEGACY)


def outbound_text(body: str, *, recipient: str = "", as_me: bool = False) -> str:
    """Format once, before presenting or hashing a new draft."""
    body = normalize_punctuation(body.strip().removesuffix(_LEGACY).rstrip())
    if as_me:
        return _INTRO.sub("", body, count=1)
    if not body or _INTRO.match(body):
        return body
    # Never put a group label, contact annotation or phone number in the greeting.
    name = " " + recipient if len(recipient) < 60 and re.fullmatch(r"[^\W\d_]+(?:[-'’][^\W\d_]+)*", recipient) else ""
    return f"Hi{name}, this is Andrea, Jeff's personal assistant. {body}"
