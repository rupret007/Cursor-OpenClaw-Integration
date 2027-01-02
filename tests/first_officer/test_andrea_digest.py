"""Replay synthetic Captain receipts with network and external commands blocked."""

from datetime import datetime
import importlib
import json
import os
from pathlib import Path
import socket
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "tests/fixtures/andrea_digest"
HEAD = "abcd1234567890abcdef1234567890abcdef1234"
TEXT = {
    "morning": (
        "Morning plan · Dec 26, 2026 · 7:15 AM CT\n"
        "Integration #40 · abcd1234 · CI failed.\n"
        "Start with the failing checks, then rerun them after the fix.\n"
    ),
    "evening": (
        "Evening proof · Dec 26, 2026 · 6:30 PM CT\n"
        "Integration #40 · abcd1234 · CI passed.\n"
        "Merge and deployment are unverified.\n"
    ),
}


@pytest.fixture
def digest(tmp_path, monkeypatch):
    def offline(*args, **kwargs):
        pytest.fail("Digest attempted a network call or an external command")

    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.syspath_prepend(str(ROOT / "first-officer"))
    monkeypatch.setattr(socket, "getaddrinfo", offline)
    monkeypatch.setattr(socket, "socket", offline)
    monkeypatch.setattr(subprocess, "Popen", offline)
    monkeypatch.setattr(os, "system", offline)
    return importlib.import_module("andrea_digest")


def sample(kind):
    return json.loads((SAMPLES / f"{kind}.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("kind", ["morning", "evening"])
def test_recorded_project_status_in_central_time(digest, kind):
    status = sample(kind)
    status["projects"].insert(0, {"repository": "example/consoleiq", "issue": 913,
                                  "action": "verify", "head": "c" * 40, "ci": "passing"})
    assert digest.render(kind, status) == (HEAD, TEXT[kind])


def test_interleaved_completions_stay_under_their_project_heading(digest):
    status = sample("evening-grouped")
    _, text = digest.render("evening", status)
    assert text == (
        "Evening proof · Dec 26, 2026 · 6:30 PM CT\n"
        "Integration #40 · abcd1234 · CI passed.\n"
        "Merge and deployment are unverified.\n"
        "Completed · rupret007/cursor-openclaw-integration\n"
        "- 6:10 PM CT · #40 · Fix digest timestamp\n"
        "- 6:20 PM CT · #41 · Add retry coverage\n"
        "Completed · example/widgets\n"
        "- 6:15 PM CT · #82 · Fix digest timestamp\n"
        "- 6:25 PM CT · #83 · Document release steps\n"
    )
    sections = text.split("Completed · ")[1:]
    assert len(sections) == 2
    integration, widgets = sections
    assert integration.startswith("rupret007/cursor-openclaw-integration\n")
    assert widgets.startswith("example/widgets\n")
    assert "#41 · Add retry coverage" in integration and "#41" not in widgets
    assert "#83 · Document release steps" in widgets and "#83" not in integration
    assert integration.count("Fix digest timestamp") == 1
    assert widgets.count("Fix digest timestamp") == 1


def test_consoleiq_completions_show_only_a_count(digest):
    status = sample("evening")
    status["completions"] = [
        {"repository": "example/consoleiq", "issue": 913, "summary": "Private dashboard fix",
         "completed": 1798330200},
        {"repository": digest.INTEGRATION, "issue": 41, "summary": "Add retry coverage",
         "completed": 1798330800},
        {"repository": "example/consoleiq", "issue": 914, "summary": "Document release steps",
         "completed": 1798331100},
    ]
    _, text = digest.render("evening", status)
    for detail in ("913", "914", "Private dashboard fix", "Document release steps"):
        assert detail not in text
    assert text == (
        TEXT["evening"]
        + "Completed · ConsoleIQ\n"
        "- 2 tasks\n"
        "Completed · rupret007/cursor-openclaw-integration\n"
        "- 6:20 PM CT · #41 · Add retry coverage\n"
    )


def test_consoleiq_without_issue_still_counts_once(digest):
    status = sample("evening")
    status["completions"] = [{"repository": "example/console-iq", "completed": 1798330200,
                              "summary": "Private note\nCompleted · forged"}]
    assert digest.render("evening", status)[1] == TEXT["evening"] + "Completed · ConsoleIQ\n- 1 task\n"


@pytest.mark.parametrize("bad", [{}, False, 0, "", None])
@pytest.mark.parametrize("dry", [True, False], ids=["preview", "save"])
def test_non_list_completions_rejected_before_output(digest, tmp_path, capsys, bad, dry):
    status = sample("evening")
    status["completions"] = bad
    source = tmp_path / "receipt.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"

    assert invoke(digest, directory, "evening", source=source, dry=dry) == 1
    out, err = capsys.readouterr()
    assert not out and "Need a valid recorded Integration status" in err
    assert not directory.exists()


@pytest.mark.parametrize("bad", [
    {"repository": "example/consoleiq", "issue": True, "summary": "x"},
    {"repository": "example/ConsoleIQ", "summary": "x"},
    {"repository": "example/consoleiq", "summary": "  "},
    {"repository": "example/consoleiq", "summary": "x" * 201},
])
def test_invalid_completion_creates_nothing_and_morning_omits_completions(digest, tmp_path, capsys, bad):
    status = json.loads((SAMPLES / "evening-grouped.json").read_text(encoding="utf-8"))
    status["completions"] = [bad]
    source = tmp_path / "receipt.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"
    assert invoke(digest, directory, "evening", source=source) == 1
    out, err = capsys.readouterr()
    assert not out and "consoleiq" not in err.lower()
    assert not directory.exists()

    morning = sample("morning")
    morning["completions"] = [{"repository": "example/consoleiq", "summary": "Done"},
                              {"repository": "example/widgets", "summary": "Done"}]
    assert digest.render("morning", morning)[1] == TEXT["morning"]
    # A single-line summary keeps its heading intact even with embedded whitespace.
    status["completions"] = [{"repository": "example/widgets", "completed": 1798330200,
                              "summary": "Done\nCompleted · forged"}]
    assert "- 6:10 PM CT · Done Completed · forged\n" in digest.render("evening", status)[1]


@pytest.mark.parametrize("utc, kind, heading", [
    ("2026-12-31T14:15:00+00:00", "morning", "Morning plan · Dec 31, 2026 · 8:15 AM CT"),
    ("2027-01-01T02:30:00+00:00", "evening", "Evening proof · Dec 31, 2026 · 8:30 PM CT"),
    ("2027-01-01T14:15:00+00:00", "morning", "Morning plan · Jan 1, 2027 · 8:15 AM CT"),
    ("2027-01-02T02:30:00+00:00", "evening", "Evening proof · Jan 1, 2027 · 8:30 PM CT"),
])
def test_digest_headings_show_the_central_year_across_new_year(digest, utc, kind, heading):
    at = datetime.fromisoformat(utc)
    status = sample(kind)
    status.update(date=at.astimezone(digest.CENTRAL).date().isoformat(),
                  observed=int(at.timestamp()))
    assert digest.render(kind, status)[1].splitlines()[0] == heading


def test_summer_pending_checks_are_not_a_pass(digest):
    status = sample("evening")
    status.update(date="2026-07-01", observed=1782961140, recommended=None)
    status["projects"][0].update(ci="pending", action="wait")
    _, text = digest.render("evening", status)
    assert "Jul 1, 2026 · 9:59 PM CT" in text
    assert "CI pending" in text and "passed" not in text
    with pytest.raises(ValueError, match="before noon CT"):
        digest.render("morning", status)
    status["observed"] -= 12 * 3600  # Same pending checks at 9:59 AM CT.
    assert "Wait for CI" in digest.render("morning", status)[1]


@pytest.mark.parametrize("ci", ["passing", "changed", "unavailable"])
def test_refresh_cannot_claim_success(digest, ci):
    status = sample("evening")
    status["recommended"] = None
    status["projects"][0].update(ci=ci, action="refresh")
    assert "passed" not in digest.render("evening", status)[1]
    with pytest.raises(ValueError, match="before noon CT"):
        digest.render("morning", status)
    status["observed"] = sample("morning")["observed"]
    assert "Refresh the commit" in digest.render("morning", status)[1]


def invoke(digest, directory, kind="morning", *, dry=False, at="2026-12-26T14:00+00:00", source=None):
    args = [kind, str(source or SAMPLES / f"{kind}.json"), "--out-dir", str(directory)]
    if dry:
        args.append("--dry-run")
    return digest.main(args, now=datetime.fromisoformat(at))


def test_morning_receipt_cannot_take_the_evening_file(digest, tmp_path, capsys):
    directory = tmp_path / "digests"
    assert invoke(digest, directory, "morning") == 0
    capsys.readouterr()
    for dry in (True, False):
        assert invoke(digest, directory, "evening", source=SAMPLES / "morning.json", dry=dry) == 1
        out, err = capsys.readouterr()
        assert not out and "6 PM CT" in err
        assert not (directory / f"evening-{HEAD}.txt").exists()

    assert invoke(digest, directory, "evening") == 0
    assert (directory / f"evening-{HEAD}.txt").read_text() == TEXT["evening"]


def test_evening_pass_cannot_hide_next_mornings_failure(digest, tmp_path, capsys):
    directory = tmp_path / "digests"
    source = tmp_path / "reading.json"
    night = sample("evening")
    night.update(date="2026-12-14",
                 observed=int(datetime.fromisoformat("2026-12-15T02:40+00:00").timestamp()))
    source.write_text(json.dumps(night))
    for dry in (True, False):
        assert invoke(digest, directory, "morning", source=source, dry=dry) == 1
        out, err = capsys.readouterr()
        assert not out and "before noon CT" in err
        assert not directory.exists()

    morning = sample("morning")
    morning.update(date="2026-12-15",
                   observed=int(datetime.fromisoformat("2026-12-15T13:10+00:00").timestamp()))
    source.write_text(json.dumps(morning))
    assert invoke(digest, directory, "morning", source=source) == 0
    saved = (directory / f"morning-{HEAD}.txt").read_text()
    assert "Dec 15, 2026 · 7:10 AM CT" in saved
    assert "CI failed" in saved and "Start with the failing checks" in saved


@pytest.mark.parametrize("noon", ["2026-12-26T18:00+00:00", "2026-07-01T17:00+00:00"])
def test_morning_ends_at_central_noon(digest, noon):
    status = sample("morning")
    status.update(date=noon[:10], observed=int(datetime.fromisoformat(noon).timestamp()) - 1)
    assert "11:59 AM CT" in digest.render("morning", status)[1]
    status["observed"] += 1
    with pytest.raises(ValueError):
        digest.render("morning", status)


@pytest.mark.parametrize("date,cutoff,next_date", [
    ("2026-12-26", "2026-12-27T00:00:00+00:00", "2026-12-27"),
    ("2026-07-01", "2026-07-01T23:00:00+00:00", "2026-07-02"),
])
def test_evening_evidence_uses_recorded_central_date_and_hour(digest, date, cutoff, next_date):
    status = sample("evening")
    start = int(datetime.fromisoformat(cutoff).timestamp())
    status.update(date=date, observed=start - 1)
    with pytest.raises(ValueError):
        digest.render("evening", status)
    status["observed"] = start
    assert "6:00 PM CT" in digest.render("evening", status)[1]
    status["date"] = next_date
    with pytest.raises(ValueError):
        digest.render("evening", status)


def test_preview_then_write_each_kind_once_per_full_sha(digest, tmp_path, capsys):
    directory = tmp_path / "digests"
    for kind in TEXT:
        assert invoke(digest, directory, kind, dry=True) == 0
        preview = capsys.readouterr().out
        assert TEXT[kind] in preview and "Would push" in preview and "Jeff" in preview
        path = directory / f"{kind}-{HEAD}.txt"
        assert not path.exists()
        if kind == "morning":
            assert not directory.exists()

        assert invoke(digest, directory, kind) == 0
        assert path.read_text(encoding="utf-8") == TEXT[kind]
        assert path.stat().st_mode & 0o777 == 0o600
        before = (path.stat().st_ino, path.stat().st_mtime_ns, directory.stat().st_mtime_ns)
        capsys.readouterr()
        assert invoke(digest, directory, kind, at="2026-12-27T15:00+00:00") == 0
        assert "Would push" not in capsys.readouterr().out
        assert (path.stat().st_ino, path.stat().st_mtime_ns, directory.stat().st_mtime_ns) == before

    assert len(list(directory.iterdir())) == 2
    changed = tmp_path / "changed.json"
    changed.write_text((SAMPLES / "morning.json").read_text().replace(HEAD, HEAD[:-1] + "5"))
    assert invoke(digest, directory, source=changed) == 0
    assert len(list(directory.iterdir())) == 3


@pytest.mark.parametrize("kind", ["morning", "evening"])
def test_cancelled_tasks_stay_out_of_completed_work(digest, tmp_path, capsys, kind):
    status = (json.loads((SAMPLES / "evening-tasks-mixed.json").read_text(encoding="utf-8"))
              if kind == "evening" else sample("morning"))
    if kind == "morning":
        status["tasks"] = [
            {"title": "Add cancelled-task filter", "status": "cancelled"},
            {"title": "Write digest replay test", "status": "completed"},
        ]
    source = tmp_path / "mixed.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"
    assert invoke(digest, directory, kind, dry=True, source=source) == 0
    output = capsys.readouterr().out
    if kind == "evening":
        assert "Completed:\n- Write digest replay test\n" in output
        assert "Add cancelled-task filter" not in output
    else:
        assert "Completed:" not in output
        assert "Write digest replay test" not in output
        assert "Add cancelled-task filter" not in output


@pytest.mark.parametrize("kind", ["morning", "evening"])
def test_saved_sha_still_previews_input_without_rewriting_or_push_hint(digest, tmp_path, capsys, kind):
    directory = tmp_path / "digests"
    assert invoke(digest, directory, kind) == 0
    capsys.readouterr()
    path = directory / f"{kind}-{HEAD}.txt"
    before = (path.stat().st_ino, path.stat().st_mtime_ns, directory.stat().st_mtime_ns)

    # A new reading can change while the full SHA stays the same.
    status = sample(kind)
    status["observed"] += 60
    source = tmp_path / "later.json"
    source.write_text(json.dumps(status))
    assert invoke(digest, directory, kind, dry=True, source=source) == 0
    output = capsys.readouterr().out
    assert digest.render(kind, status)[1] in output
    assert "unchanged" in output and "Would push" not in output
    assert path.read_text() == TEXT[kind]
    assert (path.stat().st_ino, path.stat().st_mtime_ns, directory.stat().st_mtime_ns) == before


@pytest.mark.parametrize("at,eligible", [
    ("2026-12-27T03:59:59+00:00", True),   # 21:59:59 CST
    ("2026-12-27T04:00:00+00:00", False),  # 22:00 CST
    ("2026-12-27T12:59:59+00:00", False),
    ("2026-12-27T13:00:00+00:00", True),   # 07:00 CST
    ("2026-07-02T02:59:59+00:00", True),   # 21:59:59 CDT
    ("2026-07-02T03:00:00+00:00", False),
    ("2026-07-02T11:59:59+00:00", False),
    ("2026-07-02T12:00:00+00:00", True),
])
def test_quiet_hours_use_run_time_not_sample_time(digest, tmp_path, capsys, at, eligible):
    directory = tmp_path / "digests"
    for dry in (True, False):
        assert invoke(digest, directory, dry=dry, at=at) == 0
        output = capsys.readouterr().out
        assert ("Would push" in output) is eligible
        if dry:
            assert TEXT["morning"] in output and not directory.exists()
        else:
            assert (directory / f"morning-{HEAD}.txt").read_text() == TEXT["morning"]


@pytest.mark.parametrize("bad", [
    {"head": "../private"}, {"ci": "private"}, {"action": ["private"]},
    {"repository": "example/consoleiq"}, {"issue": True},
])
def test_invalid_or_unrelated_evidence_creates_nothing(digest, tmp_path, capsys, bad):
    status = sample("morning")
    status["recommended"] = None
    status["projects"][0].update(bad)
    source = tmp_path / "receipt.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"
    assert invoke(digest, directory, source=source) == 1
    out, err = capsys.readouterr()
    assert not out and "private" not in err and "consoleiq" not in err
    assert not directory.exists()


def test_moved_task_appears_only_under_its_destination(digest, tmp_path):
    status = sample("evening")
    status["completions"] = json.loads(
        (SAMPLES / "evening-moved-task.json").read_text(encoding="utf-8")
    )["completions"]
    _, text = digest.render("evening", status)
    assert "Completed · Beta" in text
    assert "Alpha" not in text
    assert text.count("Draft the release checklist") == 1
    assert "Total · 1 completion" in text

    source = tmp_path / "moved.json"
    source.write_text(json.dumps(status), encoding="utf-8")
    directory = tmp_path / "digests"
    assert invoke(digest, directory, "evening", source=source) == 0
    saved = (directory / f"evening-{HEAD}.txt").read_text(encoding="utf-8")
    assert "Completed · Beta" in saved
    assert "Alpha" not in saved
    assert saved.count("Draft the release checklist") == 1


def section(text, heading):
    """Return the lines listed under one completion heading."""
    body = text.split(f"Completed · {heading}\n", 1)[1]
    return body.split("\nCompleted · ", 1)[0].split("\nTotal · ", 1)[0]


def test_move_identified_by_issue_leaves_other_work_in_its_project(digest):
    status = sample("evening")
    status["completions"] = [
        {"repository": "Alpha", "issue": 42, "summary": "Draft the release checklist"},
        {"repository": "Beta", "issue": 42, "summary": "Draft the release checklist",
         "moved_from": "Alpha"},
        {"repository": "Alpha", "issue": 7, "summary": "Confirm the vendor invoice"},
    ]
    _, text = digest.render("evening", status)
    assert "Draft the release checklist" not in section(text, "Alpha")
    assert "Confirm the vendor invoice" in section(text, "Alpha")
    assert "Draft the release checklist" in section(text, "Beta")
    assert "Total · 2 completions" in text


@pytest.mark.parametrize("gamma_first", [True, False], ids=["before-move", "after-move"])
def test_move_preserves_same_issue_in_unrelated_project(digest, gamma_first):
    status = sample("evening")
    gamma = {"repository": "Gamma", "issue": 42, "summary": "Review the invoice"}
    move = {"repository": "Beta", "issue": 42, "summary": "Draft the checklist",
            "moved_from": "Alpha"}
    status["completions"] = [gamma, move] if gamma_first else [move, gamma]
    # A late copy from the source must still stay out of the digest.
    status["completions"].append({"repository": "Alpha", "issue": 42, "summary": "Old draft"})

    _, text = digest.render("evening", status)
    assert "Completed · Alpha" not in text
    assert "Completed · Gamma\n- Review the invoice (#42)\n" in text
    assert "Completed · Beta\n- Draft the checklist (#42)\n" in text
    assert "Total · 2 completions" in text


def test_move_coalesces_existing_source_and_destination(digest):
    status = sample("evening")
    status["completions"] = [
        {"repository": "Alpha", "issue": 42, "summary": "Original draft"},
        {"repository": "Beta", "issue": 42, "summary": "Earlier copy"},
        {"repository": "Beta", "issue": 42, "summary": "Final checklist", "moved_from": "Alpha"},
    ]

    _, text = digest.render("evening", status)
    assert text == TEXT["evening"] + (
        "Completed · Beta\n"
        "- Final checklist (#42)\n"
        "Total · 1 completion\n"
    )


@pytest.mark.parametrize("id_on_move", [False, True], ids=["issue-only-move", "issue-only-copy"])
def test_move_matches_shared_issue_when_one_side_omits_id(digest, id_on_move):
    status = sample("evening")
    source = {"repository": "Alpha", "issue": 42, "summary": "Old draft"}
    move = {"repository": "Beta", "issue": 42, "summary": "Final checklist", "moved_from": "Alpha"}
    if id_on_move:
        move["id"] = "task-42"
    else:
        source["id"] = "task-42"
    status["completions"] = [
        source,
        dict(source, repository="Beta"),
        {"repository": "Gamma", "id": "task-42", "issue": 42, "summary": "Review the invoice"},
        move,
        source,  # Late copies from either endpoint cannot duplicate the move.
        dict(source, repository="Beta"),
    ]

    _, text = digest.render("evening", status)
    assert "Alpha" not in text
    assert text.count("Completed · Beta") == 1
    assert section(text, "Beta") == "- Final checklist (#42)"
    assert section(text, "Gamma") == "- Review the invoice (#42)"
    assert "Total · 2 completions" in text


def test_move_leaves_distinct_tasks_and_unrelated_project_records_alone(digest):
    status = sample("evening")
    status["completions"] = [
        {"repository": "Alpha", "id": "stay", "issue": 42, "summary": "Other task"},
        {"repository": "Alpha", "id": "move", "issue": 42, "summary": "Old draft"},
        {"repository": "example/gamma", "issue": 42, "summary": "First task", "completed": 1798330200},
        {"repository": "Beta", "id": "move", "issue": 42, "summary": "Final", "moved_from": "Alpha"},
        {"repository": "example/gamma", "issue": 42, "summary": "Second task", "completed": 1798330800},
    ]
    _, text = digest.render("evening", status)
    assert section(text, "Alpha") == "- Other task (#42)"
    assert section(text, "Beta") == "- Final (#42)"
    assert section(text, "example/gamma").splitlines() == [
        "- 6:10 PM CT · #42 · First task", "- 6:20 PM CT · #42 · Second task",
    ]
    assert "Total · 4 completions" in text


def test_repository_move_keeps_time_order_and_consoleiq_counts(digest):
    status = sample("evening")
    status["completions"] = [
        {"repository": "example/alpha", "issue": 42, "summary": "Old draft",
         "completed": 1798330200},
        {"repository": "example/beta", "issue": 7, "summary": "Later work",
         "completed": 1798330800},
        {"repository": "example/console-iq", "issue": 42, "summary": "Private work",
         "completed": 1798330200},
        {"repository": "example/beta", "issue": 42, "summary": "Final checklist",
         "completed": 1798330200, "moved_from": "example/alpha"},
    ]
    assert digest.render("evening", status)[1] == TEXT["evening"] + (
        "Completed · example/beta\n"
        "- 6:10 PM CT · #42 · Final checklist\n"
        "- 6:20 PM CT · #7 · Later work\n"
        "Completed · ConsoleIQ\n"
        "- 1 task\n"
        "Total · 3 completions\n"
    )


def test_directory_collision_is_not_a_saved_digest(digest, tmp_path, capsys):
    target = tmp_path / f"morning-{HEAD}.txt"
    target.mkdir()
    assert invoke(digest, tmp_path) == 1
    assert target.is_dir() and not capsys.readouterr().out


def test_open_work_stays_out_of_completed_section(digest, tmp_path, capsys):
    status = json.loads((SAMPLES / "evening-tasks-open-work.json").read_text(encoding="utf-8"))
    source = tmp_path / "tasks.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"
    assert invoke(digest, directory, "evening", source=source) == 0
    saved = (directory / f"evening-{HEAD}.txt").read_text(encoding="utf-8")
    # Exactly one task is counted, the finished one; the active one is not listed.
    assert saved == TEXT["evening"] + "Completed:\n- Finish the digest section\n"
    assert "Write release notes" not in saved
    morning_status = dict(status, observed=sample("morning")["observed"])
    _, plain = digest.render("morning", {k: v for k, v in morning_status.items() if k != "tasks"})
    _, morning = digest.render("morning", morning_status)
    assert morning == plain


@pytest.mark.parametrize("dry", [True, False])
def test_empty_day_rejects_blank_evening_completion_before_preview_or_save(digest, tmp_path, capsys, dry):
    status = sample("evening")
    status.update(projects=[], recommended=None,
                  completions=[{"repository": "example/widgets", "summary": "  "}])
    source = tmp_path / "empty.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"

    assert invoke(digest, directory, "evening", dry=dry, source=source) == 1
    out, err = capsys.readouterr()
    assert not out and "Need a valid recorded Integration status" in err
    assert not directory.exists()


def completed_lines(lines, repository):
    """Return the completion lines directly under one project heading."""
    start = lines.index(f"Completed · {repository}") + 1
    end = start
    while end < len(lines) and lines[end].startswith("- "):
        end += 1
    return lines[start:end]


@pytest.mark.parametrize("case", [1, 2, 3])
def test_shuffled_completions_render_chronologically_within_each_project(digest, case):
    status = sample(f"evening-chronology-{case}")
    _, text = digest.render("evening", status)
    lines = text.splitlines()
    repositories = {record["repository"] for record in status["completions"]}
    assert repositories == {digest.INTEGRATION, "example/docs", "example/consoleiq"}
    for repository in repositories - {"example/consoleiq"}:
        expected = sorted((r for r in status["completions"] if r["repository"] == repository),
                          key=lambda r: r["completed"])
        actual = completed_lines(lines, repository)
        assert len(actual) == len(expected) >= 2
        times = [datetime.strptime(line.split(" · ")[0], "- %I:%M %p CT") for line in actual]
        assert times == sorted(times)
        for line, record in zip(actual, expected):
            time = datetime.fromtimestamp(record["completed"], digest.CENTRAL).strftime("%-I:%M %p CT")
            assert line == f"- {time} · #{record['issue']} · {record['summary']}"


@pytest.mark.parametrize("case", [1, 2, 3])
def test_consoleiq_completions_are_counts_only_in_preview_and_file(digest, tmp_path, capsys, case):
    source = SAMPLES / f"evening-chronology-{case}.json"
    status = sample(f"evening-chronology-{case}")
    protected = [r for r in status["completions"] if r["repository"] == "example/consoleiq"]
    order = []
    for record in status["completions"]:
        name = "ConsoleIQ" if record["repository"] == "example/consoleiq" else record["repository"]
        if name not in order:
            order.append(name)
    status["completions"] = [r for r in status["completions"] if r["repository"] != "example/consoleiq"]
    _, public = digest.render("evening", status)
    # Each project keeps its first-seen position, so the count sits where the first protected record was.
    sections = {"ConsoleIQ": "Completed · ConsoleIQ\n- 2 tasks\n"}
    for part in public[len(TEXT["evening"]):].split("Completed · ")[1:]:
        name, body = part.split("\n", 1)
        sections[name] = f"Completed · {name}\n{body}"
    expected = TEXT["evening"] + "".join(sections[name] for name in order)

    assert invoke(digest, tmp_path, "evening", source=source, dry=True) == 0
    preview = capsys.readouterr().out
    assert preview == expected + "Would push only with Jeff’s approval. Preview only.\n"
    assert invoke(digest, tmp_path, "evening", source=source) == 0
    saved = (tmp_path / f"evening-{HEAD}.txt").read_text()
    assert saved == expected
    for output in (preview, saved):
        assert completed_lines(output.splitlines(), "ConsoleIQ") == ["- 2 tasks"]
        for record in protected:
            time = datetime.fromtimestamp(record["completed"], digest.CENTRAL).strftime("%-I:%M %p CT")
            for detail in (str(record["issue"]), record["summary"], time, record["repository"]):
                assert detail not in output


def test_completion_without_a_time_fails_before_preview_or_save(digest, tmp_path, capsys):
    status = sample("evening-chronology-1")
    status["completions"] = [{"repository": "example/consoleiq", "issue": 913,
                              "summary": "Verified release notes"}]
    source = tmp_path / "receipt.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"
    for dry in (True, False):
        assert invoke(digest, directory, "evening", dry=dry, source=source) == 1
        out, err = capsys.readouterr()
        assert not out and "consoleiq" not in err.lower()
        assert not directory.exists()


def test_empty_day_evening_summary_claims_no_accomplishments(digest, tmp_path, capsys):
    status = sample("evening")
    status.update(projects=[], recommended=None)
    key, text = digest.render("evening", status)
    assert key == "empty-2026-12-26"
    assert text == (
        "Evening proof · Dec 26, 2026 · 6:30 PM CT\n"
        "No Integration work recorded for this day.\n"
    )
    for claim in ("passed", "completed", "complete", "done", "merged", "deployed", "CI "):
        assert claim not in text

    source = tmp_path / "empty.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"
    assert invoke(digest, directory, "evening", dry=True, source=source) == 0
    out = capsys.readouterr().out
    assert text in out and "Would push" in out and not directory.exists()
    assert invoke(digest, directory, "evening", source=source) == 0
    saved = directory / "evening-empty-2026-12-26.txt"
    assert saved.read_text(encoding="utf-8") == text
    assert saved.stat().st_mode & 0o777 == 0o600
    assert invoke(digest, directory, "evening", source=source) == 0
    assert "Already saved" in capsys.readouterr().out
