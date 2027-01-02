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


def _single_line(value):
    return isinstance(value, str) and value.strip() and value.splitlines() == [value]


def _project(value, has_moves):
    if isinstance(value, str) and COMPLETION_REPOSITORY.fullmatch(value):
        return value
    # Move receipts also use plain project names such as Alpha and Beta.
    if has_moves and _single_line(value) and "/" not in value:
        return value.strip()
    raise ValueError("Invalid completion project")


def _completion(record, has_moves):
    """Validate every record, including copies that a later move may supersede."""
    if (not isinstance(record, dict)
            or not {"repository", "summary"} <= record.keys()
            or not record.keys() <= {"repository", "issue", "summary", "completed", "id", "moved_from"}
            or not isinstance(record["summary"], str)
            or ("id" in record and not _single_line(record["id"]))
            or ("issue" in record and (type(record["issue"]) is not int
                                       or not 1 <= record["issue"] <= 99_999_999))):
        raise ValueError("Invalid completion record")
    repository = _project(record["repository"], has_moves)
    summary = " ".join(record["summary"].split())
    if "/" in repository:
        if not 1 <= len(summary) <= 200:
            raise ValueError("Invalid completion summary")
    elif not _single_line(record["summary"]) or len(record["summary"]) > 120:
        raise ValueError("Invalid completion summary")
    finished = None
    if "/" in repository or "completed" in record:
        if type(record.get("completed")) is not int:
            raise ValueError("Invalid completion time")
        try:
            finished = datetime.fromtimestamp(record["completed"], CENTRAL)
        except (OSError, OverflowError, ValueError):
            raise ValueError("Invalid completion time") from None
    return {"repository": repository, "summary": summary, "finished": finished,
            "id": record["id"].strip() if "id" in record else None, "issue": record.get("issue"),
            "moved_from": _project(record["moved_from"], has_moves) if "moved_from" in record else None}


def _same_task(item, move):
    """Prefer shared IDs. Fall back to an issue when either ID is missing."""
    if item["id"] and move["id"]:
        return item["id"] == move["id"]
    if item["issue"] or move["issue"]:
        return item["issue"] == move["issue"]
    # Only two otherwise unidentified tasks can match by summary alone.
    return item["id"] == move["id"] and item["summary"] == move["summary"]


def _apply_moves(records):
    """The last explicit move at either endpoint supersedes ordinary copies."""
    moves = [record for record in reversed(records) if record["moved_from"]]
    entries = []
    for item in records:
        project = item["repository"]
        move = next((m for m in moves
                     if project in (m["moved_from"], m["repository"]) and _same_task(item, m)), None)
        if move is None:
            entries.append(item)
        elif project == move["repository"] and move not in entries:
            # Keep the destination's first position even if its copy came earlier.
            entries.append(move)
    return entries


def completed_sections(records):
    """Group completion records by their final repository, then by completion time."""
    if not isinstance(records, list) or len(records) > 100:
        raise ValueError("Invalid completion records")
    has_moves = any(isinstance(r, dict) and "moved_from" in r for r in records)
    entries = [_completion(record, has_moves) for record in records]
    if has_moves:
        entries = _apply_moves(entries)
    groups = {}
    consoleiq_count = 0
    for item in entries:
        repository = item["repository"]
        if "consoleiq" in re.sub(r"[-_. ]", "", repository.lower()):
            groups.setdefault("ConsoleIQ", [])
            consoleiq_count += 1
            continue
        finished, issue, summary = item["finished"], item["issue"], item["summary"]
        if finished is None:
            line = f"{summary} (#{issue})" if issue else summary
        else:
            prefix = f"#{issue} · " if issue else ""
            line = f"{finished.strftime('%-I:%M %p CT')} · {prefix}{summary}"
        groups.setdefault(repository, []).append((finished.timestamp() if finished else 0, line))
    if consoleiq_count:
        unit = "task" if consoleiq_count == 1 else "tasks"
        groups["ConsoleIQ"].append((0, f"{consoleiq_count} {unit}"))
    sections = [f"Completed · {repository}\n"
                + "".join(f"- {item}\n" for _, item in sorted(items, key=lambda item: item[0]))
                for repository, items in groups.items()]
    if has_moves:
        total = len(entries)
        sections.append(f"Total · {total} completion" + ("" if total == 1 else "s") + "\n")
    return sections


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
    sections = completed_sections(receipt.get("completions", [])) if kind == "evening" else []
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
