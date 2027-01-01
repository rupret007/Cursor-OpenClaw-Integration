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
TASK_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}")
COMPLETION_REPOSITORY = re.compile(r"[a-z0-9][a-z0-9_.-]{0,99}/[a-z0-9_-][a-z0-9_.-]{0,99}")
# Use the same snapshot validator as the broker, without opening Captain state.
validate_snapshot = runpy.run_path(
    str(Path(__file__).resolve().parent / "segment1/captain-state.py")
)["validate_project_snapshot"]


class ObservationTimeError(ValueError):
    """A fixed, user-facing explanation for a mismatched observation."""


def project_records(records, repository, *, limit, legacy_titles=False):
    """Scope receipt rows to the validated project before reading any task details."""
    if (not isinstance(records, list) or len(records) > limit
            or not all(isinstance(row, dict) for row in records)):
        raise ValueError("Invalid task records")
    # Older, single-project snapshots contain only title/status pairs. Never
    # infer ownership of unlabelled rows in a list that also has scoped rows.
    if legacy_titles and all(row.keys() <= {"title", "status"} for row in records):
        return records
    return [row for row in records if row.get("repository") == repository]


def completed_sections(records):
    """Group validated completion records by repository, preserving record order."""
    if records is None:
        return []
    if not isinstance(records, list) or len(records) > 100:
        raise ValueError("Invalid completion records")
    groups = {}
    consoleiq_count = 0
    for record in records:
        if (not isinstance(record, dict)
                or record.keys() not in ({"repository", "summary"},
                                         {"repository", "issue", "summary"})
                or not isinstance(record["repository"], str)
                or not COMPLETION_REPOSITORY.fullmatch(record["repository"])
                or not isinstance(record["summary"], str)
                or ("issue" in record and (type(record["issue"]) is not int
                                           or not 1 <= record["issue"] <= 99_999_999))):
            raise ValueError("Invalid completion record")
        summary = " ".join(record["summary"].split())
        if not 1 <= len(summary) <= 200:
            raise ValueError("Invalid completion summary")
        repository = record["repository"]
        if "consoleiq" in re.sub(r"[-_.]", "", repository):
            # Reserve the first-seen position without storing any task details.
            groups.setdefault("ConsoleIQ", [])
            consoleiq_count += 1
            continue
        issue = f"#{record['issue']} · " if "issue" in record else ""
        groups.setdefault(repository, []).append(issue + summary)
    if consoleiq_count:
        unit = "task" if consoleiq_count == 1 else "tasks"
        groups["ConsoleIQ"].append(f"{consoleiq_count} {unit}")
    return [f"Completed · {repository}\n"
            + "".join(f"- {item}\n" for item in items)
            for repository, items in groups.items()]


def replay_task_events(records):
    """Keep the latest event per task and remember even superseded completion titles."""
    latest = {}
    summaries = set()
    for record in records:
        if (not {"task", "state", "at"} <= record.keys()
                or not record.keys() <= {"repository", "task", "state", "at", "summary"}
                or not isinstance(record["task"], str)
                or not TASK_ID.fullmatch(record["task"])
                or record["state"] not in ("completed", "reopened")
                or type(record["at"]) is not int):
            raise ValueError("Invalid task event")
        try:
            datetime.fromtimestamp(record["at"], CENTRAL)
        except (OSError, OverflowError, ValueError):
            raise ValueError("Invalid task event time") from None
        summary = None
        if record["state"] == "completed":
            if not isinstance(record.get("summary"), str):
                raise ValueError("Invalid task event")
            summary = " ".join(record["summary"].split())
            if not 1 <= len(summary) <= 200:
                raise ValueError("Invalid task event")
            summaries.add(summary)
        elif "summary" in record and not isinstance(record["summary"], str):
            raise ValueError("Invalid task event")
        task = record["task"]
        # Equal timestamps keep the later position in the replay.
        if task not in latest or record["at"] >= latest[task][0]:
            latest[task] = (record["at"], task, record["state"], summary)
    return latest, summaries


def finished_tasks(latest):
    done = sorted((event for event in latest.values() if event[2] == "completed"),
                  key=lambda event: (event[0], event[1]))
    return [f"{datetime.fromtimestamp(at, CENTRAL).strftime('%-I:%M %p CT')} · {task} · {summary}"
            for at, task, _, summary in done]


def completed_task_titles(records, replayed_ids, replayed_titles):
    """Keep finished snapshot titles that are not already covered by the replay."""
    completed = []
    for record in records:
        title, status = record.get("title"), record.get("status")
        if type(title) is not str or type(status) is not str:
            raise ValueError("Invalid task record")
        title = " ".join(title.split())
        if not title or len(title) > 120:
            raise ValueError("Invalid task title")
        if status not in ("active", "finished", "completed", "cancelled"):
            raise ValueError("Invalid task status")
        # A snapshot has no timestamp and cannot override a recorded reopen.
        # Use the normalized title only when the snapshot has no task ID.
        if "task" in record:
            task = record["task"]
            if not isinstance(task, str) or not TASK_ID.fullmatch(task):
                raise ValueError("Invalid task ID")
            if task in replayed_ids:
                continue
        elif title in replayed_titles:
            continue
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
    sections = completed_sections(receipt.get("completions")) if kind == "evening" else []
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
        repository = project["repository"]
        events = receipt.get("events")
        scoped = project_records(events, repository, limit=200) if events is not None else []
        latest, summaries = replay_task_events(scoped)
        finished = finished_tasks(latest)
        if finished:
            text += "Finished:\n" + "".join(f"- {line}\n" for line in finished)
        if "tasks" in receipt:
            tasks = project_records(receipt["tasks"], repository, limit=100,
                                    legacy_titles=len(projects) == 1 and not events)
            completed = completed_task_titles(tasks, latest.keys(), summaries)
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
