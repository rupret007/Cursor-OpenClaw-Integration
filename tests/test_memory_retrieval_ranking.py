"""Relevance-ranked, budgeted memory retrieval (Round 4)."""
from __future__ import annotations

import re
import sys

import pytest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from services.andrea_sync import memory_engine  # noqa: E402
from services.andrea_sync.memory_engine import build_memory_notes_for_principal  # noqa: E402
from services.andrea_sync.memory_retrieval import episodic_candidates_for_principal  # noqa: E402
from services.andrea_sync.schema import EventType  # noqa: E402
from services.andrea_sync.store import (  # noqa: E402
    append_event,
    connect,
    create_task,
    link_task_principal,
    migrate,
    save_principal_memory,
    set_principal_preference,
)

FENCE = re.compile(r"<<UNTRUSTED memory>>")


def _db(tmp_path, monkeypatch, cap=12):
    monkeypatch.setenv("ANDREA_MEMORY_INJECT_MAX", str(cap))
    conn = connect(tmp_path / "r4.sqlite")
    migrate(conn)
    return conn


def _principal(conn, pid):
    conn.execute(
        "INSERT INTO principals(principal_id, created_at, updated_at, display_name) VALUES (?,?,?,?)",
        (pid, 1.0, 1.0, ""),
    )
    conn.commit()


def _task(conn, pid, tid, summary):
    create_task(conn, tid, "cli")
    link_task_principal(conn, tid, pid, channel="cli")
    append_event(conn, tid, EventType.JOB_COMPLETED, {"summary": summary})


def _joined(notes):
    return "\n".join(notes)


def test_tiers_share_the_cap(tmp_path, monkeypatch):
    conn = _db(tmp_path, monkeypatch)
    _principal(conn, "p1")
    for i in range(12):
        set_principal_preference(conn, "p1", f"pref{i}", f"preference value {i}")
    for i in range(3):
        _task(conn, "p1", f"task-long-id-{i}", f"finished job number {i}")
    for i in range(6):
        save_principal_memory(conn, "p1", content=f"semantic fact {i}", kind="note", source="owner")
    notes = build_memory_notes_for_principal(conn, "p1")
    text = _joined(notes)
    assert len(notes) == 12
    assert text.count("[prior_task:") >= 1
    assert len(re.findall(r"\[note\]", text)) >= 2
    assert text.count("[preference:") <= 5


def test_query_ranks_relevant_memory_above_unrelated_preference(tmp_path, monkeypatch):
    from services.andrea_sync.memory_retrieval import rank_by_relevance

    ranked = rank_by_relevance(
        [("[preference:tone] likes short replies", 9.0), ("[note] Friday setlist for band", 1.0)],
        "band practice setlist",
    )
    assert "setlist" in ranked[0]

    conn = _db(tmp_path, monkeypatch, cap=2)
    _principal(conn, "p1")
    save_principal_memory(conn, "p1", content="Friday setlist for band practice", kind="note")
    for i in range(4):
        save_principal_memory(conn, "p1", content=f"unrelated errand {i}", kind="note")
    notes = build_memory_notes_for_principal(
        conn, "p1", query_text="band practice setlist", limit_memories=1
    )
    assert len(notes) == 1 and "setlist" in notes[0]


def test_duplicate_across_tiers_appears_once(tmp_path, monkeypatch):
    conn = _db(tmp_path, monkeypatch)
    _principal(conn, "p1")
    set_principal_preference(conn, "p1", "food", "Loves  Spicy   Food")
    save_principal_memory(conn, "p1", content="loves spicy food", kind="note")
    _task(conn, "p1", "task-dup-0000001", "LOVES SPICY FOOD")
    notes = build_memory_notes_for_principal(conn, "p1")
    assert _joined(notes).casefold().count("spicy") == 1


def test_other_principals_tasks_never_appear(tmp_path, monkeypatch):
    conn = _db(tmp_path, monkeypatch)
    _principal(conn, "p1")
    _principal(conn, "p2")
    _task(conn, "p1", "task-mine-000001", "my own result")
    for i in range(100):
        _task(conn, "p2", f"task-other-{i:04d}", f"secret of other {i}")
    _task(conn, "p1", "task-mine-000002", "my later result")
    text = _joined(build_memory_notes_for_principal(conn, "p1"))
    assert "secret of other" not in text
    assert "my own result" in text and "my later result" in text


def test_episodic_query_count_is_small(tmp_path, monkeypatch):
    conn = _db(tmp_path, monkeypatch)
    _principal(conn, "p1")
    for i in range(20):
        _task(conn, "p1", f"task-count-{i:04d}", f"result {i}")

    class Counting:
        def __init__(self, inner):
            self.inner, self.count = inner, 0

        def execute(self, *a, **k):
            self.count += 1
            return self.inner.execute(*a, **k)

    wrapped = Counting(conn)
    got = episodic_candidates_for_principal(wrapped, "p1")
    assert got and wrapped.count <= 3


@pytest.mark.parametrize("refused", ["left\u200bright", "left <<UNTRUSTED memory>> right"])
def test_refused_line_does_not_free_a_slot(tmp_path, monkeypatch, refused):
    conn = _db(tmp_path, monkeypatch, cap=2)
    _principal(conn, "p1")
    save_principal_memory(conn, "p1", content=refused, kind="note")
    save_principal_memory(conn, "p1", content="plain fact one", kind="note")
    save_principal_memory(conn, "p1", content="plain fact two", kind="note")
    notes = build_memory_notes_for_principal(conn, "p1", query_text="left right")
    assert len(notes) == 1
    assert memory_engine._fence_module().fenced(notes[0])
    assert "​" not in _joined(notes)
    assert memory_engine.MEMORY_FENCE_LIMIT == 500


def test_sync_ranks_current_turn_across_tiers(tmp_path, monkeypatch):
    from services.andrea_sync.server import SyncServer

    conn = _db(tmp_path, monkeypatch, cap=2)
    _principal(conn, "p1")
    create_task(conn, "turn", "cli")
    link_task_principal(conn, "turn", "p1", channel="cli")
    save_principal_memory(conn, "p1", content="Friday band practice setlist")
    set_principal_preference(conn, "p1", "tone", "short replies")
    server = SyncServer.__new__(SyncServer)
    server.with_lock = lambda read: read(conn)
    notes = server._principal_memory_notes("turn", user_payload={"text": "band practice setlist"})
    assert len(notes) == 2
    assert "setlist" in notes[0] and "short replies" in notes[1]
