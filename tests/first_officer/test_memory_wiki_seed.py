import json
import os
from pathlib import Path
import stat
import subprocess
import sys

import pytest


REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "first-officer/memory_phase2.py"
sys.path.insert(0, str(REPO / "first-officer"))
import memory_phase2 as memory  # noqa: E402


def run(tmp, *args, env_extra=None):
    env = os.environ.copy()
    env["HOME"] = str(tmp / "home")
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["ANDREA_WORKSPACE"] = str(tmp / "empty-workspace")
    (tmp / "home").mkdir(exist_ok=True)
    (tmp / "empty-workspace").mkdir(exist_ok=True)
    if env_extra:
        env.update(env_extra)
    return subprocess.run(
        [sys.executable, "-B", str(SCRIPT), "seed", *args],
        cwd=tmp, env=env, text=True, capture_output=True, check=False,
    )


def sources(tmp):
    memory_file = tmp / "MEMORY.md"
    user_file = tmp / "USER.md"
    memory_file.write_text("Jeff prefers short answers.\n", encoding="utf-8")
    user_file.write_text("User lives in Chicago.\n", encoding="utf-8")
    return memory_file, user_file


def test_dry_run_and_apply_are_idempotent_and_preserve_edits(tmp_path):
    memory_file, user_file = sources(tmp_path)
    vault = tmp_path / "wiki"
    args = ["--vault", str(vault), "--agent", "andrea", "--memory", str(memory_file), "--user", str(user_file)]
    dry = run(tmp_path, "--dry-run", *args)
    assert dry.returncode == 0, dry.stderr
    preview = json.loads(dry.stdout)
    assert preview["mode"] == "dry-run" and preview["writes"] == 0
    assert {item["action"] for item in preview["actions"]} == {"seed"}
    assert not vault.exists()
    assert memory_file.read_text(encoding="utf-8") == "Jeff prefers short answers.\n"
    first = run(tmp_path, "--apply", *args)
    assert first.returncode == 0, first.stderr
    applied = json.loads(first.stdout)
    assert applied["writes"] == 2
    note = vault / "andrea" / "memory.md"
    user_note = vault / "andrea" / "user.md"
    assert "Jeff prefers short answers." in note.read_text(encoding="utf-8")
    assert "User lives in Chicago." in user_note.read_text(encoding="utf-8")
    assert stat.S_IMODE(note.stat().st_mode) == 0o600
    assert stat.S_IMODE(vault.stat().st_mode) == 0o700
    assert stat.S_IMODE((vault / "andrea").stat().st_mode) == 0o700
    note.write_text("# Memory\n\nEdited by the owner.\n", encoding="utf-8")
    note.chmod(0o600)
    memory_file.write_text("A later source change.\n", encoding="utf-8")
    second = run(tmp_path, "--apply", *args)
    assert second.returncode == 0, second.stderr
    again = json.loads(second.stdout)
    assert again["writes"] == 0
    assert note.read_text(encoding="utf-8") == "# Memory\n\nEdited by the owner.\n"
    assert any(item["note"] == "memory.md" and item["action"] == "preserved" for item in again["actions"])
    assert memory_file.read_text(encoding="utf-8") == "A later source change.\n"


def test_missing_explicit_source_and_codex_jeff_do_not_write(tmp_path):
    vault = tmp_path / "wiki"
    missing = run(tmp_path, "--apply", "--vault", str(vault), "--memory", str(tmp_path / "absent.md"))
    assert missing.returncode == 2
    assert not vault.exists()
    hidden = tmp_path / ".codex-jeff"
    hidden.mkdir()
    sentinel = hidden / "auth.json"
    sentinel.write_text("super-secret-token", encoding="utf-8")
    refused = run(tmp_path, "--apply", "--vault", str(hidden / "wiki"), "--memory", str(tmp_path / "MEMORY.md"))
    assert refused.returncode == 2
    assert "super-secret-token" not in refused.stdout + refused.stderr
    assert sentinel.read_text(encoding="utf-8") == "super-secret-token"
    assert not (hidden / "wiki").exists()


def test_default_agent_is_main_or_the_live_config(tmp_path):
    memory_file, user_file = sources(tmp_path)
    vault = tmp_path / "wiki"
    dry = run(
        tmp_path, "--dry-run", "--vault", str(vault),
        "--memory", str(memory_file), "--user", str(user_file),
    )
    assert dry.returncode == 0, dry.stderr
    body = json.loads(dry.stdout)
    assert body["agent"] == "main"
    assert body["vault"].endswith("/main")
    assert body["writes"] == 0
    assert not vault.exists()
    config = tmp_path / "openclaw.json"
    config.write_text(json.dumps({"agents": {"entries": {"ops": {"id": "ops"}}}}), encoding="utf-8")
    chosen = memory.live_agent_id({"HOME": str(tmp_path / "home"), "FO_OPENCLAW_CONFIG": str(config)})
    assert chosen == "ops"
    config.write_text(json.dumps({"agents": {"entries": {"main": {}, "ops": {}}}}), encoding="utf-8")
    assert memory.live_agent_id({"HOME": str(tmp_path / "home"), "FO_OPENCLAW_CONFIG": str(config)}) == "main"
    assert memory.live_agent_id({"HOME": str(tmp_path / "empty-home")}) == "main"
    hidden = tmp_path / ".codex-jeff" / "openclaw.json"
    hidden.parent.mkdir()
    hidden.write_text("{}", encoding="utf-8")
    with pytest.raises(memory.PreflightError, match="private path"):
        memory.live_agent_id({"FO_OPENCLAW_CONFIG": str(hidden)})


def test_home_apply_requires_allow_live(tmp_path, monkeypatch):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(memory, "home_directories", lambda: {home.resolve()})
    vault = home / "vault"
    env = {"ANDREA_WORKSPACE": str(tmp_path / "empty")}
    (tmp_path / "empty").mkdir()
    with pytest.raises(memory.PreflightError, match="allow-live"):
        memory.seed_wiki("andrea", vault, None, None, env=env, apply=True, allow_live=False)
    assert not vault.exists()
    preview = memory.seed_wiki("andrea", vault, None, None, env=env, apply=False, allow_live=False)
    assert preview["writes"] == 0
    assert not vault.exists()
