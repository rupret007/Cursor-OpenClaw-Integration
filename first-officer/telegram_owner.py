"""Telegram identity checks shared by the operator health check, relay and Sync."""

import re


def positive_id(value):
    return type(value) is int and 0 < value < 2**63 - 1


def private_owner(cfg):
    """Return the single Telegram owner ID only when all owner settings agree."""
    channels = cfg.get("channels")
    telegram = channels.get("telegram") if isinstance(channels, dict) else None
    commands = cfg.get("commands")
    if not isinstance(telegram, dict) or not isinstance(commands, dict):
        return None
    allowed = telegram.get("allowFrom")
    if not isinstance(allowed, list) or len(allowed) != 1:
        return None
    owner = str(allowed[0])
    approvals = telegram.get("execApprovals")
    if (telegram.get("enabled") is True and telegram.get("dmPolicy") == "allowlist"
            and telegram.get("groupPolicy") == "disabled" and not telegram.get("accounts")
            and re.fullmatch("[1-9][0-9]*", owner)
            and commands.get("ownerAllowFrom") == ["telegram:" + owner]
            and isinstance(approvals, dict) and approvals.get("enabled") is True
            and approvals.get("approvers") == allowed):
        return owner
    return None


def original_message(message):
    """An edit, quote, forward or third-party message cannot give owner instructions."""
    if "reply_to_message" in message:
        reply = message["reply_to_message"]
        if not isinstance(reply, dict) or not positive_id(reply.get("message_id")):
            return False
    return not any(k in message for k in (
        "edit_date", "forward_origin", "forward_date", "forward_from", "forward_sender_name",
        "forward_from_chat", "via_bot", "sender_chat", "business_connection_id", "external_reply",
        "is_automatic_forward", "sender_business_bot", "quote", "reply_to_story", "message_thread_id"))
