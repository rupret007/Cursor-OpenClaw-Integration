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


MAX_SUMMARY = 120


def _single_line(value, limit=None):
    """Accept only bounded, single-line text."""
    return (isinstance(value, str) and value.strip() and "\n" not in value
            and "\r" not in value and (limit is None or len(value) <= limit))


def _completion(record):
    """Validate one completion record and return its plain fields."""
    if not isinstance(record, dict):
        raise ValueError("Completion must be an object")
    repository = record.get("repository")
    if not _single_line(repository):
        raise ValueError("Completion project must be a single line")
    summary = record.get("summary")
    if not _single_line(summary, MAX_SUMMARY):
        raise ValueError("Completion summary must be a single bounded line")
    task_id = record.get("id")
    if task_id is not None and not _single_line(task_id):
        raise ValueError("Completion task id must be a single line")
    issue = record.get("issue")
    if issue is not None and (isinstance(issue, bool) or not isinstance(issue, int) or issue <= 0):
        raise ValueError("Completion issue must be a positive number")
    moved_from = record.get("moved_from")
    if moved_from is not None and not _single_line(moved_from):
        raise ValueError("Completion move source must be a single line")
    return {"repository": repository.strip(), "summary": summary.strip(),
            "id": task_id.strip() if task_id else None, "issue": issue,
            "moved_from": moved_from.strip() if moved_from else None}


def _track_key(item):
    """Identify a task across projects: its id, else its issue, else its summary."""
    if item["id"] is not None:
        return ("id", item["id"])
    if item["issue"] is not None:
        return ("issue", item["issue"])
    return ("summary", item["summary"])


def completed_sections(records):
    """Return completion entries, honouring tasks explicitly moved between projects."""
    if not isinstance(records, list):
        raise ValueError("Completions must be a list")
    entries = []
    homes = {}  # task key -> project the task was explicitly moved to
    for record in records:
        item = _completion(record)
        repository = item["repository"]
        key = _track_key(item)
        if item["moved_from"] is not None:
            # An explicit move: the task now lives at its destination project.
            source = item["moved_from"]
            existing = next((e for e in entries if e["key"] == key
                             and e["repository"] == source), None)
            if existing is None:
                existing = next((e for e in entries if e["key"] == key), None)
            homes[key] = repository
            if existing is None:
                entries.append({"repository": repository, "summary": item["summary"],
                                "id": item["id"], "issue": item["issue"], "key": key})
            else:
                existing.update(repository=repository, summary=item["summary"], issue=item["issue"])
            continue
        if homes.get(key, repository) != repository:
            continue  # The task was moved to another project already.
        existing = next((e for e in entries if e["key"] == key
                         and e["repository"] == repository), None)
        if existing is None:
            entries.append({"repository": repository, "summary": item["summary"],
                            "id": item["id"], "issue": item["issue"], "key": key})
        else:
            existing.update(summary=item["summary"], issue=item["issue"])
    return entries


def completion_lines(entries):
    """Render completion entries grouped by their current project."""
    groups = []
    for entry in entries:
        group = next((g for g in groups if g["repository"] == entry["repository"]), None)
        if group is None:
            group = {"repository": entry["repository"], "items": []}
            groups.append(group)
        group["items"].append(entry)
    lines = []
    for group in groups:
        lines.append(f"Completed · {group['repository']}")
        for item in group["items"]:
            issue = f" (#{item['issue']})" if item["issue"] else ""
            lines.append(f"- {item['summary']}{issue}")
    total = len(entries)
    lines.append(f"Total · {total} completion" + ("" if total == 1 else "s"))
    return lines


def completed_task_titles(records):
    """Return only completed task titles; cancelled tasks stay out of completed work."""
    if not isinstance(records, list) or len(records) > 100:
        raise ValueError("Invalid task list")
    completed = []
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
        if status == "completed":
            completed.append(title)
    return completed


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
    lines = [f"{TITLES[kind]} · {stamp}",
             f"Integration #{project['issue']} · {head[:8]} · {result}.",
             detail]
    if kind == "evening":
        if "tasks" in receipt:
            completed = completed_task_titles(receipt["tasks"])
            if completed:
                lines.append("Completed:")
                lines.extend(f"- {title}" for title in completed)
        entries = completed_sections(receipt.get("completions") or [])
        if entries:
            lines.extend(completion_lines(entries))
    return head, "\n".join(lines) + "\n"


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
