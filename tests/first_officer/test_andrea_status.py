"""Offline recordings. No real subprocess, home directory, network or Telegram."""
import json
import re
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


def test_two_named_projects_status_returns_only_those_projects(sample):
    data = json.loads((DATA / "three-projects.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.data["units"] = "\n".join(data["units"])
    sample.data["leases"] = data["leases"]
    labels = ("BandDuder", "Bands", "ConsoleIQ", "Andrea")
    expected = {
        "lanes:bandduder,bands": (("BandDuder", "Bands"), "ConsoleIQ",
                                  ("progress-events", "fan-and-booker")),
        "lanes:consoleiq,bandduder": (("ConsoleIQ", "BandDuder"), "Bands",
                                      ("progress-events",)),
    }
    for topic, (present, absent, items) in expected.items():
        text = sample.ask(topic)
        assert text.startswith("Lanes · ")
        assert sorted((name for name in labels if name in text), key=text.index) == list(present)
        assert absent not in text
        for item in items:
            assert item in text
        if topic == "lanes:consoleiq,bandduder":
            assert "fan-and-booker" not in text
        assert "Idle" not in text
    calls = len(sample.calls)
    for bad in ("lanes:bandduder,bands,consoleiq",
                "lanes:bandduder,nope", "lanes:bandduder,"):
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


def test_two_named_projects_follow_request_order(sample):
    data = json.loads((DATA / "three-projects.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.data["units"] = "\n".join(data["units"])
    sample.data["leases"] = data["leases"]
    labels = ("BandDuder", "Bands", "ConsoleIQ", "Andrea")
    orders = {
        "lanes:bandduder,consoleiq": ["BandDuder", "ConsoleIQ"],
        "lanes:consoleiq,bandduder": ["ConsoleIQ", "BandDuder"],
        "lanes:bands,bandduder": ["Bands", "BandDuder"],
        "lanes:bandduder,bands": ["BandDuder", "Bands"],
    }
    for topic, expected in orders.items():
        text = sample.ask(topic)
        assert sorted((name for name in labels if name in text), key=text.index) == expected, topic
    forward = sample.ask("lanes:bandduder,consoleiq")
    reverse = sample.ask("lanes:consoleiq,bandduder")
    assert (sorted((name for name in labels if name in reverse), key=reverse.index)
            == list(reversed(sorted((name for name in labels if name in forward), key=forward.index))))


def test_repeated_project_name_returns_its_status_once(sample):
    data = json.loads((DATA / "three-projects.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.data["units"] = "\n".join(data["units"])
    sample.data["leases"] = data["leases"]
    labels = ("BandDuder", "Bands", "ConsoleIQ", "Andrea")
    repeats = {
        "lanes:bandduder,bandduder": ("BandDuder", None),
        "lanes:bandduder,bands,bandduder": ("BandDuder", "Bands"),
        "lanes:consoleiq,consoleiq": ("ConsoleIQ", None),
    }
    for topic, present in repeats.items():
        text = sample.ask(topic)
        assert text.startswith("Lanes · ")
        expected = [name for name in present if name]
        assert [name for name in labels if name in text] == expected
        for name in expected:
            assert text.count(name) == 1
    calls = len(sample.calls)
    for bad in ("lanes:bandduder,bandduder,bands,bands,consoleiq",
                "lanes:bandduder,bandduder,nope", "lanes:bandduder,"):
        with pytest.raises(ValueError):
            sample.ask(bad)
    assert len(sample.calls) == calls


def test_hyphenated_project_name_resolves_one_project_without_splitting_it(sample):
    data = json.loads((DATA / "three-projects.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.data["units"] = "\n".join([*data["units"], "codex-jeff-nuc.service"])
    sample.data["leases"] = {**data["leases"], "andrea-nano": (
        "andrea-nano an-status-bridge codex-jeff held until 2026-12-27T01:32:15 | working on it"
    )}
    labels = ("BandDuder", "Bands", "ConsoleIQ", "Andrea")
    text = sample.ask("lanes:andrea-nano")
    assert text == "Lanes · 11:42 PM CT\nAndrea running · Jeff 1 · an-status-bridge"
    assert [name for name in labels if name in text] == ["Andrea"]
    assert "Idle" not in text
    two = sample.ask("lanes:andrea-nano,bands")
    assert sorted((name for name in labels if name in two), key=two.index) == ["Andrea", "Bands"]


def test_partial_snapshot_leaves_the_available_project_status_readable(sample):
    data = json.loads((DATA / "partial-snapshot.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = None
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"
    snapshot.write_text("\n".join(data["snapshot"]) + "\n")
    sample.data["units"] = "\n".join(data["units"])
    sample.data["leases"] = data["leases"]
    labels = ("BandDuder", "Bands", "ConsoleIQ", "Andrea")
    expected = [
        "Lanes · 11:42 PM CT",
        "BandDuder running · 27 waiting, 0 in progress, 10 released, 14 done, 4 blocked",
        "Jeff 4 · progress-events",
        "Bands unavailable",
    ]
    assert sample.ask("lanes:bandduder,bands").splitlines() == expected
    reverse = sample.ask("lanes:bands,bandduder").splitlines()
    assert reverse[1] == "Bands unavailable"
    assert reverse[2:] == expected[1:-1]
    for text in ("\n".join(expected), "\n".join(reverse)):
        assert text.count("unavailable") == 1
        assert sorted((name for name in labels if name in text), key=text.index) in (
            ["BandDuder", "Bands"], ["Bands", "BandDuder"])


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


def test_project_name_inside_another_word_does_not_match_a_known_project(sample):
    data = json.loads((DATA / "bands-only.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.data["units"] = "\n".join(data["units"])
    sample.data["leases"] = data["leases"]
    text = sample.ask("lanes:bands")
    assert text == (
        "Lanes · 11:42 PM CT\n"
        "Bands running · 4 waiting, 0 in progress, 1 released, 5 done, 2 blocked\n"
        "MiniMax · fan-and-booker"
    )
    calls = len(sample.calls)
    for bad in ("lanes:headbands", "lanes:headbands,bands", "lanes:bands,headbands"):
        with pytest.raises(ValueError):
            sample.ask(bad)
    assert len(sample.calls) == calls


def test_numeric_project_names_return_only_the_requested_project(sample):
    data = json.loads((DATA / "numeric-projects.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.reply.__globals__["PROJECTS"] = data["projects"]
    sample.reply.__globals__["JOBS"] = {}
    expected = {
        "lanes:studio2": ("Studio2 running · 3 waiting, 0 in progress, 0 released, 1 done, 0 blocked",
                          "Studio20", "7 waiting"),
        "lanes:studio20": ("Studio20 running · 7 waiting, 0 in progress, 0 released, 2 done, 0 blocked",
                           "Studio2", "3 waiting"),
    }
    for topic, (row, other, other_counts) in expected.items():
        text = sample.ask(topic)
        assert text == "Lanes · 11:42 PM CT\n" + row
        assert re.search(rf"\b{other}\b", text) is None
        assert other_counts not in text
    both = sample.ask("lanes:studio2,studio20").splitlines()
    assert both == ["Lanes · 11:42 PM CT", expected["lanes:studio2"][0], expected["lanes:studio20"][0]]
    calls = len(sample.calls)
    for bad in ("lanes:studio200", "lanes:studio", "lanes:studio2x"):
        with pytest.raises(ValueError):
            sample.ask(bad)
    assert len(sample.calls) == calls


def test_multiword_project_name_returns_only_that_project(sample):
    data = json.loads((DATA / "multiword-projects.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    sample.status = "\n".join(data["status"])
    sample.reply.__globals__["PROJECTS"] = data["projects"]
    sample.reply.__globals__["JOBS"] = {}
    expected = {
        "lanes:game-night": ("Game Night running · 2 waiting, 0 in progress, 0 released, 1 done, 0 blocked",
                             "Game running", "5 waiting"),
        "lanes:game": ("Game running · 5 waiting, 0 in progress, 0 released, 3 done, 0 blocked",
                       "Game Night", "2 waiting"),
    }
    for topic, (row, other, other_counts) in expected.items():
        text = sample.ask(topic)
        assert text == "Lanes · 11:42 PM CT\n" + row
        assert other not in text
        assert other_counts not in text
    both = sample.ask("lanes:game-night,game").splitlines()
    assert both == ["Lanes · 11:42 PM CT", expected["lanes:game-night"][0], expected["lanes:game"][0]]
    calls = len(sample.calls)
    for bad in ("lanes:game-nightly", "lanes:game night", "lanes:night"):
        with pytest.raises(ValueError):
            sample.ask(bad)
    assert len(sample.calls) == calls


def test_recorded_zero_completion_count_remains_visible_in_status(sample):
    data = json.loads((DATA / "zero-progress.json").read_text())
    sample.now = datetime.fromisoformat(data["at"])
    # Use the offline snapshot as the only status record.
    sample.status = ""
    snapshot = sample.state.parents[1] / ".openclaw/workspace/MEMORY.md"
    snapshot.write_text("\n".join(data["snapshot"]) + "\n")

    lanes = sample.ask("lanes")
    row = "BandDuder idle · 5 waiting, 0 in progress, 0 released, 0 done, 0 blocked"
    assert lanes.splitlines()[1] == row
    assert "Lanes · 10:13 AM CT" in lanes.splitlines()[0]
    # Five recorded tasks, zero complete: the zero stays visible, never unavailable.
    assert "5 waiting" in lanes and "0 done" in lanes
    assert "unavailable" not in lanes.splitlines()[1] and "never-show" not in lanes
    assert sample.ask("status").split("\n\n")[0] == lanes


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
