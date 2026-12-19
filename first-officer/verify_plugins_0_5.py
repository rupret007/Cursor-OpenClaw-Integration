#!/usr/bin/env python3
"""Read-only check of the nine Phases 0–5 plugins.

The command reads one OpenClaw config and prints a report. It does not write
config, seed a vault, send a message, or launch a browser, display, or voice
session. On a headless host, ``cua-computer`` with no display and
``talk-voice`` with realtime off are expected skips. A missing or misconfigured
active plugin is a failure.
"""

import argparse
import json
import os
from pathlib import Path
import sys


ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import mcp_phase1  # noqa: E402
import policy_phase3  # noqa: E402


PLUGINS = (
    "mcp-relay", "active-memory", "memory-wiki", "policy",
    "web-readability", "document-extract", "browser", "cua-computer", "talk-voice",
)
HOOKS = ("allowConversationAccess", "allowPromptInjection")
RECALL = "active-memory"
MAX_BYTES = 512 * 1024


class VerifyError(ValueError):
    pass


def lexical(path):
    return Path(os.path.normpath(str(Path(path).absolute())))


def forbidden(path):
    parts = {part.lower() for part in lexical(path).parts}
    return ".codex-jeff" in parts or "codex-jeff" in parts


def load_config(path):
    if path is None or not str(path):
        raise VerifyError("Pass --config")
    target = lexical(path)
    if not target.is_absolute() or target.is_symlink() or forbidden(target) or forbidden(target.resolve(strict=False)):
        raise VerifyError("Refusing a config path under ~/.codex-jeff")
    if not target.is_file():
        raise VerifyError("OpenClaw config is missing")
    try:
        data = target.read_bytes()
    except OSError as error:
        raise VerifyError("OpenClaw config is unreadable") from error
    if len(data) > MAX_BYTES or not data:
        raise VerifyError("OpenClaw config is unreadable")
    try:
        parsed = json.loads(data.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise VerifyError("OpenClaw config is unreadable") from error
    if not isinstance(parsed, dict):
        raise VerifyError("OpenClaw config is unreadable")
    return parsed


def hooks_ok(name, entry):
    hooks = entry.get("hooks") if isinstance(entry, dict) else None
    if not isinstance(hooks, dict) or tuple(sorted(hooks)) != HOOKS:
        return False
    expected = name == RECALL
    return all(hooks.get(hook) is expected for hook in HOOKS)


def fail(reason):
    return {"status": "fail", "registered": False, "reason": reason}


def ok_entry():
    return {"status": "ok", "registered": True}


def lookup(document, *parts):
    current = document
    for part in parts:
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def check_entry(name, config, env):
    entry = lookup(config, "plugins", "entries", name)
    if not isinstance(entry, dict) or entry.get("enabled") is not True:
        return fail(name + " is not enabled")
    if not hooks_ok(name, entry):
        return fail(name + " hooks are not the phases 0-5 contract")
    if name == "mcp-relay":
        relay = entry.get("config")
        server = lookup(config, "mcp", "servers", "time")
        include = lookup(server if isinstance(server, dict) else {}, "toolFilter", "include")
        if (not isinstance(relay, dict) or relay.get("relayUrl") != mcp_phase1.RELAY_URL
                or not isinstance(server, dict) or server.get("command") != "uvx"
                or server.get("args") != list(mcp_phase1.SERVER_ARGS)
                or include != list(mcp_phase1.READ_ONLY)):
            return fail("mcp-relay is not the read-only time contract")
        return ok_entry()
    if name == "active-memory":
        config_block = entry.get("config") if isinstance(entry.get("config"), dict) else {}
        if ("modelFallbackPolicy" in config_block or "modelFallback" in config_block
                or config_block.get("model") != "openai/gpt-6-astra"
                or config_block.get("toolsAllow") != ["memory_search", "memory_get"]):
            return fail("active-memory recall is not scoped to memory_search and memory_get")
        return ok_entry()
    if name == "memory-wiki":
        wiki = entry.get("config") if isinstance(entry.get("config"), dict) else {}
        vault = wiki.get("vault") if isinstance(wiki.get("vault"), dict) else {}
        bridge = wiki.get("bridge") if isinstance(wiki.get("bridge"), dict) else {}
        deny = lookup(config, "tools", "deny")
        if (wiki.get("vaultMode") != "isolated" or vault.get("scope") != "agent"
                or not isinstance(vault.get("path"), str) or not vault.get("path")
                or bridge.get("enabled") is not False or bridge.get("readMemoryArtifacts") is not False):
            return fail("memory-wiki is not an isolated agent vault")
        if not isinstance(deny, list) or "wiki_apply" not in deny:
            return fail("memory-wiki can write the vault; wiki_apply is not denied")
        return ok_entry()
    if name == "policy":
        policy = entry.get("config") if isinstance(entry.get("config"), dict) else {}
        if policy.get("enabled") is not True or policy.get("workspaceRepairs") is not False or not policy.get("path"):
            return fail("policy is not in report-only mode")
        return ok_entry()
    if name == "web-readability":
        fetch = lookup(config, "tools", "web", "fetch")
        search = lookup(config, "tools", "web", "search")
        if (not isinstance(fetch, dict) or fetch.get("readability") is not True or fetch.get("maxRedirects") != 0
                or not isinstance(search, dict) or search.get("enabled") is not False):
            return fail("web-readability is not the bundled readability contract")
        return ok_entry()
    if name == "document-extract":
        if not isinstance(entry.get("config"), dict):
            return fail("document-extract config is missing")
        return ok_entry()
    if name == "browser":
        browser = config.get("browser") if isinstance(config.get("browser"), dict) else {}
        ssrf = browser.get("ssrfPolicy") if isinstance(browser.get("ssrfPolicy"), dict) else {}
        if (browser.get("evaluateEnabled") is not False or ssrf.get("dangerouslyAllowPrivateNetwork") is not False
                or "allowPrivateNetwork" in ssrf):
            return fail("browser is not held to the SSRF contract")
        return ok_entry()
    if name == "cua-computer":
        computer = entry.get("config") if isinstance(entry.get("config"), dict) else None
        if not isinstance(computer, dict) or "driverPath" in computer:
            return fail("cua-computer must keep the bundled driver")
        if not env.get("DISPLAY") and not env.get("WAYLAND_DISPLAY"):
            return {"status": "skipped", "registered": True, "reason": "no-display"}
        return ok_entry()
    if name == "talk-voice":
        talk = config.get("talk") if isinstance(config.get("talk"), dict) else {}
        realtime = talk.get("realtime", False)
        if talk.get("provider") != "system" or talk.get("providers") != {"system": {}}:
            return fail("talk-voice is not limited to the bundled system provider")
        if realtime not in (False, None, "off"):
            return fail("talk-voice realtime is on")
        return {"status": "skipped", "registered": True, "reason": "realtime-off"}
    return fail(name + " is not a phases 0-5 plugin")


def verify_config(config, env=None):
    env = os.environ if env is None else env
    plugins = {name: check_entry(name, config, env) for name in PLUGINS}
    findings = policy_phase3.findings_for(config, policy_phase3.load_profile()["policy"])
    if findings and plugins["policy"].get("status") != "fail":
        plugins["policy"] = {
            "status": "fail",
            "registered": bool(plugins["policy"].get("registered")),
            "reason": "policy drift",
            "findings": [item.get("checkId") for item in findings],
        }
    return {
        "ok": all(item.get("status") != "fail" for item in plugins.values()) and not findings,
        "writes": 0,
        "findings": findings,
        "plugins": plugins,
    }


def parse_args(argv):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path)
    return parser.parse_args(argv)


def main(argv=None):
    try:
        args = parse_args(sys.argv[1:] if argv is None else argv)
        report = verify_config(load_config(args.config))
    except VerifyError as error:
        print(json.dumps({"ok": False, "writes": 0, "error": str(error)}), file=sys.stderr)
        return 2
    print(json.dumps(report, indent=2))
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    sys.exit(main())
