"""Offline recordings. No real subprocess, home directory, network or Telegram."""
import json
import runpy
import subprocess
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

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
    s.reply = reply
    s.ask = lambda topic: reply(topic, s.now)
    return s


def test_status_is_four_short_individually_addressable_blocks(sample):
    expected = [
        "Lanes · 11:42 PM CT\n"
        "BandDuder running · 27 waiting, 0 in progress, 10 released, 14 done, 4 blocked\n"
        "Jeff 4 · progress-events\n"
        "Bands running · 4 waiting, 0 in progress, 1 released, 5 done, 2 blocked\n"
        "Andrea running · Jeff 1 · an-status-bridge\n"
        "ConsoleIQ · 32 waiting, 1 in progress, 0 released, 8 done, 1 blocked",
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
    assert "Bands idle" in lanes
    assert "ConsoleIQ · 32 waiting, 1 in progress, 0 released, 8 done, 1 blocked" in lanes.splitlines()
    assert "progress-events" in lanes and "stale" not in lanes
    assert "never-show" not in lanes and "note" not in lanes
    sample.now = datetime.fromisoformat("2026-12-26T13:20:00-06:00")
    assert "12:50 PM CT, stale" in sample.ask("lanes")


def test_completed_project_is_distinct_from_idle_without_active_work(sample, tmp_path):
    sample.status = None
    sample.data["units"] = ""
    sample.data["leases"] = dict.fromkeys(sample.data["leases"], "")
    snapshot = tmp_path / ".openclaw/workspace/MEMORY.md"

    def bands(todo=0, released=0, done=5, blocked=0):
        snapshot.write_text(
            "## Live Jarvis Project Snapshot (offline)\n"
            "Jarvis status (2026-12-26 23:42 CT):\n"
            f"- bands: stopped | todo={todo} doing=0 released={released} done={done} blocked={blocked}\n"
        )
        return next(row for row in sample.ask("status").splitlines() if row.startswith("Bands "))

    assert bands() == "Bands completed · 0 waiting, 0 in progress, 0 released, 5 done, 0 blocked"
    assert bands(todo=1) == "Bands idle · 1 waiting, 0 in progress, 0 released, 5 done, 0 blocked"
    assert bands(done=0).startswith("Bands idle ·")
    assert bands(released=1).startswith("Bands idle ·")
    assert bands(blocked=1).startswith("Bands idle ·")


def test_a_live_assignment_takes_precedence_over_the_project_worker_flag(sample):
    sample.status = sample.status.replace("bandduder: running", "bandduder: stopped")
    assert "BandDuder running" in sample.ask("lanes")
    sample.data["units"] = ""
    lanes = sample.ask("lanes")
    assert "BandDuder idle" in lanes and "Andrea idle" in lanes
    assert "progress-events" not in lanes and "an-status-bridge" not in lanes


def test_missing_or_malformed_sources_never_mean_zero_or_healthy(sample):
    sample.data["prs"]["StoryBoard"] = {"total_count": 0, "incomplete_results": True}
    sample.data["prs"]["RadDadSite"]["total_count"] = 0
    sample.data["prs"]["consoleIQ"]["total_count"] = "never-show"
    sample.data["health"]["release"] = "never-show"
    sample.data["health"]["queue"]["stuck"] = True
    sample.data["leases"]["andrea-nano"] = None
    (sample.state / "model-cooldowns.json").write_text("not json")
    sample.status = sample.status.replace("doing=1", "doing=1 never-show")
    output = sample.ask("status")
    assert "StoryBoard unavailable · RadDadSite 0" in output
    assert output.count("ConsoleIQ unavailable") == 2
    assert "Andrea unavailable" in output and "Claude unavailable" in output
    assert "BandDuder needs attention · release unavailable" in output
    assert "never-show" not in output


def test_snapshot_item_ids_cannot_be_invented_by_a_note_or_mixed_project_row(sample):
    sample.status = None
    sample.data["units"] = ""
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"
    snapshot.write_text(snapshot.read_text().replace("(partial note)", "(partial note; never-show (hidden))"))
    sample.data["leases"]["bands"] = (
        "consoleiq never-show m4-bands held until 2026-12-27T01:42:17 | working on it"
    )
    assert "never-show" not in sample.ask("lanes")


def test_summer_ct_and_expired_cooldowns_and_readings(sample):
    sample.now = datetime.fromisoformat("2027-07-01T13:50:00-05:00")
    sample.status = "- Shared Grok/Cursor week: REFUSE: 82.0% is over today's line 60.0%"
    meter = sample.state / "shared-week.json"
    meter.write_text(json.dumps({"percent": 82, "read_at": "2027-07-01T18:43:20+00:00",
                                 "resets_at": "2027-07-03T19:00:00+00:00"}))
    (sample.state / "minimax-pace.log").write_text("2027-07-01 12:00:00 builder never-show after left=31.0 floor=5\n")
    assert sample.ask("usage") == (
        "Usage · 1:50 PM CT\nGrok/Cursor week 82% used (1:43 PM CT)\n"
        "MiniMax 31% left (12:00 PM CT, stale)\nClaude no cooldown"
    )
    sample.now = datetime.fromisoformat("2027-07-04T13:50:00-05:00")
    assert "Grok/Cursor week unavailable" in sample.ask("usage")


@pytest.mark.parametrize("utc, offset, rendered", [
    ("2026-03-08T07:59:00+00:00", -6, "1:59 AM CT"),
    ("2026-03-08T08:00:00+00:00", -5, "3:00 AM CT"),
    ("2026-11-01T06:30:00+00:00", -5, "1:30 AM CT"),
    ("2026-11-01T07:30:00+00:00", -6, "1:30 AM CT"),
])
def test_displayed_central_times_follow_2026_daylight_saving_transitions(utc, offset, rendered):
    status = runpy.run_path(str(TOOL))
    at = status["timestamp"](utc)
    assert at.utcoffset() == timedelta(hours=offset)
    now = status["timestamp"](at.date().isoformat() + "T18:00:00+00:00")
    assert now.date() == at.date()
    assert status["clock"](at, now) == rendered


@pytest.mark.parametrize("utc, deadline, heading, week, cooldown", [
    ("2026-03-08T07:59:00Z", "2026-03-08T08:00:00Z", "1:59 AM CT",
     "25% used (1:59 AM CT)", "cooling down until 3:00 AM CT"),
    ("2026-11-01T06:59:00Z", "2026-11-01T07:00:00Z", "1:59 AM CT",
     "25% used (1:59 AM CT)", "cooling down until 1:00 AM CT"),
    ("2026-11-01T07:00:00Z", "2026-11-01T06:59:00Z", "1:00 AM CT",
     "unavailable", "no cooldown"),
])
def test_usage_deadlines_across_central_clock_changes(sample, utc, deadline, heading, week, cooldown):
    sample.now = datetime.fromisoformat(utc).astimezone(ZoneInfo("America/Chicago"))
    sample.status = "- Shared Grok/Cursor week: REFUSE"
    (sample.state / "shared-week.json").write_text(json.dumps({
        "percent": 25, "read_at": utc, "resets_at": deadline,
    }))
    (sample.state / "model-cooldowns.json").write_text(json.dumps({
        "jeff-claude": {"until": deadline},
    }))
    lines = sample.ask("usage").splitlines()
    assert lines[0] == f"Usage · {heading}"
    assert (lines[1], lines[3]) == (f"Grok/Cursor week {week}", f"Claude {cooldown}")


@pytest.mark.parametrize("topic, expected", [
    ("usage", "MiniMax 50% left (1:00 AM CT)"),
    ("lanes", "Idle (1:00 AM CT) · Jeff 1"),
])
def test_repeated_hour_shows_new_capacity_and_idle_time_after_lease_expires(sample, topic, expected):
    sample.now = datetime.fromisoformat("2026-11-01T07:00:00Z").astimezone(ZoneInfo("America/Chicago"))
    sample.data["units"] = "codex-jeff-nuc.service loaded active running"
    sample.data["leases"]["andrea-nano"] = (
        "andrea-nano old-work codex-jeff held until 2026-11-01T06:59:00Z | working on it"
    )
    (sample.state.parent / "setup/health-alerts.json").write_text(json.dumps({
        "at": "2026-11-01T07:00:00Z",
        "active_without_build_lease": ["codex-jeff-nuc"],
        "alerts": [{"kind": "capacity", "where": "minimax", "message": "50% left."}],
    }))
    (sample.state / "minimax-pace.log").write_text(
        "2026-11-01 01:59:00 builder item after left=55.0 floor=5\n"
    )
    assert expected in sample.ask(topic).splitlines()


def test_idle_workers_need_a_report_and_a_running_service_and_yield_to_new_work(sample):
    sample.now = datetime.fromisoformat("2026-12-27T23:44:30-06:00")
    report = sample.state.parent / "setup/health-alerts.json"
    data = json.loads((DATA / "dec27-capacity.json").read_text())
    data["active_without_build_lease"].extend(["m4-consoleiq", "never-show"])
    report.write_text(json.dumps(data))
    sample.data["units"] = "\n".join(
        f"{unit}.service loaded active running" for unit in data["active_without_build_lease"]
    )
    idle = "Idle (11:43 PM CT) · Candace, Travis, MiniMax (BandDuder 1, BandDuder 2, Bands, Andrea)"
    lanes = sample.ask("lanes")
    assert idle in lanes.splitlines()
    assert "never-show" not in lanes and "m4-consoleiq" not in lanes
    assert sample.ask("status").split("\n\n")[0] == lanes

    sample.data["units"] = "codex-travis-bands.service\nm4-bands.service"
    sample.data["leases"]["bands"] = (
        "bands new-work codex-travis held until 2026-12-28T01:30:00 | working on it"
    )
    sample.now = datetime.fromisoformat("2026-12-27T23:55:00-06:00")
    lanes = sample.ask("lanes")
    assert "Travis · new-work" in lanes
    assert "Idle (11:43 PM CT, stale) · MiniMax (Bands)" in lanes.splitlines()
    sample.data["leases"]["bands"] = None
    assert "Idle (" not in sample.ask("lanes")


@pytest.mark.parametrize("item", ["release.v2", "consoleiq-private"])
def test_hidden_item_still_keeps_its_worker_busy(sample, item):
    sample.now = datetime.fromisoformat("2026-12-27T23:44:30-06:00")
    report = sample.state.parent / "setup/health-alerts.json"
    report.write_text((DATA / "dec27-capacity.json").read_text())
    sample.status = sample.status.replace("bands: running", "bands: stopped")
    sample.data["units"] = "codex-travis-bands.service\nm4-bands.service"
    sample.data["leases"]["bands"] = (
        f"bands {item} codex-travis held until 2026-12-27T23:45:00 | working on it"
    )

    lanes = sample.ask("lanes")
    assert "Idle (11:43 PM CT) · MiniMax (Bands)" in lanes.splitlines()
    assert "Bands running" in lanes and "Travis" in lanes.splitlines()
    assert item not in lanes

    sample.now = datetime.fromisoformat("2026-12-27T23:45:01-06:00")
    assert "Idle (11:43 PM CT) · Travis, MiniMax (Bands)" in sample.ask("lanes").splitlines()


def test_minimax_capacity_reading_competes_with_pacing_log_by_measurement_time(sample):
    sample.now = datetime.fromisoformat("2026-12-27T23:44:30-06:00")
    report = sample.state.parent / "setup/health-alerts.json"
    report.write_text((DATA / "dec27-capacity.json").read_text())
    pace = sample.state / "minimax-pace.log"
    pace.write_text("2026-12-27 16:49:25 builder item after left=5.0 floor=5\n")

    assert sample.ask("usage").splitlines()[2] == "MiniMax 4% left (11:43 PM CT)"
    sample.now = datetime.fromisoformat("2026-12-27T23:55:00-06:00")
    assert sample.ask("usage").splitlines()[2] == "MiniMax 4% left (11:43 PM CT, stale)"
    pace.write_text("2026-12-27 23:54:00 builder item after left=3.5 floor=5\n")
    assert sample.ask("usage").splitlines()[2] == "MiniMax 3.5% left (11:54 PM CT)"


def test_minimax_capacity_ignores_unrelated_or_unmeasured_alerts(sample):
    report = sample.state.parent / "setup/health-alerts.json"
    report.write_text(json.dumps({"at": sample.now.isoformat(), "alerts": [
        {"kind": "capacity", "where": "other", "message": "2.0% left. never-show"},
        {"kind": "other", "where": "minimax", "message": "3.0% left. never-show"},
        {"kind": "capacity", "where": "minimax", "message": "reserve unknown"},
        {"kind": "capacity", "where": "minimax", "message": "101% left. never-show"},
    ]}))
    assert sample.ask("usage").splitlines()[2] == "MiniMax unavailable"


def test_unknown_command_cannot_launch_any_read(sample):
    with pytest.raises(ValueError):
        sample.ask("status && stop")
    assert not sample.calls


def test_no_status_readings_pause_instead_of_showing_four_empty_blocks(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    def missing(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(subprocess, "run", missing)
    turn = json.loads((DATA / "dec25-turn.json").read_text())
    reply = runpy.run_path(str(TOOL))["reply"]
    assert reply("status", datetime.fromisoformat(turn["at"])) == "Status checks are paused right now."


def test_blank_successful_commands_are_not_an_idle_reading(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))

    def empty(argv, **kwargs):
        return subprocess.CompletedProcess(argv, 0, "  \n", "")

    monkeypatch.setattr(subprocess, "run", empty)
    turn = json.loads((DATA / "dec25-turn.json").read_text())
    reply = runpy.run_path(str(TOOL))["reply"]
    assert reply("status", datetime.fromisoformat(turn["at"])) == "Status checks are paused right now."


def test_missing_snapshot_labels_project_unavailable_and_keeps_other_results(sample):
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"

    present = json.loads((DATA / "projects-with-snapshot.json").read_text())
    sample.now = datetime.fromisoformat(present["at"])
    sample.status = "\n".join(present["status"])
    snapshot.write_text("\n".join(present["snapshot"]))
    sample.data["units"] = present["units"]
    sample.data["leases"] = present["leases"]
    text = sample.ask("status")
    assert "BandDuder running · 27 waiting, 1 in progress, 11 released, 14 done, 4 blocked" in text
    assert "Bands running · 4 waiting, 1 in progress, 1 released, 5 done, 2 blocked" in text
    assert "current-bandduder-task (2:10 PM CT)" in text
    assert "MiniMax · current-bands-task" in text
    counts = "ConsoleIQ · 32 waiting, 0 in progress, 0 released, 8 done, 1 blocked"
    assert [line for line in text.splitlines() if line.startswith("ConsoleIQ")] == [counts]

    missing = json.loads((DATA / "projects-missing-snapshot.json").read_text())
    sample.now = datetime.fromisoformat(missing["at"])
    sample.status = None
    snapshot.unlink()
    sample.data["units"] = missing["units"]
    sample.data["leases"] = missing["leases"]
    text = sample.ask("status")
    lanes = text.split("\n\n")[0].splitlines()
    for row in ("BandDuder unavailable", "Bands unavailable", "ConsoleIQ unavailable"):
        assert row in lanes
    assert "Jeff 4 · live-bandduder-task" in lanes
    assert "waiting-bands-task" not in text and "never-show" not in text
    for block in ("Open PRs · ", "Health · ", "Usage · "):
        assert block in text


@pytest.fixture
def three_projects(sample):
    data = json.loads((DATA / "three-projects.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.data["units"] = "\n".join(data["units"])
    sample.data["leases"] = data["leases"]
    return sample


def test_named_project_status_matches_mixed_case_project_names(three_projects):
    sample = three_projects
    outputs = [sample.ask(topic) for topic in ("lanes:BandDuder", "lanes:bandduder", "lanes:BANDDUDER")]
    assert len(set(outputs)) == 1
    text = outputs[0]
    assert text.startswith("Lanes · ")
    assert "BandDuder running · " in text and "progress-events" in text
    for absent in ("Bands", "ConsoleIQ", "Andrea", "fan-and-booker", "Idle"):
        assert absent not in text


@pytest.mark.parametrize("state", ["running", "stopped"])
@pytest.mark.parametrize("topic", ["lanes:consoleiq", "lanes:ConsoleIQ", "lanes:CONSOLEIQ"])
def test_named_consoleiq_status_is_counts_only(three_projects, state, topic):
    three_projects.status = three_projects.status.replace("consoleiq: running", f"consoleiq: {state}")
    assert three_projects.ask(topic) == (
        "Lanes · 11:42 PM CT\n"
        "ConsoleIQ · 32 waiting, 1 in progress, 0 released, 8 done, 1 blocked"
    )


def test_named_project_status_returns_only_that_project(three_projects):
    sample = three_projects
    expected = {
        "lanes:bandduder": [
            "BandDuder running · 27 waiting, 0 in progress, 10 released, 14 done, 4 blocked",
            "Jeff 4 · progress-events",
        ],
        "lanes:bands": [
            "Bands running · 4 waiting, 0 in progress, 1 released, 5 done, 2 blocked",
            "MiniMax · fan-and-booker",
        ],
        "lanes:consoleiq": [
            "ConsoleIQ · 32 waiting, 1 in progress, 0 released, 8 done, 1 blocked",
        ],
    }
    labels = ("BandDuder", "Bands", "ConsoleIQ", "Andrea")
    for topic, rows in expected.items():
        text = sample.ask(topic)
        assert text.splitlines() == ["Lanes · 11:42 PM CT", *rows]
        assert [name for name in labels if name in text] == [rows[0].split(" ")[0]]
        assert "Idle" not in text and "never-show" not in text
    calls = len(sample.calls)
    for bad in ("lanes:nope", "lanes:andrea", "lanes:bandduder;stop"):
        with pytest.raises(ValueError):
            sample.ask(bad)
    assert len(sample.calls) == calls


def test_exact_project_name_returns_only_its_own_fixture(sample):
    data = json.loads((DATA / "atlas-projects.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.reply.__globals__["PROJECTS"] = data["projects"]
    sample.reply.__globals__["JOBS"] = {}
    labels = ("Atlas", "Atlas Blue")

    atlas = sample.ask("lanes:atlas")
    assert atlas.startswith("Lanes · ")
    assert "Atlas running · 3 waiting, 0 in progress, 0 released, 1 done, 0 blocked" in atlas
    assert [name for name in labels if name in atlas] == ["Atlas"]
    assert "7 waiting" not in atlas

    blue = sample.ask("lanes:atlas-blue")
    assert blue.startswith("Lanes · ")
    assert "Atlas Blue running · 7 waiting, 0 in progress, 0 released, 2 done, 0 blocked" in blue
    assert "3 waiting" not in blue


@pytest.mark.parametrize("state", ["running", "stopped"])
def test_consoleiq_shows_only_counts(sample, state):
    sample.status = sample.status.replace("consoleiq: running", f"consoleiq: {state}")
    counts = "ConsoleIQ · 32 waiting, 1 in progress, 0 released, 8 done, 1 blocked"
    for topic in ("lanes:consoleiq", "  lanes:  consoleiq  "):
        assert sample.ask(topic) == f"Lanes · 11:42 PM CT\n{counts}"
    for topic in ("lanes", "status"):
        assert [line for line in sample.ask(topic).splitlines() if line.startswith("ConsoleIQ")] == [counts]


def test_named_project_lanes_ignores_extra_spaces_around_project(sample):
    outputs = [sample.ask(topic) for topic in ("lanes:bandduder", "  lanes: bandduder  ")]
    assert len(set(outputs)) == 1
    text = outputs[0]
    assert text.startswith("Lanes · ")
    assert "BandDuder running · " in text and "Jeff 4 · progress-events" in text
    for absent in ("Bands", "ConsoleIQ", "Andrea", "Idle"):
        assert absent not in text
    calls = len(sample.calls)
    for bad in ("lanes:nope", "lanes:andrea"):
        with pytest.raises(ValueError):
            sample.ask(bad)
    assert len(sample.calls) == calls


def test_workers_started_after_the_idle_report_stay_visible_without_guessing_items(sample):
    data = json.loads((DATA / "dec28-starts.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    report = sample.state.parent / "setup/health-alerts.json"
    report.write_text(json.dumps(data["watchdog"]))
    sample.data["leases"]["andrea-nano"] = data["assignment"]
    sample.data["units"] = "\n".join(
        f"{unit}.service loaded active running" for unit in data["running"] + ["m4-consoleiq", "codex-unknown"]
    )

    lanes = sample.ask("lanes")
    assert "Andrea running · Jeff 1 · an-status-bridge" in lanes.splitlines()
    assert "Idle (2:33 AM CT) · Candace, MiniMax (BandDuder 1, BandDuder 2, Bands, Andrea)" in lanes.splitlines()
    assert "Running, item unknown (2:34 AM CT) · Jeff 2, Jeff 3" in lanes.splitlines()
    assert "Jeff 4" not in lanes and "Travis" not in lanes
    assert "codex-unknown" not in lanes and "m4-consoleiq" not in lanes
    assert sample.ask("status").split("\n\n")[0] == lanes


def blocked_lanes(sample, **reason_fields):
    data = json.loads((DATA / "blank-blocker.json").read_text())
    data["board"]["items"][-1].update(reason_fields)
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    board = sample.state.parents[1] / "work/bandduder-1224"
    board.mkdir(parents=True)
    (board / "items.json").write_text(json.dumps(data["board"]))
    sample.data["leases"]["bandduder-1224"] = ""
    return sample.ask("lanes")


def test_blocked_project_with_a_blank_reason_stays_named_without_an_empty_reason_label(sample):
    lanes = blocked_lanes(sample)
    lines = lanes.splitlines()
    # The project is still identified and still reads as blocked.
    assert "BandDuder idle · 2 waiting, 0 in progress, 1 released, 2 done, 1 blocked" in lines
    assert "BandDuder blocked · no reason recorded." in lines
    # The reason label is never empty and the blank reason never leaks.
    assert not any(line.endswith("blocked ·") or line.endswith("blocked · ") for line in lines)
    assert "· ." not in lanes and "·  " not in lanes
    assert "blank-blocker" not in lanes and "previous work" not in lanes


@pytest.mark.parametrize("reason", ["x" * 130 + "!", "x" * 120], ids=["punctuated", "needs-period"])
def test_blocker_summary_fits_120_characters_including_punctuation(sample, reason):
    lanes = blocked_lanes(sample, blocker=reason)
    assert "BandDuder blocked · " + "x" * 117 + "..." in lanes.splitlines()


@pytest.mark.parametrize(("blocked_reason", "expected"), [
    ("  Waiting\n for approval. More details.", "Waiting for approval."),
    (" \t ", "Missing artwork."),
])
def test_blank_blocker_uses_first_nonblank_reason(sample, blocked_reason, expected):
    lanes = blocked_lanes(sample, blocker=" \n ", blocked_reason=blocked_reason, note=" Missing  artwork ")
    assert f"BandDuder blocked · {expected}" in lanes.splitlines()


@pytest.mark.parametrize("utc, record, expected_time, done", [
    # 3:00 CDT is only one minute ahead of 1:59 CST.
    ("2026-03-08T07:59:00Z", "03:00", "3:00 AM CT", 2),
    # 2:00 CST is 61 minutes ahead of 1:59 CDT. Keep the snapshot.
    ("2026-11-01T06:59:00Z", "02:00", "1:58 AM CT", 1),
    # The last reading before the clock rolled back is one minute old.
    ("2026-11-01T07:00:00Z", "01:59", "1:59 AM CT", 2),
])
def test_lane_record_skew_across_central_clock_changes(sample, utc, record, expected_time, done):
    sample.now = datetime.fromisoformat(utc).astimezone(ZoneInfo("America/Chicago"))

    def status(time, count):
        return (f"Jarvis status ({sample.now.date()} {time} CT):\n"
                f"- bands: running | todo=0 doing=0 released=0 done={count} blocked=0")

    sample.status = status(record, 2)
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n" + status("01:58", 1))
    assert sample.ask("lanes:bands").splitlines() == [
        f"Lanes · {expected_time}",
        f"Bands running · 0 waiting, 0 in progress, 0 released, {done} done, 0 blocked",
    ]


def test_a_future_record_cannot_replace_the_current_project_state(sample):
    morning = (
        "Jarvis status (2026-12-26 11:00 CT):\n"
        "- bandduder: running | todo=1 doing=0 released=0 done=2 blocked=0\n"
        "- bands: running | todo=1 doing=0 released=0 done=3 blocked=0\n"
        "- consoleiq: running | todo=1 doing=0 released=0 done=4 blocked=0"
    )
    afternoon = (
        "Jarvis status (2026-12-26 13:00 CT):\n"
        "- bandduder: stopped | todo=0 doing=0 released=0 done=9 blocked=0\n"
        "- bands: stopped | todo=0 doing=0 released=0 done=9 blocked=0\n"
        "- consoleiq: stopped | todo=0 doing=0 released=0 done=9 blocked=0"
    )
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"
    sample.now = datetime.fromisoformat("2026-12-26T12:00:00-06:00")
    sample.data["units"] = ""
    sample.data["leases"] = {"bandduder-1224": "", "bands": "", "andrea-nano": ""}

    # The future record arrives from the live status.
    sample.status = afternoon
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + morning + "\n")
    first = sample.ask("lanes")

    # The future record arrives from the snapshot.
    sample.status = morning
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + afternoon + "\n")
    second = sample.ask("lanes")

    assert first == second
    assert first.splitlines()[0].startswith("Lanes · 11:00 AM CT")
    for project, done in (("BandDuder", 2), ("Bands", 3), ("ConsoleIQ", 4)):
        # ConsoleIQ shows counts only, without a running or idle word.
        heading = project if project == "ConsoleIQ" else f"{project} running"
        assert (f"{heading} · 1 waiting, 0 in progress, 0 released, "
                f"{done} done, 0 blocked") in first.splitlines()
    assert "9 done" not in first and "1:00 PM CT" not in first

    # With no valid record at all there is no state to show.
    sample.status = afternoon
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + afternoon + "\n")
    assert "9 done" not in sample.ask("lanes")


def test_newest_project_record_wins_regardless_of_input_order(sample):
    older_active = (
        "Jarvis status (2026-12-26 22:00 CT):\n"
        "- bandduder: running | todo=1 doing=1 released=0 done=0 blocked=0\n"
        "- bands: running | todo=1 doing=1 released=0 done=0 blocked=0\n"
        "- consoleiq: running | todo=1 doing=1 released=0 done=0 blocked=0"
    )
    newer_completed = (
        "Jarvis status (2026-12-26 23:00 CT):\n"
        "- bandduder: stopped | todo=0 doing=0 released=0 done=1 blocked=0\n"
        "- bands: stopped | todo=0 doing=0 released=0 done=1 blocked=0\n"
        "- consoleiq: stopped | todo=0 doing=0 released=0 done=1 blocked=0"
    )
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"
    sample.now = datetime.fromisoformat("2026-12-26T23:02:30-06:00")
    sample.data["units"] = ""
    sample.data["leases"] = {"bandduder-1224": "", "bands": "", "andrea-nano": ""}

    # Older active status, newer completed snapshot.
    sample.status = older_active
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + newer_completed + "\n")
    first = sample.ask("lanes")

    # Older active snapshot, newer completed status.
    sample.status = newer_completed
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + older_active + "\n")
    second = sample.ask("lanes")

    assert first == second
    for heading in ("BandDuder completed", "Bands completed", "ConsoleIQ"):
        assert f"{heading} · 0 waiting, 0 in progress, 0 released, 1 done, 0 blocked" in first.splitlines()
    assert "1 in progress" not in first


def test_equal_time_status_records_prefer_latest_revision_in_either_order(sample):
    older_revision = (
        "Jarvis status (2026-12-26 23:00 CT, revision 2):\n"
        "- bandduder: running | todo=2 doing=2 released=0 done=0 blocked=0\n"
        "- bands: running | todo=2 doing=2 released=0 done=0 blocked=0\n"
        "- consoleiq: running | todo=2 doing=2 released=0 done=0 blocked=0"
    )
    latest_revision = (
        "Jarvis status (2026-12-26 23:00 CT, revision 10):\n"
        "- bandduder: stopped | todo=0 doing=0 released=0 done=2 blocked=0\n"
        "- bands: stopped | todo=0 doing=0 released=0 done=2 blocked=0\n"
        "- consoleiq: stopped | todo=0 doing=0 released=0 done=2 blocked=0"
    )
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"
    sample.now = datetime.fromisoformat("2026-12-26T23:02:30-06:00")
    sample.data["units"] = ""
    sample.data["leases"] = {"bandduder-1224": "", "bands": "", "andrea-nano": ""}

    # Latest revision in the status record, older revision in the snapshot.
    sample.status = latest_revision
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + older_revision + "\n")
    first = sample.ask("lanes")

    # Latest revision in the snapshot, older revision in the status record.
    sample.status = older_revision
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + latest_revision + "\n")
    second = sample.ask("lanes")

    assert first == second
    for heading in ("BandDuder completed", "Bands completed", "ConsoleIQ"):
        assert f"{heading} · 0 waiting, 0 in progress, 0 released, 2 done, 0 blocked" in first.splitlines()
    assert "2 in progress" not in first


def test_newer_lower_completion_count_supersedes_older_higher_count(sample):
    older_eight = (
        "Jarvis status (2026-12-26 22:00 CT):\n"
        "- bandduder: stopped | todo=0 doing=0 released=0 done=8 blocked=0\n"
        "- bands: stopped | todo=0 doing=0 released=0 done=8 blocked=0\n"
        "- consoleiq: stopped | todo=0 doing=0 released=0 done=8 blocked=0"
    )
    newer_six = (
        "Jarvis status (2026-12-26 23:00 CT):\n"
        "- bandduder: stopped | todo=0 doing=0 released=0 done=6 blocked=0\n"
        "- bands: stopped | todo=0 doing=0 released=0 done=6 blocked=0\n"
        "- consoleiq: stopped | todo=0 doing=0 released=0 done=6 blocked=0"
    )
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"
    sample.now = datetime.fromisoformat("2026-12-26T23:02:30-06:00")
    sample.data["units"] = ""
    sample.data["leases"] = {"bandduder-1224": "", "bands": "", "andrea-nano": ""}

    # Older eight-completion record first, then the newer six-completion record.
    sample.status = older_eight
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + newer_six + "\n")
    first = sample.ask("lanes")

    # Newer six-completion status record, older eight-completion snapshot.
    sample.status = newer_six
    snapshot.write_text("## Live Jarvis Project Snapshot (test)\n\n" + older_eight + "\n")
    second = sample.ask("lanes")

    assert first == second
    for heading in ("BandDuder completed", "Bands completed", "ConsoleIQ"):
        assert f"{heading} · 0 waiting, 0 in progress, 0 released, 6 done, 0 blocked" in first.splitlines()
    assert "8 done" not in first
