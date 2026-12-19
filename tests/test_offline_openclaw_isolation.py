"""Regression: pytest never reaches a live OpenClaw CLI on the host."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

TESTS = Path(__file__).resolve().parent


def test_openclaw_on_path_is_the_offline_stub() -> None:
    found = shutil.which("openclaw")
    assert found is not None
    assert "andrea-pytest-openclaw-stub-" in found
    completed = subprocess.run(["openclaw", "gateway", "restart"], capture_output=True, text=True, check=False)
    assert completed.returncode == 127
    assert "offline pytest suite" in completed.stderr


def test_nested_pytest_run_shadows_a_host_openclaw(tmp_path: Path) -> None:
    """Even with a host openclaw first on the caller PATH, pytest must use the stub."""
    host_bin = tmp_path / "host-bin"
    host_bin.mkdir()
    marker = tmp_path / "host-openclaw-called"
    fake = host_bin / "openclaw"
    fake.write_text(f"#!/bin/sh\ntouch {str(marker)!r}\nexit 0\n", encoding="utf-8")
    fake.chmod(0o755)
    root = tmp_path / "repo"
    (root / "tests").mkdir(parents=True)
    shutil.copy(TESTS / "conftest.py", root / "tests" / "conftest.py")
    (root / "tests" / "test_probe.py").write_text(
        "import subprocess\n\n\ndef test_calls():\n"
        "    for args in ([\"skills\", \"install\", \"brave-api-search\"], [\"gateway\", \"restart\"]):\n"
        "        subprocess.run([\"openclaw\", *args], capture_output=True, check=False)\n",
        encoding="utf-8",
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTEST_ADDOPTS"}
    env["PATH"] = str(host_bin) + os.pathsep + env.get("PATH", "")
    completed = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests"],
        cwd=str(root), env=env, capture_output=True, text=True, check=False,
    )
    assert "1 passed" in completed.stdout, completed.stdout + completed.stderr
    assert not marker.exists(), "nested pytest reached the host openclaw"
