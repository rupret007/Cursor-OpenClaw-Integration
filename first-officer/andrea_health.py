#!/usr/bin/env python3
"""Read-only bobserver check. Only fixed labels and counts may reach stdout."""

from contextlib import closing
import json
from pathlib import Path
import re
import sqlite3
import subprocess
import time

from install import FAST_MODEL, PLUGIN, PRO_PROFILE, SERVICE, STORE, probe_ready


def policy_checks(cfg):
    agents = cfg["agents"]
    defaults = agents["defaults"]
    main = agents["entries"]["main"]
    conductor = cfg["plugins"]["entries"][PLUGIN]
    telegram = cfg["channels"]["telegram"]
    model = {"primary": FAST_MODEL, "fallbacks": []}
    return {
        "model": defaults["model"] == model and main.get("model", model) == model
                 and defaults["modelPolicy"]["allow"] == [FAST_MODEL],
        "profile": cfg["auth"]["order"]["openai"] == [PRO_PROFILE],
        "reasoning": main["thinkingDefault"] == "low",
        "plugin": conductor["enabled"] is True and conductor["llm"] == {
            "allowModelOverride": True, "allowedModels": [FAST_MODEL],
            "allowedCompletionModels": [FAST_MODEL]},
        "private": telegram["enabled"] is True and telegram["dmPolicy"] == "allowlist"
                   and telegram["groupPolicy"] == "disabled"
                   and isinstance(telegram["allowFrom"], list) and len(telegram["allowFrom"]) == 1
                   and bool(re.fullmatch(r"[1-9]\d*", str(telegram["allowFrom"][0]))),
    }


def queue_counts(db, now_ms):
    # Ignore work still within a normal turn budget. Never fetch chat payloads.
    cutoff = now_ms - 180_000
    inbound = db.execute(
        "SELECT count(*) FROM channel_ingress_events WHERE channel_id='telegram' "
        "AND status!='completed' AND (received_at < ? OR status='failed')", (cutoff,)
    ).fetchone()[0]
    outbound = db.execute(
        "SELECT count(*) FROM delivery_queue_entries WHERE channel='telegram' "
        "AND (enqueued_at < ? OR status='failed')", (cutoff,)
    ).fetchone()[0]
    return {"stalled_inbound": inbound, "stalled_outbound": outbound}


def startup_checks(cfg, log):
    paths = cfg["plugins"]["load"]["paths"]
    match = re.search(r"First Officer installation verified ([a-f0-9]{64})\b", log)
    root = STORE / ("first-officer-" + match[1]) if match else None
    return {
        "verified_bundle": bool(root) and paths == [
            str(root / "first-officer-exec-guard.mjs"),
            str(root / "round6/runtime/first-officer-conductor.mjs")],
        "runtime_model": f"agent model: {FAST_MODEL} (thinking=low," in log,
        "polling_started": "isolated polling ingress started account=default" in log,
    }


def pending_counts(db, now_ms):
    # A Telegram event can be complete while OpenClaw still holds a restart input.
    queued = db.execute(
        "SELECT count(*) FROM session_pending_inputs WHERE session_key='agent:main:main' "
        "AND state='queued' AND accepted_at < ?", (now_ms - 180_000,)
    ).fetchone()[0]
    orphaned = db.execute("""
        SELECT count(*) FROM session_nodes n, json_each(n.entry_json, '$.resumeAfterRestart.queuedInputIds') x
        WHERE n.session_key='agent:main:main' AND NOT EXISTS (
            SELECT 1 FROM session_pending_inputs p WHERE p.input_id=x.value AND p.state='queued'
            AND p.session_key=n.session_key AND p.session_id=n.current_session_id
        )
    """).fetchone()[0]
    return {"stalled_session_inputs": queued, "orphaned_resume_ids": orphaned}


def command(*args):
    return subprocess.run(args, capture_output=True, check=True, text=True, timeout=8).stdout


def check():
    home = Path.home() / ".openclaw"
    cfg = json.loads((home / "openclaw.json").read_bytes())
    checks = policy_checks(cfg)
    checks["ready"] = probe_ready(cfg["gateway"])
    checks["active"] = command("systemctl", "--user", "is-active", SERVICE).strip() == "active"
    invocation = command("systemctl", "--user", "show", SERVICE, "-p", "InvocationID", "--value").strip()
    if not re.fullmatch("[a-f0-9]{32}", invocation):
        raise ValueError("No current invocation")
    log = command("journalctl", "--user", "--no-pager", "-o", "cat",
                  "_SYSTEMD_INVOCATION_ID=" + invocation, "--grep",
                  "First Officer installation verified|agent model:|isolated polling ingress started|Skipped restart resume")
    checks.update(startup_checks(cfg, log))
    database = home / "state/openclaw.sqlite"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        counts = queue_counts(db, int(time.time() * 1000))
    agent_db = home / "agents/main/agent/openclaw-agent.sqlite"
    with closing(sqlite3.connect(agent_db.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        counts.update(pending_counts(db, int(time.time() * 1000)))
    return {"ok": all(checks.values()) and not any(counts.values()), "checks": checks,
            "resume_warning": "Skipped restart resume" in log, **counts}


def main():
    try:
        result = check()
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, subprocess.SubprocessError):
        result = {"ok": False, "error": "health evidence unavailable"}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
