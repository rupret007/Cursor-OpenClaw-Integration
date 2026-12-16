"""One supervised read-pilot poller. Never search for a credential or repair state."""

from contextlib import closing
import grp
import hashlib
import hmac
import http.client
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import tempfile
import time

from andrea_read_probe import service_credential, unique_fields
from text_bridge import require

NODE_ROOT = Path("/opt/andrea-read-7f46f979")
NODE = NODE_ROOT / "node"
OPENCLAW = NODE_ROOT / "gateway/node_modules/openclaw/openclaw.mjs"
PLUGIN_ROOT = Path("/opt/andrea-first-officer")
PLUGIN = PLUGIN_ROOT / "round6/runtime/first-officer-conductor.mjs"
MANIFEST = "105773282257c02c960751d090c5d1a3bf7bdd84f71d6cd1fc38a8f4d0862cb1"
STATE = Path("/var/lib/private/andrea-poller/state")
PORT = 39743


def pinned(path, expected):
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o222)
    with path.open("rb") as stream:
        require(hashlib.file_digest(stream, "sha256").hexdigest() == expected)


def verify_release():
    pinned(NODE, "33a44002e9325102d5c6b62ded489d780fa5de598991538bc3c83187718ce48f")
    pinned(OPENCLAW, "fca855a910792b669426b4a64e69743e5dd74f7df84f110df7c7e0881b530b3e")
    manifest = PLUGIN_ROOT / "SHA256SUMS"
    pinned(manifest, MANIFEST)
    expected = {manifest}
    for line in manifest.read_text().splitlines():
        checksum, name = line.split("  ", 1)
        path = PLUGIN_ROOT / name
        require(path.resolve() == path and path.is_relative_to(PLUGIN_ROOT) and path not in expected)
        pinned(path, checksum)
        expected.add(path)
    require(PLUGIN in expected)
    for path in [PLUGIN_ROOT, *PLUGIN_ROOT.rglob("*")]:
        if path not in expected:
            info = path.lstat()
            require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o222)


def check_offset(state, token, start):
    require(re.fullmatch(r"[1-9][0-9]{0,15}", start) and int(start) < 2**53)
    path = state / "state/openclaw.sqlite"
    require(path.resolve() == path)
    for directory in (state, path.parent):
        info = directory.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077)
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
            and not info.st_mode & 0o077)
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        rows = db.execute("SELECT entry_key,value_json,created_at,expires_at FROM plugin_state_entries "
                          "WHERE plugin_id='telegram' AND namespace='telegram.update-offsets' LIMIT 2").fetchall()
        require(len(rows) == 1)
        account, raw, created, expires = rows[0]
        require(account == "default" and expires is None and type(created) is int
                and 0 <= int(time.time() * 1000) - created < 6 * 86400000)
        v = json.loads(raw, object_pairs_hook=unique_fields)
        require(set(v) == {"version", "botId", "lastUpdateId", "tokenFingerprint"}
                and type(v["version"]) is int and v["version"] == 3
                and v["botId"] == token.partition(b":")[0].decode("ascii")
                and type(v["lastUpdateId"]) is int and v["lastUpdateId"] + 1 == int(start)
                and hmac.compare_digest(v["tokenFingerprint"], hashlib.sha256(token).hexdigest()[:16]))
        require(not db.execute("SELECT 1 FROM channel_ingress_events WHERE channel_id='telegram' "
                               "AND (account_id IS NOT 'default' OR status IS NOT 'completed') LIMIT 1").fetchone())


def check_boundary():
    require(os.getuid() == os.geteuid() != 0 and os.getgid() == os.getegid() != 0)
    group = grp.getgrnam("andrea-poller")
    require(not group.gr_mem and set(os.getgroups()) - {os.getgid()} == {group.gr_gid})
    require(os.listdir("/sys/class/net") == ["lo"])
    status = dict(line.split(":", 1) for line in Path("/proc/self/status").read_text().splitlines())
    require(int(status["CapEff"], 16) == 0 and int(status["NoNewPrivs"]) == 1)
    for name in ("docker.sock", "systemd/private", "dbus/system_bus_socket", "tailscale/tailscaled.sock",
                 "containerd/containerd.sock", "user"):
        require(not os.path.lexists("/run/" + name))
    sock = Path("/run/andrea-model/pro.sock").lstat()
    require(stat.S_ISSOCK(sock.st_mode) and sock.st_uid == 0 and sock.st_gid == group.gr_gid
            and stat.S_IMODE(sock.st_mode) == 0o660)
    require(not any(os.access(path, os.R_OK) for path in (
        "/root", "/var/lib/andrea-pro-pilot", "/var/lib/andrea-relay", "/var/lib/andrea-read-pair")))
    require(os.listdir(os.environ["CREDENTIALS_DIRECTORY"]) == ["telegram-local"])


def relay_idle():
    with closing(http.client.HTTPConnection("127.0.0.1", 38742, timeout=12)) as conn:
        conn.request("GET", "/readyz")
        response = conn.getresponse()
        body = response.read(4097)
        require(response.status == 200 and len(body) <= 4096)
        obj = json.loads(body, object_pairs_hook=unique_fields)
        require(obj.get("ready") is True and obj.get("polling") is False)


def config(owner, token_file):
    require(re.fullmatch(r"[1-9][0-9]{0,15}", owner) and int(owner) < 2**53)
    return dict(
        gateway=dict(mode="local", bind="loopback", auth=dict(mode="none")),
        logging=dict(level="silent", consoleLevel="silent"),
        plugins=dict(load=dict(paths=[str(PLUGIN)]), entries={
            "first-officer-conductor": dict(enabled=True, hooks=dict(allowConversationAccess=True))}),
        tools=dict(deny=["*"]),
        agents=dict(defaults=dict(model=dict(primary="openai/gpt-6-astra", fallbacks=[]), thinkingDefault="low")),
        channels=dict(telegram=dict(enabled=True, apiRoot="http://127.0.0.1:38742",
                                    tokenFile=str(token_file), dmPolicy="allowlist", allowFrom=[owner],
                                    groupPolicy="disabled", execApprovals=dict(enabled=False, approvers=[owner]))))


def main():
    os.umask(0o077)
    check_boundary()
    verify_release()
    token = service_credential("telegram-local").removesuffix(b"\n")
    require(re.fullmatch(rb"[1-9][0-9]{5,11}:[A-Za-z0-9_-]{40,}", token)
            and token.partition(b":")[0].decode("ascii") == os.environ["ANDREA_TELEGRAM_BOT_ID"])
    check_offset(STATE, token, os.environ["PILOT_START_OFFSET"])
    owner = os.environ["ANDREA_TEXT_OWNER"]
    require(owner != os.environ["ANDREA_TELEGRAM_BOT_ID"])
    settings = config(owner, Path(os.environ["CREDENTIALS_DIRECTORY"]) / "telegram-local")
    relay_idle()
    home = Path(tempfile.mkdtemp(dir="/tmp", prefix="andrea-poller-"))
    conf = home / "config.json"
    with conf.open("x") as f:
        json.dump(settings, f)
    os.chdir(home)
    env = dict(HOME=str(home), PATH=f"{NODE_ROOT}:/usr/bin:/bin", FO_LOCAL_NODE="bobserver",
               CREDENTIALS_DIRECTORY=os.environ["CREDENTIALS_DIRECTORY"],
               FO_ANDREA_PRO_SOCKET="1", OPENCLAW_CONFIG_PATH=str(conf),
               OPENCLAW_STATE_DIR=str(STATE), OPENCLAW_NO_RESPAWN="1")
    os.execve(NODE, [str(NODE), str(OPENCLAW), "gateway", "run", "--port", str(PORT)], env)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        raise SystemExit("Private poller startup refused") from None
