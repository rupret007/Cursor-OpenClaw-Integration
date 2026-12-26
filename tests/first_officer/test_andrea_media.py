"""Offline owner-preview checks. The only executable lives in a synthetic HOME."""

import importlib
import json
from pathlib import Path
import socket
import subprocess

import pytest


@pytest.fixture
def media(monkeypatch, tmp_path):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "first-officer"))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(socket, "getaddrinfo", lambda *_a, **_k: pytest.fail("unexpected DNS"))
    monkeypatch.setattr(socket.socket, "connect", lambda *_a: pytest.fail("unexpected connection"))
    module = importlib.import_module("andrea_media")
    return module


@pytest.fixture
def tool(media, monkeypatch, tmp_path):
    calls = []

    def run(argv, **options):
        assert argv[0] == str(tmp_path / "work/setup/tools/minimax-media")
        assert not options.get("shell")
        assert options["timeout"] > 0
        calls.append(argv[1:])
        return subprocess.CompletedProcess(argv, run.code, json.dumps(run.reply), run.error)

    run.calls, run.code, run.reply, run.error = calls, 0, {}, ""
    monkeypatch.setattr(subprocess, "run", run)
    return run


@pytest.mark.parametrize("kind,quality,model,ext", [
    ("image", None, "MiniMax-H3-Image", "png"),
    ("video", None, "MiniMax-H3", "mp4"),
    ("speech", None, "speech-2.8-hd", "mp3"),
    ("speech", "turbo", "speech-2.8-turbo", "mp3"),
])
def test_saved_preview_is_text_only(media, tool, tmp_path, kind, quality, model, ext):
    path = tmp_path / "work/setup/jarvis/media" / f"sample.{ext}"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"fixture")
    tool.reply = {"status": "ok", "model": model, "file": str(path), "extra": "private"}
    prompt = "--voice 'Hello' $(touch nope)\n" + "starlight " * 20
    request = {"kind": kind, "text": prompt, "project": "personal"}
    if quality:
        request["quality"] = quality
    result = media.preview(request)
    assert set(result) == {"path", "description"}
    assert result["path"] == str(path)
    assert "Hello" in result["description"] and len(result["description"]) <= 140
    assert "\n" not in result["description"]
    assert tool.calls == [[kind, "--project=personal", "--model=" + model, "--", prompt]]


@pytest.mark.parametrize("field,topic", [
    ("text", "ConsoleIQ"), ("project", "conSole-Iq"), ("text", "CISCO"),
    ("project", "Ｃｉｓｃｏ"), ("text", "Adopt IQ"), ("text", "TACTrack"),
])
def test_protected_work_stops_before_tool(media, tool, field, topic):
    request = {"kind": "image", "text": "dawn", field: topic + " details"}
    assert "can't" in media.preview(request)["error"]
    assert tool.calls == []


@pytest.mark.parametrize("reason", [
    "MiniMax weekly remaining 9% < 10% reserve",
    "MiniMax weekly remaining 4% < 5% Andrea reserve",
    "MiniMax hit usage limit at 13:00; holding media to protect Andrea chat",
])
def test_reserve_is_plain_and_never_retried(media, tool, reason):
    tool.code, tool.error = 3, reason + " private diagnostic"
    result = media.preview({"kind": "speech", "text": "Hello"})
    assert "reserve" in result["error"] and "private" not in result["error"]
    assert len(tool.calls) == 1


def test_no_delivery_or_model_options(media, tool):
    for key in ("send", "upload", "recipient", "model", "url", "file", "voice"):
        assert "error" in media.preview({"kind": "video", "text": "a canoe", key: "anything"})
    assert tool.calls == []


def test_no_unverified_path_or_diagnostics(media, tool, tmp_path):
    outside = tmp_path / "elsewhere.mp3"
    outside.write_bytes(b"fixture")
    link = tmp_path / "work/setup/jarvis/media/linked.mp3"
    link.parent.mkdir(parents=True)
    link.symlink_to(outside)
    for path in (outside, link, link.parent / "missing.mp3", "https://private.invalid/audio.mp3"):
        tool.reply = {"status": "ok", "model": "speech-2.8-hd", "file": str(path)}
        assert set(media.preview({"kind": "speech", "text": "Hello"})) == {"error"}
    tool.code, tool.error = 1, "Refused: ConsoleIQ/AdoptIQ/TACTrack/Cisco topics stay off MiniMax. private"
    error = media.preview({"kind": "speech", "text": "Hello"})["error"]
    assert "can't" in error and "private" not in error
