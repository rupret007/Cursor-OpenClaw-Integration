"""Personal memory assembly (Phase 3 blueprint)."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
from typing import Any, List

from .memory_retrieval import (
    episodic_candidates_for_principal,
    normalize_for_dedupe,
    preference_candidates_for_principal,
    rank_by_relevance,
)
from .persona_policy import memory_injection_cap
from .store import list_principal_memories

MEMORY_FENCE_LIMIT = 500
_FENCE = None


def _fence_module():
    global _FENCE
    if _FENCE is None:
        path = Path(__file__).resolve().parents[2] / "first-officer" / "guard" / "sanitize.py"
        spec = importlib.util.spec_from_file_location("fo_guard_sanitize", path)
        if spec is None or spec.loader is None:
            raise RuntimeError("The memory fence is unavailable")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        _FENCE = module
    return _FENCE


def _fenced_note(text: str) -> str:
    """Return a fenced note, or empty when the note cannot be fenced.

    An empty result means the note is omitted. The raw text is not returned.
    """
    body = str(text or "").strip()[:MEMORY_FENCE_LIMIT]
    if not body:
        return ""
    try:
        return _fence_module().fence("memory", body, MEMORY_FENCE_LIMIT)
    except ValueError:
        return ""


def _select_with_quotas(
    prefs: List[str], episodic: List[str], semantic: List[str], cap: int
) -> List[str]:
    """Pick up to `cap` notes: >=1 episodic, >=2 semantic, prefs <=40% first pass.

    Leftover slots are refilled (episodic, semantic, then prefs) so none are wasted.
    Output order is preferences, episodic, semantic; each tier keeps its rank order.
    """
    take = {"pref": 0, "ep": 0, "sem": 0}
    pools = {"pref": prefs, "ep": episodic, "sem": semantic}
    left = cap

    def grant(tier: str, n: int) -> None:
        nonlocal left
        n = max(0, min(n, left, len(pools[tier]) - take[tier]))
        take[tier] += n
        left -= n

    grant("ep", 1)
    grant("sem", 2)
    grant("pref", int(cap * 0.4))
    grant("ep", len(episodic))
    grant("sem", len(semantic))
    grant("pref", len(prefs))
    return prefs[: take["pref"]] + episodic[: take["ep"]] + semantic[: take["sem"]]


def build_memory_notes_for_principal(
    conn: Any,
    principal_id: str,
    *,
    task_id: str = "",
    limit_memories: int = 6,
    query_text: str = "",
) -> List[str]:
    """
    Preference + episodic + semantic (principal_memories), ranked and budgeted.
    Each tier is ranked by BM25-lite against `query_text` (recency breaks ties),
    duplicates are dropped across tiers, and per-tier quotas share the cap.
    Each returned line is fenced. A line that hides characters or closes the
    fence is omitted. The cap is applied before fencing, so a refused line
    does not make room for a later one.
    """
    seen: set = set()

    def dedupe(items: List[tuple], body_of) -> List[tuple]:
        out = []
        for text, ts in items:
            key = normalize_for_dedupe(body_of(text))
            if key and key not in seen:
                seen.add(key)
                out.append((text, ts))
        return out

    sem_items: List[tuple] = []
    pool = max(int(limit_memories) * 4, 24)
    for row in list_principal_memories(conn, principal_id, limit=pool):
        content = str(row.get("content") or "").strip()
        if not content:
            continue
        kind = str(row.get("kind") or "note").strip()
        src = str(row.get("source") or "").strip()
        prefix = f"[{kind}]" + (f" ({src})" if src else "")
        sem_items.append((f"{prefix} {content}", float(row.get("updated_at") or 0.0)))

    def tail(text: str) -> str:
        return text.split("] ", 1)[1] if "] " in text else text

    def semantic_body(text: str) -> str:
        # strip "[kind] (source) " so equal content dedupes across kinds
        body = tail(text)
        if body.startswith("(") and ") " in body:
            body = body.split(") ", 1)[1]
        return body

    # Dedupe in priority order: episodic, preference, semantic. The scarcest
    # tier keeps its slot, so a duplicate memory cannot starve it.
    ep_items = dedupe(episodic_candidates_for_principal(conn, principal_id), tail)
    pref_items = dedupe(preference_candidates_for_principal(conn, principal_id), tail)
    sem_items = dedupe(sem_items, semantic_body)

    semantic = rank_by_relevance(sem_items, query_text)[: max(1, int(limit_memories))]
    prefs = rank_by_relevance(pref_items, query_text)
    episodic = rank_by_relevance(ep_items, query_text)[:3]
    cap = memory_injection_cap()
    fenced: List[str] = []
    selected = _select_with_quotas(prefs, episodic, semantic, cap)
    if query_text.strip():
        # Preserve quota order on equal scores across tiers.
        selected = rank_by_relevance([(text, 0.0) for text in selected], query_text)
    for note in selected:
        wrapped = _fenced_note(note)
        if wrapped:
            fenced.append(wrapped)
    return fenced


def memory_provenance_record(
    *,
    kind: str,
    content: str,
    source: str,
    task_id: str,
) -> dict:
    return {
        "kind": kind,
        "content": content,
        "source": source,
        "source_task_id": task_id,
        "schema_version": 1,
    }


def safe_json_metadata(meta: dict) -> str:
    try:
        return json.dumps(meta, ensure_ascii=False)[:2000]
    except (TypeError, ValueError):
        return "{}"
