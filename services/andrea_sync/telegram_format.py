"""Format Telegram-facing Andrea replies from projected task state."""
from __future__ import annotations

from datetime import datetime, timezone
import os
import re
import textwrap
from typing import Any, Dict
from zoneinfo import ZoneInfo

from .user_surface import (
    dedupe_user_surface_items,
    normalize_whitespace as shared_normalize_whitespace,
    sanitize_user_surface_text,
    strip_conversational_soft_failure_boilerplate,
    strip_heading_markers,
    strip_routing_notices,
)

_CENTRAL = ZoneInfo("America/Chicago")
_UTC_CLOCK = r"\d{1,2}:\d\d(?::\d\d(?:\.\d{1,6})?)?(?:[ \t]*[AP]M)?"
_UTC_STAMP = re.compile(
    r"```[\s\S]*?```|~~~[\s\S]*?~~~|`[^`\n]*`|(?:https?://|www\.)\S+|"
    r"(?<![^\s(\[*])(?:(?P<day>\d{4}-\d\d-\d\d|[a-z]{3,9} \d{1,2},? \d{4})(?P<separator>T| at | ))?"
    rf"(?P<clock>{_UTC_CLOCK})(?:[ \t]*[-–][ \t]*(?P<end>{_UTC_CLOCK}))?"
    r"(?:Z|\+00:?00|[ \t]+(?:UTC|GMT))(?=$|[\s.,;!?)\]*])",
    re.I,
)
# Don't use today's offset for a clock attached to another day. If the
# date can't be resolved, keep the original UTC date and time together.
_DATE_CONTEXT = re.compile(
    r"\b(?:today|tomorrow|yesterday|mon(?:day)?|tue(?:sday)?|wed(?:nesday)?|thu(?:rsday)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]* \d{1,2}|\d{1,4}[-/]\d{1,2}[-/]\d{1,4})\b",
    re.I,
)
_UTC_FORMAT = re.compile(r"\b(?:UTC|GMT|ISO(?:[ -]?8601)?|RFC[ -]?3339)\b", re.I)
_CENTRAL_REQUEST = re.compile(r"\b(?:in|to|as) (?:CT|CST|CDT|Central)\b", re.I)


def _owner_text(text: str, *, request_text: str = "") -> str:
    """Convert standalone UTC timestamps, leaving links and code alone."""
    def central(match: re.Match[str]) -> str:
        if not match["clock"] or (not match["day"] and has_date):
            return match[0]
        try:
            day = match["day"] or datetime.now(timezone.utc).date().isoformat()
            if day[0].isalpha():
                fmt = "%b %d %Y" if len(day.split()[0]) == 3 else "%B %d %Y"
                day = datetime.strptime(day.replace(",", ""), fmt).date().isoformat()
            times = []
            for clock in (match["clock"], match["end"]):
                if not clock:
                    break
                hour, rest = clock.split(":", 1)
                meridiem = rest[-2:].upper()
                if meridiem in ("AM", "PM"):
                    if not 1 <= int(hour) <= 12:
                        return match[0]
                    hour = str(int(hour) % 12 + (12 if meridiem == "PM" else 0))
                    rest = rest[:-2].strip()
                instant = datetime.fromisoformat(f"{day}T{hour.zfill(2)}:{rest}+00:00")
                local = instant.astimezone(_CENTRAL)
                prefix = f"{local:%b} {local.day}, {local.year}, " if match["day"] else ""
                times.append(prefix + local.strftime("%I:%M %p").lstrip("0") + " CT")
            return " to ".join(times)
        except (ValueError, OverflowError):
            return match[0]

    answer = re.sub(r"^Andrea:\s*", "", strip_routing_notices(text), flags=re.I)
    # A timestamp can itself be the answer. Keep its precision and offset
    # when it is a literal, labelled as UTC/ISO, or requested in that format.
    if not _CENTRAL_REQUEST.search(request_text):
        literal = _UTC_STAMP.fullmatch(answer.rstrip("."))
        if _UTC_FORMAT.search(request_text) or (literal and literal["separator"] == "T"):
            return answer
        if _UTC_FORMAT.fullmatch(answer.partition(":")[0].strip()):
            return answer
    has_date = bool(_DATE_CONTEXT.search(answer))
    return _UTC_STAMP.sub(central, answer)


SOFT_FAILURE_SUMMARY_RE = re.compile(
    r"\b("
    r"unable\s+to\s+hand\s+off|"
    r"could\s+not\s+hand\s+off|"
    r"failed\s+to\s+hand\s+off|"
    r"unable\s+to\s+delegate|"
    r"could\s+not\s+delegate|"
    r"could\s+not\s+complete|"
    r"unable\s+to\s+complete|"
    r"did\s+not\s+complete"
    r")\b",
    re.I,
)


def _clip(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    cut = max(0, limit - 3)
    return text[:cut].rstrip() + "..."


def _normalize_whitespace(text: str) -> str:
    return shared_normalize_whitespace(text)


def _clip_update(text: str, limit: int = 700) -> str:
    """Keep the conclusion visible when a long worker update needs shortening."""
    if len(text) <= limit:
        return text
    head = text[:limit * 2 // 3].rsplit(" ", 1)[0]
    tail = text[-(limit // 3 - 5):].split(" ", 1)[-1]
    return f"{head} ... {tail}"


# Err on the side of keeping a sentence. A false match costs a line on the
# phone, while a miss can hide damage in the middle of a report.
_ADVERSE_DETAIL = re.compile(
    r"\b(?:fail\w*|errors?|block(?:ed|ers?|ing)?|roll(?:ed|ing)?[ -]?backs?|revert\w*|"
    r"(?P<context>not(?:\s+dropped)?|without|\w+n['’]t|stopped)|"
    r"unable|cannot|never|skipp?\w*|pending|incomplete|partial(?:ly)?|"
    r"tim(?:ed|es|ing)[ -]?out|timeouts?|wip(?:ed?|es|ing)|los[est]\w*|lost|loss(?:es)?|gone|"
    r"delet\w*|remov\w*|eras\w*|purg\w*|truncat\w*|overw\w*|drop(?:ped|s)?|"
    r"corrupt\w*|destr\w*|damag\w*|outages?|down(?:time)?|offline|unavailable|unreachable|"
    r"br(?:eak|oke)\w*|regress\w*|crash\w*|abort\w*|cancel\w*|reject\w*|den(?:y|ied)|"
    r"expos(?:ed|es|ing|ure)|leak\w*|breach\w*|compromis\w*|vulnerab\w*|unauthori[sz]ed|"
    r"unsafe|danger\w*|harm\w*|critical\w*|severe\w*|urgent\w*|fatal\w*|panic\w*|warnings?|"
    r"degrad\w*|interrupt\w*|stuck|hung|stall\w*|missing|missed|expired|exceed\w*|"
    r"exceptions?|incidents?|invalid|wrong\w*|incorrect\w*|unexpected\w*|problems?|issues?|"
    r"bugs?|killed|terminated|conflict\w*|overcharg\w*|disabled)\b",
    re.I,
)
_PR_REFERENCE = re.compile(r"#\d+")
_RESULT_BUDGET = 900
# Once a report needs shortening, spend only a few lines on routine details.
_ROUTINE_BUDGET = 240
# Leave room for the other lines inside Telegram's 4,096-character message.
_RESULT_HARD_LIMIT = 2800
_REASON_HARD_LIMIT = 900
_RESULT_UNIT = 160


# Ignore only the benign phrase. The same sentence can still report a
# problem, as in "did not need a battery but did not respond".
_NEGATED_DETAIL = re.compile(
    r"\b(?:did|does|do)(?: not|n['’]t)\s+(?:need|require)\b|"
    r"\b(?:(?:without|no|zero)\s+(?:any\s+)?|(?<![.,])0\s+)"
    r"(?:errors?|failures?|issues?|problems?|warnings?|regressions?|incidents?|exceptions?)\b",
    re.I,
)


def _adverse(text: str, seen_context: set[str] | None = None) -> bool:
    clean = _NEGATED_DETAIL.sub(" ", text)
    match = _ADVERSE_DETAIL.search(clean)
    if not match:
        return False
    # A repeated predicate like "is not due for service" is context, not
    # evidence that every omitted row reports a problem. Keep an example.
    # A separate warning or loss in the same sentence always takes priority.
    if seen_context is not None and match["context"] and not _ADVERSE_DETAIL.search(clean, match.end()):
        # Keep the subject noun in the key. A database and a sensor that
        # both "stopped" are two different findings.
        subject = re.search(r"[\w-]+(?:\s+(?:is|are|was|were|has|have|had|did|does|do))?\s+$",
                            clean[:match.start()], re.I)
        phrase = clean[subject.start() if subject else match.start():].casefold()
        if phrase in seen_context:
            return False
        seen_context.add(phrase)
    return True


def _result_units(text: str) -> list[tuple[str, bool]]:
    """Split a result into sentences, flagging those that must stay visible.

    Bullets without full stops arrive as one long sentence. Split those into
    word windows and keep the windows next to an adverse one for context.
    """
    units: list[tuple[str, bool]] = []
    seen_context = set() if len(text) > _RESULT_BUDGET else None
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if len(sentence) <= 2 * _RESULT_UNIT:
            units.append((sentence, _adverse(sentence, seen_context)))
            continue
        parts = textwrap.wrap(sentence, _RESULT_UNIT, break_long_words=False, break_on_hyphens=False)
        # Look across window edges so a two-word phrase cannot be split.
        adverse = [_adverse(part) for part in parts]
        for index in range(len(parts) - 1):
            if _adverse(parts[index][-20:] + " " + parts[index + 1][:20]):
                adverse[index] = adverse[index + 1] = True
        units.extend((part, any(adverse[max(0, i - 1):i + 2])) for i, part in enumerate(parts))
    return units


def _compact_result(text: str, hard_limit: int = _RESULT_HARD_LIMIT) -> str:
    """Fit a result on the phone without hiding a reported problem.

    Text within the budget loses only back-to-back repeats. Longer text keeps
    its first and last sentences, every adverse sentence and PR reference,
    then other distinct sentences while they fit. Omissions are counted.
    """
    if len(text) <= _ROUTINE_BUDGET:
        return text
    units = _result_units(text)
    last = len(units) - 1
    kept = {0, last}
    # Allow for the omission note that can follow each kept unit.
    note = 60
    size = len(units[0][0]) + len(units[last][0]) + 2 * note
    for index, (unit, adverse) in enumerate(units):
        if index in kept or (unit == units[index - 1][0]):
            continue
        fits = size + len(unit) + note <= hard_limit
        if (len(text) <= min(_RESULT_BUDGET, hard_limit)) or (
            fits and (adverse or _PR_REFERENCE.search(unit))
        ):
            kept.add(index)
            size += len(unit) + note
    if len(text) > _RESULT_BUDGET:
        # "Check 1 passed." and "Check 2 passed." are the same routine detail.
        seen = {re.sub(r"\d+", "#", units[index][0]) for index in kept}
        size = sum(len(units[index][0]) + 1 for index in kept)
        for index, (unit, adverse) in enumerate(units):
            shape = re.sub(r"\d+", "#", unit)
            if index in kept or adverse or shape in seen or size + len(unit) >= _ROUTINE_BUDGET:
                continue
            kept.add(index)
            seen.add(shape)
            size += len(unit) + 1
    out: list[str] = []
    omitted = 0
    hidden_problem = False
    for index, (unit, adverse) in enumerate(units):
        if index not in kept:
            omitted += 1
            hidden_problem |= adverse and unit != units[index - 1][0]
            continue
        if omitted:
            count = f"{omitted} detail{'' if omitted == 1 else 's'} omitted"
            out.append(f"... ({count}{', including problems' if hidden_problem else ''}) ...")
            omitted, hidden_problem = 0, False
        out.append(unit)
    return _clip_update(" ".join(out), hard_limit)


_WORK_STEP = re.compile(
    r"^(?:(?:first|then|next),? )?(?:"
    r"(?:(?:I|we) (?:(?:first|then|also) )?)?"
    r"(?:looked (?:at|through)|checked|reviewed|inspected|compared|examined|opened|ran|queried|tested)|"
    r"let (?:me|us) (?:look|check|review|inspect|compare|examine|open|run|query|test)) ",
    re.I,
)
_FINDING = re.compile(r"\b(?:but|found|saw|confirmed|discovered|showed|revealed|verified)\b", re.I)


def _answer_first(text: str) -> str:
    """Keep the order of the introductory steps and move only the finding."""
    if not _WORK_STEP.match(text):
        return text
    sentences = re.split(r"(?<=[.!?])\s+", text)
    for index, sentence in enumerate(sentences):
        # Lists of things checked may contain commas and conjunctions.
        if _WORK_STEP.match(sentence) and not (_adverse(sentence) or _FINDING.search(sentence)):
            continue
        sentences.insert(0, sentences.pop(index))
        break
    return " ".join(sentences)


def _cursor_excerpt(summary: str, limit: int = 700, *, compact: bool = False) -> str:
    lines: list[str] = []
    for raw_line in strip_heading_markers(summary).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line.startswith("- "):
            line = line[2:].strip()
        if line.startswith("* "):
            line = line[2:].strip()
        lines.append(line)
    joined = _normalize_whitespace(" ".join(lines))
    return _compact_result(_answer_first(joined)) if compact else _clip(joined, limit)


def _first_sentence(text: str, limit: int = 180) -> str:
    clean = _normalize_whitespace(text)
    if not clean:
        return ""
    match = re.search(r"(?<=[.!?])\s+", clean)
    if match:
        clean = clean[: match.start()].strip()
    return _clip(clean, limit)


def _model_label(provider: str = "", model: str = "") -> str:
    clean_provider = _normalize_whitespace(provider)
    clean_model = _normalize_whitespace(model)
    if clean_provider and clean_model:
        return f"{clean_provider} / {clean_model}"
    return clean_model or clean_provider


def _debug_enabled() -> bool:
    raw = (os.environ.get("ANDREA_TELEGRAM_DEBUG_DETAILS") or "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _preferred_model_note(preferred_model_label: str = "") -> str:
    clean = _normalize_whitespace(preferred_model_label)
    if not clean:
        return ""
    return f"- Preferred OpenClaw lane: {clean}"


def _speaker_section_label(
    *,
    worker_label: str,
    delegated_to_cursor: bool = False,
    provider: str = "",
    model: str = "",
    preferred_model_label: str = "",
) -> str:
    model_label = _model_label(provider, model)
    preferred_label = _normalize_whitespace(preferred_model_label)
    if worker_label == "OpenClaw":
        if model_label:
            return f"OpenClaw coordinator ({model_label})"
        if preferred_label:
            return f"OpenClaw coordinator ({preferred_label} lane)"
        return "OpenClaw"
    if worker_label == "OpenClaw and Cursor" or delegated_to_cursor:
        if model_label:
            return f"OpenClaw coordinator ({model_label}) and Cursor"
        if preferred_label:
            return f"OpenClaw coordinator ({preferred_label} lane) and Cursor"
        return "OpenClaw and Cursor"
    return "Cursor"


def _routing_note(routing_hint: str, collaboration_mode: str) -> str:
    hint = str(routing_hint or "").strip().lower()
    collab = str(collaboration_mode or "").strip().lower()
    if hint == "andrea":
        return "- You addressed Andrea directly, so I kept this with the assistant."
    if hint == "cursor":
        return "- You asked me to use Cursor for the heavier work."
    if hint == "collaborate" or collab == "collaborative":
        return "- You asked Andrea and Cursor to work together on this."
    return ""


def _footer_lines(
    task_id: str,
    status: str,
    *,
    agent_url: str = "",
    pr_url: str = "",
    last_error: str = "",
    openclaw_session_id: str = "",
) -> list[str]:
    if not _debug_enabled():
        return []
    lines = [
        "Technical details:",
        f"- Task: {task_id}",
        f"- Status: {status}",
    ]
    if pr_url:
        lines.append(f"- PR: {pr_url}")
    if agent_url:
        lines.append(f"- Agent: {agent_url}")
    if last_error:
        lines.append(f"- Error: {_clip(last_error, 500)}")
    return lines


def _collaboration_trace_lines(
    collaboration_trace: list[str] | None,
    *,
    visibility_mode: str = "",
    suppress_against: list[str] | None = None,
) -> list[str]:
    if str(visibility_mode or "").strip().lower() != "full":
        return []
    if not isinstance(collaboration_trace, list):
        return []
    items = dedupe_user_surface_items(
        collaboration_trace,
        limit=4,
        item_limit=240,
        suppress_against=suppress_against or [],
    )
    rendered = [f"- {_clip(text, 240)}" for text in items]
    if not rendered:
        return []
    return ["", "Collaboration trace:", *rendered]


def format_ack_message(
    task_id: str,
    *,
    worker_label: str = "Cursor",
    auto_start: bool = True,
    routing_hint: str = "",
    collaboration_mode: str = "",
    preferred_model_label: str = "",
    prelude_reply_text: str = "",
    request_text: str = "",
) -> str:
    routing_note = _routing_note(routing_hint, collaboration_mode)
    preferred_model_note = _preferred_model_note(preferred_model_label)
    prelude = _normalize_whitespace(_owner_text(prelude_reply_text, request_text=request_text))
    lines = [prelude] if prelude else []
    if worker_label == "OpenClaw":
        lines.append("OpenClaw is starting now." if auto_start else "OpenClaw is queued and waiting to start.")
        lines.append("OpenClaw will coordinate the work with Cursor as needed.")
        lines.append("I’ll keep the updates in this thread.")
    else:
        lines.append("Cursor is queued for the heavier work." if auto_start else "Cursor is queued and waiting to start.")
        lines.append("What happens next: I’ll post the result here.")
    lines.extend(note for note in (preferred_model_note, routing_note) if note)
    lines.extend(_footer_lines(task_id, "queued"))
    return "\n".join(lines)


def format_continuation_notice(
    task_id: str,
    *,
    chunk_preview: str = "",
    worker_label: str = "OpenClaw",
    routing_hint: str = "",
    collaboration_mode: str = "",
) -> str:
    """Short Telegram copy when a follow-up message was merged onto the current task."""
    preview = _clip(chunk_preview, 100)
    routing_note = _routing_note(routing_hint, collaboration_mode)
    lines = [
        "I added that to the active request and I’ll keep everything together in this thread.",
    ]
    if preview:
        lines.append(f"Latest instruction: {preview}")
    if routing_note:
        lines.append(routing_note.strip())
    lines.extend(_footer_lines(task_id, "continuation"))
    return "\n".join(lines)


def format_late_chunk_notice(task_id: str, *, worker_label: str = "OpenClaw") -> str:
    """User text arrived after execution already started; may not be in the current run."""
    if worker_label == "OpenClaw and Cursor":
        headline = "I received another message while OpenClaw and Cursor were already running for this task."
        meaning = "- Your latest text is saved on the task timeline, but the in-flight collaboration may not include it."
    elif worker_label == "Cursor":
        headline = "I received another message while Cursor was already running for this task."
        meaning = "- Your latest text is saved on the task timeline, but the in-flight Cursor run may not include it."
    else:
        headline = "I received another message while OpenClaw was already running for this task."
        meaning = "- Your latest text is saved on the task timeline, but the in-flight OpenClaw run may not include it."
    lines = [
        headline,
        "",
        "What this means:",
        meaning,
        "- For a follow-up that must change execution, send a new request after this one finishes.",
    ]
    footer = _footer_lines(task_id, "late_chunk")
    if footer:
        lines.extend(["", *footer])
    return "\n".join(lines)


def format_progress_message(
    task_id: str,
    *,
    progress_text: str,
    request_text: str = "",
    worker_label: str = "OpenClaw",
    routing_hint: str = "",
    collaboration_mode: str = "",
    provider: str = "",
    model: str = "",
    preferred_model_label: str = "",
) -> str:
    routing_note = _routing_note(routing_hint, collaboration_mode)
    progress_text = _owner_text(progress_text, request_text=request_text)
    if not progress_text:
        return "I don’t have an update yet."
    headline = "Progress update."
    if worker_label == "OpenClaw and Cursor":
        headline = "OpenClaw and Cursor coordination update."
    elif worker_label == "OpenClaw":
        headline = "OpenClaw coordination update."
    elif worker_label == "Cursor":
        headline = "Cursor execution update."
    model_label = _model_label(provider, model)
    preferred_model_note = _preferred_model_note(preferred_model_label)
    lines = [_clip_update(_normalize_whitespace(progress_text)), headline]
    if model_label:
        if worker_label == "Cursor":
            lines.append(f"- Active model: {model_label}")
        else:
            lines.append(f"- Active OpenClaw model: {model_label}")
    elif preferred_model_note:
        lines.append(preferred_model_note)
    if routing_note:
        lines.append(routing_note)
    lines.extend(_footer_lines(task_id, "running"))
    return "\n".join(lines)


def format_direct_message(reply_text: str, *, request_text: str = "") -> str:
    # The boilerplate helper collapses newlines, so remove gateway lines first.
    answer = _owner_text(reply_text, request_text=request_text)
    if not answer and str(reply_text or "").strip():
        return "I couldn’t answer that right now. Please try again later."
    scrubbed = strip_conversational_soft_failure_boilerplate(answer)
    safe = sanitize_user_surface_text(scrubbed, fallback=scrubbed, limit=4000)
    if not str(safe or "").strip():
        safe = _normalize_whitespace(scrubbed)
    clean = _normalize_whitespace(safe)
    return _clip(clean, 500) or "I'm here and ready to help."


def format_running_message(
    task_id: str,
    agent_url: str = "",
    *,
    worker_label: str = "Cursor",
    delegated_to_cursor: bool = False,
    routing_hint: str = "",
    collaboration_mode: str = "",
    provider: str = "",
    model: str = "",
    preferred_model_label: str = "",
) -> str:
    routing_note = _routing_note(routing_hint, collaboration_mode)
    if delegated_to_cursor and worker_label == "OpenClaw":
        worker_label = "OpenClaw and Cursor"
    if worker_label == "OpenClaw and Cursor":
        headline = "OpenClaw and Cursor are actively working on your request."
    elif worker_label == "OpenClaw":
        headline = "OpenClaw is actively working on your request."
    else:
        headline = "Cursor is actively working on your request."
    lines = [headline]
    if routing_note:
        lines.append(routing_note)
    model_label = _model_label(provider, model)
    if model_label:
        if worker_label == "Cursor":
            lines.append(f"- Active model context: {model_label}.")
        else:
            lines.append(f"- OpenClaw is currently coordinating with {model_label}.")
    else:
        preferred_model_note = _preferred_model_note(preferred_model_label)
        if preferred_model_note:
            lines.append(preferred_model_note)
    lines.extend(_footer_lines(task_id, "running", agent_url=agent_url))
    return "\n".join(lines)


def format_final_message(
    task_id: str,
    *,
    status: str,
    request_text: str = "",
    summary: str = "",
    pr_url: str = "",
    agent_url: str = "",
    last_error: str = "",
    worker_label: str = "Cursor",
    delegated_to_cursor: bool = False,
    backend: str = "",
    openclaw_session_id: str = "",
    visibility_mode: str = "",
    collaboration_trace: list[str] | None = None,
    routing_hint: str = "",
    collaboration_mode: str = "",
    provider: str = "",
    model: str = "",
    preferred_model_label: str = "",
) -> str:
    if backend == "openclaw" and worker_label == "Cursor":
        worker_label = "OpenClaw"
    summary = _owner_text(summary, request_text=request_text)
    last_error = _owner_text(last_error, request_text=request_text)
    # Sync requests summary visibility for ordinary Telegram updates. Keep the
    # worker and model context for detailed reports, including full dialogue.
    compact = str(visibility_mode or "").strip().lower() == "summary"
    summary_excerpt = _cursor_excerpt(summary, compact=compact)
    summary_sentence = _first_sentence(summary_excerpt)
    show_summary_block = not compact and len(summary_excerpt) > 240
    outcome = summary_sentence if show_summary_block else summary_excerpt
    completed = status == "completed" and not SOFT_FAILURE_SUMMARY_RE.search(summary_sentence)
    joint = worker_label == "OpenClaw and Cursor" or delegated_to_cursor
    if not completed:
        lines = ["I could not complete your request."]
        reason = _normalize_whitespace(last_error)
        if reason and reason not in (lines[0], _normalize_whitespace(summary)) and reason not in summary_excerpt:
            shown = _compact_result(reason, _REASON_HARD_LIMIT) if compact else _clip_update(reason, 220)
            lines.append(f"Failure: {shown}")
        if outcome and outcome != lines[0] and not show_summary_block:
            lines.append(outcome)
        if joint and not compact:
            lines.append("OpenClaw and Cursor did not complete this task successfully.")
        if pr_url and status == "completed":
            lines.append("A PR is available for review.")
    elif pr_url:
        lines = [outcome] if outcome else []
        if not compact:
            lines.append("What happened:")
            if worker_label == "Cursor" and not joint:
                lines.append("Cursor prepared a PR for review.")
        lines.append("A PR is available for review.")
    else:
        lines = [outcome or "The task finished, but I don’t have a summary."]
        if not compact:
            if joint:
                lines.append("OpenClaw and Cursor finished the task.")
            elif worker_label == "OpenClaw":
                lines.append("OpenClaw finished processing this task.")
            else:
                lines.append("Cursor finished processing this task.")

    if not compact:
        routing_note = _routing_note(routing_hint, collaboration_mode)
        if routing_note:
            lines.append(routing_note)
        lines.extend(
            _collaboration_trace_lines(
                collaboration_trace,
                visibility_mode=visibility_mode,
                suppress_against=[summary_excerpt, summary_sentence],
            )
        )
        if show_summary_block:
            result_label = _speaker_section_label(
                worker_label=worker_label,
                delegated_to_cursor=delegated_to_cursor,
                provider=provider,
                model=model,
                preferred_model_label=preferred_model_label,
            )
            lines.extend(["", f"{result_label} said:", summary_excerpt])
        model_label = _model_label(provider, model)
        if model_label:
            lines.append(f"OpenClaw model used: {model_label}")
        elif preferred_model_label:
            lines.append(_preferred_model_note(preferred_model_label).removeprefix("- "))

    footer = _footer_lines(
        task_id,
        status,
        agent_url=agent_url,
        pr_url=pr_url,
        last_error=last_error,
        openclaw_session_id=openclaw_session_id,
    )
    if footer:
        lines.extend(["", *footer])
    return "\n".join(lines)


def format_alexa_session_summary(
    task_id: str,
    *,
    status: str,
    request_text: str,
    summary: str = "",
    assistant_route: str = "",
    worker_label: str = "OpenClaw",
    delegated_to_cursor: bool = False,
    agent_url: str = "",
    pr_url: str = "",
    last_error: str = "",
) -> str:
    request_line = _clip(_normalize_whitespace(request_text), 220) or "Alexa request"
    summary_excerpt = _cursor_excerpt(summary, limit=500)
    summary_sentence = _first_sentence(summary_excerpt, limit=220)
    completed = status == "completed"
    handled_by = "Andrea directly"
    route = str(assistant_route or "").strip().lower()
    if route == "direct":
        handled_by = "Andrea directly"
    elif worker_label == "OpenClaw and Cursor" or delegated_to_cursor:
        handled_by = "OpenClaw with Cursor support"
    elif worker_label == "OpenClaw":
        handled_by = "OpenClaw"
    elif worker_label == "Cursor":
        handled_by = "Cursor"
    lines = [
        "Alexa session summary.",
        "",
        "What you asked:",
        f"- {request_line}",
        "",
        "What happened:",
        f"- Handled by: {handled_by}",
        f"- Status: {status}",
    ]
    if completed and summary_sentence:
        lines.append(f"- Outcome: {summary_sentence}")
    elif not completed and last_error:
        lines.append(f"- Failure: {_clip(last_error, 220)}")
    if summary_excerpt:
        lines.extend(["", "Summary:", summary_excerpt])
    footer = _footer_lines(
        task_id,
        status,
        agent_url=agent_url,
        pr_url=pr_url,
        last_error=last_error,
    )
    if footer:
        lines.extend(["", *footer])
    return "\n".join(lines)
