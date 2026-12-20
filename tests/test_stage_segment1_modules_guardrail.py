"""Permanent CI guardrail (Round 12): every First Officer segment1 module is
staged. See GUARDRAILS.md GR-012.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SEGMENT1 = ROOT / "first-officer" / "segment1"
STAGE_PY = ROOT / "first-officer" / "stage.py"
MODULE_SUFFIXES = {".mjs", ".py"}


def _load_stage_modules() -> tuple[str, ...]:
    spec = importlib.util.spec_from_file_location("fo_stage_segment1_modules", STAGE_PY)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return tuple(module.MODULES)


def _segment1_module_files() -> set[str]:
    return {
        path.name
        for path in SEGMENT1.iterdir()
        if path.is_file() and path.suffix in MODULE_SUFFIXES
    }


def test_every_segment1_module_file_is_listed_in_stage_modules() -> None:
    listed = set(_load_stage_modules())
    on_disk = _segment1_module_files()
    missing = sorted(on_disk - listed)
    assert not missing, (
        "first-officer/segment1 files missing from stage.py MODULES: "
        + ", ".join(missing)
    )


def test_every_stage_modules_entry_exists_under_segment1() -> None:
    listed = _load_stage_modules()
    missing = sorted(name for name in listed if not (SEGMENT1 / name).is_file())
    assert not missing, (
        "stage.py MODULES entries missing under first-officer/segment1: "
        + ", ".join(missing)
    )
