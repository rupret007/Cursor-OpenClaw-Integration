"""Focused offline check of the prepared, unapplied calendar wiring files.

Standard library only. Reads two files in the repository and nothing else:
first-officer/calendar-wiring/openclaw.json.diff and
first-officer/calendar-wiring/SKILL-andrea-calendar.md.
"""
import fnmatch
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIFF = ROOT / "first-officer/calendar-wiring/openclaw.json.diff"
SKILL = ROOT / "first-officer/calendar-wiring/SKILL-andrea-calendar.md"
TOOL = "andrea_calendar_window"

# Tool names denied on the live gateway, read (names only) on Dec 26 2026.
LIVE_DENY = [
    "*__create_*", "*__delete_*", "*__fetch", "*__git_*", "*__merge_*", "*__push_*",
    "*__send", "*__update_*", "*__write*", "apply_patch", "call", "canvas", "checkout",
    "conversations_send", "cookies", "deploy", "dial", "download", "edit", "elevenlabs",
    "evaluate", "fill", "gateway", "github_publish", "grok", "imessage-send", "merge",
    "message", "microsoft", "mlx", "nodes", "paid-fallback", "payment", "phone", "process",
    "realtime", "resend", "send", "sessions_send", "spend", "upload", "webrtc", "wiki_apply",
    "write", "xai",
]
SEND_OR_WRITE = re.compile(r"send|write|create|update|delete|remove|edit|post|push|merge|upload|publish|append|put|patch|insert", re.I)


def diff_lines():
    """Return (added, removed) content lines, skipping comments and file headers."""
    added, removed = [], []
    for line in DIFF.read_text(encoding="utf-8").splitlines():
        if line.startswith("#") or line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("+"):
            added.append(line[1:].strip())
        elif line.startswith("-"):
            removed.append(line[1:].strip())
    return added, removed


def skill_body():
    text = SKILL.read_text(encoding="utf-8")
    blocks = re.findall(r"```markdown\n(.*?)```", text, re.S)
    assert len(blocks) == 1, "the skill text must be one exact markdown block"
    return blocks[0]


class PreparedCalendarWiring(unittest.TestCase):
    def test_files_exist_and_are_marked_unapplied(self):
        for path in (DIFF, SKILL):
            self.assertTrue(path.is_file(), path)
            head = path.read_text(encoding="utf-8").splitlines()[0]
            self.assertIn("NOT applied", head)

    def test_diff_removes_nothing_from_tools_deny(self):
        _, removed = diff_lines()
        self.assertEqual(removed, [], "the diff must not remove any line")
        context = DIFF.read_text(encoding="utf-8")
        self.assertIn('"deny": [', context)
        for name in LIVE_DENY:
            self.assertRegex(context, r'(?m)^\s+"%s",?$' % re.escape(name), name)
        self.assertEqual(len(LIVE_DENY), 45)

    def test_diff_adds_only_the_calendar_read_tool(self):
        added, _ = diff_lines()
        self.assertEqual(added, ['"alsoAllow": ["%s"],' % TOOL])
        quoted = re.findall(r'"([^"]*)"', " ".join(added))
        self.assertEqual(quoted, ["alsoAllow", TOOL])

    def test_added_tool_is_not_a_send_or_write_tool(self):
        added, _ = diff_lines()
        self.assertIsNone(SEND_OR_WRITE.search(TOOL))
        for name in re.findall(r'"([^"]*)"', " ".join(added)):
            if name != "alsoAllow":
                self.assertEqual(name, TOOL)
        for pattern in LIVE_DENY:
            self.assertFalse(fnmatch.fnmatchcase(TOOL, pattern), pattern)

    def test_skill_text_carries_private_chat_and_owner_checks(self):
        body = skill_body()
        self.assertIn("Private chat check:", body)
        self.assertIn("Owner check:", body)
        self.assertIn("one-to-one private chat with Jeff himself", body)
        self.assertIn("the sender is Jeff himself", body)
        self.assertIn("Never call it in a group", body)
        self.assertIn("do not call the tool", body)
        self.assertIn("`%s`" % TOOL, body)

    def test_skill_text_is_read_only_and_limited_to_two_days_and_periods(self):
        body = skill_body()
        self.assertIn("## Calendar (read-only, private chat only)", body)
        for phrase in ("Only `today` or `tomorrow`", "only `morning` or `afternoon`",
                      "This tool only reads", "cannot add, change or cancel",
                      "cannot message anyone", "Never fill a missing day or period",
                      "Never say a time is free or open when coverage is unknown"):
            self.assertIn(phrase, body)
        tools = set(re.findall(r"`([a-z][a-z0-9_]+)`", body))
        self.assertEqual(tools, {TOOL, "day", "period", "today", "tomorrow", "morning", "afternoon"})


if __name__ == "__main__":
    unittest.main(verbosity=2)
