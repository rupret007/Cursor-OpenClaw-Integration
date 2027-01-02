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
from zoneinfo import ZoneInfo


CENTRAL = ZoneInfo("America/Chicago")
INTEGRATION = "rupret007/cursor-openclaw-integration"
TITLES = {"morning": "Morning plan", "evening": "Evening proof"}
COMPLETION_REPOSITORY = re.compile(r"[a-z0-9][a-z0-9_.-]{0,99}/[a-z0-9_-][a-z0-9_.-]{0,99}")
# Use the same snapshot validator as the broker, without opening Captain state.
validate_snapshot = runpy.run_path(
    str(Path(__file__).resolve().parent / "segment1/captain-state.py")
)["validate_project_snapshot"]


class ObservationTimeError(ValueError):
    """A fixed, user-facing explanation for a mismatched observation."""


def completion_epoch(value):
    """Return seconds since the epoch for an int or offset-qualified ISO time."""
    if type(value) is int:
        return value
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    try:
        return int(parsed.timestamp())
    except (OSError, OverflowError, ValueError):
        return None


def completion_text(record, field, limit):
    value = record.get(field)
    if not isinstance(value, str):
        raise ValueError("Invalid completion record")
    text = " ".join(value.split())
    if not text or len(text) > limit:
        raise ValueError("Invalid completion record")
    return text


def is_consoleiq(repository):
    return isinstance(repository, str) and "consoleiq" in re.sub(r"[-_.]", "", repository)


def completed_groups(records, day):
    """Group this Central day's timed completions and keep the latest title per task ID.

    Only Integration title revisions keep their details. ConsoleIQ stays a count.
    """
    if records is None:
        return {}, 0
    if not isinstance(records, list) or len(records) > 100:
        raise ValueError("Invalid completion records")
    groups = {}
    revisions = {}
    consoleiq_count = 0
    consoleiq_ids = set()
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid completion record")
        if "id" in record or "title" in record:
            if (not {"id", "title"} <= record.keys() <= {"repository", "id", "title"}
                    or ("repository" in record and not isinstance(record["repository"], str))):
                raise ValueError("Invalid completion record")
            task_id = completion_text(record, "id", 64)
            title = completion_text(record, "title", 200)
            repository = record.get("repository")
            if repository == INTEGRATION:
                # Reserve the first-seen position; the entry is added after the loop.
                groups.setdefault(INTEGRATION, [])
                revisions[task_id] = title
            elif is_consoleiq(repository):
                # Reserve the first-seen position without storing any task details.
                groups.setdefault("ConsoleIQ", [])
                consoleiq_ids.add(task_id)
            continue
        if (not {"repository", "summary", "completed"} <= record.keys()
                or not record.keys() <= {"repository", "issue", "summary", "completed"}
                or not isinstance(record["repository"], str)
                or not COMPLETION_REPOSITORY.fullmatch(record["repository"])
                or not isinstance(record["summary"], str)
                or completion_epoch(record["completed"]) is None
                or ("issue" in record and (type(record["issue"]) is not int
                                           or not 1 <= record["issue"] <= 99_999_999))):
            raise ValueError("Invalid completion record")
        summary = " ".join(record["summary"].split())
        if not 1 <= len(summary) <= 200:
            raise ValueError("Invalid completion summary")
        finished_epoch = completion_epoch(record["completed"])
        try:
            finished = datetime.fromtimestamp(finished_epoch, CENTRAL)
        except (OSError, OverflowError, ValueError):
            raise ValueError("Invalid completion time") from None
        if finished.date().isoformat() != day:
            continue
        repository = record["repository"]
        if is_consoleiq(repository):
            # Reserve the first-seen position without storing any task details.
            groups.setdefault("ConsoleIQ", [])
            consoleiq_count += 1
            continue
        issue = f"#{record['issue']} · " if "issue" in record else ""
        groups.setdefault(repository, []).append(
            (finished_epoch, f"{finished.strftime('%-I:%M %p CT')} · {issue}{summary}"))
    if revisions:
        # Untimed title revisions follow the timestamped work in their project.
        groups[INTEGRATION].extend(
            (float("inf"), f"{task_id} · {title}") for task_id, title in revisions.items())
    return groups, consoleiq_count + len(consoleiq_ids)


def completed_sections(groups, consoleiq_count):
    """Render one section per project; ConsoleIQ shows only its task count."""
    if consoleiq_count:
        unit = "task" if consoleiq_count == 1 else "tasks"
        groups.setdefault("ConsoleIQ", []).append((0, f"{consoleiq_count} {unit}"))
    return [f"Completed · {repository}\n"
            + "".join(f"- {item}\n" for _, item in sorted(items, key=lambda item: item[0]))
            for repository, items in groups.items()]


def finished_tasks(receipt):
    """Return finished Integration task titles and the ConsoleIQ count; open and cancelled work stays out."""
    records = receipt.get("tasks")
    if records is None:
        return [], 0
    if not isinstance(records, list) or len(records) > 100:
        raise ValueError("Invalid task list")
    projects = receipt.get("projects")
    titles = []
    consoleiq_count = 0
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid task record")
        title, status = record.get("title"), record.get("status")
        if type(title) is not str or type(status) is not str:
            raise ValueError("Invalid task record")
        title = " ".join(title.split())
        if not title or len(title) > 120:
            raise ValueError("Invalid task title")
        if status not in ("active", "finished", "completed", "cancelled"):
            raise ValueError("Invalid task status")
        if status not in ("finished", "completed"):
            continue
        repository = record.get("repository")
        # Legacy title/status pairs inherit the sole recorded project, never a mixed snapshot.
        if record.keys() == {"title", "status"} and isinstance(projects, list) and len(projects) == 1:
            repository = projects[0]["repository"]
        if repository == INTEGRATION:
            titles.append(title)
        elif is_consoleiq(repository):
            consoleiq_count += 1
    return titles, consoleiq_count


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
    # Invalid completions must fail even on an empty day, so check them before anything else.
    groups, consoleiq_count = (completed_groups(receipt.get("completions"), receipt["date"])
                              if kind == "evening" else ({}, 0))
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
        completed, consoleiq_tasks = finished_tasks(receipt)
        if completed:
            text += "Completed:\n" + "".join(f"- {title}\n" for title in completed)
        text += "".join(completed_sections(groups, consoleiq_count + consoleiq_tasks))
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
