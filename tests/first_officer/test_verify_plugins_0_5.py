import json
import os
from pathlib import Path
import subprocess
import sys


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/verify_plugins_0_5.py"
sys.path.insert(0, str(REPO / "first-officer"))
sys.path.insert(0, str(REPO / "tests/first_officer"))
import phases_0_5_rollout as rollout  # noqa: E402
import test_phases_0_5_rollout as phases  # noqa: E402
import verify_plugins_0_5 as verify  # noqa: E402


def merged(tmp_path):
    state, config, _bundle = phases.make_state(tmp_path)
    live = json.loads(config.read_text(encoding="utf-8"))
    return rollout.merge_config(live, "", state)[0]


def test_merged_config_skips_headless_limits_and_passes(tmp_path):
    config = merged(tmp_path)
    before = json.dumps(config)
    report = verify.verify_config(config, env={})
    assert json.dumps(config) == before
    assert report["ok"] is True and report["writes"] == 0
    assert report["plugins"]["mcp-relay"]["status"] == "ok"
    assert report["plugins"]["active-memory"]["status"] == "ok"
    assert report["plugins"]["memory-wiki"]["status"] == "ok"
    assert report["plugins"]["policy"]["status"] == "ok"
    assert report["plugins"]["web-readability"]["status"] == "ok"
    assert report["plugins"]["document-extract"]["status"] == "ok"
    assert report["plugins"]["browser"]["status"] == "ok"
    assert report["plugins"]["cua-computer"] == {"status": "skipped", "registered": True, "reason": "no-display"}
    assert report["plugins"]["talk-voice"] == {"status": "skipped", "registered": True, "reason": "realtime-off"}
    broken = json.loads(before)
    del broken["plugins"]["entries"]["mcp-relay"]
    failed = verify.verify_config(broken, env={})
    assert failed["ok"] is False
    assert failed["plugins"]["mcp-relay"]["status"] == "fail"
    assert failed["plugins"]["cua-computer"]["status"] == "skipped"
    realtime = json.loads(before)
    realtime["talk"]["realtime"] = True
    voice = verify.verify_config(realtime, env={})
    assert voice["ok"] is False
    assert voice["plugins"]["talk-voice"]["status"] == "fail"
    shown = json.loads(before)
    shown["plugins"]["entries"]["cua-computer"]["config"]["driverPath"] = "/tmp/driver"
    computer = verify.verify_config(shown, env={})
    assert computer["plugins"]["cua-computer"]["status"] == "fail"
    drifted = json.loads(before)
    drifted["gateway"]["bind"] = "lan"
    drift = verify.verify_config(drifted, env={})
    assert drift["ok"] is False
    assert drift["writes"] == 0
    assert drift["plugins"]["policy"]["reason"] == "policy drift"
    assert "policy/gateway-non-loopback-bind" in drift["plugins"]["policy"]["findings"]
    assert any(item["checkId"] == "policy/gateway-non-loopback-bind" for item in drift["findings"])
    live = json.loads(before)
    live.setdefault("tools", {}).setdefault("exec", {})["host"] = "gateway"
    live.setdefault("gateway", {})["bind"] = "tailnet"
    live.setdefault("models", {}).setdefault("providers", {})["litellm"] = {
        "baseUrl": "http://localhost:4000/v1",
    }
    accepted = verify.verify_config(live, env={})
    assert accepted["ok"] is True
    assert accepted["plugins"]["policy"]["status"] == "ok"
    routed = json.loads(json.dumps(live))
    routed.setdefault("agents", {}).setdefault("defaults", {}).setdefault("model", {})["primary"] = "litellm/gpt-6-astra"
    rejected = verify.verify_config(routed, env={})
    assert rejected["ok"] is False
    assert "policy/models-unapproved-provider" in rejected["plugins"]["policy"]["findings"]


def test_memory_wiki_fails_when_wiki_apply_is_not_denied(tmp_path):
    config = merged(tmp_path)
    before = json.dumps(config)
    tampered = json.loads(before)
    tampered["tools"]["deny"].remove("wiki_apply")
    report = verify.verify_config(tampered, env={})
    assert report["ok"] is False
    assert report["plugins"]["memory-wiki"]["status"] == "fail"
    assert "wiki_apply" in report["plugins"]["memory-wiki"]["reason"]
    assert json.dumps(config) == before


def test_cli_is_read_only(tmp_path):
    config = merged(tmp_path)
    path = tmp_path / "openclaw.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    before = path.read_bytes()
    env = os.environ.copy()
    env.pop("DISPLAY", None)
    env.pop("WAYLAND_DISPLAY", None)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    completed = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--config", str(path)],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert path.read_bytes() == before
    report = json.loads(completed.stdout)
    assert report["writes"] == 0
    assert report["plugins"]["cua-computer"]["reason"] == "no-display"
    missing = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--config", str(tmp_path / "absent.json")],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert missing.returncode == 2
    assert "missing" in missing.stderr
    assert not (tmp_path / "home" / ".codex-jeff").exists()
