import importlib
import json
from pathlib import Path
import sqlite3

import pytest


@pytest.fixture
def health(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "first-officer"))
    return importlib.import_module("andrea_health")


def test_policy_fails_closed_for_drift(health):
    model = "openai/gpt-6-astra"
    cfg = {
        "agents": {"defaults": {"model": {"primary": model, "fallbacks": []},
                                "modelPolicy": {"allow": [model]}},
                   "entries": {"main": {"thinkingDefault": "low"}}},
        "auth": {"order": {"openai": ["openai:jeff-pro"]}},
        "plugins": {"entries": {health.PLUGIN: {"enabled": True, "llm": {
            "allowModelOverride": True, "allowedModels": [model], "allowedCompletionModels": [model]}}}},
        "channels": {"telegram": {"enabled": True, "dmPolicy": "allowlist",
                                  "groupPolicy": "disabled", "allowFrom": ["7"]}},
    }
    assert all(health.policy_checks(cfg).values())
    cfg["agents"]["defaults"]["model"]["fallbacks"].append("litellm/minimax-m3")
    cfg["auth"]["order"]["openai"].append("another")
    cfg["plugins"]["entries"][health.PLUGIN]["llm"]["allowedCompletionModels"].append("deepseek/chat")
    cfg["channels"]["telegram"]["allowFrom"] = ["*"]
    cfg["agents"]["entries"]["main"]["thinkingDefault"] = "high"
    assert not any(health.policy_checks(cfg).values())


def test_read_only_queue_checks_allow_current_turns_and_completed_retries(health):
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE channel_ingress_events(channel_id, status, received_at);
            CREATE TABLE delivery_queue_entries(channel, status, enqueued_at);
            INSERT INTO channel_ingress_events VALUES ('telegram','completed',0), ('telegram','claimed',290000);
            INSERT INTO delivery_queue_entries VALUES ('other','failed',0);
        """)
        assert not any(health.queue_counts(db, 300000).values())
        db.execute("INSERT INTO delivery_queue_entries VALUES ('telegram','failed',499999)")
        db.execute("PRAGMA query_only=ON")
        assert health.queue_counts(db, 500000) == {"stalled_inbound": 1, "stalled_outbound": 1}
    finally:
        db.close()


def test_current_boot_requires_pinned_paths_and_polling(health):
    pin = "a" * 64
    root = health.STORE / ("first-officer-" + pin)
    paths = [str(root / "first-officer-exec-guard.mjs"), str(root / "round6/runtime/first-officer-conductor.mjs")]
    cfg = {"plugins": {"load": {"paths": paths}}}
    log = (f"First Officer installation verified {pin}\nagent model: openai/gpt-6-astra (thinking=low, fast=off)"
           "\nisolated polling ingress started account=default")
    assert all(health.startup_checks(cfg, log).values())
    assert not any(health.startup_checks(cfg, "").values())
    assert not health.startup_checks(cfg, log.replace(pin, "b" * 64))["verified_bundle"]


def test_probe_errors_cannot_disclose_details(health, monkeypatch, capsys):
    def fail():
        raise ValueError("sensitive test value")

    monkeypatch.setattr(health, "check", fail)
    assert health.main() == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "error": "health evidence unavailable"}


def test_readiness_must_stabilize(health, monkeypatch):
    installer = importlib.import_module("install")
    observations = iter([True, False, True, True])
    delays = []
    monkeypatch.setattr(installer, "systemctl", lambda *args: None)
    monkeypatch.setattr(installer, "probe_ready", lambda gateway: next(observations))
    monkeypatch.setattr(installer.time, "sleep", delays.append)
    installer.wait_ready('{"gateway": {"port": 18789}}')
    assert delays == [2, 2, 2]


def test_completed_transport_can_still_have_an_interrupted_session_input(health):
    db = sqlite3.connect(":memory:")
    try:
        db.executescript("""
            CREATE TABLE session_nodes(session_key, current_session_id, entry_json);
            CREATE TABLE session_pending_inputs(input_id, session_key, session_id, state, accepted_at);
            INSERT INTO session_nodes VALUES ('agent:main:main','s','{"resumeAfterRestart":{"queuedInputIds":["a"]}}');
            INSERT INTO session_pending_inputs VALUES ('a','agent:main:main','s','queued',0);
            INSERT INTO session_pending_inputs VALUES ('b','other','s','queued',0);
        """)
        assert not any(health.pending_counts(db, 30000).values())
        assert health.pending_counts(db, 300000) == {"stalled_session_inputs": 1, "orphaned_resume_ids": 0}
        db.execute("UPDATE session_pending_inputs SET state='cancelled' WHERE input_id='a'")
        assert health.pending_counts(db, 300000) == {"stalled_session_inputs": 0, "orphaned_resume_ids": 1}
        db.execute("UPDATE session_nodes SET entry_json='{}'")
        assert not any(health.pending_counts(db, 300000).values())
    finally:
        db.close()
