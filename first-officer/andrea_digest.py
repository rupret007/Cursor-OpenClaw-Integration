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
    if kind == "evening":
        completed = completed_task_titles(receipt.get("tasks"))
        if completed:
            text += "Completed:\n" + "".join(f"- {title}\n" for title in completed)
        text += "".join(sections)
    return head, text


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


def _has_visible_text(value):
    return isinstance(value, str) and any(c.isprintable() and not c.isspace() for c in value)


def _one_line(value, what):
    """Return a single bounded line, so no task can forge a digest section."""
    if not _has_visible_text(value):
        raise ValueError(f"Missing {what}")
    text = " ".join(value.split())
    return text if len(text) <= 200 else text[:199] + "…"


def _mentions_consoleiq(value, *, skip_field=None):
    """Check JSON metadata before shortening any text for display."""
    if isinstance(value, str):
        words = unicodedata.normalize("NFKC", value).casefold()
        return "consoleiq" in re.sub(r"[\W_]+", "", words)
    if isinstance(value, dict):
        return any(_mentions_consoleiq(key) or _mentions_consoleiq(item)
                   for key, item in value.items() if key != skip_field)
    if isinstance(value, list):
        return any(_mentions_consoleiq(item) for item in value)
    return False


def _progress_section(heading, entries):
    if not entries:
        return [f"{heading}: none."]
    lines = [f"{heading} ({len(entries)}):"]
    lines.extend(f"- {entry}" for entry in entries if entry != "ConsoleIQ")
    count = entries.count("ConsoleIQ")
    if count:
        unit = "task" if count == 1 else "tasks"
        lines.append(f"- ConsoleIQ: {count} {unit}")
    return lines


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
    protected = set()
    # Check individual records below so one private task doesn't hide its siblings.
    counts_only = (_mentions_consoleiq(plan, skip_field="tasks")
                   or _mentions_consoleiq(evening, skip_field="completed"))
    for task in tasks:
        if not isinstance(task, dict) or not _has_visible_text(task.get("id")):
            raise ValueError("Every planned task needs an id")
        if task["id"] in ordered:
            raise ValueError("Duplicate planned task id")
        ordered[task["id"]] = _one_line(task.get("text"), "planned task text")
        if counts_only or _mentions_consoleiq(task):
            protected.add(task["id"])

    records = evening.get("completed")
    if not isinstance(records, list):
        raise ValueError("Missing completion records")
    evidence = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Every completion record must be an object")
        ident = record.get("id")
        if not isinstance(ident, str) or ident not in ordered:
            continue
        if _mentions_consoleiq(record):
            protected.add(ident)
        proof = record.get("evidence")
        if (ident not in evidence
                and record.get("status", "completed") in ("finished", "completed")
                and record.get("date", evening["date"]) == evening["date"]
                and _has_visible_text(proof)):
            evidence[ident] = _one_line(proof, "completion evidence")
    not_counted = len(records) - len(evidence)

    # Keep one entry per task without returning protected titles or proof.
    done, still_open = [], []
    for ident, text in ordered.items():
        if ident in evidence:
            done.append(("ConsoleIQ", "") if ident in protected else (text, evidence[ident]))
        else:
            still_open.append("ConsoleIQ" if ident in protected else text)
    lines = [f"Planned vs done · {planned_at.strftime('%b %-d, %Y')}",
             f"Planned this morning: {len(ordered)}",
             f"Done this evening: {len(done)}"]
    lines.extend(_progress_section("Still open from this morning", still_open))
    lines.extend(_progress_section("Done this evening", [
        f"{text} · {proof}" if proof else text for text, proof in done]))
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
