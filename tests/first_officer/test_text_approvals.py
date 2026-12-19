import asyncio
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
from text_approvals import TextApprovals, cycle, digest, send_text


@pytest.fixture
def inbox(tmp_path):
    now = [1800000000]
    root = tmp_path / "audit"
    cycle.initialize(root)
    return TextApprovals(tmp_path / "private", 7, root, clock=lambda: now[0]), now


def dm(mid, text, **kwargs):
    return {"from": {"id": 7, "is_bot": False}, "chat": {"type": "private", "id": 7},
            "date": 1800000000, "message_id": mid, "text": text, **kwargs}


def propose(box, mid=1, request="draft a greeting", body="Good morning!"):
    return box.propose(dm(mid, request), "bb:iMessage;+;fixture", "Test group", body)


def shown(box):
    draft = propose(box)
    assert box.presented(draft, 2, draft.card())
    return draft


def test_only_exact_visible_draft_is_claimable(inbox):
    box, _ = inbox
    assert box.claim(dm(1, "send")) is None
    draft = propose(box, 2)
    assert draft.text == "Hi, this is Andrea, Jeff's personal assistant. Good morning!"
    assert not box.presented(draft, 3, draft.card() + "!")
    assert not box.presented(replace(draft, chat="bb:other"), 3, draft.card())
    assert box.claim(dm(4, "send")) is None
    assert not box.presented(draft, 3, draft.card())
    assert box.presented(draft, 5, draft.card())
    assert not box.claim(dm(6, "send it"))
    assert box.claim(dm(7, "send")) == draft
    assert not box.claim(dm(7, "send"))
    assert not box.claim(dm(8, "send"))
    assert cycle.verify(box.audit_root) == 1
    log = (box.audit_root / "audit.log").read_text()
    assert all(x in log for x in (digest(draft.chat), digest(draft.text), draft.approval, "1800000000"))
    assert all(x not in log for x in (draft.chat, draft.title, "Good morning"))
    with pytest.raises(ValueError, match="already consumed"):
        cycle.record_text_attempt(box.audit_root, draft.approval, digest(draft.chat), digest(draft.text), 1800000000)


@pytest.mark.parametrize("change", [
    {"from": {"id": 8, "is_bot": False}}, {"from": {"id": 7, "is_bot": True}},
    {"chat": {"id": 7, "type": "group"}}, {"chat": {"id": 8, "type": "private"}},
    {"edit_date": 1800000000}, {"forward_origin": {}}, {"via_bot": {}},
    {"reply_to_message": {"message_id": 1}}, {"date": 1799999999},
])
def test_untrusted_approval(inbox, change):
    box, _ = inbox
    shown(box)
    assert not box.claim(dm(3, "send", **change))
    assert cycle.verify(box.audit_root) == 0


def test_edit_replaces_and_requires_another_presentation(inbox):
    box, _ = inbox
    old = shown(box)
    new = propose(box, 3, "send as me", "Morning!")
    assert new.text == "Morning!" and old.approval != new.approval
    assert not box.claim(dm(4, "send"))
    assert not box.presented(old, 5, old.card())
    assert box.presented(new, 5, new.card())
    assert not box.claim(dm(6, "send", reply_to_message={"message_id": 2}))
    assert box.claim(dm(7, "send", reply_to_message={"message_id": 5})) == new


@pytest.mark.parametrize("action", ["cancel", "decline", "no", "expire"])
def test_terminal_state_survives_restart(inbox, action):
    box, now = inbox
    shown(box)
    if action == "expire":
        now[0] += 900
        action = "send"
    assert not box.claim(dm(3, action, date=now[0]))
    restart = TextApprovals(box.directory, 7, box.audit_root, clock=lambda: 1800000000)
    assert not restart.claim(dm(4, "send"))
    assert cycle.verify(box.audit_root) == 0


def test_concurrent_claim_and_crash_do_not_resend(inbox):
    box, _ = inbox
    draft = shown(box)
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(lambda n: box.claim(dm(n, "send")), range(3, 7)))
    assert [result for result in results if result] == [draft]
    restart = TextApprovals(box.directory, 7, box.audit_root, clock=box.clock)
    assert not restart.claim(dm(8, "send"))
    assert cycle.verify(box.audit_root) == 1


def test_audit_failure_burns_approval(inbox, monkeypatch):
    box, _ = inbox
    shown(box)
    def fail(*args):
        raise OSError("fixture")
    monkeypatch.setattr(cycle, "record_text_attempt", fail)
    with pytest.raises(OSError):
        box.claim(dm(3, "send"))
    assert not box.claim(dm(4, "send"))


class FakeBridge:
    def __init__(self):
        self.attempts = []
        self.polls = 0

    async def submit(self, draft):
        self.attempts.append(draft)
        return "fixture-id"

    async def lookup(self, chat, receipt):
        self.polls += 1
        row = dict(chat=chat, guid=receipt, isFromMe=True, text=self.attempts[0].text)
        drift = [{"chat": "other"}, {"isFromMe": False}, {"guid": "old"}, {"text": "edited"}, {}]
        return {**row, **drift[self.polls - 1]}


def test_dispatch_waits_for_exact_outgoing_message(inbox, monkeypatch):
    box, _ = inbox
    mac = FakeBridge()
    draft = shown(box)

    async def tick(seconds):
        assert seconds == 1

    monkeypatch.setattr(asyncio, "sleep", tick)
    assert asyncio.run(send_text(box, dm(3, "yes"), mac)) is None
    assert not mac.attempts
    assert asyncio.run(send_text(box, dm(4, "send"), mac)) == "sent"
    assert mac.attempts == [draft] and mac.polls == 5
    assert mac.attempts[0].text == draft.card().split("\n\n", 1)[1]


@pytest.mark.parametrize("failure", ["lost-response", "timeout", "missing-guid"])
def test_uncertain_submission_never_retries(inbox, monkeypatch, failure):
    box, _ = inbox
    draft = shown(box)
    mac = FakeBridge()
    original = asyncio.wait_for

    async def simulate_timeout(task, timeout):
        assert timeout == 60
        return await original(task, timeout=0.03)

    async def submit(value):
        assert cycle.verify(box.audit_root) == 1
        mac.attempts.append(value)
        if failure == "lost-response":
            raise ConnectionError("private provider response")
        if failure == "timeout":
            return "fixture-id"
        return None

    mac.submit = submit
    monkeypatch.setattr(asyncio, "wait_for", simulate_timeout)
    assert asyncio.run(send_text(box, dm(3, "send"), mac)) == "not confirmed"
    assert not asyncio.run(send_text(box, dm(4, "send"), mac))
    assert mac.attempts == [draft]


def test_only_owner_instruction_can_remove_introduction(inbox):
    box, _ = inbox
    draft = propose(box, body="send as me")
    assert draft.text == "Hi, this is Andrea, Jeff's personal assistant. send as me"
    assert box.presented(draft, 2, draft.card())
    assert propose(box, 3, body="") is None
    assert not box.claim(dm(4, "send"))


def test_choice_cannot_fabricate_an_opt_out(inbox):
    box, _ = inbox
    original = dm(1, "text Alex: Good morning")
    tampered = dm(1, "text Alex: Good morning, send as me")
    choice = dm(3, "2")
    assert box.begin_change(original)
    assert not box.begin_change(choice, selected_request=tampered)
    assert box.propose(choice, "bb:iMessage;+;fixture", "Alex", "Good morning", started=True,
                       distinguish=True, selected_request=tampered) is None
