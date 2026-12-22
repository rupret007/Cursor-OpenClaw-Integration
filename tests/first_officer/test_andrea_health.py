import importlib
import json
import os
from pathlib import Path
import sqlite3

import pytest


@pytest.fixture
def health(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "first-officer"))
    return importlib.import_module("andrea_health")


def test_quota_label_reports_state_without_file_contents(health, tmp_path):
    missing = tmp_path / "missing.json"
    assert health.quota_label(missing) == "missing"
    dest = tmp_path / "quota-evidence.json"
    now = 1_800_000_000_000
    dest.write_text(json.dumps({
        "version": 1, "profile": "openai:jeff-pro", "model": "openai/gpt-6-astra",
        "remaining": 97, "observed": now, "exhausted": False, "paidFallback": False,
        "source": "subscription", "fallbacks": [], "expiresAt": now + 600_000,
    }), encoding="utf-8")
    dest.chmod(0o600)
    assert health.quota_label(dest, now) == "fresh"
    dest.write_text("not-json", encoding="utf-8")
    dest.chmod(0o600)
    assert health.quota_label(dest, now) == "unreadable"
    dest.write_text(json.dumps({
        "version": 1, "profile": "openai:jeff-pro", "model": "openai/gpt-6-astra",
        "remaining": 0, "observed": now, "exhausted": True, "paidFallback": False,
        "source": "subscription", "fallbacks": [],
    }), encoding="utf-8")
    dest.chmod(0o600)
    assert health.quota_label(dest, now) == "exhausted"
    dest.chmod(0o644)
    assert health.quota_label(dest, now) == "unreadable"


def test_quota_evidence_reports_remaining_and_paid_fallback_separately(health, tmp_path):
    dest = tmp_path / "quota-evidence.json"
    now = 1_800_000_000_000
    dest.write_text(json.dumps({
        "version": 1, "profile": "openai:jeff-pro", "model": "openai/gpt-6-astra",
        "remaining": 42, "observed": now, "exhausted": False, "paidFallback": False,
        "source": "subscription", "fallbacks": [], "expiresAt": now + 600_000,
    }), encoding="utf-8")
    dest.chmod(0o600)
    assert health.quota_evidence(dest, now) == {"label": "fresh", "remaining": 42}

    dest.write_text(json.dumps({
        "version": 1, "profile": "openai:jeff-pro", "model": "openai/gpt-6-astra",
        "remaining": 4, "observed": now, "exhausted": False, "paidFallback": True,
        "source": "subscription", "fallbacks": ["openai/paid"],
    }), encoding="utf-8")
    dest.chmod(0o600)
    # A paid fallback is its own distinct label, never folded into "unreadable",
    # so an operator can tell "the gate is working as designed" apart from
    # "the evidence file is corrupt".
    assert health.quota_evidence(dest, now) == {"label": "paidFallback", "remaining": 4}

    dest.write_text(json.dumps({
        "version": 1, "profile": "openai:jeff-pro", "model": "openai/gpt-6-astra",
        "remaining": 4, "observed": now, "exhausted": False, "paidFallback": True,
        "source": "subscription", "fallbacks": "not-a-list",
    }), encoding="utf-8")
    dest.chmod(0o600)
    assert health.quota_evidence(dest, now) == {"label": "unreadable", "remaining": None}

    missing = tmp_path / "missing.json"
    assert health.quota_evidence(missing, now) == {"label": "missing", "remaining": None}


def test_policy_fails_closed_for_drift(health):
    model = "openai/gpt-6-astra"
    cfg = {
        "agents": {"defaults": {"model": {"primary": model, "fallbacks": []},
                                "modelPolicy": {"allow": [model]}},
                   "entries": {"main": {"thinkingDefault": "low"}}},
        "auth": {"order": {"openai": ["openai:jeff-pro"]}},
        "plugins": {"entries": {health.PLUGIN: {"enabled": True, "llm": {
            "allowModelOverride": True, "allowedModels": [model], "allowedCompletionModels": [model]}}}},
        "commands": {"ownerAllowFrom": ["telegram:7"]},
        "channels": {"telegram": {"execApprovals": {"enabled": True, "approvers": ["7"]},
                                  "enabled": True, "dmPolicy": "allowlist",
                                  "groupPolicy": "disabled", "allowFrom": ["7"]}},
    }
    assert all(health.policy_checks(cfg).values())
    telegram = cfg["channels"]["telegram"]
    telegram["allowFrom"] = ["8"]
    assert not health.policy_checks(cfg)["private"]
    telegram["allowFrom"] = ["7"]
    telegram["execApprovals"]["approvers"] = ["8"]
    assert not health.policy_checks(cfg)["private"]
    telegram["execApprovals"]["approvers"] = ["7"]
    cfg["commands"]["ownerAllowFrom"] = ["telegram:8"]
    assert not health.policy_checks(cfg)["private"]
    cfg["commands"]["ownerAllowFrom"] = ["telegram:7"]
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
    def fail(**kwargs):
        raise ValueError("sensitive test value")

    monkeypatch.setattr(health, "check", fail)
    assert health.main() == 1
    assert json.loads(capsys.readouterr().out) == {"ok": False, "error": "health evidence unavailable"}


def test_readiness_must_stabilize(health, monkeypatch):
    installer = importlib.import_module("install")
    observations = iter([True, False, True, True])
    delays = []
    monkeypatch.setattr(installer, "active_invocation", lambda deadline: "a" * 32)
    monkeypatch.setattr(installer, "probe_ready", lambda gateway, *, timeout: next(observations))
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


def event(message):
    return f"2026-12-14T19:46:32.383-06:00 [telegram] [diag] isolated polling ingress {message}"


@pytest.mark.parametrize("end", [
    "failed: Telegram getUpdates conflict",
    "stopped outcome=error",
    "finished reason=polling stall detected",
    "restart requested; restarting in 5s.",
    "stop timed out after 10s",
    "started account=default-other",
])
def test_polling_needs_a_new_start_after_interruption(health, end):
    cfg = {"plugins": {"load": {"paths": []}}}
    start = event("started account=default")
    interrupted = start + "\n" + event(end)
    assert not health.startup_checks(cfg, interrupted)["polling_started"]
    forged = "error detail: isolated polling ingress started account=default"
    assert not health.startup_checks(cfg, interrupted + "\n" + forged)["polling_started"]
    assert health.startup_checks(cfg, interrupted + "\n" + start)["polling_started"]


def test_latest_model_and_release_must_match(health):
    pin = "a" * 64
    root = health.STORE / ("first-officer-" + pin)
    cfg = {"plugins": {"load": {"paths": [str(root / "first-officer-exec-guard.mjs"),
                                          str(root / "round6/runtime/first-officer-conductor.mjs")]}}}
    good = f"First Officer installation verified {pin}\n[gateway] agent model: openai/gpt-6-astra (thinking=low, fast=off)"
    bad = good.replace(pin, "b" * 64).replace("thinking=low", "thinking=high")
    current = health.startup_checks(cfg, good + "\n" + bad)
    assert not current["verified_bundle"] and not current["runtime_model"]
    recovered = health.startup_checks(cfg, bad + "\n" + good)
    assert recovered["verified_bundle"] and recovered["runtime_model"]


@pytest.mark.parametrize("change", ["none", "restart", "config"])
def test_no_mixed_health_snapshots(health, tmp_path, monkeypatch, change):
    config = tmp_path / ".openclaw/openclaw.json"
    config.parent.mkdir()
    config.write_text('{"gateway": {}}')
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(health, "policy_checks", lambda cfg: {})
    monkeypatch.setattr(health, "probe_ready", lambda gateway: True)
    monkeypatch.setattr(health, "startup_checks", lambda cfg, log: {})
    monkeypatch.setattr(health, "queue_counts", lambda db, now: {})
    monkeypatch.setattr(health, "pending_counts", lambda db, now: {})
    connect = sqlite3.connect
    monkeypatch.setattr(health.sqlite3, "connect", lambda *a, **kw: connect(":memory:"))
    ids = iter(["a" * 32, ("b" if change == "restart" else "a") * 32])

    def command(*args):
        if "InvocationID" in args:
            return next(ids)
        if args[0] == "journalctl":
            assert "_SYSTEMD_INVOCATION_ID=" + "a" * 32 in args
            assert "[Ii]solated polling ingress " in args[-1]
            if change == "config":
                config.write_text('{"gateway": {"port": 1234}}')
            return ""
        return "active"

    monkeypatch.setattr(health, "command", command)
    result = health.check()
    assert result["ok"] == result["checks"]["consistent"] == (change == "none")


def telegram_status():
    return {"channelAccounts": {"telegram": [{
        "enabled": True, "configured": True, "accountId": "default", "mode": "polling",
        "running": True, "connected": True, "lifecycle": "ready",
        "lastStartAt": 100000, "lastTransportActivityAt": 200000,
    }]}}


@pytest.mark.parametrize("stamp,expected", [
    (200000, True), (199999, False), (380001, False), (None, False), ("200000", False), (True, False),
])
def test_transport_freshness_boundary(health, stamp, expected):
    status = telegram_status()
    status["channelAccounts"]["telegram"][0]["lastTransportActivityAt"] = stamp
    assert health.transport_checks(status, 380000)["telegram_fresh"] is expected


def test_idle_poll_must_be_from_this_account_start(health):
    status = telegram_status()
    account = status["channelAccounts"]["telegram"][0]
    account["lastStartAt"] = 200001
    assert not health.transport_checks(status, 220000)["telegram_fresh"]
    account["lastStartAt"] = 200000
    assert all(health.transport_checks(status, 220000).values())


@pytest.mark.parametrize("change", [
    {"connected": False}, {"running": 1}, {"mode": "webhook"}, {"accountId": "other"},
    {"lifecycle": "recovering"}, {"configured": False}, {"enabled": False},
])
def test_recent_activity_does_not_hide_disconnect(health, change):
    status = telegram_status()
    status["channelAccounts"]["telegram"][0].update(change)
    assert not health.transport_checks(status, 220000)["telegram_connected"]


@pytest.mark.parametrize("failure", ["missing", "extra", "malformed", "timeout", "nonzero", "remote"])
def test_transport_probe_never_leaks_output(health, monkeypatch, capsys, failure):
    status = telegram_status()
    rows = status["channelAccounts"]["telegram"]
    if failure == "missing":
        rows.clear()
    if failure == "extra":
        rows.append(rows[0])

    def run(args, **kwargs):
        assert failure != "remote"
        assert args[-6:] == ["gateway", "call", "channels.status", "--json", "--timeout", "6000"]
        assert kwargs["timeout"] == 18 and kwargs["check"]
        assert kwargs["stderr"] == health.subprocess.DEVNULL
        if failure == "timeout":
            raise health.subprocess.TimeoutExpired("fixture", 18, output="private")
        if failure == "nonzero":
            raise health.subprocess.CalledProcessError(1, "fixture", stderr="private")
        return health.subprocess.CompletedProcess(args, 0, stdout="private" if failure == "malformed"
                                                  else json.dumps(status))

    monkeypatch.setattr(health.subprocess, "run", run)
    gateway = {"mode": "remote" if failure == "remote" else "local"}
    assert health.live_transport(gateway) == {"telegram_status_available": False}
    assert capsys.readouterr() == ("", "")


def test_transport_command_accepts_idle_connected_account(health, monkeypatch):
    monkeypatch.setattr(health.time, "time", lambda: 220)
    monkeypatch.setattr(health.subprocess, "run", lambda args, **kwargs:
                        health.subprocess.CompletedProcess(args, 0, stdout=json.dumps(telegram_status())))
    assert health.live_transport({"mode": "local"}) == {
        "telegram_status_available": True, "telegram_connected": True, "telegram_fresh": True, "telegram_reply_activity": True,
    }


@pytest.mark.parametrize("incoming,outgoing,ok", [
    (None, None, True), (99999, None, True), (200000, None, True),
    (199999, None, False), (199999, 199998, False), (199999, 200000, True),
    (199999, 380001, False), (True, None, False), (380001, None, False),
])
def test_latest_activity_hint(health, incoming, outgoing, ok):
    status = telegram_status()
    status["channelAccounts"]["telegram"][0].update(lastInboundAt=incoming, lastOutboundAt=outgoing)
    assert health.transport_checks(status, 380000)["telegram_reply_activity"] is ok


def test_only_matching_final_delivery_clears_a_turn(health):
    rows = [(1000, "a", "inbound", None), (1000, "a", "inbound", None),
            (1100, "a", "reply", None), (1200, "a", "model", None),
            (900, "a", "delivery", None), (1500, "b", "inbound", None),
            (2000, "b", "delivery", None)]
    assert not any(health.reply_counts(rows, 181000).values())
    assert health.reply_counts(rows, 181001) == {"failed_replies": 0, "unconfirmed_replies": 1}
    assert not any(health.reply_counts(rows, 7201001).values())
    rows.append((2500, "a", "delivery", "TELEGRAM_SEND"))
    assert health.reply_counts(rows, 3000) == {"failed_replies": 1, "unconfirmed_replies": 0}
    rows.append((190000, "a", "delivery", None))
    assert not any(health.reply_counts(reversed(rows), 200000).values())


@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="Linux gateway")
def test_private_rotation_and_partial_write(health, tmp_path, capsys):
    old = tmp_path / "exchanges.jsonl.3"
    current = tmp_path / "exchanges.jsonl"
    old.write_text('{"event":"inbound","at":100,"exchange":"a","inbound":"private"}\n')
    current.write_text('{"event":"reply","at":200,"exchange":"a","text":"private"}\n'
                       '{"event":"delivery","at":300,"exchange":"a"}')
    for path in (old, current):
        path.chmod(0o600)
    assert list(health.trace_rows(tmp_path)) == [(100, "a", "inbound", None)]
    assert health.reply_counts(health.trace_rows(tmp_path), 200000)["unconfirmed_replies"] == 1
    with current.open("a") as stream:
        stream.write("\n")
    assert not any(health.reply_counts(health.trace_rows(tmp_path), 200000).values())
    current.write_text("private\n")
    with pytest.raises(ValueError):
        list(health.trace_rows(tmp_path))
    current.unlink()
    current.symlink_to(old)
    with pytest.raises(OSError):
        list(health.trace_rows(tmp_path))
    assert capsys.readouterr() == ("", "")

@pytest.mark.skipif(not hasattr(os, "O_NOFOLLOW"), reason="Linux gateway")
def test_packaged_receipt_canary_rejects_protocol_drift(tmp_path):
    import subprocess
    import sys

    directory = tmp_path / ".openclaw/logs/conductor"
    directory.mkdir(parents=True)
    path = directory / "exchanges.jsonl"
    keys = ["first", "second", "forecast"]
    rows = [{"at": 1000, "event": "inbound", "exchange": key} for key in keys]
    rows += [{"at": 2000, "event": "delivery", "exchange": key} for key in keys]
    rows[3]["error"] = "TELEGRAM_SEND"

    def check(events):
        path.write_text("".join(json.dumps(row) + "\n" for row in events))
        path.chmod(0o600)
        return subprocess.run(
            [sys.executable, "-ESB", str(Path(__file__).with_name("receipt_canary.py"))],
            env={**os.environ, "HOME": str(tmp_path)}, input=json.dumps(keys),
            capture_output=True, text=True, timeout=10,
        ).returncode

    assert check(rows) == 0
    assert check(rows[:-1]) != 0
    rows[4]["error"] = rows[3].pop("error")
    assert check(rows) != 0  # Identical totals, wrong exchange.
    rows[4].pop("error")
    assert check(rows) != 0


def test_reply_stage_counts_without_identifiers_or_content(health, tmp_path):
    private = "synthetic-private"
    start = 1_000
    now = start + 180_001
    events = [(start, f"{private}-{i}", "inbound", None) for i in range(7)]
    events += [
        (start + 5, private + "-1", "model-route", None),
        (start + 6, private + "-2", "model-call", None),
        (start + 7, private + "-3", "model-call", "MODEL_UNAVAILABLE"),
        (start + 2, private + "-4", "model", None),
        (start + 8, private + "-4", "reply", None),
        (start + 9, private + "-5", "delivery", "TELEGRAM_SEND"),
        (start + 10, private + "-6", "delivery", None),
    ]
    # Place newer observations before the starts in the rotation traversal.
    for suffix, records in [(".2", events[:7]), ("", events[7:] + events[7:])]:
        path = tmp_path / ("exchanges.jsonl" + suffix)
        path.write_text("".join(json.dumps({"at": t, "exchange": k, "event": e, "error": err,
                                            "inbound": private, "firstLine": private}) + "\n"
                                for t, k, e, err in records))
        path.chmod(0o600)
    counts, stages, _ = health.reply_report(tmp_path, now)
    assert counts == {"unconfirmed_replies": 5, "failed_replies": 1}
    assert stages == {"inbound_only": 1, "route_selected": 1, "model_activity": 1,
                      "model_error": 1, "reply_prepared": 1, "delivery_failed": 1}
    assert private not in json.dumps([counts, stages])
    assert counts == health.reply_counts(health.trace_rows(tmp_path), now)
    assert sum(health.reply_report(tmp_path, start + 180_000)[1].values()) == 1
    assert not any(health.reply_report(tmp_path, start + 7_200_001)[1].values())


def test_reply_stage_uses_latest_observation_with_stable_ties(health, tmp_path):
    rows = [
        (100, "inbound", None), (99, "reply", None),
        (104, "model-call", "MODEL_UNAVAILABLE"), (105, "model", None),
        (105, "reply", None), (99, "delivery", None),
    ]
    path = tmp_path / "exchanges.jsonl"
    for sequence in [rows, list(reversed(rows))]:
        path.write_text("".join(json.dumps(dict(at=at, exchange="turn", event=event, error=error))
                                + "\n" for at, event, error in sequence)
                        + '{"at":106,"exchange":"turn","event":"delivery"}')
        path.chmod(0o600)
        counts, stages, _ = health.reply_report(tmp_path, 200_000)
        assert counts["unconfirmed_replies"] == stages["reply_prepared"] == 1
        assert sum(stages.values()) == 1
        with path.open("a") as stream:
            stream.write("\n")
        counts, stages, _ = health.reply_report(tmp_path, 200_000)
        assert not any(counts.values()) and not any(stages.values())


def test_reply_stage_overflow_and_malformed_metadata_preserve_alerts(health, tmp_path, monkeypatch):
    path = tmp_path / "exchanges.jsonl"
    monkeypatch.setattr(health, "STAGE_LIMIT", 1)
    for extra in [dict(at=5, exchange="other"), dict(at=True, exchange="a"),
                  dict(at=201_000, exchange="a"), dict(at=20, exchange=None)]:
        rows = [dict(at=1, exchange="a", event="inbound"),
                dict(at=2, exchange="a", event="reply"), dict(event="model", **extra)]
        path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        path.chmod(0o600)
        counts, stages, _ = health.reply_report(tmp_path, 200_000)
        assert counts == {"unconfirmed_replies": 1, "failed_replies": 0}
        assert stages is None
    path.write_text("invalid\n")
    with pytest.raises(ValueError):
        health.reply_report(tmp_path, 200_000)



@pytest.mark.parametrize("record,healthy,stage", [
    (None, True, None),
    ("reply", False, "reply_prepared"),
    ("delivery", True, None),
    ("conflict", False, None),
])
def test_transport_stage_detail_does_not_change_health(health, tmp_path, monkeypatch, record, healthy, stage):
    home = tmp_path / ".openclaw"
    directory = home / "logs/conductor"
    directory.mkdir(parents=True)
    (home / "openclaw.json").write_text('{"gateway": {}}')
    path = directory / "exchanges.jsonl"
    now = 2_000_000
    if record:
        events = [dict(at=now - 180_001, exchange="private-id", event="inbound"),
                  dict(at=now, exchange="private-id", event=record)]
        if record == "conflict":
            events[1].update(event="delivery", at=now - 100)
            events.append(dict(at=now - 10, exchange="private-id", event="inbound"))
        path.write_text("".join(json.dumps(row) + "\n" for row in events))
        path.chmod(0o600)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(health.time, "time", lambda: now / 1000)
    monkeypatch.setattr(health, "invocation_id", lambda: "a" * 32)
    monkeypatch.setattr(health, "command", lambda *args: "active")
    monkeypatch.setattr(health, "probe_ready", lambda cfg: True)
    for name in ("policy_checks", "startup_checks", "live_transport", "queue_counts", "pending_counts"):
        monkeypatch.setattr(health, name, lambda *args: {})
    connect = sqlite3.connect
    monkeypatch.setattr(health.sqlite3, "connect", lambda *a, **kw: connect(":memory:"))
    assert "reply_stages" not in health.check()
    result = health.check(transport=True)
    assert result["ok"] is healthy
    assert result["checks"]["reply_trace_readable"]
    if record == "conflict":
        assert result["reply_stage_status"] == "ambiguous_inbound"
        assert result["reply_stages"] is None
        assert not result["checks"]["reply_exchange_consistent"]
        assert result["failed_replies"] == result["unconfirmed_replies"] == 0
    else:
        assert result["reply_stage_status"] == "complete"
        assert sum(result["reply_stages"].values()) == int(bool(stage))
    if stage:
        assert result["reply_stages"][stage] == 1
    assert "private-id" not in json.dumps(result)



def test_reply_stage_repeated_id_with_distinct_starts_is_ambiguous(health, tmp_path):
    path = tmp_path / "exchanges.jsonl"
    path.touch(mode=0o600)
    for other, expected in [(100, "complete"), (300, "ambiguous_inbound")]:
        rows = [(other, "inbound"), (100, "inbound"), (200, "delivery")]
        path.write_text("".join(json.dumps(dict(at=at, event=e, exchange="same")) + "\n"
                                for at, e in rows))
        result = health.reply_report(tmp_path, 200_000)
        assert result[2] == expected
        assert result[0] == health.reply_counts(health.trace_rows(tmp_path), 200_000)
        assert (result[1] is None) == (expected != "complete")


def test_reply_stage_detail_cap_is_explicit_and_keeps_legacy_alert(health, tmp_path):
    path = tmp_path / "exchanges.jsonl"
    path.touch(mode=0o600)
    with path.open("w") as f:
        f.write('{"at":1,"event":"inbound","exchange":"owner"}\n')
        for i in range(health.STAGE_LIMIT + 1):
            f.write(json.dumps(dict(event="model", at=5, exchange=str(i))) + "\n")
    result = health.reply_report(tmp_path, 200_000)
    assert result[0]["unconfirmed_replies"] == 1
    assert result[1:] == (None, "capped")


def test_reply_stage_oversized_file_is_never_silently_truncated(health, tmp_path):
    path = tmp_path / "exchanges.jsonl"
    path.touch(mode=0o600)
    path.write_text('{"at":1,"exchange":"a","event":"inbound"}\n' + " " * (1024 * 1024)
                    + '{"at":2,"exchange":"a","event":"delivery"}\n')
    with pytest.raises(ValueError, match="Invalid exchange trace"):
        health.reply_report(tmp_path, 200_000)
