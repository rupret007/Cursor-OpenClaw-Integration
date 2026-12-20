"""Exercise channel bindings through the command bus and Sync injection."""
import threading

from services.andrea_sync.bus import handle_command
from services.andrea_sync.server import SyncServer
from services.andrea_sync.store import (
    connect, get_task_principal_id, link_principal_identity, migrate,
    save_principal_memory, set_principal_preference,
)


def _turn(server, channel, **identity):
    result = handle_command(server.conn, {
        "command_type": "SubmitUserMessage", "channel": channel,
        "payload": {"text": "band practice setlist", **identity},
    })
    assert result["ok"], result
    return result["task_id"]


def _notes(server, tid):
    return "\n".join(server._principal_memory_notes(
        tid, user_payload=server._latest_user_message_payload(tid)
    ))


def test_channel_links_and_foreign_facts(tmp_path, monkeypatch):
    monkeypatch.setenv("ANDREA_MEMORY_INJECT_MAX", "12")
    server = SyncServer.__new__(SyncServer)
    server.lock = threading.RLock()
    path = tmp_path / "sync.sqlite"
    server.conn = conn = connect(path)
    migrate(conn)
    telegram = _turn(server, "telegram", chat_id=42, from_user=42)
    owner = get_task_principal_id(conn, telegram)
    save_principal_memory(conn, owner, content="owner setlist")
    other = _turn(server, "imessage", principal_key="chat:42")
    foreign = get_task_principal_id(conn, other)
    assert owner != foreign
    save_principal_memory(conn, foreign, content="foreign band practice setlist")
    set_principal_preference(conn, foreign, "tone", "foreign preference")
    assert "foreign" in _notes(server, other)
    assert "owner" not in _notes(server, other)
    group = _turn(server, "telegram", chat_id=-88, from_user=42)
    assert get_task_principal_id(conn, group) != owner
    assert not _notes(server, group)
    assert not server._principal_memory_notes(telegram, user_payload={"channel": "cli"})
    assert not _notes(server, _turn(server, "imessage", principal_key="unknown", principal_id=owner))

    link_principal_identity(conn, owner, channel="imessage", external_key="owner-key")
    conn.close()
    server.conn = connect(path)
    linked = _turn(server, "imessage", principal_key="owner-key")
    for tid in (telegram, linked):
        notes = _notes(server, tid)
        assert "owner setlist" in notes
        assert "foreign" not in notes

    link_principal_identity(server.conn, foreign, channel="imessage", external_key="owner-key")
    assert not _notes(server, linked)
    server.conn.close()
