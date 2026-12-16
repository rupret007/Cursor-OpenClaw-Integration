from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import andrea_window as window

TAG = "a" * 24


@pytest.mark.parametrize("armed", [True, False])
def test_timer_precedes_legacy_stop(monkeypatch, armed):
    events = []
    monkeypatch.setattr(window, "closed", lambda: None)
    monkeypatch.setattr(window, "ready", lambda _: True)
    monkeypatch.setattr(window, "run", lambda *cmd:
                        events.append(cmd[0]) or (b"active" if armed else b"failed"))
    monkeypatch.setattr(window, "legacy", lambda *args: events.append("stop"))
    monkeypatch.setattr(window, "wait_for", Mock(side_effect=TimeoutError))
    monkeypatch.setattr(window, "restore", lambda *args: events.append("restore"))
    with pytest.raises(TimeoutError if armed else ValueError):
        window.arm(None, TAG, "fixture")
    assert events[:2] == ["/usr/bin/systemd-run", "/usr/bin/systemctl"]
    assert events[2:] == (["stop", "restore"] if armed else [])


@pytest.mark.parametrize("path", ["/run/andrea-cutover", "/var/lib/private/andrea-poller",
                                  "/var/lib/andrea-poller", "/etc/credstore.encrypted/andrea-reader"])
def test_never_restore_after_possible_activation(monkeypatch, path):
    monkeypatch.setattr(window.os.path, "lexists", lambda item: item == path)
    monkeypatch.setattr(window, "owner", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        window.restore(None, TAG, "fixture")


def test_fail_closed_before_restart_if_gate_changes(monkeypatch):
    monkeypatch.setattr(window, "closed", Mock(side_effect=[None, ValueError]))
    monkeypatch.setattr(window, "owner", Mock())
    monkeypatch.setattr(window, "legacy", Mock())
    with pytest.raises(ValueError):
        window.restore(None, TAG, "fixture")
    window.legacy.assert_called_once_with(None, "daemon-reload")


def test_handover_refuses_unverified_pair(monkeypatch):
    monkeypatch.setattr(window.os, "isatty", lambda _: True)
    monkeypatch.setattr(window, "closed", Mock())
    monkeypatch.setattr(window, "state", lambda _: dict(ActiveState="inactive", LoadState="masked", MainPID="0"))
    monkeypatch.setattr(window, "run", Mock(side_effect=TimeoutError))
    with pytest.raises(TimeoutError):
        window.handover(Mock(pw_name="fixture"))


def test_reject_link_or_unit_change(tmp_path):
    file = tmp_path / "fixture.service"
    file.write_text("fixture")
    file.chmod(0o600)
    before = window.digest(file)
    file.write_text("changed")
    assert window.digest(file) != before
    other = tmp_path / "second"
    other.hardlink_to(file)
    with pytest.raises(ValueError):
        window.digest(file)
