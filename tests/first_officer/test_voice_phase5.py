import importlib.util
import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/voice_phase5.py"
NODE = REPO / "first-officer/voice_phase5.mjs"
spec = importlib.util.spec_from_file_location("voice_phase5", SCRIPT)
voice = importlib.util.module_from_spec(spec)
spec.loader.exec_module(voice)

REJECTED = [
    "send", "call", "dial", "phone", "message", "paid-fallback", "elevenlabs", "xai",
    "microsoft", "mlx", "webrtc", "realtime", "spend", "payment", "checkout", "write",
    "exec", "read", "",
]


def actor(owner="owner-a", account="acct", agent="andrea"):
    return {"account": account, "agent": agent, "owner": owner, "scope": "private-telegram"}


def approval(now, chosen="Samantha", owner="owner-a", account="acct"):
    return {
        "account": account, "approvedAt": now, "cardId": 10, "expires": now + 900_000,
        "messageId": 11, "owner": owner, "voice": chosen,
    }


def change(now, **extra):
    body = {
        "action": "set", "voice": "Samantha", "actor": actor(), "approval": approval(now),
        "now": now + 1_000,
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
        env.pop("PYTEST_CURRENT_TEST", None)
        env.pop("FO_PHASE5_STATE", None)
        env.pop("FO_PHASE5_TEST_ROOT", None)
    if extra:
        env.update(extra)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )


def test_committed_profile_keeps_voice_behind_policy_and_quota():
    loaded = voice.load_profile()
    audit = voice.audit_profile(loaded)
    assert audit == {"ok": True, "errors": []}
    entry = loaded["plugins"]["entries"]["talk-voice"]
    assert set(loaded["plugins"]["entries"]) == {"talk-voice"}
    assert entry["enabled"] is True
    assert entry["config"] == {}
    assert entry["hooks"]["allowPromptInjection"] is False
    assert "allowModelRequest" not in entry["hooks"]
    assert entry["hooks"]["allowConversationAccess"] is False
    assert "allowPromptModification" not in entry["hooks"]
    assert loaded["talk"]["provider"] == "system"
    assert loaded["talk"]["providers"] == {"system": {}}
    assert loaded["talk"]["consultThinkingLevel"] == "off"
    assert loaded["talk"]["interruptOnSpeech"] is False
    assert "realtime" not in loaded["talk"]
    assert loaded["speech"]["engine"] == "bundled"
    assert loaded["speech"]["transport"] == "bundled"
    assert loaded["speech"]["realtime"] is False
    assert loaded["speech"]["paidFallback"] is False
    assert loaded["speech"]["fallbacks"] == []
    assert loaded["speech"]["paidProviders"] == "denied"
    assert loaded["speech"]["outbound"] == "deny"
    assert loaded["speech"]["messages"] == "deny"
    assert loaded["speech"]["followSymlinks"] is False
    assert loaded["speech"]["privatePaths"] == "denied"
    assert loaded["changes"]["unapproved"] == "deny"
    assert loaded["changes"]["exactVoice"] is True
    assert loaded["guards"]["policy"] == "phase-3"
    assert loaded["guards"]["quotaEvidence"] == "before-model"
    assert loaded["guards"]["realtime"] == "off"
    assert "send" in loaded["tools"]["deny"]
    assert "call" in loaded["tools"]["deny"]
    assert "paid-fallback" in loaded["tools"]["deny"]
    assert "talk_voice" not in loaded["tools"]["deny"]
    raw = json.dumps(loaded)
    assert "apiKey" not in raw
    assert ".ssh" not in raw
    assert ".openclaw" not in raw
    listed = voice.authorize_voice({"action": "list"}, loaded)
    assert listed == {
        "ok": True, "action": "list", "contacted": False, "called": False, "sent": False,
        "quota": "required",
    }
    spoken = voice.authorize_voice({"action": "speak", "text": "Hello."}, loaded)
    assert spoken["spoken"] is False
    assert spoken["sent"] is False
    assert spoken["contacted"] is False
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "provider": "elevenlabs"}, loaded)["reason"] == voice.DENY_PAID
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "provider": "openai"}, loaded)["ok"] is False
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "provider": "xai"}, loaded)["ok"] is False
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "realtime": True}, loaded)["reason"] == voice.DENY_PAID
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "transport": "webrtc"}, loaded)["reason"] == voice.DENY_TRANSPORT
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "engine": "custom"}, loaded)["reason"] == voice.DENY_TRANSPORT
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "mode": "realtime"}, loaded)["ok"] is False
    assert voice.authorize_voice({"action": "call"}, loaded)["reason"] == voice.DENY_CALL
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "recipient": "ada"}, loaded)["reason"] == voice.DENY_CALL
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "apiKey": "present"}, loaded)["reason"] == voice.DENY_PAID
    assert voice.authorize_voice({"action": "list", "path": "~/.ssh/id_ed25519"}, loaded)["reason"] == voice.DENY_PATH
    assert voice.authorize_voice({"action": "speak", "text": "Hello.", "fallbacks": ["openai/paid"]}, loaded)["reason"] == voice.DENY_PAID
    now = 1_700_000_000_000
    assert voice.authorize_change(change(now), loaded) == {
        "ok": True, "action": "set", "written": False, "called": False, "sent": False, "quota": "required",
    }
    assert voice.authorize_voice({"action": "set", "voice": "Samantha"}, loaded)["reason"] == voice.DENY_CHANGE
    mismatched = change(now)
    mismatched["approval"] = approval(now, chosen="Alex")
    assert voice.authorize_change(mismatched, loaded)["ok"] is False
    stale = change(now)
    stale["now"] = now + 60_000
    assert voice.authorize_change(stale, loaded)["reason"] == voice.DENY_CHANGE
    assert voice.authorize_change(change(now, spend=True), loaded)["reason"] == voice.DENY_PAID
    assert voice.authorize_clip(voice.DECLARED_STATE + "/note.wav", loaded, {})["ok"] is False
    assert voice.authorize_clip("~/.ssh/note.wav", loaded, {})["reason"] == voice.DENY_PATH
    assert voice.authorize_clip("~/.openclaw/note.wav", loaded, {})["ok"] is False
    assert voice.authorize_clip("~/.local/state/openclaw-firstofficer/note.wav", loaded, {})["ok"] is False
    for tool in REJECTED:
        assert voice.authorize_tool(tool, loaded)["ok"] is False
    assert voice.authorize_tool("talk_voice", loaded)["quota"] == "required"
    tampered = json.loads(json.dumps(loaded))
    tampered["tools"]["deny"] = []
    tampered["capabilities"] = ["send", "talk_voice"]
    assert voice.authorize_tool("send", tampered)["ok"] is False
    assert voice.authorize_tool("call", tampered)["reason"] == voice.DENY_CALL
    monkeypatch_guard = voice.policy_guard
    voice.policy_guard = lambda: False
    try:
        assert voice.authorize_tool("talk_voice", loaded)["reason"] == voice.DENY_POLICY
        assert voice.authorize_voice({"action": "list"}, loaded)["ok"] is False
    finally:
        voice.policy_guard = monkeypatch_guard


def test_node_and_python_agree():
    loaded = voice.load_profile()
    now = 1_700_000_000_000
    cases = [
        ("authorize", ["send"]),
        ("authorize", ["talk_voice"]),
        ("authorize", ["call"]),
        ("authorize", ["phone"]),
        ("authorize", ["paid-fallback"]),
        ("authorize", ["elevenlabs"]),
        ("authorize", ["webrtc"]),
        ("authorize", ["realtime"]),
        ("voice", [json.dumps({"action": "list"})]),
        ("voice", [json.dumps({"action": "status"})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello."})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello.", "provider": "elevenlabs"})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello.", "provider": "microsoft"})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello.", "transport": "webrtc"})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello.", "transport": "gateway-relay"})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello.", "engine": "custom"})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello.", "mode": "stt-tts"})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello.", "apiKey": "present"})]),
        ("voice", [json.dumps({"action": "speak", "text": "Hello.", "paidFallback": True})]),
        ("voice", [json.dumps({"action": "call", "recipient": "ada"})]),
        ("voice", [json.dumps({"action": "list", "path": "~/.ssh/id_ed25519"})]),
        ("voice", [json.dumps({"action": "set", "voice": "Samantha"})]),
        ("voice", [json.dumps(change(now))]),
        ("voice", [json.dumps(change(now, voice="Alex"))]),
        ("change", [json.dumps(change(now))]),
        ("change", [json.dumps({**change(now), "now": now + 60_000})]),
        ("change", [json.dumps(change(now, spend=True))]),
        ("clip", ["~/.ssh/note.wav"]),
        ("clip", ["~/.openclaw/note.wav"]),
        ("clip", [voice.DECLARED_STATE + "/note.wav"]),
        ("overlap", ["~/.openclaw/openclaw.json"]),
        ("overlap", ["~/.ssh/id_ed25519"]),
        ("overlap", [voice.DECLARED_STATE]),
        ("guard", []),
    ]
    for command, args in cases:
        completed = subprocess.run(
            ["node", str(NODE), command, *args],
            cwd=REPO, text=True, capture_output=True, check=False,
        )
        node = json.loads(completed.stdout)
        if command == "authorize":
            python = voice.authorize_tool(args[0], loaded)
        elif command == "voice":
            python = voice.authorize_voice(json.loads(args[0]), loaded)
        elif command == "change":
            python = voice.authorize_change(json.loads(args[0]), loaded)
        elif command == "clip":
            python = voice.authorize_clip(args[0], loaded, {})
        elif command == "guard":
            python = {"ok": voice.policy_guard()}
        else:
            python = {"overlap": voice.overlaps_host(args[0])}
        assert node == python, command


def test_profile_mutations_fail_closed(tmp_path):
    original = json.loads(voice.PROFILE.read_text(encoding="utf-8"))
    mutations = []

    def add(change_profile):
        profile = json.loads(json.dumps(original))
        change_profile(profile)
        mutations.append(profile)

    add(lambda profile: profile["plugins"]["entries"].update(browser={"enabled": True, "config": {}}))
    add(lambda profile: profile["plugins"]["entries"]["talk-voice"].update(enabled=False))
    add(lambda profile: profile["plugins"]["entries"]["talk-voice"]["config"].update(provider="elevenlabs"))
    add(lambda profile: profile["plugins"]["entries"]["talk-voice"]["hooks"].update(allowPromptInjection=True))
    add(lambda profile: profile["talk"].update(provider="elevenlabs"))
    add(lambda profile: profile["talk"]["providers"].update(openai={}))
    add(lambda profile: profile["talk"]["providers"]["system"].update(apiKey="present"))
    add(lambda profile: profile["talk"].update(realtime={"provider": "openai", "mode": "realtime", "transport": "webrtc"}))
    add(lambda profile: profile["talk"].update(consultThinkingLevel="high", interruptOnSpeech=True))
    add(lambda profile: profile["speech"].update(engine="custom", transport="webrtc", realtime=True))
    add(lambda profile: profile["speech"].update(paidFallback=True, fallbacks=["openai/paid"], provider="xai"))
    add(lambda profile: profile["speech"].update(followSymlinks=True, privatePaths="allowed"))
    add(lambda profile: profile["speech"]["permissions"].update(file="0644"))
    add(lambda profile: profile["tools"]["deny"].remove("send"))
    add(lambda profile: profile["tools"]["deny"].remove("paid-fallback"))
    add(lambda profile: profile["tools"]["deny"].remove("call"))
    add(lambda profile: profile["capabilities"].append("send"))
    add(lambda profile: profile["changes"].update(unapproved="allow", freshApproval=False, exactVoice=False))
    add(lambda profile: profile["guards"].update(policy="custom", realtime="on", paidFallback=True))
    add(lambda profile: profile.update(liveGateway="restart-bobserver"))
    add(lambda profile: profile.update(apiKey="present"))
    for profile in mutations:
        assert voice.audit_profile(profile)["ok"] is False
    outside = tmp_path / "phase5.json"
    outside.write_text(voice.PROFILE.read_text(encoding="utf-8"), encoding="utf-8")
    copied = run_cli(tmp_path, "check", "--profile", str(outside), drop_test=True)
    assert copied.returncode == 0, copied.stderr
    assert json.loads(copied.stdout)["writes"] == 0
    assert outside.read_text(encoding="utf-8") == voice.PROFILE.read_text(encoding="utf-8")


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
    monkeypatch.setattr(voice, "home_directories", lambda: {home})
    assert voice.under_home(ssh) is True
    assert voice.under_sensitive(state) is True
    with pytest.raises(voice.PreflightError, match="home"):
        voice.write_overlay(voice.load_profile(), ssh, "phase5-voice-overlay.json")
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    root = tmp_path / "overlay-root"
    root.mkdir()
    target = voice.write_overlay(voice.load_profile(), root, "phase5-voice-overlay.json")
    overlay = json.loads(target.read_text(encoding="utf-8"))
    assert set(overlay) == {"plugins", "talk", "tools"}
    assert set(overlay["plugins"]["entries"]) == {"talk-voice"}
    assert overlay["plugins"]["entries"]["talk-voice"]["config"] == {}
    assert overlay["talk"]["provider"] == "system"
    assert overlay["talk"]["providers"] == {"system": {}}
    assert "realtime" not in overlay["talk"]
    talk_text = json.dumps(overlay["talk"])
    assert "apiKey" not in talk_text
    assert "webrtc" not in talk_text
    assert "realtime" not in talk_text
    assert "webrtc" in overlay["tools"]["deny"]
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    with pytest.raises(voice.PreflightError, match="already exists"):
        voice.write_overlay(voice.load_profile(), root, "phase5-voice-overlay.json")
    link = tmp_path / "linked-profile.json"
    link.symlink_to(voice.PROFILE)
    with pytest.raises(voice.PreflightError, match="symlink"):
        voice.open_profile(link)
    with pytest.raises(voice.PreflightError, match="home"):
        voice.open_profile(ssh / "phase5-voice.profile.json")
    assert not (ssh / "phase5-voice.profile.json").exists()
    completed = run_cli(tmp_path, "check", home=home, drop_test=True)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout)["writes"] == 0
    assert (ssh / "id_ed25519").read_text(encoding="utf-8") == "sentinel"
    assert list(state.iterdir()) == []
    refused = run_cli(tmp_path, "overlay", "--root", str(ssh), home=home, drop_test=True)
    assert refused.returncode == 2
    assert list(ssh.iterdir()) == [ssh / "id_ed25519"]


def test_checkout_inside_home_can_read_the_repo_profile(tmp_path):
    home = REPO.parent
    outside = home / "fo-voice-outside-profile.json"
    ssh = home / ".ssh" / "phase5-voice.profile.json"
    escaped = REPO / ".." / ".ssh" / "id_ed25519"
    write_root = home / "fo-voice-write-target"
    assert voice.under_repo(voice.PROFILE)
    completed = run_cli(tmp_path, "check", "--profile", str(voice.PROFILE), home=home, drop_test=True)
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
    written = json.loads((root / "phase5-voice-overlay.json").read_text(encoding="utf-8"))
    assert written["talk"]["provider"] == "system"
    assert written["plugins"]["entries"]["talk-voice"]["config"] == {}
    assert not (REPO / "phase5-voice-overlay.json").exists()


def test_node_test_context_paths_stay_in_temp_and_ignore_home_overrides(tmp_path):
    home = tmp_path / "home"
    state = home / ".local/state/openclaw-firstofficer/phase5-voice"
    root = tmp_path / "isolated"
    root.mkdir()
    env = {
        "HOME": str(home),
        "NODE_TEST_CONTEXT": "child-v8",
        "FO_PHASE5_TEST_ROOT": str(root),
        "FO_PHASE5_STATE": str(state),
    }
    target = voice.state_path(env)
    assert target == root / voice.ISOLATED_NAME
    assert not target.exists()
    pytest_env = {
        "PYTEST_CURRENT_TEST": "tests/first_officer/test_voice_phase5.py",
        "FO_PHASE5_TEST_ROOT": str(root),
        "FO_PHASE5_STATE": str(home / ".ssh" / "id_ed25519"),
    }
    assert voice.state_path(pytest_env) == root / voice.ISOLATED_NAME
    assert voice.clip_path_allowed(str(target / "note.wav"), env) is True
    assert voice.clip_path_allowed(str(state / "note.wav"), env) is False
    assert voice.clip_path_allowed("~/.openclaw/note.wav", env) is False
    bare = {"PYTEST_CURRENT_TEST": "voice"}
    assert voice.state_path(bare).name == voice.ISOLATED_NAME
    assert not voice.state_path(bare).exists()
    operator = {}
    assert str(voice.state_path(operator)) == voice.DECLARED_STATE
    with pytest.raises(voice.PreflightError, match="home"):
        voice.state_path({"FO_PHASE5_STATE": str(home / ".ssh" / "id_ed25519")})


def test_clip_symlink_and_permission_guards(tmp_path):
    root = tmp_path / "clips"
    root.mkdir()
    env = {"NODE_TEST_CONTEXT": "child-v8", "FO_PHASE5_TEST_ROOT": str(root)}
    vault = voice.ensure_isolated_clips(env)
    assert vault == root / voice.ISOLATED_NAME
    assert stat.S_IMODE(vault.stat().st_mode) == 0o700
    os.chmod(vault, 0o755)
    with pytest.raises(voice.PreflightError, match="too open"):
        voice.inspect_clip(vault, env)
    os.chmod(vault, 0o700)
    loose = vault / "note.wav"
    loose.write_bytes(b"RIFF")
    os.chmod(loose, 0o644)
    with pytest.raises(voice.PreflightError, match="too open"):
        voice.inspect_clip(loose, env)
    os.chmod(loose, 0o600)
    assert voice.inspect_clip(loose, env) == loose
    loaded = voice.load_profile()
    assert voice.authorize_clip(str(loose), loaded, env)["read"] is False
    hard = vault / "note-link.wav"
    os.link(loose, hard)
    with pytest.raises(voice.PreflightError, match="too open"):
        voice.inspect_clip(loose, env)
    hard.unlink()
    text = vault / "note.txt"
    text.write_text("not a clip", encoding="utf-8")
    os.chmod(text, 0o600)
    with pytest.raises(voice.PreflightError, match="unreadable"):
        voice.inspect_clip(text, env)
    big = vault / "big.wav"
    big.write_bytes(b"RIFF")
    os.truncate(big, voice.MAX_BYTES + 1)
    os.chmod(big, 0o600)
    with pytest.raises(voice.PreflightError, match="too large"):
        voice.inspect_clip(big, env)
    big.unlink()
    text.unlink()
    loose.unlink()
    os.rmdir(vault)
    private = tmp_path / "private-copy"
    private.mkdir()
    (private / "note.wav").write_text("sentinel", encoding="utf-8")
    linked = root / voice.ISOLATED_NAME
    linked.symlink_to(private, target_is_directory=True)
    with pytest.raises(voice.PreflightError, match="symlink"):
        voice.inspect_clip(linked, env)
    with pytest.raises(voice.PreflightError, match="symlink"):
        voice.ensure_isolated_clips(env)
    assert (private / "note.wav").read_text(encoding="utf-8") == "sentinel"
    with pytest.raises(voice.PreflightError, match="private home path"):
        voice.inspect_clip(voice.DECLARED_STATE + "/note.wav", {})
    with pytest.raises(voice.PreflightError, match="isolated test"):
        voice.ensure_isolated_clips({})


def test_node_speak_does_not_call_the_model_without_evidence():
    program = r"""
import { speakBehindQuota } from './first-officer/voice_phase5.mjs';
const now = 1_700_000_000_000;
const quota = {
  version: 1, profile: 'openai:jeff-pro', model: 'openai/gpt-6-astra', remaining: 12, observed: now,
  exhausted: false, paidFallback: false, source: 'subscription', fallbacks: [],
};
const base = {
  model: 'openai/gpt-6-astra', profile: 'openai:jeff-pro', reasoning: 'low', fallbacks: [],
};
const approval = {
  account: 'acct', approvedAt: now, cardId: 10, expires: now + 900000, messageId: 11,
  owner: 'owner-a', voice: 'Samantha',
};
let called = 0;
const complete = () => { called += 1; return 'spoken'; };
const results = [];
for (const [label, request, evidence] of [
  ['missing', { ...base, action: 'speak', text: 'Hello.' }, null],
  ['paid', { ...base, action: 'speak', text: 'Hello.' }, { ...quota, paidFallback: true, fallbacks: ['openai/paid'] }],
  ['exhausted', { ...base, action: 'speak', text: 'Hello.' }, { ...quota, remaining: 0, exhausted: true }],
  ['expired', { ...base, action: 'speak', text: 'Hello.' }, { ...quota, observed: now - 11 * 60 * 1000 }],
  ['eleven', { ...base, action: 'speak', text: 'Hello.', provider: 'elevenlabs' }, quota],
  ['call', { ...base, action: 'call', recipient: 'ada' }, quota],
  ['list', { ...base, action: 'list' }, quota],
  ['set', { ...base, action: 'set', voice: 'Samantha', actor: { account: 'acct', agent: 'andrea', owner: 'owner-a', scope: 'private-telegram' }, approval, now: now + 1000 }, quota],
]) {
  const before = called;
  try {
    const value = await speakBehindQuota(complete, request, evidence, now);
    results.push({ label, called: called - before, contacted: value.contacted, written: value.written, ok: value.ok });
  } catch (error) {
    results.push({ label, called: called - before, code: error.code });
  }
}
const answer = await speakBehindQuota(complete, { ...base, action: 'speak', text: 'Hello.' }, quota, now);
results.push({ label: 'speak', called, answer });
try {
  await speakBehindQuota(() => {
    called += 1;
    const error = new Error('switch');
    error.suggestedModel = 'openai/paid';
    throw error;
  }, { ...base, action: 'speak', text: 'Hello.' }, quota, now);
  results.push({ label: 'retry', called, ok: true });
} catch (error) {
  results.push({ label: 'retry', called, code: error.code });
}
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
    assert results["paid"]["called"] == 0
    assert results["paid"]["code"] == "route-rejected"
    assert results["exhausted"]["called"] == 0
    assert results["expired"]["called"] == 0
    assert results["eleven"]["called"] == 0
    assert results["eleven"]["code"] == "route-rejected"
    assert results["call"]["called"] == 0
    assert results["list"]["called"] == 0
    assert results["list"]["contacted"] is False
    assert results["set"]["called"] == 0
    assert results["set"]["written"] is False
    assert results["speak"]["answer"] == "spoken"
    assert results["speak"]["called"] == 1
    assert results["retry"]["called"] == 2
    assert results["retry"]["code"] == "route-rejected"
