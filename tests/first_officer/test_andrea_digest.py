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


def test_evening_completions_stay_on_their_central_calendar_day(digest):
    receipt = json.loads((SAMPLES / "evening-midnight.json").read_text())
    day_one = digest.render("evening", receipt)[1]
    assert "- 11:59 PM CT · #40 · Finished before midnight" in day_one
    assert "Finished after midnight" not in day_one

    next_day = dict(receipt, date="2026-12-27", observed=receipt["observed"] + 86400)
    day_two = digest.render("evening", next_day)[1]
    assert "- 12:01 AM CT · #40 · Finished after midnight" in day_two
    assert "Finished before midnight" not in day_two


def test_timestamped_tasks_use_the_same_central_day_before_counting(digest):
    receipt = sample("evening-midnight")
    before, after = receipt.pop("completions")
    receipt["tasks"] = [
        {"title": row["summary"], "status": "completed", "completed": row["completed"]}
        for row in (before, after)
    ]
    receipt["tasks"].append({"title": "ConsoleIQ private task", "status": "completed",
                             "completed": after["completed"]})

    assert digest.render("evening", receipt)[1] == (
        TEXT["evening"] + "Completed:\n- Finished before midnight\n")
    receipt.update(date="2026-12-27", observed=receipt["observed"] + 86400)
    assert digest.render("evening", receipt)[1] == (
        TEXT["evening"].replace("Dec 26", "Dec 27")
        + "Completed:\n- Finished after midnight\nConsoleIQ · 1 completed\n")


def test_consoleiq_completions_show_only_the_central_day_count(digest):
    receipt = sample("evening-midnight")
    ordinary = digest.render("evening", receipt)[1]
    before, after = receipt["completions"]
    receipt["completions"].extend([
        dict(before, repository="example/consoleiq", issue=913, summary="Restricted detail"),
        dict(before, repository="example/console-iq", issue=914, summary="Another detail"),
        dict(before, issue=915, summary="Console IQ follow-up"),
        dict(after, repository="example/consoleiq", issue=916, summary="Next day detail"),
    ])

    assert digest.render("evening", receipt)[1] == ordinary + "ConsoleIQ · 3 completed\n"


def test_mixed_case_consoleiq_repository_counts_only_on_its_own_day(digest):
    receipt = sample("evening-midnight")
    _, after = receipt["completions"]
    receipt["completions"] = [
        dict(after, repository="example/ConsoleIQ", issue=918, summary="Never print this"),
    ]
    assert digest.render("evening", receipt)[1] == TEXT["evening"]
    receipt.update(date="2026-12-27", observed=receipt["observed"] + 86400)
    assert digest.render("evening", receipt)[1] == (
        TEXT["evening"].replace("Dec 26", "Dec 27") + "ConsoleIQ · 1 completed\n")


def test_consoleiq_details_never_reach_preview_or_saved_digest(digest, tmp_path, capsys):
    receipt = sample("evening-midnight")
    before, after = receipt["completions"]
    receipt["completions"] = [
        dict(before, repository="example/consoleiq", issue=913, summary="Restricted detail"),
        dict(after, repository="example/consoleiq", issue=914, summary="Next day detail"),
    ]
    receipt["tasks"] = [
        {"status": "completed", "title": "Write replay test"},
        {"status": "completed", "title": "Console IQ #915 follow-up"},
        {"status": "completed", "repository": "example/consoleiq", "title": "#916 private task"},
        {"status": "cancelled", "title": "ConsoleIQ #917 cancelled"},
    ]
    source = tmp_path / "mixed.json"
    source.write_text(json.dumps(receipt))
    directory = tmp_path / "digests"
    expected = TEXT["evening"] + "Completed:\n- Write replay test\nConsoleIQ · 3 completed\n"

    assert invoke(digest, directory, "evening", source=source, dry=True) == 0
    out, err = capsys.readouterr()
    assert not err
    assert out == expected + "Would push only with Jeff’s approval. Preview only.\n"
    assert invoke(digest, directory, "evening", source=source) == 0
    assert (directory / f"evening-{HEAD}.txt").read_text() == expected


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


def test_directory_collision_is_not_a_saved_digest(digest, tmp_path, capsys):
    target = tmp_path / f"morning-{HEAD}.txt"
    target.mkdir()
    assert invoke(digest, tmp_path) == 1
    assert target.is_dir() and not capsys.readouterr().out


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
