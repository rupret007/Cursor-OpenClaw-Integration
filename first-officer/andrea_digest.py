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


def _bounded_text(value, limit):
    if type(value) is not str:
        raise ValueError("Invalid text")
    text = " ".join(value.split())
    if not text or len(text) > limit:
        raise ValueError("Invalid text")
    return text


def _mentions_consoleiq(record):
    for field in ("repository", "project", "summary", "title"):
        text = record.get(field) or ""
        normalized = unicodedata.normalize("NFKC", text).casefold()
        if "consoleiq" in re.sub(r"[\W_]+", "", normalized):
            return True
    return False


def completed_sections(records, day):
    """Count only completions with a timestamp on the recorded Central day."""
    if records is None:
        return ""
    if not isinstance(records, list) or len(records) > 200:
        raise ValueError("Invalid completions")
    dated = []
    protected = 0
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid completion")
        repository = _bounded_text(record.get("repository"), 100)
        summary = _bounded_text(record.get("summary"), 140)
        issue = record.get("issue")
        if issue is not None and (type(issue) is not int or issue < 1):
            raise ValueError("Invalid issue")
        completed = record.get("completed")
        if completed is None:
            continue  # Undated open work is never a dated completion.
        if type(completed) is not int or completed < 0:
            raise ValueError("Invalid completion time")
        when = datetime.fromtimestamp(completed, CENTRAL)
        if when.date().isoformat() != day:
            continue
        if _mentions_consoleiq(record):
            protected += 1
            continue
        dated.append((completed, repository, issue, summary, when))
    total = len(dated) + protected
    if not total:
        return ""
    dated.sort(key=lambda entry: entry[0])
    lines = [f"{total} completion{'s' if total != 1 else ''} on {day}"]
    if protected:
        lines.append(f"{protected} protected completion{'s' if protected != 1 else ''}")
    for repository in dict.fromkeys(entry[1] for entry in dated):
        lines.append(f"Completed · {repository}")
        for _, repo, issue, summary, when in dated:
            if repo != repository:
                continue
            ref = f"#{issue} · " if issue is not None else ""
            lines.append(f"- {when.strftime('%-I:%M %p CT')} · {ref}{summary}")
    return "\n".join(lines) + "\n"


def completed_task_titles(records):
    """List finished tasks, grouping protected titles into a single count."""
    if records is None:
        return []
    if not isinstance(records, list) or len(records) > 100:
        raise ValueError("Invalid task list")
    completed = []
    protected = 0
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
        if _mentions_consoleiq(record):
            protected += 1
        else:
            completed.append(title)
    if protected:
        completed.append(f"{protected} protected task{'s' if protected != 1 else ''}")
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
    heading = f"{TITLES[kind]} · {stamp}\n"
    completions = ""
    if kind == "evening":
        completions = completed_sections(receipt.get("completions"), receipt["date"])
    raw_projects = receipt.get("projects")
    if raw_projects == [] and receipt.get("recommended") is None:
        return f"empty-{receipt['date']}", heading + (
            completions or "No Integration work recorded for this day.\n")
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
    text = (f"{heading}Integration #{project['issue']} · {head[:8]} · {result}.\n"
            f"{detail}\n{completions}")
    if kind == "evening":
        completed = completed_task_titles(receipt.get("tasks"))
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
