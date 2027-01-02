import json
import os
from pathlib import Path
import stat
import subprocess
import sys
import time

import pytest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/quota_evidence.py"


def write_exe(path, text):
    path.write_text(text, encoding="utf-8")
    path.chmod(0o700)


def run(tmp, *args):
    env = os.environ.copy()
    env["HOME"] = str(tmp / "home")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env.pop("QUOTA_READING_FILE", None)
    env.pop("QUOTA_SOURCE_CMD", None)
    (tmp / "home").mkdir(exist_ok=True)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), *args],
        cwd=tmp, env=env, text=True, capture_output=True, check=False,
    )


def test_refresh_requires_a_reading_and_rejects_paid_fallbacks(tmp_path):
    dest = tmp_path / "quota-evidence.json"
    missing = run(tmp_path, "refresh", "--dest", str(dest))
    assert missing.returncode == 2
    assert not dest.exists()
    assert "fixture-lane-key" not in missing.stderr
    probe = tmp_path / "probe.py"
    now = int(time.time() * 1000)
    write_exe(probe, "#!/usr/bin/env python3\nimport json,sys\njson.dump({'remaining': 4, 'readAt': %d, 'paidFallback': True}, sys.stdout)\n" % now)
    paid = run(tmp_path, "write", "--dest", str(dest), "--source-cmd", str(probe))
    assert paid.returncode == 2
    assert not dest.exists()


def test_write_is_fresh_and_a_stale_file_fails_status(tmp_path):
    dest = tmp_path / "state" / "quota-evidence.json"
    dest.parent.mkdir(mode=0o700)
    probe = tmp_path / "probe.py"
    now = int(time.time() * 1000)
    write_exe(probe, "#!/usr/bin/env python3\nimport json,sys\njson.dump({'remaining': 4, 'readAt': %d}, sys.stdout)\n" % now)
    written = run(tmp_path, "write", "--dest", str(dest), "--source-cmd", str(probe))
    assert written.returncode == 0, written.stderr
    body = json.loads(dest.read_text(encoding="utf-8"))
    assert body["remaining"] == 4
    assert body["paidFallback"] is False
    assert body["fallbacks"] == []
    assert body["profile"] == "openai:jeff-pro"
    assert stat.S_IMODE(dest.stat().st_mode) == 0o600
    status = run(tmp_path, "status", "--dest", str(dest))
    assert status.returncode == 0
    assert json.loads(status.stdout)["quota"] == "fresh"
    body["observed"] = now - 11 * 60 * 1000
    dest.write_text(json.dumps(body) + "\n", encoding="utf-8")
    dest.chmod(0o600)
    stale = run(tmp_path, "status", "--dest", str(dest))
    assert stale.returncode == 2
    assert "10 minutes" in stale.stderr


def test_probe_does_not_inherit_codex_jeff_and_refuses_codex(tmp_path, monkeypatch):
    dest = tmp_path / "quota-evidence.json"
    seen = tmp_path / "seen-home"
    jeff = tmp_path / ".codex-jeff"
    jeff.mkdir()
    monkeypatch.setenv("CODEX_HOME", str(jeff))
    now = int(time.time() * 1000)
    probe = tmp_path / "probe.py"
    write_exe(probe, """#!/usr/bin/env python3
import json, os, sys
open(%r, "w", encoding="utf-8").write(os.environ.get("CODEX_HOME", ""))
json.dump({"remaining": 4, "readAt": %d}, sys.stdout)
""" % (str(seen), now))
    written = run(tmp_path, "write", "--dest", str(dest), "--source-cmd", str(probe))
    assert written.returncode == 0, written.stderr
    recorded = seen.read_text(encoding="utf-8")
    assert recorded
    assert "codex-jeff" not in recorded
    assert recorded != str(jeff)
    binary = tmp_path / "codex"
    marker = tmp_path / "ran"
    write_exe(binary, "#!/bin/sh\ntouch %s\n" % marker)
    refused = run(tmp_path, "write", "--dest", str(dest), "--source-cmd", str(binary))
    assert refused.returncode == 2
    assert "codex" in refused.stderr
    assert not marker.exists()
    wrapper = tmp_path / "wrapper.py"
    write_exe(wrapper, "#!/usr/bin/env python3\n# do not read ~/.codex-jeff\n")
    named = run(tmp_path, "write", "--dest", str(dest), "--source-cmd", str(wrapper))
    assert named.returncode == 2
    assert "codex-jeff" in named.stderr
    assert json.loads(dest.read_text(encoding="utf-8"))["remaining"] == 4


def test_status_names_missing_stale_and_schema_separately(tmp_path):
    missing = run(tmp_path, "status", "--dest", str(tmp_path / "missing.json"))
    assert missing.returncode == 0, missing.stderr
    body = json.loads(missing.stdout)
    assert body["quota"] == "unconfigured"
    assert body["reason"] == "no paid quota probe configured"
    assert body["remaining"] is None
    assert body["modelCalls"] == "closed"
    assert body["profile"] == "openai:jeff-pro"
    assert body["model"] == "openai/gpt-6-astra"
    assert body["paidFallback"] is False
    reading = tmp_path / "reading.json"
    reading.write_text("{}", encoding="utf-8")
    env_missing = os.environ.copy()
    env_missing["HOME"] = str(tmp_path / "home")
    env_missing["PYTHONDONTWRITEBYTECODE"] = "1"
    env_missing["QUOTA_READING_FILE"] = str(reading)
    configured = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "status", "--dest", str(tmp_path / "missing.json")],
        cwd=tmp_path, env=env_missing, text=True, capture_output=True, check=False,
    )
    assert configured.returncode == 2
    assert json.loads(configured.stderr)["quota"] == "missing"
    assert "missing" in configured.stderr
    dest = tmp_path / "quota-evidence.json"
    probe = tmp_path / "probe.py"
    now = int(time.time() * 1000)
    write_exe(probe, "#!/usr/bin/env python3\nimport json,sys\njson.dump({'remaining': 4, 'readAt': %d}, sys.stdout)\n" % now)
    written = run(tmp_path, "write", "--dest", str(dest), "--source-cmd", str(probe))
    assert written.returncode == 0, written.stderr
    body = json.loads(dest.read_text(encoding="utf-8"))
    assert body["expiresAt"] == body["observed"] + 10 * 60 * 1000
    body["expiresAt"] = now - 1000
    dest.write_text(json.dumps(body) + "\n", encoding="utf-8")
    dest.chmod(0o600)
    stale = run(tmp_path, "status", "--dest", str(dest))
    assert stale.returncode == 2
    assert json.loads(stale.stderr)["quota"] == "stale"
    body["expiresAt"] = body["observed"] + 10 * 60 * 1000
    body["version"] = 2
    dest.write_text(json.dumps(body) + "\n", encoding="utf-8")
    dest.chmod(0o600)
    rejected = run(tmp_path, "status", "--dest", str(dest))
    assert rejected.returncode == 2
    assert json.loads(rejected.stderr)["quota"] == "rejected"
    assert "approved route" in rejected.stderr


def test_local_probe_refreshes_without_reading_codex_jeff(tmp_path):
    dest = tmp_path / "quota-evidence.json"
    reading = tmp_path / "reading.json"
    now = int(time.time() * 1000)
    reading.write_text(json.dumps({"remaining": 6, "readAt": now}), encoding="utf-8")
    jeff = tmp_path / ".codex-jeff"
    jeff.mkdir()
    secret = jeff / "auth.json"
    secret.write_text("super-secret-token", encoding="utf-8")
    hidden = jeff / "reading.json"
    hidden.write_text(json.dumps({"remaining": 1, "readAt": now, "leak": "super-secret-token"}), encoding="utf-8")
    probe = REPO / "scripts/andrea_quota_probe.sh"
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["QUOTA_READING_FILE"] = str(reading)
    env["CODEX_HOME"] = str(jeff)
    (tmp_path / "home").mkdir()
    refused = subprocess.run(
        ["bash", str(probe), "--reading", str(hidden)],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert refused.returncode == 2
    assert "super-secret-token" not in refused.stdout + refused.stderr
    assert secret.read_text(encoding="utf-8") == "super-secret-token"
    written = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "refresh", "--dest", str(dest), "--source-cmd", str(probe)],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert written.returncode == 0, written.stderr
    body = json.loads(dest.read_text(encoding="utf-8"))
    assert body["remaining"] == 6
    assert body["expiresAt"] == body["observed"] + 10 * 60 * 1000
    assert "super-secret-token" not in dest.read_text(encoding="utf-8")
    assert secret.read_text(encoding="utf-8") == "super-secret-token"
    assert not (tmp_path / "home" / ".codex-jeff").exists()


def test_unconfigured_status_never_reads_codex_or_codex_jeff(tmp_path):
    dest = tmp_path / "missing.json"
    jeff = tmp_path / ".codex-jeff"
    jeff.mkdir()
    secret = jeff / "auth.json"
    secret.write_text("super-secret-token", encoding="utf-8")
    binary = tmp_path / "codex"
    marker = tmp_path / "ran"
    write_exe(binary, "#!/bin/sh\ntouch %s\n" % marker)
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PATH"] = str(tmp_path) + os.pathsep + env.get("PATH", "")
    env["CODEX_HOME"] = str(jeff)
    env.pop("QUOTA_READING_FILE", None)
    env.pop("QUOTA_SOURCE_CMD", None)
    (tmp_path / "home").mkdir()
    status = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "status", "--dest", str(dest)],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert status.returncode == 0, status.stderr
    body = json.loads(status.stdout)
    assert body["quota"] == "unconfigured"
    assert body["remaining"] is None
    assert "super-secret-token" not in status.stdout + status.stderr
    assert secret.read_text(encoding="utf-8") == "super-secret-token"
    assert not marker.exists()
    hidden = run(tmp_path, "status", "--dest", str(jeff / "quota-evidence.json"))
    assert hidden.returncode == 2
    env["QUOTA_SOURCE_CMD"] = str(binary)
    refused = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "status", "--dest", str(dest)],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert refused.returncode == 2
    assert "codex" in refused.stderr
    assert not marker.exists()


def test_codex_jeff_destination_is_refused(tmp_path):
    hidden = tmp_path / ".codex-jeff"
    hidden.mkdir()
    dest = hidden / "quota-evidence.json"
    probe = tmp_path / "probe.py"
    write_exe(probe, "#!/usr/bin/env python3\nimport json,sys\njson.dump({'remaining': 1, 'readAt': 1}, sys.stdout)\n")
    refused = run(tmp_path, "write", "--dest", str(dest), "--source-cmd", str(probe))
    assert refused.returncode == 2
    assert not dest.exists()
    assert list(hidden.iterdir()) == []


def usage_snapshot(now, **extra):
    provider = {
        "provider": "openai",
        "displayName": "OpenAI",
        "plan": "pro",
        "windows": [{"label": "168h", "usedPercent": 3}],
        "billing": [{"type": "balance", "amount": 0, "unit": "credits"}],
    }
    provider.update(extra)
    return {"usage": {"updatedAt": now, "providers": [provider]}}


def test_openclaw_usage_maps_percent_left_and_refuses_a_missing_window(tmp_path):
    dest = tmp_path / "quota-evidence.json"
    now = int(time.time() * 1000)
    snapshot = tmp_path / "usage.json"
    snapshot.write_text(json.dumps(usage_snapshot(now)), encoding="utf-8")
    probe = REPO / "scripts/andrea_quota_probe_openclaw.py"
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["QUOTA_USAGE_JSON"] = str(snapshot)
    env["CODEX_HOME"] = str(tmp_path / ".codex-jeff")
    (tmp_path / "home").mkdir()
    mapped = subprocess.run(
        [sys.executable, "-B", str(probe)],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert mapped.returncode == 0, mapped.stderr
    reading = json.loads(mapped.stdout)
    assert reading["remaining"] == 97
    assert reading["paidFallback"] is False
    assert reading["fallbacks"] == []
    written = subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "refresh", "--dest", str(dest), "--source-cmd", str(probe)],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert written.returncode == 0, written.stderr
    body = json.loads(dest.read_text(encoding="utf-8"))
    assert body["remaining"] == 97
    assert body["exhausted"] is False
    missing = tmp_path / "missing-window.json"
    missing.write_text(json.dumps(usage_snapshot(now, windows=[])), encoding="utf-8")
    env["QUOTA_USAGE_JSON"] = str(missing)
    refused = subprocess.run(
        [sys.executable, "-B", str(probe)],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert refused.returncode == 2
    assert dest.read_text(encoding="utf-8") == json.dumps(body, indent=2) + "\n"


def test_openclaw_probe_refuses_paid_credits_codex_and_codex_jeff(tmp_path):
    now = int(time.time() * 1000)
    paid = tmp_path / "paid.json"
    paid.write_text(json.dumps(usage_snapshot(now, billing=[{"type": "balance", "amount": 4, "unit": "credits"}])), encoding="utf-8")
    probe = REPO / "scripts/andrea_quota_probe_openclaw.sh"
    env = os.environ.copy()
    env["HOME"] = str(tmp_path / "home")
    env["QUOTA_USAGE_JSON"] = str(paid)
    (tmp_path / "home").mkdir()
    refused = subprocess.run(
        ["bash", str(probe)], cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert refused.returncode == 2
    jeff = tmp_path / ".codex-jeff"
    jeff.mkdir()
    hidden = jeff / "usage.json"
    hidden.write_text(json.dumps(usage_snapshot(now)), encoding="utf-8")
    env["QUOTA_USAGE_JSON"] = str(hidden)
    hidden_run = subprocess.run(
        ["bash", str(probe)], cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert hidden_run.returncode == 2
    named = subprocess.run(
        ["bash", str(probe), str(tmp_path / "codex")],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert named.returncode == 2
    dry = subprocess.run(
        ["bash", str(REPO / "scripts/install_andrea_quota_timer.sh")],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert dry.returncode == 0, dry.stderr
    assert "dry-run" in dry.stdout
    apply = subprocess.run(
        ["bash", str(REPO / "scripts/install_andrea_quota_timer.sh"), "--apply"],
        cwd=tmp_path, env=env, text=True, capture_output=True, check=False,
    )
    assert apply.returncode == 2


@pytest.mark.parametrize("explicit, name, parent, child", [
    (False, "andrea_quota_probe_openclaw.py", 50, 45),
    (True, "andrea_quota_probe_openclaw.py", 30, 25),
    (False, "other.py", 30, 25),
])
def test_background_probe_has_bounded_headroom_without_extending_chat(
        tmp_path, monkeypatch, explicit, name, parent, child):
    import importlib.util

    def load(path):
        spec = importlib.util.spec_from_file_location(path.stem, path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    writer = load(SCRIPT)
    path = tmp_path / name
    write_exe(path, "#!/usr/bin/env python3\n")
    monkeypatch.setenv("QUOTA_SOURCE_CMD", str(path))
    monkeypatch.setenv("ANDREA_BACKGROUND_QUOTA", "1")  # Must not leak into the explicit path.
    observed = []

    def capture(command, **kwargs):
        observed.append(kwargs["timeout"])
        if len(observed) == 1:
            assert command == [str(path)]
            assert kwargs["timeout"] == parent
            with monkeypatch.context() as context:
                context.delenv("ANDREA_BACKGROUND_QUOTA", raising=False)
                if "ANDREA_BACKGROUND_QUOTA" in kwargs["env"]:
                    context.setenv("ANDREA_BACKGROUND_QUOTA", kwargs["env"]["ANDREA_BACKGROUND_QUOTA"])
                probe = load(REPO / "scripts/andrea_quota_probe_openclaw.py")
                context.setattr(probe, "openclaw_bin", lambda: tmp_path / "openclaw")
                probe.live_snapshot()
        else:
            assert command[1:4] == ["status", "--usage", "--json"]
        return subprocess.CompletedProcess(command, 0, b'{"remaining":1,"readAt":1}')

    monkeypatch.setattr(writer.subprocess, "run", capture)
    writer.run_source(path if explicit else None)
    assert observed == [parent, child]
    assert writer.WINDOW_MS == 600000
    with pytest.raises(writer.QuotaError):
        writer.evidence_from_reading({"remaining": 1, "readAt": 1}, 130001)
