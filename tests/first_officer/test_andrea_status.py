"""Offline recordings. No real subprocess, home directory, network or Telegram."""
import json
import runpy
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

HERE = Path(__file__).parent
DATA = HERE / "fixtures/andrea_status"
TOOL = HERE.parents[1] / "bin/andrea-status"


@pytest.fixture
def sample(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    data = json.loads((DATA / "reads.json").read_text())
    snapshot = tmp_path / ".openclaw/workspace/MEMORY.md"
    snapshot.parent.mkdir(parents=True)
    snapshot.write_text((DATA / "snapshot.md").read_text())
    state = tmp_path / "work/state"
    state.mkdir(parents=True)
    (tmp_path / "work/setup").mkdir()
    (tmp_path / "work/setup/health-alerts.json").write_text(json.dumps(data["watchdog"]))
    (state / "model-cooldowns.json").write_text(json.dumps(data["cooldowns"]))
    s = SimpleNamespace(data=data, state=state, calls=[], status=(DATA / "status.txt").read_text(),
                        now=datetime.fromisoformat("2026-12-26T23:42:30-06:00"))

    def offline(argv, **options):
        argv = list(map(str, argv))
        s.calls.append(argv)
        assert options["timeout"] <= 12 and not options.get("shell")
        cmd, *args = argv
        name = Path(cmd).name
        if name == "jarvis-ctl":
            assert args == ["status"]
            output = s.status
        elif name == "lease":
            assert args[0] == "list" and args[1] in data["leases"]
            output = data["leases"][args[1]]
        elif name == "systemctl":
            assert "list-units" in args and "--state=running" in args
            output = data["units"]
        elif name == "gh":
            assert args[:3] == ["api", "--method", "GET"]
            assert args[3].startswith("search/issues?q=repo:rupret007/")
            assert args[3].endswith("+is:pr+is:open&per_page=1")
            repo = args[3].split("/")[2].split("+")[0]
            assert args[4:] == ["--jq", "{total_count,incomplete_results}"]
            output = json.dumps(data["prs"][repo])
        elif name == "curl":
            assert args[0] == "-q" and args[-1] == "https://bandduder.com/api/health"
            output = json.dumps(data["health"])
        else:
            pytest.fail(f"Unexpected command {name}")
        return subprocess.CompletedProcess(argv, 0 if output is not None else 1, output or "", "never-show")

    monkeypatch.setattr(subprocess, "run", offline)
    reply = runpy.run_path(str(TOOL))["reply"]
    s.ask = lambda topic: reply(topic, s.now)
    return s


def test_status_is_four_short_individually_addressable_blocks(sample):
    expected = [
        "Lanes · 11:42 PM CT\n"
        "BandDuder running · 27 waiting, 0 in progress, 10 released, 14 done, 4 blocked\n"
        "Jeff 4 · progress-events\n"
        "Bands running · 4 waiting, 0 in progress, 1 released, 5 done, 2 blocked\n"
        "Andrea running · Jeff 1 · an-status-bridge\n"
        "ConsoleIQ running · 32 waiting, 1 in progress, 0 released, 8 done, 1 blocked",
        "Open PRs · 11:42 PM CT\nStoryBoard 22 · RadDadSite 5 · StalemateSite 281\n"
        "Cursor-OpenClaw-Integration 7 · ConsoleIQ 18",
        "Health · 11:42 PM CT\nBandDuder healthy · release 7c554c1a",
        "Usage · 11:42 PM CT\nGrok/Cursor week 51.2% used (6:55 PM CT, stale)\n"
        "MiniMax 55% left (11:42 PM CT)\nClaude cooling down until Dec 27, 1:22 AM CT",
    ]
    assert sample.ask("status").split("\n\n") == expected
    assert [sample.ask(t) for t in ("lanes", "PRs", "health", "usage")] == expected


def test_fresh_snapshot_does_not_refresh_old_reading(sample):
    sample.status = None
    sample.now = datetime.fromisoformat("2026-12-26T12:50:30-06:00")
    assert "48.5% used (7:33 AM CT, stale)" in sample.ask("usage")
    assert not any(Path(c[0]).name in ("gh", "curl", "lease") for c in sample.calls)
    lanes = sample.ask("lanes")
    assert "Bands idle" in lanes and "ConsoleIQ stopped" in lanes
    assert "progress-events" in lanes and "stale" not in lanes
    assert "never-show" not in lanes and "note" not in lanes
    sample.now = datetime.fromisoformat("2026-12-26T13:20:00-06:00")
    assert "12:50 PM CT, stale" in sample.ask("lanes")
