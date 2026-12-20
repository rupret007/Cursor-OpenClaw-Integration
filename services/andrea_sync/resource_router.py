"""Policy-style execution lane scoring (Phase 2 blueprint).

Ranks candidate lanes using lightweight heuristics; intended for observability and
future router-first routing. Does not replace ``andrea_router`` yet.
"""
from __future__ import annotations

import re
from typing import Any, Dict, List, Tuple

from .intents import classify_intent_envelope
from .tool_registry import capability_tags_for_text
from .turn_intelligence import is_execution_heavy_or_repo_action

LANES: Tuple[str, ...] = (
    "direct",
    "openclaw_hybrid",
    "cursor",
    "background",
)


def rank_execution_lanes(
    text: str,
    *,
    chosen_lane: str = "",
    routing_hint: str = "auto",
) -> List[Tuple[str, float]]:
    """Rank independently of chosen_lane, retained for existing callers."""
    envelope = classify_intent_envelope(text)
    scores = dict.fromkeys(LANES, 0.0)
    if envelope.control_plane_flag:
        # Local control takes precedence even over an explicit @cursor request.
        scores["direct"] = 5.0
        return list(scores.items())

    t = envelope.raw_text.lower()
    tags = capability_tags_for_text(t)
    scores["direct"] = 2.0
    if "memory" in tags:
        scores["direct"] += 2.0
    if "repo" in tags or "skill" in tags or re.search(r"\b(repository|branch|commit)\b", t):
        scores["openclaw_hybrid"] += 3.0
    if envelope.code_plane_flag or is_execution_heavy_or_repo_action(t):
        scores["cursor"] += 3.0
        scores["openclaw_hybrid"] += 3.0
    if re.search(r"\b(refactor|migration|typescript|python)\b", t):
        scores["cursor"] += 2.5
    if re.search(r"\b(later|background)\b", t):
        scores["background"] += 1.0

    # Count a lane request only once when the hint echoes the mention.
    requested = envelope.explicit_lane or (routing_hint or "auto").strip().lower()
    lane = {"andrea": "direct", "openclaw": "openclaw_hybrid"}.get(requested, requested)
    if lane in scores:
        scores[lane] += 5.0
    return sorted(scores.items(), key=lambda pair: pair[1], reverse=True)


def routing_explanation(
    text: str,
    *,
    chosen_lane: str,
    routing_hint: str = "auto",
) -> Dict[str, Any]:
    """Structured, operator-safe explanation payload."""
    ranks = rank_execution_lanes(text, routing_hint=routing_hint)
    top_lane = ranks[0][0]
    return {
        "lanes": [{"lane": lane, "score": round(score, 3)} for lane, score in ranks],
        "chosen": chosen_lane,
        "top_lane": top_lane,
        "agreement": chosen_lane == top_lane,
        "hint": routing_hint,
    }
