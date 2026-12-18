#!/usr/bin/env python3
"""Write included-subscription quota evidence. Never invent a remaining count.

The continuity gate treats a reading as expired after 10 minutes. This command
turns one fresh subscription reading into ``quota-evidence.json``. A refresh
without a new reading is refused, paid fallbacks are refused, and paths under
``~/.codex-jeff`` are refused. The ``codex`` binary is refused. A probe never
inherits ``CODEX_HOME``; its child uses a private empty directory instead, so
a wrapper cannot refresh the OpenClaw ``openai:jeff-pro`` token in
``~/.codex-jeff``. OpenClaw gateway status is a safe input only when a separate
wrapper prints this command's JSON and does not call ``codex``.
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


class QuotaError(ValueError):
    pass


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
        raise QuotaError(kind + " is unreadable")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(path, flags)
    except OSError as error:
        raise QuotaError(kind + " is unreadable") from error
    try:
        info = os.fstat(handle)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > MAX_BYTES
                or info.st_size == 0 or stat.S_IMODE(info.st_mode) & 0o077):
            raise QuotaError(kind + " is unreadable")
        data = os.read(handle, info.st_size)
    finally:
        os.close(handle)
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise QuotaError(kind + " is unreadable") from error
    if not isinstance(parsed, dict):
        raise QuotaError(kind + " is unreadable")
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
            result = subprocess.run(
                [str(tool)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=False,
                env=probe_environment(Path(sandbox)),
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


def evidence_from_reading(reading, now):
    if not isinstance(reading, dict):
        raise QuotaError("Subscription reading was rejected")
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
        raise QuotaError("Subscription reading is not fresh")
    return {
        "version": 1,
        "profile": PROFILE,
        "model": MODEL,
        "remaining": remaining,
        "observed": int(now),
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
    return read_json(destination(dest), "quota evidence")


def fresh(dest, now=None):
    now = int(time.time() * 1000) if now is None else int(now)
    parsed = load_evidence(dest)
    observed = parsed.get("observed")
    if not isinstance(observed, int) or parsed.get("paidFallback") is not False or parsed.get("fallbacks") != []:
        raise QuotaError("Quota evidence does not match the approved route")
    if parsed.get("profile") != PROFILE or parsed.get("model") != MODEL or parsed.get("source") != "subscription":
        raise QuotaError("Quota evidence does not match the approved route")
    expires = parsed.get("expiresAt")
    if isinstance(expires, int) and expires <= now:
        raise QuotaError("Quota evidence is older than 10 minutes")
    if now - observed > WINDOW_MS or observed > now + 60_000:
        raise QuotaError("Quota evidence is older than 10 minutes")
    return parsed


def status(dest, now=None):
    parsed = fresh(dest, now)
    return "exhausted" if parsed.get("exhausted") is True or parsed.get("remaining", 0) <= 0 else "fresh"


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("write", "refresh", "status"))
    parser.add_argument("--dest", type=Path)
    parser.add_argument("--source-cmd", type=Path)
    return parser.parse_args(argv)


def main(argv=None):
    os.umask(0o077)
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
        if args.command == "status":
            print(json.dumps({"ok": True, "quota": status(args.dest)}))
            return 0
        write_evidence(args.dest, args.source_cmd)
        print(json.dumps({"ok": True, "quota": status(args.dest)}))
        return 0
    except QuotaError as error:
        print(json.dumps({"ok": False, "error": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
