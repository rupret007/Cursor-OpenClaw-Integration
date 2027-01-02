#!/usr/bin/env python3
"""Write included-subscription quota evidence. Never invent a remaining count.

The continuity gate treats a reading as expired after 10 minutes. This command
turns one fresh subscription reading into ``quota-evidence.json`` and sets
``expiresAt`` to that same window. A refresh without a new reading is refused,
paid fallbacks are refused, and paths under ``~/.codex-jeff`` are refused. The
``codex`` binary is refused. ``probe`` prints a local JSON reading from
``--reading`` or ``QUOTA_READING_FILE`` and does not launch a process. A probe
never inherits ``CODEX_HOME``; its child uses a private empty directory
instead, so a wrapper cannot refresh the OpenClaw ``openai:jeff-pro`` token in
``~/.codex-jeff``. OpenClaw ``status --usage --json`` is a safe input only when
``scripts/andrea_quota_probe_openclaw.py`` prints this command's JSON and does
not call ``codex``. For that OpenClaw window, ``remaining`` is percent-left
(``100 - usedPercent``) of the included Pro 168h window, not a fabricated call
count. If the window or ``usedPercent`` is absent, refresh fails closed.
``status`` names a missing file, a stale file, and a schema mismatch
separately. When no evidence file exists and no local reading or probe is
configured, ``status`` reports ``unconfigured``: no paid quota probe is
configured, ``remaining`` stays null, and model calls stay closed. That path
never launches ``codex`` and never reads ``~/.codex-jeff``.
"""

import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import time


WINDOW_MS = 10 * 60 * 1000
READING_MS = 2 * 60 * 1000
MAX_BYTES = 8192
PROFILE = "openai:jeff-pro"
MODEL = "openai/gpt-6-astra"
EVIDENCE_KEYS = frozenset({
    "version", "profile", "model", "remaining", "observed", "exhausted",
    "paidFallback", "source", "fallbacks", "expiresAt",
})


class QuotaError(ValueError):
    def __init__(self, message, code="rejected"):
        super().__init__(message)
        self.code = code


def lexical(path):
    return Path(os.path.normpath(str(Path(path).absolute())))


def forbidden(path):
    parts = {part.lower() for part in lexical(path).parts}
    return ".codex-jeff" in parts or "codex-jeff" in parts


def destination(path):
    if path is None:
        explicit = os.environ.get("QUOTA_EVIDENCE_PATH", "").strip()
        if not explicit:
            raise QuotaError("Set QUOTA_EVIDENCE_PATH or pass --dest")
        path = Path(explicit)
    target = lexical(path)
    if not target.is_absolute() or forbidden(target) or forbidden(target.resolve(strict=False)):
        raise QuotaError("Refusing a quota evidence path under ~/.codex-jeff")
    if target.is_symlink():
        raise QuotaError("Refusing a symlink quota evidence path")
    return target


def ensure_parent(path):
    parent = path.parent
    if parent.is_symlink() or forbidden(parent):
        raise QuotaError("Refusing a symlink quota evidence path")
    if not parent.exists():
        if parent.parent.is_symlink() or not parent.parent.is_dir():
            raise QuotaError("Quota evidence directory is missing")
        os.mkdir(parent, 0o700)
    if not parent.is_dir() or parent.is_symlink():
        raise QuotaError("Quota evidence directory is missing")
    os.chmod(parent, 0o700)
    info = parent.lstat()
    if stat.S_IMODE(info.st_mode) & 0o077 or info.st_uid != os.getuid():
        raise QuotaError("Quota evidence directory is not private")


def atomic_write(path, payload):
    ensure_parent(path)
    temporary = path.parent / (".quota-" + str(os.getpid()) + ".json")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    handle = os.open(temporary, flags, 0o600)
    try:
        os.write(handle, payload)
        os.fsync(handle)
    except Exception:
        os.close(handle)
        temporary.unlink(missing_ok=True)
        raise
    os.close(handle)
    os.replace(temporary, path)
    os.chmod(path, 0o600)


def read_json(path, kind):
    if path.is_symlink() or forbidden(path):
        raise QuotaError(kind + " is unreadable. No paid route was contacted.", "unreadable")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(path, flags)
    except OSError as error:
        raise QuotaError(kind + " is unreadable. No paid route was contacted.", "unreadable") from error
    try:
        info = os.fstat(handle)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES
                or info.st_size == 0 or stat.S_IMODE(info.st_mode) & 0o077):
            raise QuotaError(kind + " is unreadable. No paid route was contacted.", "unreadable")
        data = os.read(handle, info.st_size)
    finally:
        os.close(handle)
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise QuotaError(kind + " is unreadable. No paid route was contacted.", "unreadable") from error
    if not isinstance(parsed, dict):
        raise QuotaError(kind + " is unreadable. No paid route was contacted.", "unreadable")
    return parsed


def source_mentions_codex_jeff(tool):
    try:
        with tool.open("rb") as handle:
            data = handle.read(65536)
            if b"\0" in data:
                return False
            rest = handle.read(1024 * 1024 + 1)
    except OSError as error:
        raise QuotaError("Quota source command is unusable") from error
    if len(rest) > 1024 * 1024:
        raise QuotaError("Quota source command is unusable")
    return b"codex-jeff" in (data + rest).lower()


def source_command(command):
    if command is None:
        command = os.environ.get("QUOTA_SOURCE_CMD", "").strip()
    if not command:
        raise QuotaError("Refusing to refresh quota evidence without a new subscription reading")
    tool = Path(command)
    if not tool.is_absolute() or tool.is_symlink():
        raise QuotaError("Quota source command is unusable")
    if forbidden(tool) or forbidden(tool.resolve(strict=False)):
        raise QuotaError("Refusing a quota source under ~/.codex-jeff")
    if tool.name == "codex":
        raise QuotaError("Refusing to run codex for a quota reading")
    if not os.access(tool, os.X_OK) or not tool.is_file():
        raise QuotaError("Quota source command is unusable")
    if source_mentions_codex_jeff(tool):
        raise QuotaError("Refusing a quota source that references ~/.codex-jeff")
    return tool


def probe_environment(sandbox):
    """Environment for one probe. Never the shared ~/.codex-jeff profile."""
    env = os.environ.copy()
    env.pop("CODEX_HOME", None)
    if forbidden(sandbox):
        raise QuotaError("Quota source command is unusable")
    env["CODEX_HOME"] = str(sandbox)
    return env


def run_source(command):
    tool = source_command(command)
    try:
        with tempfile.TemporaryDirectory(prefix="quota-codex-home-") as sandbox:
            os.chmod(sandbox, 0o700)
            # The timer uses the configured source. Foreground chat always
            # supplies --source-cmd and keeps its original response deadline.
            background = command is None and tool.name == "andrea_quota_probe_openclaw.py"
            env = probe_environment(Path(sandbox))
            env.pop("ANDREA_BACKGROUND_QUOTA", None)
            if background:
                env["ANDREA_BACKGROUND_QUOTA"] = "1"
            result = subprocess.run(
                [str(tool)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=50 if background else 30, check=False, env=env,
            )
    except QuotaError:
        raise
    except (OSError, subprocess.TimeoutExpired) as error:
        raise QuotaError("Subscription reading was rejected") from error
    if result.returncode != 0 or len(result.stdout) > MAX_BYTES:
        raise QuotaError("Subscription reading was rejected")
    try:
        parsed = json.loads(result.stdout.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise QuotaError("Subscription reading was rejected") from error
    if not isinstance(parsed, dict):
        raise QuotaError("Subscription reading was rejected")
    return parsed


def finite_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and value not in (
        float("inf"), float("-inf"),
    )


def looks_like_openclaw_usage(reading):
    if not isinstance(reading, dict):
        return False
    if isinstance(reading.get("usage"), dict) and isinstance(reading["usage"].get("providers"), list):
        return True
    return isinstance(reading.get("providers"), list) and "remaining" not in reading


def paid_billing(entries):
    if entries in (None, []):
        return False
    if not isinstance(entries, list):
        return True
    for item in entries:
        if not isinstance(item, dict):
            return True
        amount = item.get("amount")
        kind = item.get("type")
        if kind == "balance" and finite_number(amount) and amount > 0:
            return True
        if kind == "spend" and finite_number(amount) and amount > 0:
            return True
        if kind == "budget":
            used = item.get("used")
            if finite_number(used) and used > 0:
                return True
        if kind not in ("balance", "spend", "budget", None) and amount not in (None, 0):
            return True
    return False


def reading_from_openclaw_usage(snapshot, now):
    """Map one OpenClaw usage snapshot onto the reading schema.

    ``remaining`` is percent-left of the OpenAI Pro 168h window. A missing
    window, a non-Pro plan, or a paid credit balance is refused. The mapper
    never invents a remaining count.
    """
    if not isinstance(snapshot, dict):
        raise QuotaError("Subscription reading was rejected")
    usage = snapshot.get("usage") if isinstance(snapshot.get("usage"), dict) else snapshot
    providers = usage.get("providers") if isinstance(usage, dict) else None
    if not isinstance(providers, list):
        raise QuotaError("OpenAI usage window is missing")
    openai = [row for row in providers if isinstance(row, dict) and row.get("provider") == "openai"]
    if len(openai) != 1:
        raise QuotaError("OpenAI usage window is missing")
    row = openai[0]
    plan = str(row.get("plan") or "").strip().lower()
    if plan != "pro":
        raise QuotaError("Subscription reading is not the approved route")
    if paid_billing(row.get("billing")):
        raise QuotaError("Subscription reading names a paid fallback")
    windows = row.get("windows")
    if not isinstance(windows, list) or not windows:
        raise QuotaError("OpenAI usage window is missing")
    chosen = None
    for window in windows:
        if isinstance(window, dict) and str(window.get("label") or "") == "168h":
            chosen = window
            break
    if chosen is None:
        raise QuotaError("OpenAI usage window is missing")
    used = chosen.get("usedPercent")
    if not finite_number(used) or used < 0 or used > 100:
        raise QuotaError("OpenAI usage window is missing")
    remaining = 100 - used
    read_at = usage.get("updatedAt")
    if not finite_number(read_at):
        read_at = now
    return {
        "remaining": remaining,
        "readAt": int(read_at),
        "profile": PROFILE,
        "model": MODEL,
        "source": "subscription",
        "paidFallback": False,
        "fallbacks": [],
        "exhausted": remaining <= 0,
    }


def normalize_reading(reading, now):
    if looks_like_openclaw_usage(reading):
        return reading_from_openclaw_usage(reading, now)
    return reading


def evidence_from_reading(reading, now):
    if not isinstance(reading, dict):
        raise QuotaError("Subscription reading was rejected")
    reading = normalize_reading(reading, now)
    if reading.get("paidFallback") is True or reading.get("fallbacks") not in (None, []):
        raise QuotaError("Subscription reading names a paid fallback")
    if reading.get("profile", PROFILE) != PROFILE or reading.get("model", MODEL) != MODEL:
        raise QuotaError("Subscription reading is not the approved route")
    if reading.get("source", "subscription") != "subscription":
        raise QuotaError("Subscription reading is not an included subscription")
    remaining = reading.get("remaining")
    read_at = reading.get("readAt")
    if isinstance(remaining, bool) or not isinstance(remaining, (int, float)) or remaining < 0:
        raise QuotaError("Subscription reading has no remaining included calls")
    if isinstance(read_at, bool) or not isinstance(read_at, (int, float)):
        raise QuotaError("Subscription reading has no timestamp")
    if read_at > now + 60_000 or now - read_at > READING_MS:
        raise QuotaError("Subscription reading is not fresh. readAt must be within 2 minutes.", "stale")
    observed = int(now)
    return {
        "version": 1,
        "profile": PROFILE,
        "model": MODEL,
        "remaining": remaining,
        "observed": observed,
        "expiresAt": observed + WINDOW_MS,
        "exhausted": remaining <= 0 or reading.get("exhausted") is True,
        "paidFallback": False,
        "source": "subscription",
        "fallbacks": [],
    }


def write_evidence(dest, command, now=None):
    now = int(time.time() * 1000) if now is None else int(now)
    target = destination(dest)
    body = evidence_from_reading(run_source(command), now)
    atomic_write(target, (json.dumps(body, indent=2) + "\n").encode("utf-8"))
    return body


def load_evidence(dest):
    target = destination(dest)
    if target.is_symlink() or forbidden(target):
        raise QuotaError("Quota evidence is unreadable. No paid route was contacted.", "unreadable")
    if not target.exists():
        raise QuotaError("Quota evidence is missing. No paid route was contacted.", "missing")
    return read_json(target, "quota evidence")


def fresh(dest, now=None):
    now = int(time.time() * 1000) if now is None else int(now)
    parsed = load_evidence(dest)
    observed = parsed.get("observed")
    remaining = parsed.get("remaining")
    if set(parsed) - EVIDENCE_KEYS or parsed.get("exhausted") not in (True, False):
        raise QuotaError("Quota evidence is unreadable. No paid route was contacted.", "unreadable")
    if isinstance(remaining, bool) or not isinstance(remaining, (int, float)):
        raise QuotaError("Quota evidence is unreadable. No paid route was contacted.", "unreadable")
    if (not isinstance(observed, int) or isinstance(observed, bool)
            or parsed.get("paidFallback") is not False or parsed.get("fallbacks") != []):
        raise QuotaError(
            "Quota evidence does not match the approved route. No paid route was contacted.",
            "rejected",
        )
    if (parsed.get("version") != 1 or parsed.get("profile") != PROFILE or parsed.get("model") != MODEL
            or parsed.get("source") != "subscription"):
        raise QuotaError(
            "Quota evidence does not match the approved route. No paid route was contacted.",
            "rejected",
        )
    expires = parsed.get("expiresAt")
    if expires is not None and (isinstance(expires, bool) or not isinstance(expires, int)):
        raise QuotaError(
            "Quota evidence does not match the approved route. No paid route was contacted.",
            "rejected",
        )
    if (isinstance(expires, int) and expires <= now) or now - observed > WINDOW_MS or observed > now + 60_000:
        raise QuotaError("Quota evidence is older than 10 minutes. No paid route was contacted.", "stale")
    return parsed


def status(dest, now=None):
    parsed = fresh(dest, now)
    return "exhausted" if parsed.get("exhausted") is True or parsed.get("remaining", 0) <= 0 else "fresh"


def configured_probe():
    """True when a local reading or probe path is named. Never launches it."""
    reading = os.environ.get("QUOTA_READING_FILE", "").strip()
    source = os.environ.get("QUOTA_SOURCE_CMD", "").strip()
    for value in (reading, source):
        if not value:
            continue
        path = Path(value)
        name = path.name.lower()
        if forbidden(path) or "codex-jeff" in value.lower() or name == "codex":
            raise QuotaError("Refusing a quota source under ~/.codex-jeff")
    return bool(reading or source)


def unconfigured_report():
    """Local approved-route status when no paid quota probe is configured."""
    return {
        "ok": True,
        "quota": "unconfigured",
        "reason": "no paid quota probe configured",
        "profile": PROFILE,
        "model": MODEL,
        "remaining": None,
        "modelCalls": "closed",
        "paidFallback": False,
        "fallbacks": [],
    }


def status_report(dest, now=None):
    """CLI status. Missing evidence without a configured probe is unconfigured."""
    try:
        parsed = fresh(dest, now)
    except QuotaError as error:
        if error.code == "missing" and not configured_probe():
            destination(dest)
            return unconfigured_report()
        raise
    quota = "exhausted" if parsed.get("exhausted") is True or parsed.get("remaining", 0) <= 0 else "fresh"
    return {
        "ok": True,
        "quota": quota,
        "profile": parsed.get("profile"),
        "model": parsed.get("model"),
        "remaining": parsed.get("remaining"),
        "modelCalls": "closed" if quota == "exhausted" else "open",
        "paidFallback": False,
        "fallbacks": [],
    }


def load_reading(path):
    """Read one local subscription JSON file. Never launches a model CLI."""
    if path is None:
        explicit = os.environ.get("QUOTA_READING_FILE", "").strip()
        if not explicit:
            raise QuotaError("Set QUOTA_READING_FILE or pass --reading")
        path = Path(explicit)
    tool = lexical(path)
    if not tool.is_absolute() or tool.is_symlink() or forbidden(tool) or forbidden(tool.resolve(strict=False)):
        raise QuotaError("Refusing a quota source under ~/.codex-jeff")
    if tool.name == "codex":
        raise QuotaError("Refusing to run codex for a quota reading")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(tool, flags)
    except OSError as error:
        raise QuotaError("Quota source command is unusable") from error
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES or info.st_size == 0:
            raise QuotaError("Quota source command is unusable")
        data = os.read(handle, info.st_size)
    finally:
        os.close(handle)
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise QuotaError("Quota source command is unusable") from error
    if not isinstance(parsed, dict):
        raise QuotaError("Subscription reading was rejected")
    if parsed.get("paidFallback") is True or parsed.get("fallbacks") not in (None, []):
        raise QuotaError("Subscription reading names a paid fallback")
    if looks_like_openclaw_usage(parsed):
        return reading_from_openclaw_usage(parsed, int(time.time() * 1000))
    if "remaining" not in parsed or "readAt" not in parsed:
        raise QuotaError("Subscription reading was rejected")
    return parsed


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("write", "refresh", "status", "probe"))
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--source-cmd", type=Path)
    parser.add_argument("--reading", type=Path)
    return parser.parse_args(argv)


def main(argv=None):
    os.umask(0o077)
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
        if args.command == "probe":
            print(json.dumps(load_reading(args.reading)))
            return 0
        if args.command == "status":
            print(json.dumps(status_report(args.dest)))
            return 0
        write_evidence(args.dest, args.source_cmd)
        print(json.dumps({"ok": True, "quota": status(args.dest)}))
        return 0
    except QuotaError as error:
        print(json.dumps({"ok": False, "quota": error.code, "error": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
