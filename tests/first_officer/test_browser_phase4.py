import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/browser_phase4.py"
NODE = REPO / "first-officer/browser_phase4.mjs"
spec = importlib.util.spec_from_file_location("browser_phase4", SCRIPT)
browser = importlib.util.module_from_spec(spec)
spec.loader.exec_module(browser)

PAGE = "https://example.com/docs"
REJECTED = [
    "send", "deploy", "merge", "paid-fallback", "resend", "payment", "spend", "checkout",
    "cookies", "evaluate", "download", "upload", "write", "exec", "read", "",
]


def dotted(octets):
    return ".".join(str(part) for part in octets)


def host_url(octets):
    return "https://" + dotted(octets) + "/docs"


def actor(owner="owner-a", account="acct", agent="andrea"):
    return {"account": account, "agent": agent, "owner": owner, "scope": "private-telegram"}


def fields():
    return [{"name": "name", "value": "Ada"}]


def approval(now, url=PAGE, owner="owner-a", account="acct"):
    return {
        "account": account, "approvedAt": now, "cardId": 10, "expires": now + 900_000,
        "fields": fields(), "messageId": 11, "owner": owner, "url": url,
    }


def form(now, **extra):
    body = {
        "action": "fill", "kind": "fill", "url": PAGE, "fields": fields(), "actor": actor(),
        "approval": approval(now), "now": now + 1_000,
    }
    body.update(extra)
    return body


def run_cli(tmp_path, *args, home=None, extra=None, drop_test=False):
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if home is not None:
        env["HOME"] = str(home)
    if drop_test:
        env.pop("NODE_TEST_CONTEXT", None)
        env.pop("FO_PHASE4_STATE", None)
        env.pop("FO_PHASE4_TEST_ROOT", None)
    if extra:
        env.update(extra)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )


def test_committed_profile_keeps_reads_behind_policy_and_quota():
    loaded = browser.load_profile()
    audit = browser.audit_profile(loaded)
    assert audit == {"ok": True, "errors": []}
    entries = loaded["plugins"]["entries"]
    assert set(entries) == {"web-readability", "document-extract", "browser", "cua-computer"}
    for name, entry in entries.items():
        assert entry["enabled"] is True
        assert entry["config"] == {}
        assert entry["hooks"]["allowPromptInjection"] is False
        assert "allowModelRequest" not in entry["hooks"]
        assert "allowPromptModification" not in entry["hooks"]
    assert loaded["browser"]["evaluateEnabled"] is False
    assert loaded["browser"]["ssrfPolicy"]["dangerouslyAllowPrivateNetwork"] is False
    assert "allowPrivateNetwork" not in loaded["browser"]["ssrfPolicy"]
    assert loaded["browser"]["profiles"] == {"openclaw": {"cdpPort": 18800}}
    assert loaded["computer"]["driverPath"] is False
    assert loaded["computer"]["driver"] == "bundled"
    assert loaded["documents"]["formats"] == ["pdf"]
    assert loaded["documents"]["followSymlinks"] is False
    assert loaded["documents"]["privatePaths"] == "denied"
    assert loaded["tools"]["web"]["fetch"]["readability"] is True
    assert loaded["tools"]["web"]["fetch"]["maxRedirects"] == 0
    assert loaded["tools"]["web"]["search"]["enabled"] is False
    assert loaded["forms"]["unapproved"] == "deny"
    assert loaded["guards"]["policy"] == "phase-3"
    assert loaded["guards"]["quotaEvidence"] == "before-model"
    assert "send" in loaded["tools"]["deny"]
    assert "browser" not in loaded["tools"]["deny"]
    assert "computer" not in loaded["tools"]["deny"]
    page = browser.authorize_page(PAGE, loaded)
    assert page == {"ok": True, "kind": "page", "quota": "required", "fetched": False}
    assert browser.authorize_page(host_url((127, 0, 0, 1)), loaded)["reason"] == browser.DENY_SSRF
    assert browser.authorize_page(host_url((10, 1, 2, 3)), loaded)["ok"] is False
    assert browser.authorize_page(host_url((192, 168, 0, 1)), loaded)["ok"] is False
    assert browser.authorize_page(host_url((169, 254, 169, 254)), loaded)["ok"] is False
    assert browser.authorize_page("http://example.com/docs", loaded)["ok"] is False
    assert browser.authorize_page("file:///tmp/page.html", loaded)["ok"] is False
    assert browser.authorize_page("https://localhost/docs", loaded)["ok"] is False
    assert browser.authorize_page("https://metadata.google.internal/docs", loaded)["ok"] is False
    assert browser.authorize_page("https://ada@example.com/docs", loaded)["ok"] is False
    assert browser.authorize_page("https://example.com:8443/docs", loaded)["ok"] is False
    assert browser.authorize_page(PAGE + "?token=abc", loaded)["ok"] is False
    assert browser.authorize_browser({"action": "snapshot"}, loaded)["performed"] is False
    assert browser.authorize_browser({"action": "navigate", "url": PAGE}, loaded)["ok"] is True
    assert browser.authorize_browser({"action": "navigate", "url": host_url((10, 0, 0, 1))}, loaded)["ok"] is False
    assert browser.authorize_browser({"action": "act", "kind": "click"}, loaded)["ok"] is True
    assert browser.authorize_browser({"action": "act", "kind": "evaluate"}, loaded)["reason"] == browser.DENY_EXFIL
    assert browser.authorize_browser({"action": "download"}, loaded)["ok"] is False
    assert browser.authorize_browser({"action": "screenshot", "path": "/tmp/shot.png"}, loaded)["reason"] == browser.DENY_PATH
    assert browser.authorize_computer({"action": "list_apps"}, loaded)["performed"] is False
    assert browser.authorize_computer({"action": "left_click"}, loaded)["ok"] is True
    assert browser.authorize_computer({"action": "browser_download"}, loaded)["reason"] == browser.DENY_EXFIL
    assert browser.authorize_computer({"action": "kill_app"}, loaded)["ok"] is False
    assert browser.authorize_computer({"action": "browser_navigate", "url": PAGE}, loaded)["ok"] is False
    assert browser.authorize_computer({"action": "list_apps", "path": "~/.ssh/id_ed25519"}, loaded)["reason"] == browser.DENY_PATH
    assert browser.authorize_computer({"action": "list_apps", "driverPath": "/tmp/cua"}, loaded)["reason"] == browser.DENY_EXFIL
    now = 1_700_000_000_000
    assert browser.authorize_form(form(now), loaded) == {
        "ok": True, "action": "fill", "submitted": False, "dispatched": False, "quota": "required",
    }
    assert browser.authorize_browser({"action": "act", "kind": "fill", "url": PAGE}, loaded)["ok"] is False
    assert browser.authorize_browser({"action": "act", "kind": "type", "submit": True, "url": PAGE}, loaded)["reason"] == browser.DENY_FORM
    assert browser.authorize_computer({"action": "type", "url": PAGE}, loaded)["ok"] is False
    assert browser.authorize_form(form(now, fields=[{"name": "password", "value": "phrase"}]), loaded)["ok"] is False
    changed = form(now)
    changed["fields"] = [{"name": "name", "value": "Bea"}]
    assert browser.authorize_form(changed, loaded)["ok"] is False
    stale = form(now)
    stale["now"] = now + 60_000
    assert browser.authorize_form(stale, loaded)["ok"] is False
    assert browser.authorize_form(form(now, spend=True), loaded)["reason"] == browser.DENY_SPEND
    assert browser.authorize_document(browser.DECLARED_STATE + "/note.pdf", loaded, {})["ok"] is False
    assert browser.authorize_document("~/.ssh/note.pdf", loaded, {})["reason"] == browser.DENY_PATH
    assert browser.authorize_document("~/.openclaw/note.pdf", loaded, {})["ok"] is False
    assert browser.authorize_document("~/.local/state/openclaw-firstofficer/note.pdf", loaded, {})["ok"] is False
    for tool in REJECTED:
        assert browser.authorize_tool(tool, loaded)["ok"] is False
    for tool in browser.CAPABILITIES:
        assert browser.authorize_tool(tool, loaded)["quota"] == "required"
    tampered = json.loads(json.dumps(loaded))
    tampered["tools"]["deny"] = []
    tampered["capabilities"] = ["send", "browser", "computer", "document_extract", "web_fetch"]
    assert browser.authorize_tool("send", tampered)["ok"] is False
    monkeypatch_guard = browser.policy_guard
    browser.policy_guard = lambda: False
    try:
        assert browser.authorize_tool("browser", loaded)["reason"] == browser.DENY_POLICY
        assert browser.authorize_page(PAGE, loaded)["ok"] is False
    finally:
        browser.policy_guard = monkeypatch_guard


def test_node_and_python_agree():
    loaded = browser.load_profile()
    now = 1_700_000_000_000
    private = host_url((10, 2, 3, 4))
    cases = [
        ("authorize", ["send"]),
        ("authorize", ["browser"]),
        ("authorize", ["web_fetch"]),
        ("authorize", ["cookies"]),
        ("authorize", ["paid-fallback"]),
        ("page", [PAGE]),
        ("page", [private]),
        ("page", ["http://example.com/docs"]),
        ("page", ["https://localhost/docs"]),
        ("page", ["file:///tmp/page.html"]),
        ("browser", [json.dumps({"action": "snapshot"})]),
        ("browser", [json.dumps({"action": "navigate", "url": PAGE})]),
        ("browser", [json.dumps({"action": "navigate", "url": private})]),
        ("browser", [json.dumps({"action": "act", "kind": "click"})]),
        ("browser", [json.dumps({"action": "act", "kind": "evaluate"})]),
        ("browser", [json.dumps({"action": "act", "kind": "fill", "url": PAGE, "fields": fields()})]),
        ("browser", [json.dumps(form(now))]),
        ("browser", [json.dumps(form(now, spend=True))]),
        ("computer", [json.dumps({"action": "list_apps"})]),
        ("computer", [json.dumps({"action": "left_click"})]),
        ("computer", [json.dumps({"action": "browser_download"})]),
        ("computer", [json.dumps({"action": "type", "url": PAGE, "fields": fields()})]),
        ("computer", [json.dumps({"action": "list_apps", "path": "~/.ssh/id_ed25519"})]),
        ("computer", [json.dumps({"action": "list_apps", "url": private})]),
        ("form", [json.dumps(form(now))]),
        ("form", [json.dumps(form(now, url="https://example.com/other"))]),
        ("document", ["~/.ssh/note.pdf"]),
        ("document", ["~/.openclaw/note.pdf"]),
        ("document", [browser.DECLARED_STATE + "/note.pdf"]),
        ("overlap", ["~/.openclaw/openclaw.json"]),
        ("overlap", ["~/.ssh/id_ed25519"]),
        ("overlap", [browser.DECLARED_STATE]),
        ("guard", []),
        ("public", [PAGE]),
        ("public", [private]),
    ]
    for command, args in cases:
        completed = subprocess.run(
            ["node", str(NODE), command, *args],
            cwd=REPO, text=True, capture_output=True, check=False,
        )
        node = json.loads(completed.stdout)
        if command == "authorize":
            python = browser.authorize_tool(args[0], loaded)
        elif command == "page":
            python = browser.authorize_page(args[0], loaded)
        elif command == "browser":
            python = browser.authorize_browser(json.loads(args[0]), loaded)
        elif command == "computer":
            python = browser.authorize_computer(json.loads(args[0]), loaded)
        elif command == "form":
            python = browser.authorize_form(json.loads(args[0]), loaded)
        elif command == "document":
            python = browser.authorize_document(args[0], loaded, {})
        elif command == "guard":
            python = {"ok": browser.policy_guard()}
        elif command == "public":
            python = {"ok": browser.public_page(args[0])}
        else:
            python = {"overlap": browser.overlaps_host(args[0])}
        assert node == python, command


def test_profile_mutations_fail_closed(tmp_path):
    original = json.loads(browser.PROFILE.read_text(encoding="utf-8"))
    mutations = []

    def add(change):
        profile = json.loads(json.dumps(original))
        change(profile)
        mutations.append(profile)

    add(lambda profile: profile["plugins"]["entries"].update(talk={"enabled": True, "config": {}}))
    add(lambda profile: profile["plugins"]["entries"]["browser"].update(enabled=False))
    add(lambda profile: profile["plugins"]["entries"]["cua-computer"]["config"].update(driverPath="/tmp/cua"))
    add(lambda profile: profile["plugins"]["entries"]["browser"]["hooks"].update(allowPromptInjection=True))
    add(lambda profile: profile["browser"].update(evaluateEnabled=True))
    add(lambda profile: profile["browser"]["ssrfPolicy"].update(dangerouslyAllowPrivateNetwork=True))
    add(lambda profile: profile["browser"]["ssrfPolicy"].update(dangerouslyAllowPrivateNetwork=True))
    add(lambda profile: profile["browser"]["ssrfPolicy"]["allowedHostnames"].append("localhost"))
    add(lambda profile: profile["browser"]["extensionRelay"].update(allowLegacyAuth=True))
    add(lambda profile: profile["browser"]["profiles"].update(user={"driver": "existing-session", "attachOnly": True}))
    add(lambda profile: profile["browser"]["profiles"]["openclaw"].update(cdpUrl="https://example.com/cdp"))
    add(lambda profile: profile["browser"]["profiles"]["openclaw"].update(userDataDir="~/Library/Application Support/Brave"))
    add(lambda profile: profile["computer"].update(driverPath="/tmp/cua"))
    add(lambda profile: profile["documents"].update(followSymlinks=True, formats=["pdf", "html"]))
    add(lambda profile: profile["documents"].update(privatePaths="allowed"))
    add(lambda profile: profile["tools"]["web"]["search"].update(enabled=True))
    add(lambda profile: profile["tools"]["web"]["fetch"].update(readability=False, maxRedirects=3))
    add(lambda profile: profile["tools"]["deny"].remove("send"))
    add(lambda profile: profile["tools"]["deny"].remove("paid-fallback"))
    add(lambda profile: profile["capabilities"].append("send"))
    add(lambda profile: profile["forms"].update(unapproved="allow", freshApproval=False))
    add(lambda profile: profile["guards"].update(policy="custom", ssrf="off", paidFallback=True))
    add(lambda profile: profile.update(liveGateway="restart-bobserver"))
    add(lambda profile: profile.update(apiKey="placeholder"))
    for profile in mutations:
        assert browser.audit_profile(profile)["ok"] is False
    outside = tmp_path / "phase4.json"
    outside.write_text(browser.PROFILE.read_text(encoding="utf-8"), encoding="utf-8")
    copied = run_cli(tmp_path, "check", "--profile", str(outside), drop_test=True)
    assert copied.returncode == 0, copied.stderr
    assert json.loads(copied.stdout)["writes"] == 0
    assert outside.read_text(encoding="utf-8") == browser.PROFILE.read_text(encoding="utf-8")


def test_check_and_overlay_do_not_touch_home_or_host_state(tmp_path, monkeypatch):
    home = tmp_path / "home"
    ssh = home / ".ssh"
    openclaw = home / ".openclaw"
    state = home / ".local/state/openclaw-firstofficer"
    ssh.mkdir(parents=True)
    openclaw.mkdir()
    state.mkdir(parents=True)
    (ssh / "id_ed25519").write_text("sentinel", encoding="utf-8")
    (openclaw / "openclaw.json").write_text("{}\n", encoding="utf-8")
    monkeypatch.setattr(browser, "home_directories", lambda: {home})
    assert browser.under_home(ssh) is True
    assert browser.under_sensitive(state) is True
    with pytest.raises(browser.PreflightError, match="home"):
        browser.write_overlay(browser.load_profile(), ssh, "phase4-browser-overlay.json")
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    root = tmp_path / "overlay-root"
    root.mkdir()
    target = browser.write_overlay(browser.load_profile(), root, "phase4-browser-overlay.json")
    overlay = json.loads(target.read_text(encoding="utf-8"))
    assert set(overlay) == {"plugins", "browser", "tools"}
    assert set(overlay["plugins"]["entries"]) == set(browser.PLUGINS)
    assert overlay["browser"]["evaluateEnabled"] is False
    assert overlay["plugins"]["entries"]["cua-computer"]["config"] == {}
    assert overlay["tools"]["web"]["fetch"]["readability"] is True
    assert "driverPath" not in target.read_text(encoding="utf-8")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(browser.PreflightError, match="already exists"):
        browser.write_overlay(browser.load_profile(), root, "phase4-browser-overlay.json")
    link = tmp_path / "linked-profile.json"
    link.symlink_to(browser.PROFILE)
    with pytest.raises(browser.PreflightError, match="symlink"):
        browser.open_profile(link)
    with pytest.raises(browser.PreflightError, match="home"):
        browser.open_profile(ssh / "phase4-browser-docs.profile.json")
    assert not (ssh / "phase4-browser-docs.profile.json").exists()
    completed = run_cli(tmp_path, "check", home=home, drop_test=True)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["writes"] == 0
    refused = run_cli(tmp_path, "overlay", "--root", str(ssh), home=home, drop_test=True)
    assert refused.returncode == 2
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    assert sorted(path.name for path in ssh.iterdir()) == ["id_ed25519"]
    assert list(state.iterdir()) == []
    escaped = run_cli(tmp_path, "overlay", "--root", str(root), "--output", "../.ssh/id_ed25519", home=home, drop_test=True)
    assert escaped.returncode == 2
    repo_write = run_cli(tmp_path, "overlay", "--root", str(REPO), home=home, drop_test=True)
    assert repo_write.returncode == 2


def test_checkout_inside_home_can_read_the_repo_profile(tmp_path):
    home = REPO.parent
    outside = home / "fo-browser-outside-profile.json"
    ssh = home / ".ssh" / "phase4-browser-docs.profile.json"
    escaped = REPO / ".." / ".ssh" / "id_ed25519"
    write_root = home / "fo-browser-write-target"
    assert browser.under_repo(browser.PROFILE)
    completed = run_cli(tmp_path, "check", "--profile", str(browser.PROFILE), home=home, drop_test=True)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["writes"] == 0
    for path in (outside, ssh, escaped):
        refused = run_cli(tmp_path, "check", "--profile", str(path), home=home, drop_test=True)
        assert refused.returncode == 2
        assert "home directory" in refused.stderr
    assert not outside.exists()
    refused_write = run_cli(tmp_path, "overlay", "--root", str(write_root), home=home, drop_test=True)
    assert refused_write.returncode == 2
    assert not write_root.exists()
    root = tmp_path / "overlay-root"
    root.mkdir()
    overlay = run_cli(tmp_path, "overlay", "--root", str(root), home=home, drop_test=True)
    assert overlay.returncode == 0, overlay.stderr
    written = json.loads((root / "phase4-browser-overlay.json").read_text(encoding="utf-8"))
    assert written["browser"]["defaultProfile"] == "openclaw"
    assert not (REPO / "phase4-browser-overlay.json").exists()


def test_node_test_context_paths_stay_in_temp_and_ignore_home_overrides(tmp_path):
    home = tmp_path / "home"
    ssh = home / ".ssh"
    openclaw = home / ".openclaw"
    state = home / ".local" / "state"
    ssh.mkdir(parents=True)
    openclaw.mkdir()
    state.mkdir(parents=True)
    (ssh / "id_ed25519").write_text("sentinel", encoding="utf-8")
    (openclaw / "openclaw.json").write_text("sentinel", encoding="utf-8")
    root = tmp_path / "isolated"
    root.mkdir(mode=0o700)
    declared = run_cli(tmp_path, "path", home=home, drop_test=True)
    assert declared.returncode == 0, declared.stderr
    assert json.loads(declared.stdout) == {"ok": True, "path": browser.DECLARED_STATE, "writes": 0}
    assert not (home / ".local" / "state" / "openclaw-firstofficer").exists()
    home_override = str(openclaw / "browser")
    escaped = run_cli(
        tmp_path, "path", home=home, drop_test=True,
        extra={"FO_PHASE4_STATE": home_override},
    )
    assert escaped.returncode == 2
    assert not (openclaw / "browser").exists()
    isolated = run_cli(
        tmp_path, "path", home=home,
        extra={
            "NODE_TEST_CONTEXT": "child-v8",
            "FO_PHASE4_TEST_ROOT": str(root),
            "FO_PHASE4_STATE": home_override,
        },
    )
    assert isolated.returncode == 0, isolated.stderr
    body = json.loads(isolated.stdout)
    assert body["writes"] == 0
    assert body["path"] == str(root / browser.ISOLATED_NAME)
    assert not (root / browser.ISOLATED_NAME).exists()
    env = {"NODE_TEST_CONTEXT": "child-v8", "FO_PHASE4_TEST_ROOT": str(root), "FO_PHASE4_STATE": home_override}
    assert browser.state_path(env) == root / browser.ISOLATED_NAME
    assert browser.document_path_allowed(browser.DECLARED_STATE + "/note.pdf", env) is False
    assert browser.document_path_allowed(str(root / browser.ISOLATED_NAME / "note.pdf"), env) is True
    with pytest.raises(browser.PreflightError, match="isolated temp"):
        browser.state_path({"NODE_TEST_CONTEXT": "1", "FO_PHASE4_TEST_ROOT": str(ssh)})
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    assert (openclaw / "openclaw.json").read_text(encoding="utf-8") == "sentinel"
    node_env = os.environ.copy()
    node_env.update(HOME=str(home), NODE_TEST_CONTEXT="child-v8", FO_PHASE4_TEST_ROOT=str(root), FO_PHASE4_STATE=home_override)
    node_path = subprocess.run(["node", str(NODE), "path"], cwd=tmp_path, env=node_env, text=True, capture_output=True, check=False)
    assert node_path.returncode == 0, node_path.stderr
    assert json.loads(node_path.stdout)["path"] == body["path"]


def test_document_symlink_and_permission_guards(tmp_path):
    root = tmp_path / "isolated"
    root.mkdir(mode=0o700)
    env = {"NODE_TEST_CONTEXT": "child-v8", "FO_PHASE4_TEST_ROOT": str(root)}
    vault = browser.ensure_isolated_documents(env)
    assert stat.S_IMODE(vault.lstat().st_mode) == 0o700
    assert browser.inspect_document(vault, env) == vault
    os.chmod(vault, 0o755)
    with pytest.raises(browser.PreflightError, match="too open"):
        browser.inspect_document(vault, env)
    os.chmod(vault, 0o700)
    loose = vault / "note.pdf"
    loose.write_bytes(b"%PDF-1.4\n")
    os.chmod(loose, 0o644)
    with pytest.raises(browser.PreflightError, match="too open"):
        browser.inspect_document(loose, env)
    os.chmod(loose, 0o600)
    assert browser.inspect_document(loose, env) == loose
    assert browser.authorize_document(str(loose), browser.load_profile(), env)["fetched"] is False
    hard = vault / "note-link.pdf"
    os.link(loose, hard)
    with pytest.raises(browser.PreflightError, match="too open"):
        browser.inspect_document(loose, env)
    hard.unlink()
    text = vault / "note.txt"
    text.write_text("not a pdf", encoding="utf-8")
    os.chmod(text, 0o600)
    with pytest.raises(browser.PreflightError, match="unreadable"):
        browser.inspect_document(text, env)
    big = vault / "big.pdf"
    big.write_bytes(b"%PDF")
    os.truncate(big, browser.MAX_BYTES + 1)
    os.chmod(big, 0o600)
    with pytest.raises(browser.PreflightError, match="too large"):
        browser.inspect_document(big, env)
    big.unlink()
    text.unlink()
    loose.unlink()
    os.rmdir(vault)
    target = tmp_path / "private-copy"
    target.mkdir()
    (target / "note.pdf").write_text("sentinel", encoding="utf-8")
    linked = root / browser.ISOLATED_NAME
    linked.symlink_to(target, target_is_directory=True)
    with pytest.raises(browser.PreflightError, match="symlink"):
        browser.inspect_document(linked, env)
    with pytest.raises(browser.PreflightError, match="symlink"):
        browser.ensure_isolated_documents(env)
    assert (target / "note.pdf").read_text(encoding="utf-8") == "sentinel"
    with pytest.raises(browser.PreflightError, match="private home path"):
        browser.inspect_document(browser.DECLARED_STATE + "/note.pdf", {})
    with pytest.raises(browser.PreflightError, match="isolated test"):
        browser.ensure_isolated_documents({})


def test_node_read_does_not_call_the_model_without_evidence():
    program = r"""
import { readBehindQuota } from './first-officer/browser_phase4.mjs';
const now = 1_700_000_000_000;
const quota = {
  version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
  exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [],
};
const base = {
  model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [],
};
let called = 0;
const complete = () => { called += 1; return 'read'; };
const results = [];
for (const [label, request, evidence] of [
  ['missing', { ...base, kind: 'page', url: 'https://example.com/docs' }, null],
  ['private', { ...base, kind: 'page', url: 'https://127.0.0.1/docs' }, quota],
  ['paid', { ...base, kind: 'browser', action: 'snapshot', paidFallback: true, fallbacks: ['openai/paid'] }, quota],
  ['form', { ...base, kind: 'form', action: 'fill', url: 'https://example.com/docs', fields: [{ name: 'name', value: 'Ada' }], actor: { account: 'acct', agent: 'andrea', owner: 'owner-a', scope: 'private-telegram' }, approval: { account: 'acct', approvedAt: now, cardId: 10, expires: now + 900000, fields: [{ name: 'name', value: 'Ada' }], messageId: 11, owner: 'owner-a', url: 'https://example.com/docs' }, now: now + 1000 }, quota],
]) {
  const before = called;
  try {
    const value = await readBehindQuota(complete, request, evidence, now);
    results.push({ label, called: called - before, submitted: value.submitted, ok: value.ok });
  } catch (error) {
    results.push({ label, called: called - before, code: error.code });
  }
}
const answer = await readBehindQuota(complete, { ...base, kind: 'browser', action: 'snapshot' }, quota, now);
results.push({ label: 'snapshot', called, answer });
console.log(JSON.stringify(results));
"""
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", program],
        cwd=REPO, text=True, capture_output=True, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    results = {item["label"]: item for item in json.loads(completed.stdout)}
    assert results["missing"]["called"] == 0
    assert results["missing"]["code"] == "route-rejected"
    assert results["private"]["called"] == 0
    assert results["private"]["code"] == "route-rejected"
    assert results["paid"]["called"] == 0
    assert results["paid"]["code"] == "route-rejected"
    assert results["form"]["called"] == 0
    assert results["form"]["submitted"] is False
    assert results["snapshot"]["called"] == 1
    assert results["snapshot"]["answer"] == "read"
