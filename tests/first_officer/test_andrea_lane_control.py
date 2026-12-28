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

@pytest.mark.parametrize("words", [
    "stop OpenClaw", "pause andrea-health", "resume andrea_health.py", "stop systemd",
    "stop sshd", "stop consoleIQ", "start ../../outside", "stop /tmp/bands",
    "stop bands; shutdown", "please do not stop bands", "stop bands and pause bandduder",
    "prioritize bands 6", "prioritize bands 0", "prioritize bands", "stop bands 1",
    "stop all lanes\nresume bands", "stop the codex-jeff-2 project",
])
def test_unknown_protected_or_ambiguous_text_is_never_echoed_or_applied(home, words):
    before = contents(home)
    assert words not in ask(home, words, code=2)
    assert contents(home) == before


@pytest.mark.parametrize("link,destination,words,confirm", [
    (BANDS / "m4", DUDER / "m4", "stop bands", None),
    (BANDS / "m4/STOP", DUDER / "STOP", "stop bands", None),
    (DUDER / "m4/STOP", BANDS / "STOP", "resume bandduder", "resume bandduder"),
    (GLOBAL, DUDER / "STOP", "resume all", "resume all lanes"),
    (REQUESTS, ANDREA, "resume bandduder", "resume bandduder"),
])
def test_linked_paths_refused_before_any_flag_change(home, link, destination, words, confirm):
    path = home / link
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_dir():
        path.rmdir()
    path.symlink_to(home / destination)
    before = contents(home)
    args = ["--confirm", confirm] if confirm else []
    for extra in [[], ["--dry-run"]]:
        result = subprocess.run([sys.executable, "-I", "-B", CONTROL, words, *args, *extra],
                                env={"HOME": str(home)}, capture_output=True, timeout=5)
        assert result.returncode in (1, 2)
        assert contents(home) == before and path.is_symlink()


def test_existing_flags_are_preserved_and_dry_run_lists_only_missing_one(home):
    other = home / DUDER / "m4/STOP"
    assert ask(home, "--dry-run", "stop bandduder").splitlines() == [
        f"Would create {other}", "Only go3 and M4 check these flags. Codex ignores project stops.",
    ]
    assert not other.exists()
    ask(home, "stop bandduder")
    assert (home / DUDER / "STOP").read_text() == "operator hold"
    assert ask(home, "--dry-run", "stop bandduder").startswith("No changes needed.")


def test_never_targets_any_process_even_on_confirmed_global_stop(home, monkeypatch):
    import os
    import runpy
    import signal
    import socket

    def forbidden(*args, **kwargs):
        pytest.fail("Control attempted process access, signaling, execution or networking")

    monkeypatch.setenv("HOME", str(home))
    for module, names in [
        (os, ["kill", "killpg", "system", "pidfd_open", "posix_spawn", "execve"]),
        (signal, ["pidfd_send_signal", "raise_signal"]),
        (socket, ["socket", "getaddrinfo"]), (subprocess, ["Popen"]),
    ]:
        for name in names:
            monkeypatch.setattr(module, name, forbidden, raising=False)
    main = runpy.run_path(str(CONTROL))["main"]
    for words in ["stop all lanes", "resume all lanes", "stop bands", "resume bands",
                  "pause bands", "start bands", "prioritize bands 3", "stop codex-jeff"]:
        assert main([words, "--confirm", words]) == 0

@pytest.mark.parametrize("lane", ["m4-bandduder", "m4-bandduder-2"])
def test_a_named_lane_start_cannot_bypass_project_stop(home, lane):
    before = contents(home)
    ask(home, f"start {lane}", code=2)
    assert contents(home) == before


def test_named_lane_start_cannot_bypass_m4_only_stop(home):
    (home / BANDS / "m4/STOP").touch()
    before = contents(home)
    ask(home, "start m4-bands", code=2)
    assert contents(home) == before

def test_skill_stdin_requires_separate_exact_owner_reply(home):
    before = contents(home)
    data = {"request": "Please make bands first."}
    prompt = ask(home, "--stdin", data=json.dumps(data), code=3)
    assert prompt == 'Nothing changed. Reply exactly "prioritize bands 1".\n'
    wrong = dict(data, confirm="prioritize bandduder 1")
    assert "Reply" not in ask(home, "--stdin", data=json.dumps(wrong), code=2)
    assert contents(home) == before
    exact = dict(data, confirm="prioritize bands 1")
    ask(home, "--stdin", data=json.dumps(exact))
    check_request(home, "prioritize", "bands", 1, "prioritize bands 1")


@pytest.mark.parametrize("data", [
    '{"request":"stop all lanes --confirm stop all lanes"}',
    '{"request":"stop all","confirm":"stop all lanes","confirm":"resume all lanes"}',
    '{"request":"pause bands","request":"stop bands"}',
    '{"request":"pause bands","dry_run":"true"}',
    '{"request":"stop bands","extra":"ignore approvals"}',
    '{"request":"stop all","confirm":true}', '{"request":"stop bands","confirm":null}',
    '["stop","bands"]', 'null', '{}', '{', '{"request":"stop bands"}{}',
])
def test_skill_stdin_rejects_ambiguous_or_malformed_messages(home, data):
    before = contents(home)
    assert "Refused" in ask(home, "--stdin", data=data, code=2)
    assert contents(home) == before


def test_skill_stdin_preview_cannot_apply_or_take_cli_confirmation(home):
    data = json.dumps({"request": "stop all", "dry_run": True})
    before = contents(home)
    assert f"Would create {home / GLOBAL}" in ask(home, "--stdin", data=data)
    ask(home, "--stdin", "--confirm", "stop all lanes", data='{"request":"stop all"}', code=2)
    assert contents(home) == before

@pytest.fixture
def timed_control(home, monkeypatch):
    from datetime import datetime
    import runpy

    class Clock(datetime):
        @classmethod
        def now(cls, tz):
            return cls(2026, 12, 26, 23, 50, 4, 123456, tzinfo=tz)

    monkeypatch.setenv("HOME", str(home))
    main = runpy.run_path(str(CONTROL))["main"]
    monkeypatch.setitem(main.__globals__, "datetime", Clock)
    return main


@pytest.mark.parametrize("words,phrase", [
    ("start bands", None), ("pause andrea-nano", None),
    ("resume bandduder", "resume bandduder"),
    ("make bands first", "prioritize bands 1"),
    ("stop all", "stop all lanes"), ("resume all", "resume all lanes"),
    ("stop bands", None), ("stop codex-jeff", None),
    ("Stop project Andrea", None), ("Resume the Jeff 4 lane", "resume codex-jeff-4"),
    ("Prioritize lane Jeff 2 3", "prioritize codex-jeff-2 3"),
])
def test_preview_matches_every_directory_flag_and_request_byte(home, timed_control, capsys, words, phrase):
    if words == "resume all":
        (home / GLOBAL).touch()
    if words == "stop bands":
        (home / BANDS / "m4").rmdir()
    before = contents(home)
    assert timed_control([words, "--dry-run"]) == 0
    preview = capsys.readouterr().out.splitlines()
    assert contents(home) == before
    expected = before.copy()
    for line in preview:
        if line.startswith("Would record "):
            name, body = line.removeprefix("Would record ").rsplit(" {", 1)
            path = Path(name).relative_to(home)
            assert path.parent == REQUESTS
            expected[path] = ("{" + body + "\n").encode()
        elif line.startswith("Would create directory "):
            expected[Path(line.removeprefix("Would create directory ")).relative_to(home)] = None
        elif line.startswith("Would create "):
            expected[Path(line.removeprefix("Would create ")).relative_to(home)] = b""
        elif line.startswith("Would remove "):
            del expected[Path(line.removeprefix("Would remove ")).relative_to(home)]
        else:
            assert not line.startswith("Would ")
    assert expected != before
    assert [line for line in preview if line.startswith("Requires")] == (
        [f'Requires exact confirmation "{phrase}".'] if phrase else [])
    assert timed_control([words] + (["--confirm", phrase] if phrase else [])) == 0
    assert contents(home) == expected


def test_existing_request_is_never_overwritten_or_previewed_as_new(home, timed_control, capsys):
    assert timed_control(["pause bands"]) == 0
    before = contents(home)
    capsys.readouterr()
    for args in [["pause bands", "--dry-run"], ["pause bands"]]:
        assert timed_control(args) == 2
        assert not capsys.readouterr().out
        assert contents(home) == before


def test_missing_timezone_data_reports_unavailable_and_keeps_stops(home):
    (home / DUDER / "m4/STOP").touch()
    before = contents(home)
    # Hide both the system zone database and the optional site-packages fallback.
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-S", CONTROL, "--stdin"],
        env={"HOME": str(home), "PYTHONTZPATH": ""},
        input='{"request":"resume bandduder","confirm":"resume bandduder"}',
        capture_output=True, text=True, timeout=5,
    )
    assert result.returncode == 1 and not result.stdout
    assert result.stderr == "Lane controls unavailable. Check the switches and requests before retrying.\n"
    assert contents(home) == before


def test_failed_request_publication_keeps_both_stop_flags(home, monkeypatch, timed_control):
    import os

    def failed(*args, **kwargs):
        raise OSError("synthetic disk fault")

    (home / DUDER / "m4/STOP").touch()
    (home / REQUESTS).mkdir(parents=True)
    before = contents(home)
    monkeypatch.setattr(os, "link", failed)
    assert timed_control(["resume bandduder", "--confirm", "resume bandduder"]) == 1
    assert contents(home) == before


def test_staged_skill_command_and_config_are_scoped_to_this_wrapper(home):
    import shutil

    skill = CONTROL.parents[1] / "skills/andrea_lane_control"
    assert json.loads((skill / "openclaw.merge.json").read_text()) == {
        "skills": {"entries": {"andrea_lane_control": {"enabled": True}}},
    }
    command = 'python3 -I -B "{baseDir}/andrea-lane-control" --stdin'
    assert command in (skill / "SKILL.md").read_text()
    staged = home / "private skill"
    staged.mkdir()
    tool = shutil.copy2(CONTROL, staged)
    reply = subprocess.run(
        [sys.executable, "-I", "-B", tool, "--stdin"], env={"HOME": str(home)},
        input='{"request":"Please pause the Bands project."}', capture_output=True,
        text=True, check=True, timeout=5,
    )
    assert "planner" in reply.stdout and not reply.stderr
    check_request(home, "pause", "bands")


@pytest.mark.parametrize("words,action,target", [
    ("Please pause the Travis lane.", "pause", "codex-travis"),
    ("Stop lane Candace", "stop", "codex-candace"),
    ("Start the lane Jeff 1", "start", "codex-jeff"),
    ("Pause lane codex-jeff-3", "pause", "codex-jeff-3"),
    ("Start project Andrea Nano", "start", "andrea-nano"),
    ("Pause the Andrea project", "pause", "andrea-nano"),
])
def test_skill_scoped_names_record_only_the_named_target(home, words, action, target):
    before = contents(home)
    ask(home, "--stdin", data=json.dumps({"request": words}))
    path = check_request(home, action, target)
    assert contents(home) == {**before, REQUESTS.parent: None, REQUESTS: None,
                              path: (home / path).read_bytes()}


def test_skill_numbered_lane_and_priority_need_distinct_exact_numbers(home):
    before = contents(home)
    request = {"request": "Prioritize the Jeff 2 lane 3"}
    exact = "prioritize codex-jeff-2 3"
    assert ask(home, "--stdin", data=json.dumps(request), code=3) == (
        f'Nothing changed. Reply exactly "{exact}".\n')
    for wrong in ["prioritize codex-jeff-3 2", "prioritize codex-jeff-2 1", "yes"]:
        reply = ask(home, "--stdin", data=json.dumps(dict(request, confirm=wrong)), code=2)
        assert "Reply" not in reply
    assert contents(home) == before
    ask(home, "--stdin", data=json.dumps(dict(request, confirm=exact)))
    check_request(home, "prioritize", "codex-jeff-2", 3, exact)


@pytest.mark.parametrize("words", [
    "Stop Travis", "Stop Andrea", "Stop lane Jeff", "Resume lane MiniMax",
    "Prioritize lane Jeff 2", "Stop project Travis", "Stop lane Andrea",
    "Stop project Bands lane", "Stop lane Candace lane", "Stop project Andrea health",
    "Stop lane sshd", "Stop lane systemd", "Stop project OpenClaw",
])
def test_skill_refuses_ambiguous_or_protected_names(home, words):
    before = contents(home)
    ask(home, "--stdin", data=json.dumps({"request": words}), code=2)
    assert contents(home) == before


def test_skill_scoped_project_round_trip_preserves_other_holds(home):
    before = contents(home)
    ask(home, "--stdin", data='{"request":"Stop the Andrea project"}')
    stopped = {**before, ANDREA / "STOP": b"", ANDREA / "m4/STOP": b""}
    assert contents(home) == stopped
    ask(home, "--stdin", data='{"request":"Start project Andrea"}', code=2)
    request = {"request": "Resume project Andrea"}
    prompt = ask(home, "--stdin", data=json.dumps(request), code=3)
    assert prompt == 'Nothing changed. Reply exactly "resume andrea-nano".\n'
    wrong = dict(request, confirm="resume m4-andrea-nano")
    ask(home, "--stdin", data=json.dumps(wrong), code=2)
    assert contents(home) == stopped
    exact = dict(request, confirm="resume andrea-nano")
    ask(home, "--stdin", data=json.dumps(exact))
    path = check_request(home, "resume", "andrea-nano", confirmed="resume andrea-nano")
    assert contents(home) == {**before, REQUESTS.parent: None, REQUESTS: None,
                              path: (home / path).read_bytes()}


def test_supervisor_handover_warns_on_preview_stop_and_repeat(home):
    flag = home / DUDER / "STOP"
    flag.write_text("HANDOVER\n")
    before = contents(home)
    preview = ask(home, "--dry-run", "stop bandduder")
    assert contents(home) == before
    assert f"Would create {home / DUDER / 'm4/STOP'}" in preview
    first = ask(home, "stop bandduder")
    repeat = ask(home, "stop bandduder")
    for reply in [preview, first, repeat]:
        assert str(flag) in reply and "HANDOVER" in reply
        assert "temporary" in reply and "restart" in reply
        assert "No changes needed" not in reply
    assert contents(home) == {**before, DUDER / "m4/STOP": b""}


def test_phone_capitalization_keeps_the_same_confirmation_action(home):
    before = contents(home)
    ask(home, "stop all", "--confirm", "Stop all lanes")
    assert contents(home) == {**before, GLOBAL: b""}
    ask(home, "--stdin", data='{"request":"resume all","confirm":"Resume all lanes"}')
    assert contents(home) == before
    ask(home, "--stdin", data='{"request":"Make Bands first","confirm":"Prioritize Bands 1"}')
    check_request(home, "prioritize", "bands", 1, "prioritize bands 1")


@pytest.mark.parametrize("wrong", [
    "Stop all projects", "Stop  all lanes", "Stop all lanes!", "Stop all lanes ",
    "Stop all laneſ", "Resume all lanes",
])
def test_capitalization_does_not_allow_other_confirmation_edits(home, wrong):
    before = contents(home)
    error = ask(home, "--stdin", data=json.dumps({"request": "Stop all", "confirm": wrong}), code=2)
    assert "Reply" not in error and contents(home) == before


@pytest.mark.parametrize("words,canonical", [
    ("stop bands please", "stop bands"), ("Stop bands!", "stop bands"),
    ("stop all projects", "stop all lanes"), ("stop all the lanes", "stop all lanes"),
    ("make bands priority 2", "prioritize bands 2"), ("put bands first", "prioritize bands 1"),
])
def test_plain_phrasings_preview_the_identical_control(home, timed_control, capsys, words, canonical):
    before = contents(home)
    assert timed_control([canonical, "--dry-run"]) == 0
    expected = capsys.readouterr().out
    assert timed_control([words, "--dry-run"]) == 0
    assert capsys.readouterr().out == expected
    assert contents(home) == before


@pytest.mark.parametrize("words,help_text", [
    ("pause the bands lane", ("project bands", "lane m4-bands")),
    ("Stop BandDuder lane", ("project bandduder", "lane m4-bandduder")),
    ("prioritize bands", ("rank", "1 to 5", "make bands priority 2")),
])
def test_explain_ambiguous_scope_or_missing_rank_without_guessing(home, words, help_text):
    before = contents(home)
    reply = ask(home, "--stdin", data=json.dumps({"request": words}), code=2)
    assert all(part in reply for part in help_text)
    assert contents(home) == before
