#!/usr/bin/env python3
"""Read-only bobserver check. Only fixed labels and counts may reach stdout."""

from contextlib import closing
import argparse
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import time

from install import FAST_MODEL, PLUGIN, PRO_PROFILE, SERVICE, STORE, probe_ready
from telegram_owner import private_owner


def policy_checks(cfg):
    agents = cfg["agents"]
    defaults = agents["defaults"]
    main = agents["entries"]["main"]
    conductor = cfg["plugins"]["entries"][PLUGIN]
    model = {"primary": FAST_MODEL, "fallbacks": []}
    return {
        "model": defaults["model"] == model and main.get("model", model) == model
                 and defaults["modelPolicy"]["allow"] == [FAST_MODEL],
        "profile": cfg["auth"]["order"]["openai"] == [PRO_PROFILE],
        "reasoning": main["thinkingDefault"] == "low",
        "plugin": conductor["enabled"] is True and conductor["llm"] == {
            "allowModelOverride": True, "allowedModels": [FAST_MODEL],
            "allowedCompletionModels": [FAST_MODEL]},
        "private": bool(private_owner(cfg)),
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
    # journalctl emits these records in order. A stop supersedes a start,
    # even when systemd did not restart the gateway itself.
    root = None
    model_ok = polling = False
    for line in log.splitlines():
        message = re.sub(r"^\d{4}-\d\d-\d\dT\S+ ", "", line)
        if message.startswith("First Officer installation verified "):
            pin = message.removeprefix("First Officer installation verified ")
            root = STORE / ("first-officer-" + pin) if re.fullmatch("[a-f0-9]{64}", pin) else None
        elif message.removeprefix("[gateway] ").startswith("agent model:"):
            model_ok = message.removeprefix("[gateway] ").startswith(f"agent model: {FAST_MODEL} (thinking=low,")
        else:
            event = re.sub(r"^\[telegram\]\s*(?:\[diag\]\s*)?", "", message)
            if event.lower().startswith("isolated polling ingress "):
                polling = event == "isolated polling ingress started account=default"
    return {
        "verified_bundle": bool(root) and paths == [
            str(root / "first-officer-exec-guard.mjs"),
            str(root / "round6/runtime/first-officer-conductor.mjs")],
        "runtime_model": model_ok,
        "polling_started": polling,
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


def invocation_id():
    invocation = command("systemctl", "--user", "show", SERVICE, "-p", "InvocationID", "--value").strip()
    if not re.fullmatch("[a-f0-9]{32}", invocation):
        raise ValueError("No current invocation")
    return invocation


# Timing is evidence of progress only. Neither an attempt nor a prepared
# payload confirms delivery. Equal timestamps use this fixed precedence.
STAGE_LIMIT = 4096
STAGES = ("inbound_only", "route_selected", "model_activity",
          "model_error", "reply_prepared", "delivery_failed")


def trace_rows(directory, *, progress=None):
    # Follow the conductor's four-file rotation. Only retain correlation metadata.
    for suffix in ("", ".1", ".2", ".3"):
        path = directory / ("exchanges.jsonl" + suffix)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            continue  # No model turns yet, or unused rotation.
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o077 or info.st_size > 1024 * 1024):
                raise ValueError("Invalid exchange trace")
            data = stream.read(info.st_size)
            if len(data) != info.st_size:
                raise ValueError("Incomplete exchange trace")
            for line in data.split(b"\n")[:-1]:
                row = json.loads(line)
                event = row.get("event")
                if event in ("inbound", "delivery"):
                    yield row["at"], row["exchange"], event, row.get("error")
                elif progress is not None and event in ("model-route", "model", "model-call", "reply"):
                    progress(row.get("at"), row.get("exchange"), event, row.get("error") is not None)


def _summarize_replies(rows, now_ms, latest=None, status="complete"):
    """Only a matched final send can clear an admitted owner exchange."""
    starts = {}
    delivered = {}
    failed = {}
    for stamp, key, event, error in rows:
        if type(stamp) is not int or stamp > now_ms or not isinstance(key, str) or not key:
            raise ValueError("Invalid exchange metadata")
        if now_ms - stamp > 7_200_000:
            continue
        if event == "inbound":
            if key in starts and starts[key] != stamp:
                status = "ambiguous_inbound"
            starts[key] = min(starts.get(key, stamp), stamp)
        elif event == "delivery":
            receipts = failed if error is not None else delivered
            receipts[key] = max(receipts.get(key, stamp), stamp)
    counts = {"unconfirmed_replies": 0, "failed_replies": 0}
    stages = dict.fromkeys(STAGES, 0) if latest is not None and status == "complete" else None
    for key, start in starts.items():
        if delivered.get(key, -1) >= start:
            continue
        if failed.get(key, -1) >= start:
            counts["failed_replies"] += 1
            if stages is not None:
                stages["delivery_failed"] += 1
        elif now_ms - start > 180_000:
            counts["unconfirmed_replies"] += 1
            if stages is not None:
                at, index = latest.get(key, (-1, 0))
                stages[STAGES[index if at >= start else 0]] += 1
    return counts, stages, status


def reply_counts(rows, now_ms):
    return _summarize_replies(rows, now_ms)[0]


def reply_report(directory, now_ms=None):
    """One trace snapshot. Only aggregate counts and fixed labels leave this function."""
    latest = {}
    status = "complete"

    def observe(at, key, event, failed):
        nonlocal status
        if status != "complete":
            return
        if type(at) is not int or at < 0 or not isinstance(key, str) or not 0 < len(key) <= 128:
            status = "invalid_progress"
            return
        if key not in latest and len(latest) >= STAGE_LIMIT:
            status = "capped"
            return
        if event == "reply":
            stage = "reply_prepared"
        elif event == "model-route":
            stage = "route_selected"
        else:
            stage = "model_error" if failed else "model_activity"
        latest[key] = max(latest.get(key, (-1, 0)), (at, STAGES.index(stage)))

    rows = list(trace_rows(directory, progress=observe))
    # Clock after snapshot to avoid flagging a concurrent append as future data.
    if now_ms is None:
        now_ms = int(time.time() * 1000)
    if any(at > now_ms for at, _ in latest.values()):
        status = "invalid_progress"
    return _summarize_replies(rows, now_ms, latest, status)


def reply_activity(account, now_ms):
    # Direct handlers can bypass the trace. Channel activity is only a hint.
    inbound = account.get("lastInboundAt")
    outbound = account.get("lastOutboundAt")
    started = account.get("lastStartAt")
    if inbound is None:
        return True
    if type(inbound) is not int or not 0 < inbound <= now_ms or type(started) is not int:
        return False
    return (inbound < started or now_ms - inbound <= 180_000
            or (type(outbound) is int and inbound <= outbound <= now_ms))


def transport_checks(status, now_ms):
    """Only a successful polling cycle advances the idle transport timestamp."""
    accounts = status["channelAccounts"]["telegram"]
    if not isinstance(accounts, list) or len(accounts) != 1:
        raise ValueError("Expected one Telegram account")
    account = accounts[0]
    started = account.get("lastStartAt")
    activity = account.get("lastTransportActivityAt")
    return {
        "telegram_reply_activity": reply_activity(account, now_ms),
        "telegram_connected": (
            account.get("accountId") == "default"
            and account.get("mode") == "polling"
            and account.get("lifecycle") == "ready"
            and all(account.get(key) is True for key in ("enabled", "configured", "running", "connected"))
        ),
        "telegram_fresh": (
            type(started) is int and type(activity) is int
            and 0 < started <= activity <= now_ms and now_ms - activity <= 180_000
        ),
    }


def live_transport(gateway):
    """Read recorded channel status locally. Never launch getUpdates or use --probe."""
    try:
        if gateway.get("mode") != "local":
            raise ValueError("Local gateway required")
        home = Path.home()
        node = home / ".local/node24/bin"
        # Only the native CLI gets the existing gateway credential from systemd.
        # Use a fixed RPC and discard stderr. Never log the raw status document.
        result = subprocess.run([
            "systemd-run", "--user", "--quiet", "--wait", "--collect", "--pipe",
            "-p", f"EnvironmentFile={home}/.config/openclaw-firstofficer/gateway-token.env",
            "-p", "NoNewPrivileges=yes", "-p", "RuntimeMaxSec=15s",
            f"--setenv=PATH={node}:/usr/bin:/bin", str(node / "openclaw"),
            "gateway", "call", "channels.status", "--json", "--timeout", "6000",
        ], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
           check=True, timeout=18)
        checks = transport_checks(json.loads(result.stdout), int(time.time() * 1000))
        return {"telegram_status_available": True, **checks}
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.SubprocessError):
        return {"telegram_status_available": False}


def quota_evidence(path=None, now_ms=None):
    """Return quota evidence health as {"label", "remaining"}. The label is
    one of missing, unreadable, exhausted, paidFallback, stale, or fresh.
    `remaining` is the reading's own `remaining` number when the file parsed
    as a number, else None; this never prints file contents or token
    material, only the two fields an operator needs."""
    target = Path(path) if path else Path.home() / ".local/state/openclaw-firstofficer/quota-evidence.json"
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    try:
        if target.is_symlink() or not target.exists():
            return {"label": "missing" if not target.exists() else "unreadable", "remaining": None}
        info = target.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size > 8192
                or info.st_size == 0 or stat.S_IMODE(info.st_mode) & 0o077):
            return {"label": "unreadable", "remaining": None}
        parsed = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError):
        return {"label": "unreadable", "remaining": None}
    if not isinstance(parsed, dict):
        return {"label": "unreadable", "remaining": None}
    observed = parsed.get("observed")
    remaining = parsed.get("remaining")
    expires = parsed.get("expiresAt")
    remaining_value = remaining if isinstance(remaining, (int, float)) and not isinstance(remaining, bool) else None
    paid_fallback = parsed.get("paidFallback")
    fallbacks = parsed.get("fallbacks")
    if paid_fallback is True:
        if not isinstance(fallbacks, list):
            return {"label": "unreadable", "remaining": None}
        return {"label": "paidFallback", "remaining": remaining_value}
    if paid_fallback is not False or fallbacks != []:
        return {"label": "unreadable", "remaining": None}
    if parsed.get("exhausted") is True or (isinstance(remaining, (int, float)) and remaining <= 0):
        return {"label": "exhausted", "remaining": remaining_value}
    if not isinstance(observed, int) or isinstance(observed, bool):
        return {"label": "unreadable", "remaining": None}
    if (isinstance(expires, int) and expires <= now_ms) or now_ms - observed > 10 * 60 * 1000:
        return {"label": "stale", "remaining": remaining_value}
    if parsed.get("profile") != "openai:jeff-pro" or parsed.get("model") != "openai/gpt-6-astra":
        return {"label": "unreadable", "remaining": None}
    return {"label": "fresh", "remaining": remaining_value}


def quota_label(path=None, now_ms=None):
    """Return just the quota evidence label. Kept for existing callers."""
    return quota_evidence(path, now_ms)["label"]


def check(*, transport=False):
    invocation = invocation_id()
    home = Path.home() / ".openclaw"
    config_path = home / "openclaw.json"
    snapshot = config_path.read_bytes()
    cfg = json.loads(snapshot)
    checks = policy_checks(cfg)
    checks["ready"] = probe_ready(cfg["gateway"])
    log = command("journalctl", "--user", "--no-pager", "-o", "cat",
                  "_SYSTEMD_INVOCATION_ID=" + invocation, "--grep",
                  "First Officer installation verified|agent model:|[Ii]solated polling ingress |Skipped restart resume")
    checks.update(startup_checks(cfg, log))
    database = home / "state/openclaw.sqlite"
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        counts = queue_counts(db, int(time.time() * 1000))
    agent_db = home / "agents/main/agent/openclaw-agent.sqlite"
    with closing(sqlite3.connect(agent_db.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        counts.update(pending_counts(db, int(time.time() * 1000)))
    details = {}
    if transport:
        checks.update(live_transport(cfg["gateway"]))
        try:
            replies, stages, status = reply_report(home / "logs/conductor")
            details.update(reply_stages=stages, reply_stage_status=status)
            checks["reply_exchange_consistent"] = status != "ambiguous_inbound"
            counts.update(replies)
            checks["reply_trace_readable"] = True
        except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError):
            checks["reply_trace_readable"] = False
    checks["active"] = command("systemctl", "--user", "is-active", SERVICE).strip() == "active"
    checks["consistent"] = invocation_id() == invocation and config_path.read_bytes() == snapshot
    quota = quota_evidence()
    return {"ok": all(checks.values()) and not any(counts.values()), "checks": checks,
            "resume_warning": "Skipped restart resume" in log,
            "quota": quota["label"], "quota_remaining": quota["remaining"], **counts, **details}


def main(*, transport=False):
    try:
        result = check(transport=transport)
    except (OSError, ValueError, KeyError, TypeError, AttributeError, sqlite3.Error, subprocess.SubprocessError):
        result = {"ok": False, "error": "health evidence unavailable"}
    print(json.dumps(result, sort_keys=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--transport", action="store_true", help="Check recorded Telegram poll freshness on bobserver")
    raise SystemExit(main(transport=parser.parse_args().transport))
