"""Round 14: the standardized event-category helper in
services/andrea_sync/observability.py stays opt-in and stays inside the
four named categories (route, quota, tool, delivery)."""
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from services.andrea_sync.observability import EVENT_CATEGORIES, category_event  # noqa: E402


def test_event_categories_are_the_four_round_14_kinds():
    assert EVENT_CATEGORIES == ("route", "quota", "tool", "delivery")


def test_category_event_rejects_unknown_category():
    with pytest.raises(ValueError):
        category_event("unknown", "something_happened")


@pytest.mark.parametrize("category", EVENT_CATEGORIES)
def test_category_event_is_opt_in_and_prefixes_the_event_name(category, monkeypatch, capsys):
    monkeypatch.delenv("ANDREA_SYNC_STRUCTURED_LOG", raising=False)
    category_event(category, "example", detail="x")
    assert capsys.readouterr().out == ""

    monkeypatch.setenv("ANDREA_SYNC_STRUCTURED_LOG", "1")
    category_event(category, "example", detail="x")
    row = json.loads(capsys.readouterr().out.strip())
    assert row["event"] == f"{category}.example"
    assert row["detail"] == "x"
