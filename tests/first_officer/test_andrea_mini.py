import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/"first-officer"))
import andrea_mini as mini

LOCAL = "192.0.2.1"
TABLE = {111: (1, 0), 112: (111, 489), 113: (111, 501)}
LISTENER = [(112, 489, LOCAL+":38741")]


def result(out=b"", code=0, err=b""):
    return subprocess.CompletedProcess([], code, out, err)


@pytest.fixture
def launch(monkeypatch):
    monkeypatch.setattr(mini, "idle", Mock())
    monkeypatch.setattr(mini, "job", Mock(side_effect=[0, 111, 111]))
    monkeypatch.setattr(mini, "run", Mock(side_effect=[result(), result(b"111\n")]))
    monkeypatch.setattr(mini, "processes", Mock(return_value=TABLE))
    monkeypatch.setattr(mini, "listeners", Mock(return_value=LISTENER))
    monkeypatch.setattr(mini, "stop", Mock())
    return Mock(return_value=True)


def test_keep_requires_stable_workers(launch):
    mini.supervise(LOCAL, launch)
    launch.assert_called_once()
    mini.stop.assert_not_called()
    assert [c.args[1] for c in mini.run.call_args_list] == ["bootstrap", "kickstart"]
    assert mini.run.call_args_list[1].args[-2:] == ("-p", mini.JOB)


@pytest.mark.parametrize("fault", ["uid", "wildcard", "second", "other", "worker", "parent",
                                  "restart", "timeout", "disconnected", "kickstart", "preloaded"])
def test_startup_rolls_back(launch, fault):
    if fault == "uid":
        mini.processes.return_value = {**TABLE, 112: (111, 0)}
    elif fault == "wildcard":
        mini.listeners.return_value = [(112, 489, "*:38741")]
    elif fault == "second":
        mini.listeners.return_value = LISTENER*2
    elif fault == "other":
        mini.listeners.return_value = [(999, 489, LOCAL+":38741")]
    elif fault == "worker":
        mini.processes.side_effect = [TABLE, {**TABLE, 114: (111, 501)}]
    elif fault == "parent":
        mini.processes.return_value = {**TABLE, 111: (2, 0)}
    elif fault == "restart":
        mini.job.side_effect = [0, 111, 200]
    elif fault == "timeout":
        launch.return_value = False
    elif fault == "disconnected":
        launch.side_effect = BrokenPipeError
    elif fault == "kickstart":
        mini.run.side_effect = [result(), subprocess.TimeoutExpired("kickstart", 1)]
    else:
        mini.job.side_effect = [111]
    with pytest.raises((ValueError, BrokenPipeError, subprocess.TimeoutExpired)):
        mini.supervise(LOCAL, launch)
    mini.stop.assert_called_once()


def test_never_stop_preexisting_service(launch):
    mini.idle.side_effect = ValueError
    with pytest.raises(ValueError):
        mini.supervise(LOCAL, launch)
    mini.stop.assert_not_called()
    mini.run.assert_not_called()


def test_bootout_targets_only_pinned_label(monkeypatch):
    job = Mock(side_effect=[111, None])
    run = Mock(return_value=result())
    monkeypatch.setattr(mini, "job", job)
    monkeypatch.setattr(mini, "run", run)
    monkeypatch.setattr(mini, "processes", Mock(side_effect=[TABLE, {}]))
    monkeypatch.setattr(mini, "listeners", lambda: [])
    mini.stop()
    run.assert_called_once_with("/bin/launchctl", "bootout", mini.JOB, timeout=20)


def test_collision_rejected_before_bootout(monkeypatch):
    run = Mock(return_value=result(b"path = /other/job.plist\npid = 111\n"))
    monkeypatch.setattr(mini, "run", run)
    with pytest.raises(ValueError):
        mini.stop()
    run.assert_called_once_with("/bin/launchctl", "print", mini.JOB)


def test_job_and_socket_parsing(monkeypatch):
    monkeypatch.setattr(mini, "run", Mock(side_effect=[
        result(b"\tpath = "+os.fsencode(mini.PLIST)+b"\n\tpid = 111\n"),
        result(b"p112\nu489\nf23\nn192.0.2.1:38741\n"),
        result(code=1), result(code=1, err=b"permission denied")]))
    assert mini.job() == 111
    assert mini.listeners() == LISTENER
    assert mini.listeners() == []
    with pytest.raises(ValueError):
        mini.listeners()


@pytest.mark.parametrize("answer", [b"", b"keep\n", b"KEEP\nextra", b"KEEP\n", None])
def test_guard_decision(monkeypatch, answer):
    monkeypatch.setattr(mini.select, "select", lambda *args: ([] if answer is None else [0], [], []))
    monkeypatch.setattr(mini.os, "read", lambda *_: answer)
    assert mini.wait_for_operator() == (answer == b"KEEP\n")


def test_signer_cannot_accept_extra_flags(tmp_path, monkeypatch):
    state = tmp_path/"state"
    state.mkdir()
    file = state/".env"
    file.write_bytes(b"approved")
    file.chmod(0o600)
    monkeypatch.setattr(mini, "BASE", tmp_path)
    for name in ("getuid", "geteuid", "getgid", "getegid"):
        monkeypatch.setattr(mini.os, name, lambda: 489)
    original = os.fstat
    def signer_stat(fd):
        info = original(fd)
        return Mock(st_mode=info.st_mode, st_uid=489, st_nlink=info.st_nlink)
    monkeypatch.setattr(mini.os, "fstat", signer_stat)
    config = Mock()
    config.config.return_value = b"approved"
    mini.signer_check(config, LOCAL, "peer", "chat")
    file.write_bytes(b"approved\nextra")
    with pytest.raises(ValueError):
        mini.signer_check(config, LOCAL, "peer", "chat")


@pytest.mark.parametrize("decision", ["kept", "crash", "bootout-error"])
def test_watcher_records_outcome_and_blocks_partial_state(tmp_path, monkeypatch, decision):
    monkeypatch.setattr(mini, "BASE", tmp_path)
    monkeypatch.setattr(mini, "PENDING", tmp_path/"launch.pending")
    monkeypatch.setattr(mini.select, "select", lambda *_: ([0], [], []))
    monkeypatch.setattr(mini.stat, "S_ISFIFO", lambda _: True)
    monkeypatch.setattr(mini, "stop", Mock())
    mini.begin()
    with pytest.raises(FileExistsError):
        mini.begin()
    if decision == "kept":
        def release(*args):
            mini.archive("kept")
            return [0], [], []
        monkeypatch.setattr(mini.select, "select", release)
    if decision == "bootout-error":
        mini.stop.side_effect = TimeoutError()
        with pytest.raises(TimeoutError):
            mini.watch()
        assert mini.PENDING.exists()
        with pytest.raises(FileExistsError):
            mini.begin()
        return
    mini.watch()
    assert not mini.PENDING.exists()
    if decision == "kept":
        mini.stop.assert_not_called()
        assert len(list(tmp_path.glob("launch.kept.*"))) == 1
    else:
        mini.stop.assert_called_once()
        assert len(list(tmp_path.glob("launch.rolled-back.*"))) == 1
