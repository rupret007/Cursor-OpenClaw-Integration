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
