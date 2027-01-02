"""Replay a synthetic morning plan and evening record with the network blocked."""

import importlib
import json
import os
from pathlib import Path
import socket
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "tests/fixtures/andrea_digest"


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


def sample(name):
    return json.loads((SAMPLES / f"{name}.json").read_text(encoding="utf-8"))


def test_one_completion_is_the_only_accomplishment(digest):
    plan = sample("tasks-morning")
    evening = sample("tasks-evening")
    assert len(plan["tasks"]) == 3 and len(evening["completed"]) == 1

    summary = digest.planned_versus_done(plan, evening)
    assert summary["planned"] == 3
    assert summary["done"] == [("Fix the failing Integration check", "commit abcd1234")]
    assert summary["open"] == ["Review the evening digest wording", "Update the operator card"]
    assert summary["not_counted"] == 0
    assert summary["text"] == (
        "Planned vs done · Dec 26, 2026\n"
        "Planned this morning: 3\n"
        "Done this evening: 1\n"
        "Still open from this morning (2):\n"
        "- Review the evening digest wording\n"
        "- Update the operator card\n"
        "Done this evening (1):\n"
        "- Fix the failing Integration check · commit abcd1234\n"
    )
    # The evening record never rewrites what the morning plan says.
    assert plan == sample("tasks-morning")


@pytest.mark.parametrize("record", [
    {"id": "ci-fix"},                                      # no evidence
    {"id": "ci-fix", "evidence": "   "},                   # blank evidence
    {"id": "ci-fix", "evidence": "\u200b"},                # zero-width space
    {"id": "not-planned", "evidence": "commit abcd1234"},  # not in the morning plan
])
def test_unverified_or_unplanned_records_are_not_accomplishments(digest, record):
    evening = sample("tasks-evening")
    evening["completed"] = [record]
    summary = digest.planned_versus_done(sample("tasks-morning"), evening)
    assert summary["done"] == []
    assert len(summary["open"]) == 3
    assert summary["not_counted"] == 1
    assert "Done this evening: none." in summary["text"]
    assert "Evening records not counted: 1." in summary["text"]
    assert "commit abcd1234" not in summary["text"]


def test_only_finished_work_for_this_day_counts(digest):
    evening = sample("tasks-evening")
    evening["completed"].extend([
        {"id": "digest-review", "status": "active", "evidence": "Review started"},
        {"id": "operator-card", "status": "cancelled", "evidence": "Cancelled at noon"},
        {"id": "operator-card", "date": "2026-12-25", "evidence": "Yesterday's edit"},
    ])
    summary = digest.planned_versus_done(sample("tasks-morning"), evening)
    assert summary["done"] == [("Fix the failing Integration check", "commit abcd1234")]
    assert summary["open"] == ["Review the evening digest wording", "Update the operator card"]
    assert summary["not_counted"] == 3


def test_consoleiq_progress_shows_counts_only_in_each_section(digest):
    plan = sample("tasks-morning")
    plan["tasks"][0]["repository"] = "example/console-iq"
    plan["tasks"][1]["text"] = "Console IQ confidential follow-up"
    evening = sample("tasks-evening")
    evening["completed"].append({"id": "operator-card", "evidence": "ConsoleIQ issue 913"})

    summary = digest.planned_versus_done(plan, evening)
    assert len(summary["open"]) == 1
    assert len(summary["done"]) == 2
    assert summary["text"] == (
        "Planned vs done · Dec 26, 2026\n"
        "Planned this morning: 3\n"
        "Done this evening: 2\n"
        "Still open from this morning (1):\n"
        "- ConsoleIQ: 1 task\n"
        "Done this evening (2):\n"
        "- ConsoleIQ: 2 tasks\n"
    )
    for detail in ("Integration check", "abcd1234", "confidential", "operator card", "913"):
        assert detail not in repr(summary)


@pytest.mark.parametrize("source", ["task", "completion"])
def test_nested_consoleiq_metadata_hides_only_the_matching_task(digest, source):
    plan = sample("tasks-morning")
    evening = sample("tasks-evening")
    if source == "task":
        plan["tasks"][0]["repository"] = {"name": "ConsoleIQ"}
    else:
        evening["completed"][0]["metadata"] = [{"repository": {"name": "Console-IQ"}}]

    summary = digest.planned_versus_done(plan, evening)
    assert summary["text"] == (
        "Planned vs done · Dec 26, 2026\n"
        "Planned this morning: 3\n"
        "Done this evening: 1\n"
        "Still open from this morning (2):\n"
        "- Review the evening digest wording\n"
        "- Update the operator card\n"
        "Done this evening (1):\n"
        "- ConsoleIQ: 1 task\n"
    )
    assert summary["done"] == [("ConsoleIQ", "")]
    assert "Integration check" not in repr(summary)
    assert "abcd1234" not in repr(summary)


def test_nested_consoleiq_repository_for_whole_plan_protects_both_sections(digest):
    plan = sample("tasks-morning")
    plan["repository"] = {"name": "ConsoleIQ"}
    summary = digest.planned_versus_done(plan, sample("tasks-evening"))
    assert summary["open"] == ["ConsoleIQ", "ConsoleIQ"]
    assert summary["done"] == [("ConsoleIQ", "")]
    assert summary["text"].splitlines()[3:] == [
        "Still open from this morning (2):",
        "- ConsoleIQ: 2 tasks",
        "Done this evening (1):",
        "- ConsoleIQ: 1 task",
    ]


def test_repeated_completion_record_counts_once(digest):
    evening = sample("tasks-evening")
    evening["completed"] = evening["completed"] * 3
    summary = digest.planned_versus_done(sample("tasks-morning"), evening)
    assert len(summary["done"]) == 1
    assert len(summary["open"]) == 2
    assert summary["not_counted"] == 2


def test_morning_reading_cannot_supply_evening_work(digest):
    evening = sample("tasks-evening")
    evening["observed"] = sample("tasks-morning")["observed"]
    with pytest.raises(ValueError, match="6 PM CT"):
        digest.planned_versus_done(sample("tasks-morning"), evening)


def test_completion_from_another_day_is_not_that_days_accomplishment(digest):
    evening = sample("tasks-evening")
    evening.update(date="2026-12-27", observed=evening["observed"] + 86400)
    with pytest.raises(ValueError, match="different days"):
        digest.planned_versus_done(sample("tasks-morning"), evening)


@pytest.mark.parametrize("ident", ["  ", "\u200b"])
def test_matching_blank_ids_cannot_identify_a_finished_task(digest, ident):
    plan = sample("tasks-morning")
    evening = sample("tasks-evening")
    plan["tasks"][0]["id"] = evening["completed"][0]["id"] = ident
    with pytest.raises(ValueError, match="needs an id"):
        digest.planned_versus_done(plan, evening)


def test_duplicate_planned_ids_are_rejected(digest):
    plan = sample("tasks-morning")
    plan["tasks"][1]["id"] = "ci-fix"
    with pytest.raises(ValueError, match="Duplicate"):
        digest.planned_versus_done(plan, sample("tasks-evening"))


def test_task_text_cannot_forge_a_done_section(digest):
    plan = sample("tasks-morning")
    plan["tasks"][1]["text"] = "Review the digest\nDone this evening (2):\n- Invented task"
    text = digest.planned_versus_done(plan, sample("tasks-evening"))["text"]
    lines = text.splitlines()
    assert [line for line in lines if line.startswith("Done this evening (")] == [
        "Done this evening (1):"]
    assert [line for line in lines if line.startswith("- ")] == [
        "- Review the digest Done this evening (2): - Invented task",
        "- Update the operator card",
        "- Fix the failing Integration check · commit abcd1234",
    ]
