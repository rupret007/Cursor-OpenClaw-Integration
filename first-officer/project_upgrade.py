"""Read-only checks for the single reviewed December project-reader upgrade."""
import argparse
from contextlib import closing
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time

import andrea_health as health
from install import STORE
from stage import PROJECT_PRIOR, PROJECT_TARGET, verify_inventory


def check_pair(old, new):
    verify_inventory(old, PROJECT_PRIOR)
    verify_inventory(new, PROJECT_TARGET)
    for name in ("first-officer-exec-guard.mjs", "first-officer-conductor.mjs", "telegram-replies.mjs",
                 "round6/runtime/first-officer-conductor.mjs", "round6/runtime/andrea.mjs",
                 "round6/runtime/segment1/andrea-ssh.mjs", "round6/runtime/segment1/andrea-mac.mjs"):
        if (old / name).read_bytes() != (new / name).read_bytes():
            raise ValueError("The project update changed a protected entry point")


def idle(home):
    # Even recent work inside the normal grace period must finish before stopping.
    with closing(sqlite3.connect((home / "state/openclaw.sqlite").as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        if any(health.queue_counts(db, 2**62).values()):
            return False
    path = home / "agents/main/agent/openclaw-agent.sqlite"
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=2)) as db:
        return not any(health.pending_counts(db, 2**62).values())


def transport(home, *, after=False, restored=False):
    invocation = health.invocation_id()
    expected = PROJECT_TARGET if after else PROJECT_PRIOR
    root = STORE / f"first-officer-{expected}"
    pins = [str(root / "first-officer-exec-guard.mjs"), str(root / "round6/runtime/first-officer-conductor.mjs")]
    deadline = time.monotonic() + (90 if after or restored else 50)
    while time.monotonic() < deadline:
        cfg = json.loads((home / "openclaw.json").read_bytes())
        if cfg["plugins"]["load"]["paths"] != pins or health.invocation_id() != invocation:
            return False
        if after and not cfg["agents"]["defaults"].get("userTimezone"):
            return False
        report = health.check(transport=True)
        if report["ok"] and (restored or (report["quota"] == "fresh" and (after or idle(home)))):
            return health.invocation_id() == invocation and time.monotonic() < deadline
        failures = ("failed_replies", "unconfirmed_replies", "stalled_inbound",
                    "stalled_outbound", "stalled_session_inputs")
        if not (after or restored) or any(report.get(k) for k in failures):
            return False
        time.sleep(3)
    return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("check", choices=("bundle", "before", "after", "restored"))
    parser.add_argument("path", nargs="?", type=Path)
    args = parser.parse_args()
    if args.check == "bundle":
        if not args.path:
            return 1
        check_pair(STORE / f"first-officer-{PROJECT_PRIOR}", args.path)
        # Only consult the fixed read-only project API. Never contact Messages.
        subprocess.run(["node", "--input-type=module", "-", str(args.path)], check=True, timeout=25,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
                       input="""
import {pathToFileURL} from 'node:url';
const base = pathToFileURL(process.argv[2] + '/round6/runtime/segment1/');
const {readIntegrationProgress} = await import(new URL('tools.mjs', base));
const {createProgressReport} = await import(new URL('project-brief.mjs', base));
const report = createProgressReport({read: readIntegrationProgress, timezone: () => 'America/Chicago'});
const out = await report.run({period: 'today'}, {owner: 'fixture', ctx: {}, signal: AbortSignal.timeout(18000)});
if (!out.includes('Partial coverage.') || !out.includes('Live status is unverified.')) process.exit(1);
""")
        return 0
    return 0 if transport(Path.home() / ".openclaw", after=args.check == "after", restored=args.check == "restored") else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # A failed operator probe must not expose private runtime data.
        sys.exit("The project upgrade check failed")
