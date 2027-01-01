"""Prepare local morning plans and evening proof from recorded Captain project status."""

import argparse
from datetime import datetime
import json
import os
from pathlib import Path
import re
import runpy
import stat
import sys
import tempfile
import unicodedata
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


def mentions_consoleiq(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    return "consoleiq" in re.sub(r"[^a-z]", "", normalized)


def is_consoleiq_work(record, description):
    repository = record.get("repository")
    return mentions_consoleiq(description) or (
        isinstance(repository, str) and mentions_consoleiq(repository)
    )


def completion_section(records, *, consoleiq_count=0):
    """Return completed work in a stable order, including equal timestamps."""
    if not isinstance(records, list):
        raise ValueError("Invalid completions")
    rows = []
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid completion")
        repository = record.get("repository")
        if (not isinstance(repository, str)
                or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}/"
                                    r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}", repository)):
            raise ValueError("Invalid completion repository")
        issue = record.get("issue")
        if issue is not None and (type(issue) is not int or issue <= 0):
            raise ValueError("Invalid completion issue")
        summary = record.get("summary")
        if not isinstance(summary, str):
            raise ValueError("Invalid completion summary")
        summary = " ".join(summary.split())
        if not summary or len(summary) > 200:
            raise ValueError("Invalid completion summary")
        completed = record.get("completed")
        if type(completed) is not int or completed < 0:
            raise ValueError("Invalid completion time")
        if is_consoleiq_work(record, summary):
            consoleiq_count += 1
            continue
        rows.append((completed, repository, issue or 0, summary))
    rows.sort()
    grouped = {}
    for completed, repository, issue, summary in rows:
        grouped.setdefault(repository, []).append((completed, issue, summary))
    lines = []
    if consoleiq_count:
        lines.append(f"ConsoleIQ · {consoleiq_count} completed")
    for repository in sorted(grouped):
        lines.append(f"Completed · {repository}")
        for completed, issue, summary in grouped[repository]:
            stamp = datetime.fromtimestamp(completed, CENTRAL).strftime("%-I:%M %p CT")
            ref = f"#{issue} · " if issue else ""
            lines.append(f"- {stamp} · {ref}{summary}")
    return "\n".join(lines) + ("\n" if lines else "")


def completed_tasks(records):
    """Return visible titles and the ConsoleIQ count, excluding cancelled tasks."""
    if not isinstance(records, list) or len(records) > 100:
        raise ValueError("Invalid task list")
    completed = []
    consoleiq_count = 0
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid task record")
        title, status = record.get("title"), record.get("status")
        if type(title) is not str or type(status) is not str:
            raise ValueError("Invalid task record")
        title = " ".join(title.split())
        if not title or len(title) > 200:
            raise ValueError("Invalid task title")
        if status not in ("completed", "cancelled"):
            raise ValueError("Invalid task status")
        if status == "cancelled":
            continue
        if is_consoleiq_work(record, title):
            consoleiq_count += 1
        else:
            completed.append(title)
    return completed, consoleiq_count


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
    text = (f"{TITLES[kind]} · {stamp}\n"
            f"Integration #{project['issue']} · {head[:8]} · {result}.\n"
            f"{detail}\n")
    if kind == "evening":
        completed, consoleiq_count = completed_tasks(receipt.get("tasks", []))
        records = receipt.get("completions")
        text += completion_section(records if records is not None else [],
                                   consoleiq_count=consoleiq_count)
        if completed:
            text += "Completed:\n" + "".join(f"- {title}\n" for title in completed)
    return head, text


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
