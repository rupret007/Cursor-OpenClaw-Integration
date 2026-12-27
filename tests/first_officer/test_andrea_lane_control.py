"""Exercise the user-facing wrapper in a synthetic HOME with no lane services."""

import json
from pathlib import Path
import subprocess
import sys

import pytest


CONTROL = Path(__file__).resolve().parents[2] / "bin/andrea-lane-control"
BANDS = Path("work/bands-1224/day")
DUDER = Path("work/bandduder-1224")
ANDREA = Path("work/andrea-nano-1226")
GLOBAL = Path("work/state/JARVIS_STOP")
REQUESTS = Path("work/state/andrea-lane-control/requests")


@pytest.fixture
def home(tmp_path):
    for job in (BANDS, DUDER, ANDREA):
        (tmp_path / job / "m4").mkdir(parents=True)
    (tmp_path / "work/state").mkdir()
    (tmp_path / DUDER / "STOP").write_text("operator hold")
    return tmp_path


def ask(home, *args, code=0, data=""):
    result = subprocess.run(
        [sys.executable, "-I", "-B", CONTROL, *args], env={"HOME": str(home)},
        input=data, capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == code, (result.stdout, result.stderr)
    assert not (result.stdout and result.stderr)
    return result.stdout or result.stderr


def contents(home):
    return {p.relative_to(home): p.read_bytes() if p.is_file() else None
            for p in home.rglob("*")}


def check_request(home, action, target, priority=None, confirmed=None):
    path, = (home / REQUESTS).glob("*.json")
    row = json.loads(path.read_text())
    assert path.stat().st_mode & 0o777 == 0o600
    assert row["id"] == path.stem
    assert row["action"] == action
    assert row["project" if target in ("bands", "bandduder", "andrea-nano") else "lane"] == target
    assert row["status"] == "pending" and row["source"] == "andrea-nano"
    assert row["priority"] == priority and row["confirmed"] == confirmed
    return path.relative_to(home)


@pytest.mark.parametrize("words,phrase", [
    ("stop all", "stop all lanes"),
    ("resume all lanes", "resume all lanes"),
    ("resume the BandDuder project", "resume bandduder"),
    ("make Bands first", "prioritize bands 1"),
    ("prioritize codex-jeff-2 3", "prioritize codex-jeff-2 3"),
])
def test_confirmation_asks_once_without_creating_any_files_or_directories(home, words, phrase):
    if words == "resume all lanes":
        (home / GLOBAL).touch()
    before = contents(home)
    assert ask(home, words, code=3) == f'Nothing changed. Reply exactly "{phrase}".\n'
    assert contents(home) == before


@pytest.mark.parametrize("words,wrong", [
    ("stop all lanes", "yes"),
    ("stop-all", "do not stop all lanes"),
    ("stop all", "stop all lanes please"),
    ("resume bandduder", "resume bands"),
    ("prioritize bands 1", "prioritize bands 2"),
    ("prioritize bands 1", "prioritize bands 1 "),
    ("stop bands", "stop all lanes"),
    ("pause bands", "resume bands"),
])
def test_wrong_confirmation_refused_without_reprompt(home, words, wrong):
    before = contents(home)
    reply = ask(home, words, "--confirm", wrong, code=2)
    assert "Refused" in reply and "Reply" not in reply
    assert contents(home) == before


def test_project_stop_resume_and_start_cannot_bypass_stop(home):
    before = contents(home)
    ask(home, "stop", "bands")
    stopped = {**before, BANDS / "STOP": b"", BANDS / "m4/STOP": b""}
    assert contents(home) == stopped
    ask(home, "stop bands")
    ask(home, "start bands", code=2)
    ask(home, "resume bands", code=3)
    assert contents(home) == stopped
    ask(home, "resume bands", "--confirm", "resume bands")
    path = check_request(home, "resume", "bands", confirmed="resume bands")
    assert contents(home) == {**before, REQUESTS.parent: None, REQUESTS: None,
                              path: (home / path).read_bytes()}


def test_global_round_trip_leaves_project_stop_intact(home):
    before = contents(home)
    ask(home, "stop all lanes", "--confirm", "stop all lanes")
    ask(home, "start andrea-nano", code=2)
    assert contents(home) == {**before, GLOBAL: b""}
    ask(home, "resume-all", "--confirm", "resume all lanes")
    assert contents(home) == before


@pytest.mark.parametrize("words,action,target,priority,confirmation", [
    ("Please start the Andrea Nano project", "start", "andrea-nano", None, None),
    ("pause Bands", "pause", "bands", None, None),
    ("make bands first", "prioritize", "bands", 1, "prioritize bands 1"),
    ("stop the codex-jeff-2 lane", "stop", "codex-jeff-2", None, None),
    ("resume m4-bands", "resume", "m4-bands", None, "resume m4-bands"),
])
def test_planner_requests_change_only_one_file(home, words, action, target, priority, confirmation):
    before = contents(home)
    args = ["--confirm", confirmation] if confirmation else []
    assert "planner" in ask(home, words, *args).lower()
    path = check_request(home, action, target, priority, confirmation)
    assert contents(home) == {**before, REQUESTS.parent: None, REQUESTS: None,
                              path: (home / path).read_bytes()}
