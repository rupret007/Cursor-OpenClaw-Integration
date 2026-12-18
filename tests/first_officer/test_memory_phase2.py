import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/memory_phase2.py"
NODE = REPO / "first-officer/memory_phase2.mjs"
spec = importlib.util.spec_from_file_location("memory_phase2", SCRIPT)
memory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(memory)

READS = ["memory_get", "memory_search", "wiki_get", "wiki_lint", "wiki_search", "wiki_status"]
REJECTED = [
    "send", "deploy", "merge", "imessage-send", "grok", "paid-fallback", "resend",
    "wiki_apply", "write", "edit", "exec", "read", "browser", "sessions_send",
    "memory_recall", "lancedb", "", "../.ssh/id_ed25519", "wiki_apply/../../.openclaw",
]


def scope(owner, account="acct", agent="andrea"):
    return {"account": account, "agent": agent, "owner": owner, "scope": "private-telegram"}


def run_cli(tmp_path, *args, home=None, extra=None, drop_test=False):
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if home is not None:
        env["HOME"] = str(home)
    if drop_test:
        env.pop("NODE_TEST_CONTEXT", None)
        env.pop("FO_MEMORY_VAULT", None)
        env.pop("FO_MEMORY_TEST_ROOT", None)
    if extra:
        env.update(extra)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )


def test_committed_profile_is_owner_scoped_and_fail_closed():
    profile = memory.load_profile()
    audit = memory.audit_profile(profile)
    assert audit == {"ok": True, "errors": []}
    active = profile["plugins"]["entries"]["active-memory"]["config"]
    wiki = profile["plugins"]["entries"]["memory-wiki"]["config"]
    assert active["agents"] == ["andrea"]
    assert active["allowedChatTypes"] == ["direct"]
    assert active["model"] == "openai/gpt-6-astra"
    assert "modelFallback" not in active
    assert "modelFallbackPolicy" not in active
    assert active["persistTranscripts"] is False
    assert wiki["vaultMode"] == "isolated"
    assert wiki["vault"]["scope"] == "agent"
    assert wiki["vault"]["path"] == memory.DECLARED_VAULT
    assert wiki["bridge"]["readMemoryArtifacts"] is False
    assert wiki["unsafeLocal"]["paths"] == []
    assert wiki["unsafeLocal"]["allowPrivateMemoryCoreAccess"] is False
    assert wiki["ingest"]["allowUrlIngest"] is False
    assert wiki["search"] == {"backend": "local", "corpus": "wiki"}
    assert memory.overlaps_grok(wiki["vault"]["path"]) is False
    assert ".openclaw" not in json.dumps(profile)
    for tool in READS:
        assert memory.authorize_tool(tool, profile)["ok"] is True
    for tool in REJECTED:
        assert memory.authorize_tool(tool, profile)["ok"] is False
    assert memory.authorize_owner(scope("owner-a"), scope("owner-a"))["ok"] is True
    assert memory.authorize_owner(scope("owner-a"), scope("owner-b"))["ok"] is False
    assert memory.authorize_owner(scope("owner-a", account="one"), scope("owner-a", account="two"))["ok"] is False
    assert memory.authorize_owner(scope("owner-a", agent="grok"), scope("owner-a", agent="grok"))["ok"] is False
    assert memory.authorize_owner(None, scope("owner-a"))["ok"] is False
    tampered = json.loads(json.dumps(profile))
    tampered["tools"]["deny"] = []
    for tool in ("send", "wiki_apply", "grok", "paid-fallback", "write"):
        assert memory.authorize_tool(tool, tampered)["ok"] is False
    assert memory.authorize_tool("memory_search", tampered)["ok"] is True


def test_node_and_python_agree():
    profile = memory.load_profile()
    for tool in READS + REJECTED + ["MEMORY_SEARCH", "wiki_status"]:
        completed = subprocess.run(
            ["node", str(NODE), "authorize", tool],
            cwd=REPO, text=True, capture_output=True, check=False,
        )
        node = json.loads(completed.stdout)
        python = memory.authorize_tool(tool, profile)
        assert node["ok"] is python["ok"]
    cases = [
        (scope("owner-a"), scope("owner-a"), True),
        (scope("owner-a"), scope("owner-b"), False),
        (scope("owner-a", account="one"), scope("owner-a", account="two"), False),
        (scope("owner-a", agent="main"), scope("owner-a", agent="main"), False),
    ]
    for actor, record, ok in cases:
        completed = subprocess.run(
            ["node", str(NODE), "owner", json.dumps({"actor": actor, "record": record})],
            cwd=REPO, text=True, capture_output=True, check=False,
        )
        assert json.loads(completed.stdout)["ok"] is ok
        assert memory.authorize_owner(actor, record)["ok"] is ok
    for path in (
        "~/.openclaw/wiki", "~/.openclaw/workspace/MEMORY.md", "~/.ssh/id_ed25519",
        memory.DECLARED_VAULT, "/tmp/fo-phase2-not-grok",
    ):
        completed = subprocess.run(
            ["node", str(NODE), "overlap", path],
            cwd=REPO, text=True, capture_output=True, check=False,
        )
        assert json.loads(completed.stdout)["overlap"] is memory.overlaps_grok(path)


def test_profile_mutations_fail_closed(tmp_path):
    original = json.loads(memory.PROFILE.read_text(encoding="utf-8"))
    mutations = []

    def add(change):
        profile = json.loads(json.dumps(original))
        change(profile)
        mutations.append(profile)

    add(lambda profile: profile["plugins"]["entries"].update(browser={"enabled": True}))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["vault"].update(path="~/.openclaw/wiki"))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["vault"].update(path="~/.openclaw/workspace/MEMORY.md"))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["bridge"].update(enabled=True, readMemoryArtifacts=True))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["unsafeLocal"].update(allowPrivateMemoryCoreAccess=True, paths=["~/.openclaw/workspace/MEMORY.md"]))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["ingest"].update(allowUrlIngest=True))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["search"].update(corpus="all", backend="shared"))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"].update(vaultMode="bridge"))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["vault"].update(scope="global"))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["obsidian"].update(useOfficialCli=True))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["config"]["agents"].append("main"))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["config"]["allowedChatTypes"].append("group"))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["config"].update(mode="always"))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["config"].update(modelFallback="google/gemini-3-flash"))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["config"].update(modelFallbackPolicy="resolved-only"))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["config"].update(model="minimax/paid"))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["config"].update(persistTranscripts=True, logging=True))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["config"]["toolsAllow"].append("wiki_apply"))
    add(lambda profile: profile["tools"]["deny"].remove("send"))
    add(lambda profile: profile["tools"]["deny"].remove("wiki_apply"))
    add(lambda profile: profile["guards"].update(paidFallback=True))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["hooks"].update(allowPromptInjection=True))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["hooks"].update(allowPromptInjection=False))
    add(lambda profile: profile["plugins"]["entries"]["active-memory"]["hooks"].update(allowConversationAccess=False))
    add(lambda profile: profile.update(apiKey="placeholder"))
    add(lambda profile: profile.update(sqlite=":memory:"))
    add(lambda profile: profile["owner"].update(crossAccountRead=True, agentId="main"))
    add(lambda profile: profile["plugins"]["entries"]["memory-wiki"]["config"]["context"].update(includeCompiledDigestPrompt=True))
    for profile in mutations:
        audit = memory.audit_profile(profile)
        assert audit["ok"] is False
        path = tmp_path / "profile.json"
        path.write_text(json.dumps(profile), encoding="utf-8")
        before = path.read_bytes()
        completed = run_cli(tmp_path, "check", "--profile", str(path), drop_test=True)
        assert completed.returncode == 2
        assert path.read_bytes() == before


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
    (openclaw / "workspace").mkdir()
    (openclaw / "workspace" / "MEMORY.md").write_text("grok-memory", encoding="utf-8")
    monkeypatch.setattr(memory, "home_directories", lambda: {home})
    assert memory.under_home(ssh) is True
    assert memory.overlaps_grok(openclaw / "wiki") is True
    with pytest.raises(memory.PreflightError, match="home"):
        memory.write_overlay(memory.load_profile(), ssh, "phase2-memory-overlay.json")
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    assert (openclaw / "workspace" / "MEMORY.md").read_text(encoding="utf-8") == "grok-memory"
    root = tmp_path / "overlay-root"
    root.mkdir()
    target = memory.write_overlay(memory.load_profile(), root, "phase2-memory-overlay.json")
    overlay = json.loads(target.read_text(encoding="utf-8"))
    assert set(overlay) == {"plugins", "tools"}
    assert set(overlay["plugins"]["entries"]) == {"active-memory", "memory-wiki"}
    assert overlay["plugins"]["entries"]["memory-wiki"]["config"]["vault"]["path"] == memory.DECLARED_VAULT
    assert "sqlite" not in target.read_text(encoding="utf-8")
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(memory.PreflightError, match="already exists"):
        memory.write_overlay(memory.load_profile(), root, "phase2-memory-overlay.json")
    link = tmp_path / "linked-profile.json"
    link.symlink_to(memory.PROFILE)
    with pytest.raises(memory.PreflightError, match="symlink"):
        memory.open_profile(link)
    with pytest.raises(memory.PreflightError, match="home"):
        memory.open_profile(ssh / "phase2-memory.profile.json")
    assert not (ssh / "phase2-memory.profile.json").exists()
    completed = run_cli(tmp_path, "check", home=home, drop_test=True)
    assert completed.returncode == 0
    assert json.loads(completed.stdout)["writes"] == 0
    refused = run_cli(tmp_path, "overlay", "--root", str(ssh), home=home, drop_test=True)
    assert refused.returncode == 2
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    assert sorted(path.name for path in ssh.iterdir()) == ["id_ed25519"]
    assert (openclaw / "workspace" / "MEMORY.md").read_text(encoding="utf-8") == "grok-memory"
    assert list(state.iterdir()) == []
    escaped = run_cli(tmp_path, "overlay", "--root", str(root), "--output", "../.ssh/id_ed25519", home=home, drop_test=True)
    assert escaped.returncode == 2
    repo_write = run_cli(tmp_path, "overlay", "--root", str(REPO), home=home, drop_test=True)
    assert repo_write.returncode == 2


def test_checkout_inside_home_can_read_the_repo_profile(tmp_path):
    home = REPO.parent
    outside = home / "fo-memory-outside-profile.json"
    ssh = home / ".ssh" / "phase2-memory.profile.json"
    escaped = REPO / ".." / ".ssh" / "id_ed25519"
    write_root = home / "fo-memory-write-target"
    assert memory.under_repo(memory.PROFILE)
    completed = run_cli(tmp_path, "check", "--profile", str(memory.PROFILE), home=home, drop_test=True)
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
    written = json.loads((root / "phase2-memory-overlay.json").read_text(encoding="utf-8"))
    assert written["plugins"]["entries"]["active-memory"]["config"]["agents"] == ["andrea"]
    assert not (REPO / "phase2-memory-overlay.json").exists()


def test_node_test_context_paths_stay_in_temp_and_ignore_grok_overrides(tmp_path):
    home = tmp_path / "home"
    ssh = home / ".ssh"
    openclaw = home / ".openclaw"
    state = home / ".local" / "state"
    ssh.mkdir(parents=True)
    openclaw.mkdir()
    state.mkdir(parents=True)
    (ssh / "id_ed25519").write_text("sentinel", encoding="utf-8")
    (openclaw / "MEMORY.md").write_text("grok-memory", encoding="utf-8")
    root = tmp_path / "isolated"
    root.mkdir(mode=0o700)
    declared = run_cli(tmp_path, "path", home=home, drop_test=True)
    assert declared.returncode == 0, declared.stderr
    assert json.loads(declared.stdout) == {"ok": True, "path": memory.DECLARED_VAULT, "writes": 0}
    assert not (home / ".local" / "state" / "openclaw-firstofficer").exists()
    grok_override = str(openclaw / "wiki")
    escaped = run_cli(
        tmp_path, "path", home=home, drop_test=True,
        extra={"FO_MEMORY_VAULT": grok_override},
    )
    assert escaped.returncode == 2
    assert not (openclaw / "wiki").exists()
    isolated = run_cli(
        tmp_path, "path", home=home,
        extra={
            "NODE_TEST_CONTEXT": "child-v8",
            "FO_MEMORY_TEST_ROOT": str(root),
            "FO_MEMORY_VAULT": grok_override,
        },
    )
    assert isolated.returncode == 0, isolated.stderr
    body = json.loads(isolated.stdout)
    assert body["writes"] == 0
    assert body["path"] == str(root / memory.ISOLATED_NAME)
    assert not (root / memory.ISOLATED_NAME).exists()
    env = {"NODE_TEST_CONTEXT": "child-v8", "FO_MEMORY_TEST_ROOT": str(root), "FO_MEMORY_VAULT": grok_override}
    assert memory.memory_vault_path(env) == root / memory.ISOLATED_NAME
    assert memory.vault_path_allowed(memory.DECLARED_VAULT, env) is False
    assert memory.vault_path_allowed(str(root / memory.ISOLATED_NAME), env) is True
    with pytest.raises(memory.PreflightError, match="isolated temp"):
        memory.memory_vault_path({"NODE_TEST_CONTEXT": "1", "FO_MEMORY_TEST_ROOT": str(ssh)})
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    assert sorted(path.name for path in ssh.iterdir()) == ["id_ed25519"]
    assert (openclaw / "MEMORY.md").read_text(encoding="utf-8") == "grok-memory"
    node_env = os.environ.copy()
    node_env.update(HOME=str(home), NODE_TEST_CONTEXT="child-v8", FO_MEMORY_TEST_ROOT=str(root), FO_MEMORY_VAULT=grok_override)
    node_path = subprocess.run(["node", str(NODE), "path"], cwd=tmp_path, env=node_env, text=True, capture_output=True, check=False)
    assert node_path.returncode == 0, node_path.stderr
    assert json.loads(node_path.stdout)["path"] == body["path"]


def test_vault_symlink_and_permission_guards(tmp_path):
    root = tmp_path / "isolated"
    root.mkdir(mode=0o700)
    env = {"NODE_TEST_CONTEXT": "child-v8", "FO_MEMORY_TEST_ROOT": str(root)}
    vault = memory.ensure_isolated_vault(env)
    assert stat.S_IMODE(vault.lstat().st_mode) == 0o700
    assert memory.inspect_vault(vault, env) == vault
    os.chmod(vault, 0o755)
    with pytest.raises(memory.PreflightError, match="too open"):
        memory.inspect_vault(vault, env)
    os.chmod(vault, 0o700)
    loose = vault / "fact.json"
    loose.write_text("owner-a", encoding="utf-8")
    os.chmod(loose, 0o644)
    with pytest.raises(memory.PreflightError, match="too open"):
        memory.inspect_vault(loose, env)
    os.chmod(loose, 0o600)
    assert memory.inspect_vault(loose, env) == loose
    hard = vault / "fact-link.json"
    os.link(loose, hard)
    with pytest.raises(memory.PreflightError, match="too open"):
        memory.inspect_vault(loose, env)
    hard.unlink()
    target = tmp_path / "grok-copy"
    target.mkdir()
    (target / "MEMORY.md").write_text("sentinel", encoding="utf-8")
    loose.unlink()
    os.rmdir(vault)
    linked = root / memory.ISOLATED_NAME
    linked.symlink_to(target, target_is_directory=True)
    with pytest.raises(memory.PreflightError, match="symlink"):
        memory.inspect_vault(linked, env)
    with pytest.raises(memory.PreflightError, match="symlink"):
        memory.ensure_isolated_vault(env)
    assert (target / "MEMORY.md").read_text(encoding="utf-8") == "sentinel"
    assert list(target.iterdir()) == [target / "MEMORY.md"]
    with pytest.raises(memory.PreflightError, match="private home path"):
        memory.inspect_vault(memory.DECLARED_VAULT, {})


def test_node_recall_does_not_call_the_model_without_evidence():
    program = r"""
import { recallBehindQuota } from './first-officer/memory_phase2.mjs';
let called = 0;
const request = {
  model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [],
  tool: 'memory_search',
  actor: { account: 'acct', agent: 'andrea', owner: 'owner-a', scope: 'private-telegram' },
  record: { account: 'acct', agent: 'andrea', owner: 'owner-a', scope: 'private-telegram' },
};
try {
  await recallBehindQuota(() => { called += 1; return 'answer'; }, request, null);
  console.log(JSON.stringify({ called, ok: true }));
} catch (error) {
  console.log(JSON.stringify({ called, code: error.code, message: error.message }));
}
"""
    completed = subprocess.run(
        ["node", "--input-type=module", "-e", program],
        cwd=REPO, text=True, capture_output=True, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    result = json.loads(completed.stdout)
    assert result["called"] == 0
    assert result["code"] == "route-rejected"
    assert "missing" in result["message"]
