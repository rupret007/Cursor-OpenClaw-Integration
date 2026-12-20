"""Retrieval helpers for episodic / preference memory (Phase 3).

The lines returned here are untrusted. `build_memory_notes_for_principal`
fences them before injection. Callers do not inject the raw lines.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from typing import Any, List, Sequence, Tuple

from .schema import EventType
from .store import load_events_for_task, list_tasks


_TOKEN_RE = re.compile(r"\w+")


def normalize_for_dedupe(text: str) -> str:
    """Casefold and collapse whitespace so equal facts compare equal."""
    return " ".join(str(text or "").casefold().split())


def _tokens(text: str) -> List[str]:
    return _TOKEN_RE.findall(str(text or "").casefold())


def rank_by_relevance(
    items: Sequence[Tuple[str, float]],
    query_text: str,
    *,
    k1: float = 1.5,
    b: float = 0.75,
) -> List[str]:
    """Order (text, timestamp) pairs by BM25-lite score, newest first on ties."""
    q_terms = set(_tokens(query_text))
    docs = [Counter(_tokens(text)) for text, _ in items]
    scores = [0.0] * len(items)
    if q_terms and items:
        n = len(items)
        avg_len = (sum(sum(d.values()) for d in docs) / n) or 1.0
        for term in q_terms:
            df = sum(1 for d in docs if term in d)
            if not df:
                continue
            idf = math.log(1.0 + (n - df + 0.5) / (df + 0.5))
            for i, d in enumerate(docs):
                tf = d.get(term, 0)
                if tf:
                    dl = sum(d.values())
                    scores[i] += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * dl / avg_len))
    order = sorted(range(len(items)), key=lambda i: (-scores[i], -float(items[i][1] or 0.0)))
    return [items[i][0] for i in order]


def preference_candidates_for_principal(conn: Any, principal_id: str) -> List[Tuple[str, float]]:
    """(line, updated_at) pairs for every preference of this principal."""
    rows = conn.execute(
        "SELECT pref_key, pref_value_json, updated_at FROM principal_preferences "
        "WHERE principal_id = ?",
        (str(principal_id or "").strip(),),
    ).fetchall()
    out: List[Tuple[str, float]] = []
    for row in rows:
        key = str(row[0] or "").strip()
        if not key:
            continue
        try:
            raw = json.loads(row[1])
        except Exception:
            raw = row[1]
        val = raw if isinstance(raw, str) else json.dumps(raw, default=str)
        out.append((f"[preference:{key}] {val[:500]}", float(row[2] or 0.0)))
    return out


def preference_lines_for_principal(conn: Any, principal_id: str) -> List[str]:
    from .store import get_principal_preferences

    prefs = get_principal_preferences(conn, principal_id)
    lines: List[str] = []
    for key, raw in (prefs or {}).items():
        if not key:
            continue
        val = raw if isinstance(raw, str) else json.dumps(raw, default=str)
        lines.append(f"[preference:{key}] {val[:500]}")
    return lines[:12]


def _summary_from_payload(raw: Any) -> str:
    try:
        payload = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
    except Exception:
        return ""
    if not isinstance(payload, dict):
        return ""
    return str(payload.get("summary") or payload.get("message") or "").strip()


def episodic_candidates_for_principal(
    conn: Any,
    principal_id: str,
    *,
    pool: int = 12,
) -> List[Tuple[str, float]]:
    """(snippet, ts) for recent completed tasks, using one principal-scoped query."""
    try:
        rows = conn.execute(
            """
            SELECT e.task_id, e.ts, e.payload_json
            FROM task_principals tp
            JOIN events e ON e.task_id = tp.task_id AND e.seq = (
                SELECT MAX(e2.seq) FROM events e2
                WHERE e2.task_id = tp.task_id AND e2.event_type = ?
            )
            WHERE tp.principal_id = ?
            ORDER BY e.seq DESC
            LIMIT ?
            """,
            (EventType.JOB_COMPLETED.value, principal_id, max(1, int(pool)) * 3),
        ).fetchall()
    except sqlite3.Error:
        return _episodic_candidates_loop(conn, principal_id, pool=pool)
    out: List[Tuple[str, float]] = []
    for row in rows:
        summary = _summary_from_payload(row[2])
        if summary:
            out.append((f"[prior_task:{str(row[0])[:10]}…] {summary[:240]}", float(row[1] or 0.0)))
        if len(out) >= pool:
            break
    return out


def _episodic_candidates_loop(conn: Any, principal_id: str, *, pool: int) -> List[Tuple[str, float]]:
    from .store import get_task_principal_id

    out: List[Tuple[str, float]] = []
    for row in list_tasks(conn, limit=80):
        tid = str(row.get("task_id") or "")
        if not tid or get_task_principal_id(conn, tid) != principal_id:
            continue
        for _seq, ts, et, payload in reversed(load_events_for_task(conn, tid) or []):
            if et != EventType.JOB_COMPLETED.value or not isinstance(payload, dict):
                continue
            summary = str(payload.get("summary") or payload.get("message") or "").strip()
            if summary:
                out.append((f"[prior_task:{tid[:10]}…] {summary[:240]}", float(ts or 0.0)))
            break
        if len(out) >= pool:
            break
    return out


def episodic_snippets_for_principal(
    conn: Any,
    principal_id: str,
    *,
    limit: int = 3,
) -> List[str]:
    """Best-effort recent completed-task summaries for this principal."""
    return [t for t, _ in episodic_candidates_for_principal(conn, principal_id, pool=limit)][:limit]

