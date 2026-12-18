import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/policy_phase3.py"
NODE = REPO / "first-officer/policy_phase3.mjs"
spec = importlib.util.spec_from_file_location("policy_phase3", SCRIPT)
policy = importlib.util.module_from_spec(spec)
spec.loader.exec_module(policy)

REJECTED = [
    "send", "deploy", "merge", "imessage-send", "grok", "paid-fallback", "resend",
    "write", "edit", "exec", "read", "browser", "sessions_send", "cron", "subagents",
    "sessions_spawn", "", "../.ssh/id_ed25519",
]
TEXT = "I will be there at 6."
RECIPIENT = "bb:iMessage;-;self"


def actor(owner="owner-a", account="acct", agent="andrea"):
    return {"account": account, "agent": agent, "owner": owner, "scope": "private-telegram"}


def approval(now, text=TEXT, recipient=RECIPIENT, owner="owner-a", account="acct", message_id=11):
    return {
        "account": account, "approvedAt": now, "cardId": 10, "expires": now + 900_000,
        "messageId": message_id, "owner": owner, "recipient": recipient, "text": text,
    }


def draft(owner="owner-a"):
    return {"stage": "draft", "actor": actor(owner), "text": TEXT, "recipient": RECIPIENT}


def send(now, **extra):
    body = {
        "stage": "send", "actor": actor(), "text": TEXT, "recipient": RECIPIENT,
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
        env.pop("FO_POLICY_STATE", None)
        env.pop("FO_POLICY_TEST_ROOT", None)
    if extra:
        env.update(extra)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )


def test_committed_profile_keeps_draft_approve_and_send_apart():
    loaded = policy.load_profile()
    audit = policy.audit_profile(loaded)
    assert audit == {"ok": True, "errors": []}
    bridge = loaded["bridge"]
    assert bridge["id"] == "Andrea_NanoBot"
    assert bridge["stages"] == ["draft", "approve", "send"]
    assert bridge["autoSend"] is False
    assert bridge["source"] == policy.BRIDGE_SOURCE
    assert bridge["transport"] == policy.BRIDGE_TRANSPORT
    assert loaded["plugins"]["entries"]["policy"]["config"]["workspaceRepairs"] is False
    assert loaded["plugins"]["entries"]["policy"]["config"]["path"] == policy.DECLARED_POLICY
    assert loaded["cron"]["jobs"] == []
    assert loaded["cron"]["fallbacks"] == []
    assert loaded["cron"]["delivery"] == "none"
    assert loaded["agents"]["defaults"]["subagents"]["maxConcurrent"] == 1
    assert "send" in loaded["tools"]["deny"]
    assert "cron" not in loaded["tools"]["deny"]
    assert "subagents" not in loaded["tools"]["deny"]
    assert "send" in loaded["tools"]["subagents"]["tools"]["deny"]
    now = 1_700_000_000_000
    assert policy.authorize_stage(draft(), loaded) == {"ok": True, "stage": "draft", "sent": False}
    approved = policy.authorize_stage(
        {"stage": "approve", "actor": actor(), "text": TEXT, "recipient": RECIPIENT}, loaded,
    )
    assert approved["ok"] is True and approved["sent"] is False
    delivered = policy.authorize_stage(send(now), loaded)
    assert delivered == {"ok": True, "stage": "send", "sent": False, "dispatched": False}
    assert policy.authorize_stage(draft() | {"approval": approval(now)}, loaded)["ok"] is False
    assert policy.authorize_stage(send(now, text="A different sentence."), loaded)["ok"] is False
    assert policy.authorize_stage(send(now, recipient="bb:iMessage;-;other"), loaded)["ok"] is False
    stale = send(now)
    stale["now"] = now + 60_000
    assert policy.authorize_stage(stale, loaded)["ok"] is False
    assert policy.authorize_stage(send(now, autoSend=True), loaded)["ok"] is False
    assert policy.authorize_stage(send(now, spend=True), loaded)["ok"] is False
    stale_owner = send(now)
    stale_owner["approval"] = approval(now, owner="owner-b")
    stale_owner["actor"] = actor("owner-b")
    assert policy.authorize_stage(stale_owner, loaded)["ok"] is True
    mismatched = send(now)
    mismatched["actor"] = actor("owner-b")
    assert policy.authorize_stage(mismatched, loaded)["ok"] is False
    assert policy.authorize_runtime({"kind": "subagent"}, loaded)["quota"] == "required"
    assert policy.authorize_runtime({"kind": "cron", "tool": "cron"}, loaded)["ok"] is True
    assert policy.authorize_runtime({"kind": "cron", "tool": "send"}, loaded)["ok"] is False
    assert policy.authorize_runtime({"kind": "cron", "fallbacks": ["openai/paid"]}, loaded)["ok"] is False
    assert policy.authorize_runtime({"kind": "subagent", "delivery": "announce"}, loaded)["ok"] is False
    assert policy.authorize_runtime({"kind": "subagent", "model": "minimax/paid"}, loaded)["ok"] is False
    for tool in REJECTED:
        assert policy.authorize_tool(tool, loaded)["ok"] is False
    tampered = json.loads(json.dumps(loaded))
    tampered["tools"]["deny"] = []
    tampered["policy"]["tools"]["denyTools"] = []
    assert policy.authorize_tool("send", tampered)["ok"] is False
    assert policy.authorize_runtime({"kind": "cron"}, tampered)["ok"] is False
    assert policy.authorize_stage(send(now), tampered)["ok"] is False


def test_node_and_python_agree():
    loaded = policy.load_profile()
    now = 1_700_000_000_000
    cases = [
        ("authorize", ["send"]),
        ("authorize", ["paid-fallback"]),
        ("authorize", ["cron"]),
        ("authorize", ["subagents"]),
        ("stage", [json.dumps(draft())]),
        ("stage", [json.dumps({"stage": "approve", "actor": actor(), "text": TEXT, "recipient": RECIPIENT})]),
        ("stage", [json.dumps(send(now))]),
        ("stage", [json.dumps(send(now, text="Changed."))]),
        ("stage", [json.dumps(send(now, autoSend=True))]),
        ("stage", [json.dumps(draft() | {"model": policy.MODEL})]),
        ("runtime", [json.dumps({"kind": "subagent"})]),
        ("runtime", [json.dumps({"kind": "cron", "tool": "cron", "delivery": "none"})]),
        ("runtime", [json.dumps({"kind": "cron", "fallbacks": ["openai/paid"]})]),
        ("runtime", [json.dumps({"kind": "subagent", "tool": "send"})]),
        ("overlap", ["~/.openclaw/openclaw.json"]),
        ("overlap", ["~/.ssh/id_ed25519"]),
        ("overlap", [policy.DECLARED_POLICY]),
    ]
    for command, args in cases:
        completed = subprocess.run(
            ["node", str(NODE), command, *args],
            cwd=REPO, text=True, capture_output=True, check=False,
        )
        node = json.loads(completed.stdout)
        if command == "authorize":
            python = policy.authorize_tool(args[0], loaded)
        elif command == "stage":
            python = policy.authorize_stage(json.loads(args[0]), loaded)
        elif command == "runtime":
            python = policy.authorize_runtime(json.loads(args[0]), loaded)
        else:
            python = {"overlap": policy.overlaps_host(args[0])}
        assert node == python


def test_profile_mutations_fail_closed(tmp_path):
    original = json.loads(policy.PROFILE.read_text(encoding="utf-8"))
    mutations = []

    def add(change):
        profile = json.loads(json.dumps(original))
        change(profile)
        mutations.append(profile)

    add(lambda profile: profile["plugins"]["entries"].update(browser={"enabled": True}))
    add(lambda profile: profile["plugins"]["entries"]["policy"].update(enabled=False))
    add(lambda profile: profile["plugins"]["entries"]["policy"]["config"].update(workspaceRepairs=True))
    add(lambda profile: profile["plugins"]["entries"]["policy"]["config"].update(path="~/.openclaw/policy.jsonc"))
    add(lambda profile: profile["plugins"]["entries"]["policy"]["config"].update(path="~/.ssh/policy.jsonc"))
    add(lambda profile: profile["plugins"]["entries"]["policy"]["hooks"].update(allowPromptInjection=True))
    add(lambda profile: profile["bridge"].update(autoSend=True))
    add(lambda profile: profile["bridge"].update(stages=["draft", "send"]))
    add(lambda profile: profile["bridge"].update(source="first-officer/policy_phase3.py"))
    add(lambda profile: profile["bridge"].update(modelOnDraft=True, spend=True))
    add(lambda profile: profile["bridge"].update(approvalWindowSeconds=0))
    add(lambda profile: profile["tools"]["deny"].remove("send"))
    add(lambda profile: profile["tools"]["deny"].remove("paid-fallback"))
    add(lambda profile: profile["tools"]["subagents"]["tools"]["deny"].remove("send"))
    add(lambda profile: profile["policy"]["tools"]["denyTools"].remove("send"))
    add(lambda profile: profile["policy"]["tools"]["elevated"].update(allow=True))
    add(lambda profile: profile["policy"]["execApprovals"]["agents"].update(allowAutoAllowSkills=True))
    add(lambda profile: profile["policy"]["gateway"]["remote"].update(allow=True))
    add(lambda profile: profile["policy"]["models"]["providers"]["allow"].append("anthropic"))
    add(lambda profile: profile["policy"]["models"]["providers"]["allow"].append("litellm"))
    add(lambda profile: profile["policy"]["tools"]["exec"]["allowHosts"].append("node"))
    add(lambda profile: profile["policy"]["gateway"]["exposure"]["allowBinds"].append("lan"))
    add(lambda profile: profile["policy"]["gateway"]["exposure"].update(allowNonLoopbackBind=True))
    add(lambda profile: profile["agents"]["defaults"]["subagents"].update(maxConcurrent=8))
    add(lambda profile: profile["cron"].update(delivery="announce", fallbacks=["openai/paid"]))
    add(lambda profile: profile["cron"]["jobs"].append({"delivery": "announce"}))
    add(lambda profile: profile["cron"].update(model="minimax/paid", sessionRetention="24h"))
    add(lambda profile: profile["guards"].update(paidFallback=True, policy="custom"))
    add(lambda profile: profile.update(apiKey="placeholder"))
    add(lambda profile: profile.update(sqlite=":memory:"))
    for profile in mutations:
        audit = policy.audit_profile(profile)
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
    monkeypatch.setattr(policy, "home_directories", lambda: {home})
    assert policy.under_home(ssh) is True
    assert policy.overlaps_host(openclaw / "openclaw.json") is True
    with pytest.raises(policy.PreflightError, match="home"):
        policy.write_overlay(policy.load_profile(), ssh, "phase3-policy-overlay.json")
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    root = tmp_path / "overlay-root"
    root.mkdir()
    target = policy.write_overlay(policy.load_profile(), root, "phase3-policy-overlay.json")
    overlay = json.loads(target.read_text(encoding="utf-8"))
    assert set(overlay) == {"agents", "cron", "plugins", "tools"}
    assert overlay["cron"] == {"sessionRetention": False}
    assert overlay["plugins"]["entries"]["policy"]["config"]["workspaceRepairs"] is False
    assert "jobs" not in overlay["cron"]
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(policy.PreflightError, match="already exists"):
        policy.write_overlay(policy.load_profile(), root, "phase3-policy-overlay.json")
    link = tmp_path / "linked-profile.json"
    link.symlink_to(policy.PROFILE)
    with pytest.raises(policy.PreflightError, match="symlink"):
        policy.open_profile(link)
    with pytest.raises(policy.PreflightError, match="home"):
        policy.open_profile(ssh / "phase3-policy.profile.json")
    completed = run_cli(tmp_path, "check", home=home, drop_test=True)
    assert completed.returncode == 0
    assert json.loads(completed.stdout)["writes"] == 0
    refused = run_cli(tmp_path, "overlay", "--root", str(ssh), home=home, drop_test=True)
    assert refused.returncode == 2
    assert sorted(path.name for path in ssh.iterdir()) == ["id_ed25519"]
    assert list(state.iterdir()) == []
    escaped = run_cli(tmp_path, "overlay", "--root", str(root), "--output", "../.ssh/id_ed25519", home=home, drop_test=True)
    assert escaped.returncode == 2
    repo_write = run_cli(tmp_path, "overlay", "--root", str(REPO), home=home, drop_test=True)
    assert repo_write.returncode == 2


def test_checkout_inside_home_can_read_the_repo_profile(tmp_path):
    home = REPO.parent
    outside = home / "fo-policy-outside-profile.json"
    ssh = home / ".ssh" / "phase3-policy.profile.json"
    escaped = REPO / ".." / ".ssh" / "id_ed25519"
    write_root = home / "fo-policy-write-target"
    assert policy.under_repo(policy.PROFILE)
    completed = run_cli(tmp_path, "check", "--profile", str(policy.PROFILE), home=home, drop_test=True)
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
    written = json.loads((root / "phase3-policy-overlay.json").read_text(encoding="utf-8"))
    assert written["agents"]["defaults"]["subagents"]["maxConcurrent"] == 1
    assert not (REPO / "phase3-policy-overlay.json").exists()


def test_node_test_context_paths_stay_in_temp_and_ignore_home_overrides(tmp_path):
    home = tmp_path / "home"
    ssh = home / ".ssh"
    openclaw = home / ".openclaw"
    state = home / ".local" / "state"
    ssh.mkdir(parents=True)
    openclaw.mkdir()
    state.mkdir(parents=True)
    (ssh / "id_ed25519").write_text("sentinel", encoding="utf-8")
    (openclaw / "openclaw.json").write_text("{}\n", encoding="utf-8")
    root = tmp_path / "isolated"
    root.mkdir(mode=0o700)
    declared = run_cli(tmp_path, "path", home=home, drop_test=True)
    assert declared.returncode == 0, declared.stderr
    assert json.loads(declared.stdout) == {"ok": True, "path": policy.DECLARED_POLICY, "writes": 0}
    assert not (home / ".local" / "state" / "openclaw-firstofficer").exists()
    escaped = run_cli(
        tmp_path, "path", home=home, drop_test=True,
        extra={"FO_POLICY_STATE": str(ssh / "policy.jsonc")},
    )
    assert escaped.returncode == 2
    assert not (ssh / "policy.jsonc").exists()
    isolated = run_cli(
        tmp_path, "path", home=home,
        extra={
            "NODE_TEST_CONTEXT": "child-v8",
            "FO_POLICY_TEST_ROOT": str(root),
            "FO_POLICY_STATE": str(openclaw / "policy.jsonc"),
        },
    )
    assert isolated.returncode == 0, isolated.stderr
    body = json.loads(isolated.stdout)
    assert body["writes"] == 0
    assert body["path"] == str(root / policy.ISOLATED_NAME)
    assert not (root / policy.ISOLATED_NAME).exists()
    env = {"NODE_TEST_CONTEXT": "child-v8", "FO_POLICY_TEST_ROOT": str(root), "FO_POLICY_STATE": str(ssh)}
    assert policy.policy_state_path(env) == root / policy.ISOLATED_NAME
    assert policy.policy_path_allowed(policy.DECLARED_POLICY, env) is False
    assert policy.policy_path_allowed(str(root / policy.ISOLATED_NAME), env) is True
    with pytest.raises(policy.PreflightError, match="isolated temp"):
        policy.policy_state_path({"NODE_TEST_CONTEXT": "1", "FO_POLICY_TEST_ROOT": str(ssh)})
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    node_env = os.environ.copy()
    node_env.update(HOME=str(home), NODE_TEST_CONTEXT="child-v8", FO_POLICY_TEST_ROOT=str(root), FO_POLICY_STATE=str(ssh))
    node_path = subprocess.run(["node", str(NODE), "path"], cwd=tmp_path, env=node_env, text=True, capture_output=True, check=False)
    assert node_path.returncode == 0, node_path.stderr
    assert json.loads(node_path.stdout)["path"] == body["path"]


def test_policy_symlink_and_permission_guards(tmp_path):
    root = tmp_path / "isolated"
    root.mkdir(mode=0o700)
    env = {"NODE_TEST_CONTEXT": "child-v8", "FO_POLICY_TEST_ROOT": str(root)}
    directory = policy.ensure_isolated_policy(env)
    assert stat.S_IMODE(directory.lstat().st_mode) == 0o700
    assert policy.inspect_policy(directory, env) == directory
    os.chmod(directory, 0o755)
    with pytest.raises(policy.PreflightError, match="too open"):
        policy.inspect_policy(directory, env)
    os.chmod(directory, 0o700)
    loose = directory / "policy.jsonc"
    loose.write_text("{}\n", encoding="utf-8")
    os.chmod(loose, 0o644)
    with pytest.raises(policy.PreflightError, match="too open"):
        policy.inspect_policy(loose, env)
    os.chmod(loose, 0o600)
    assert policy.inspect_policy(loose, env) == loose
    hard = directory / "policy-link.jsonc"
    os.link(loose, hard)
    with pytest.raises(policy.PreflightError, match="too open"):
        policy.inspect_policy(loose, env)
    hard.unlink()
    target = tmp_path / "host-copy"
    target.mkdir()
    (target / "openclaw.json").write_text("sentinel", encoding="utf-8")
    loose.unlink()
    os.rmdir(directory)
    linked = root / policy.ISOLATED_NAME
    linked.symlink_to(target, target_is_directory=True)
    with pytest.raises(policy.PreflightError, match="symlink"):
        policy.inspect_policy(linked, env)
    with pytest.raises(policy.PreflightError, match="symlink"):
        policy.ensure_isolated_policy(env)
    assert (target / "openclaw.json").read_text(encoding="utf-8") == "sentinel"
    with pytest.raises(policy.PreflightError, match="home directory"):
        policy.inspect_policy(policy.DECLARED_POLICY, {})


def test_node_action_does_not_call_the_model_for_draft_or_send():
    program = r"""
import { actBehindQuota } from './first-officer/policy_phase3.mjs';
let called = 0;
const now = 1700000000000;
const actor = { account: 'acct', agent: 'andrea', owner: 'owner-a', scope: 'private-telegram' };
const text = 'I will be there at 6.';
const recipient = 'bb:iMessage;-;self';
const send = {
  stage: 'send', actor, text, recipient, now: now + 1000,
  approval: {
    account: 'acct', approvedAt: now, cardId: 10, expires: now + 900000,
    messageId: 11, owner: 'owner-a', recipient, text,
  },
};
const cron = {
  kind: 'cron', tool: 'cron', delivery: 'none', model: 'openai/gpt-6-astra',
  profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [],
};
try {
  const drafted = await actBehindQuota(() => { called += 1; }, { stage: 'draft', actor, text, recipient }, null, now);
  const sent = await actBehindQuota(() => { called += 1; }, send, null, now);
  let cronCode = '';
  try {
    await actBehindQuota(() => { called += 1; return 'ran'; }, cron, null, now);
  } catch (error) {
    cronCode = error.code;
  }
  console.log(JSON.stringify({ called, drafted: drafted.sent, sent: sent.dispatched, cronCode }));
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
    assert result["drafted"] is False
    assert result["sent"] is False
    assert result["cronCode"] == "route-rejected"
