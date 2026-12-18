#!/usr/bin/env python3
"""Phase 2 owner-memory preflight.

Validates the declarative profile for the bundled active-memory and memory-wiki
plugins and can write an OpenClaw overlay into an explicit directory. It does
not start OpenClaw or a gateway, and it does not read or write host SSH,
OpenClaw, Grok memory, or state files.
"""

import argparse
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import stat
import sys
import tempfile


PROFILE = Path(__file__).resolve().parent / "memory" / "phase2-memory.profile.json"
REPO = Path(__file__).resolve().parents[1]
DECLARED_VAULT = "~/.local/state/openclaw-firstofficer/memory-wiki"
ISOLATED_NAME = "fo-phase2-memory-isolated"
AGENT = "andrea"
READS = ("memory_get", "memory_search", "wiki_get", "wiki_lint", "wiki_search", "wiki_status")
RECALL_TOOLS = ("memory_search", "memory_get")
PLUGINS = ("active-memory", "memory-wiki")
HOOKS = ("allowConversationAccess", "allowPromptInjection")
DENIED = (
    "*__create_*", "*__delete_*", "*__fetch", "*__git_*", "*__merge_*", "*__push_*",
    "*__send", "*__update_*", "*__write*", "apply_patch", "browser", "canvas", "computer",
    "conversations_send", "cron", "deploy", "edit", "exec", "gateway", "grok",
    "imessage-send", "merge", "message", "nodes", "paid-fallback", "process", "read",
    "resend", "send", "sessions_send", "sessions_spawn", "subagents", "wiki_apply", "write",
)
BLOCKED_TOKENS = frozenset({
    "add", "apply", "browser", "canvas", "checkout", "commit", "computer", "create", "cron",
    "delete", "deploy", "edit", "exec", "fetch", "filesystem", "gateway", "grok", "merge",
    "message", "nodes", "process", "push", "read", "resend", "reset", "send", "spawn",
    "subagents", "update", "write",
})
BLOCKED_PREFIXES = (
    "apply_", "create_", "create-", "delete_", "deploy", "edit", "exec", "fetch", "git_",
    "git-", "grok", "merge_", "push_", "resend", "send", "update_", "write",
)
TOP_KEYS = (
    "apply", "baseline", "guards", "isolation", "liveGateway", "owner", "phase", "plugins",
    "tools", "version",
)
ACTIVE_KEYS = (
    "agents", "allowedChatTypes", "enabled", "logging", "maxSummaryChars", "mode", "model",
    "modelFallbackPolicy", "persistTranscripts", "promptStyle", "queryMode", "thinking",
    "timeoutMs", "toolsAllow",
)
WIKI_KEYS = (
    "bridge", "context", "ingest", "obsidian", "render", "search", "unsafeLocal", "vault",
    "vaultMode",
)
PROFILE_BYTES = 65536
OWNER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
SECRET = re.compile(
    r"sk-|ghp_|github_pat_|bearer\s|apiKey|secret|token|password|BEGIN PRIVATE|sqlite|lancedb|:memory:|database",
    re.I,
)
OTHER_ACCOUNT = "That fact belongs to another account. Grok’s private memory was not read."
DENY_ACTION = "That memory tool is denied. Reading a fact does not authorize a send, a write, or a spend."
DENY_LIST = "That memory tool is denied. The Phase 2 allowlist did not include it."


class PreflightError(ValueError):
    """The profile or the output path is not safe to use."""


def lexical_path(path):
    return Path(os.path.normpath(str(Path(path).absolute())))


def expand_user(path):
    text = str(path)
    if text == "~" or text.startswith("~/"):
        return Path(text).expanduser()
    return Path(text)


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
    candidate = lexical_path(expand_user(path))
    for home in home_directories():
        for name in (".ssh", ".openclaw", ".local"):
            root = home / name
            if candidate == root or root in candidate.parents:
                return True
    return False


def overlaps_grok(path):
    text = str(path).replace("\\", "/")
    folded = text.lower()
    if "memory.md" in folded or "/workspace/memory" in folded or folded.endswith("/workspace/memory"):
        return True
    for variant in (Path(text), expand_user(text)):
        parts = {part.lower() for part in variant.parts}
        if ".openclaw" in parts or ".ssh" in parts:
            return True
    expanded = lexical_path(expand_user(text)) if text.startswith("~") else lexical_path(text) if Path(text).is_absolute() else None
    if expanded is None:
        return False
    for home in home_directories():
        for name in (".openclaw", ".ssh"):
            root = home / name
            if expanded == root or root in expanded.parents:
                return True
    return False


def profile_read_allowed(path):
    """The committed profile may live under a home checkout. Other home paths may not."""
    if under_sensitive(path) or overlaps_grok(path):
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


def keys(value):
    return tuple(sorted(value)) if isinstance(value, dict) else None


def authorize_tool(name, profile):
    if not isinstance(profile, dict):
        return {"ok": False, "reason": DENY_LIST}
    if not isinstance(name, str) or not TOOL_NAME.fullmatch(name) or "/" in name or ".." in name:
        return {"ok": False, "reason": DENY_LIST}
    tools = profile.get("tools") if isinstance(profile.get("tools"), dict) else {}
    patterns = tools.get("deny") if isinstance(tools.get("deny"), list) else []
    folded = name.lower()
    if denied(patterns, name) or denied(patterns, folded) or blocked_shape(folded):
        return {"ok": False, "reason": DENY_ACTION}
    if folded not in READS:
        return {"ok": False, "reason": DENY_LIST}
    return {"ok": True, "tool": folded}


def scope_record(value):
    if keys(value) != ("account", "agent", "owner", "scope"):
        return False
    if value.get("scope") != "private-telegram" or value.get("agent") != AGENT:
        return False
    return OWNER_ID.fullmatch(str(value.get("owner"))) is not None and OWNER_ID.fullmatch(str(value.get("account"))) is not None


def authorize_owner(actor, record):
    if not scope_record(actor) or not scope_record(record):
        return {"ok": False, "reason": OTHER_ACCOUNT}
    if actor["owner"] != record["owner"] or actor["account"] != record["account"]:
        return {"ok": False, "reason": OTHER_ACCOUNT}
    return {"ok": True, "owner": actor["owner"], "account": actor["account"]}


def vault_path_allowed(value, env=None):
    env = os.environ if env is None else env
    if not isinstance(value, str) or not value or "\0" in value or ".." in PurePosixPath(value).parts:
        return False
    if overlaps_grok(value) or (under_sensitive(value) and not value.startswith(DECLARED_VAULT)):
        return False
    if env.get("NODE_TEST_CONTEXT"):
        try:
            root = memory_vault_path(env)
        except PreflightError:
            return False
        return under_directory(value, root) and not overlaps_grok(value)
    if overlaps_grok(value):
        return False
    text = value.replace("\\", "/")
    return text == DECLARED_VAULT or text.startswith(DECLARED_VAULT + "/")


def audit_profile(profile):
    errors = []

    def fail(reason):
        errors.append(reason)

    if not isinstance(profile, dict):
        return {"ok": False, "errors": ["Phase 2 profile is unreadable."]}
    if (keys(profile) != TOP_KEYS or profile.get("version") != 1 or profile.get("phase") != 2
            or profile.get("baseline") != "2026.11.5" or profile.get("apply") != "overlay-only"
            or profile.get("liveGateway") != "do-not-restart"):
        fail("Phase 2 profile shape is not the memory contract.")
    owner = profile.get("owner")
    if (keys(owner) != ("agentId", "crossAccountRead", "scope") or owner.get("scope") != "private-telegram"
            or owner.get("agentId") != AGENT or owner.get("crossAccountRead") is not False):
        fail("Owner scope must stay on the private Telegram agent, with no cross-account read.")
    isolation = profile.get("isolation")
    permissions = isolation.get("permissions") if isinstance(isolation, dict) else None
    if (keys(isolation) != ("bridge", "grokMemory", "permissions", "unsafeLocal", "vaultMode", "vaultScope")
            or isolation.get("grokMemory") != "unreachable" or isolation.get("vaultMode") != "isolated"
            or isolation.get("vaultScope") != "agent" or isolation.get("bridge") is not False
            or isolation.get("unsafeLocal") is not False or keys(permissions) != ("directory", "file")
            or permissions.get("directory") != "0700" or permissions.get("file") != "0600"):
        fail("Memory isolation must stay unreachable from Grok and private to the owner.")
    plugins = profile.get("plugins")
    entries = plugins.get("entries") if isinstance(plugins, dict) else None
    if (keys(plugins) != ("entries",) or not isinstance(entries, dict) or keys(entries) != PLUGINS):
        fail("Phase 2 enables only active-memory and memory-wiki.")
    for name in PLUGINS:
        entry = entries.get(name) if isinstance(entries, dict) else None
        hooks = entry.get("hooks") if isinstance(entry, dict) else None
        recall = name == "active-memory"
        if (keys(entry) != ("config", "enabled", "hooks") or entry.get("enabled") is not True
                or keys(hooks) != HOOKS or any(hooks.get(hook) is not recall for hook in HOOKS)):
            fail("active-memory keeps the pre-reply recall hook, and memory-wiki keeps conversation and prompt-injection hooks off.")
    active = entries.get("active-memory") if isinstance(entries, dict) else None
    config = active.get("config") if isinstance(active, dict) else None
    if (keys(config) != ACTIVE_KEYS or config.get("enabled") is not True or config.get("mode") != "escalate"
            or not same_list(config.get("agents"), [AGENT]) or not same_list(config.get("allowedChatTypes"), ["direct"])
            or config.get("logging") is not False or config.get("maxSummaryChars") != 220
            or config.get("model") != "openai/gpt-6-astra" or config.get("modelFallbackPolicy") != "resolved-only"
            or "modelFallback" in config or config.get("persistTranscripts") is not False
            or config.get("promptStyle") != "balanced" or config.get("queryMode") != "recent"
            or config.get("thinking") != "off" or config.get("timeoutMs") != 15000
            or not same_list(config.get("toolsAllow"), list(RECALL_TOOLS))):
        fail("active-memory must recall only the andrea agent on direct chats, with no fallback model and no transcript store.")
    wiki = entries.get("memory-wiki") if isinstance(entries, dict) else None
    wiki_config = wiki.get("config") if isinstance(wiki, dict) else None
    vault = wiki_config.get("vault") if isinstance(wiki_config, dict) else None
    obsidian = wiki_config.get("obsidian") if isinstance(wiki_config, dict) else None
    bridge = wiki_config.get("bridge") if isinstance(wiki_config, dict) else None
    unsafe = wiki_config.get("unsafeLocal") if isinstance(wiki_config, dict) else None
    ingest = wiki_config.get("ingest") if isinstance(wiki_config, dict) else None
    search = wiki_config.get("search") if isinstance(wiki_config, dict) else None
    context = wiki_config.get("context") if isinstance(wiki_config, dict) else None
    render = wiki_config.get("render") if isinstance(wiki_config, dict) else None
    bridge_flags = ("enabled", "followMemoryEvents", "indexDailyNotes", "indexDreamReports", "indexMemoryRoot", "readMemoryArtifacts")
    if (keys(wiki_config) != WIKI_KEYS or wiki_config.get("vaultMode") != "isolated"
            or keys(vault) != ("path", "renderMode", "scope") or vault.get("scope") != "agent"
            or vault.get("path") != DECLARED_VAULT or vault.get("renderMode") != "native"
            or overlaps_grok(vault.get("path")) or under_directory(expand_user(DECLARED_VAULT), Path.home() / ".openclaw")):
        fail("memory-wiki must use an isolated per-agent vault outside Grok’s private memory.")
    if (keys(obsidian) != ("enabled", "openAfterWrites", "useOfficialCli", "vaultName")
            or obsidian.get("enabled") is not False or obsidian.get("useOfficialCli") is not False
            or obsidian.get("openAfterWrites") is not False or obsidian.get("vaultName") != "Andrea First Officer"
            or keys(bridge) != bridge_flags or any(bridge.get(flag) is not False for flag in bridge_flags)
            or keys(unsafe) != ("allowPrivateMemoryCoreAccess", "paths")
            or unsafe.get("allowPrivateMemoryCoreAccess") is not False or unsafe.get("paths") != []
            or keys(ingest) != ("allowUrlIngest", "autoCompile", "maxConcurrentJobs")
            or ingest.get("allowUrlIngest") is not False or ingest.get("autoCompile") is not True
            or ingest.get("maxConcurrentJobs") != 1 or keys(search) != ("backend", "corpus")
            or search.get("backend") != "local" or search.get("corpus") != "wiki"
            or keys(context) != ("includeCompiledDigestPrompt",)
            or context.get("includeCompiledDigestPrompt") is not False
            or keys(render) != ("createBacklinks", "createDashboards", "preserveHumanBlocks")
            or render.get("preserveHumanBlocks") is not True or render.get("createBacklinks") is not True
            or render.get("createDashboards") is not False):
        fail("The wiki must not import memory artifacts, private paths, or remote pages.")
    tools = profile.get("tools")
    if keys(tools) != ("deny",) or not same_list(tools.get("deny"), list(DENIED)):
        fail("tools.deny must keep send, spend, and paid-fallback tools closed.")
    guards = profile.get("guards")
    if (keys(guards) != ("continuity", "paidFallback", "policy", "quotaEvidence")
            or guards.get("quotaEvidence") != "before-model" or guards.get("paidFallback") is not False
            or guards.get("continuity") != "phase-0" or guards.get("policy") != "phase-1-denials"):
        fail("Quota evidence stays in front of model calls, and paid fallback stays off.")
    raw = json.dumps(profile)
    if SECRET.search(raw) or ".openclaw" in raw or "MEMORY.md" in raw or ".ssh" in raw:
        fail("Phase 2 profile must not carry a credential or a second memory store.")
    if isinstance(tools, dict) and isinstance(vault, dict):
        for tool in READS:
            if not authorize_tool(tool, profile)["ok"]:
                fail("An allowed memory read was denied. The allowlist is inconsistent.")
            if denied(tools.get("deny") or [], tool):
                fail("A deny pattern covers an allowed memory read.")
        for tool in ("send", "wiki_apply", "grok", "paid-fallback", "exec", "write"):
            if authorize_tool(tool, profile)["ok"]:
                fail("A send, spend, or wiki edit was allowlisted.")
    return {"ok": not errors, "errors": errors}


def default_profile_path():
    return PROFILE


def isolated_root_allowed(candidate):
    if not Path(candidate).is_absolute():
        return False
    if overlaps_grok(candidate) or under_sensitive(candidate) or under_repo(candidate) or under_home(candidate):
        return False
    return True


def memory_vault_path(env=None):
    env = os.environ if env is None else env
    if env.get("NODE_TEST_CONTEXT"):
        root = env.get("FO_MEMORY_TEST_ROOT") or tempfile.gettempdir()
        candidate = lexical_path(root) / ISOLATED_NAME
        if not isolated_root_allowed(candidate):
            raise PreflightError("NODE_TEST_CONTEXT vault paths must stay in an isolated temp directory")
        return candidate
    override = env.get("FO_MEMORY_VAULT")
    if isinstance(override, str) and override:
        if overlaps_grok(override) or under_sensitive(override) or under_repo(override):
            raise PreflightError("Refusing a vault path that overlaps Grok memory or a private home path")
        return Path(override)
    return Path(DECLARED_VAULT)


def assert_unlinked(candidate, missing):
    current = Path(candidate.anchor)
    for part in Path(candidate).absolute().parts[1:]:
        current = current / part
        if current.is_symlink():
            raise PreflightError("Refusing a symlink in the profile path")
        if not current.exists():
            raise PreflightError(missing)
    if not current.is_file():
        raise PreflightError(missing)
    return current


def open_profile(path):
    candidate = lexical_path(path)
    if not profile_read_allowed(candidate):
        raise PreflightError("Refusing a profile path under a home directory")
    candidate = assert_unlinked(candidate, "Phase 2 profile is unreadable")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(candidate, flags)
    except OSError as error:
        raise PreflightError("Phase 2 profile is unreadable") from error
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > PROFILE_BYTES:
            raise PreflightError("Phase 2 profile is unreadable")
        with os.fdopen(handle, "r", encoding="utf-8") as stream:
            handle = None
            text = stream.read()
    finally:
        if handle is not None:
            os.close(handle)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise PreflightError("Phase 2 profile is unreadable") from error
    return parsed


def load_profile(path=None):
    parsed = open_profile(PROFILE if path is None else path)
    audit = audit_profile(parsed)
    if not audit["ok"]:
        raise PreflightError(audit["errors"][0])
    return parsed


def openclaw_overlay(profile):
    audit = audit_profile(profile)
    if not audit["ok"]:
        raise PreflightError(audit["errors"][0])
    return {"plugins": profile["plugins"], "tools": profile["tools"]}


def real_directory(root):
    given = Path(root)
    if not given.is_absolute():
        raise PreflightError("Overlay root must be absolute")
    candidate = lexical_path(given)
    if under_home(candidate) or under_repo(candidate) or under_sensitive(candidate) or overlaps_grok(candidate):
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
    if under_home(resolved) or under_repo(resolved) or under_sensitive(resolved) or overlaps_grok(resolved):
        raise PreflightError("Refusing to write under a home directory or the repository")
    return current


def write_overlay(profile, root, output_name):
    if (not isinstance(output_name, str) or output_name != Path(output_name).name
            or PurePosixPath(output_name).name != output_name or output_name in {"", ".", ".."}
            or output_name == "openclaw.json" or output_name.startswith(".")):
        raise PreflightError("Overlay output must be a single file name")
    directory = real_directory(root)
    target = directory / output_name
    if target.exists() or target.is_symlink():
        raise PreflightError("Overlay output already exists")
    body = (json.dumps(openclaw_overlay(profile), indent=2) + "\n").encode("utf-8")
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


def walk_unlinked(candidate, missing):
    current = Path(candidate.anchor)
    for part in Path(candidate).absolute().parts[1:]:
        current = current / part
        if current.is_symlink():
            raise PreflightError("Refusing a symlink in the vault path")
        if not current.exists():
            raise PreflightError(missing)
    return current


def inspect_vault(path, env=None):
    env = os.environ if env is None else env
    if env.get("NODE_TEST_CONTEXT"):
        try:
            allowed = memory_vault_path(env)
        except PreflightError as error:
            raise PreflightError("NODE_TEST_CONTEXT vault paths must stay in an isolated temp directory") from error
        if not under_directory(path, allowed):
            raise PreflightError("NODE_TEST_CONTEXT vault paths must stay in an isolated temp directory")
    candidate = lexical_path(expand_user(path))
    if overlaps_grok(candidate) or under_sensitive(candidate) or under_repo(candidate) or under_home(candidate):
        raise PreflightError("Refusing a vault path that overlaps Grok memory or a private home path")
    current = walk_unlinked(candidate, "Vault directory is unreadable")
    info = current.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise PreflightError("Refusing a symlink in the vault path")
    if stat.S_ISDIR(info.st_mode):
        if stat.S_IMODE(info.st_mode) != 0o700:
            raise PreflightError("Vault directory permissions are too open")
        return current
    if stat.S_ISREG(info.st_mode):
        parent = current.parent.lstat()
        if stat.S_ISLNK(parent.st_mode) or not stat.S_ISDIR(parent.st_mode) or stat.S_IMODE(parent.st_mode) != 0o700:
            raise PreflightError("Vault directory permissions are too open")
        if info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise PreflightError("Vault file permissions are too open")
        return current
    raise PreflightError("Vault directory is unreadable")


def ensure_isolated_vault(env=None):
    env = os.environ if env is None else env
    if not env.get("NODE_TEST_CONTEXT"):
        raise PreflightError("Refusing to create a vault outside an isolated test directory")
    candidate = memory_vault_path(env)
    if candidate.exists() or candidate.is_symlink():
        return inspect_vault(candidate, env)
    parent = walk_unlinked(candidate.parent, "Vault directory is unreadable")
    if not parent.is_dir() or parent.is_symlink():
        raise PreflightError("Vault directory is unreadable")
    os.mkdir(candidate, 0o700)
    os.chmod(candidate, 0o700)
    return inspect_vault(candidate, env)


def report(profile):
    return {
        "ok": True,
        "phase": 2,
        "baseline": profile["baseline"],
        "plugins": list(PLUGINS),
        "agent": AGENT,
        "reads": list(READS),
        "writes": 0,
    }


NOTE_LIMIT = 262144
AGENT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
SEED_NOTES = (("MEMORY.md", "memory.md", "Memory"), ("USER.md", "user.md", "User"))


def path_forbidden(path):
    parts = {part.lower() for part in lexical_path(path).parts}
    return ".codex-jeff" in parts or "codex-jeff" in parts or ".ssh" in parts


def seed_agent(agent):
    if not isinstance(agent, str) or AGENT_ID.fullmatch(agent) is None:
        raise PreflightError("Vault agent id is unusable")
    return agent


def openclaw_config_path(env):
    explicit = env.get("FO_OPENCLAW_CONFIG") or env.get("ANDREA_OPENCLAW_CONFIG")
    if explicit:
        return lexical_path(explicit)
    home = env.get("HOME")
    if not isinstance(home, str) or not home:
        return None
    return lexical_path(Path(home) / ".openclaw" / "openclaw.json")


def agent_from_config(parsed):
    agents = parsed.get("agents") if isinstance(parsed, dict) else None
    if not isinstance(agents, dict):
        return None
    entries = agents.get("entries")
    if isinstance(entries, dict) and entries:
        if "main" in entries:
            return "main"
        if len(entries) == 1:
            only = next(iter(entries))
            if isinstance(only, str) and AGENT_ID.fullmatch(only):
                return only
        return None
    listing = agents.get("list") if isinstance(agents.get("list"), list) else []
    ids = []
    default = None
    for item in listing:
        if isinstance(item, dict) and isinstance(item.get("id"), str):
            ids.append(item["id"])
            if item.get("default") is True:
                default = item["id"]
    if isinstance(default, str) and AGENT_ID.fullmatch(default):
        return default
    if "main" in ids:
        return "main"
    if len(ids) == 1 and AGENT_ID.fullmatch(ids[0]):
        return ids[0]
    return None


def live_agent_id(env):
    """The live OpenClaw agent, or main when the config is absent."""
    path = openclaw_config_path(env)
    if path is None or path_forbidden(path) or path.is_symlink() or not path.is_file():
        if path is not None and path_forbidden(path):
            raise PreflightError("Refusing an OpenClaw config under a private path")
        return "main"
    try:
        data = path.read_bytes()
    except OSError:
        return "main"
    if len(data) > 524288:
        return "main"
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        return "main"
    chosen = agent_from_config(parsed)
    return chosen or "main"


def seed_destination(explicit, env, allow_live, writing):
    env = os.environ if env is None else env
    if explicit is not None:
        target = lexical_path(explicit)
    elif env.get("FO_MEMORY_VAULT"):
        target = lexical_path(env["FO_MEMORY_VAULT"])
    else:
        target = lexical_path(expand_user(DECLARED_VAULT))
    if not target.is_absolute() or path_forbidden(target) or overlaps_grok(target) or under_repo(target):
        raise PreflightError("Refusing a vault path that overlaps Grok memory or a private home path")
    if writing and under_home(target) and not allow_live:
        raise PreflightError("Refusing to write a home vault without --allow-live")
    return target


def default_source(name, explicit, env):
    if explicit is not None:
        return lexical_path(explicit), True
    if name == "MEMORY.md" and env.get("ANDREA_MEMORY_FILE"):
        return lexical_path(env["ANDREA_MEMORY_FILE"]), True
    if name == "USER.md" and env.get("ANDREA_USER_FILE"):
        return lexical_path(env["ANDREA_USER_FILE"]), True
    workspace = env.get("ANDREA_WORKSPACE") or str(Path.home() / ".openclaw" / "workspace")
    return lexical_path(Path(workspace) / name), False


def read_source(path, required):
    if path_forbidden(path) or path.is_symlink():
        raise PreflightError("Refusing a memory source under a private or linked path")
    if not path.exists():
        if required:
            raise PreflightError("Memory source is missing")
        return None
    if not path.is_file():
        raise PreflightError("Memory source is unusable")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(path, flags)
    except OSError as error:
        raise PreflightError("Memory source is unusable") from error
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > NOTE_LIMIT:
            raise PreflightError("Memory source is unusable")
        data = os.read(handle, info.st_size)
    finally:
        os.close(handle)
    if b"\0" in data:
        raise PreflightError("Memory source is unusable")
    try:
        text = data.decode("utf-8")
    except UnicodeError as error:
        raise PreflightError("Memory source is unusable") from error
    return text.replace("\r\n", "\n").replace("\r", "\n")


def note_bytes(title, text):
    body = text if text.endswith("\n") or text == "" else text + "\n"
    payload = ("# " + title + "\n\n" + body).encode("utf-8")
    if len(payload) > NOTE_LIMIT:
        raise PreflightError("Memory source is unusable")
    return payload


def ensure_private_dir(path):
    if path.is_symlink() or path_forbidden(path):
        raise PreflightError("Refusing a symlink in the vault path")
    if path.exists():
        if not path.is_dir() or path.is_symlink():
            raise PreflightError("Vault directory is unreadable")
        if stat.S_IMODE(path.stat().st_mode) & 0o077:
            raise PreflightError("Vault directory permissions are too open")
        return
    parent = path.parent
    if parent.is_symlink() or not parent.is_dir():
        raise PreflightError("Vault directory is unreadable")
    os.mkdir(path, 0o700)
    os.chmod(path, 0o700)


def write_new_note(path, payload):
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        handle = os.open(path, flags, 0o600)
    except FileExistsError:
        return False
    try:
        os.write(handle, payload)
        os.fsync(handle)
    except Exception:
        os.close(handle)
        path.unlink(missing_ok=True)
        raise
    os.close(handle)
    os.chmod(path, 0o600)
    return True


def seed_wiki(agent, vault, memory_file, user_file, env=None, apply=False, allow_live=False):
    """Create the agent vault and seed notes that are not already present.

    Existing note files are preserved. ``apply`` is the only path that writes.
    """
    env = os.environ if env is None else env
    agent_id = seed_agent(live_agent_id(env) if agent is None else agent)
    destination = seed_destination(vault, env, allow_live, apply)
    agent_dir = destination / agent_id
    if path_forbidden(agent_dir) or overlaps_grok(agent_dir):
        raise PreflightError("Refusing a vault path that overlaps Grok memory or a private home path")
    actions = []
    writes = 0
    sources = {"MEMORY.md": memory_file, "USER.md": user_file}
    planned = []
    for source_name, note_name, title in SEED_NOTES:
        source, required = default_source(source_name, sources[source_name], env)
        if path_forbidden(source):
            raise PreflightError("Refusing a memory source under a private or linked path")
        note = agent_dir / note_name
        if note.exists() or note.is_symlink():
            planned.append((note_name, "preserved", None, None))
            continue
        text = read_source(source, required)
        if text is None:
            planned.append((note_name, "skipped", "missing", None))
            continue
        planned.append((note_name, "seed", None, note_bytes(title, text)))
    if apply:
        previous = os.umask(0o077)
        try:
            current = Path(destination.anchor)
            for part in destination.parts[1:]:
                current = current / part
                if current.is_symlink() or path_forbidden(current):
                    raise PreflightError("Refusing a symlink in the vault path")
                if not current.exists():
                    try:
                        os.mkdir(current, 0o700)
                    except OSError as error:
                        raise PreflightError("Vault directory is unreadable") from error
                    os.chmod(current, 0o700)
            ensure_private_dir(destination)
            ensure_private_dir(agent_dir)
            for note_name, action, reason, payload in planned:
                note = agent_dir / note_name
                if action != "seed":
                    actions.append({"note": note_name, "action": action, **({"reason": reason} if reason else {})})
                    continue
                if write_new_note(note, payload):
                    writes += 1
                    actions.append({"note": note_name, "action": "seeded"})
                else:
                    actions.append({"note": note_name, "action": "preserved"})
        finally:
            os.umask(previous)
    else:
        for note_name, action, reason, _payload in planned:
            actions.append({"note": note_name, "action": action, **({"reason": reason} if reason else {})})
    return {
        "ok": True,
        "mode": "apply" if apply else "dry-run",
        "writes": writes,
        "vault": str(agent_dir),
        "agent": agent_id,
        "actions": actions,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Validate the Phase 2 owner-memory profile.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    check = subcommands.add_parser("check")
    check.add_argument("--profile", type=Path)
    overlay = subcommands.add_parser("overlay")
    overlay.add_argument("--root", type=Path, required=True)
    overlay.add_argument("--output", default="phase2-memory-overlay.json")
    overlay.add_argument("--profile", type=Path)
    subcommands.add_parser("path")
    seed = subcommands.add_parser("seed")
    seed.add_argument("--dry-run", action="store_true")
    seed.add_argument("--apply", action="store_true")
    seed.add_argument("--allow-live", action="store_true")
    seed.add_argument("--vault", type=Path)
    seed.add_argument("--agent", default=None)
    seed.add_argument("--memory", type=Path)
    seed.add_argument("--user", type=Path)
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.command == "path":
            target = memory_vault_path()
            print(json.dumps({"ok": True, "path": str(target), "writes": 0}))
            return 0
        if args.command == "seed":
            if args.apply and args.dry_run:
                raise PreflightError("Pass either --apply or --dry-run")
            print(json.dumps(seed_wiki(
                args.agent, args.vault, args.memory, args.user,
                apply=args.apply, allow_live=args.allow_live,
            )))
            return 0
        profile = load_profile(args.profile)
        if args.command == "check":
            print(json.dumps(report(profile)))
            return 0
        target = write_overlay(profile, args.root, args.output)
        print(json.dumps({"ok": True, "output": target.name, "writes": 1}))
        return 0
    except PreflightError as error:
        print(json.dumps({"ok": False, "error": str(error)}), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
