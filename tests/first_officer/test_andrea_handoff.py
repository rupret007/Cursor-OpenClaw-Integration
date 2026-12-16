import importlib.util
from pathlib import Path
import subprocess
from unittest.mock import Mock

import pytest

SPEC = importlib.util.spec_from_file_location(
    "handoff", Path(__file__).resolve().parents[2] / "first-officer/andrea_handoff.py")
handoff = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(handoff)


def test_check_never_loads_credentials(monkeypatch):
    reader = Mock()
    monkeypatch.setattr(handoff, "snapshot", reader)
    monkeypatch.setattr(handoff, "attest", Mock(side_effect=AssertionError))
    monkeypatch.setattr(handoff.os, "getuid", lambda: 0)
    monkeypatch.setattr(handoff.os, "geteuid", lambda: 0)
    monkeypatch.setattr(handoff.pwd, "getpwnam", lambda name: Mock(pw_uid=123))
    handoff.main(["--check-source", "fixture"])
    reader.assert_called_once_with(123)


@pytest.mark.parametrize("legacy", [b"LoadState=loaded\nActiveState=inactive\nMainPID=0",
                                    b"LoadState=masked\nActiveState=active\nMainPID=1",
                                    b"LoadState=not-found\nActiveState=inactive\nMainPID=0"])
def test_unfenced_source_denied(monkeypatch, legacy):
    monkeypatch.setattr(handoff.os.path, "lexists", lambda _: False)
    monkeypatch.setattr(handoff.pwd, "getpwuid", lambda _: Mock(pw_name="fixture"))
    monkeypatch.setattr(subprocess, "run", Mock(side_effect=[
        *[Mock(stdout=b"inactive") for _ in range(3)], Mock(stdout=legacy)]))
    monkeypatch.setattr(handoff, "snapshot", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        handoff.transfer(123, True)


def test_fence_lost_before_seed(monkeypatch):
    monkeypatch.setattr(handoff, "fenced", Mock(side_effect=[None, ValueError]))
    monkeypatch.setattr(handoff, "snapshot", lambda _: b"fixture")
    monkeypatch.setattr(handoff, "attest", lambda _: b"fixture")
    monkeypatch.setattr(handoff, "stage", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        handoff.transfer(123, True)


def test_separate_service_credentials(monkeypatch):
    stage = Mock(return_value=b"fixture")
    monkeypatch.setattr(handoff, "stage", stage)
    monkeypatch.setattr(handoff, "snapshot", lambda _: b"fixture")
    monkeypatch.setattr(handoff, "fenced", Mock())
    before = Mock()
    handoff.transfer(123, True, before_seed=before)
    before.assert_called_once_with()
    verify, seed = stage.call_args_list
    assert verify.args[0] == "--attest" and seed.args[0] == "--seed"
    assert handoff.credential("telegram-upstream") in verify.args[1]
    assert handoff.credential("telegram-upstream") not in seed.args[1]
    assert handoff.credential("telegram-local") in seed.args[1]
    assert not any("BindReadOnlyPaths" in item for item in verify.args[1] + seed.args[1])
    assert handoff.fenced.call_count == 3


def test_output_cannot_include_unexpected_data(monkeypatch):
    monkeypatch.setattr(subprocess, "run", Mock(return_value=Mock(stdout=b"unexpected")))
    with pytest.raises(ValueError):
        handoff.stage("--snapshot", [])
