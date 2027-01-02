#!/usr/bin/env python3
"""Print one OpenClaw usage reading as quota-evidence JSON.

This probe is read-only. It runs ``openclaw status --usage --json`` or reads a
fixture from ``QUOTA_USAGE_JSON``. It never launches ``codex``, never reads
the forbidden Codex home, and never invents ``remaining``. For the OpenAI Pro
168h window, ``remaining`` is percent-left (``100 - usedPercent``). A missing
window, a non-Pro plan, or a paid credit balance exits closed.
"""

import json
import os
from pathlib import Path
import subprocess
import sys
import time


REPO = Path(__file__).resolve().parents[1]
MAX_BYTES = 256 * 1024
# The CLI also initializes the host before its own request timeout.
TIMEOUT_SEC = 45 if os.environ.get("ANDREA_BACKGROUND_QUOTA") == "1" else 25
# Split so this source file is not itself refused as a quota writer input.
FORBIDDEN_HOME = ".codex-" + "jeff"
FORBIDDEN_TOKEN = "codex-" + "jeff"


class ProbeError(ValueError):
    pass


def lexical(path):
    return Path(os.path.normpath(str(Path(path).absolute())))


def forbidden(path):
    parts = {part.lower() for part in lexical(path).parts}
    text = str(path).lower()
    return FORBIDDEN_HOME in parts or FORBIDDEN_TOKEN in parts or FORBIDDEN_TOKEN in text


def refuse_codex_name(path):
    return Path(path).name.lower() == "codex"


def load_writer():
    candidates = (
        Path(__file__).resolve().parent / "quota_evidence.py",
        REPO / "first-officer" / "quota_evidence.py",
        Path.home() / ".local/lib/andrea/quota_evidence.py",
    )
    for candidate in candidates:
        if candidate.is_file() and not candidate.is_symlink() and not forbidden(candidate):
            sys.path.insert(0, str(candidate.parent))
            import quota_evidence  # noqa: WPS433
            return quota_evidence
    raise ProbeError("Quota evidence writer is unavailable")


def usage_fixture():
    explicit = os.environ.get("QUOTA_USAGE_JSON", "").strip()
    if not explicit:
        return None
    path = lexical(explicit)
    if not path.is_absolute() or path.is_symlink() or forbidden(path) or refuse_codex_name(path):
        raise ProbeError("Refusing a quota source under the forbidden Codex home")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(path, flags)
    except OSError as error:
        raise ProbeError("OpenClaw usage snapshot is unreadable") from error
    try:
        info = os.fstat(handle)
        if info.st_size <= 0 or info.st_size > MAX_BYTES:
            raise ProbeError("OpenClaw usage snapshot is unreadable")
        data = os.read(handle, info.st_size)
    finally:
        os.close(handle)
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ProbeError("OpenClaw usage snapshot is unreadable") from error
    if not isinstance(parsed, dict):
        raise ProbeError("OpenClaw usage snapshot is unreadable")
    return parsed


def openclaw_bin():
    explicit = os.environ.get("OPENCLAW_BIN", "").strip()
    candidates = []
    if explicit:
        candidates.append(Path(explicit))
    path_bin = None
    for directory in os.environ.get("PATH", "").split(os.pathsep):
        if directory:
            candidates.append(Path(directory) / "openclaw")
    home = Path.home()
    candidates.append(home / ".local/node24/bin/openclaw")
    seen = set()
    for candidate in candidates:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if forbidden(candidate) or refuse_codex_name(candidate):
            if explicit and str(candidate) == explicit:
                raise ProbeError("Refusing a quota source under the forbidden Codex home")
            continue
        try:
            resolved = candidate.resolve(strict=False)
        except OSError:
            continue
        if forbidden(resolved) or refuse_codex_name(resolved):
            if explicit and str(candidate) == explicit:
                raise ProbeError("Refusing a quota source under the forbidden Codex home")
            continue
        if candidate.is_file() and os.access(candidate, os.X_OK):
            path_bin = candidate
            break
    if path_bin is None:
        raise ProbeError("OpenClaw CLI is unavailable")
    return path_bin


def probe_environment():
    env = os.environ.copy()
    env.pop("CODEX_HOME", None)
    env.pop("QUOTA_USAGE_JSON", None)
    return env


def live_snapshot():
    binary = openclaw_bin()
    try:
        result = subprocess.run(
            [str(binary), "status", "--usage", "--json", "--timeout", "20000"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=TIMEOUT_SEC,
            check=False, env=probe_environment(),
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ProbeError("OpenClaw usage snapshot is unreadable") from error
    if result.returncode != 0 or not result.stdout or len(result.stdout) > MAX_BYTES:
        raise ProbeError("OpenClaw usage snapshot is unreadable")
    try:
        parsed = json.loads(result.stdout.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ProbeError("OpenClaw usage snapshot is unreadable") from error
    if not isinstance(parsed, dict):
        raise ProbeError("OpenClaw usage snapshot is unreadable")
    return parsed


def main(argv=None):
    os.umask(0o077)
    args = sys.argv[1:] if argv is None else argv
    joined = " ".join(args).lower()
    if FORBIDDEN_TOKEN in joined or any(refuse_codex_name(arg) for arg in args):
        print(json.dumps({"ok": False, "error": "Refusing a quota source under the forbidden Codex home"}), file=sys.stderr)
        return 2
    try:
        writer = load_writer()
        snapshot = usage_fixture()
        if snapshot is None:
            snapshot = live_snapshot()
        reading = writer.reading_from_openclaw_usage(snapshot, int(time.time() * 1000))
        print(json.dumps(reading))
        return 0
    except Exception as error:
        message = str(error) if isinstance(error, (ProbeError, ValueError)) else "OpenClaw usage snapshot is unreadable"
        if FORBIDDEN_TOKEN in message.lower():
            message = "Refusing a quota source under the forbidden Codex home"
        print(json.dumps({"ok": False, "error": message}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
