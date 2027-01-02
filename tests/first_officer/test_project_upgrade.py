"""Offline regression for the project-only release preflight. No service calls."""
from pathlib import Path
import importlib
import json
import sqlite3

import pytest


@pytest.fixture
def check(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "first-officer"))
    return importlib.import_module("project_upgrade")


def test_idle_blocks_recent_telegram_or_session_work(check, tmp_path):
    state = tmp_path / 'state'
    agent = tmp_path / 'agents/main/agent'
    state.mkdir()
    agent.mkdir(parents=True)
    with sqlite3.connect(agent / 'openclaw-agent.sqlite') as db:
        db.execute('CREATE TABLE session_pending_inputs(session_key,state,accepted_at,input_id,session_id)')
        db.execute('CREATE TABLE session_nodes(session_key,entry_json,current_session_id)')
    with sqlite3.connect(state / 'openclaw.sqlite') as db:
        db.execute('CREATE TABLE channel_ingress_events(channel_id,status,received_at)')
        db.execute('CREATE TABLE delivery_queue_entries(channel,status,enqueued_at)')
        db.execute("INSERT INTO channel_ingress_events VALUES ('telegram','processing',2026010000000)")
    assert not check.idle(tmp_path)
    with sqlite3.connect(state / 'openclaw.sqlite') as db:
        db.execute("UPDATE channel_ingress_events SET status='completed'")
    assert check.idle(tmp_path)
    with sqlite3.connect(state / 'openclaw.sqlite') as db:
        db.execute("INSERT INTO delivery_queue_entries VALUES ('telegram','pending',2026010000000)")
    assert not check.idle(tmp_path)
    with sqlite3.connect(state / 'openclaw.sqlite') as db:
        db.execute("DELETE FROM delivery_queue_entries")
    with sqlite3.connect(agent / 'openclaw-agent.sqlite') as db:
        db.execute("INSERT INTO session_pending_inputs VALUES ('agent:main:main','queued',2026010000000,'1','2')")
    assert not check.idle(tmp_path)


def test_host_gate_checks_exact_pin_transport_and_fresh_quota(check, monkeypatch, tmp_path):
    report = {"ok": True, "quota": "fresh"}
    monkeypatch.setattr(check.health, "invocation_id", lambda: "stable")
    monkeypatch.setattr(check.health, "check", lambda *, transport: report if transport else None)
    monkeypatch.setattr(check, "idle", lambda home: home == tmp_path)

    def install(pin, zone=None):
        path = check.STORE / f"first-officer-{pin}" / "first-officer-exec-guard.mjs"
        (tmp_path / "openclaw.json").write_text(json.dumps({
            "plugins": {"load": {"paths": [str(path), str(path.parent / "round6/runtime/first-officer-conductor.mjs")]}},
            "agents": {"defaults": {"userTimezone": zone}},
        }))

    install(check.PROJECT_PRIOR)
    assert check.transport(tmp_path)
    assert not check.transport(tmp_path, after=True)
    report["quota"] = "stale"
    assert not check.transport(tmp_path)
    report.update(ok=False, quota="fresh")
    assert not check.transport(tmp_path)
    report["ok"] = True
    install(check.PROJECT_TARGET)
    assert not check.transport(tmp_path, after=True)
    install(check.PROJECT_TARGET, "America/Chicago")
    assert check.transport(tmp_path, after=True)
    calls = iter(["first", "first", "replacement"])
    monkeypatch.setattr(check.health, "invocation_id", lambda: next(calls))
    assert not check.transport(tmp_path, after=True)
