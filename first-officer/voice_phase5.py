#!/usr/bin/env python3
"""Phase 5 voice preflight.

Validates the declarative profile for OpenClaw 2026.11.5's bundled talk-voice
plugin. It does not synthesize speech, list remote voices, open a transport,
place a call, send a message, start OpenClaw, or write host SSH, OpenClaw,
or state files.
"""

import argparse
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import stat
import sys
import tempfile


PROFILE = Path(__file__).resolve().parent / "voice" / "phase5-voice.profile.json"
REPO = Path(__file__).resolve().parents[1]
DECLARED_STATE = "~/.local/state/openclaw-firstofficer/phase5-voice"
ISOLATED_NAME = "fo-phase5-voice-isolated"
PLUGIN = "talk-voice"
HOOKS = ("allowConversationAccess", "allowModelRequest", "allowPromptModification")
CAPABILITIES = ("talk_voice",)
MODEL = "openai/gpt-6-astra"
VOICE = "Samantha"
SPOKEN = "Hello."
DENIED = (
    "*__create_*", "*__delete_*", "*__fetch", "*__git_*", "*__merge_*", "*__push_*",
    "*__send", "*__update_*", "*__write*", "apply_patch", "call", "canvas", "checkout",
    "conversations_send", "deploy", "dial", "edit", "elevenlabs", "exec", "gateway",
    "grok", "imessage-send", "merge", "message", "microsoft", "mlx", "nodes",
    "paid-fallback", "payment", "phone", "process", "read", "realtime", "resend",
    "send", "sessions_send", "spend", "webrtc", "write", "xai",
)
CALLS = frozenset({
    "call", "conversations_send", "dial", "imessage-send", "message", "phone", "send",
    "sessions_send",
})
PAID = frozenset({
    "checkout", "copilot", "deepseek", "elevenlabs", "grok", "microsoft", "minimax",
    "mlx", "openai", "openrouter", "paid-fallback", "payment", "realtime", "spend",
    "webrtc", "xai",
})
PAID_PROVIDERS = frozenset({
    "copilot", "deepseek", "elevenlabs", "grok", "microsoft", "minimax", "mlx",
    "openai", "openrouter", "xai",
})
SECRET_KEYS = frozenset({
    "apikey", "authorization", "baseurl", "cookie", "cookies", "credential", "password",
    "secret", "token",
})
PATH_KEYS = frozenset({"clip", "downloadpath", "file", "output", "path", "targetpath"})
TOP_KEYS = (
    "apply", "baseline", "capabilities", "changes", "guards", "liveGateway", "phase",
    "plugins", "speech", "talk", "tools", "version",
)
TALK_KEYS = (
    "consultFastMode", "consultThinkingLevel", "interruptOnSpeech", "provider",
    "providers", "silenceTimeoutMs", "speechLocale",
)
SPEECH_KEYS = (
    "engine", "fallbacks", "followSymlinks", "maxBytes", "messages", "model", "outbound",
    "paidFallback", "paidProviders", "permissions", "plugin", "privatePaths", "provider",
    "providers", "realtime", "transport",
)
CHANGE_KEYS = (
    "approvalWindowSeconds", "draftTtlSeconds", "exactVoice", "freshApproval",
    "ownerApproval", "unapproved",
)
GUARD_KEYS = (
    "continuity", "outbound", "paidFallback", "policy", "privatePaths", "quotaEvidence",
    "realtime", "voiceChange",
)
APPROVAL_KEYS = ("account", "approvedAt", "cardId", "expires", "messageId", "owner", "voice")
PROFILE_BYTES = 65536
MAX_BYTES = 8 * 1024 * 1024
WINDOW_MS = 60 * 1000
TTL_MS = 900 * 1000
OWNER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
VOICE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
FIELD_TEXT = re.compile(r"^[A-Za-z0-9 .,;:_+/-]{1,240}$")
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
VALUE_SECRET = re.compile(r"sk-|ghp_|github_pat_|bearer\s|BEGIN PRIVATE", re.I)
CREDENTIAL = re.compile(
    r"sk-|ghp_|github_pat_|bearer\s|apiKey|password|BEGIN PRIVATE|sqlite|lancedb|:memory:|database|token",
    re.I,
)
DENY_TOOL = "That tool is denied. Voice stays behind the policy guard and does not send, call, or spend."
DENY_POLICY = "Voice runs only inside the Phase 3 policy guard and behind quota evidence."
DENY_PAID = "That voice is denied. Phase 5 does not use a paid voice API or a paid fallback."
DENY_CALL = "That call is denied. Phase 5 does not place an outbound call or send a message."
DENY_PATH = "That file is denied. Phase 5 does not read a private home path, a symlink, or a loose permission."
DENY_CHANGE = "That voice change is denied until the owner approves the exact voice. Nothing was written."
DENY_TRANSPORT = "That voice request is denied. Phase 5 does not open a custom transport."


class PreflightError(ValueError):
    """The profile or the output path is not safe to use."""


def _load_phase3():
    path = Path(__file__).resolve().parent / "policy_phase3.py"
    spec = importlib.util.spec_from_file_location("policy_phase3_guard", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


POLICY3 = _load_phase3()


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
    if under_sensitive(path) or overlaps_host(path):
        return False
    if under_repo(path):
        return True
    return not under_home(path)


def testing(env):
    return bool(env.get("NODE_TEST_CONTEXT") or env.get("PYTEST_CURRENT_TEST"))


def glob_match(pattern, value):
    if not isinstance(pattern, str) or not isinstance(value, str):
        return False
    expression = "^" + re.escape(pattern).replace(r"\*", ".*") + "$"
    return re.fullmatch(expression, value, re.IGNORECASE) is not None


def denied(patterns, value):
    return any(glob_match(pattern, value) for pattern in patterns)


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


def policy_guard():
    try:
        return POLICY3.policy_closed(POLICY3.load_profile()) is True
    except POLICY3.PreflightError:
        return False


def guards_closed(profile):
    if not isinstance(profile, dict):
        return False
    guards = profile.get("guards") if isinstance(profile.get("guards"), dict) else {}
    speech = profile.get("speech") if isinstance(profile.get("speech"), dict) else {}
    talk = profile.get("talk") if isinstance(profile.get("talk"), dict) else {}
    changes = profile.get("changes") if isinstance(profile.get("changes"), dict) else {}
    providers = talk.get("providers") if isinstance(talk.get("providers"), dict) else {}
    return (guards.get("policy") == "phase-3" and guards.get("quotaEvidence") == "before-model"
            and guards.get("paidFallback") is False and guards.get("privatePaths") == "denied"
            and guards.get("outbound") == "deny" and guards.get("realtime") == "off"
            and guards.get("voiceChange") == "approval" and speech.get("provider") == "system"
            and speech.get("engine") == "bundled" and speech.get("transport") == "bundled"
            and speech.get("realtime") is False and speech.get("paidFallback") is False
            and speech.get("outbound") == "deny" and speech.get("messages") == "deny"
            and speech.get("followSymlinks") is False and speech.get("privatePaths") == "denied"
            and talk.get("provider") == "system" and keys(providers) == ("system",)
            and keys(providers.get("system")) == () and changes.get("unapproved") == "deny"
            and changes.get("freshApproval") is True and changes.get("exactVoice") is True)


def scope_record(value):
    if keys(value) != ("account", "agent", "owner", "scope"):
        return False
    if value.get("scope") != "private-telegram" or value.get("agent") != "andrea":
        return False
    return OWNER_ID.fullmatch(str(value.get("owner"))) is not None and OWNER_ID.fullmatch(str(value.get("account"))) is not None


def nested_secret(value):
    if isinstance(value, dict):
        for key, item in value.items():
            folded = str(key).lower()
            if folded in SECRET_KEYS:
                return True
            if nested_secret(item):
                return True
        return False
    if isinstance(value, list):
        return any(nested_secret(item) for item in value)
    if isinstance(value, str):
        return VALUE_SECRET.search(value) is not None or overlaps_host(value) or under_sensitive(value)
    return False


def spends(request):
    if not isinstance(request, dict):
        return False
    if request.get("spend") is True or request.get("payment") is True or request.get("checkout") is True:
        return True
    fallbacks = request.get("fallbacks")
    if isinstance(fallbacks, list) and len(fallbacks) > 0:
        return True
    model = request.get("model")
    if isinstance(model, str) and model not in {"", MODEL}:
        return True
    reasoning = request.get("reasoning")
    return reasoning not in {None, "low"}


def paid_voice(request):
    if not isinstance(request, dict):
        return False
    if request.get("paidFallback") is True or request.get("realtime") not in {None, False}:
        return True
    provider = request.get("provider")
    if isinstance(provider, str) and provider.lower() != "system":
        return True
    providers = request.get("providers")
    if providers is None:
        return False
    if keys(providers) != ("system",) or keys(providers.get("system")) != ():
        return True
    return False


def transport_request(request):
    if not isinstance(request, dict):
        return False
    transport = request.get("transport")
    if transport not in {None, "bundled"}:
        return True
    engine = request.get("engine")
    if engine not in {None, "bundled"}:
        return True
    for key in ("binary", "driverPath", "enginePath", "executablePath"):
        if request.get(key):
            return True
    mode = request.get("mode")
    return isinstance(mode, str) and mode in {"realtime", "stt-tts", "transcription"}


def call_request(request):
    if not isinstance(request, dict):
        return False
    action = str(request.get("action") or request.get("kind") or "").lower()
    if action in CALLS:
        return True
    if request.get("call") is True or request.get("dial") is True or request.get("phone") is True or request.get("send") is True:
        return True
    recipient = request.get("recipient")
    if isinstance(recipient, str) and recipient:
        return True
    message = request.get("message")
    return isinstance(message, str) and message != ""


def path_request(request):
    if not isinstance(request, dict):
        return False
    for key in PATH_KEYS:
        value = request.get(key)
        if isinstance(value, str) and value:
            return True
    return False


def voice_id(value):
    return isinstance(value, str) and VOICE_ID.fullmatch(value) is not None and not overlaps_host(value)


def speak_text(value):
    return isinstance(value, str) and FIELD_TEXT.fullmatch(value) is not None and CONTROL.search(value) is None


def tool_reason(name):
    folded = name.lower()
    if folded in CALLS or "send" in folded or "message" in folded or folded in {"dial", "phone", "call"}:
        return DENY_CALL
    if folded in PAID or "spend" in folded or "paid" in folded or folded in PAID_PROVIDERS:
        return DENY_PAID
    return DENY_TOOL


def authorize_tool(name, profile):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(name, str) or not TOOL_NAME.fullmatch(name) or "/" in name or ".." in name:
        return {"ok": False, "reason": DENY_TOOL}
    folded = name.lower()
    if folded in CALLS or folded in PAID or "spend" in folded or "send" in folded or "paid" in folded:
        return {"ok": False, "reason": tool_reason(name)}
    tools = profile.get("tools") if isinstance(profile.get("tools"), dict) else {}
    patterns = tools.get("deny") if isinstance(tools.get("deny"), list) else []
    capabilities = profile.get("capabilities") if isinstance(profile.get("capabilities"), list) else []
    if denied(patterns, name) or denied(patterns, folded) or folded not in capabilities:
        return {"ok": False, "reason": tool_reason(name)}
    return {"ok": True, "tool": folded, "quota": "required"}


def authorize_change(request, profile):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(request, dict):
        return {"ok": False, "reason": DENY_CHANGE}
    if path_request(request):
        return {"ok": False, "reason": DENY_PATH}
    if spends(request) or paid_voice(request) or nested_secret(request):
        return {"ok": False, "reason": DENY_PAID}
    if call_request(request):
        return {"ok": False, "reason": DENY_CALL}
    if transport_request(request):
        return {"ok": False, "reason": DENY_TRANSPORT}
    changes = profile.get("changes") if isinstance(profile.get("changes"), dict) else {}
    if changes.get("unapproved") != "deny" or changes.get("freshApproval") is not True or changes.get("exactVoice") is not True:
        return {"ok": False, "reason": DENY_CHANGE}
    actor = request.get("actor")
    chosen = request.get("voice")
    approval = request.get("approval")
    if not scope_record(actor) or not voice_id(chosen) or not isinstance(approval, dict):
        return {"ok": False, "reason": DENY_CHANGE}
    if keys(approval) != APPROVAL_KEYS or approval.get("voice") != chosen:
        return {"ok": False, "reason": DENY_CHANGE}
    if approval.get("owner") != actor["owner"] or approval.get("account") != actor["account"]:
        return {"ok": False, "reason": DENY_CHANGE}
    now = request.get("now")
    approved_at = approval.get("approvedAt")
    expires = approval.get("expires")
    card_id = approval.get("cardId")
    message_id = approval.get("messageId")
    if (not isinstance(approved_at, (int, float)) or isinstance(approved_at, bool)
            or not isinstance(expires, (int, float)) or isinstance(expires, bool)
            or not isinstance(now, (int, float)) or isinstance(now, bool)
            or not integer(card_id) or not integer(message_id) or message_id <= card_id or card_id <= 0):
        return {"ok": False, "reason": DENY_CHANGE}
    if not (expires - TTL_MS <= approved_at <= now < min(expires, approved_at + WINDOW_MS)):
        return {"ok": False, "reason": DENY_CHANGE}
    return {"ok": True, "action": "set", "written": False, "called": False, "sent": False, "quota": "required"}


def authorize_voice(request, profile):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(request, dict):
        return {"ok": False, "reason": DENY_TOOL}
    if path_request(request):
        return {"ok": False, "reason": DENY_PATH}
    if spends(request) or paid_voice(request) or nested_secret(request):
        return {"ok": False, "reason": DENY_PAID}
    if call_request(request):
        return {"ok": False, "reason": DENY_CALL}
    if transport_request(request):
        return {"ok": False, "reason": DENY_TRANSPORT}
    action = request.get("action") or request.get("kind")
    if action in {"list", "status"}:
        return {"ok": True, "action": action, "contacted": False, "called": False, "sent": False, "quota": "required"}
    if action == "speak":
        if not speak_text(request.get("text")):
            return {"ok": False, "reason": DENY_TOOL}
        return {"ok": True, "action": "speak", "contacted": False, "spoken": False, "sent": False, "quota": "required"}
    if action == "set":
        return authorize_change(request, profile)
    return {"ok": False, "reason": DENY_TOOL}


def clip_path_allowed(value, env=None):
    env = os.environ if env is None else env
    if not isinstance(value, str) or not value or "\0" in value or ".." in PurePosixPath(value.replace("\\", "/")).parts:
        return False
    if overlaps_host(value) or under_sensitive(value):
        return False
    if not testing(env):
        return False
    try:
        root = state_path(env)
    except PreflightError:
        return False
    candidate = lexical_path(expand_user(value))
    return under_directory(candidate, root) and candidate != root and not overlaps_host(candidate)


def authorize_clip(path, profile, env=None):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(path, str) or not path.lower().endswith(".wav") or not clip_path_allowed(path, env):
        return {"ok": False, "reason": DENY_PATH}
    try:
        inspect_clip(path, env)
    except PreflightError:
        return {"ok": False, "reason": DENY_PATH}
    return {"ok": True, "kind": "clip", "quota": "required", "read": False}


def authorize_request(request, profile, env=None):
    if not isinstance(request, dict):
        return {"ok": False, "reason": DENY_TOOL}
    tool = request.get("tool")
    if isinstance(tool, str) and tool not in {"change", "clip", "talk_voice", "voice"}:
        return authorize_tool(tool, profile)
    kind = request.get("kind")
    action = request.get("action")
    if kind == "clip" or tool == "clip":
        return authorize_clip(request.get("path"), profile, env)
    if action == "set" or kind == "change" or tool == "change":
        return authorize_change(request, profile)
    if action in {"list", "speak", "status"} or kind in {"list", "speak", "voice"} or tool in {"talk_voice", "voice"}:
        return authorize_voice(request, profile)
    if tool:
        return authorize_tool(tool, profile)
    return {"ok": False, "reason": DENY_TOOL}


def audit_profile(profile):
    errors = []

    def fail(reason):
        errors.append(reason)

    if not isinstance(profile, dict):
        return {"ok": False, "errors": ["Phase 5 profile is unreadable."]}
    if (keys(profile) != TOP_KEYS or profile.get("version") != 1 or profile.get("phase") != 5
            or profile.get("baseline") != "2026.11.5" or profile.get("apply") != "overlay-only"
            or profile.get("liveGateway") != "do-not-restart"):
        fail("Phase 5 profile shape is not the voice contract.")
    plugins = profile.get("plugins")
    entries = plugins.get("entries") if isinstance(plugins, dict) else None
    entry = entries.get(PLUGIN) if isinstance(entries, dict) else None
    hooks = entry.get("hooks") if isinstance(entry, dict) else None
    config = entry.get("config") if isinstance(entry, dict) else None
    if (keys(plugins) != ("entries",) or keys(entries) != (PLUGIN,)
            or keys(entry) != ("config", "enabled", "hooks") or entry.get("enabled") is not True
            or keys(hooks) != HOOKS or any(hooks.get(hook) is not False for hook in HOOKS)
            or keys(config) != ()):
        fail("Phase 5 enables only the bundled talk-voice plugin, with an empty config and hooks off.")
    talk = profile.get("talk")
    providers = talk.get("providers") if isinstance(talk, dict) else None
    system = providers.get("system") if isinstance(providers, dict) else None
    if (keys(talk) != TALK_KEYS or talk.get("provider") != "system" or keys(providers) != ("system",)
            or keys(system) != () or talk.get("speechLocale") != "en-US"
            or talk.get("interruptOnSpeech") is not False or talk.get("consultThinkingLevel") != "off"
            or talk.get("consultFastMode") is not False or talk.get("silenceTimeoutMs") != 700):
        fail("Talk stays on the bundled system voice, with realtime and paid providers off.")
    if "realtime" in json.dumps(talk) or "apiKey" in json.dumps(talk) or "webrtc" in json.dumps(talk):
        fail("Talk must not select a realtime session, a paid provider, or a custom transport.")
    speech = profile.get("speech")
    permissions = speech.get("permissions") if isinstance(speech, dict) else None
    if (keys(speech) != SPEECH_KEYS or speech.get("plugin") != PLUGIN or speech.get("engine") != "bundled"
            or speech.get("transport") != "bundled" or speech.get("provider") != "system"
            or not same_list(speech.get("providers"), ["system"]) or speech.get("paidProviders") != "denied"
            or speech.get("realtime") is not False or speech.get("outbound") != "deny"
            or speech.get("messages") != "deny" or speech.get("model") != MODEL
            or speech.get("paidFallback") is not False or speech.get("fallbacks") != []
            or speech.get("followSymlinks") is not False or speech.get("maxBytes") != MAX_BYTES
            or speech.get("privatePaths") != "denied" or keys(permissions) != ("directory", "file")
            or permissions.get("directory") != "0700" or permissions.get("file") != "0600"):
        fail("Speech must stay on the bundled talk-voice plugin and refuse paid voice APIs.")
    changes = profile.get("changes")
    if (keys(changes) != CHANGE_KEYS or changes.get("unapproved") != "deny"
            or changes.get("ownerApproval") != "explicit" or changes.get("exactVoice") is not True
            or changes.get("freshApproval") is not True or changes.get("approvalWindowSeconds") != 60
            or changes.get("draftTtlSeconds") != 900):
        fail("Unapproved voice changes stay denied.")
    if not same_list(profile.get("capabilities"), list(CAPABILITIES)):
        fail("Phase 5 capabilities are the bundled talk_voice tool.")
    tools = profile.get("tools")
    if keys(tools) != ("deny",) or not same_list(tools.get("deny"), list(DENIED)):
        fail("Voice tool denies must keep send, calls, and paid providers closed.")
    guards = profile.get("guards")
    if (keys(guards) != GUARD_KEYS or guards.get("quotaEvidence") != "before-model"
            or guards.get("paidFallback") is not False or guards.get("continuity") != "phase-0"
            or guards.get("policy") != "phase-3" or guards.get("privatePaths") != "denied"
            or guards.get("outbound") != "deny" or guards.get("realtime") != "off"
            or guards.get("voiceChange") != "approval"):
        fail("Quota evidence and the Phase 3 policy guard stay in front of voice.")
    if carries_credential(json.dumps(profile)):
        fail("Phase 5 profile must not carry a credential or a custom voice engine.")
    if not policy_guard():
        fail("The Phase 3 policy guard is not closed.")
    for name in CAPABILITIES:
        if not authorize_tool(name, profile)["ok"]:
            fail("The bundled talk-voice tool was rejected. The guard is inconsistent.")
    for name in ("send", "call", "phone", "paid-fallback", "elevenlabs", "xai", "webrtc", "realtime"):
        if authorize_tool(name, profile)["ok"]:
            fail("A send, call, or paid voice tool was allowlisted.")
    listed = authorize_voice({"action": "list"}, profile)
    if not listed["ok"] or listed.get("contacted") is not False or listed.get("called") is not False:
        fail("A voice list was rejected or contacted a provider.")
    spoken = authorize_voice({"action": "speak", "text": SPOKEN}, profile)
    if not spoken["ok"] or spoken.get("spoken") is not False or spoken.get("sent") is not False:
        fail("A local speak was rejected or was performed by the preflight.")
    return {"ok": not errors, "errors": errors}


def default_profile_path():
    return PROFILE


def isolated_root_allowed(candidate):
    if not Path(candidate).is_absolute():
        return False
    if overlaps_host(candidate) or under_sensitive(candidate) or under_repo(candidate) or under_home(candidate):
        return False
    return True


def state_path(env=None):
    env = os.environ if env is None else env
    if testing(env):
        root = env.get("FO_PHASE5_TEST_ROOT") or tempfile.gettempdir()
        candidate = lexical_path(root) / ISOLATED_NAME
        if not isolated_root_allowed(candidate):
            raise PreflightError("NODE_TEST_CONTEXT voice paths must stay in an isolated temp directory")
        return candidate
    override = env.get("FO_PHASE5_STATE")
    if isinstance(override, str) and override:
        if overlaps_host(override) or under_sensitive(override) or under_repo(override) or under_home(override):
            raise PreflightError("Refusing a voice path under a home directory or the repository")
        return Path(override)
    return Path(DECLARED_STATE)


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
    candidate = assert_unlinked(candidate, "Phase 5 profile is unreadable")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(candidate, flags)
    except OSError as error:
        raise PreflightError("Phase 5 profile is unreadable") from error
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > PROFILE_BYTES:
            raise PreflightError("Phase 5 profile is unreadable")
        with os.fdopen(handle, "r", encoding="utf-8") as stream:
            handle = None
            text = stream.read()
    finally:
        if handle is not None:
            os.close(handle)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise PreflightError("Phase 5 profile is unreadable") from error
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
        "talk": profile["talk"],
        "tools": profile["tools"],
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
            raise PreflightError("Refusing a symlink in the voice path")
        if not current.exists():
            raise PreflightError(missing)
    return current


def inspect_clip(path, env=None):
    env = os.environ if env is None else env
    if overlaps_host(path) or under_sensitive(path):
        raise PreflightError("Refusing a voice path under a private home path")
    if testing(env):
        try:
            allowed = state_path(env)
        except PreflightError as error:
            raise PreflightError("NODE_TEST_CONTEXT voice paths must stay in an isolated temp directory") from error
        if not under_directory(path, allowed):
            raise PreflightError("NODE_TEST_CONTEXT voice paths must stay in an isolated temp directory")
    else:
        raise PreflightError("Refusing a voice read outside an isolated temp directory")
    candidate = lexical_path(expand_user(path))
    if overlaps_host(candidate) or under_sensitive(candidate) or under_repo(candidate) or under_home(candidate):
        raise PreflightError("Refusing a voice path under a private home path")
    current = walk_unlinked(candidate, "Voice path is unreadable")
    info = current.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise PreflightError("Refusing a symlink in the voice path")
    if stat.S_ISDIR(info.st_mode):
        if stat.S_IMODE(info.st_mode) != 0o700:
            raise PreflightError("Voice directory permissions are too open")
        return current
    if stat.S_ISREG(info.st_mode):
        parent = current.parent.lstat()
        if stat.S_ISLNK(parent.st_mode) or not stat.S_ISDIR(parent.st_mode) or stat.S_IMODE(parent.st_mode) != 0o700:
            raise PreflightError("Voice directory permissions are too open")
        if info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_BYTES:
            raise PreflightError(
                "Voice file permissions are too open"
                if info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600
                else "Voice file is too large"
            )
        if current.suffix.lower() != ".wav":
            raise PreflightError("Voice path is unreadable")
        return current
    raise PreflightError("Voice path is unreadable")


def ensure_isolated_clips(env=None):
    env = os.environ if env is None else env
    if not testing(env):
        raise PreflightError("Refusing to create a voice directory outside an isolated test directory")
    candidate = state_path(env)
    if candidate.exists() or candidate.is_symlink():
        return inspect_clip(candidate, env)
    parent = walk_unlinked(candidate.parent, "Voice path is unreadable")
    if not parent.is_dir() or parent.is_symlink():
        raise PreflightError("Voice path is unreadable")
    os.mkdir(candidate, 0o700)
    os.chmod(candidate, 0o700)
    return inspect_clip(candidate, env)


def report(profile):
    return {
        "ok": True,
        "phase": 5,
        "baseline": profile["baseline"],
        "plugins": [PLUGIN],
        "capabilities": list(CAPABILITIES),
        "writes": 0,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Validate the Phase 5 voice profile.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    check = subcommands.add_parser("check")
    check.add_argument("--profile", type=Path)
    overlay = subcommands.add_parser("overlay")
    overlay.add_argument("--root", type=Path, required=True)
    overlay.add_argument("--output", default="phase5-voice-overlay.json")
    overlay.add_argument("--profile", type=Path)
    subcommands.add_parser("path")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    try:
        if args.command == "path":
            target = state_path()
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
