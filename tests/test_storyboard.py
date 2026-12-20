import json

import pytest

from services.andrea_sync.storyboard import activity_payload, post_activity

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


def test_post_activity_makes_zero_http_calls_by_default(monkeypatch):
    monkeypatch.delenv("ANDREA_STORYBOARD_INGEST", raising=False)
    monkeypatch.delenv("ANDREA_STORYBOARD_BASE_URL", raising=False)
    payload = activity_payload(**BAND_ACTIVITY)

    def poster(url, body):
        raise AssertionError("post_activity must not POST when ingest is disabled")

    assert post_activity(payload, poster=poster) is None


def test_post_activity_sends_to_the_configured_base_url_when_enabled(monkeypatch):
    monkeypatch.setenv("ANDREA_STORYBOARD_INGEST", "1")
    monkeypatch.setenv("ANDREA_STORYBOARD_BASE_URL", "https://bandduder.example")
    payload = activity_payload(**BAND_ACTIVITY)
    calls = []

    def poster(url, body):
        calls.append((url, body))
        return {"ok": True}

    result = post_activity(payload, poster=poster)
    assert result == {"ok": True}
    assert calls == [("https://bandduder.example/audit-events/ingest", payload)]
    assert payload["externalRef"] == "andrea:show-42"


def test_post_activity_requires_https_base_url_when_enabled(monkeypatch):
    monkeypatch.setenv("ANDREA_STORYBOARD_INGEST", "1")
    monkeypatch.setenv("ANDREA_STORYBOARD_BASE_URL", "http://bandduder.example")
    payload = activity_payload(**BAND_ACTIVITY)
    with pytest.raises(ValueError):
        post_activity(payload, poster=lambda url, body: {})


def test_post_activity_rejects_a_payload_without_the_andrea_external_ref(monkeypatch):
    monkeypatch.setenv("ANDREA_STORYBOARD_INGEST", "1")
    monkeypatch.setenv("ANDREA_STORYBOARD_BASE_URL", "https://bandduder.example")
    with pytest.raises(ValueError):
        post_activity({"category": "booking"}, poster=lambda url, body: {})
