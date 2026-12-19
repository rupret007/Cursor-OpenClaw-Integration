#!/usr/bin/env python3
"""Roll Phases 0–5 onto an OpenClaw 2026.11.5 config.

The default is a dry run: phase preflights, a merged copy of openclaw.json,
and a redacted diff. Pass ``--openclaw`` and ``--verify-install`` together to
validate that copy in a temp file before ``--apply``. ``--apply`` uses the
same validators before it restarts anything. A failed verification restores
the snapshot.

Changing the live ``~/.openclaw`` directory requires ``--allow-live``. This
command does not run sudo, does not invent quota, and does not read or write
``~/.codex-jeff``. Without a safe subscription probe, apply continues degraded
and model calls stay closed. ``tools.deny`` is a sorted unique union. ``read``
and ``exec`` are not added when the live main agent does not already deny them.
"""

import argparse
import copy
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import unicodedata


ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import browser_phase4  # noqa: E402
import mcp_phase1  # noqa: E402
import memory_phase2  # noqa: E402
import policy_phase3  # noqa: E402
import quota_evidence  # noqa: E402
import voice_phase5  # noqa: E402


CONTINUITY = ROOT / "segment1" / "continuity.mjs"
SERVICE = "openclaw-gateway.service"
# systemctl restart returns while the Node process is still binding :18789.
READY_WAIT_SECONDS = 120
READY_POLL_SECONDS = 2
READY_TIMEOUT_ENV = "ANDREA_ROLLOUT_READY_TIMEOUT"
MAX_CONFIG = 512 * 1024
PHASE_MODULES = (mcp_phase1, memory_phase2, policy_phase3, browser_phase4, voice_phase5)
PHASE_PLUGINS = (
    "mcp-relay", "active-memory", "memory-wiki", "policy",
    "web-readability", "document-extract", "browser", "cua-computer", "talk-voice",
)
DENY_LIST_KEYS = frozenset({"deny", "denyTools", "denyCommands", "exclude"})
HOOKS = ("allowConversationAccess", "allowPromptInjection")
RECALL_PLUGINS = frozenset({"active-memory"})
MAIN_TOOLS = frozenset({"exec", "read"})
RELEASE_CANDIDATES = ("browser", "computer", "cron", "sessions_spawn", "subagents")
PAID_PROVIDERS = frozenset({
    "copilot", "deepseek", "elevenlabs", "grok", "microsoft", "minimax", "mlx",
    "openrouter", "xai",
})
# MiniMax brought with the operator's own MINIMAX_API_KEY is an allowed
# cost-effective route. It matches the policy provider allowlist. A fallback
# list, paidFallback flag, or any other paid provider is still a paid route.
BYOK_PROVIDERS = frozenset({"minimax"})
DISALLOWED_ROUTE_PROVIDERS = (PAID_PROVIDERS - BYOK_PROVIDERS) | frozenset({"litellm"})
CONTINUITY_BUNDLE_PATHS = (
    Path("round6") / "runtime" / "segment1" / "continuity.mjs",
    Path("segment1") / "continuity.mjs",
)
SECRET_KEY = re.compile(r"(token|secret|password|apikey|credential|authorization)", re.I)
AGENT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
PINNED = re.compile(r"first-officer-([0-9a-f]{64})")
PREFLIGHTS = (
    (1, ROOT / "mcp_phase1.py"),
    (2, ROOT / "memory_phase2.py"),
    (3, ROOT / "policy_phase3.py"),
    (4, ROOT / "browser_phase4.py"),
    (5, ROOT / "voice_phase5.py"),
)
TTS_ENGINES = ("espeak-ng", "espeak", "piper")
# verify-install.py exits immediately when any of these are set. It takes the
# candidate path as argv only. openclaw config validate still receives
# OPENCLAW_CONFIG_PATH.
VERIFIER_BLOCKED_ENV = (
    "OPENCLAW_CONFIG_PATH",
    "OPENCLAW_BUNDLED_PLUGINS_DIR",
    "OPENCLAW_DEV_SOURCE_ROOT",
    "OPENCLAW_STATE_DIR",
    "OPENCLAW_HOME",
)


class RolloutError(ValueError):
    """Operator-facing failure. The message names no secret."""


def lexical(path):
    return Path(os.path.normpath(str(Path(path).absolute())))


def home_directories():
    homes = {lexical(Path.home())}
    try:
        homes.add(lexical(pwd.getpwuid(os.getuid()).pw_dir))
    except KeyError:
        pass
    return homes


def path_forbidden(path):
    parts = {part.lower() for part in lexical(path).parts}
    return ".codex-jeff" in parts or "codex-jeff" in parts


def live_roots():
    return {lexical(home / ".openclaw") for home in home_directories()}


def is_live_root(path):
    return lexical(path) in live_roots()


def assert_not_forbidden(path):
    if path_forbidden(path):
        raise RolloutError("Refusing a path under ~/.codex-jeff")
    resolved = lexical(Path(path).resolve(strict=False))
    if path_forbidden(resolved):
        raise RolloutError("Refusing a path under ~/.codex-jeff")
    return resolved


def walk_unlinked(path, kind):
    if not Path(path).is_absolute():
        raise RolloutError(kind + " must be absolute")
    assert_not_forbidden(path)
    current = Path(lexical(path).anchor)
    for part in lexical(path).parts[1:]:
        current = current / part
        if current.is_symlink():
            raise RolloutError("Refusing a symlink in the " + kind)
        if not current.exists():
            raise RolloutError(kind + " must exist")
    return current


def assert_directory(path, kind):
    current = walk_unlinked(path, kind)
    info = current.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid():
        raise RolloutError(kind + " must be a private directory")
    if stat.S_IMODE(info.st_mode) & 0o022:
        raise RolloutError(kind + " is writable by the group or others")
    assert_not_forbidden(current.resolve())
    return current


def ensure_private_dir(path):
    target = lexical(path)
    assert_not_forbidden(target)
    if target.is_symlink():
        raise RolloutError("Refusing a symlink in the phase state path")
    if not target.exists():
        parent = target.parent
        if not parent.exists():
            ensure_private_dir(parent)
        elif parent.is_symlink() or not parent.is_dir():
            raise RolloutError("Phase state path is not a directory")
        os.mkdir(target, 0o700)
    os.chmod(target, 0o700)
    return assert_directory(target, "phase state")


def read_private(path, limit, kind):
    if not path.is_absolute():
        raise RolloutError(kind + " must be absolute")
    assert_not_forbidden(path)
    if path.is_symlink():
        raise RolloutError("Refusing a symlink in the " + kind)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(path, flags)
    except OSError as error:
        raise RolloutError(kind + " is unreadable") from error
    try:
        info = os.fstat(handle)
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) & 0o077 or info.st_size > limit or info.st_size <= 0):
            raise RolloutError(kind + " is unreadable")
        data = os.read(handle, info.st_size)
        if len(data) != info.st_size:
            raise RolloutError(kind + " is unreadable")
    finally:
        os.close(handle)
    return data


def load_json(path, limit, kind):
    try:
        parsed = json.loads(read_private(path, limit, kind).decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise RolloutError(kind + " is not JSON") from error
    if not isinstance(parsed, dict):
        raise RolloutError(kind + " must be a JSON object")
    return parsed


def dump_config(config):
    return (json.dumps(config, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def fsync_parent(path):
    handle = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(handle)
    finally:
        os.close(handle)


def atomic_write(path, payload, mode):
    if path.is_symlink():
        raise RolloutError("Refusing to replace a symlink")
    parent = assert_directory(path.parent, "parent directory")
    temporary = parent / (".andrea-phases-" + str(os.getpid()) + "-" + path.name)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    handle = os.open(temporary, flags, mode)
    try:
        os.write(handle, payload)
        os.fsync(handle)
    except Exception:
        os.close(handle)
        temporary.unlink(missing_ok=True)
        raise
    os.close(handle)
    os.chmod(temporary, mode)
    os.replace(temporary, path)
    fsync_parent(parent)


def phase0_preflight():
    if CONTINUITY.is_symlink() or not CONTINUITY.is_file() or path_forbidden(CONTINUITY):
        raise RolloutError("Phase 0 continuity source is unreadable")
    try:
        text = CONTINUITY.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as error:
        raise RolloutError("Phase 0 continuity source is unreadable") from error
    if len(text.encode("utf-8")) > 1_048_576:
        raise RolloutError("Phase 0 continuity source is unreadable")
    required = (
        "openai:jeff-pro", "openai/gpt-6-astra", "FO_QUOTA_EVIDENCE", "paidFallback",
        "continuity-ledger.json", "quota-evidence.json",
    )
    if any(marker not in text for marker in required) or ".codex-jeff" in text:
        raise RolloutError("Phase 0 continuity contract is not the bundled quota gate")
    try:
        check = subprocess.run(
            ["node", "--check", str(CONTINUITY)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RolloutError("Phase 0 continuity source could not be parsed") from error
    if check.returncode != 0:
        raise RolloutError("Phase 0 continuity source could not be parsed")
    return {"ok": True, "phase": 0, "writes": 0}


def preflight_reason(stderr, payload):
    try:
        diagnostic = json.loads(stderr)
    except json.JSONDecodeError:
        diagnostic = None
    for report in (diagnostic, payload):
        if not isinstance(report, dict):
            continue
        errors = report.get("errors")
        candidates = [report.get("error")]
        if isinstance(errors, list):
            candidates.append("; ".join(item for item in errors if isinstance(item, str) and item.strip()))
        for reason in candidates:
            if not isinstance(reason, str):
                continue
            reason = "".join(" " if unicodedata.category(c).startswith("C") else c for c in reason)
            reason = " ".join(reason.split())
            if not reason:
                continue
            # Check the whole diagnostic before truncating a possible credential.
            if SECRET_KEY.search(reason) or re.search(
                r"codex-jeff|api[ _-]key|bearer|private[ _-]key|\bsk-|gh[pousr]_|github_pat_|"
                r"xox[baprs]-|\d{6,}:[\w-]{20,}|\b(?=[a-z0-9_-]*\d)[a-z0-9_-]{32,}",
                reason, re.I,
            ):
                return None
            return reason[:200].rstrip()


def run_preflight(phase, script):
    try:
        result = subprocess.run(
            [sys.executable, "-B", str(script), "check"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=60, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RolloutError("Phase " + str(phase) + " preflight did not finish") from error
    failure = f"Phase {phase} preflight failed"
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError:
        payload = None
        fallback = f"Phase {phase} preflight did not finish"
    else:
        fallback = failure
    if result.returncode != 0 or not isinstance(payload, dict) or payload.get("ok") is not True:
        reason = preflight_reason(result.stderr, payload)
        raise RolloutError(f"{failure}: {reason}" if reason else fallback)
    if payload.get("writes") not in (None, 0):
        raise RolloutError("Phase " + str(phase) + " preflight wrote state")
    return payload


def run_preflights():
    reports = {"0": phase0_preflight()}
    for phase, script in PREFLIGHTS:
        reports[str(phase)] = run_preflight(phase, script)
    return reports


def union_names(existing, extra):
    if existing is None:
        existing = []
    if not isinstance(existing, list) or not isinstance(extra, list):
        raise RolloutError("A deny list is not a list of names")
    seen = []
    for item in existing + extra:
        if not isinstance(item, str) or not item:
            raise RolloutError("A deny list contains a name that is not text")
        if item not in seen:
            seen.append(item)
    return seen


def deep_merge(base, overlay, path=""):
    if not isinstance(overlay, dict):
        raise RolloutError("An overlay is not an object")
    if not isinstance(base, dict):
        base = {}
    merged = dict(base)
    for key, value in overlay.items():
        child = path + "." + key if path else key
        if key == "hooks" and isinstance(value, dict):
            merged[key] = copy.deepcopy(value)
            continue
        if path == "talk" and key == "providers" and isinstance(value, dict):
            merged[key] = copy.deepcopy(value)
            continue
        if isinstance(value, dict):
            merged[key] = deep_merge(merged.get(key), value, child)
            continue
        if isinstance(value, list):
            if key in DENY_LIST_KEYS:
                merged[key] = union_names(merged.get(key), value)
            else:
                merged[key] = copy.deepcopy(value)
            continue
        merged[key] = copy.deepcopy(value)
    return merged


def released_names():
    decisions = {
        "browser": (browser_phase4.DENIED, voice_phase5.DENIED),
        "computer": (browser_phase4.DENIED, voice_phase5.DENIED),
        "cron": (policy_phase3.DENIED, browser_phase4.DENIED, voice_phase5.DENIED),
        "sessions_spawn": (policy_phase3.DENIED, browser_phase4.DENIED, voice_phase5.DENIED),
        "subagents": (policy_phase3.DENIED, browser_phase4.DENIED, voice_phase5.DENIED),
    }
    return tuple(name for name in RELEASE_CANDIDATES if all(name not in denied for denied in decisions[name]))


def phase_deny_names():
    names = []
    for module in PHASE_MODULES:
        for name in module.DENIED:
            if name not in names:
                names.append(name)
    return names


def intended_deny(live_deny):
    """Sorted union of the live denials and later-phase denials.

    ``read`` and ``exec`` stay available when main does not already deny them.
    A later phase that enables browser, computer, cron, or sub-agents does not
    keep the earlier blanket denial, unless the live config already listed it.
    """
    if live_deny is None:
        live_deny = []
    if not isinstance(live_deny, list):
        raise RolloutError("tools.deny is not a list")
    live = union_names(live_deny, [])
    released = set(released_names())
    skipped = sorted(name for name in MAIN_TOOLS if name not in live and name in phase_deny_names())
    names = set(live)
    for name in phase_deny_names():
        if name in skipped or (name in released and name not in live):
            continue
        names.add(name)
    return sorted(names), skipped


def finalize_deny(live, merged):
    deny, skipped = intended_deny(lookup(live, "tools", "deny"))
    tools = merged.setdefault("tools", {})
    if not isinstance(tools, dict):
        raise RolloutError("tools is not an object")
    tools["deny"] = deny
    sub = lookup(merged, "tools", "subagents", "tools", "deny")
    if isinstance(sub, list):
        merged["tools"]["subagents"]["tools"]["deny"] = sorted(set(union_names(sub, [])))
    return skipped


def resolve_agent_id(live):
    agents = live.get("agents")
    if not isinstance(agents, dict):
        raise RolloutError("Live OpenClaw config has no agent id; expected agents.entries.main")
    entries = agents.get("entries")
    chosen = None
    if isinstance(entries, dict) and entries:
        if "main" in entries:
            chosen = "main"
        elif len(entries) == 1:
            chosen = next(iter(entries))
        else:
            raise RolloutError("Live OpenClaw config has more than one agent and none is main")
    else:
        listing = agents.get("list") if isinstance(agents.get("list"), list) else []
        ids = []
        default = None
        for item in listing:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                ids.append(item["id"])
                if item.get("default") is True:
                    default = item["id"]
        if isinstance(default, str):
            chosen = default
        elif "main" in ids:
            chosen = "main"
        elif len(ids) == 1:
            chosen = ids[0]
        elif not ids:
            chosen = "main"
        else:
            raise RolloutError("Live OpenClaw config has no agent id; expected agents.entries.main")
    if not isinstance(chosen, str) or AGENT_ID.fullmatch(chosen) is None:
        raise RolloutError("Live OpenClaw agent id is unusable")
    return chosen


def finalize_mcp_events(live, merged, callback_origin):
    entries = merged.setdefault("plugins", {}).setdefault("entries", {})
    if not isinstance(entries, dict):
        raise RolloutError("Plugin entries are not an object")
    if callback_origin:
        try:
            origin = mcp_phase1.public_https_origin(callback_origin)
        except mcp_phase1.PreflightError as error:
            raise RolloutError(str(error)) from error
        entry = entries.get("mcp-events")
        if not isinstance(entry, dict):
            raise RolloutError("mcp-events could not be added")
        entry["enabled"] = True
        entry["hooks"] = {"allowConversationAccess": False, "allowPromptInjection": False}
        entry["config"] = {"callbackOrigin": origin}
        return "enabled"
    live_origin = lookup(live, "plugins", "entries", "mcp-events", "config", "callbackOrigin")
    origin = None
    if isinstance(live_origin, str):
        try:
            origin = mcp_phase1.public_https_origin(live_origin)
        except mcp_phase1.PreflightError:
            origin = None
    if origin and isinstance(entries.get("mcp-events"), dict):
        entries["mcp-events"]["config"] = {"callbackOrigin": origin}
        entries["mcp-events"]["hooks"] = {"allowConversationAccess": False, "allowPromptInjection": False}
        entries["mcp-events"]["enabled"] = True
        return "kept-live-origin"
    entries.pop("mcp-events", None)
    return "omitted"


def phase_state_dir(state):
    if is_live_root(state):
        return lexical(Path.home() / ".local/state/openclaw-firstofficer")
    return lexical(state / "openclaw-firstofficer")


def retarget_state(merged, directory, live_paths):
    policy = lookup(merged, "plugins", "entries", "policy", "config")
    vault = lookup(merged, "plugins", "entries", "memory-wiki", "config", "vault")
    if not isinstance(policy, dict) or not isinstance(vault, dict):
        raise RolloutError("Phase state paths are missing from the overlay")
    if live_paths:
        policy["path"] = "~/.local/state/openclaw-firstofficer/phase3-policy.jsonc"
        vault["path"] = "~/.local/state/openclaw-firstofficer/memory-wiki"
        return
    policy["path"] = str(directory / "phase3-policy.jsonc")
    vault["path"] = str(directory / "memory-wiki")


def set_reload_off(merged):
    gateway = merged.setdefault("gateway", {})
    if not isinstance(gateway, dict):
        raise RolloutError("gateway is not an object")
    reload = gateway.setdefault("reload", {})
    if not isinstance(reload, dict):
        raise RolloutError("gateway.reload is not an object")
    reload["mode"] = "off"


def lookup(document, *parts):
    current = document
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def without_reload_mode(gateway):
    if not isinstance(gateway, dict):
        return gateway
    clone = copy.deepcopy(gateway)
    reload = clone.get("reload")
    if isinstance(reload, dict):
        reload = dict(reload)
        reload.pop("mode", None)
        if reload:
            clone["reload"] = reload
        else:
            clone.pop("reload", None)
    return clone


def assert_preserved(before, after):
    paths = (
        ("auth",), ("channels",), ("models",), ("commands",),
        ("agents", "entries"), ("agents", "defaults", "model"),
        ("agents", "defaults", "modelPolicy"),
    )
    for parts in paths:
        if lookup(before, *parts) != lookup(after, *parts):
            raise RolloutError("Live auth, Telegram, or model routing would change")
    if without_reload_mode(lookup(before, "gateway")) != without_reload_mode(lookup(after, "gateway")):
        raise RolloutError("Live gateway settings other than reload.mode would change")
    before_entries = lookup(before, "plugins", "entries") or {}
    after_entries = lookup(after, "plugins", "entries") or {}
    owned = set(PHASE_PLUGINS) | {"mcp-events"}
    for name, entry in before_entries.items():
        if name in owned:
            continue
        if after_entries.get(name) != entry:
            raise RolloutError("A plugin outside phases 1-5 would change")


def text_mentions_codex(value):
    if isinstance(value, str):
        return ".codex-jeff" in value or "/codex-jeff" in value
    if isinstance(value, dict):
        return any(text_mentions_codex(item) or (isinstance(key, str) and "codex-jeff" in key) for key, item in value.items())
    if isinstance(value, list):
        return any(text_mentions_codex(item) for item in value)
    return False


def in_provider_catalog(path):
    """True for stored provider definitions that are not selected as a route."""
    return (path == "models.providers" or path.startswith("models.providers.")
            or path == "auth.profiles" or path.startswith("auth.profiles."))


def route_provider(value):
    if not isinstance(value, str):
        return ""
    token = value.split("@", 1)[0].strip().lower()
    if "/" in token:
        token = token.split("/", 1)[0]
    return token


def paid_paths(value, path=""):
    """Active primary/fallback routes and any codex-jeff reference.

    Pre-existing ``models.providers`` and ``auth.profiles`` entries are catalog
    data. They are not a route unless a primary, fallback, or provider field
    outside that catalog selects one. A MiniMax primary or provider selected
    with the operator's own key is allowed. A non-empty fallback list is not.
    """
    found = []
    catalog = in_provider_catalog(path)
    if isinstance(value, dict):
        if path == "talk.providers" and set(value) != {"system"}:
            found.append(path)
        for key, item in value.items():
            child = path + "." + key if path else key
            lowered = key.lower().replace("_", "")
            if catalog:
                found.extend(paid_paths(item, child))
            elif lowered == "modelfallback" and item not in (None, "", [], {}):
                found.append(child)
            elif lowered == "paidfallback" and item is True:
                found.append(child)
            elif key == "fallbacks" and isinstance(item, list) and item:
                found.append(child)
            elif key == "primary" and route_provider(item) in DISALLOWED_ROUTE_PROVIDERS:
                found.append(child)
            elif key == "provider" and isinstance(item, str) and item.lower() in DISALLOWED_ROUTE_PROVIDERS:
                found.append(child)
            else:
                found.extend(paid_paths(item, child))
    elif isinstance(value, list):
        leaf = path.rsplit(".", 1)[-1]
        if leaf in DENY_LIST_KEYS or leaf == "exclude":
            return found
        for index, item in enumerate(value):
            found.extend(paid_paths(item, path + "[" + str(index) + "]"))
    elif isinstance(value, str) and (".codex-jeff" in value or "codex-jeff" in value):
        found.append(path or "codex-jeff")
    return found


def hooks_closed(entry):
    hooks = entry.get("hooks") if isinstance(entry, dict) else None
    return (isinstance(hooks, dict) and tuple(sorted(hooks)) == HOOKS
            and all(hooks.get(name) is False for name in HOOKS))


def hooks_match(name, entry):
    """active-memory may run its pre-reply recall hook. Every other plugin stays closed."""
    hooks = entry.get("hooks") if isinstance(entry, dict) else None
    if not isinstance(hooks, dict) or tuple(sorted(hooks)) != HOOKS:
        return False
    expected = name in RECALL_PLUGINS
    return all(hooks.get(hook) is expected for hook in HOOKS)


def assert_invariants(config, agent_id):
    entries = lookup(config, "plugins", "entries")
    if not isinstance(entries, dict):
        raise RolloutError("Plugin entries are missing")
    for name in PHASE_PLUGINS:
        entry = entries.get(name)
        if not isinstance(entry, dict) or entry.get("enabled") is not True or not hooks_match(name, entry):
            raise RolloutError("Phase plugin " + name + " is not enabled with the 2026.11.5 hooks")
    if "mcp-events" in entries:
        origin = lookup(entries, "mcp-events", "config", "callbackOrigin")
        try:
            if not isinstance(origin, str) or mcp_phase1.public_https_origin(origin) != origin:
                raise RolloutError("mcp-events callback origin is not a public https URL")
        except mcp_phase1.PreflightError as error:
            raise RolloutError("mcp-events callback origin is not a public https URL") from error
        if not hooks_closed(entries["mcp-events"]):
            raise RolloutError("mcp-events hooks are not closed")
    relay = entries["mcp-relay"].get("config")
    if not isinstance(relay, dict) or relay.get("relayUrl") != mcp_phase1.RELAY_URL:
        raise RolloutError("mcp-relay is not the bundled relay")
    server = lookup(config, "mcp", "servers", "time")
    if (not isinstance(server, dict) or server.get("command") != "uvx"
            or server.get("args") != list(mcp_phase1.SERVER_ARGS)
            or server.get("toolFilter", {}).get("include") != list(mcp_phase1.READ_ONLY)):
        raise RolloutError("The time server is not the read-only Chicago contract")
    memory = entries["active-memory"].get("config")
    if (not isinstance(memory, dict) or memory.get("model") != policy_phase3.MODEL
            or "modelFallbackPolicy" in memory or "modelFallback" in memory
            or memory.get("agents") != [agent_id]):
        raise RolloutError("active-memory is not bound to the live agent")
    policy = entries["policy"].get("config")
    if not isinstance(policy, dict) or policy.get("workspaceRepairs") is not False or policy.get("enabled") is not True:
        raise RolloutError("The bundled policy plugin is not in report-only mode")
    if lookup(config, "agents", "defaults", "subagents", "maxConcurrent") != 1:
        raise RolloutError("Sub-agents are not limited to one concurrent run")
    if lookup(config, "cron", "sessionRetention") is not False:
        raise RolloutError("Cron session retention is not off")
    if lookup(config, "gateway", "reload", "mode") != "off":
        raise RolloutError("gateway.reload.mode must stay off so a restart is required")
    browser = config.get("browser")
    ssrf = browser.get("ssrfPolicy") if isinstance(browser, dict) else None
    if (not isinstance(browser, dict) or browser.get("evaluateEnabled") is not False
            or not isinstance(ssrf, dict) or ssrf.get("dangerouslyAllowPrivateNetwork") is not False
            or "allowPrivateNetwork" in ssrf or ssrf.get("allowedHostnames") != []):
        raise RolloutError("The bundled browser is not held to the 2026.11.5 SSRF contract")
    if "driverPath" in (entries["cua-computer"].get("config") or {}):
        raise RolloutError("cua-computer must keep the bundled driver")
    talk = config.get("talk")
    if (not isinstance(talk, dict) or talk.get("provider") != "system"
            or talk.get("providers") != {"system": {}} or "realtime" in talk):
        raise RolloutError("Voice is not limited to the bundled system provider")
    web = lookup(config, "tools", "web")
    fetch = web.get("fetch") if isinstance(web, dict) else None
    if (not isinstance(web, dict) or lookup(web, "search", "enabled") is not False
            or not isinstance(fetch, dict) or fetch.get("readability") is not True
            or fetch.get("maxRedirects") != 0):
        raise RolloutError("Web fetch is not the bundled readability contract")
    actual = lookup(config, "tools", "deny")
    if not isinstance(actual, list) or actual != sorted(set(actual)):
        raise RolloutError("tools.deny is not a sorted unique union")
    if any(name not in actual for name in ("paid-fallback", "send", "wiki_apply")):
        raise RolloutError("tools.deny dropped an intentional phase denial")
    sub = lookup(config, "tools", "subagents", "tools", "deny")
    if not isinstance(sub, list) or any(name not in sub for name in policy_phase3.SUBAGENT_DENY):
        raise RolloutError("Sub-agent denials do not match the phase 3 contract")
    order = lookup(config, "auth", "order", "openai")
    model = lookup(config, "agents", "defaults", "model")
    if order != ["openai:jeff-pro"] or not isinstance(model, dict):
        raise RolloutError("The approved OpenAI profile is not the only route")
    if model.get("primary") != policy_phase3.MODEL or model.get("fallbacks") != []:
        raise RolloutError("Model routing is not gpt-6-astra with an empty fallback list")
    thinking = lookup(config, "agents", "entries", "main", "thinkingDefault")
    if thinking not in (None, "low"):
        raise RolloutError("Main-agent reasoning is not low")
    telegram = lookup(config, "channels", "telegram")
    if not isinstance(telegram, dict):
        raise RolloutError("Telegram is not configured")
    if (telegram.get("enabled") is not True or telegram.get("dmPolicy") != "allowlist"
            or telegram.get("groupPolicy") != "disabled" or telegram.get("accounts")):
        raise RolloutError("Telegram is not in the read-only allowlist posture")
    for key in ("username", "botUsername"):
        if key in telegram and "andrea_nanobot" not in str(telegram[key]):
            raise RolloutError("Telegram identity is not @andrea_nanobot")
    problems = paid_paths(config)
    if problems or text_mentions_codex(config):
        raise RolloutError("Paid fallback or codex-jeff reference: " + ", ".join(problems[:8] or ["codex-jeff"]))


def changed_paths(before, after, path=""):
    if before == after:
        return []
    if isinstance(before, dict) and isinstance(after, dict):
        paths = []
        for key in list(dict.fromkeys(list(before) + list(after))):
            child = path + "." + key if path else key
            if key not in before:
                paths.append("+" + child)
            elif key not in after:
                paths.append("-" + child)
            else:
                paths.extend(changed_paths(before[key], after[key], child))
        return paths
    label = path or "<root>"
    if SECRET_KEY.search(label):
        return ["~" + label + " [redacted]"]
    return ["~" + label]


def phase_overlays(callback_origin):
    overlays = []
    for module in PHASE_MODULES:
        profile = module.load_profile()
        if module is mcp_phase1:
            overlays.append(module.openclaw_overlay(profile, callback_origin))
        else:
            overlays.append(module.openclaw_overlay(profile))
    return overlays


def merge_config(live, callback_origin, state):
    agent_id = resolve_agent_id(live)
    merged = copy.deepcopy(live)
    for overlay in phase_overlays(callback_origin):
        merged = deep_merge(merged, overlay)
    skipped = finalize_deny(live, merged)
    memory = lookup(merged, "plugins", "entries", "active-memory", "config")
    if not isinstance(memory, dict):
        raise RolloutError("active-memory config is missing")
    memory["agents"] = [agent_id]
    # OpenClaw 2026.11.5 logs a deprecation warning when modelFallbackPolicy is
    # present. The current schema pins config.model and leaves modelFallback unset.
    memory.pop("modelFallbackPolicy", None)
    memory.pop("modelFallback", None)
    events = finalize_mcp_events(live, merged, callback_origin)
    ssrf = lookup(merged, "browser", "ssrfPolicy")
    if isinstance(ssrf, dict):
        ssrf.pop("allowPrivateNetwork", None)
    set_reload_off(merged)
    retarget_state(merged, phase_state_dir(state), is_live_root(state))
    assert_preserved(live, merged)
    deny, skipped = intended_deny(lookup(live, "tools", "deny"))
    if merged["tools"]["deny"] != deny:
        raise RolloutError("tools.deny is not the sorted union")
    assert_invariants(merged, agent_id)
    added = [name for name in deny if name not in (lookup(live, "tools", "deny") or [])]
    diff = {
        "agentId": agent_id,
        "mcpEvents": events,
        "denyAdded": added,
        "denySkippedForMain": skipped,
        "changedPaths": changed_paths(live, merged),
    }
    return merged, diff


def tts_report():
    for name in TTS_ENGINES:
        found = shutil.which(name)
        if found and not path_forbidden(found):
            return {"available": True, "engine": name, "need": None}
    return {"available": False, "engine": None, "need": "espeak-ng"}


def require_tts():
    report = tts_report()
    if report["available"] is not True:
        raise RolloutError("Phase 5 talk.provider=system needs a local TTS engine such as espeak-ng")
    return report


def bundle_roots(config):
    paths = lookup(config, "plugins", "load", "paths")
    roots = []
    if not isinstance(paths, list):
        return roots
    for raw in paths:
        if not isinstance(raw, str) or path_forbidden(raw):
            raise RolloutError("A plugin load path is unusable")
        current = Path(raw)
        if current.is_symlink() or path_forbidden(current):
            raise RolloutError("A plugin load path is unusable")
        for parent in [current.parent, *current.parents]:
            if parent.name.startswith("first-officer-"):
                if parent.is_symlink():
                    raise RolloutError("Refusing a symlink bundle path")
                roots.append(parent)
                break
    return roots


def release_hint():
    from stage import PRO_SUMMARY_RECEIPTS
    return (
        "Build a bundle that contains round6/runtime/segment1/continuity.mjs "
        "(stage.py layout) or segment1/continuity.mjs, then review "
        "python3 -B first-officer/release.py --dry-run build and "
        "python3 -B first-officer/release.py --dry-run activate. "
        "Export FO_ACCEPTANCE_ROOT to a private directory you can write. "
        "/var/lib/openclaw-fo is the seal directory sudo creates during activate "
        "and does not need to exist yet. "
        "The sudo steps that publish /opt/openclaw-fo and the pin live only in activate; "
        "this rollout does not run sudo. The live pin to replace is "
        + PRO_SUMMARY_RECEIPTS + ". "
        "Roll back that release with python3 -B first-officer/release.py rollback <backup>."
    )


def bundle_has_continuity(root):
    """True when the staged or legacy continuity file is a real file."""
    found = False
    for relative in CONTINUITY_BUNDLE_PATHS:
        candidate = root / relative
        if not candidate.exists() and not candidate.is_symlink():
            continue
        if candidate.is_symlink():
            raise RolloutError("Refusing a symlink bundle path")
        if candidate.is_file():
            found = True
    return found


def assert_phase0_bundle(config, writing_live):
    roots = bundle_roots(config)
    if not roots:
        if writing_live:
            raise RolloutError("Pinned First Officer bundle was not found. " + release_hint())
        return "unpinned"
    missing = [root for root in roots if not bundle_has_continuity(root)]
    if missing:
        raise RolloutError(
            "Pinned bundle lacks round6/runtime/segment1/continuity.mjs. " + release_hint()
        )
    return "present"


def phase0_bundle_state(config):
    """Report the bundle without failing a config-only dry run."""
    try:
        roots = bundle_roots(config)
    except RolloutError:
        return "unusable"
    if not roots:
        return "unpinned"
    try:
        if all(bundle_has_continuity(root) for root in roots):
            return "present"
    except RolloutError:
        return "unusable"
    return "missing"


def pinned_digest(config):
    for root in bundle_roots(config):
        match = PINNED.fullmatch(root.name)
        if match:
            return match.group(1)
    return None


def systemctl_show(properties):
    try:
        result = subprocess.run(
            ["systemctl", "--user", "show", SERVICE, *[arg for name in properties for arg in ("-p", name)]],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=20, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RolloutError("OpenClaw restart count is unavailable") from error
    if result.returncode != 0:
        raise RolloutError("OpenClaw restart count is unavailable")
    fields = {}
    for line in result.stdout.splitlines():
        key, separator, value = line.partition("=")
        if separator:
            fields[key] = value.strip()
    return fields


def main_pid_running(pid):
    """True when systemd's MainPID is a live process. Zero means it has exited."""
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def restart_count(state, allow_live):
    """Return the harness counter, or a live (InvocationID, MainPID, ActiveState, NRestarts).

    ``NRestarts`` counts automatic ``Restart=`` jobs only. An explicit
    ``systemctl restart`` does not increment it (an explicit start resets it),
    while ``InvocationID`` and ``MainPID`` change and ``ActiveState`` stays
    ``active``. Offline runs keep the ``nrestarts`` file, which does advance by one.
    """
    if allow_live and is_live_root(state):
        fields = systemctl_show(("InvocationID", "MainPID", "ActiveState", "NRestarts"))
        pid_text = fields.get("MainPID", "")
        restarts_text = fields.get("NRestarts", "")
        if ("InvocationID" not in fields or "ActiveState" not in fields
                or not pid_text.isdigit() or not restarts_text.isdigit()):
            raise RolloutError("OpenClaw restart count is unavailable")
        return (fields["InvocationID"], int(pid_text), fields["ActiveState"], int(restarts_text))
    path = state / "nrestarts"
    if not path.exists():
        return 0
    text = read_private(path, 64, "restart count").decode("utf-8").strip()
    if not text.isdigit():
        raise RolloutError("OpenClaw restart count is unavailable")
    return int(text)


def restart_confirmed(before, after):
    """True when a restart is proven.

    The harness counter must advance by one. A live unit is confirmed when it
    is active, ``InvocationID`` changed to a non-empty id, ``MainPID`` changed
    to a running process, and ``NRestarts`` did not increase.
    """
    if type(before) is int:
        return type(after) is int and after == before + 1
    if not (isinstance(before, tuple) and isinstance(after, tuple) and len(before) == 4 and len(after) == 4):
        return False
    before_id, before_pid, _before_active, before_restarts = before
    after_id, after_pid, after_active, after_restarts = after
    invocation_ok = isinstance(after_id, str) and after_id != "" and set(after_id) != {"0"} and after_id != before_id
    return (after_active == "active" and invocation_ok and after_pid != before_pid
            and main_pid_running(after_pid) and type(before_restarts) is int and type(after_restarts) is int
            and after_restarts <= before_restarts)


def require_restart(before, after):
    if restart_confirmed(before, after):
        return
    if type(before) is int:
        raise RolloutError("OpenClaw restart count did not advance by one")
    raise RolloutError("OpenClaw gateway restart was not confirmed")


def tool_path(binary, kind):
    """Accept an absolute regular file, or a symlink to one.

    npm global bins are symlinks (``bin/openclaw`` -> ``../lib/node_modules/...``).
    The resolved target must be a regular executable file and must pass the same
    path checks as a direct binary. A dangling link, a directory, or a target
    under ``~/.codex-jeff`` is refused.
    """
    tool = Path(binary)
    if not tool.is_absolute() or path_forbidden(tool):
        raise RolloutError(kind + " is unusable")
    if tool.is_symlink():
        try:
            resolved = Path(os.path.realpath(tool, strict=True))
        except (OSError, RuntimeError) as error:
            raise RolloutError(kind + " is unusable") from error
        try:
            info = resolved.lstat()
        except OSError as error:
            raise RolloutError(kind + " is unusable") from error
        if (not resolved.is_absolute() or stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode)
                or path_forbidden(resolved) or not os.access(resolved, os.X_OK)):
            raise RolloutError(kind + " is unusable")
        return resolved
    if not tool.is_file():
        raise RolloutError(kind + " is unusable")
    return tool


def verifier_env():
    """Environment for verify-install.py. Those five variables make it refuse to run."""
    env = os.environ.copy()
    for name in VERIFIER_BLOCKED_ENV:
        env.pop(name, None)
    return env


def validate_candidate(payload, live_path, openclaw, verify_install, release):
    if not openclaw or not verify_install or not release:
        raise RolloutError("Refusing to apply before openclaw config validate and verify-install.py")
    from stage import ROLLBACK_SLOT
    checker = tool_path(openclaw, "openclaw")
    verifier = tool_path(verify_install, "verify-install.py")
    directory = tempfile.mkdtemp(prefix="andrea-phases-validate-")
    try:
        os.chmod(directory, 0o700)
        target = Path(directory) / "openclaw.json"
        atomic_write(target, payload, 0o600)
        validate_env = {
            **os.environ,
            "OPENCLAW_CONFIG_PATH": str(target),
            "OPENCLAW_LIVE_CONFIG": str(live_path),
        }
        try:
            checked = subprocess.run(
                [str(checker), "config", "validate", "--json"],
                env=validate_env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=60, check=False,
            )
            verified = subprocess.run(
                [sys.executable, "-I", "-B", str(verifier), str(target), release, ROLLBACK_SLOT],
                env=verifier_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as error:
            raise RolloutError("OpenClaw rejected the merged configuration") from error
        try:
            parsed = json.loads(checked.stdout)
        except json.JSONDecodeError:
            parsed = {}
        if checked.returncode != 0 or not isinstance(parsed, dict) or parsed.get("valid") is not True:
            raise RolloutError("OpenClaw rejected the merged configuration")
        if verified.returncode != 0:
            raise RolloutError("verify-install.py rejected the merged configuration")
    finally:
        leftover = Path(directory)
        if leftover.is_dir() and not leftover.is_symlink():
            for child in leftover.iterdir():
                if child.is_file() and not child.is_symlink():
                    child.unlink()
            leftover.rmdir()


# The phase 3 rules seeded before the coding-profile, allowlist, browser,
# loopback, and MiniMax catalog alignment. A file that still matches this
# object can be replaced after a timestamped backup.
PREVIOUS_PHASE3_POLICY = {
    "dataHandling": {
        "memory": {"denySessionTranscriptIndexing": True},
        "telemetry": {"denyContentCapture": True},
    },
    "execApprovals": {
        "agents": {
            "allowAutoAllowSkills": False,
            "allowSecurity": ["deny"],
            "allowlist": {"expected": []},
        },
        "defaults": {"allowSecurity": ["deny"]},
        "requireFile": True,
    },
    "gateway": {
        "exposure": {"allowNonLoopbackBind": False, "allowTailscaleFunnel": False},
        "nodes": {"denyCommands": ["system.run"]},
        "remote": {"allow": False},
    },
    "models": {
        "providers": {
            "allow": ["openai"],
            "deny": ["copilot", "deepseek", "grok", "minimax", "openrouter", "xai"],
        }
    },
    "secrets": {
        "allowInsecureProviders": False,
        "denySources": ["exec"],
        "requireManagedProviders": True,
    },
    "tools": {
        "denyTools": [
            "browser", "deploy", "exec", "grok", "group:fs", "group:runtime",
            "imessage-send", "merge", "paid-fallback", "resend", "send", "write",
        ],
        "elevated": {"allow": False},
        "exec": {"allowHosts": ["sandbox"], "allowSecurity": ["deny"], "requireAsk": ["always"]},
        "profiles": {"allow": ["minimal"]},
    },
}

# The phase 3 rules seeded by the coding-profile, allowlist, browser, loopback,
# and MiniMax catalog alignment. A file that still matches this object can be
# replaced after a timestamped backup.
ALIGNED_PHASE3_POLICY = {
    "dataHandling": {
        "memory": {"denySessionTranscriptIndexing": True},
        "telemetry": {"denyContentCapture": True},
    },
    "execApprovals": {
        "agents": {"allowAutoAllowSkills": False, "allowSecurity": ["allowlist", "deny"]},
        "defaults": {"allowSecurity": ["allowlist", "deny"]},
        "requireFile": True,
    },
    "gateway": {
        "exposure": {"allowNonLoopbackBind": False, "allowTailscaleFunnel": False},
        "nodes": {"denyCommands": ["system.run"]},
        "remote": {"allow": False},
    },
    "models": {
        "providers": {
            "allow": ["minimax", "openai"],
            "deny": ["copilot", "deepseek", "grok", "openrouter", "xai"],
        }
    },
    "network": {"privateNetwork": {"allow": False}},
    "secrets": {
        "allowInsecureProviders": False,
        "denySources": ["exec"],
        "requireManagedProviders": True,
    },
    "tools": {
        "denyTools": [
            "deploy", "grok", "imessage-send", "merge", "paid-fallback", "resend", "send", "write",
        ],
        "elevated": {"allow": False},
        "exec": {
            "allowHosts": ["sandbox"],
            "allowSecurity": ["allowlist", "deny"],
            "requireAsk": ["always"],
        },
        "profiles": {"allow": ["coding", "minimal"]},
    },
}


def bundled_policy():
    return json.loads(dump_config(policy_phase3.load_profile()["policy"]).decode("utf-8"))


def canonical_policy():
    """OpenClaw-native phase3-policy.jsonc written by rollout."""
    return json.loads(dump_config(policy_phase3.openclaw_policy()).decode("utf-8"))


def next_policy_backup(directory, now):
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(now))
    base = "phase3-policy.jsonc.bak-" + stamp
    candidate = directory / base
    suffix = 2
    while candidate.exists() or candidate.is_symlink():
        candidate = directory / (base + "-" + str(suffix))
        suffix += 1
        if suffix > 100:
            raise RolloutError("phase3-policy.jsonc backup name is unusable")
    return candidate


def policy_plan(directory, migrate=False, now=None):
    """Describe the policy file change. This function does not write."""
    now = time.time() if now is None else now
    target = directory / "phase3-policy.jsonc"
    if target.is_symlink() or path_forbidden(target):
        raise RolloutError("Refusing a symlink in the phase 3 policy")
    canonical = canonical_policy()
    if not target.exists():
        return {"action": "seed", "reason": "missing", "backup": None}
    existing = read_private(target, 65_536, "phase 3 policy")
    try:
        current = json.loads(existing.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise RolloutError("phase3-policy.jsonc is not the phase 3 contract") from error
    if current == canonical:
        return {"action": "present", "reason": "current", "backup": None}
    previous = (
        current == PREVIOUS_PHASE3_POLICY
        or current == ALIGNED_PHASE3_POLICY
        or current == bundled_policy()
    )
    if previous or migrate:
        reason = "previous-default" if previous else "migrate-policy"
        return {"action": "migrate", "reason": reason, "backup": next_policy_backup(directory, now).name}
    raise RolloutError(
        "phase3-policy.jsonc already exists and does not match the phase 3 rules. "
        "Pass --migrate-policy to save a timestamped backup and write the updated rules."
    )


def seed_policy(directory, migrate=False, now=None):
    """Write the current rules, or replace a known older file after a backup."""
    now = time.time() if now is None else now
    plan = policy_plan(directory, migrate=migrate, now=now)
    if plan["action"] == "present":
        return plan
    target = directory / "phase3-policy.jsonc"
    canonical = dump_config(policy_phase3.openclaw_policy())
    if plan["action"] == "migrate":
        existing = read_private(target, 65_536, "phase 3 policy")
        backup = directory / plan["backup"]
        if backup.exists() or backup.is_symlink():
            backup = next_policy_backup(directory, now)
            plan["backup"] = backup.name
        atomic_write(backup, existing, 0o600)
        atomic_write(target, canonical, 0o600)
        plan["action"] = "migrated"
        return plan
    atomic_write(target, canonical, 0o600)
    plan["action"] = "seeded"
    return plan


def seed_quota(directory, source_cmd):
    """Write a real reading, keep a fresh file, or continue degraded.

    A missing probe is not a paid route and does not invent ``remaining``.
    A present file that is stale or unsafe still fails closed. The probe must
    not be ``codex`` and must not reference ``~/.codex-jeff``.
    """
    target = directory / "quota-evidence.json"
    if source_cmd:
        try:
            quota_evidence.write_evidence(target, source_cmd)
        except quota_evidence.QuotaError as error:
            raise RolloutError(str(error)) from error
        return "written"
    if target.exists() or target.is_symlink():
        try:
            quota_evidence.fresh(target)
        except quota_evidence.QuotaError as error:
            raise RolloutError(
                "Quota evidence is older than 10 minutes or is not the approved route. "
                "Pass --quota-source-cmd with a subscription reading that does not call "
                "codex against ~/.codex-jeff."
            ) from error
        return "present"
    return "degraded"


def state_config(state):
    return assert_directory(state, "state root") / "openclaw.json"


def restart_gateway(state, allow_live, restart_cmd):
    if allow_live and is_live_root(state):
        try:
            subprocess.run(
                ["systemctl", "--user", "restart", SERVICE],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=45, check=True,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RolloutError("OpenClaw gateway restart failed") from error
        return "systemctl"
    if restart_cmd:
        tool = tool_path(restart_cmd, "restart command")
        if not os.access(tool, os.X_OK):
            raise RolloutError("Restart command is unusable")
        try:
            subprocess.run(
                [str(tool)], cwd=state, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=45, check=True,
            )
        except (OSError, subprocess.SubprocessError) as error:
            raise RolloutError("OpenClaw gateway restart failed") from error
        return "command"
    count = restart_count(state, False)
    atomic_write(state / "nrestarts", (str(count + 1) + "\n").encode("utf-8"), 0o600)
    return "simulated"


def health_payload(command):
    if not command:
        return {"ok": True, "ready": True, "mode": "structural"}
    tool = tool_path(command, "health command")
    if not os.access(tool, os.X_OK):
        raise RolloutError("Health command is unusable")
    try:
        result = subprocess.run(
            [str(tool)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, timeout=20, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RolloutError("Gateway health check failed") from error
    payload = {}
    if result.stdout.strip():
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as error:
            raise RolloutError("Gateway health check failed") from error
    if result.returncode != 0 or not isinstance(payload, dict) or payload.get("ok") is False or payload.get("ready") is False:
        raise RolloutError("Gateway health check failed")
    plugins = payload.get("plugins")
    if isinstance(plugins, list) and any(name not in plugins for name in PHASE_PLUGINS):
        raise RolloutError("Gateway health check did not load every phase plugin")
    return payload


# is-active text while the unit is up or still spawning. A notify unit stays
# "activating" until the process signals ready; a simple unit is "active"
# before /readyz answers.
READY_UNIT_STATES = frozenset({"active", "activating"})
DEAD_UNIT_STATES = frozenset({"failed", "inactive"})


def ready_budget(timeout):
    """Seconds to poll /readyz. An explicit timeout wins over the env override."""
    if timeout is None:
        raw = os.environ.get(READY_TIMEOUT_ENV, "").strip()
        if not raw:
            timeout = READY_WAIT_SECONDS
        else:
            try:
                timeout = float(raw)
            except ValueError as error:
                raise RolloutError("OpenClaw readiness wait is unusable") from error
    if isinstance(timeout, bool) or not isinstance(timeout, (int, float)):
        raise RolloutError("OpenClaw readiness wait is unusable")
    if not timeout > 0 or timeout == float("inf"):
        raise RolloutError("OpenClaw readiness wait is unusable")
    return float(timeout)


def gateway_unit_state(timeout):
    try:
        active = subprocess.run(
            ["systemctl", "--user", "is-active", SERVICE],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            timeout=timeout, check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RolloutError("OpenClaw gateway is not active") from error
    return active.stdout.strip()


def live_ready(config, *, timeout=None):
    """Wait until the restarted gateway answers /readyz.

    ``systemctl restart`` returns before the Node process binds port 18789.
    Poll while the unit is ``active`` or ``activating``. Stop immediately when
    it is ``failed`` or ``inactive``. The wait defaults to 120 seconds.
    ``timeout`` overrides ``ANDREA_ROLLOUT_READY_TIMEOUT``.
    """
    from install import probe_ready

    deadline = time.monotonic() + ready_budget(timeout)
    gateway = config.get("gateway") or {}
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RolloutError("OpenClaw readiness probe failed")
        state = gateway_unit_state(min(20, remaining))
        if state in DEAD_UNIT_STATES:
            raise RolloutError("OpenClaw readiness probe failed")
        if state not in READY_UNIT_STATES:
            raise RolloutError("OpenClaw gateway is not active")
        if probe_ready(gateway, timeout=min(2, remaining)) is True:
            return
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RolloutError("OpenClaw readiness probe failed")
        time.sleep(min(READY_POLL_SECONDS, remaining))


def quota_report(directory):
    target = directory / "quota-evidence.json"
    if not target.exists() and not target.is_symlink():
        return "degraded"
    try:
        return quota_evidence.status(target)
    except quota_evidence.QuotaError as error:
        raise RolloutError(str(error)) from error


def verify_applied(state, allow_live, health_cmd, agent_id):
    path = state_config(state)
    config = load_json(path, MAX_CONFIG, "OpenClaw config")
    assert_invariants(config, agent_id)
    phase0_preflight()
    quota = quota_report(phase_state_dir(state))
    speech = require_tts()
    if allow_live and is_live_root(state):
        live_ready(config)
    health_payload(health_cmd)
    return {"quota": quota, "tts": speech}


def summary(mode, *, ok, preflights=None, merge=None, writes=0, backup=None, extra=None):
    payload = {
        "ok": ok,
        "mode": mode,
        "writes": writes,
        "plugins": list(PHASE_PLUGINS),
        "authPreserved": True,
        "telegramPreserved": True,
        "modelPreserved": True,
        "paidFallbacks": False,
        "codexJeff": False,
        "hooks": list(HOOKS),
        "recallPlugins": ["active-memory"],
    }
    if preflights is not None:
        payload["preflights"] = {key: True for key in preflights}
    if merge is not None:
        payload.update(merge)
    if backup is not None:
        payload["backup"] = str(backup)
    if extra:
        payload.update(extra)
    return payload


def render(payload):
    lines = ["Andrea phases 0-5 rollout (" + payload.get("mode", "") + ")"]
    if payload.get("preflights"):
        lines.append("preflights: " + ", ".join(key + " ok" for key in sorted(payload["preflights"], key=int)))
    lines.append("hooks: " + ", ".join(payload.get("hooks") or []))
    if payload.get("agentId"):
        lines.append("active-memory agent: " + payload["agentId"])
    if payload.get("mcpEvents"):
        lines.append("mcp-events: " + payload["mcpEvents"])
    if payload.get("tts"):
        speech = payload["tts"]
        if speech.get("available"):
            lines.append("tts: " + speech.get("engine", "system"))
        else:
            lines.append("tts: missing local engine; install espeak-ng or an equivalent system voice")
    lines.append("auth preserved: " + ("yes" if payload.get("authPreserved") else "no"))
    lines.append("telegram preserved: " + ("yes" if payload.get("telegramPreserved") else "no"))
    lines.append("model routing preserved: " + ("yes" if payload.get("modelPreserved") else "no"))
    if payload.get("denyAdded") is not None:
        lines.append("deny added: " + (", ".join(payload["denyAdded"]) or "(none)"))
    if payload.get("denySkippedForMain") is not None:
        lines.append("deny left available for main: " + (", ".join(payload["denySkippedForMain"]) or "(none)"))
    if payload.get("changedPaths") is not None:
        lines.append("changed paths:")
        lines.extend("  " + item for item in payload["changedPaths"][:80])
    migration = payload.get("policyMigration")
    if isinstance(migration, dict):
        line = "policy: " + str(migration.get("action", ""))
        if migration.get("reason"):
            line += " (" + str(migration["reason"]) + ")"
        if migration.get("backup"):
            line += " backup " + str(migration["backup"])
        lines.append(line)
    if payload.get("quota"):
        lines.append("quota: " + str(payload["quota"]))
    if payload.get("bundle"):
        lines.append("phase 0 bundle: " + str(payload["bundle"]))
    if payload.get("schema") == "validated":
        lines.append("config validate: temp candidate")
    if payload.get("backup"):
        lines.append("backup: " + payload["backup"])
    if payload.get("error"):
        lines.append("error: " + payload["error"])
    lines.append("writes: " + str(payload.get("writes", 0)))
    lines.append("result: " + ("ok" if payload.get("ok") else "failed"))
    return "\n".join(lines)


def emit(payload):
    print(render(payload))
    print(json.dumps(payload, sort_keys=True))


def prepare(state, allow_live, callback_origin):
    del allow_live
    preflights = run_preflights()
    path = state_config(state)
    original = read_private(path, MAX_CONFIG, "OpenClaw config")
    live = json.loads(original.decode("utf-8"))
    if not isinstance(live, dict):
        raise RolloutError("OpenClaw config must be a JSON object")
    if text_mentions_codex(live):
        raise RolloutError("Refusing a config that names ~/.codex-jeff")
    merged, diff = merge_config(live, callback_origin, state)
    return preflights, original, dump_config(merged), diff, path


def rollback_script(backup, state, allow_live):
    command = [
        sys.executable, "-B", str(Path(__file__).resolve()),
        "--rollback", str(backup), "--state-root", str(state),
    ]
    if allow_live:
        command.append("--allow-live")
    return "#!/bin/sh\nset -eu\nexec " + " ".join(shlex.quote(part) for part in command) + "\n"


def create_backup(state, original, candidate, allow_live):
    root = assert_directory(state, "state root")
    parent = root / "backups"
    if parent.exists() or parent.is_symlink():
        parent = assert_directory(parent, "backup root")
    else:
        os.mkdir(parent, 0o700)
        os.chmod(parent, 0o700)
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup = parent / ("andrea-phases-0-5-" + stamp)
    suffix = 2
    while backup.exists() or backup.is_symlink():
        backup = parent / ("andrea-phases-0-5-" + stamp + "-" + str(suffix))
        suffix += 1
    os.mkdir(backup, 0o700)
    os.chmod(backup, 0o700)
    atomic_write(backup / "original-openclaw.json", original, 0o600)
    atomic_write(backup / "candidate-openclaw.json", candidate, 0o600)
    manifest = {
        "version": 1,
        "created": stamp,
        "stateRoot": str(root),
        "originalSha256": digest(original),
        "candidateSha256": digest(candidate),
        "allowLive": bool(allow_live and is_live_root(root)),
    }
    atomic_write(backup / "manifest.json", dump_config(manifest), 0o600)
    atomic_write(backup / "rollback.sh", rollback_script(backup, root, manifest["allowLive"]).encode("utf-8"), 0o700)
    return backup


def hold_lock(state):
    path = assert_directory(state, "state root") / ".andrea-phases-0-5.lock"
    if path.is_symlink():
        raise RolloutError("Refusing a symlink lock")
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    handle = os.open(path, flags, 0o600)
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        os.close(handle)
        raise RolloutError("Another phases rollout holds the lock") from error
    os.chmod(path, 0o600)
    return handle


def require_write_allowed(state, allow_live):
    if is_live_root(state) and not allow_live:
        raise RolloutError("Refusing to change the live OpenClaw directory without --allow-live")


def restore_original(state, backup):
    original = read_private(backup / "original-openclaw.json", MAX_CONFIG, "snapshot")
    manifest = load_json(backup / "manifest.json", 65_536, "snapshot manifest")
    if manifest.get("stateRoot") != str(assert_directory(state, "state root")):
        raise RolloutError("Backup was taken for a different state root")
    if manifest.get("originalSha256") != digest(original):
        raise RolloutError("Snapshot digest does not match")
    atomic_write(state_config(state), original, 0o600)
    return original


def resolve_backup(state, requested):
    root = assert_directory(state, "state root")
    backups = assert_directory(root / "backups", "backup root")
    candidate = Path(requested)
    if not candidate.is_absolute():
        candidate = backups / candidate
    current = walk_unlinked(candidate, "backup directory")
    if current.parent != backups or not current.name.startswith("andrea-phases-0-5-"):
        raise RolloutError("Backup directory is not an Andrea phases snapshot")
    info = current.lstat()
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode) or stat.S_IMODE(info.st_mode) & 0o077:
        raise RolloutError("Backup directory is unusable")
    return current


def dry_run(state, allow_live, callback_origin, openclaw="", verify_install="", migrate_policy=False):
    preflights, original, candidate, diff, path = prepare(state, allow_live, callback_origin)
    migration = policy_plan(phase_state_dir(state), migrate=migrate_policy)
    if bool(openclaw) != bool(verify_install):
        raise RolloutError("Dry-run validation needs both --openclaw and --verify-install")
    parsed = json.loads(candidate.decode("utf-8"))
    bundle = phase0_bundle_state(parsed)
    schema = "structural"
    if openclaw and verify_install:
        release = pinned_digest(parsed)
        if not release:
            raise RolloutError("Dry-run validation needs a pinned first-officer bundle digest")
        try:
            validate_candidate(candidate, path, openclaw, verify_install, release)
        finally:
            if read_private(path, MAX_CONFIG, "OpenClaw config") != original:
                raise RolloutError("Dry-run wrote the live OpenClaw config")
        schema = "validated"
    payload = summary(
        "dry-run", ok=True, preflights=preflights, merge=diff, writes=0,
        extra={"tts": tts_report(), "schema": schema, "bundle": bundle, "policyMigration": migration},
    )
    emit(payload)
    return 0


def apply_rollout(state, allow_live, callback_origin, openclaw, verify_install, health_cmd, restart_cmd, quota_cmd, migrate_policy=False):
    require_write_allowed(state, allow_live)
    lock = hold_lock(state)
    backup = None
    try:
        preflights, original, candidate, diff, path = prepare(state, allow_live, callback_origin)
        writing_live = bool(allow_live and is_live_root(state))
        bundle = assert_phase0_bundle(json.loads(candidate.decode("utf-8")), writing_live)
        release = pinned_digest(json.loads(candidate.decode("utf-8")))
        before = restart_count(state, allow_live)
        if candidate != original:
            validate_candidate(candidate, path, openclaw, verify_install, release)
            if read_private(path, MAX_CONFIG, "OpenClaw config") != original or restart_count(state, allow_live) != before:
                raise RolloutError("OpenClaw config drifted or the restart count changed before apply")
        speech = require_tts()
        directory = ensure_private_dir(phase_state_dir(state))
        seed_quota(directory, quota_cmd)
        policy = seed_policy(directory, migrate=migrate_policy)
        if candidate == original:
            verified = verify_applied(state, allow_live, health_cmd, diff["agentId"])
            emit(summary("apply", ok=True, preflights=preflights, merge=diff, writes=0,
                         extra={"unchanged": True, "quota": verified["quota"], "tts": speech,
                                "policy": policy, "policyMigration": policy, "bundle": bundle, "restart": "skipped"}))
            return 0
        backup = create_backup(state, original, candidate, allow_live)
        atomic_write(path, candidate, 0o600)
        try:
            how = restart_gateway(state, allow_live, restart_cmd)
            require_restart(before, restart_count(state, allow_live))
            verified = verify_applied(state, allow_live, health_cmd, diff["agentId"])
            if read_private(path, MAX_CONFIG, "OpenClaw config") != candidate:
                raise RolloutError("OpenClaw config changed during verification")
        except RolloutError as error:
            restore_original(state, backup)
            restart_gateway(state, allow_live, restart_cmd)
            if read_private(path, MAX_CONFIG, "OpenClaw config") != original:
                raise RolloutError("Automatic rollback did not restore the snapshot") from error
            emit(summary("apply", ok=False, preflights=preflights, writes=0, backup=backup,
                         extra={"rolledBack": True, "error": str(error)}))
            return 1
        emit(summary("apply", ok=True, preflights=preflights, merge=diff, writes=1, backup=backup,
                     extra={"quota": verified["quota"], "tts": speech, "policy": policy,
                            "policyMigration": policy, "bundle": bundle, "restart": how}))
        return 0
    finally:
        os.close(lock)


def verify_only(state, allow_live, health_cmd):
    config = load_json(state_config(state), MAX_CONFIG, "OpenClaw config")
    agent_id = resolve_agent_id(config)
    verified = verify_applied(state, allow_live, health_cmd, agent_id)
    emit(summary("verify", ok=True, writes=0, extra={"quota": verified["quota"], "tts": verified["tts"],
                                                      "agentId": agent_id}))
    return 0


def rollback(state, backup, allow_live, health_cmd, restart_cmd):
    require_write_allowed(state, allow_live)
    target = resolve_backup(state, backup)
    lock = hold_lock(state)
    try:
        original = restore_original(state, target)
        how = restart_gateway(state, allow_live, restart_cmd)
        if allow_live and is_live_root(state):
            live_ready(load_json(state_config(state), MAX_CONFIG, "OpenClaw config"))
        health_payload(health_cmd)
        if read_private(state_config(state), MAX_CONFIG, "OpenClaw config") != original:
            raise RolloutError("Restored config does not match the snapshot")
        emit(summary("rollback", ok=True, writes=1, backup=target, extra={"restart": how, "tts": tts_report()}))
        return 0
    finally:
        os.close(lock)


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--verify", action="store_true")
    parser.add_argument("--rollback", type=Path)
    parser.add_argument("--state-root", type=Path)
    parser.add_argument("--allow-live", action="store_true")
    parser.add_argument("--health-cmd", type=Path)
    parser.add_argument("--restart-cmd", type=Path)
    parser.add_argument("--openclaw", type=Path)
    parser.add_argument("--verify-install", type=Path)
    parser.add_argument("--callback-origin")
    parser.add_argument("--quota-source-cmd", type=Path)
    parser.add_argument("--migrate-policy", action="store_true")
    args = parser.parse_args(argv)
    selected = sum(bool(item) for item in (args.dry_run, args.apply, args.verify, args.rollback))
    if selected > 1:
        raise RolloutError("Choose one of --dry-run, --apply, --verify, or --rollback")
    if selected == 0:
        args.dry_run = True
    return args


def main(argv=None):
    os.umask(0o077)
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
    except RolloutError as error:
        emit(summary("dry-run", ok=False, writes=0, extra={"error": str(error)}))
        return 2
    # The mode an operator asked for, so a failure before any work starts
    # (a bad --state-root, a missing tool) is reported under that mode
    # instead of always as "dry-run".
    mode = "apply" if args.apply else "verify" if args.verify else "rollback" if args.rollback else "dry-run"
    try:
        state = assert_directory(args.state_root or (Path.home() / ".openclaw"), "state root")
        openclaw = str(args.openclaw) if args.openclaw else os.environ.get("ANDREA_ROLLOUT_OPENCLAW", "")
        verifier = str(args.verify_install) if args.verify_install else os.environ.get("ANDREA_ROLLOUT_VERIFY_INSTALL", "")
        health = str(args.health_cmd) if args.health_cmd else ""
        restart = str(args.restart_cmd) if args.restart_cmd else ""
        quota_cmd = str(args.quota_source_cmd) if args.quota_source_cmd else ""
        if args.apply:
            return apply_rollout(
                state, args.allow_live, args.callback_origin, openclaw, verifier,
                health, restart, quota_cmd, args.migrate_policy,
            )
        if args.verify:
            return verify_only(state, args.allow_live, health)
        if args.rollback:
            return rollback(state, args.rollback, args.allow_live, health, restart)
        return dry_run(state, args.allow_live, args.callback_origin, openclaw, verifier, args.migrate_policy)
    except RolloutError as error:
        emit(summary(mode, ok=False, writes=0, extra={"error": str(error)}))
        return 2


if __name__ == "__main__":
    sys.exit(main())
