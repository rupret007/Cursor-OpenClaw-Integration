import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/mcp_phase1.py"
spec = importlib.util.spec_from_file_location("mcp_phase1", SCRIPT)
mcp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mcp)

READ_ONLY = ["convert_time", "get_current_time", "get_time_ago"]
REJECTED = [
    "send", "deploy", "merge", "imessage-send", "grok", "paid-fallback", "resend",
    "git_commit", "git_add", "git_checkout", "git_merge", "fetch", "write", "edit",
    "read", "browser", "create_or_update_file", "push_files", "merge_pull_request",
    "time__git_commit", "filesystem__get_current_time", "resources_read",
    "", "../.ssh/id_ed25519", "time__get_current_time__extra",
]


def run_cli(tmp_path, *args, home=None):
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    if home is not None:
        env["HOME"] = str(home)
    completed = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    return completed


def test_committed_profile_allowlists_reads_and_rejects_writes():
    profile = mcp.load_profile()
    audit = mcp.audit_profile(profile)
    assert audit == {"ok": True, "errors": []}
    assert profile["mcp"]["servers"]["time"]["command"] == "uvx"
    assert profile["mcp"]["servers"]["time"]["args"] == ["mcp-server-time", "--local-timezone=America/Chicago"]
    assert profile["plugins"]["entries"]["mcp-events"].get("config") is None
    assert profile["plugins"]["entries"]["mcp-relay"]["hooks"]["allowConversationAccess"] is False
    assert profile["plugins"]["entries"]["mcp-relay"]["hooks"]["allowPromptInjection"] is False
    assert "allowModelRequest" not in profile["plugins"]["entries"]["mcp-relay"]["hooks"]
    for tool in READ_ONLY:
        assert mcp.authorize_tool(tool, profile)["ok"] is True
        assert mcp.authorize_tool("time__" + tool, profile)["ok"] is True
    for tool in REJECTED:
        assert mcp.authorize_tool(tool, profile)["ok"] is False
    assert mcp.authorize_tool("get_current_time", None)["ok"] is False
    tampered = json.loads(json.dumps(profile))
    tampered["mcp"]["servers"]["time"]["toolFilter"]["include"].extend(["git_commit", "send", "fetch"])
    tampered["tools"]["deny"] = []
    for tool in ("git_commit", "send", "fetch", "time__write", "browser"):
        assert mcp.authorize_tool(tool, tampered)["ok"] is False
    assert mcp.authorize_tool("get_time_ago", tampered)["ok"] is True


def test_node_and_python_agree_on_each_tool():
    cases = READ_ONLY + ["time__" + name for name in READ_ONLY] + REJECTED + ["TIME__GET_CURRENT_TIME"]
    for tool in cases:
        completed = subprocess.run(
            ["node", str(REPO / "first-officer/mcp_phase1.mjs"), "authorize", tool],
            cwd=REPO, text=True, capture_output=True, check=False,
        )
        node = json.loads(completed.stdout)
        python = mcp.authorize_tool(tool, mcp.load_profile())
        assert node["ok"] is python["ok"]


def test_profile_mutations_fail_closed(tmp_path):
    original = json.loads(mcp.PROFILE.read_text(encoding="utf-8"))
    mutations = []

    def add(change):
        profile = json.loads(json.dumps(original))
        change(profile)
        mutations.append(profile)

    add(lambda profile: profile["mcp"]["servers"].update(filesystem={"command": "npx", "args": ["server-filesystem"]}))
    add(lambda profile: profile["mcp"]["servers"]["time"].update(url="https://example.com/mcp"))
    add(lambda profile: profile["mcp"]["servers"]["time"].update(env={"GITHUB_TOKEN": "value"}))
    add(lambda profile: profile["mcp"]["servers"]["time"]["args"].append("--repository"))
    add(lambda profile: profile["plugins"]["entries"]["mcp-events"].update(config={"callbackOrigin": "https://events.example.com"}))
    add(lambda profile: profile["plugins"]["entries"]["mcp-relay"]["config"].update(relayUrl="https://mcp.openclaw.ai/mcp?token=1"))
    add(lambda profile: profile["plugins"]["entries"]["mcp-relay"]["hooks"].update(allowConversationAccess=True))
    add(lambda profile: profile["plugins"]["entries"].update(browser={"enabled": True}))
    add(lambda profile: profile["mcp"]["servers"]["time"]["toolFilter"]["include"].append("git_commit"))
    add(lambda profile: profile["tools"]["deny"].remove("send"))
    add(lambda profile: profile["guards"].update(paidFallback=True))
    add(lambda profile: profile.update(apiKey="placeholder"))
    add(lambda profile: profile["plugins"]["entries"]["mcp-relay"]["hooks"].update(allowPromptInjection=True))
    for profile in mutations:
        audit = mcp.audit_profile(profile)
        assert audit["ok"] is False
        path = tmp_path / "profile.json"
        path.write_text(json.dumps(profile), encoding="utf-8")
        before = path.read_bytes()
        completed = run_cli(tmp_path, "check", "--profile", str(path))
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
    monkeypatch.setattr(mcp, "home_directories", lambda: {home, Path(os.environ.get("HOME", home))})
    assert mcp.under_home(ssh) is True
    with pytest.raises(mcp.PreflightError, match="home"):
        mcp.write_overlay(mcp.load_profile(), ssh, "phase1-mcp-overlay.json")
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    assert list(ssh.iterdir()) == [ssh / "id_ed25519"]
    root = tmp_path / "overlay-root"
    root.mkdir()
    target = mcp.write_overlay(mcp.load_profile(), root, "phase1-mcp-overlay.json")
    overlay = json.loads(target.read_text(encoding="utf-8"))
    assert set(overlay) == {"plugins", "mcp", "tools"}
    assert overlay["mcp"]["servers"]["time"]["toolFilter"]["include"] == READ_ONLY
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(mcp.PreflightError, match="already exists"):
        mcp.write_overlay(mcp.load_profile(), root, "phase1-mcp-overlay.json")
    link = tmp_path / "linked-profile.json"
    link.symlink_to(mcp.PROFILE)
    with pytest.raises(mcp.PreflightError, match="symlink"):
        mcp.open_profile(link)
    with pytest.raises(mcp.PreflightError, match="home"):
        mcp.open_profile(home / ".ssh" / "phase1-readonly.profile.json")
    assert not (home / ".ssh" / "phase1-readonly.profile.json").exists()
    completed = run_cli(tmp_path, "check", home=home)
    assert completed.returncode == 0
    assert json.loads(completed.stdout)["writes"] == 0
    refused = run_cli(tmp_path, "overlay", "--root", str(ssh), home=home)
    assert refused.returncode == 2
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    assert sorted(path.name for path in ssh.iterdir()) == ["id_ed25519"]
    assert sorted(path.name for path in openclaw.iterdir()) == ["openclaw.json"]
    assert list(state.iterdir()) == []
    escaped = run_cli(tmp_path, "overlay", "--root", str(root), "--output", "../.ssh/id_ed25519", home=home)
    assert escaped.returncode == 2
    repo_write = run_cli(tmp_path, "overlay", "--root", str(REPO), home=home)
    assert repo_write.returncode == 2


def test_checkout_inside_home_can_read_the_repo_profile(tmp_path):
    home = REPO.parent
    outside = home / "fo-mcp-outside-profile.json"
    ssh = home / ".ssh" / "phase1-readonly.profile.json"
    escaped = REPO / ".." / ".ssh" / "id_ed25519"
    write_root = home / "fo-mcp-write-target"
    assert mcp.under_repo(mcp.PROFILE)
    completed = run_cli(tmp_path, "check", "--profile", str(mcp.PROFILE), home=home)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["writes"] == 0
    for path in (outside, ssh, escaped):
        refused = run_cli(tmp_path, "check", "--profile", str(path), home=home)
        assert refused.returncode == 2
        assert "home directory" in refused.stderr
    assert not outside.exists()
    refused_write = run_cli(tmp_path, "overlay", "--root", str(write_root), home=home)
    assert refused_write.returncode == 2
    assert not write_root.exists()
    root = tmp_path / "overlay-root"
    root.mkdir()
    overlay = run_cli(tmp_path, "overlay", "--root", str(root), home=home)
    assert overlay.returncode == 0, overlay.stderr
    written = json.loads((root / "phase1-mcp-overlay.json").read_text(encoding="utf-8"))
    assert written["mcp"]["servers"]["time"]["toolFilter"]["include"] == READ_ONLY
    assert "mcp-events" not in written["plugins"]["entries"]
    refused_origin = run_cli(tmp_path, "overlay", "--root", str(root), "--output", "rejected.json",
                             "--callback-origin", "http://callbacks.example.com", home=home)
    assert refused_origin.returncode == 2
    assert not (root / "rejected.json").exists()
    accepted = run_cli(tmp_path, "overlay", "--root", str(root), "--output", "with-events.json",
                       "--callback-origin", "https://callbacks.example.com/path", home=home)
    assert accepted.returncode == 2
    accepted = run_cli(tmp_path, "overlay", "--root", str(root), "--output", "with-events.json",
                       "--callback-origin", "https://callbacks.example.com", home=home)
    assert accepted.returncode == 0, accepted.stderr
    events = json.loads((root / "with-events.json").read_text(encoding="utf-8"))["plugins"]["entries"]["mcp-events"]
    assert events["config"] == {"callbackOrigin": "https://callbacks.example.com"}
    assert events["hooks"]["allowPromptInjection"] is False
    assert not (REPO / "phase1-mcp-overlay.json").exists()


def test_node_quota_gate_does_not_call_the_model_without_evidence():
    program = r"""
import { callModelBehindQuota } from './first-officer/mcp_phase1.mjs';
let called = 0;
const request = { model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [] };
try {
  await callModelBehindQuota(() => { called += 1; return 'answer'; }, request, null);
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
