"""Run the planned-versus-done preview command offline against synthetic records."""

from pathlib import Path
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / "tests/fixtures/andrea_digest"
COMMAND = ROOT / "first-officer/andrea_progress.py"


def preview(tmp_path, plan, evening):
    return subprocess.run(
        [sys.executable, "-I", "-B", str(COMMAND), str(plan), str(evening)],
        cwd=tmp_path, capture_output=True, text=True, timeout=60, check=False,
    )


def test_preview_keeps_open_tasks_apart_from_the_one_accomplishment(tmp_path):
    result = preview(tmp_path, SAMPLES / "tasks-morning.json", SAMPLES / "tasks-evening.json")
    assert result.returncode == 0, result.stderr
    assert result.stdout == (
        "Planned vs done · Dec 26, 2026\n"
        "Planned this morning: 3\n"
        "Done this evening: 1\n"
        "Still open from this morning (2):\n"
        "- Review the evening digest wording\n"
        "- Update the operator card\n"
        "Done this evening (1):\n"
        "- Fix the failing Integration check · commit abcd1234\n"
        "Preview only. Nothing saved or sent.\n"
    )
    assert not result.stderr
    assert list(tmp_path.iterdir()) == []


def test_morning_record_cannot_stand_in_for_evening_work(tmp_path):
    result = preview(tmp_path, SAMPLES / "tasks-morning.json", SAMPLES / "tasks-morning.json")
    assert result.returncode == 1
    assert not result.stdout
    assert "6 PM CT" in result.stderr
    assert list(tmp_path.iterdir()) == []
