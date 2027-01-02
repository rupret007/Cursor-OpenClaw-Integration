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
COMPLETION_REPOSITORY = re.compile(r"[a-z0-9][a-z0-9_.-]{0,99}/[a-z0-9_-][a-z0-9_.-]{0,99}")
# Use the same snapshot validator as the broker, without opening Captain state.
validate_snapshot = runpy.run_path(
    str(Path(__file__).resolve().parent / "segment1/captain-state.py")
)["validate_project_snapshot"]


class ObservationTimeError(ValueError):
    """A fixed, user-facing explanation for a mismatched observation."""


TASK_STATES = {
    "open": "open", "complete": "completed", "completed": "completed",
    "reopen": "reopened", "reopened": "reopened",
}


def counts_only(event, default_repository):
    # Only known Integration events can supply detail. Unknown metadata may
    # carry a different project scope, even when the visible text looks safe.
    if (event.keys() - {"task", "state", "at", "summary", "repository", "countsOnly"}
            or event.get("repository", default_repository) != INTEGRATION
            or event.get("countsOnly", False) is not False):
        return True
    for value in (event["task"], event.get("summary") or ""):
        normalized = unicodedata.normalize("NFKC", value).casefold()
        if "consoleiq" in re.sub("[^a-z]", "", normalized):
            return True
    return False


def task_key(task):
    # One task is one task however its id is cased or spaced.
    return "".join(unicodedata.normalize("NFKC", task).casefold().split())


def task_states(events, *, default_repository):
    """Return the total distinct tasks and only the details safe to display."""
    if not isinstance(events, list) or len(events) > 1000:
        raise ValueError("Events must be a bounded list")
    restricted = set()
    latest = {}
    ordered = []
    for event in events:
        if not isinstance(event, dict):
            raise ValueError("Each event must be an object")
        task, state, at = event.get("task"), event.get("state"), event.get("at")
        if (not isinstance(task, str) or not task.strip() or len(task) > 80
                or "\n" in task or "\r" in task):
            raise ValueError("Each event needs a bounded task id")
        if state not in TASK_STATES or type(at) is not int:
            raise ValueError("Each event needs a known state and integer time")
        summary = event.get("summary")
        if summary is not None and not isinstance(summary, str):
            raise ValueError("Event summary must be text")
        # Check the full history before clipping summaries. A later unmarked
        # event cannot release a restricted task, regardless of arrival order.
        if counts_only(event, default_repository):
            restricted.add(task_key(task))
        summary = " ".join((summary or "").split())[:200]
        ordered.append((at, TASK_STATES[state], task, summary))
    # Event time decides; identical timestamps break ties by content, never list order.
    for at, state, task, summary in sorted(ordered):
        latest[task] = (at, state, summary)
    return len(latest), {
        task: (state, summary)
        for task, (_, state, summary) in sorted(latest.items())
        if task_key(task) not in restricted
    }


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


def completed_sections(records, day):
    """Group this Central day's completions by repository, ordered by time.

    Equivalent UTC and offset timestamps resolve to the same Central day.
    """
    if records is None:
        return []
    if not isinstance(records, list) or len(records) > 100:
        raise ValueError("Invalid completion records")
    groups = {}
    consoleiq_count = 0
    for record in records:
        if (not isinstance(record, dict)
                or not {"repository", "summary", "completed"} <= record.keys()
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
        if "consoleiq" in re.sub(r"[-_.]", "", repository):
            # Reserve the first-seen position without storing any task details.
            groups.setdefault("ConsoleIQ", [])
            consoleiq_count += 1
            continue
        issue = f"#{record['issue']} · " if "issue" in record else ""
        groups.setdefault(repository, []).append(
            (finished_epoch, f"{finished.strftime('%-I:%M %p CT')} · {issue}{summary}"))
    if consoleiq_count:
        unit = "task" if consoleiq_count == 1 else "tasks"
        groups["ConsoleIQ"].append((0, f"{consoleiq_count} {unit}"))
    return [f"Completed · {repository}\n"
            + "".join(f"- {item}\n" for _, item in sorted(items, key=lambda item: item[0]))
            for repository, items in groups.items()]


def completed_task_titles(records):
    """Return only finished task titles; open and cancelled work stays out."""
    if records is None:
        return []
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
        if not title or len(title) > 120:
            raise ValueError("Invalid task title")
        if status not in ("active", "finished", "completed", "cancelled"):
            raise ValueError("Invalid task status")
        if status in ("finished", "completed"):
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
    sections = (completed_sections(receipt.get("completions"), observed.date().isoformat())
                if kind == "evening" else [])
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
    if "events" in receipt:
        # A completion can be the only evidence of a second project.
        # Unscoped events in a mixed receipt contribute only to the count.
        completions = receipt.get("completions") or []
        integration_only = len(projects) == 1 and isinstance(completions, list) and all(
            isinstance(record, dict) and record.get("repository") == INTEGRATION
            for record in completions
        )
        default_repository = INTEGRATION if integration_only else None
        total, states = task_states(receipt["events"], default_repository=default_repository)
        text += f"Tasks: {total} tracked\n"
        for task, (state, summary) in states.items():
            line = f"- {task} · {state}"
            text += f"{line} · {summary}\n" if summary else f"{line}\n"
    if kind == "evening":
        completed = completed_task_titles(receipt.get("tasks"))
        if completed:
            text += "Completed:\n" + "".join(f"- {title}\n" for title in completed)
        text += "".join(sections)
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
