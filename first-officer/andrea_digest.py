"""Prepare local morning plans and evening proof from recorded Captain project status."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import runpy
import stat
import sys
import tempfile
from zoneinfo import ZoneInfo


CENTRAL = ZoneInfo("America/Chicago")
INTEGRATION = "rupret007/cursor-openclaw-integration"
TITLES = {"morning": "Morning plan", "evening": "Evening proof"}
# Use the same snapshot validator as the broker, without opening Captain state.
validate_snapshot = runpy.run_path(
    str(Path(__file__).resolve().parent / "segment1/captain-state.py")
)["validate_project_snapshot"]


class ObservationTimeError(ValueError):
    """A fixed, user-facing explanation for a mismatched observation."""


def render(kind, receipt):
    """Return the full deduplication SHA and a short, evidence-only text."""
    if not isinstance(receipt, dict) or type(receipt.get("observed")) is not int:
        raise ValueError("Missing observation time")
    observed = datetime.fromtimestamp(receipt["observed"], CENTRAL)
    if receipt.get("date") != observed.date().isoformat():
        raise ObservationTimeError("Observation date does not match Central time.")
    if kind == "morning" and observed.hour >= 12:
        raise ObservationTimeError("Morning plans need a reading from before noon CT.")
    # Match the start of the overnight window in segment1/project-brief.mjs.
    if kind == "evening" and observed.hour < 18:
        raise ObservationTimeError("Evening proof needs a reading from 6 PM CT or later.")
    stamp = observed.strftime("%b %-d, %Y · %-I:%M %p CT")
    raw_projects = receipt.get("projects")
    if raw_projects == [] and receipt.get("recommended") is None:
        # An empty day is valid evidence: report the gap without inventing work.
        return f"empty-{receipt['date']}", (
            f"{TITLES[kind]} · {stamp}\n"
            "No Integration work recorded for this day.\n")
    projects, _ = validate_snapshot({
        "projects": raw_projects, "recommended": receipt.get("recommended"),
    })
    project = next((p for p in projects if p["repository"] == INTEGRATION), None)
    if not project or "head" not in project:
        raise ValueError("Missing Integration commit")

    head = project["head"]
    ci = project["ci"]
    if ci == "changed":
        result, plan = "Head changed during CI lookup", "Refresh the commit and checks before review."
    elif project["action"] == "refresh" or ci not in ("passing", "failing", "pending"):
        result, plan = "CI unverified", "Refresh the commit and checks before review."
    elif ci == "pending":
        result, plan = "CI pending", "Wait for CI before reviewing the patch."
    elif ci == "failing":
        result, plan = "CI failed", "Start with the failing checks, then rerun them after the fix."
    else:
        result, plan = "CI passed", "Check the patch against the issue’s acceptance criteria."

    detail = plan if kind == "morning" else "Merge and deployment are unverified."
    return head, (f"{TITLES[kind]} · {stamp}\n"
                  f"Integration #{project['issue']} · {head[:8]} · {result}.\n"
                  f"{detail}\n")


def _central_reading(kind, record):
    """Return the Central observation time of a record taken in its own window."""
    if not isinstance(record, dict) or type(record.get("observed")) is not int:
        raise ValueError("Missing observation time")
    observed = datetime.fromtimestamp(record["observed"], CENTRAL)
    if record.get("date") != observed.date().isoformat():
        raise ObservationTimeError("Observation date does not match Central time.")
    if kind == "morning" and observed.hour >= 12:
        raise ObservationTimeError("Morning plans need a reading from before noon CT.")
    # Match the start of the overnight window in segment1/project-brief.mjs.
    if kind == "evening" and observed.hour < 18:
        raise ObservationTimeError("Evening proof needs a reading from 6 PM CT or later.")
    return observed


def _one_line(value, what):
    """Return a single bounded line, so no task can forge a digest section."""
    if not isinstance(value, str) or not value.split():
        raise ValueError(f"Missing {what}")
    text = " ".join(value.split())
    return text if len(text) <= 200 else text[:199] + "…"


def planned_versus_done(plan, evening):
    """Split one morning's plan into work still open and work finished that evening.

    A completion counts only when it names a task from that morning's plan and
    carries its own evidence. The plan's wording is never replaced by the
    evening record, and each planned task appears in exactly one section.
    """
    planned_at = _central_reading("morning", plan)
    finished_at = _central_reading("evening", evening)
    if planned_at.date() != finished_at.date():
        raise ObservationTimeError("Morning plan and evening record are for different days.")

    tasks = plan.get("tasks")
    if not isinstance(tasks, list):
        raise ValueError("Missing planned tasks")
    ordered = {}
    for task in tasks:
        if not isinstance(task, dict) or not isinstance(task.get("id"), str) or not task["id"]:
            raise ValueError("Every planned task needs an id")
        if task["id"] in ordered:
            raise ValueError("Duplicate planned task id")
        ordered[task["id"]] = _one_line(task.get("text"), "planned task text")

    records = evening.get("completed")
    if not isinstance(records, list):
        raise ValueError("Missing completion records")
    evidence = {}
    not_counted = 0
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Every completion record must be an object")
        ident = record.get("id")
        proof = record.get("evidence")
        if (isinstance(ident, str) and ident in ordered and ident not in evidence
                and isinstance(proof, str) and proof.split()):
            evidence[ident] = _one_line(proof, "completion evidence")
        else:
            not_counted += 1

    done = [(text, evidence[ident]) for ident, text in ordered.items() if ident in evidence]
    still_open = [text for ident, text in ordered.items() if ident not in evidence]
    lines = [f"Planned vs done · {planned_at.strftime('%b %-d, %Y')}",
             f"Planned this morning: {len(ordered)}",
             f"Done this evening: {len(done)}"]
    if still_open:
        lines.append(f"Still open from this morning ({len(still_open)}):")
        lines.extend(f"- {text}" for text in still_open)
    else:
        lines.append("Still open from this morning: none.")
    if done:
        lines.append(f"Done this evening ({len(done)}):")
        lines.extend(f"- {text} · {proof}" for text, proof in done)
    else:
        lines.append("Done this evening: none.")
    if not_counted:
        lines.append(f"Evening records not counted: {not_counted}.")
    return {"planned": len(ordered), "done": done, "open": still_open,
            "not_counted": not_counted, "text": "\n".join(lines) + "\n"}


def save_once(target, text):
    """Publish a complete owner-only file without replacing a concurrent writer."""
    target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target.parent) as staged:
        staged.write(text)
        staged.flush()
        os.fsync(staged.fileno())
        try:
            os.link(staged.name, target)
        except FileExistsError:
            return False
    return True


def main(argv=None, *, now=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=TITLES)
    parser.add_argument("status", type=Path, help="Recorded Captain project receipt (JSON)")
    parser.add_argument("--out-dir", required=True, type=Path, help="Local digest directory")
    parser.add_argument("--dry-run", action="store_true", help="Preview without writing anything")
    args = parser.parse_args(argv)
    try:
        receipt = json.loads(args.status.read_text(encoding="utf-8"))
        head, text = render(args.kind, receipt)
    except ObservationTimeError as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        print("Need a valid recorded Integration status with commit and CI evidence.", file=sys.stderr)
        return 1

    target = args.out_dir / f"{args.kind}-{head}.txt"
    try:
        if target.is_symlink() or target.parent.is_symlink():
            raise OSError("Unexpected link in digest path")
        if target.exists() or (not args.dry_run and not save_once(target, text)):
            info = target.lstat()
            if (not stat.S_ISREG(info.st_mode) or not info.st_size
                    or info.st_uid != os.getuid() or info.st_mode & 0o077):
                raise OSError("Unexpected digest file")
            if args.dry_run:
                print(text, end="")
                print("Preview only. Saved file unchanged for this commit. Nothing sent.")
            else:
                print("Already saved for this commit. Nothing sent.")
            return 0
    except OSError:
        print("Could not save the local digest.", file=sys.stderr)
        return 1

    if args.dry_run:
        print(text, end="")
    else:
        print(f"Saved {target} locally. Nothing sent.")
    local = datetime.now(CENTRAL) if now is None else now.astimezone(CENTRAL)
    if 7 <= local.hour < 22:
        print("Would push only with Jeff’s approval. Preview only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
