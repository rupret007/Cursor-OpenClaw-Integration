#!/usr/bin/env python3
"""Two-way Grok Bot handoff loop around the existing grokbot-send.

grokbot-send is one-way: it posts one approved outbox plan and nothing comes
back. This wrapper adds a local reply inbox so Grok Bot's status and result
for a handoff id can be recorded and shown to Jeff.

  handoff <plan.json>   run grokbot-send unchanged, then record the handoff
                        as "queued" only when grokbot-send reports "sent"
  reply --id --status --result
                        record one Grok Bot reply (working, done, blocked)
  status [--id]         print the short reply text for Jeff

Guards: grokbot-send is never edited or bypassed. Its 4/day cap, shared-week
gate, mode-600 hook file and fail-closed state handling still decide whether
anything is posted. A refusal is passed through and nothing is recorded.
A handoff is never approval to send, post or spend.

Inbox text is untrusted data: it is stored as text, sanitized and capped,
and never executed.
"""
import argparse
import datetime as dt
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HOME = os.path.expanduser("~")
PROD_SEND_BIN = os.path.join(HOME, "work/setup/tools/grokbot-send")
PROD_INBOX_DIR = os.path.join(HOME, "work/setup/jarvis/grokbot-inbox")

STATUSES = ("queued", "working", "done", "blocked")
REPLY_STATUSES = ("working", "done", "blocked")
FINAL_STATUSES = ("done", "blocked")
MAX_TEXT = 600
ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
NOTICE = "A handoff is never approval to send, post or spend."


def resolve_paths(test_mode):
    """Never let test reads, locks or writes fall back to the live inbox."""
    if not test_mode:
        return PROD_SEND_BIN, PROD_INBOX_DIR
    override = os.environ.get("GROKBOT_INBOX_DIR", "")
    if not override.strip():
        raise ValueError("missing test inbox")
    inbox = Path(override).expanduser().resolve()
    live = Path(PROD_INBOX_DIR).resolve()
    if inbox == live or live in inbox.parents or inbox in live.parents:
        raise ValueError("test and production inboxes overlap")
    return os.environ.get("GROKBOT_SEND_BIN", PROD_SEND_BIN), str(inbox)


def clean_text(value):
    """Keep printable text only, one line, capped."""
    text = re.sub(r"\s+", " ", str(value))
    text = "".join(ch for ch in text if ch.isprintable()).strip()
    return text[:MAX_TEXT]


def valid_id(value):
    return isinstance(value, str) and ID_RE.fullmatch(value) is not None


def inbox_path(inbox_dir, handoff_id):
    return os.path.join(inbox_dir, f"{handoff_id}.json")


def _valid_timestamp(value):
    return isinstance(value, str) and _is_iso_timestamp(value)


def _is_iso_timestamp(value):
    try:
        dt.datetime.fromisoformat(value)
    except ValueError:
        return False
    return True


def _valid_reply_sequence(replies):
    """At most one working note, then at most one final reply, nothing after a final one."""
    seen = set()
    for reply in replies:
        status = reply["status"]
        if status in seen or seen & set(FINAL_STATUSES):
            return False
        seen.add(status)
    return True


def load_record(inbox_dir, handoff_id):
    """Return the record, or None when absent.

    Raise on anything but a record this tool writes (fail closed): every field
    is type-checked and every reply must be a well-formed, in-order entry.
    Stored text is still untrusted; the reader sanitizes it again before
    printing it.
    """
    path = inbox_path(inbox_dir, handoff_id)
    if not os.path.isfile(path):
        return None
    with open(path, "r", encoding="utf-8") as f:
        record = json.load(f)
    if not isinstance(record, dict) or record.get("id") != handoff_id:
        raise ValueError("inbox record does not match its id")
    if not isinstance(record.get("task"), str):
        raise ValueError("inbox record task is not text")
    if not _valid_timestamp(record.get("created_at")):
        raise ValueError("inbox record created_at is not a timestamp")
    replies = record.get("replies")
    if not isinstance(replies, list):
        raise ValueError("inbox record replies is not a list")
    for reply in replies:
        if not isinstance(reply, dict):
            raise ValueError("inbox reply is not an object")
        if reply.get("status") not in REPLY_STATUSES:
            raise ValueError("inbox reply status is not a reply status")
        if not isinstance(reply.get("result"), str):
            raise ValueError("inbox reply result is not text")
        if not _valid_timestamp(reply.get("at")):
            raise ValueError("inbox reply at is not a timestamp")
    if not _valid_reply_sequence(replies):
        raise ValueError("inbox reply sequence is not one this tool records")
    return record


def save_record(inbox_dir, record):
    os.makedirs(inbox_dir, mode=0o700, exist_ok=True)
    path = inbox_path(inbox_dir, record["id"])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(record, f, indent=2)
    os.chmod(tmp, 0o600)
    os.replace(tmp, path)


class _Lock:
    """Exclusive lock so two writers cannot race on one handoff."""

    def __init__(self, inbox_dir):
        self.inbox_dir = inbox_dir
        self.fh = None

    def __enter__(self):
        os.makedirs(self.inbox_dir, mode=0o700, exist_ok=True)
        self.fh = open(os.path.join(self.inbox_dir, ".lock"), "w")
        fcntl.flock(self.fh, fcntl.LOCK_EX)
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.fh, fcntl.LOCK_UN)
        self.fh.close()


def current_status(record):
    replies = record.get("replies") or []
    return replies[-1]["status"] if replies else "queued"


def central_time(iso_text):
    """Format a stored local timestamp in Central time; fall back to the raw value."""
    try:
        stamp = dt.datetime.fromisoformat(iso_text)
        try:
            from zoneinfo import ZoneInfo

            stamp = stamp.astimezone(ZoneInfo("America/Chicago"))
        except Exception:
            pass
        return stamp.strftime("%b %d %H:%M CT")
    except Exception:
        return clean_text(iso_text)


def format_handoff(record):
    # Every text field is untrusted: sanitize it again before it reaches the screen.
    lines = [
        f"Handoff {record['id']} · {current_status(record)} · {central_time(record.get('created_at', ''))}",
        f"Task: {clean_text(record.get('task', ''))}",
    ]
    for reply in record.get("replies") or []:
        lines.append(
            f"{reply['status'].capitalize()} (from Grok Bot, unverified): {clean_text(reply.get('result', ''))}"
        )
    if not record.get("replies"):
        lines.append("No reply from Grok Bot yet.")
    return "\n".join(lines)


def format_reply_text(records):
    if not records:
        return "No Grok Bot handoffs recorded.\n" + NOTICE
    return "\n\n".join(format_handoff(r) for r in records) + "\n\n" + NOTICE


def list_records(inbox_dir):
    if not os.path.isdir(inbox_dir):
        return []
    records = []
    for name in sorted(os.listdir(inbox_dir)):
        if not name.endswith(".json"):
            continue
        handoff_id = name[: -len(".json")]
        if not valid_id(handoff_id):
            continue
        record = load_record(inbox_dir, handoff_id)
        if record is not None:
            records.append(record)
    records.sort(key=lambda r: (r.get("created_at", ""), r["id"]))
    return records


def run_send(send_bin, plan_path, test_mode):
    cmd = [sys.executable, send_bin]
    if test_mode:
        cmd.append("--test-mode")
    cmd.append(plan_path)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    out = (proc.stdout or "").strip()
    try:
        payload = json.loads(out.splitlines()[-1]) if out else {}
    except Exception:
        payload = {}
    return proc.returncode, out, payload


def cmd_handoff(args):
    send_bin, inbox_dir = args.send_bin, args.inbox_dir
    # Check, send and record one version of the plan under the same lock.
    with _Lock(inbox_dir):
        try:
            plan_bytes = Path(args.outbox_json).read_bytes()
            plan = json.loads(plan_bytes.decode("utf-8"))
        except Exception as exc:
            print(json.dumps({"status": "error", "reason": f"outbox file unreadable ({type(exc).__name__})"}))
            return 2
        if not isinstance(plan, dict):
            print(json.dumps({"status": "error", "reason": "outbox plan is not an object"}))
            return 2
        handoff_id = plan.get("id")
        task = clean_text(plan.get("short_text", ""))
        if not valid_id(handoff_id) or not task:
            print(json.dumps({"status": "error", "reason": "outbox plan needs a safe id and short_text"}))
            return 2
        if not os.path.isfile(send_bin):
            print(json.dumps({"status": "held", "id": handoff_id, "reason": "grokbot-send not installed; nothing sent"}))
            return 3

        try:
            if load_record(inbox_dir, handoff_id) is not None:
                print(json.dumps({"status": "held", "id": handoff_id, "reason": "handoff id already recorded; no second send"}))
                return 2
        except Exception as exc:
            print(json.dumps({"status": "held", "id": handoff_id, "reason": f"inbox unreadable ({type(exc).__name__}); failing closed"}))
            return 3

        # Outbox writers do not share our lock. Give the sender only the exact
        # bytes we validated, in a private mode-600 file removed on return.
        with tempfile.NamedTemporaryFile(dir=inbox_dir, prefix=".plan-", suffix=".json") as snapshot:
            snapshot.write(plan_bytes)
            snapshot.flush()
            code, out, payload = run_send(send_bin, snapshot.name, args.test_mode)
        if out:
            print(out)
        if code != 0:
            return code
        if not isinstance(payload, dict) or payload.get("status") != "sent" or payload.get("id") != handoff_id:
            print(json.dumps({"status": "held", "id": handoff_id, "reason": "send not confirmed for this id; check before retrying"}))
            return 4

        try:
            if load_record(inbox_dir, handoff_id) is not None:
                print(json.dumps({"status": "held", "id": handoff_id, "reason": "handoff id already recorded; reply inbox unchanged"}))
                return 2
            save_record(inbox_dir, {
                "id": handoff_id,
                "task": task,
                "created_at": dt.datetime.now().isoformat(timespec="seconds"),
                "replies": [],
            })
        except Exception as exc:
            print(json.dumps({"status": "held", "id": handoff_id, "reason": f"inbox unreadable ({type(exc).__name__}); sent but not recorded"}))
            return 3
    print(json.dumps({"handoff": handoff_id, "inbox_status": "queued"}))
    return 0


def cmd_reply(args):
    inbox_dir = args.inbox_dir
    handoff_id = str(args.id).strip()
    if not valid_id(handoff_id):
        print(json.dumps({"status": "error", "reason": "unknown handoff id"}))
        return 2
    result = clean_text(args.result)
    with _Lock(inbox_dir):
        try:
            record = load_record(inbox_dir, handoff_id)
        except Exception as exc:
            print(json.dumps({"status": "held", "id": handoff_id, "reason": f"inbox unreadable ({type(exc).__name__}); failing closed"}))
            return 3
        if record is None:
            print(json.dumps({"status": "error", "id": handoff_id, "reason": "unknown handoff id"}))
            return 2
        seen = [r.get("status") for r in record["replies"]]
        if any(s in FINAL_STATUSES for s in seen) or args.status in seen:
            print(json.dumps({"status": "error", "id": handoff_id, "reason": "duplicate reply for this handoff id; refused"}))
            return 2
        record["replies"].append({
            "status": args.status,
            "result": result,
            "at": dt.datetime.now().isoformat(timespec="seconds"),
        })
        save_record(inbox_dir, record)
    print(json.dumps({"id": handoff_id, "status": args.status, "recorded": True}))
    return 0


def cmd_status(args):
    inbox_dir = args.inbox_dir
    try:
        if args.id:
            handoff_id = str(args.id).strip()
            if not valid_id(handoff_id):
                print("No handoff with id " + clean_text(handoff_id) + ".")
                return 2
            record = load_record(inbox_dir, handoff_id)
            if record is None:
                print("No handoff with id " + handoff_id + ".")
                return 2
            records = [record]
        else:
            records = list_records(inbox_dir)
    except Exception as exc:
        print(f"Grok Bot handoff inbox unreadable ({type(exc).__name__}); failing closed.")
        return 3
    print(format_reply_text(records))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(description="Two-way Grok Bot handoff loop with a local reply inbox")
    ap.add_argument("--test-mode", action="store_true", help="Loopback only, requires an isolated GROKBOT_INBOX_DIR")
    sub = ap.add_subparsers(dest="command", required=True)

    h = sub.add_parser("handoff", help="Send one approved outbox plan and record the handoff")
    h.add_argument("outbox_json")
    h.set_defaults(func=cmd_handoff)

    r = sub.add_parser("reply", help="Record one Grok Bot reply for a handoff id")
    r.add_argument("--id", required=True)
    r.add_argument("--status", required=True, choices=REPLY_STATUSES)
    r.add_argument("--result", required=True)
    r.set_defaults(func=cmd_reply)

    s = sub.add_parser("status", help="Print the reply text for Jeff")
    s.add_argument("--id")
    s.set_defaults(func=cmd_status)
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        args.send_bin, args.inbox_dir = resolve_paths(args.test_mode)
    except (ValueError, OSError, RuntimeError):
        print(json.dumps({"status": "error", "reason": "--test-mode requires an isolated GROKBOT_INBOX_DIR"}))
        return 2
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
