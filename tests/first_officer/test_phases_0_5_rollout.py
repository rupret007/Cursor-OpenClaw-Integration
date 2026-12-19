import importlib
import json
import os
from pathlib import Path
import stat
import subprocess
import sys
from types import SimpleNamespace

import pytest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/phases_0_5_rollout.py"
TOKEN = "fixture-lane-key"
DIGEST = "ab" * 32


def write_exe(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o700)


def make_state(tmp):
    state = tmp / "openclaw"
    state.mkdir(mode=0o700)
    bundle = state / ("first-officer-" + DIGEST)
    (bundle / "segment1").mkdir(parents=True)
    (bundle / "segment1" / "continuity.mjs").write_text("export {}\n", encoding="utf-8")
    (bundle / "first-officer-exec-guard.mjs").write_text("// guard\n", encoding="utf-8")
    config = {
        "gateway": {"port": 18789, "mode": "local", "reload": {"mode": "off"}},
        "auth": {
            "order": {"openai": ["openai:jeff-pro"]},
            "profiles": {"openai:jeff-pro": {"token": TOKEN}},
        },
        "agents": {
            "defaults": {
                "model": {"primary": "openai/gpt-6-astra", "fallbacks": []},
                "modelPolicy": {"allow": ["openai/gpt-6-astra"]},
                "marker": "keep-me",
            },
            "entries": {"main": {"thinkingDefault": "low"}},
        },
        "models": {"providers": {"openai": {"apiKey": TOKEN}}},
        "channels": {
            "telegram": {
                "enabled": True,
                "dmPolicy": "allowlist",
                "groupPolicy": "disabled",
                "allowFrom": ["7"],
                "botToken": TOKEN,
                "username": "@andrea_nanobot",
            }
        },
        "commands": {"ownerAllowFrom": ["telegram:7"]},
        "plugins": {
            "load": {"paths": [str(bundle / "first-officer-exec-guard.mjs")]},
            "entries": {
                "first-officer-conductor": {
                    "enabled": True,
                    "hooks": {"allowConversationAccess": True},
                }
            },
        },
        "tools": {"deny": ["github_publish", "message", "write"]},
        "browser": {
            "ssrfPolicy": {
                "allowPrivateNetwork": True,
                "dangerouslyAllowPrivateNetwork": True,
                "allowedHostnames": ["intranet.example"],
            }
        },
    }
    path = state / "openclaw.json"
    path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    path.chmod(0o600)
    return state, path, bundle


def toolchain(tmp):
    bindir = tmp / "bin"
    bindir.mkdir()
    write_exe(bindir / "espeak-ng", "#!/bin/sh\nexit 0\n")
    write_exe(bindir / "openclaw", """#!/usr/bin/env python3
import json, os
json.load(open(os.environ["OPENCLAW_CONFIG_PATH"], encoding="utf-8"))
print('{"valid": true}')
""")
    write_exe(bindir / "verify-install.py", "#!/usr/bin/env python3\nimport sys\nraise SystemExit(0 if len(sys.argv) >= 4 else 1)\n")
    probe = tmp / "quota-probe.py"
    write_exe(probe, "#!/usr/bin/env python3\nimport json,sys,time\njson.dump({'remaining': 9, 'readAt': int(time.time()*1000)}, sys.stdout)\n")
    return bindir, probe


def run(tmp, state, args, path_prefix=None, extra=None):
    env = os.environ.copy()
    home = tmp / "home"
    home.mkdir(exist_ok=True)
    env["HOME"] = str(home)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("ANDREA_ROLLOUT_OPENCLAW", None)
    env.pop("ANDREA_ROLLOUT_VERIFY_INSTALL", None)
    env.pop("QUOTA_SOURCE_CMD", None)
    if path_prefix is not None:
        env["PATH"] = str(path_prefix) + os.pathsep + env.get("PATH", "")
    if extra:
        env.update(extra)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "--state-root", str(state), *args],
        cwd=tmp, env=env, text=True, capture_output=True, check=False,
    )


def payload(completed):
    line = completed.stdout.strip().splitlines()[-1]
    return json.loads(line)


def test_dry_run_merges_schema_and_preserves_secrets(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    before = config.read_bytes()
    completed = run(tmp_path, state, [])
    assert completed.returncode == 0, completed.stderr
    assert config.read_bytes() == before
    assert not (state / "backups").exists()
    assert not (tmp_path / "home" / ".openclaw").exists()
    assert not (tmp_path / "home" / ".codex-jeff").exists()
    assert TOKEN not in completed.stdout
    body = payload(completed)
    assert body["ok"] is True and body["mode"] == "dry-run" and body["writes"] == 0
    assert body["agentId"] == "main"
    assert body["mcpEvents"] == "omitted"
    assert body["hooks"] == ["allowConversationAccess", "allowPromptInjection"]
    assert "github_publish" not in body["denyAdded"]
    assert body["denySkippedForMain"] == ["exec", "read"]
    assert "wiki_apply" in body["denyAdded"]
    assert body["authPreserved"] is True and body["telegramPreserved"] is True


def test_apply_verify_rollback_and_second_apply(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    bindir, probe = toolchain(tmp_path)
    args = [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ]
    first = run(tmp_path, state, args, path_prefix=bindir)
    assert first.returncode == 0, first.stderr + first.stdout
    assert TOKEN not in first.stdout
    merged = json.loads(config.read_text(encoding="utf-8"))
    assert merged["auth"]["profiles"]["openai:jeff-pro"]["token"] == TOKEN
    assert merged["channels"]["telegram"]["botToken"] == TOKEN
    assert merged["channels"]["telegram"]["username"] == "@andrea_nanobot"
    assert merged["agents"]["defaults"]["marker"] == "keep-me"
    assert merged["agents"]["defaults"]["model"]["fallbacks"] == []
    assert merged["plugins"]["entries"]["first-officer-conductor"]["hooks"]["allowConversationAccess"] is True
    relay = merged["plugins"]["entries"]["mcp-relay"]["hooks"]
    assert relay == {"allowConversationAccess": False, "allowPromptInjection": False}
    assert "mcp-events" not in merged["plugins"]["entries"]
    assert merged["plugins"]["entries"]["active-memory"]["config"]["agents"] == ["main"]
    assert "modelFallbackPolicy" not in merged["plugins"]["entries"]["active-memory"]["config"]
    assert "modelFallback" not in merged["plugins"]["entries"]["active-memory"]["config"]
    assert merged["plugins"]["entries"]["active-memory"]["config"]["model"] == "openai/gpt-6-astra"
    assert merged["plugins"]["entries"]["active-memory"]["hooks"] == {
        "allowConversationAccess": True, "allowPromptInjection": True,
    }
    assert merged["plugins"]["entries"]["memory-wiki"]["hooks"] == {
        "allowConversationAccess": False, "allowPromptInjection": False,
    }
    assert merged["plugins"]["entries"]["policy"]["hooks"]["allowPromptInjection"] is False
    deny = merged["tools"]["deny"]
    assert deny == sorted(set(deny))
    assert "github_publish" in deny and "wiki_apply" in deny
    assert "read" not in deny and "exec" not in deny
    assert "allowPrivateNetwork" not in merged["browser"]["ssrfPolicy"]
    assert merged["browser"]["ssrfPolicy"]["dangerouslyAllowPrivateNetwork"] is False
    assert merged["gateway"]["reload"]["mode"] == "off"
    policy = state / "openclaw-firstofficer" / "phase3-policy.jsonc"
    quota = state / "openclaw-firstofficer" / "quota-evidence.json"
    assert policy.is_file() and quota.is_file()
    rendered = json.loads(policy.read_text(encoding="utf-8"))
    assert "approvedCatalogProviders" not in rendered["models"]["providers"]
    assert "allowBinds" not in rendered["gateway"]["exposure"]
    assert rendered["tools"]["exec"]["allowHosts"] == ["gateway", "sandbox"]
    assert "litellm" in rendered["models"]["providers"]["allow"]
    assert stat.S_IMODE(policy.parent.stat().st_mode) == 0o700
    assert json.loads(quota.read_text(encoding="utf-8"))["paidFallback"] is False
    assert (state / "nrestarts").read_text(encoding="utf-8").strip() == "1"
    backup = Path(payload(first)["backup"])
    assert (backup / "rollback.sh").stat().st_mode & 0o100
    saved = config.read_bytes()
    second = run(tmp_path, state, args, path_prefix=bindir)
    assert second.returncode == 0, second.stderr + second.stdout
    assert config.read_bytes() == saved
    assert payload(second)["unchanged"] is True
    assert (state / "nrestarts").read_text(encoding="utf-8").strip() == "1"
    checked = run(tmp_path, state, ["--verify"], path_prefix=bindir)
    assert checked.returncode == 0, checked.stderr
    assert payload(checked)["quota"] == "fresh"
    assert payload(checked)["tts"]["engine"] == "espeak-ng"
    restored = (backup / "original-openclaw.json").read_bytes()
    rolled = run(tmp_path, state, ["--rollback", str(backup)], path_prefix=bindir)
    assert rolled.returncode == 0, rolled.stderr
    assert config.read_bytes() == restored
    assert "active-memory" not in json.loads(config.read_text(encoding="utf-8"))["plugins"]["entries"]


def test_failed_verification_rolls_back(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    bindir, probe = toolchain(tmp_path)
    original = config.read_bytes()
    health = tmp_path / "health.sh"
    write_exe(health, "#!/bin/sh\necho '{\"ok\": false, \"ready\": false}'\nexit 1\n")
    completed = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe), "--health-cmd", str(health),
    ], path_prefix=bindir)
    assert completed.returncode == 1, completed.stdout
    assert payload(completed)["rolledBack"] is True
    assert config.read_bytes() == original
    assert (state / "nrestarts").read_text(encoding="utf-8").strip() == "2"
    assert TOKEN not in completed.stdout


def test_validation_drift_and_schema_failure_do_not_restart(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    bindir, probe = toolchain(tmp_path)
    original = config.read_bytes()
    drifter = tmp_path / "drift.sh"
    write_exe(drifter, """#!/usr/bin/env python3
import os
from pathlib import Path
target = Path(os.environ["OPENCLAW_LIVE_CONFIG"])
target.write_bytes(target.read_bytes() + b"\\n")
print('{"valid": true}')
""")
    drifted = run(tmp_path, state, [
        "--apply", "--openclaw", str(drifter),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert drifted.returncode == 2
    assert "drifted" in drifted.stdout
    assert not (state / "nrestarts").exists()
    assert b"active-memory" not in config.read_bytes()
    config.write_bytes(original)
    bad = tmp_path / "bad-openclaw.sh"
    write_exe(bad, "#!/bin/sh\necho '{\"valid\": false}'\nexit 1\n")
    rejected = run(tmp_path, state, [
        "--apply", "--openclaw", str(bad),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert rejected.returncode == 2
    assert config.read_bytes() == original
    assert not (state / "nrestarts").exists()


def test_missing_bundle_tts_and_live_root_refuse_before_restart(tmp_path):
    state, config, bundle = make_state(tmp_path)
    bindir, probe = toolchain(tmp_path)
    original = config.read_bytes()
    (bundle / "segment1" / "continuity.mjs").unlink()
    missing = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert missing.returncode == 2
    assert "continuity.mjs" in missing.stdout
    assert "release.py" in missing.stdout
    assert config.read_bytes() == original
    (bundle / "segment1" / "continuity.mjs").write_text("export {}\n", encoding="utf-8")
    isolated = tmp_path / "pathbin"
    isolated.mkdir()
    finder = __import__("shutil").which
    os.symlink(finder("node"), isolated / "node")
    os.symlink(finder("python3"), isolated / "python3")
    no_voice = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], extra={"PATH": str(isolated)})
    assert no_voice.returncode == 2
    assert "espeak-ng" in no_voice.stdout
    assert not (state / "nrestarts").exists()
    live = tmp_path / "home" / ".openclaw"
    live.mkdir(parents=True, mode=0o700)
    (live / "openclaw.json").write_bytes(original)
    (live / "openclaw.json").chmod(0o600)
    refused = run(tmp_path, live, ["--apply"], extra={"HOME": str(tmp_path / "home")})
    assert refused.returncode == 2
    assert "allow-live" in refused.stdout
    assert (live / "openclaw.json").read_bytes() == original
    assert payload(missing)["mode"] == "apply"


def test_error_payload_reports_the_attempted_mode_not_always_dry_run(tmp_path):
    state, config, bundle = make_state(tmp_path)
    bindir, probe = toolchain(tmp_path)
    (bundle / "segment1" / "continuity.mjs").unlink()
    failed_apply = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert failed_apply.returncode == 2
    assert payload(failed_apply)["mode"] == "apply"

    verify_state = tmp_path / "verify-state"
    verify_state.mkdir(mode=0o700)
    failed_verify = run(tmp_path, verify_state, ["--verify"])
    assert failed_verify.returncode == 2
    assert payload(failed_verify)["mode"] == "verify"

    rollback_state = tmp_path / "rollback-state"
    rollback_state.mkdir(mode=0o700)
    failed_rollback = run(tmp_path, rollback_state, ["--rollback", "does-not-exist"])
    assert failed_rollback.returncode == 2
    assert payload(failed_rollback)["mode"] == "rollback"


def test_callback_origin_and_stale_quota(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    bindir, probe = toolchain(tmp_path)
    applied = run(tmp_path, state, [
        "--apply", "--callback-origin", "https://callbacks.example.com",
        "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert applied.returncode == 0, applied.stderr + applied.stdout
    merged = json.loads(config.read_text(encoding="utf-8"))
    events = merged["plugins"]["entries"]["mcp-events"]
    assert events["config"] == {"callbackOrigin": "https://callbacks.example.com"}
    assert "allowModelRequest" not in events["hooks"]
    quota = state / "openclaw-firstofficer" / "quota-evidence.json"
    body = json.loads(quota.read_text(encoding="utf-8"))
    body["observed"] = 1
    quota.write_text(json.dumps(body) + "\n", encoding="utf-8")
    quota.chmod(0o600)
    checked = run(tmp_path, state, ["--verify"], path_prefix=bindir)
    assert checked.returncode == 2
    assert "10 minutes" in checked.stdout


def write_config(config, body):
    config.write_text(json.dumps(body) + "\n", encoding="utf-8")
    config.chmod(0o600)


def test_unused_provider_catalog_is_not_a_paid_route(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    body = json.loads(config.read_text(encoding="utf-8"))
    body["models"]["providers"]["minimax"] = {"baseUrl": "https://api.example.invalid"}
    body["models"]["providers"]["litellm"] = {"baseUrl": "https://api.example.invalid"}
    body["auth"]["profiles"]["minimax:global"] = {"provider": "minimax", "mode": "api_key"}
    write_config(config, body)
    before = config.read_bytes()
    completed = run(tmp_path, state, [])
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert config.read_bytes() == before
    assert "Paid fallback" not in completed.stdout
    assert "models.providers.minimax" not in completed.stdout
    assert payload(completed)["paidFallbacks"] is False
    assert payload(completed)["modelPreserved"] is True


def test_active_paid_routing_and_codex_jeff_still_fail(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    body = json.loads(config.read_text(encoding="utf-8"))
    body["plugins"]["entries"]["first-officer-conductor"]["config"] = {"modelFallback": "minimax/m3"}
    write_config(config, body)
    fallback = run(tmp_path, state, [])
    assert fallback.returncode == 2
    assert "modelFallback" in fallback.stdout
    body = json.loads(config.read_text(encoding="utf-8"))
    body["plugins"]["entries"]["first-officer-conductor"].pop("config")
    body["agents"]["defaults"]["model"]["primary"] = "litellm/fixture"
    write_config(config, body)
    routed = run(tmp_path, state, [])
    assert routed.returncode == 2
    assert "gpt-6-astra" in routed.stdout or "Paid fallback" in routed.stdout
    body["agents"]["defaults"]["model"]["primary"] = "openai/gpt-6-astra"
    body["gateway"]["bind"] = "see ~/.codex-jeff"
    write_config(config, body)
    named = run(tmp_path, state, [])
    assert named.returncode == 2
    assert "codex-jeff" in named.stdout


def test_dry_run_validates_a_temp_candidate(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    bindir, _probe = toolchain(tmp_path)
    before = config.read_bytes()
    seen = tmp_path / "seen-config"
    write_exe(bindir / "openclaw", """#!/usr/bin/env python3
import json, os
from pathlib import Path
target = Path(os.environ["OPENCLAW_CONFIG_PATH"])
live = Path(os.environ["OPENCLAW_LIVE_CONFIG"])
if target.resolve() == live.resolve():
    raise SystemExit("validated the live file")
Path(os.environ["SEEN_CONFIG"]).write_text(str(target), encoding="utf-8")
json.load(target.open(encoding="utf-8"))
print('{"valid": true}')
""")
    completed = run(tmp_path, state, [
        "--dry-run", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
    ], extra={"SEEN_CONFIG": str(seen)})
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert config.read_bytes() == before
    assert not (state / "backups").exists()
    assert not (state / "nrestarts").exists()
    recorded = Path(seen.read_text(encoding="utf-8"))
    assert recorded.name == "openclaw.json"
    assert not recorded.exists()
    assert "andrea-phases-validate-" in str(recorded)
    body = payload(completed)
    assert body["writes"] == 0 and body["schema"] == "validated" and body["bundle"] == "present"
    assert "config validate: temp candidate" in completed.stdout
    partial = run(tmp_path, state, ["--dry-run", "--openclaw", str(bindir / "openclaw")])
    assert partial.returncode == 2
    assert "both --openclaw and --verify-install" in partial.stdout
    assert config.read_bytes() == before


def test_staged_continuity_path_satisfies_phase0(tmp_path):
    state, config, bundle = make_state(tmp_path)
    bindir, probe = toolchain(tmp_path)
    legacy = bundle / "segment1" / "continuity.mjs"
    legacy.unlink()
    staged = bundle / "round6" / "runtime" / "segment1"
    staged.mkdir(parents=True)
    (staged / "continuity.mjs").write_text("export {}\n", encoding="utf-8")
    reported = run(tmp_path, state, [])
    assert reported.returncode == 0, reported.stdout
    assert payload(reported)["bundle"] == "present"
    applied = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert applied.returncode == 0, applied.stdout + applied.stderr
    assert payload(applied)["bundle"] == "present"
    (staged / "continuity.mjs").unlink()
    linked = staged / "continuity.mjs"
    outside = tmp_path / "outside.mjs"
    outside.write_text("export {}\n", encoding="utf-8")
    linked.symlink_to(outside)
    saved = config.read_bytes()
    refused = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
    ], path_prefix=bindir)
    assert refused.returncode == 2
    assert "symlink" in refused.stdout
    assert config.read_bytes() == saved


def test_apply_without_a_safe_quota_probe_is_degraded(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    bindir, _probe = toolchain(tmp_path)
    applied = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
    ], path_prefix=bindir)
    assert applied.returncode == 0, applied.stdout + applied.stderr
    body = payload(applied)
    assert body["quota"] == "degraded"
    assert "remaining" not in applied.stdout
    quota = state / "openclaw-firstofficer" / "quota-evidence.json"
    assert not quota.exists()
    assert (state / "openclaw-firstofficer" / "phase3-policy.jsonc").is_file()
    checked = run(tmp_path, state, ["--verify"], path_prefix=bindir)
    assert checked.returncode == 0, checked.stdout + checked.stderr
    assert payload(checked)["quota"] == "degraded"
    hidden = tmp_path / ".codex-jeff"
    hidden.mkdir()
    planted = hidden / "probe.py"
    write_exe(planted, "#!/usr/bin/env python3\nraise SystemExit('ran')\n")
    saved = config.read_bytes()
    refused = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(planted),
    ], path_prefix=bindir)
    assert refused.returncode == 2
    assert "codex-jeff" in refused.stdout
    assert config.read_bytes() == saved
    assert not quota.exists()


def test_symlinked_openclaw_binary_is_usable(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    bindir, _probe = toolchain(tmp_path)
    lib = tmp_path / "lib" / "node_modules" / "openclaw"
    lib.mkdir(parents=True)
    target = lib / "openclaw.mjs"
    target.write_text((bindir / "openclaw").read_text(encoding="utf-8"), encoding="utf-8")
    target.chmod(0o700)
    linkdir = tmp_path / ".local" / "node24" / "bin"
    linkdir.mkdir(parents=True)
    link = linkdir / "openclaw"
    link.symlink_to(Path("../../../lib/node_modules/openclaw/openclaw.mjs"))
    assert link.resolve() == target.resolve()
    before = config.read_bytes()
    completed = run(tmp_path, state, [
        "--dry-run", "--openclaw", str(link),
        "--verify-install", str(bindir / "verify-install.py"),
    ])
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert config.read_bytes() == before
    assert payload(completed)["schema"] == "validated"
    assert "config validate: temp candidate" in completed.stdout
    folder = tmp_path / "not-a-binary"
    folder.mkdir()
    directory_link = linkdir / "openclaw-dir"
    directory_link.symlink_to(folder)
    refused = run(tmp_path, state, [
        "--dry-run", "--openclaw", str(directory_link),
        "--verify-install", str(bindir / "verify-install.py"),
    ])
    assert refused.returncode == 2
    assert "openclaw is unusable" in refused.stdout
    assert config.read_bytes() == before
    plain = tmp_path / "not-executable"
    plain.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    plain.chmod(0o600)
    inert = linkdir / "openclaw-inert"
    inert.symlink_to(plain)
    inert_run = run(tmp_path, state, [
        "--dry-run", "--openclaw", str(inert),
        "--verify-install", str(bindir / "verify-install.py"),
    ])
    assert inert_run.returncode == 2
    assert "openclaw is unusable" in inert_run.stdout
    hidden = tmp_path / ".codex-jeff"
    hidden.mkdir()
    planted = hidden / "openclaw"
    planted.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    planted.chmod(0o700)
    trap = linkdir / "openclaw-trap"
    trap.symlink_to(planted)
    trapped = run(tmp_path, state, [
        "--dry-run", "--openclaw", str(trap),
        "--verify-install", str(bindir / "verify-install.py"),
    ])
    assert trapped.returncode == 2
    assert "unusable" in trapped.stdout or "codex-jeff" in trapped.stdout
    assert config.read_bytes() == before


def test_verify_install_receives_no_openclaw_env(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    bindir, _probe = toolchain(tmp_path)
    seen_validate = tmp_path / "seen-validate"
    seen_verifier = tmp_path / "seen-verifier"
    blocked = (
        "OPENCLAW_CONFIG_PATH",
        "OPENCLAW_BUNDLED_PLUGINS_DIR",
        "OPENCLAW_DEV_SOURCE_ROOT",
        "OPENCLAW_STATE_DIR",
        "OPENCLAW_HOME",
    )
    write_exe(bindir / "openclaw", """#!/usr/bin/env python3
import json, os
from pathlib import Path
Path(os.environ["SEEN_VALIDATE"]).write_text(os.environ.get("OPENCLAW_CONFIG_PATH", ""), encoding="utf-8")
json.load(open(os.environ["OPENCLAW_CONFIG_PATH"], encoding="utf-8"))
print('{"valid": true}')
""")
    write_exe(bindir / "verify-install.py", """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
names = (
    "OPENCLAW_CONFIG_PATH",
    "OPENCLAW_BUNDLED_PLUGINS_DIR",
    "OPENCLAW_DEV_SOURCE_ROOT",
    "OPENCLAW_STATE_DIR",
    "OPENCLAW_HOME",
)
Path(os.environ["SEEN_VERIFIER"]).write_text(
    json.dumps({name: os.environ.get(name) for name in names}),
    encoding="utf-8",
)
raise SystemExit(0 if len(sys.argv) >= 4 else 1)
""")
    before = config.read_bytes()
    planted = {name: str(tmp_path / name.lower()) for name in blocked}
    completed = run(tmp_path, state, [
        "--dry-run", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
    ], extra={
        "SEEN_VALIDATE": str(seen_validate),
        "SEEN_VERIFIER": str(seen_verifier),
        **planted,
    })
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert config.read_bytes() == before
    validated = Path(seen_validate.read_text(encoding="utf-8"))
    assert validated.name == "openclaw.json"
    assert "andrea-phases-validate-" in str(validated)
    assert validated != Path(planted["OPENCLAW_CONFIG_PATH"])
    recorded = json.loads(seen_verifier.read_text(encoding="utf-8"))
    assert recorded == {name: None for name in blocked}


def _rollout(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO / "first-officer"))
    return importlib.import_module("phases_0_5_rollout")


@pytest.mark.parametrize("code, stdout, stderr, expected", [
    (2, "", {"error": "missing policy"}, "failed: missing policy"),
    (2, {"ok": True, "error": "secondary"}, {"error": "primary"}, "failed: primary"),
    (0, {"ok": False, "error": "invalid policy"}, "noise", "failed: invalid policy"),
    (2, {"errors": ["missing file", "invalid rule"]}, "", "failed: missing file; invalid rule"),
    (2, {"ok": False}, "", "failed"),
    (2, "", "noise", "did not finish"),
    (2, "", {"error": "blocked CoDeX-JeFf path"}, "did not finish"),
    (2, {"ok": False}, {"error": "Bearer abc123"}, "failed"),
    (2, {"ok": False}, {"error": "x" * 210 + " token=abc"}, "failed"),
    (2, "", {"error": "  bad\n\t rule\x00\x1b " + "x" * 300}, "failed: bad rule " + "x" * 191),
    (0, {"ok": True, "writes": 1}, {"error": "ignored"}, "wrote state"),
])
def test_preflight_diagnostics(monkeypatch, code, stdout, stderr, expected):
    rollout = _rollout(monkeypatch)
    result = subprocess.CompletedProcess(
        [], code,
        stdout=json.dumps(stdout) if isinstance(stdout, dict) else stdout,
        stderr=json.dumps(stderr) if isinstance(stderr, dict) else stderr,
    )
    monkeypatch.setattr(rollout.subprocess, "run", lambda *args, **kwargs: result)
    with pytest.raises(rollout.RolloutError) as exc:
        rollout.run_preflight(3, "policy_phase3.py")
    assert str(exc.value) == "Phase 3 preflight " + expected


def _live_root(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    state = home / ".openclaw"
    state.mkdir(mode=0o700)
    return state


def _show(invocation, pid, active, restarts):
    return (
        "InvocationID=" + invocation + "\n"
        "MainPID=" + str(pid) + "\n"
        "ActiveState=" + active + "\n"
        "NRestarts=" + str(restarts) + "\n"
    )


def _mock_show(monkeypatch, rollout, pages):
    pending = list(pages)

    def run(argv, **kwargs):
        assert argv == [
            "systemctl", "--user", "show", rollout.SERVICE,
            "-p", "InvocationID", "-p", "MainPID", "-p", "ActiveState", "-p", "NRestarts",
        ]
        assert kwargs.get("text") is True and kwargs.get("timeout") == 20 and kwargs.get("check") is False
        assert pending, "unexpected systemctl show"
        return subprocess.CompletedProcess(argv, 0, stdout=pending.pop(0), stderr="")

    monkeypatch.setattr(rollout.subprocess, "run", run)
    return pending


def test_live_systemd_restart_accepts_invocation_and_pid_change_with_nrestarts_zero(tmp_path, monkeypatch):
    rollout = _rollout(monkeypatch)
    state = _live_root(tmp_path, monkeypatch)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    before_id = "a" * 32
    after_id = "b" * 32
    try:
        pending = _mock_show(monkeypatch, rollout, [
            _show(before_id, os.getpid(), "active", 0),
            _show(after_id, child.pid, "active", 0),
        ])
        before = rollout.restart_count(state, True)
        after = rollout.restart_count(state, True)
        assert before == (before_id, os.getpid(), "active", 0)
        assert after == (after_id, child.pid, "active", 0)
        assert not pending
        rollout.require_restart(before, after)
        # An explicit start resets NRestarts, so a drop is still failure-free.
        flushed = (before_id, os.getpid(), "active", 2)
        rollout.require_restart(flushed, (after_id, child.pid, "active", 0))
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


def test_live_systemd_restart_rejects_an_unchanged_invocation(tmp_path, monkeypatch):
    rollout = _rollout(monkeypatch)
    state = _live_root(tmp_path, monkeypatch)
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    same = "c" * 32
    try:
        _mock_show(monkeypatch, rollout, [
            _show(same, os.getpid(), "active", 0),
            _show(same, child.pid, "active", 0),
        ])
        before = rollout.restart_count(state, True)
        after = rollout.restart_count(state, True)
        with pytest.raises(rollout.RolloutError, match="restart was not confirmed"):
            rollout.require_restart(before, after)
        changed = ("d" * 32, child.pid, "active", 0)
        with pytest.raises(rollout.RolloutError, match="restart was not confirmed"):
            rollout.require_restart(before, (same, child.pid, "inactive", 0))
        with pytest.raises(rollout.RolloutError, match="restart was not confirmed"):
            rollout.require_restart(before, ("d" * 32, os.getpid(), "active", 0))
        with pytest.raises(rollout.RolloutError, match="restart was not confirmed"):
            rollout.require_restart(before, ("d" * 32, child.pid, "active", 1))
        with pytest.raises(rollout.RolloutError, match="restart was not confirmed"):
            rollout.require_restart(before, ("", child.pid, "active", 0))
        with pytest.raises(rollout.RolloutError, match="restart was not confirmed"):
            rollout.require_restart(before, ("0" * 32, child.pid, "active", 0))
        rollout.require_restart(before, changed)
    finally:
        if child.poll() is None:
            child.kill()
        child.wait(timeout=5)


def _ready_clock(monkeypatch, rollout):
    clock = SimpleNamespace(now=0.0, sleeps=[])

    def monotonic():
        return clock.now

    def sleep(seconds):
        assert seconds > 0
        clock.sleeps.append(seconds)
        clock.now += seconds

    monkeypatch.setattr(rollout, "time", SimpleNamespace(monotonic=monotonic, sleep=sleep))
    return clock


def _mock_unit_state(monkeypatch, rollout, states):
    pending = None if states is None else list(states)
    timeouts = []

    def run(argv, **kwargs):
        assert argv == ["systemctl", "--user", "is-active", rollout.SERVICE]
        assert kwargs.get("text") is True and kwargs.get("check") is False
        assert kwargs.get("stderr") == subprocess.DEVNULL
        timeout = kwargs.get("timeout")
        assert isinstance(timeout, (int, float)) and not isinstance(timeout, bool) and timeout > 0
        timeouts.append(timeout)
        if pending is None:
            state = "active"
        else:
            assert pending, "unexpected systemctl is-active"
            state = pending.pop(0)
        # activating, failed, and inactive are non-zero. Do not treat that as a crash.
        code = 0 if state == "active" else 3
        return subprocess.CompletedProcess(argv, code, stdout=state + "\n", stderr="")

    monkeypatch.setattr(rollout.subprocess, "run", run)
    return pending, timeouts


def _mock_probe(monkeypatch, answers):
    install = importlib.import_module("install")
    pending = None if answers is None else list(answers)
    seen = []

    def probe(gateway, *, timeout):
        seen.append((gateway.get("port"), timeout))
        if len(seen) > 200:
            raise AssertionError("readiness poll did not stop")
        assert isinstance(timeout, (int, float)) and timeout > 0
        if pending is None:
            return False
        assert pending, "unexpected readiness probe"
        return pending.pop(0)

    monkeypatch.setattr(install, "probe_ready", probe)
    return pending, seen


def test_live_ready_waits_through_early_probe_failures(monkeypatch):
    rollout = _rollout(monkeypatch)
    assert rollout.READY_WAIT_SECONDS >= 120
    clock = _ready_clock(monkeypatch, rollout)
    states, checks = _mock_unit_state(monkeypatch, rollout, ["activating", "active", "active"])
    probes_left, probes = _mock_probe(monkeypatch, [False, False, True])
    assert rollout.live_ready({"gateway": {"port": 18789}}, timeout=30) is None
    assert states == [] and probes_left == []
    assert probes == [(18789, 2), (18789, 2), (18789, 2)]
    assert checks == [20, 20, 20]
    assert clock.sleeps == [2, 2]
    assert clock.now == 4


@pytest.mark.parametrize("mode", ["default", "parameter", "env"])
def test_live_ready_times_out_when_the_probe_never_succeeds(monkeypatch, mode):
    rollout = _rollout(monkeypatch)
    clock = _ready_clock(monkeypatch, rollout)
    _mock_unit_state(monkeypatch, rollout, None)
    _probes_left, probes = _mock_probe(monkeypatch, None)
    if mode == "parameter":
        monkeypatch.setenv(rollout.READY_TIMEOUT_ENV, "120")
        kwargs = {"timeout": 5}
        expect = 5
        probe_count = 3
    elif mode == "env":
        monkeypatch.setenv(rollout.READY_TIMEOUT_ENV, "5")
        kwargs = {}
        expect = 5
        probe_count = 3
    else:
        monkeypatch.delenv(rollout.READY_TIMEOUT_ENV, raising=False)
        kwargs = {}
        expect = rollout.READY_WAIT_SECONDS
        probe_count = 60
    with pytest.raises(rollout.RolloutError, match="^OpenClaw readiness probe failed$") as raised:
        rollout.live_ready({"gateway": {"port": 18789}}, **kwargs)
    assert str(raised.value) == "OpenClaw readiness probe failed"
    assert type(raised.value) is rollout.RolloutError
    assert clock.now == expect
    assert sum(clock.sleeps) == expect
    assert len(probes) == probe_count
    assert probes[0] == (18789, 2)
    assert all(port == 18789 and 0 < probe_timeout <= 2 for port, probe_timeout in probes)


@pytest.mark.parametrize("dead", ["failed", "inactive"])
def test_live_ready_stops_when_the_gateway_unit_dies(monkeypatch, dead):
    rollout = _rollout(monkeypatch)
    clock = _ready_clock(monkeypatch, rollout)
    states, _checks = _mock_unit_state(monkeypatch, rollout, ["activating", "active", dead])
    probes_left, probes = _mock_probe(monkeypatch, [False, False, True])
    with pytest.raises(rollout.RolloutError, match="^OpenClaw readiness probe failed$") as raised:
        rollout.live_ready({"gateway": {"port": 18789}}, timeout=30)
    assert str(raised.value) == "OpenClaw readiness probe failed"
    assert states == []
    assert probes == [(18789, 2), (18789, 2)]
    assert probes_left == [True]
    assert clock.sleeps == [2, 2]
    assert clock.now == 4


def test_offline_nrestarts_file_still_must_advance_by_one(tmp_path, monkeypatch):
    rollout = _rollout(monkeypatch)
    state = tmp_path / "openclaw"
    state.mkdir(mode=0o700)
    assert rollout.restart_count(state, True) == 0
    rollout.require_restart(0, 1)
    with pytest.raises(rollout.RolloutError, match="did not advance by one"):
        rollout.require_restart(1, 1)
    (state / "nrestarts").write_text("3\n", encoding="utf-8")
    (state / "nrestarts").chmod(0o600)
    assert rollout.restart_count(state, False) == 3


def _write_policy(state, body):
    directory = state / "openclaw-firstofficer"
    directory.mkdir(mode=0o700)
    os.chmod(directory, 0o700)
    target = directory / "phase3-policy.jsonc"
    target.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    target.chmod(0o600)
    return directory, target


def test_previous_policy_migrates_after_a_backup_and_dry_run_writes_nothing(tmp_path, monkeypatch):
    rollout = _rollout(monkeypatch)
    state, config, _bundle = make_state(tmp_path)
    directory, target = _write_policy(state, rollout.PREVIOUS_PHASE3_POLICY)
    original = target.read_bytes()
    before = config.read_bytes()
    dry = run(tmp_path, state, [])
    assert dry.returncode == 0, dry.stderr + dry.stdout
    body = payload(dry)
    assert body["writes"] == 0
    assert body["policyMigration"]["action"] == "migrate"
    assert body["policyMigration"]["reason"] == "previous-default"
    assert body["policyMigration"]["backup"].startswith("phase3-policy.jsonc.bak-")
    assert target.read_bytes() == original
    assert config.read_bytes() == before
    assert list(directory.glob("phase3-policy.jsonc.bak-*")) == []
    bindir, probe = toolchain(tmp_path)
    applied = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert applied.returncode == 0, applied.stderr + applied.stdout
    backups = list(directory.glob("phase3-policy.jsonc.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
    assert json.loads(target.read_text(encoding="utf-8")) == rollout.canonical_policy()
    again = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert again.returncode == 0, again.stderr + again.stdout
    assert payload(again)["policyMigration"]["action"] == "present"
    assert list(directory.glob("phase3-policy.jsonc.bak-*")) == backups


def test_aligned_policy_migrates_after_a_backup(tmp_path, monkeypatch):
    rollout = _rollout(monkeypatch)
    state, _config, _bundle = make_state(tmp_path)
    directory, target = _write_policy(state, rollout.ALIGNED_PHASE3_POLICY)
    original = target.read_bytes()
    dry = run(tmp_path, state, [])
    assert dry.returncode == 0, dry.stderr + dry.stdout
    body = payload(dry)
    assert body["writes"] == 0
    assert body["policyMigration"]["action"] == "migrate"
    assert body["policyMigration"]["reason"] == "previous-default"
    assert target.read_bytes() == original
    bindir, probe = toolchain(tmp_path)
    applied = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert applied.returncode == 0, applied.stderr + applied.stdout
    backups = list(directory.glob("phase3-policy.jsonc.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original
    assert json.loads(target.read_text(encoding="utf-8")) == rollout.canonical_policy()


def test_pr102_bundled_policy_migrates_after_a_backup(tmp_path, monkeypatch):
    rollout = _rollout(monkeypatch)
    state, _config, _bundle = make_state(tmp_path)
    directory, target = _write_policy(state, rollout.bundled_policy())
    original = target.read_bytes()
    dry = run(tmp_path, state, [])
    assert dry.returncode == 0, dry.stderr + dry.stdout
    body = payload(dry)
    assert body["writes"] == 0
    assert body["policyMigration"]["action"] == "migrate"
    assert body["policyMigration"]["reason"] == "previous-default"
    assert target.read_bytes() == original
    bindir, probe = toolchain(tmp_path)
    applied = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert applied.returncode == 0, applied.stderr + applied.stdout
    backups = list(directory.glob("phase3-policy.jsonc.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original
    written = json.loads(target.read_text(encoding="utf-8"))
    assert written == rollout.canonical_policy()
    assert "approvedCatalogProviders" not in written["models"]["providers"]
    assert "allowBinds" not in written["gateway"]["exposure"]


def test_apply_strips_deprecated_active_memory_fallback_policy(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    live = json.loads(config.read_text(encoding="utf-8"))
    live["plugins"]["entries"]["active-memory"] = {
        "enabled": True,
        "hooks": {"allowConversationAccess": True, "allowPromptInjection": True},
        "config": {
            "agents": ["main"],
            "allowedChatTypes": ["direct"],
            "enabled": True,
            "logging": False,
            "maxSummaryChars": 220,
            "mode": "escalate",
            "model": "openai/gpt-6-astra",
            "modelFallbackPolicy": "resolved-only",
            "persistTranscripts": False,
            "promptStyle": "balanced",
            "queryMode": "recent",
            "thinking": "off",
            "timeoutMs": 15000,
            "toolsAllow": ["memory_search", "memory_get"],
        },
    }
    config.write_text(json.dumps(live, indent=2) + "\n", encoding="utf-8")
    config.chmod(0o600)
    bindir, probe = toolchain(tmp_path)
    applied = run(tmp_path, state, [
        "--apply", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert applied.returncode == 0, applied.stderr + applied.stdout
    merged = json.loads(config.read_text(encoding="utf-8"))
    memory = merged["plugins"]["entries"]["active-memory"]["config"]
    assert "modelFallbackPolicy" not in memory
    assert "modelFallback" not in memory
    assert memory["model"] == "openai/gpt-6-astra"


def test_unknown_policy_stays_until_migrate_policy(tmp_path, monkeypatch):
    rollout = _rollout(monkeypatch)
    state, _config, _bundle = make_state(tmp_path)
    directory, target = _write_policy(state, {"custom": True})
    original = target.read_bytes()
    refused = run(tmp_path, state, [])
    assert refused.returncode == 2
    assert "--migrate-policy" in refused.stdout
    assert target.read_bytes() == original
    assert list(directory.glob("phase3-policy.jsonc.bak-*")) == []
    planned = run(tmp_path, state, ["--migrate-policy"])
    assert planned.returncode == 0, planned.stderr + planned.stdout
    assert payload(planned)["writes"] == 0
    assert payload(planned)["policyMigration"]["reason"] == "migrate-policy"
    assert target.read_bytes() == original
    assert list(directory.glob("phase3-policy.jsonc.bak-*")) == []
    bindir, probe = toolchain(tmp_path)
    applied = run(tmp_path, state, [
        "--apply", "--migrate-policy", "--openclaw", str(bindir / "openclaw"),
        "--verify-install", str(bindir / "verify-install.py"),
        "--quota-source-cmd", str(probe),
    ], path_prefix=bindir)
    assert applied.returncode == 0, applied.stderr + applied.stdout
    backups = list(directory.glob("phase3-policy.jsonc.bak-*"))
    assert len(backups) == 1
    assert backups[0].read_bytes() == original
    assert json.loads(target.read_text(encoding="utf-8")) == rollout.canonical_policy()


def test_missing_agent_is_an_error(tmp_path):
    state, config, _bundle = make_state(tmp_path)
    body = json.loads(config.read_text(encoding="utf-8"))
    body.pop("agents")
    config.write_text(json.dumps(body) + "\n", encoding="utf-8")
    config.chmod(0o600)
    completed = run(tmp_path, state, [])
    assert completed.returncode == 2
    assert "agents.entries.main" in completed.stdout
    assert TOKEN not in completed.stdout
