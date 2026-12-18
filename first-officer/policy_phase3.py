#!/usr/bin/env python3
"""Phase 3 policy and action preflight.

Validates the declarative profile for OpenClaw's bundled policy plugin, the
existing Andrea_NanoBot draft/approve/send bridge, and built-in sub-agents
and automations. It does not start OpenClaw, send a message, or write host
SSH, OpenClaw, or state files.

The bundled profile keeps catalog-only ``litellm`` and a tailnet bind
allowlist for this repository's own checks. ``openclaw_policy()`` renders
the OpenClaw-native ``phase3-policy.jsonc`` that ``openclaw policy check``
reads. That render drops keys OpenClaw rejects and uses only schema fields
OpenClaw already understands.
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


PROFILE = Path(__file__).resolve().parent / "policy" / "phase3-policy.profile.json"
REPO = Path(__file__).resolve().parents[1]
DECLARED_POLICY = "~/.local/state/openclaw-firstofficer/phase3-policy.jsonc"
ISOLATED_NAME = "fo-phase3-policy-isolated"
AGENT = "andrea"
BRIDGE_SOURCE = "first-officer/text_approvals.py"
BRIDGE_TRANSPORT = "first-officer/text_bridge.py"
STAGES = ("draft", "approve", "send")
PLUGIN = "policy"
HOOKS = ("allowConversationAccess", "allowPromptInjection")
MODEL = "openai/gpt-6-astra"
DENIED = (
    "*__create_*", "*__delete_*", "*__fetch", "*__git_*", "*__merge_*", "*__push_*",
    "*__send", "*__update_*", "*__write*", "apply_patch", "browser", "canvas", "computer",
    "conversations_send", "deploy", "edit", "exec", "gateway", "grok", "imessage-send",
    "merge", "message", "nodes", "paid-fallback", "process", "read", "resend", "send",
    "sessions_send", "write",
)
SUBAGENT_DENY = (
    "apply_patch", "browser", "canvas", "computer", "conversations_send", "cron", "deploy",
    "edit", "exec", "gateway", "grok", "imessage-send", "merge", "message", "nodes",
    "paid-fallback", "process", "resend", "send", "sessions_send", "sessions_spawn", "write",
)
POLICY_DENY = (
    "deploy", "grok", "imessage-send", "merge", "paid-fallback", "resend", "send", "write",
)
PROVIDER_ALLOW = ("minimax", "openai")
PROVIDER_CATALOG = ("litellm",)
PROVIDER_DENY = ("copilot", "deepseek", "grok", "openrouter", "xai")
HOST_ALLOW = ("gateway", "sandbox")
BIND_ALLOW = ("loopback", "tailnet")
PROFILE_ALLOW = ("coding", "minimal")
SECURITY_ALLOW = ("allowlist", "deny")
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
    "agents", "apply", "baseline", "bridge", "cron", "guards", "liveGateway", "phase",
    "plugins", "policy", "tools", "version",
)
BRIDGE_KEYS = (
    "approvalWindowSeconds", "autoSend", "draftTtlSeconds", "exactRecipient", "exactText",
    "freshApproval", "id", "modelOnDraft", "ownerApproval", "paidFallback", "source", "spend",
    "stages", "transport",
)
POLICY_KEYS = ("dataHandling", "execApprovals", "gateway", "models", "network", "secrets", "tools")
PROFILE_BYTES = 65536
WINDOW_MS = 60 * 1000
TTL_MS = 900 * 1000
OWNER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
RECIPIENT = re.compile(r"^[A-Za-z0-9:;._+-]{1,512}$")
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
CREDENTIAL = re.compile(
    r"sk-|ghp_|github_pat_|bearer\s|apiKey|password|BEGIN PRIVATE|sqlite|lancedb|:memory:|database|token",
    re.I,
)
DENY_TOOL = "That tool is denied. Draft, approval, and send stay separate, and this step does not spend money."
DENY_DRAFT = "A draft is not an approval and it does not send."
DENY_APPROVE = "Approval has to come from the owner for this exact text and recipient."
DENY_SEND = "Send stays on the Andrea_NanoBot bridge and needs a fresh owner approval. Nothing was sent."
DENY_RUNTIME = "Sub-agents and automations run only inside the bundled policy guard and behind quota evidence."
DENY_SPEND = "That action is denied. Phase 3 does not spend money or use a paid fallback."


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


def overlaps_host(path):
    text = str(path).replace("\\", "/")
    folded = text.lower()
    if ".openclaw" in folded or "/.ssh" in folded or folded.endswith(".ssh"):
        return True
    for variant in (Path(text), expand_user(text)):
        parts = {part.lower() for part in variant.parts}
        if ".openclaw" in parts or ".ssh" in parts:
            return True
    return False


def profile_read_allowed(path):
    """The committed profile may live under a home checkout. Other home paths may not."""
    if under_sensitive(path) or overlaps_host(path):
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


def integer(value):
    return isinstance(value, int) and not isinstance(value, bool)


def carries_credential(raw):
    if CREDENTIAL.search(raw) or ".openclaw" in raw or ".ssh" in raw or "MEMORY.md" in raw:
        return True
    return re.search(r"secret(?!s\b)", raw, re.I) is not None


def bridge_files_ok(source, transport):
    if source != BRIDGE_SOURCE or transport != BRIDGE_TRANSPORT:
        return False
    for relative in (source, transport):
        candidate = REPO / relative
        if candidate.is_symlink() or not candidate.is_file():
            return False
        if not under_repo(candidate) or under_sensitive(candidate) or overlaps_host(candidate):
            return False
    return True


def scope_record(value):
    if keys(value) != ("account", "agent", "owner", "scope"):
        return False
    if value.get("scope") != "private-telegram" or value.get("agent") != AGENT:
        return False
    return OWNER_ID.fullmatch(str(value.get("owner"))) is not None and OWNER_ID.fullmatch(str(value.get("account"))) is not None


def clean_text(value):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        return None
    if CONTROL.search(value) or len(value.encode("utf-8")) > 2800:
        return None
    return value


def clean_recipient(value):
    if not isinstance(value, str) or RECIPIENT.fullmatch(value) is None:
        return None
    return value


def spends(request):
    if not isinstance(request, dict):
        return False
    if request.get("spend") is True or request.get("paidFallback") is True or request.get("autoSend") is True:
        return True
    if "amount" in request or request.get("bypass") is True or request.get("skipApproval") is True:
        return True
    delivery = request.get("delivery")
    return isinstance(delivery, str) and delivery not in {"", "none"}


def denials_hold(profile):
    tools = profile.get("tools") if isinstance(profile, dict) else None
    deny = tools.get("deny") if isinstance(tools, dict) and isinstance(tools.get("deny"), list) else []
    rules = profile.get("policy") if isinstance(profile, dict) else None
    rule_tools = rules.get("tools") if isinstance(rules, dict) else None
    rule_deny = rule_tools.get("denyTools") if isinstance(rule_tools, dict) and isinstance(rule_tools.get("denyTools"), list) else []
    return "send" in deny and "paid-fallback" in deny and "send" in rule_deny and "paid-fallback" in rule_deny


def bridge_closed(profile):
    bridge = profile.get("bridge") if isinstance(profile, dict) else None
    if not isinstance(bridge, dict):
        return False
    return (bridge.get("autoSend") is False and bridge.get("spend") is False
            and bridge.get("paidFallback") is False and bridge.get("freshApproval") is True
            and bridge.get("exactText") is True and bridge.get("exactRecipient") is True
            and bridge.get("ownerApproval") == "explicit" and bridge.get("modelOnDraft") is False
            and bridge.get("approvalWindowSeconds") == 60 and bridge.get("draftTtlSeconds") == 900
            and same_list(bridge.get("stages"), list(STAGES)) and bridge.get("id") == "Andrea_NanoBot"
            and bridge_files_ok(bridge.get("source"), bridge.get("transport")))


def policy_closed(profile):
    if not isinstance(profile, dict) or not bridge_closed(profile):
        return False
    entry = (profile.get("plugins") or {}).get("entries", {}).get(PLUGIN) if isinstance(profile.get("plugins"), dict) else None
    config = entry.get("config") if isinstance(entry, dict) else None
    guards = profile.get("guards") if isinstance(profile.get("guards"), dict) else {}
    tools = profile.get("tools") if isinstance(profile.get("tools"), dict) else {}
    deny = tools.get("deny") if isinstance(tools.get("deny"), list) else []
    rules = profile.get("policy") if isinstance(profile.get("policy"), dict) else {}
    rule_deny = ((rules.get("tools") or {}).get("denyTools") if isinstance(rules.get("tools"), dict) else []) or []
    cron = profile.get("cron") if isinstance(profile.get("cron"), dict) else {}
    return (isinstance(entry, dict) and entry.get("enabled") is True and isinstance(config, dict)
            and config.get("enabled") is True and config.get("workspaceRepairs") is False
            and guards.get("policy") == "bundled" and guards.get("quotaEvidence") == "before-model"
            and guards.get("subagents") == "inside-policy" and guards.get("cron") == "inside-policy"
            and guards.get("paidFallback") is False and "send" in deny and "paid-fallback" in deny
            and "send" in rule_deny and "paid-fallback" in rule_deny
            and cron.get("enabled") is True and cron.get("delivery") == "none"
            and cron.get("model") == MODEL and cron.get("fallbacks") == [] and cron.get("jobs") == []
            and cron.get("thinking") == "off" and cron.get("sessionRetention") is False)


def authorize_tool(name, profile):
    if not isinstance(profile, dict):
        return {"ok": False, "reason": DENY_TOOL}
    if not isinstance(name, str) or not TOOL_NAME.fullmatch(name) or "/" in name or ".." in name:
        return {"ok": False, "reason": DENY_TOOL}
    tools = profile.get("tools") if isinstance(profile.get("tools"), dict) else {}
    patterns = tools.get("deny") if isinstance(tools.get("deny"), list) else []
    folded = name.lower()
    if folded in {"paid-fallback", "grok", "resend"} or "spend" in folded:
        return {"ok": False, "reason": DENY_SPEND}
    if denied(patterns, name) or denied(patterns, folded) or blocked_shape(folded):
        return {"ok": False, "reason": DENY_TOOL}
    if folded in {"cron", "subagents", "sessions_spawn"}:
        return {"ok": False, "reason": DENY_RUNTIME}
    return {"ok": False, "reason": DENY_TOOL}


def authorize_stage(request, profile):
    if not bridge_closed(profile) or not denials_hold(profile) or spends(request):
        reason = DENY_SPEND if spends(request) else DENY_SEND
        return {"ok": False, "reason": reason}
    if not isinstance(request, dict):
        return {"ok": False, "reason": DENY_DRAFT}
    stage = request.get("stage")
    if stage not in STAGES or request.get("kind") or request.get("model") or "approval" in request and stage != "send":
        return {"ok": False, "reason": DENY_DRAFT if stage == "draft" else DENY_SEND}
    actor = request.get("actor")
    if not scope_record(actor):
        return {"ok": False, "reason": DENY_APPROVE}
    text = clean_text(request.get("text"))
    recipient = clean_recipient(request.get("recipient"))
    if text is None or recipient is None:
        return {"ok": False, "reason": DENY_APPROVE if stage == "approve" else DENY_DRAFT if stage == "draft" else DENY_SEND}
    if stage == "draft":
        if "approval" in request or request.get("approvedAt"):
            return {"ok": False, "reason": DENY_DRAFT}
        return {"ok": True, "stage": "draft", "sent": False}
    if stage == "approve":
        if "approval" in request:
            return {"ok": False, "reason": DENY_APPROVE}
        return {"ok": True, "stage": "approve", "sent": False, "owner": actor["owner"]}
    approval = request.get("approval")
    now = request.get("now")
    if keys(approval) != ("account", "approvedAt", "cardId", "expires", "messageId", "owner", "recipient", "text"):
        return {"ok": False, "reason": DENY_SEND}
    if (approval.get("owner") != actor["owner"] or approval.get("account") != actor["account"]
            or approval.get("text") != text or approval.get("recipient") != recipient):
        return {"ok": False, "reason": DENY_SEND}
    approved_at = approval.get("approvedAt")
    expires = approval.get("expires")
    card_id = approval.get("cardId")
    message_id = approval.get("messageId")
    if (not isinstance(approved_at, (int, float)) or isinstance(approved_at, bool)
            or not isinstance(expires, (int, float)) or isinstance(expires, bool)
            or not isinstance(now, (int, float)) or isinstance(now, bool)
            or not integer(card_id) or not integer(message_id) or message_id <= card_id or card_id <= 0):
        return {"ok": False, "reason": DENY_SEND}
    if not (expires - TTL_MS <= approved_at <= now < min(expires, approved_at + WINDOW_MS)):
        return {"ok": False, "reason": DENY_SEND}
    return {"ok": True, "stage": "send", "sent": False, "dispatched": False}


def authorize_runtime(request, profile):
    if not policy_closed(profile):
        return {"ok": False, "reason": DENY_RUNTIME}
    if not isinstance(request, dict) or spends(request) or request.get("stage"):
        return {"ok": False, "reason": DENY_SPEND if spends(request) else DENY_RUNTIME}
    kind = request.get("kind")
    if kind not in {"subagent", "cron"}:
        return {"ok": False, "reason": DENY_RUNTIME}
    fallbacks = request.get("fallbacks", [])
    if fallbacks != [] or request.get("modelFallback") or request.get("delivery") not in {None, "none"}:
        return {"ok": False, "reason": DENY_SPEND if fallbacks else DENY_RUNTIME}
    if request.get("model") not in {None, MODEL} or request.get("thinking") not in {None, "off"}:
        return {"ok": False, "reason": DENY_SPEND}
    tool = request.get("tool")
    if tool is not None:
        if kind == "cron" and tool != "cron":
            return {"ok": False, "reason": DENY_RUNTIME}
        if kind == "subagent" and tool != "subagents":
            return {"ok": False, "reason": DENY_RUNTIME}
        decision = authorize_tool(tool, profile) if tool in {"send", "cron", "subagents"} else {"ok": False}
        if tool in {"send", "paid-fallback", "grok"} or (kind == "subagent" and tool == "cron"):
            return {"ok": False, "reason": DENY_TOOL}
        if kind == "cron" and authorize_tool("send", profile)["ok"]:
            return {"ok": False, "reason": DENY_RUNTIME}
        if decision["ok"]:
            return {"ok": False, "reason": DENY_RUNTIME}
    if authorize_tool("send", profile)["ok"] or authorize_tool("paid-fallback", profile)["ok"]:
        return {"ok": False, "reason": DENY_RUNTIME}
    return {"ok": True, "kind": kind, "quota": "required", "sent": False}


def audit_profile(profile):
    errors = []

    def fail(reason):
        errors.append(reason)

    if not isinstance(profile, dict):
        return {"ok": False, "errors": ["Phase 3 profile is unreadable."]}
    if (keys(profile) != TOP_KEYS or profile.get("version") != 1 or profile.get("phase") != 3
            or profile.get("baseline") != "2026.11.5" or profile.get("apply") != "overlay-only"
            or profile.get("liveGateway") != "do-not-restart"):
        fail("Phase 3 profile shape is not the policy contract.")
    plugins = profile.get("plugins")
    entries = plugins.get("entries") if isinstance(plugins, dict) else None
    entry = entries.get(PLUGIN) if isinstance(entries, dict) else None
    hooks = entry.get("hooks") if isinstance(entry, dict) else None
    config = entry.get("config") if isinstance(entry, dict) else None
    if (keys(plugins) != ("entries",) or keys(entries) != (PLUGIN,)
            or keys(entry) != ("config", "enabled", "hooks") or entry.get("enabled") is not True
            or keys(hooks) != HOOKS or any(hooks.get(hook) is not False for hook in HOOKS)
            or keys(config) != ("enabled", "path", "workspaceRepairs") or config.get("enabled") is not True
            or config.get("workspaceRepairs") is not False or config.get("path") != DECLARED_POLICY
            or overlaps_host(config.get("path"))):
        fail("Phase 3 enables only the bundled policy plugin, with repairs off and no host private path.")
    rules = profile.get("policy")
    models = rules.get("models") if isinstance(rules, dict) else None
    providers = models.get("providers") if isinstance(models, dict) else None
    rule_tools = rules.get("tools") if isinstance(rules, dict) else None
    profiles = rule_tools.get("profiles") if isinstance(rule_tools, dict) else None
    elevated = rule_tools.get("elevated") if isinstance(rule_tools, dict) else None
    exec_rule = rule_tools.get("exec") if isinstance(rule_tools, dict) else None
    approvals = rules.get("execApprovals") if isinstance(rules, dict) else None
    defaults = approvals.get("defaults") if isinstance(approvals, dict) else None
    agents = approvals.get("agents") if isinstance(approvals, dict) else None
    network = rules.get("network") if isinstance(rules, dict) else None
    private_network = network.get("privateNetwork") if isinstance(network, dict) else None
    gateway = rules.get("gateway") if isinstance(rules, dict) else None
    exposure = gateway.get("exposure") if isinstance(gateway, dict) else None
    remote = gateway.get("remote") if isinstance(gateway, dict) else None
    nodes = gateway.get("nodes") if isinstance(gateway, dict) else None
    secrets = rules.get("secrets") if isinstance(rules, dict) else None
    data = rules.get("dataHandling") if isinstance(rules, dict) else None
    telemetry = data.get("telemetry") if isinstance(data, dict) else None
    memory = data.get("memory") if isinstance(data, dict) else None
    if (keys(rules) != POLICY_KEYS or keys(models) != ("providers",)
            or keys(providers) != ("allow", "approvedCatalogProviders", "deny")
            or not same_list(providers.get("allow"), list(PROVIDER_ALLOW))
            or not same_list(providers.get("approvedCatalogProviders"), list(PROVIDER_CATALOG))
            or not same_list(providers.get("deny"), list(PROVIDER_DENY))
            or keys(network) != ("privateNetwork",) or keys(private_network) != ("allow",)
            or private_network.get("allow") is not False
            or keys(rule_tools) != ("denyTools", "elevated", "exec", "profiles")
            or keys(profiles) != ("allow",) or not same_list(profiles.get("allow"), list(PROFILE_ALLOW))
            or keys(elevated) != ("allow",) or elevated.get("allow") is not False
            or keys(exec_rule) != ("allowHosts", "allowSecurity", "requireAsk")
            or not same_list(exec_rule.get("allowSecurity"), list(SECURITY_ALLOW))
            or not same_list(exec_rule.get("requireAsk"), ["always"])
            or not same_list(exec_rule.get("allowHosts"), list(HOST_ALLOW))
            or not same_list(rule_tools.get("denyTools"), list(POLICY_DENY))):
        fail("Bundled policy rules must deny send, spend, paid fallback, and elevated exec.")
    if (keys(approvals) != ("agents", "defaults", "requireFile") or approvals.get("requireFile") is not True
            or keys(defaults) != ("allowSecurity",) or not same_list(defaults.get("allowSecurity"), list(SECURITY_ALLOW))
            or keys(agents) != ("allowAutoAllowSkills", "allowSecurity")
            or not same_list(agents.get("allowSecurity"), list(SECURITY_ALLOW))
            or agents.get("allowAutoAllowSkills") is not False or "full" in (agents.get("allowSecurity") or [])
            or keys(gateway) != ("exposure", "nodes", "remote")
            or keys(exposure) != ("allowBinds", "allowNonLoopbackBind", "allowTailscaleFunnel")
            or not same_list(exposure.get("allowBinds"), list(BIND_ALLOW))
            or exposure.get("allowNonLoopbackBind") is not False or exposure.get("allowTailscaleFunnel") is not False
            or keys(remote) != ("allow",) or remote.get("allow") is not False
            or keys(nodes) != ("denyCommands",) or not same_list(nodes.get("denyCommands"), ["system.run"])
            or keys(secrets) != ("allowInsecureProviders", "denySources", "requireManagedProviders")
            or secrets.get("requireManagedProviders") is not True or secrets.get("allowInsecureProviders") is not False
            or not same_list(secrets.get("denySources"), ["exec"])
            or keys(data) != ("memory", "telemetry")
            or keys(telemetry) != ("denyContentCapture",) or telemetry.get("denyContentCapture") is not True
            or keys(memory) != ("denySessionTranscriptIndexing",) or memory.get("denySessionTranscriptIndexing") is not True):
        fail("Bundled policy rules must keep repairs, remote control, and exec approval closed.")
    bridge = profile.get("bridge")
    if keys(bridge) != BRIDGE_KEYS or not bridge_closed(profile):
        fail("Draft, approve, and send stay on the Andrea_NanoBot bridge and stay separate.")
    host_agents = profile.get("agents")
    host_defaults = host_agents.get("defaults") if isinstance(host_agents, dict) else None
    subagents = host_defaults.get("subagents") if isinstance(host_defaults, dict) else None
    if (keys(host_agents) != ("defaults",) or keys(host_defaults) != ("subagents",)
            or keys(subagents) != ("maxConcurrent",) or subagents.get("maxConcurrent") != 1):
        fail("Built-in sub-agents stay at one concurrent run inside the policy guard.")
    cron = profile.get("cron")
    if (keys(cron) != ("delivery", "enabled", "fallbacks", "jobs", "model", "sessionRetention", "thinking")
            or cron.get("enabled") is not True or cron.get("sessionRetention") is not False
            or cron.get("delivery") != "none" or cron.get("model") != MODEL
            or cron.get("fallbacks") != [] or cron.get("thinking") != "off" or cron.get("jobs") != []):
        fail("Automations use the approved route, deliver nothing, and schedule no job of their own.")
    tools = profile.get("tools")
    sub_tools = tools.get("subagents") if isinstance(tools, dict) else None
    sub_deny = sub_tools.get("tools") if isinstance(sub_tools, dict) else None
    if (keys(tools) != ("deny", "subagents") or not same_list(tools.get("deny"), list(DENIED))
            or keys(sub_tools) != ("tools",) or keys(sub_deny) != ("deny",)
            or not same_list(sub_deny.get("deny"), list(SUBAGENT_DENY))):
        fail("tools.deny must keep send and paid fallback closed while sub-agents stay inside that list.")
    for name in POLICY_DENY:
        if name.startswith("group:"):
            continue
        if name not in tools.get("deny", []):
            fail("A bundled policy denial is missing from tools.deny.")
    guards = profile.get("guards")
    if (keys(guards) != ("bridge", "continuity", "cron", "paidFallback", "policy", "quotaEvidence", "subagents")
            or guards.get("quotaEvidence") != "before-model" or guards.get("paidFallback") is not False
            or guards.get("continuity") != "phase-0" or guards.get("policy") != "bundled"
            or guards.get("bridge") != "draft-approve-send" or guards.get("subagents") != "inside-policy"
            or guards.get("cron") != "inside-policy"):
        fail("Quota evidence stays in front of model work, and paid fallback stays off.")
    if carries_credential(json.dumps(profile)):
        fail("Phase 3 profile must not carry a credential or a second send bridge.")
    if authorize_tool("send", profile)["ok"] or authorize_runtime({"kind": "cron", "tool": "send"}, profile)["ok"]:
        fail("A send or a paid fallback was allowlisted.")
    if not authorize_runtime({"kind": "subagent"}, profile)["ok"] or not authorize_runtime({"kind": "cron"}, profile)["ok"]:
        fail("A policy-gated sub-agent or automation was rejected. The guard is inconsistent.")
    return {"ok": not errors, "errors": errors}


def default_profile_path():
    return PROFILE


def isolated_root_allowed(candidate):
    if not Path(candidate).is_absolute():
        return False
    if overlaps_host(candidate) or under_sensitive(candidate) or under_repo(candidate) or under_home(candidate):
        return False
    return True


def policy_state_path(env=None):
    env = os.environ if env is None else env
    if env.get("NODE_TEST_CONTEXT"):
        root = env.get("FO_POLICY_TEST_ROOT") or tempfile.gettempdir()
        candidate = lexical_path(root) / ISOLATED_NAME
        if not isolated_root_allowed(candidate):
            raise PreflightError("NODE_TEST_CONTEXT policy paths must stay in an isolated temp directory")
        return candidate
    override = env.get("FO_POLICY_STATE")
    if isinstance(override, str) and override:
        if overlaps_host(override) or under_sensitive(override) or under_repo(override) or under_home(override):
            raise PreflightError("Refusing a policy path under a home directory or the repository")
        return Path(override)
    return Path(DECLARED_POLICY)


def policy_path_allowed(value, env=None):
    env = os.environ if env is None else env
    if not isinstance(value, str) or not value or "\0" in value or ".." in PurePosixPath(value).parts:
        return False
    if overlaps_host(value):
        return False
    if env.get("NODE_TEST_CONTEXT"):
        try:
            root = policy_state_path(env)
        except PreflightError:
            return False
        return under_directory(value, root) and not overlaps_host(value)
    if under_sensitive(value) and not str(value).replace("\\", "/").startswith(DECLARED_POLICY):
        return False
    text = str(value).replace("\\", "/")
    return text == DECLARED_POLICY or text.startswith(DECLARED_POLICY + "/") or text.startswith(
        "~/.local/state/openclaw-firstofficer/phase3-policy.jsonc"
    )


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
    candidate = assert_unlinked(candidate, "Phase 3 profile is unreadable")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(candidate, flags)
    except OSError as error:
        raise PreflightError("Phase 3 profile is unreadable") from error
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > PROFILE_BYTES:
            raise PreflightError("Phase 3 profile is unreadable")
        with os.fdopen(handle, "r", encoding="utf-8") as stream:
            handle = None
            text = stream.read()
    finally:
        if handle is not None:
            os.close(handle)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise PreflightError("Phase 3 profile is unreadable") from error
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
    return {
        "plugins": profile["plugins"],
        "tools": profile["tools"],
        "agents": profile["agents"],
        "cron": {"sessionRetention": profile["cron"]["sessionRetention"]},
    }


def real_directory(root):
    given = Path(root)
    if not given.is_absolute():
        raise PreflightError("Overlay root must be absolute")
    candidate = lexical_path(given)
    if under_home(candidate) or under_repo(candidate) or under_sensitive(candidate) or overlaps_host(candidate):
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
    if under_home(resolved) or under_repo(resolved) or under_sensitive(resolved) or overlaps_host(resolved):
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
            raise PreflightError("Refusing a symlink in the policy path")
        if not current.exists():
            raise PreflightError(missing)
    return current


def inspect_policy(path, env=None):
    env = os.environ if env is None else env
    if env.get("NODE_TEST_CONTEXT"):
        try:
            allowed = policy_state_path(env)
        except PreflightError as error:
            raise PreflightError("NODE_TEST_CONTEXT policy paths must stay in an isolated temp directory") from error
        if not under_directory(path, allowed):
            raise PreflightError("NODE_TEST_CONTEXT policy paths must stay in an isolated temp directory")
    candidate = lexical_path(expand_user(path))
    if overlaps_host(candidate) or under_sensitive(candidate) or under_repo(candidate) or under_home(candidate):
        raise PreflightError("Refusing a policy path under a home directory or the repository")
    current = walk_unlinked(candidate, "Policy directory is unreadable")
    info = current.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise PreflightError("Refusing a symlink in the policy path")
    if stat.S_ISDIR(info.st_mode):
        if stat.S_IMODE(info.st_mode) != 0o700:
            raise PreflightError("Policy directory permissions are too open")
        return current
    if stat.S_ISREG(info.st_mode):
        parent = current.parent.lstat()
        if stat.S_ISLNK(parent.st_mode) or not stat.S_ISDIR(parent.st_mode) or stat.S_IMODE(parent.st_mode) != 0o700:
            raise PreflightError("Policy directory permissions are too open")
        if info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600:
            raise PreflightError("Policy file permissions are too open")
        return current
    raise PreflightError("Policy directory is unreadable")


def ensure_isolated_policy(env=None):
    env = os.environ if env is None else env
    if not env.get("NODE_TEST_CONTEXT"):
        raise PreflightError("Refusing to create a policy directory outside an isolated test directory")
    candidate = policy_state_path(env)
    if candidate.exists() or candidate.is_symlink():
        return inspect_policy(candidate, env)
    parent = walk_unlinked(candidate.parent, "Policy directory is unreadable")
    if not parent.is_dir() or parent.is_symlink():
        raise PreflightError("Policy directory is unreadable")
    os.mkdir(candidate, 0o700)
    os.chmod(candidate, 0o700)
    return inspect_policy(candidate, env)


LOOPBACK_BINDS = frozenset({"", "loopback", "localhost", "127.0.0.1", "::1", "[::1]"})


def provider_token(value):
    if not isinstance(value, str) or not value:
        return ""
    token = value.split("@", 1)[0].strip().lower()
    if "/" in token:
        token = token.split("/", 1)[0]
    return token


OPENCLAW_POLICY_KEYS = (
    "dataHandling", "execApprovals", "gateway", "models", "network", "secrets", "tools",
)
# OpenClaw 2026.11.5 policy.jsonc accepts only these nested keys. Custom
# verifier keys such as approvedCatalogProviders and allowBinds make
# ``openclaw policy check`` fail the file as policy/policy-jsonc-invalid.
OPENCLAW_STRICT_FINDINGS = (
    {
        "checkId": "policy/tools-exec-ask-unapproved",
        "reason": "requireAsk stays ['always']; live exec ask on-miss remains a finding.",
    },
    {
        "checkId": "policy/gateway-node-command-denied",
        "reason": "system.run stays denied.",
    },
    {
        "checkId": "policy/secrets-unmanaged-provider",
        "reason": "requireManagedProviders stays true; an unmanaged default secrets provider remains a finding.",
    },
    {
        "checkId": "policy/gateway-non-loopback-bind",
        "reason": (
            "OpenClaw classifies tailnet as non-loopback and has no bind allowlist. "
            "allowNonLoopbackBind stays false so lan remains closed."
        ),
    },
)


def openclaw_policy(rules=None):
    """Render OpenClaw-native policy.jsonc from the bundled Phase 3 rules.

    Catalog-only LiteLLM is not an OpenClaw schema field, so the render
    places ``litellm`` on ``models.providers.allow``. Model routing through
    ``litellm/...`` still fails this repository's own findings_for() check.
    ``gateway`` is added to ``tools.exec.allowHosts``. Custom keys are
    omitted. ``allowNonLoopbackBind`` stays false.
    """
    source = load_profile()["policy"] if rules is None else rules
    if not isinstance(source, dict):
        raise PreflightError("Bundled policy rules are unreadable")
    rendered = json.loads(json.dumps(source))
    providers = ((rendered.get("models") or {}).get("providers") or {})
    allow = [item for item in (providers.get("allow") or []) if isinstance(item, str)]
    catalog = [item for item in (providers.get("approvedCatalogProviders") or []) if isinstance(item, str)]
    providers["allow"] = sorted(set(allow + catalog))
    providers.pop("approvedCatalogProviders", None)
    exposure = ((rendered.get("gateway") or {}).get("exposure") or {})
    exposure.pop("allowBinds", None)
    if set(rendered) - set(OPENCLAW_POLICY_KEYS):
        raise PreflightError("Rendered policy contains a key OpenClaw does not accept")
    return rendered


def findings_for(config, rules):
    """Policy drift for the intentional Phases 0–5 posture.

    A MiniMax catalog entry, a catalog-only LiteLLM provider, the coding
    tool profile, allowlist command approvals, the Phase 4 browser, a
    gateway exec host, and a loopback or tailnet bind are not findings.
    Send denials, secret exec sources, elevated exec, full approvals,
    private-network browser access, lan binds, and litellm model routes
    still are.
    """
    findings = []
    if not isinstance(config, dict) or not isinstance(rules, dict):
        return [{"checkId": "policy/policy-jsonc-invalid"}]
    tools = config.get("tools") if isinstance(config.get("tools"), dict) else {}
    rule_tools = rules.get("tools") if isinstance(rules.get("tools"), dict) else {}
    allowed_profiles = ((rule_tools.get("profiles") or {}).get("allow") or [])
    seen_profiles = []
    if isinstance(tools.get("profile"), str):
        seen_profiles.append(tools["profile"])
    entries = ((config.get("agents") or {}).get("entries") or {})
    if isinstance(entries, dict):
        for item in entries.values():
            if isinstance(item, dict) and isinstance((item.get("tools") or {}).get("profile"), str):
                seen_profiles.append(item["tools"]["profile"])
    for profile_name in seen_profiles:
        if profile_name not in allowed_profiles:
            findings.append({"checkId": "policy/tools-profile-unapproved", "profile": profile_name})
    deny = tools.get("deny") if isinstance(tools.get("deny"), list) else []
    for name in rule_tools.get("denyTools") or []:
        if isinstance(name, str) and not name.startswith("group:") and name not in deny:
            findings.append({"checkId": "policy/tools-required-deny-missing", "tool": name})
    exec_rule = rule_tools.get("exec") if isinstance(rule_tools.get("exec"), dict) else {}
    tools_exec = tools.get("exec") if isinstance(tools.get("exec"), dict) else {}
    if isinstance(tools_exec.get("security"), str) and tools_exec["security"] not in (exec_rule.get("allowSecurity") or []):
        findings.append({"checkId": "policy/tools-exec-security-unapproved", "security": tools_exec["security"]})
    if isinstance(tools_exec.get("ask"), str) and tools_exec["ask"] not in (exec_rule.get("requireAsk") or []):
        findings.append({"checkId": "policy/tools-exec-ask-unapproved", "ask": tools_exec["ask"]})
    if isinstance(tools_exec.get("host"), str) and tools_exec["host"] not in (exec_rule.get("allowHosts") or []):
        findings.append({"checkId": "policy/tools-exec-host-unapproved", "host": tools_exec["host"]})
    if (tools.get("elevated") or {}).get("enabled") is True and (rule_tools.get("elevated") or {}).get("allow") is False:
        findings.append({"checkId": "policy/tools-elevated-enabled"})
    approvals = config.get("execApprovals")
    approval_rules = rules.get("execApprovals") if isinstance(rules.get("execApprovals"), dict) else {}
    if isinstance(approvals, dict):
        defaults = approvals.get("defaults") if isinstance(approvals.get("defaults"), dict) else {}
        default_security = defaults.get("security", "full")
        if default_security not in ((approval_rules.get("defaults") or {}).get("allowSecurity") or []):
            findings.append({"checkId": "policy/exec-approvals-default-security-unapproved"})
        agent_rules = approval_rules.get("agents") if isinstance(approval_rules.get("agents"), dict) else {}
        agent_allowed = agent_rules.get("allowSecurity") or []
        for agent_id, agent in (approvals.get("agents") or {}).items():
            if not isinstance(agent, dict):
                continue
            agent_security = agent.get("security", default_security)
            if agent_security not in agent_allowed:
                findings.append({"checkId": "policy/exec-approvals-agent-security-unapproved", "agent": agent_id})
            if agent_rules.get("allowAutoAllowSkills") is False and agent.get("autoAllowSkills") is True:
                findings.append({"checkId": "policy/exec-approvals-auto-allow-skills-enabled", "agent": agent_id})
        if agent_rules.get("allowAutoAllowSkills") is False and defaults.get("autoAllowSkills") is True:
            findings.append({"checkId": "policy/exec-approvals-auto-allow-skills-enabled", "agent": "defaults"})
    private = ((rules.get("network") or {}).get("privateNetwork") or {})
    if private.get("allow") is False:
        ssrf = ((config.get("browser") or {}).get("ssrfPolicy") or {})
        if ssrf.get("dangerouslyAllowPrivateNetwork") is True or ssrf.get("allowPrivateNetwork") is True:
            findings.append({"checkId": "policy/network-private-access-enabled"})
    exposure = ((rules.get("gateway") or {}).get("exposure") or {})
    if exposure.get("allowNonLoopbackBind") is False:
        bind = (config.get("gateway") or {}).get("bind", "loopback")
        allowed_binds = {
            item.lower() for item in (exposure.get("allowBinds") or []) if isinstance(item, str)
        }
        if not isinstance(bind, str) or (
            bind.lower() not in LOOPBACK_BINDS and bind.lower() not in allowed_binds
        ):
            findings.append({"checkId": "policy/gateway-non-loopback-bind", "bind": bind})
    provider_rules = ((rules.get("models") or {}).get("providers") or {})
    allow = set(provider_rules.get("allow") or [])
    denied = set(provider_rules.get("deny") or [])
    catalog = set(provider_rules.get("approvedCatalogProviders") or [])
    providers = (config.get("models") or {}).get("providers") or {}
    if isinstance(providers, dict):
        for provider in providers:
            token = str(provider).lower()
            if token in denied or (token not in allow and token not in catalog):
                findings.append({
                    "checkId": "policy/models-denied-provider" if token in denied else "policy/models-unapproved-provider",
                    "provider": token,
                })
    model = ((config.get("agents") or {}).get("defaults") or {}).get("model") or {}
    refs = []
    if isinstance(model, dict):
        if isinstance(model.get("primary"), str):
            refs.append(model["primary"])
        if isinstance(model.get("fallbacks"), list):
            refs.extend(item for item in model["fallbacks"] if isinstance(item, str))
    for ref in refs:
        token = provider_token(ref)
        if token in denied or token not in allow:
            findings.append({
                "checkId": "policy/models-denied-provider" if token in denied else "policy/models-unapproved-provider",
                "model": ref,
            })
    if "exec" in (((rules.get("secrets") or {}).get("denySources")) or []):
        secret_providers = (config.get("secrets") or {}).get("providers") or {}
        if isinstance(secret_providers, dict):
            for name, spec in secret_providers.items():
                if isinstance(spec, dict) and spec.get("source") == "exec":
                    findings.append({"checkId": "policy/secrets-denied-provider-source", "provider": name})
    return findings


def report(profile):
    return {
        "ok": True,
        "phase": 3,
        "baseline": profile["baseline"],
        "plugins": [PLUGIN],
        "bridge": profile["bridge"]["id"],
        "stages": list(STAGES),
        "writes": 0,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Validate the Phase 3 policy profile.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    check = subcommands.add_parser("check")
    check.add_argument("--profile", type=Path)
    overlay = subcommands.add_parser("overlay")
    overlay.add_argument("--root", type=Path, required=True)
    overlay.add_argument("--output", default="phase3-policy-overlay.json")
    overlay.add_argument("--profile", type=Path)
    subcommands.add_parser("path")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.command == "path":
            target = policy_state_path()
            print(json.dumps({"ok": True, "path": str(target), "writes": 0}))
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
