"""Opt-in StoryBoard activity export. No discovery, disk writes or network access."""


def activity_payload(*, activity_id: str, category: str, action: str, title: str,
                     summary: str, channel: str | None = None) -> dict:
    """Build one POST /audit-events/ingest body from caller-selected band activity.

    Reuse the same opaque activity_id on retry, e.g. a confirmed delivery's
    digest. Supply a shareable summary, never an entire draft or receipt.
    """
    def label(value: str, limit: int = 250) -> str:
        # StoryBoard's Zod schema counts JavaScript UTF-16 code units.
        if not isinstance(value, str) or not value.strip() or len(value.strip().encode("utf-16-le")) > 2 * limit:
            raise ValueError("Invalid StoryBoard activity field")
        return value.strip()

    if category not in ("outreach", "reply", "social", "booking", "system"):
        raise ValueError("Unknown StoryBoard activity category")
    payload = {
        "category": category,
        "action": label(action),
        "title": label(title),
        "summary": label(summary, 4000),
        "externalRef": label("andrea:" + label(activity_id)),
        "metadata": {"source": "andrea"},
    }
    if channel is not None:
        payload["channel"] = label(channel)
    return payload
