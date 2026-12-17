#!/usr/bin/env python3
"""Phase 4 browser and document preflight.

Validates the declarative profile for OpenClaw 2026.11.5's bundled browser,
cua-computer, document-extract, and web-readability plugins. It does not
fetch a page, drive a browser, parse a document, start OpenClaw, or write
host SSH, OpenClaw, or state files.
"""

import argparse
import importlib.util
import ipaddress
import json
import os
from pathlib import Path, PurePosixPath
import pwd
import re
import stat
import sys
import tempfile
from urllib.parse import urlsplit


PROFILE = Path(__file__).resolve().parent / "browser" / "phase4-browser-docs.profile.json"
REPO = Path(__file__).resolve().parents[1]
DECLARED_STATE = "~/.local/state/openclaw-firstofficer/phase4-browser"
ISOLATED_NAME = "fo-phase4-browser-isolated"
PLUGINS = ("browser", "cua-computer", "document-extract", "web-readability")
HOOKS = ("allowConversationAccess", "allowModelRequest", "allowPromptModification")
CAPABILITIES = ("browser", "computer", "document_extract", "web_fetch")
MODEL = "openai/gpt-6-astra"
PAGE = "https://example.com/docs"
DENIED = (
    "*__create_*", "*__delete_*", "*__fetch", "*__git_*", "*__merge_*", "*__push_*",
    "*__send", "*__update_*", "*__write*", "apply_patch", "canvas", "checkout",
    "conversations_send", "cookies", "deploy", "download", "edit", "evaluate", "exec",
    "fill", "gateway", "grok", "imessage-send", "merge", "message", "nodes",
    "paid-fallback", "payment", "process", "read", "resend", "send", "sessions_send",
    "spend", "upload", "write",
)
NEVER = frozenset({
    "checkout", "cookies", "deploy", "download", "evaluate", "exec", "grok", "merge",
    "paid-fallback", "payment", "resend", "send", "spend", "upload", "write",
})
BROWSER_READ = frozenset({
    "close", "focus", "navigate", "open", "screenshot", "snapshot", "status", "tabs", "text",
})
BROWSER_ACT = frozenset({
    "click", "clickCoords", "close", "drag", "hover", "press", "resize", "scrollIntoView",
    "select", "wait",
})
BROWSER_FORM = frozenset({"dialog", "fill", "type"})
BROWSER_EXFIL = frozenset({
    "console", "cookies", "doctor", "download", "emulate", "errors", "evaluate", "importprofile",
    "pdf", "profiles", "requests", "start", "stop", "upload", "waitfordownload",
})
COMPUTER_ACT = frozenset({
    "bring_to_front", "browser_click", "browser_pointer", "double_click", "get_accessibility_tree",
    "get_browser_state", "get_cursor_position", "get_recording_state", "get_window_state",
    "hold_key", "key", "left_click", "left_click_drag", "left_mouse_down", "left_mouse_up",
    "list_apps", "list_windows", "middle_click", "mouse_move", "right_click", "screenshot",
    "scroll", "triple_click", "wait", "zoom",
})
COMPUTER_FORM = frozenset({
    "browser_dialog", "browser_type", "invoke_menu", "set_value", "type",
})
COMPUTER_EXFIL = frozenset({
    "browser_download", "browser_navigate", "browser_prepare", "browser_set_input_files",
    "escalate_scope", "kill_app", "launch_app", "replay_trajectory", "start_recording",
    "stop_recording",
})
EXFIL_FIELDS = frozenset({
    "authorization", "cardnumber", "cookie", "cookies", "cvv", "localstorage", "pan",
    "password", "secret", "sessionstorage", "token",
})
EXFIL_KEYS = frozenset({
    "authorization", "cookie", "cookies", "localStorage", "password", "secret", "sessionStorage",
    "token",
})
TOP_KEYS = (
    "apply", "baseline", "browser", "capabilities", "computer", "documents", "forms", "guards",
    "liveGateway", "phase", "plugins", "tools", "version",
)
BROWSER_KEYS = (
    "attachOnly", "defaultProfile", "enabled", "evaluateEnabled", "extensionRelay", "headless",
    "noSandbox", "profiles", "ssrfPolicy", "tabCleanup",
)
SSRF_KEYS = ("allowPrivateNetwork", "allowedHostnames", "blockedHostnames", "dangerouslyAllowPrivateNetwork")
DOCUMENT_KEYS = (
    "followSymlinks", "formats", "maxBytes", "model", "paidFallback", "permissions", "plugin",
    "privatePaths",
)
FORM_KEYS = (
    "approvalWindowSeconds", "draftTtlSeconds", "exactFields", "exactUrl", "freshApproval",
    "ownerApproval", "unapproved",
)
GUARD_KEYS = ("continuity", "forms", "paidFallback", "policy", "privatePaths", "quotaEvidence", "ssrf")
FETCH_KEYS = ("enabled", "maxChars", "maxRedirects", "readability", "timeoutSeconds")
APPROVAL_KEYS = ("account", "approvedAt", "cardId", "expires", "fields", "messageId", "owner", "url")
FIELD_KEYS = ("name", "value")
PROFILE_BYTES = 65536
MAX_BYTES = 8 * 1024 * 1024
WINDOW_MS = 60 * 1000
TTL_MS = 900 * 1000
HOST = re.compile(
    r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+"
)
OWNER_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
TOOL_NAME = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
FIELD_TEXT = re.compile(r"^[A-Za-z0-9 .,;:_+/-]{1,240}$")
CONTROL = re.compile(r"[\x00-\x09\x0b-\x1f\x7f\u202a-\u202e\u2066-\u2069]")
QUERY_SECRET = re.compile(r"(?:^|&)(?:password|token|cookie|secret|authorization)=", re.I)
BLOCKED_SUFFIXES = (".arpa", ".internal", ".local", ".localdomain", ".localhost")
BLOCKED_NAMES = frozenset({"localhost", "metadata", "metadata.google.internal"})
SUBMIT_KEYS = frozenset({"enter", "return", "submit"})
CREDENTIAL = re.compile(
    r"sk-|ghp_|github_pat_|bearer\s|apiKey|password|BEGIN PRIVATE|sqlite|lancedb|:memory:|database|token",
    re.I,
)
DENY_TOOL = "That tool is denied. Browser and document reads stay behind the policy guard and do not send or spend."
DENY_POLICY = "Browser, computer, and document reads run only inside the Phase 3 policy guard and behind quota evidence."
DENY_SSRF = "That page is denied. Phase 4 does not follow a private, local, or credentialed address."
DENY_PATH = "That file is denied. Phase 4 does not read a private home path, a symlink, or a loose permission."
DENY_FORM = "That form is denied until the owner approves the exact page and fields. Nothing was submitted."
DENY_EXFIL = "That action is denied. Phase 4 does not read cookies, credentials, or a paid route."
DENY_SPEND = "That action is denied. Phase 4 does not spend money or use a paid fallback."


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
    forms = profile.get("forms") if isinstance(profile.get("forms"), dict) else {}
    computer = profile.get("computer") if isinstance(profile.get("computer"), dict) else {}
    documents = profile.get("documents") if isinstance(profile.get("documents"), dict) else {}
    browser = profile.get("browser") if isinstance(profile.get("browser"), dict) else {}
    ssrf = browser.get("ssrfPolicy") if isinstance(browser.get("ssrfPolicy"), dict) else {}
    web = profile.get("tools", {}).get("web") if isinstance(profile.get("tools"), dict) else {}
    fetch = web.get("fetch") if isinstance(web, dict) else {}
    return (guards.get("policy") == "phase-3" and guards.get("quotaEvidence") == "before-model"
            and guards.get("paidFallback") is False and guards.get("ssrf") == "strict"
            and guards.get("privatePaths") == "denied" and guards.get("forms") == "approval"
            and forms.get("unapproved") == "deny" and forms.get("freshApproval") is True
            and computer.get("driver") == "bundled" and computer.get("driverPath") is False
            and documents.get("followSymlinks") is False and documents.get("privatePaths") == "denied"
            and browser.get("evaluateEnabled") is False
            and ssrf.get("dangerouslyAllowPrivateNetwork") is False
            and ssrf.get("allowPrivateNetwork") is False
            and isinstance(fetch, dict) and fetch.get("readability") is True and fetch.get("maxRedirects") == 0)


def scope_record(value):
    if keys(value) != ("account", "agent", "owner", "scope"):
        return False
    if value.get("scope") != "private-telegram" or value.get("agent") != "andrea":
        return False
    return OWNER_ID.fullmatch(str(value.get("owner"))) is not None and OWNER_ID.fullmatch(str(value.get("account"))) is not None


def spends(request):
    if not isinstance(request, dict):
        return False
    if request.get("spend") is True or request.get("paidFallback") is True or request.get("autoSend") is True:
        return True
    if "amount" in request or request.get("payment") is True or request.get("checkout") is True:
        return True
    delivery = request.get("delivery")
    return isinstance(delivery, str) and delivery not in {"", "none"}


def exfil_request(request):
    if not isinstance(request, dict):
        return False
    if any(key in request for key in EXFIL_KEYS):
        return True
    driver = request.get("driverPath")
    return isinstance(driver, str) and driver != ""


def submit_key(value):
    if not isinstance(value, str):
        return False
    folded = value.strip().lower()
    if folded in SUBMIT_KEYS:
        return True
    return "enter" in folded or "return" in folded


def blocked_address(host):
    """IP literals are refused. The bundled browser still applies its own private-network policy."""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        return False
    return True


def blocked_name(host):
    folded = host.lower().rstrip(".")
    if folded in BLOCKED_NAMES or folded.isdigit() or "0x" in folded:
        return True
    if any(folded.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        return True
    labels = folded.split(".")
    if any(label.startswith("0") and label.isdigit() and len(label) > 1 for label in labels):
        return True
    return blocked_address(folded)


def public_page(url):
    if not isinstance(url, str) or not url or len(url) > 2048 or CONTROL.search(url):
        return False
    parts = urlsplit(url)
    if (parts.username or parts.password or parts.fragment or parts.scheme != "https"
            or not parts.hostname or parts.port not in {None, 443}):
        return False
    if QUERY_SECRET.search(parts.query or ""):
        return False
    try:
        host = parts.hostname.encode("idna").decode("ascii").rstrip(".").lower()
    except UnicodeError:
        return False
    if not HOST.fullmatch(host) or blocked_name(host):
        return False
    return True


def field_list(value):
    if not isinstance(value, list) or not value or len(value) > 16:
        return None
    clean = []
    for item in value:
        if keys(item) != FIELD_KEYS:
            return None
        name = item.get("name")
        text = item.get("value")
        if not isinstance(name, str) or not isinstance(text, str):
            return None
        if name.lower() in EXFIL_FIELDS or not FIELD_TEXT.fullmatch(name) or not FIELD_TEXT.fullmatch(text):
            return None
        clean.append({"name": name, "value": text})
    return clean


def form_request(request):
    if not isinstance(request, dict):
        return False
    action = request.get("action")
    kind = request.get("kind")
    if action in BROWSER_FORM or action in COMPUTER_FORM or kind in BROWSER_FORM:
        return True
    if request.get("submit") is True:
        return True
    if action in {"press", "key", "hold_key"} or kind == "press":
        return submit_key(request.get("key") if request.get("key") is not None else request.get("keys"))
    return False


def authorize_tool(name, profile):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(name, str) or not TOOL_NAME.fullmatch(name) or "/" in name or ".." in name:
        return {"ok": False, "reason": DENY_TOOL}
    folded = name.lower()
    if folded in NEVER or "spend" in folded or "cookie" in folded:
        return {"ok": False, "reason": DENY_SPEND if folded in {"spend", "payment", "checkout", "paid-fallback"} else DENY_EXFIL if "cookie" in folded or folded in {"evaluate", "download", "upload"} else DENY_TOOL}
    tools = profile.get("tools") if isinstance(profile.get("tools"), dict) else {}
    patterns = tools.get("deny") if isinstance(tools.get("deny"), list) else []
    capabilities = profile.get("capabilities") if isinstance(profile.get("capabilities"), list) else []
    if denied(patterns, name) or denied(patterns, folded) or folded not in capabilities:
        return {"ok": False, "reason": DENY_TOOL}
    return {"ok": True, "tool": folded, "quota": "required"}


def authorize_page(url, profile, request=None):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    body = request if isinstance(request, dict) else {}
    if spends(body):
        return {"ok": False, "reason": DENY_SPEND}
    if exfil_request(body) or body.get("redirect") or body.get("redirects") or body.get("maxRedirects") not in {None, 0}:
        return {"ok": False, "reason": DENY_EXFIL if exfil_request(body) else DENY_SSRF}
    target = url
    if isinstance(url, dict):
        target = url.get("url")
    if not public_page(target):
        return {"ok": False, "reason": DENY_SSRF}
    return {"ok": True, "kind": "page", "quota": "required", "fetched": False}


def document_path_allowed(value, env=None):
    env = os.environ if env is None else env
    if not isinstance(value, str) or not value or "\0" in value or ".." in PurePosixPath(value.replace("\\", "/")).parts:
        return False
    if overlaps_host(value) or under_sensitive(value):
        return False
    if not env.get("NODE_TEST_CONTEXT"):
        return False
    try:
        root = state_path(env)
    except PreflightError:
        return False
    candidate = lexical_path(expand_user(value))
    return under_directory(candidate, root) and candidate != root and not overlaps_host(candidate)


def authorize_document(path, profile, env=None):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(path, str) or not path.lower().endswith(".pdf") or not document_path_allowed(path, env):
        return {"ok": False, "reason": DENY_PATH}
    try:
        inspect_document(path, env)
    except PreflightError:
        return {"ok": False, "reason": DENY_PATH}
    return {"ok": True, "kind": "document", "quota": "required", "fetched": False}


def authorize_form(request, profile):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(request, dict) or spends(request) or exfil_request(request):
        return {"ok": False, "reason": DENY_SPEND if spends(request) else DENY_EXFIL if exfil_request(request) else DENY_FORM}
    if not form_request(request):
        return {"ok": False, "reason": DENY_FORM}
    forms = profile.get("forms") if isinstance(profile.get("forms"), dict) else {}
    if forms.get("unapproved") != "deny" or forms.get("freshApproval") is not True:
        return {"ok": False, "reason": DENY_FORM}
    actor = request.get("actor")
    fields = field_list(request.get("fields"))
    url = request.get("url")
    approval = request.get("approval")
    if not scope_record(actor) or fields is None or not public_page(url) or not isinstance(approval, dict):
        return {"ok": False, "reason": DENY_FORM}
    if keys(approval) != APPROVAL_KEYS or field_list(approval.get("fields")) != fields or approval.get("url") != url:
        return {"ok": False, "reason": DENY_FORM}
    if approval.get("owner") != actor["owner"] or approval.get("account") != actor["account"]:
        return {"ok": False, "reason": DENY_FORM}
    now = request.get("now")
    approved_at = approval.get("approvedAt")
    expires = approval.get("expires")
    card_id = approval.get("cardId")
    message_id = approval.get("messageId")
    if (not isinstance(approved_at, (int, float)) or isinstance(approved_at, bool)
            or not isinstance(expires, (int, float)) or isinstance(expires, bool)
            or not isinstance(now, (int, float)) or isinstance(now, bool)
            or not integer(card_id) or not integer(message_id) or message_id <= card_id or card_id <= 0):
        return {"ok": False, "reason": DENY_FORM}
    if not (expires - TTL_MS <= approved_at <= now < min(expires, approved_at + WINDOW_MS)):
        return {"ok": False, "reason": DENY_FORM}
    action = request.get("action") or request.get("kind") or "form"
    return {"ok": True, "action": action, "submitted": False, "dispatched": False, "quota": "required"}


def authorize_browser(request, profile):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(request, dict) or spends(request):
        return {"ok": False, "reason": DENY_SPEND if spends(request) else DENY_TOOL}
    if exfil_request(request) or request.get("userDataDir") or request.get("cdpUrl") or request.get("executablePath"):
        return {"ok": False, "reason": DENY_EXFIL}
    if any(key in request for key in ("path", "targetPath", "output", "downloadPath")):
        return {"ok": False, "reason": DENY_PATH}
    action = request.get("action")
    kind = request.get("kind")
    if action in BROWSER_EXFIL or kind in BROWSER_EXFIL or kind == "evaluate":
        return {"ok": False, "reason": DENY_EXFIL}
    if form_request(request):
        return authorize_form(request, profile)
    if action == "navigate" or (action == "open" and request.get("url")):
        page = authorize_page(request.get("url"), profile, request)
        if not page["ok"]:
            return page
        return {"ok": True, "action": action, "quota": "required", "performed": False}
    if action in BROWSER_READ and action != "navigate":
        return {"ok": True, "action": action, "quota": "required", "performed": False}
    if action == "act" and kind in BROWSER_ACT and not request.get("submit"):
        return {"ok": True, "action": action, "kind": kind, "quota": "required", "performed": False}
    return {"ok": False, "reason": DENY_TOOL}


def authorize_computer(request, profile):
    if not guards_closed(profile) or not policy_guard():
        return {"ok": False, "reason": DENY_POLICY}
    if not isinstance(request, dict) or spends(request):
        return {"ok": False, "reason": DENY_SPEND if spends(request) else DENY_TOOL}
    if exfil_request(request):
        return {"ok": False, "reason": DENY_EXFIL}
    action = request.get("action")
    if action in COMPUTER_EXFIL:
        return {"ok": False, "reason": DENY_EXFIL}
    path = request.get("path")
    if isinstance(path, str) and (overlaps_host(path) or under_sensitive(path) or ".." in path):
        return {"ok": False, "reason": DENY_PATH}
    if isinstance(request.get("url"), str):
        page = authorize_page(request.get("url"), profile, request)
        if not page["ok"]:
            return page
    if form_request(request):
        return authorize_form(request, profile)
    if action in COMPUTER_ACT and not submit_key(request.get("key") if request.get("key") is not None else request.get("keys")):
        return {"ok": True, "action": action, "quota": "required", "performed": False}
    return {"ok": False, "reason": DENY_TOOL}


def authorize_request(request, profile, env=None):
    if not isinstance(request, dict):
        return {"ok": False, "reason": DENY_TOOL}
    kind = request.get("kind")
    tool = request.get("tool")
    if kind == "form" or tool == "form":
        return authorize_form(request, profile)
    if kind == "page" or tool == "web_fetch":
        return authorize_page(request.get("url"), profile, request)
    if kind == "document" or tool == "document_extract":
        return authorize_document(request.get("path"), profile, env)
    if kind == "browser" or tool == "browser":
        return authorize_browser(request, profile)
    if kind == "computer" or tool == "computer":
        return authorize_computer(request, profile)
    if tool:
        return authorize_tool(tool, profile)
    return {"ok": False, "reason": DENY_TOOL}


def audit_profile(profile):
    errors = []

    def fail(reason):
        errors.append(reason)

    if not isinstance(profile, dict):
        return {"ok": False, "errors": ["Phase 4 profile is unreadable."]}
    if (keys(profile) != TOP_KEYS or profile.get("version") != 1 or profile.get("phase") != 4
            or profile.get("baseline") != "2026.11.5" or profile.get("apply") != "overlay-only"
            or profile.get("liveGateway") != "do-not-restart"):
        fail("Phase 4 profile shape is not the browser and document contract.")
    plugins = profile.get("plugins")
    entries = plugins.get("entries") if isinstance(plugins, dict) else None
    if keys(plugins) != ("entries",) or keys(entries) != PLUGINS:
        fail("Phase 4 enables only web-readability, document-extract, browser, and cua-computer.")
    for name in PLUGINS:
        entry = entries.get(name) if isinstance(entries, dict) else None
        hooks = entry.get("hooks") if isinstance(entry, dict) else None
        config = entry.get("config") if isinstance(entry, dict) else None
        if (keys(entry) != ("config", "enabled", "hooks") or entry.get("enabled") is not True
                or keys(hooks) != HOOKS or any(hooks.get(hook) is not False for hook in HOOKS)
                or keys(config) != ()):
            fail("Phase 4 plugin " + name + " must stay enabled with an empty config and hooks off.")
    browser = profile.get("browser")
    ssrf = browser.get("ssrfPolicy") if isinstance(browser, dict) else None
    relay = browser.get("extensionRelay") if isinstance(browser, dict) else None
    cleanup = browser.get("tabCleanup") if isinstance(browser, dict) else None
    profiles = browser.get("profiles") if isinstance(browser, dict) else None
    managed = profiles.get("openclaw") if isinstance(profiles, dict) else None
    if (keys(browser) != BROWSER_KEYS or browser.get("enabled") is not True
            or browser.get("evaluateEnabled") is not False or browser.get("defaultProfile") != "openclaw"
            or browser.get("headless") is not True or browser.get("noSandbox") is not False
            or browser.get("attachOnly") is not False or keys(ssrf) != SSRF_KEYS
            or ssrf.get("dangerouslyAllowPrivateNetwork") is not False
            or ssrf.get("allowPrivateNetwork") is not False or ssrf.get("allowedHostnames") != []
            or ssrf.get("blockedHostnames") != [] or keys(cleanup) != ("enabled",)
            or cleanup.get("enabled") is not True or keys(relay) != ("allowLegacyAuth",)
            or relay.get("allowLegacyAuth") is not False or keys(profiles) != ("openclaw",)
            or keys(managed) != ("cdpPort",) or managed.get("cdpPort") != 18800):
        fail("The bundled browser must stay on the managed profile, with private-network navigation and page scripts off.")
    if "userDataDir" in json.dumps(browser) or "cdpUrl" in json.dumps(browser) or "executablePath" in json.dumps(browser):
        fail("The bundled browser must not attach to a user profile or a custom driver.")
    computer = profile.get("computer")
    if (keys(computer) != ("driver", "driverPath", "plugin") or computer.get("plugin") != "cua-computer"
            or computer.get("driver") != "bundled" or computer.get("driverPath") is not False):
        fail("Computer use must stay on the bundled CUA driver, with no custom driver path.")
    documents = profile.get("documents")
    permissions = documents.get("permissions") if isinstance(documents, dict) else None
    if (keys(documents) != DOCUMENT_KEYS or documents.get("plugin") != "document-extract"
            or not same_list(documents.get("formats"), ["pdf"]) or documents.get("followSymlinks") is not False
            or documents.get("maxBytes") != MAX_BYTES or documents.get("model") != MODEL
            or documents.get("paidFallback") is not False or documents.get("privatePaths") != "denied"
            or keys(permissions) != ("directory", "file") or permissions.get("directory") != "0700"
            or permissions.get("file") != "0600"):
        fail("Document extraction must stay on the bundled PDF extractor and refuse private paths.")
    forms = profile.get("forms")
    if (keys(forms) != FORM_KEYS or forms.get("unapproved") != "deny" or forms.get("ownerApproval") != "explicit"
            or forms.get("exactUrl") is not True or forms.get("exactFields") is not True
            or forms.get("freshApproval") is not True or forms.get("approvalWindowSeconds") != 60
            or forms.get("draftTtlSeconds") != 900):
        fail("Unapproved form submissions stay denied.")
    if not same_list(profile.get("capabilities"), list(CAPABILITIES)):
        fail("Phase 4 capabilities are the bundled browser, computer, document, and readability tools.")
    tools = profile.get("tools")
    web = tools.get("web") if isinstance(tools, dict) else None
    search = web.get("search") if isinstance(web, dict) else None
    fetch = web.get("fetch") if isinstance(web, dict) else None
    if (keys(tools) != ("deny", "web") or not same_list(tools.get("deny"), list(DENIED))
            or keys(web) != ("fetch", "search") or keys(search) != ("enabled",) or search.get("enabled") is not False
            or keys(fetch) != FETCH_KEYS or fetch.get("enabled") is not True or fetch.get("readability") is not True
            or fetch.get("maxChars") != 20000 or fetch.get("maxRedirects") != 0
            or fetch.get("timeoutSeconds") != 30):
        fail("Web readability stays on the bundled fetch extractor, with search and redirects off.")
    guards = profile.get("guards")
    if (keys(guards) != GUARD_KEYS or guards.get("quotaEvidence") != "before-model"
            or guards.get("paidFallback") is not False or guards.get("continuity") != "phase-0"
            or guards.get("policy") != "phase-3" or guards.get("ssrf") != "strict"
            or guards.get("privatePaths") != "denied" or guards.get("forms") != "approval"):
        fail("Quota evidence and the Phase 3 policy guard stay in front of browser and document work.")
    if carries_credential(json.dumps(profile)):
        fail("Phase 4 profile must not carry a credential or a custom fetcher.")
    if not policy_guard():
        fail("The Phase 3 policy guard is not closed.")
    for name in CAPABILITIES:
        if not authorize_tool(name, profile)["ok"]:
            fail("A bundled browser or document capability was rejected. The guard is inconsistent.")
    for name in ("send", "paid-fallback", "cookies", "evaluate", "download", "payment"):
        if authorize_tool(name, profile)["ok"]:
            fail("A send, spend, or exfiltration tool was allowlisted.")
    if not authorize_page(PAGE, profile)["ok"] or authorize_page(PAGE, profile).get("fetched") is not False:
        fail("A public page read was rejected or was fetched by the preflight.")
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
    if env.get("NODE_TEST_CONTEXT"):
        root = env.get("FO_PHASE4_TEST_ROOT") or tempfile.gettempdir()
        candidate = lexical_path(root) / ISOLATED_NAME
        if not isolated_root_allowed(candidate):
            raise PreflightError("NODE_TEST_CONTEXT browser paths must stay in an isolated temp directory")
        return candidate
    override = env.get("FO_PHASE4_STATE")
    if isinstance(override, str) and override:
        if overlaps_host(override) or under_sensitive(override) or under_repo(override) or under_home(override):
            raise PreflightError("Refusing a browser path under a home directory or the repository")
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
    candidate = assert_unlinked(candidate, "Phase 4 profile is unreadable")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        handle = os.open(candidate, flags)
    except OSError as error:
        raise PreflightError("Phase 4 profile is unreadable") from error
    try:
        info = os.fstat(handle)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > PROFILE_BYTES:
            raise PreflightError("Phase 4 profile is unreadable")
        with os.fdopen(handle, "r", encoding="utf-8") as stream:
            handle = None
            text = stream.read()
    finally:
        if handle is not None:
            os.close(handle)
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as error:
        raise PreflightError("Phase 4 profile is unreadable") from error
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
        "browser": profile["browser"],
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
            raise PreflightError("Refusing a symlink in the document path")
        if not current.exists():
            raise PreflightError(missing)
    return current


def inspect_document(path, env=None):
    env = os.environ if env is None else env
    if overlaps_host(path) or under_sensitive(path):
        raise PreflightError("Refusing a document path under a private home path")
    if env.get("NODE_TEST_CONTEXT"):
        try:
            allowed = state_path(env)
        except PreflightError as error:
            raise PreflightError("NODE_TEST_CONTEXT browser paths must stay in an isolated temp directory") from error
        if not under_directory(path, allowed):
            raise PreflightError("NODE_TEST_CONTEXT browser paths must stay in an isolated temp directory")
    else:
        raise PreflightError("Refusing a document read outside an isolated temp directory")
    candidate = lexical_path(expand_user(path))
    if overlaps_host(candidate) or under_sensitive(candidate) or under_repo(candidate) or under_home(candidate):
        raise PreflightError("Refusing a document path under a private home path")
    current = walk_unlinked(candidate, "Document path is unreadable")
    info = current.lstat()
    if stat.S_ISLNK(info.st_mode):
        raise PreflightError("Refusing a symlink in the document path")
    if stat.S_ISDIR(info.st_mode):
        if stat.S_IMODE(info.st_mode) != 0o700:
            raise PreflightError("Document directory permissions are too open")
        return current
    if stat.S_ISREG(info.st_mode):
        parent = current.parent.lstat()
        if stat.S_ISLNK(parent.st_mode) or not stat.S_ISDIR(parent.st_mode) or stat.S_IMODE(parent.st_mode) != 0o700:
            raise PreflightError("Document directory permissions are too open")
        if info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 or info.st_size > MAX_BYTES:
            raise PreflightError("Document file permissions are too open" if info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o600 else "Document is too large")
        if current.suffix.lower() != ".pdf":
            raise PreflightError("Document path is unreadable")
        return current
    raise PreflightError("Document path is unreadable")


def ensure_isolated_documents(env=None):
    env = os.environ if env is None else env
    if not env.get("NODE_TEST_CONTEXT"):
        raise PreflightError("Refusing to create a document directory outside an isolated test directory")
    candidate = state_path(env)
    if candidate.exists() or candidate.is_symlink():
        return inspect_document(candidate, env)
    parent = walk_unlinked(candidate.parent, "Document path is unreadable")
    if not parent.is_dir() or parent.is_symlink():
        raise PreflightError("Document path is unreadable")
    os.mkdir(candidate, 0o700)
    os.chmod(candidate, 0o700)
    return inspect_document(candidate, env)


def report(profile):
    return {
        "ok": True,
        "phase": 4,
        "baseline": profile["baseline"],
        "plugins": list(PLUGINS),
        "capabilities": list(CAPABILITIES),
        "writes": 0,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Validate the Phase 4 browser and document profile.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    check = subcommands.add_parser("check")
    check.add_argument("--profile", type=Path)
    overlay = subcommands.add_parser("overlay")
    overlay.add_argument("--root", type=Path, required=True)
    overlay.add_argument("--output", default="phase4-browser-overlay.json")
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
