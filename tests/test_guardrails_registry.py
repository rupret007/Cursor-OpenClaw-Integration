"""Round 14 permanent CI guardrail: GUARDRAILS.md itself must stay true.

Every mistake-to-guardrail row names a real test file. If a later edit
deletes that test, renames it, or leaves the "Test/CI location" column
empty, this fails the build instead of silently rotting the registry.
"""
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
GUARDRAILS_PATH = REPO_ROOT / "GUARDRAILS.md"

# A path-shaped backtick span: contains a directory separator and ends in a
# known source/config extension. Plain job names like `first-officer-segment1`
# are backticked too but are not file paths, so they are not checked here.
_PATH_LIKE = re.compile(r"\.(?:py|mjs|js|ts|ya?ml|md|sh|json)$")


def _rows():
    lines = GUARDRAILS_PATH.read_text(encoding="utf-8").splitlines()
    for line in lines:
        if not line.startswith("| GR-"):
            continue
        columns = [cell.strip() for cell in line.strip().strip("|").split("|")]
        assert len(columns) >= 5, f"Malformed GUARDRAILS.md row: {line!r}"
        yield columns[0], columns[-1]


def test_guardrails_file_exists():
    assert GUARDRAILS_PATH.is_file(), "GUARDRAILS.md must exist at the repository root"


def test_every_guardrail_row_has_rows():
    rows = list(_rows())
    assert len(rows) >= 1, "GUARDRAILS.md must list at least one guardrail row"


def test_every_guardrail_id_is_unique():
    ids = [guardrail_id for guardrail_id, _ in _rows()]
    assert len(ids) == len(set(ids)), f"Duplicate guardrail IDs in GUARDRAILS.md: {ids}"


def test_every_guardrail_row_has_a_non_empty_test_location():
    for guardrail_id, test_location in _rows():
        assert test_location, f"{guardrail_id} has an empty Test/CI location column"


def test_every_referenced_test_file_exists_in_the_repository():
    missing = []
    for guardrail_id, test_location in _rows():
        paths = [span for span in re.findall(r"`([^`]+)`", test_location) if _PATH_LIKE.search(span)]
        assert paths, f"{guardrail_id} names no path-shaped test or CI file in {test_location!r}"
        for path in paths:
            if not (REPO_ROOT / path).is_file():
                missing.append(f"{guardrail_id}: {path}")
    assert not missing, "GUARDRAILS.md references missing files: " + ", ".join(missing)
