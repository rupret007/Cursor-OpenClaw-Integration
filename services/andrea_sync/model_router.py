"""Role-aware model selection helpers (Phase 2 / 7 blueprint)."""
from __future__ import annotations

import os
from typing import Literal

ModelRole = Literal["router", "planner", "worker", "verifier", "persona"]
CollaborationModelRole = Literal[
    "planner",
    "executor",
    "critic",
    "verifier",
    "repair_strategist",
    "persona_surface",
]


_ROLE_ENV = {
    "router": "ANDREA_MODEL_ROUTER",
    "planner": "ANDREA_MODEL_PLANNER",
    "worker": "ANDREA_MODEL_WORKER",
    "verifier": "ANDREA_MODEL_VERIFIER",
    "persona": "ANDREA_MODEL_PERSONA",
}


def model_for_role(role: ModelRole) -> str:
    """Resolve a role override, requiring it when strict mode is enabled."""
    key = _ROLE_ENV.get(role, _ROLE_ENV["worker"])
    model = os.environ.get(key, "").strip()
    if model:
        return model
    if os.environ.get("ANDREA_MODEL_STRICT") == "1":
        raise ValueError(f"{key} is required when ANDREA_MODEL_STRICT=1")
    return (
        os.environ.get("ANDREA_LITELLM_MODEL")
        or os.environ.get("ANDREA_DIRECT_OPENAI_MODEL")
        or "gpt-4o-mini"
    ).strip()


def validate_model_slots(catalog: set[str]) -> list[str]:
    """Return roles whose explicit model overrides are absent from the catalog."""
    return [
        role
        for role, key in _ROLE_ENV.items()
        if (model := os.environ.get(key, "").strip()) and model not in catalog
    ]


def model_for_collaboration_role(role: CollaborationModelRole) -> str:
    """Map bounded-collaboration roles onto existing env-backed model slots.

    Live OpenClaw task-path advisory rounds use repair adapters instead of this helper:
    - repair_strategist -> ANDREA_REPAIR_TRIAGE_* via run_role_json(role="triage")
    - critic -> ANDREA_REPAIR_CHALLENGER_* via run_role_json(role="challenger_patch")
    This function remains the hook for future direct-slot routing or logging.
    """
    mapped: ModelRole = {
        "planner": "planner",
        "executor": "worker",
        "critic": "verifier",
        "verifier": "verifier",
        "repair_strategist": "planner",
        "persona_surface": "persona",
    }.get(role, "worker")
    return model_for_role(mapped)
