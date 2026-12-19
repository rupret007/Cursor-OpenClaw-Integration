import json

import pytest

from services.andrea_sync.storyboard import activity_payload

BAND_ACTIVITY = {
    "activity_id": "show-42", "category": "booking", "action": "booking.confirmed",
    "title": "Show confirmed", "summary": "Venue confirmed the date.", "channel": "iMessage",
}


def test_storyboard_ingest_has_stable_artist_scoped_reference_and_explicit_fields():
    payload = activity_payload(**BAND_ACTIVITY)
    assert json.loads(json.dumps(payload)) == {
        "category": "booking", "action": "booking.confirmed", "title": "Show confirmed",
        "summary": "Venue confirmed the date.", "channel": "iMessage",
        "externalRef": "andrea:show-42", "metadata": {"source": "andrea"},
    }
    retry = activity_payload(**{**BAND_ACTIVITY, "summary": "Updated details.", "channel": None})
    assert retry["externalRef"] == payload["externalRef"]
    assert "channel" not in retry


@pytest.mark.parametrize("change", [
    {"category": "band"}, {"activity_id": " "}, {"activity_id": "x" * 244}, {"title": "🎸" * 126},
    {"action": ""}, {"summary": "x" * 4001}, {"channel": " "},
])
def test_storyboard_rejects_invalid_ingest_fields(change):
    with pytest.raises(ValueError):
        activity_payload(**{**BAND_ACTIVITY, **change})
