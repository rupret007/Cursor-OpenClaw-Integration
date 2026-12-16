from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[2] / "first-officer"
sys.path.insert(0, str(ROOT))
import andrea_supervisor as guard


class Clock:
    now = 0

    def sleep(self, seconds):
        self.now += seconds

    def __call__(self):
        return self.now


def test_startup_bounded_even_without_ready_gateway():
    clock = Clock()
    notes = []
    assert guard.monitor(lambda: False, notes.append, clock, clock.sleep) == 1
    assert clock.now == 120
    assert notes[0].startswith(b"READY=1")
    assert all(b"polling ready" not in note for note in notes)


def test_late_success_cannot_open_window():
    clock = Clock()
    notes = []

    def slow():
        clock.sleep(121)
        return True

    assert guard.monitor(slow, notes.append, clock, clock.sleep) == 1
    assert len(notes) == 1


def test_recovery_resets_miss_count_then_latches_failure():
    clock = Clock()
    notes = []
    probe = Mock(side_effect=[False, True, False, False, True, False, False, False])
    assert guard.monitor(probe, notes.append, clock, clock.sleep) == 1
    assert probe.call_count == 8 and clock.now == 35
    assert sum(b"polling ready" in note for note in notes) == 2
    assert all(note.startswith(b"WATCHDOG=1") for note in notes[1:])


def test_notifier_failure_terminates():
    with pytest.raises(OSError):
        guard.monitor(Mock(), Mock(side_effect=OSError))


def test_guard_before_gateway_and_revoke_only_transient_markers():
    poller = (ROOT / "systemd/andrea-read-poller.service").read_text()
    unit = (ROOT / "systemd/andrea-supervisor.service").read_text()
    for key in ("Requires=", "After="):
        assert any("andrea-supervisor.service" in line.split("=")[1].split()
                   for line in poller.splitlines() if line.startswith(key))
    assert "WatchdogSec=20" in unit and "Restart=no" in unit and "Type=notify" in unit
    assert "LoadCredential" not in unit and "EnvironmentFile" not in unit
    assert "OnFailure=andrea-revoke.service" in unit and "OnSuccess=andrea-revoke.service" in unit
    revoke = (ROOT / "systemd/andrea-revoke.service").read_text()
    assert "ReadWritePaths=/run/andrea-cutover" in revoke
    assert [line for line in revoke.splitlines() if line.startswith("Exec")] == [
        "ExecStart=/usr/bin/rm -f -- /run/andrea-cutover/ready /run/andrea-cutover/poll/permit"]
