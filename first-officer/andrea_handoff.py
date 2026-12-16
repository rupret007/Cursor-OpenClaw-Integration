"""Confined Telegram cursor transfer. No database or token crosses the host."""
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys

NODE = "/opt/andrea-read-7f46f979/node"
HELPER = "/opt/andrea-handoff/andrea-offset.mjs"
STORE = Path("/etc/credstore.encrypted")
STATE = "/var/lib/private/andrea-poller/state"
BASE = (
    "PrivateNetwork=yes", "PrivateDevices=yes", "PrivateTmp=yes", "NoNewPrivileges=yes",
    "ProtectSystem=strict", "ProtectHome=yes", "ProtectProc=invisible", "ProcSubset=pid",
    "ProtectControlGroups=yes", "ProtectKernelModules=yes", "ProtectKernelTunables=yes",
    "TemporaryFileSystem=/run:ro", "CapabilityBoundingSet=", "RestrictNamespaces=yes",
    "RestrictSUIDSGID=yes", "LimitCORE=0", "RuntimeMaxSec=35", "UMask=0077",
    "Environment=HOME=/nonexistent", "StandardError=null",
)


def require(value):
    if not value:
        raise ValueError("handoff refused")


def stage(mode, properties, data=b""):
    cmd = ["/usr/bin/systemd-run", "--wait", "--pipe", "--quiet", "--collect",
           "--expand-environment=no"]
    for prop in (*BASE, *properties):
        cmd.extend(["-p", prop])
    cmd.extend([NODE, HELPER, mode])
    result = subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=41, check=True, env={"PATH": "/usr/bin:/bin"})
    if mode == "--seed":
        require(result.stdout == b"")
    else:
        require(len(result.stdout) <= 128 and re.fullmatch(
            rb"\[[0-9]+,[0-9]+\]\.[a-f0-9]{64}", result.stdout))
    return result.stdout


def snapshot(uid):
    require(uid > 0)
    folder = Path(pwd.getpwuid(uid).pw_dir) / ".openclaw/state"
    require(folder.resolve() == folder and folder.stat().st_uid == uid)
    props = [f"User={uid}", "PrivateUsers=yes"]
    for suffix in ("", "-wal", "-shm"):
        file = folder / ("openclaw.sqlite" + suffix)
        if suffix and not os.path.lexists(file):
            continue
        info = file.lstat()
        require(file.is_file() and file.resolve() == file and info.st_uid == uid
                and info.st_nlink == 1 and not info.st_mode & 0o077)
        props.append(f"BindReadOnlyPaths={file}:/run/andrea-source/{file.name}")
    return stage("--snapshot", props)


def credential(name):
    require(name in ("telegram-local", "telegram-upstream"))
    return f"LoadCredentialEncrypted={name}:{STORE}/andrea-{name}"


def attest(record):
    return stage("--attest", ["DynamicUser=yes", credential("telegram-local"),
                              credential("telegram-upstream")], record)


def fenced(uid):
    require(not os.path.lexists("/run/andrea-cutover/ready"))
    require(not os.path.lexists("/run/andrea-cutover/poll/permit"))
    for unit in ("andrea-read-poller.service", "andrea-read-relay.socket", "andrea-read-relay.service"):
        result = subprocess.run(["/usr/bin/systemctl", "show", "-p", "ActiveState", "--value", unit],
                                check=True, capture_output=True, timeout=5)
        require(result.stdout.strip() == b"inactive")
    result = subprocess.run(["/usr/sbin/runuser", "-u", pwd.getpwuid(uid).pw_name, "--",
                             "/usr/bin/env", "-i", f"XDG_RUNTIME_DIR=/run/user/{uid}",
                             "/usr/bin/systemctl", "--user", "show", "openclaw-gateway.service",
                             "-p", "ActiveState", "-p", "LoadState", "-p", "MainPID"],
                            check=True, capture_output=True, timeout=5)
    require(sorted(result.stdout.splitlines()) == [b"ActiveState=inactive", b"LoadState=masked", b"MainPID=0"])


def transfer(uid, seed=False, before_seed=None):
    fenced(uid)
    packet = attest(snapshot(uid))
    fenced(uid)
    if seed:
        require(callable(before_seed))
        before_seed()
        stage("--seed", ["DynamicUser=yes", "User=andrea-read-poller", "StateDirectory=andrea-poller",
                         "StateDirectoryMode=0700", f"Environment=OPENCLAW_STATE_DIR={STATE}",
                         credential("telegram-local")], packet)
        fenced(uid)
        return packet


def main(args):
    require(os.getuid() == os.geteuid() == 0 and len(args) == 2)
    mode, owner = args
    uid = pwd.getpwnam(owner).pw_uid
    require(uid > 0)
    if mode == "--check-source":
        snapshot(uid)
        print("Source checkpoint readable and consistent")
    else:
        require(mode == "--verify")
        transfer(uid)
        print("Bot binding verified")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        raise SystemExit("Cursor handoff unavailable") from None
