#!/usr/bin/env python3
"""Phase 1 read-only MCP preflight.

Validates the declarative profile and can write an OpenClaw overlay into an
explicit directory. It does not start OpenClaw, uvx, or a gateway, and it does
not read or write host SSH, OpenClaw, or state files.
"""

import argparse
import copy
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import sys
from urllib.parse import urlsplit


PROFILE = Path(__file__).resolve().parent / "mcp" / "phase1-readonly.profile.json"
REPO = Path(__file__).resolve().parents[1]
RELAY_URL = "https://mcp.openclaw.ai"
SERVER = "time"
READ_ONLY = ("convert_time", "get_current_time", "get_time_ago")
SERVER_ARGS = ("mcp-server-time", "--local-timezone=America/Chicago")
EXCLUDED = (
    "add_issue_comment", "create_branch", "create_issue", "create_or_update_file",
    "create_pull_request", "edit", "fetch", "fork_repository", "git_add", "git_checkout",
    "git_commit", "git_create_branch", "git_merge", "git_reset", "merge_pull_request",
    "prompts_get", "prompts_list", "push_files", "resources_list", "resources_read",
    "send", "write",
)
DENIED = (
    "*__create_*", "*__delete_*", "*__fetch", "*__git_*", "*__merge_*", "*__push_*",
    "*__send", "*__update_*", "*__write*", "apply_patch", "browser", "canvas", "computer",
    "conversations_send", "cron", "deploy", "edit", "exec", "gateway", "grok",
    "imessage-send", "merge", "message", "nodes", "paid-fallback", "process", "read",
    "resend", "send", "sessions_send", "sessions_spawn", "subagents", "write",
)
BLOCKED_TOKENS = frozenset({
    "add", "browser", "canvas", "checkout", "commit", "computer", "create", "cron",
    "delete", "deploy", "edit", "exec", "fetch", "filesystem", "gateway", "grok",
    "memory", "merge", "message", "nodes", "process", "push", "read", "resend",
    "reset", "send", "spawn", "subagents", "update", "write",
})
BLOCKED_PREFIXES = (
    "create_", "create-", "delete_", "edit", "fetch", "git_", "git-", "merge_",
    "push_", "send", "update_", "write",
)
HOOKS = ("allowConversationAccess", "allowPromptInjection")
PLUGINS = ("mcp-events", "mcp-relay")
TOP_KEYS = (
    "apply", "baseline", "guards", "liveGateway", "mcp", "phase", "plugins", "tools", "version",
)
PROFILE_BYTES = 65536
SECRET = re.compile(r"sk-|ghp_|github_pat_|bearer\s|apiKey|secret|token|password|BEGIN PRIVATE", re.I)
TOOL_NAME = re.compile(r"^[A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*(?:__[A-Za-z0-9-]+(?:_[A-Za-z0-9-]+)*)?$")


class PreflightError(ValueError):
    """The profile or the output path is not safe to use."""


def lexical_path(path):
    return Path(os.path.normpath(Path(path).absolute()))


def home_directories():
    homes = {lexical_path(Path.home())}
    try:
        homes.add(lexical_path(pwd.getpwuid(os.getuid()).pw_dir))
    except KeyError:
        pass
    return homes


def under_directory(path, root):
    candidate = lexical_path(path)
    base = lexical_path(root)
    return candidate == base or base in candidate.parents


def under_home(path):
    return any(under_directory(path, home) for home in home_directories())


def under_repo(path):
    return under_directory(path, REPO)


def under_sensitive(path):
    candidate = lexical_path(path)
    for home in home_directories():
        for name in (".ssh", ".openclaw", ".local"):
            root = home / name
            if candidate == root or root in candidate.parents:
                return True
    return False


def profile_read_allowed(path):
    """The committed profile may live under a home checkout. Other home paths may not."""
    if under_sensitive(path):
        return False
    if under_repo(path):
        return True
    return not under_home(path)


def glob_match(pattern, value):
    if not isinstance(pattern, str) or not isinstance(value, str):
        return False
    expression = "^" + re.escape(pattern).replace(r"\*", ".*") + "$"
    return re.fullmatch(expression, value, re.IGNORECASE) is not None


def denied(patterns, value):
    return any(glob_match(pattern, value) for pattern in patterns)


def blocked_shape(bare):
    lower = bare.lower()
    if any(lower.startswith(prefix) for prefix in BLOCKED_PREFIXES):
        return True
    return any(token in BLOCKED_TOKENS for token in re.split(r"[_-]", lower))


def same_list(actual, expected):
    return isinstance(actual, list) and len(actual) == len(expected) and all(
        left == right for left, right in zip(actual, expected)
    )


def authorize_tool(name, profile):
    if not isinstance(profile, dict):
        return {"ok": False, "reason": "That MCP tool is denied. The Phase 1 allowlist did not include it."}
    parts = name.split("__") if isinstance(name, str) else []
    if (not isinstance(name, str) or not name or len(name) > 80 or not TOOL_NAME.fullmatch(name)
            or len(parts) > 2 or any(not part for part in parts)):
        return {"ok": False, "reason": "That MCP tool is denied. The Phase 1 allowlist did not include it."}
    mcp = profile.get("mcp") if isinstance(profile.get("mcp"), dict) else {}
    servers = mcp.get("servers") if isinstance(mcp.get("servers"), dict) else {}
    time = servers.get(SERVER) if isinstance(servers.get(SERVER), dict) else {}
    tool_filter = time.get("toolFilter") if isinstance(time.get("toolFilter"), dict) else {}
    include = tool_filter.get("include") if isinstance(tool_filter.get("include"), list) else []
    tools = profile.get("tools") if isinstance(profile.get("tools"), dict) else {}
    patterns = tools.get("deny") if isinstance(tools.get("deny"), list) else []
    server, bare = parts if len(parts) == 2 else (SERVER, name)
    folded = bare.lower()
    if (server.lower() != SERVER or denied(patterns, name) or denied(patterns, folded) or blocked_shape(folded)):
        return {"ok": False, "reason": "That MCP tool is denied. Drafting or a read does not authorize a write or a send."}
    if not any(isinstance(tool, str) and tool.lower() == folded for tool in include):
        return {"ok": False, "reason": "That MCP tool is denied. The Phase 1 allowlist did not include it."}
    return {"ok": True, "server": SERVER, "tool": folded}


def audit_profile(profile):
    errors = []

    def fail(reason):
        errors.append(reason)

    if not isinstance(profile, dict):
        return {"ok": False, "errors": ["Phase 1 profile is unreadable."]}
    if (tuple(sorted(profile)) != TOP_KEYS or profile.get("version") != 1 or profile.get("phase") != 1
            or profile.get("baseline") != "2026.11.5" or profile.get("apply") != "overlay-only"
            or profile.get("liveGateway") != "do-not-restart"):
        fail("Phase 1 profile shape is not the read-only contract.")
    plugins = profile.get("plugins")
    entries = plugins.get("entries") if isinstance(plugins, dict) else None
    if (not isinstance(plugins, dict) or tuple(plugins) != ("entries",) or not isinstance(entries, dict)
            or tuple(sorted(entries)) != PLUGINS):
        fail("Phase 1 enables only mcp-relay and mcp-events.")
    for name in PLUGINS:
        entry = entries.get(name) if isinstance(entries, dict) else None
        hooks = entry.get("hooks") if isinstance(entry, dict) else None
        if (not isinstance(entry, dict) or entry.get("enabled") is not True or not isinstance(hooks, dict)
                or tuple(sorted(hooks)) != HOOKS or any(hooks.get(hook) is not False for hook in HOOKS)):
            fail("Phase 1 plugin " + name + " must stay enabled with conversation and prompt-injection hooks off.")
    relay = entries.get("mcp-relay") if isinstance(entries, dict) else None
    config = relay.get("config") if isinstance(relay, dict) else None
    if not isinstance(config, dict) or tuple(config) != ("relayUrl",) or config.get("relayUrl") != RELAY_URL:
        fail("mcp-relay must use the bundled relay origin with no credentials or path.")
    events = entries.get("mcp-events") if isinstance(entries, dict) else None
    if isinstance(events, dict) and "config" in events:
        fail("mcp-events has no callback origin in Phase 1, so it cannot receive chat text.")
    mcp = profile.get("mcp")
    servers = mcp.get("servers") if isinstance(mcp, dict) else None
    time = servers.get(SERVER) if isinstance(servers, dict) else None
    if (not isinstance(mcp, dict) or tuple(mcp) != ("servers",) or not isinstance(servers, dict)
            or tuple(servers) != (SERVER,) or not isinstance(time, dict)):
        fail("Phase 1 configures one bundled read-only server.")
    if (not isinstance(time, dict) or time.get("enabled") is not True or time.get("command") != "uvx"
            or not same_list(time.get("args"), list(SERVER_ARGS))
            or tuple(sorted(time)) != ("args", "command", "enabled", "toolFilter")
            or any(key in time for key in ("url", "env", "headers", "cwd"))):
        fail("The time server must be the stdio reference command with no credentials and no extra arguments.")
    tool_filter = time.get("toolFilter") if isinstance(time, dict) else None
    if (not isinstance(tool_filter, dict) or tuple(sorted(tool_filter)) != ("exclude", "include")
            or not same_list(tool_filter.get("include"), list(READ_ONLY))
            or not same_list(tool_filter.get("exclude"), list(EXCLUDED))):
        fail("The read-only include list must be the time server tools, and write tools stay excluded.")
    tools = profile.get("tools")
    if not isinstance(tools, dict) or tuple(tools) != ("deny",) or not same_list(tools.get("deny"), list(DENIED)):
        fail("tools.deny must keep write, send, and paid-fallback tools closed.")
    guards = profile.get("guards")
    if (not isinstance(guards, dict) or tuple(sorted(guards)) != ("continuity", "paidFallback", "quotaEvidence")
            or guards.get("quotaEvidence") != "before-model" or guards.get("paidFallback") is not False
            or guards.get("continuity") != "phase-0"):
        fail("Quota evidence stays in front of model calls, and paid fallback stays off.")
    if SECRET.search(json.dumps(profile)):
        fail("Phase 1 profile must not carry a credential.")
    deny_patterns = tools.get("deny") if isinstance(tools, dict) and isinstance(tools.get("deny"), list) else []
    if isinstance(time, dict):
        for tool in READ_ONLY:
            if not authorize_tool(tool, profile)["ok"] or not authorize_tool(SERVER + "__" + tool, profile)["ok"]:
                fail("An included read tool was denied. The allowlist is inconsistent.")
            if denied(deny_patterns, tool) or denied(deny_patterns, SERVER + "__" + tool):
                fail("A deny pattern covers an included read tool.")
    return {"ok": not errors, "errors": errors}


def default_profile_path():
    return PROFILE


def assert_unlinked(candidate):
    current = Path(candidate.anchor)
    for part in Path(candidate).absolute().parts[1:]:
        current = current / part
        if current.is_symlink():
            raise PreflightError("Refusing a symlink in the profile path")
        if not current.exists():
            raise PreflightError("Phase 1 profile is unreadable")
    if not current.is_file():
        raise PreflightError("Phase 1 profile is unreadable")
    return current


def open_profile(path):
    candidate = lexical_path(path)
    if not profile_read_allowed(candidate):
        raise PreflightError("Refusing a profile path under a home directory")
    candidate = assert_unlinked(candidate)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(candidate, flags)
    except OSError as error:
        raise PreflightError("Phase 1 profile is unreadable") from error
    try:
        info = os.fstat(handle)
        if not os.path.stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > PROFILE_BYTES:
            raise PreflightError("Phase 1 profile is unreadable")
        with os.fdopen(handle, "r", encoding="utf-8") as stream:
            handle = None
            text = stream.read()
    finally:
        if handle is not None:
            os.close(handle)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise PreflightError("Phase 1 profile is unreadable") from error
    return parsed


def load_profile(path=None):
    parsed = open_profile(PROFILE if path is None else path)
    audit = audit_profile(parsed)
    if not audit["ok"]:
        raise PreflightError(audit["errors"][0])
    return parsed


def public_https_origin(value):
    """Accept one operator-supplied public https origin. Never invent one."""
    if not isinstance(value, str) or not value or value != value.strip():
        raise PreflightError("callback origin must be one public https URL")
    parsed = urlsplit(value)
    host = (parsed.hostname or "").lower().rstrip(".")
    if (parsed.scheme != "https" or parsed.username or parsed.password or parsed.query
            or parsed.fragment or parsed.path not in ("", "/") or "." not in host):
        raise PreflightError("callback origin must be one public https URL")
    rejected = host in {"localhost", "example.invalid"} or host.endswith(".local") or host.endswith(".localhost")
    if rejected or any(label in {"placeholder", "changeme"} for label in host.split(".")):
        raise PreflightError("callback origin must be one public https URL")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        port = "" if parsed.port in (None, 443) else ":" + str(parsed.port)
        return "https://" + host + port
    raise PreflightError("callback origin must be one public https URL")


def openclaw_overlay(profile, callback_origin=None):
    audit = audit_profile(profile)
    if not audit["ok"]:
        raise PreflightError(audit["errors"][0])
    plugins = copy.deepcopy(profile["plugins"])
    entries = plugins.get("entries")
    if not isinstance(entries, dict):
        raise PreflightError("Phase 1 plugins are unreadable")
    if callback_origin:
        if "mcp-events" not in entries:
            raise PreflightError("mcp-events is not in the Phase 1 profile")
        events = copy.deepcopy(entries["mcp-events"])
        events["config"] = {"callbackOrigin": public_https_origin(callback_origin)}
        entries["mcp-events"] = events
    else:
        # OpenClaw 2026.11.5 rejects mcp-events without a public callbackOrigin.
        entries.pop("mcp-events", None)
    return {
        "plugins": plugins,
        "mcp": copy.deepcopy(profile["mcp"]),
        "tools": copy.deepcopy(profile["tools"]),
    }


def real_directory(root):
    given = Path(root)
    if not given.is_absolute():
        raise PreflightError("Overlay root must be absolute")
    candidate = lexical_path(given)
    if under_home(candidate) or under_repo(candidate) or under_sensitive(candidate):
        raise PreflightError("Refusing to write under a home directory or the repository")
    current = Path(candidate.anchor)
    for part in candidate.parts[1:]:
        current = current / part
        if current.is_symlink():
            raise PreflightError("Refusing a symlink in the overlay path")
        if not current.exists():
            raise PreflightError("Overlay root must exist")
    if not current.is_dir():
        raise PreflightError("Overlay root must be a directory")
    resolved = current.resolve()
    if under_home(resolved) or under_repo(resolved) or under_sensitive(resolved):
        raise PreflightError("Refusing to write under a home directory or the repository")
    return current


def write_overlay(profile, root, output_name, callback_origin=None):
    if (not isinstance(output_name, str) or output_name != Path(output_name).name
            or PurePosixPath(output_name).name != output_name or output_name in {"", ".", ".."}
            or output_name == "openclaw.json" or output_name.startswith(".")):
        raise PreflightError("Overlay output must be a single file name")
    directory = real_directory(root)
    target = directory / output_name
    if target.exists() or target.is_symlink():
        raise PreflightError("Overlay output already exists")
    body = (json.dumps(openclaw_overlay(profile, callback_origin), indent=2) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    handle = os.open(target, flags, 0o600)
    try:
        os.write(handle, body)
        os.fsync(handle)
    except Exception:
        os.close(handle)
        target.unlink(missing_ok=True)
        raise
    os.close(handle)
    os.chmod(target, 0o600)
    return target


def report(profile):
    return {
        "ok": True,
        "phase": 1,
        "baseline": profile["baseline"],
        "plugins": list(PLUGINS),
        "server": SERVER,
        "include": list(READ_ONLY),
        "writes": 0,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Validate the Phase 1 read-only MCP profile.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    check = subcommands.add_parser("check")
    check.add_argument("--profile", type=Path)
    overlay = subcommands.add_parser("overlay")
    overlay.add_argument("--root", type=Path, required=True)
    overlay.add_argument("--output", default="phase1-mcp-overlay.json")
    overlay.add_argument("--profile", type=Path)
    overlay.add_argument("--callback-origin",
                         help="Public https origin required before mcp-events is written into the overlay")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        profile = load_profile(args.profile)
        if args.command == "check":
            print(json.dumps(report(profile)))
            return 0
        origin = getattr(args, "callback_origin", None)
        target = write_overlay(profile, args.root, args.output, origin)
        print(json.dumps({"ok": True, "output": target.name, "writes": 1}))
        return 0
    except PreflightError as error:
        print(json.dumps({"ok": False, "error": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
