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
