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


def test_exact_midnight_completion_belongs_only_to_the_new_day(digest):
    status = json.loads((SAMPLES / "evening-midnight-exact.json").read_text(encoding="utf-8"))
    new_day = digest.render("evening", status)[1]
    status.update(date="2026-12-26", observed=1798331400)
    old_day = digest.render("evening", status)[1]
    line = "- 12:00 AM CT · #41 · Ship midnight rollover check\n"
    assert new_day.count(line) == 1
    assert "Completed · rupret007/cursor-openclaw-integration\n" in new_day
    assert line not in old_day and "Completed ·" not in old_day


def test_midnight_completions_without_projects_are_saved_only_on_the_new_day(digest, tmp_path):
    new_day = sample("evening-midnight-exact")
    completions = new_day["completions"]
    midnight = completions[0]["completed"]
    assert datetime.fromtimestamp(midnight, digest.CENTRAL).isoformat() == "2026-12-27T00:00:00-06:00"
    completions.append({"repository": "example/consoleiq", "summary": "Private rollover",
                        "completed": midnight})

    source = tmp_path / "status.json"
    for status in (sample("evening"), new_day):
        status.update(projects=[], recommended=None, completions=completions)
        source.write_text(json.dumps(status))
        assert invoke(digest, tmp_path, "evening", source=source) == 0

    assert (tmp_path / "evening-empty-2026-12-26.txt").read_text() == (
        "Evening proof · Dec 26, 2026 · 6:30 PM CT\n"
        "No Integration work recorded for this day.\n"
    )
    assert (tmp_path / "evening-empty-2026-12-27.txt").read_text() == (
        "Evening proof · Dec 27, 2026 · 6:30 PM CT\n"
        "Completed · rupret007/cursor-openclaw-integration\n"
        "- 12:00 AM CT · #41 · Ship midnight rollover check\n"
        "Completed · ConsoleIQ\n- 1 task\n"
    )


def test_consoleiq_completions_show_only_the_central_day_count(digest):
    status = sample("evening-midnight-exact")
    public = digest.render("evening", status)[1]
    midnight = status["completions"][0]["completed"]
    status["completions"].extend([
        {"repository": "example/consoleiq", "issue": 913, "summary": "Private rollover",
         "completed": midnight},
        {"repository": "other/console-iq", "issue": 914, "summary": "Private follow-up",
         "completed": midnight + 3600},
        {"repository": digest.INTEGRATION, "summary": "Console IQ private update",
         "completed": midnight + 7200},
        {"repository": "example/consoleiq", "summary": "Private previous day",
         "completed": midnight - 1},
    ])
    assert digest.render("evening", status)[1] == public + "Completed · ConsoleIQ\n- 3 tasks\n"

    previous = sample("evening")
    previous["completions"] = status["completions"]
    assert digest.render("evening", previous)[1] == TEXT["evening"] + "Completed · ConsoleIQ\n- 1 task\n"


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
        assert output == (
            TEXT["evening"] + "1 completion:\n- Write digest replay test\n"
            "Would push only with Jeff’s approval. Preview only.\n"
        )
        assert "Add cancelled-task filter" not in output
    else:
        assert "Completed:" not in output
        assert "completion" not in output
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


def test_completed_task_with_blank_title_gets_readable_fallback(digest):
    status = sample("evening-untitled")
    _, text = digest.render("evening", status)
    lines = text.splitlines()
    assert "1 completion:" in lines
    start = lines.index("1 completion:") + 1
    entries = [line for line in lines[start:] if line.startswith("- ")]
    assert entries == ["- Untitled task"]
    assert text == TEXT["evening"] + "1 completion:\n- Untitled task\n"


@pytest.mark.parametrize("title", ["", "   ", "\n\t", None])
def test_whitespace_or_missing_title_also_gets_fallback(digest, title):
    status = sample("evening-untitled")
    status["tasks"][0]["title"] = title
    assert digest.render("evening", status)[1] == TEXT["evening"] + "1 completion:\n- Untitled task\n"
    morning = sample("morning")
    morning["tasks"] = status["tasks"]
    assert digest.render("morning", morning)[1] == TEXT["morning"]


def test_blank_title_among_named_tasks_gets_one_labeled_entry(digest):
    status = sample("evening")
    status["tasks"] = [
        {"repository": status["projects"][0]["repository"], "title": "", "status": "completed"},
        {"repository": status["projects"][0]["repository"], "title": "Replay digest", "status": "finished"},
        {"title": "Add cancelled-task filter", "status": "cancelled"},
    ]
    assert digest.render("evening", status)[1] == (
        TEXT["evening"] + "2 completions:\n- Untitled task\n- Replay digest\n")


def test_tasks_from_other_repositories_stay_out_of_completed_work(digest, tmp_path, capsys):
    status = sample("evening-untitled")
    status["tasks"][:0] = [
        {"repository": "example/consoleiq", "title": "Private dashboard fix", "status": "completed"},
        {"repository": "example/console-iq", "title": "Private note", "status": "finished"},
        {"repository": "example/widgets", "title": "Other project", "status": "completed"},
        {"repository": None, "title": "Unknown repository", "status": "completed"},
    ]
    source = tmp_path / "mixed.json"
    source.write_text(json.dumps(status))
    assert invoke(digest, tmp_path / "digests", "evening", dry=True, source=source) == 0
    out, err = capsys.readouterr()
    assert not err
    assert out == (TEXT["evening"] + "1 completion:\n- Untitled task\n"
                   "Would push only with Jeff’s approval. Preview only.\n")


def test_open_work_stays_out_of_completed_section(digest, tmp_path, capsys):
    status = json.loads((SAMPLES / "evening-tasks-open-work.json").read_text(encoding="utf-8"))
    source = tmp_path / "tasks.json"
    source.write_text(json.dumps(status))
    directory = tmp_path / "digests"
    assert invoke(digest, directory, "evening", source=source) == 0
    saved = (directory / f"evening-{HEAD}.txt").read_text(encoding="utf-8")
    # Exactly one task is counted, the finished one; the active one is not listed.
    assert saved == TEXT["evening"] + "1 completion:\n- Finish the digest section\n"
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


def test_evening_completion_count_matches_finished_tasks(digest):
    status = json.loads((SAMPLES / "evening-tasks.json").read_text(encoding="utf-8"))
    _, text = digest.render("evening", status)
    listed = [line[2:] for line in text.splitlines() if line.startswith("- ")]
    assert listed == [
        "Fix the failing Integration check",
        "Update the operator card",
        "Add the completion count test",
    ]
    assert "3 completions:" in text
    assert len(listed) == 3
    assert "Review the evening digest wording" not in text
    assert "Ask Jeff about the rollout" not in text


def test_empty_day_still_counts_finished_tasks(digest):
    status = json.loads((SAMPLES / "evening-tasks.json").read_text(encoding="utf-8"))
    status.update(projects=[], recommended=None)
    key, text = digest.render("evening", status)
    assert key == "empty-2026-12-26"
    assert "No Integration work recorded" not in text
    assert text.splitlines()[:2] == [
        "Evening proof · Dec 26, 2026 · 6:30 PM CT",
        "3 completions:",
    ]
    listed = [line[2:] for line in text.splitlines() if line.startswith("- ")]
    assert listed == [
        "Fix the failing Integration check",
        "Update the operator card",
        "Add the completion count test",
    ]
    assert "3 completions:" in text
    assert "Review the evening digest wording" not in text
    assert "Ask Jeff about the rollout" not in text


@pytest.mark.parametrize("task", [
    {"repository": "rupret007/cursor-openclaw-integration", "title": "Pending", "status": "pending"},
    {"repository": "rupret007/cursor-openclaw-integration", "title": "Cancelled", "status": "cancelled"},
    {"repository": "rupret007/cursor-openclaw-integration", "title": "Open", "status": "active"},
    {"repository": "example/consoleiq", "title": "Private work", "status": "finished"},
    {"title": "Unknown source", "status": "finished"},
])
def test_empty_day_without_qualifying_tasks_still_reports_no_work(digest, task):
    status = sample("evening")
    status.update(projects=[], recommended=None, tasks=[task])
    assert digest.render("evening", status) == (
        "empty-2026-12-26",
        "Evening proof · Dec 26, 2026 · 6:30 PM CT\n"
        "No Integration work recorded for this day.\n",
    )


@pytest.mark.parametrize("empty_day", [False, True])
@pytest.mark.parametrize("task_status", ["finished", "completed"])
def test_evening_never_infers_task_source_from_project_status(digest, empty_day, task_status):
    status = sample("evening")
    if empty_day:
        status.update(projects=[], recommended=None)
    baseline = digest.render("evening", status)
    status["tasks"] = [{"title": "ConsoleIQ private work", "status": task_status}]
    assert digest.render("evening", status) == baseline


def test_evening_lists_and_counts_only_integration_tasks(digest):
    status = sample("evening")
    status["tasks"] = [
        {"repository": "example/consoleiq", "title": "Private work", "status": "finished"},
        {"repository": "other/cursor-openclaw-integration", "title": "Fork", "status": "finished"},
        {"repository": status["projects"][0]["repository"], "title": "Fix CI", "status": "finished"},
        {"title": "Unknown source", "status": "finished"},
    ]
    assert digest.render("evening", status) == (HEAD, TEXT["evening"] + "1 completion:\n- Fix CI\n")


@pytest.mark.parametrize("fixture", ["offset-utc", "offset-central"])
def test_equivalent_utc_and_central_offsets_share_dec_29(digest, fixture):
    status = json.loads((SAMPLES / f"{fixture}.json").read_text(encoding="utf-8"))
    text = digest.render("evening", status)[1]
    assert text == (
        "Evening proof · Dec 29, 2026 · 6:30 PM CT\n"
        "Integration #40 · abcd1234 · CI passed.\n"
        "Merge and deployment are unverified.\n"
        "Completed · rupret007/cursor-openclaw-integration\n"
        "- 11:30 PM CT · #41 · Equivalent offset completion\n"
    )
    assert "2026-12-30" not in text
    # The same instant as an epoch keeps the same Central day and the same line.
    epoch = int(datetime.fromisoformat(status["completions"][0]["completed"]).timestamp())
    status["completions"][0]["completed"] = epoch
    assert digest.render("evening", status)[1] == text
    # Read a day later, the completion is not claimed for December 30 either.
    status.update(date="2026-12-30", observed=1798677000)
    assert digest.render("evening", status)[1] == (
        "Evening proof · Dec 30, 2026 · 6:30 PM CT\n"
        "Integration #40 · abcd1234 · CI passed.\n"
        "Merge and deployment are unverified.\n"
    )


def test_consoleiq_completions_are_counts_only(digest):
    status = sample("evening")
    status["completions"] = [
        {"repository": "example/consoleiq", "issue": 913, "summary": "Private work",
         "completed": "2026-12-27T00:15Z"},
        {"repository": "example/public", "issue": 41, "summary": "Visible work",
         "completed": "2026-12-26T18:20-06:00"},
        {"repository": "other/console-iq", "issue": 914, "summary": "Another private task",
         "completed": "2026-12-26T18:25-06:00"},
        {"repository": "example/consoleiq", "issue": 916, "summary": "Next day",
         "completed": "2026-12-27T06:00Z"},
    ]
    text = digest.render("evening", status)[1]
    assert text == TEXT["evening"] + (
        "Completed · ConsoleIQ\n"
        "- 2 tasks\n"
        "Completed · example/public\n"
        "- 6:20 PM CT · #41 · Visible work\n"
    )
    for detail in ("913", "914", "916", "Private work", "Another private task", "Next day",
                   "example/consoleiq", "other/console-iq"):
        assert detail not in text


def test_empty_snapshot_keeps_count_and_dated_sections_together(digest):
    status = sample("evening-tasks")
    status.update(projects=[], recommended=None)
    status["completions"] = [{"repository": "example/widgets", "summary": "Update docs",
                              "completed": status["observed"]}]
    _, text = digest.render("evening", status)
    assert "3 completions:" in text
    assert "Completed · example/widgets" in text
    assert text.count("Update docs") == 1
    assert "No Integration work" not in text
