import json
from pathlib import Path
import sys
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
import text_gateway as relay


def poll(fence, value):
    return fence.enter("getUpdates", "POST", "/getUpdates", ["application/json; charset=utf-8"],
                       json.dumps({"offset": value}).encode())


@pytest.mark.parametrize("initial", [None, "0", "-1", " 102", "102.0", "01", "9007199254740992"])
def test_require_supervisor_offset(initial):
    with pytest.raises(ValueError):
        relay.PollFence(initial)


def test_no_poll_until_exact_handoff_then_only_observed_updates():
    fence = relay.PollFence("102")
    gateway = Mock()
    for value in (101, 103, 0, -1, "102", 102.0, True, None):
        with pytest.raises(ValueError), poll(fence, value):
            pytest.fail("forwarded invalid poll")
    with poll(fence, 102) as offset:
        with pytest.raises(ValueError), poll(fence, 102):
            pytest.fail("overlapping poll")
        fence.observe(offset, [{"update_id": 102}, {"update_id": 105}], gateway)
    gateway.observe.assert_called_once()
    with pytest.raises(ValueError), poll(fence, 105):
        pytest.fail("allowed an offset not tied to a returned update")
    with poll(fence, 103) as offset:
        fence.observe(offset, [{"update_id": 105}], gateway)
    with pytest.raises(TimeoutError), poll(fence, 106):
        raise TimeoutError()
    with pytest.raises(ValueError), poll(fence, 103):
        pytest.fail("reverted after timeout")
    with poll(fence, 106) as offset:
        fence.observe(offset, [], gateway)


def test_durable_ingress_failure_cannot_advance():
    fence = relay.PollFence("1")
    gateway = Mock()
    gateway.observe.side_effect = OSError()
    with pytest.raises(OSError), poll(fence, 1) as offset:
        fence.observe(offset, [{"update_id": 1}], gateway)
    with pytest.raises(ValueError), poll(fence, 2):
        pytest.fail("advanced on failure")


@pytest.mark.parametrize("updates", [[101], [103, 102], [102, 102], [False], [2**53]])
def test_bad_batch_never_reaches_inbox(updates):
    gateway = Mock()
    fence = relay.PollFence("102")
    with pytest.raises(ValueError), poll(fence, 102) as offset:
        fence.observe(offset, [{"update_id": n} for n in updates], gateway)
    gateway.observe.assert_not_called()


@pytest.mark.parametrize("method, verb, path, content_types, data", [
    ("GETUPDATES", "GET", "/", ["application/json"], b'{"offset":102}'),
    ("getUpdates", "POST", "/?offset=999", ["application/json"], b'{"offset":102}'),
    ("getUpdates", "POST", "/", ["application/json"], b'{"offset":999,"offset":102}'),
    ("getUpdates", "POST", "/", ["application/json"], b'{"offset":102,"Offset":999}'),
    ("getUpdates", "POST", "/", ["application/json", "application/json"], b'{"offset":102}'),
    ("getUpdates", "POST", "/", ["application/x-www-form-urlencoded"], b'offset=102'),
    ("deleteWebhook", "POST", "/", ["application/json"], b'{"drop_pending_updates":true}'),
    ("deleteWebhook", "POST", "/", ["application/json"], b'{"drop_pending_updates":0}'),
    ("setWebhook", "POST", "/", ["application/json"], b'{}'),
    ("logOut", "POST", "/", ["application/json"], b'{}'),
    ("close", "POST", "/", ["application/json"], b'{}'),
])
def test_refuse_alternate_encodings_and_disruptive_methods(method, verb, path, content_types, data):
    with pytest.raises(ValueError), relay.PollFence("102").enter(method, verb, path, content_types, data):
        pytest.fail("invalid method forwarded")


def test_other_routes_and_nonpurging_startup_preserved():
    fence = relay.PollFence("102")
    for method in ("deleteWebhook", "getMe", "sendChatAction", "sendMessage"):
        with fence.enter(method, "POST", "/", ["application/json"], b'{}') as offset:
            assert offset is None


def test_no_credentials_loaded_without_handoff(monkeypatch):
    monkeypatch.delenv("PILOT_START_OFFSET", raising=False)
    monkeypatch.setattr(relay, "isolated_tokens", Mock())
    with pytest.raises(ValueError):
        relay.run(True, object())
    relay.isolated_tokens.assert_not_called()


def test_revoke_during_long_poll_and_finish_existing_reply():
    permit = Mock(return_value=True)
    fence = relay.PollFence("102", permit)
    gateway = Mock()
    with poll(fence, 102) as offset:
        permit.return_value = False
        assert fence.status(True) == dict(ready=False, polling=False, draining=True, pollInFlight=True)
        fence.observe(offset, [{"update_id": 102}], gateway)
    gateway.observe.assert_called_once_with([{"update_id": 102}])
    permit.return_value = True
    assert fence.status(True)["pollInFlight"] is False
    for value in (102, 103):
        with pytest.raises(ValueError), poll(fence, value):
            pytest.fail("resumed after drain")
    with pytest.raises(ValueError), fence.enter("deleteWebhook", "POST", "/", ["application/json"], b"{}"):
        pytest.fail("webhook mutation during drain")
    with fence.enter("sendMessage", "POST", "/", ["application/json"], b"{}") as offset:
        assert offset is None


def test_removed_permit_checked_without_health_probe():
    permit = Mock(side_effect=[True, False])
    fence = relay.PollFence("102", permit)
    with pytest.raises(ValueError), poll(fence, 102):
        pytest.fail("new poll admitted")
    assert not fence.lock.locked()


def test_missing_permit_refuses_before_loading_tokens(monkeypatch):
    monkeypatch.setenv("PILOT_START_OFFSET", "102")
    monkeypatch.setattr(relay, "poll_permitted", lambda: False)
    monkeypatch.setattr(relay, "isolated_tokens", Mock())
    with pytest.raises(ValueError):
        relay.run(True, object())
    relay.isolated_tokens.assert_not_called()
