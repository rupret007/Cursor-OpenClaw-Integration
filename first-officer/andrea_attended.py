"""Attended Linux peer setup and recovery before the first pilot poll."""
import os
from pathlib import Path
import pwd
import re
import resource
import stat
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import andrea_audit as audit
import andrea_confirm as confirm
import andrea_pair as pair
import andrea_window as window
from andrea_pair import require

READER = Path("/etc/credstore.encrypted/andrea-reader")
PINS = HERE / "endpoints"
POOLS = ("/run/andrea-cutover", "/var/lib/andrea-poller", "/var/lib/private/andrea-poller")
UNITS = ("andrea-read-poller.service", "andrea-read-relay.socket", "andrea-read-relay.service",
         "andrea-egress.service", "andrea-supervisor.service", "andrea-pro.socket")
ROOT_UID = 0


def private(path, mode):
    info = path.lstat()
    require(path.resolve() == path and info.st_uid == ROOT_UID and stat.S_IMODE(info.st_mode) == mode)
    if mode == 0o700:
        require(stat.S_ISDIR(info.st_mode))
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size > 0)


def fenced():
    require(not any(os.path.lexists(p) for p in POOLS))
    for unit in UNITS:
        require(window.run("/usr/bin/systemctl", "show", unit, "-p", "ActiveState",
                           "--value") == b"inactive")
    require(not window.run("/usr/bin/systemctl", "list-units", "andrea-pro@*.service",
                           "--state=active,activating,deactivating,reloading", "--no-legend", "--plain"))


def peer_check():
    local, peer = pair.endpoints(PINS)
    device = pair.interface("bob", peer)
    route = window.run("/usr/sbin/ip", "-4", "route", "get", peer).decode().split()
    require(route[route.index("src")+1] == local and route[route.index("dev")+1] == device)
    pair.verify("bob")
    return local, peer


def install_peers():
    fd = audit.held()
    try:
        fenced()
        require(audit.worker(audit.STATE, audit.ANCHOR, "verify") == b"verified")
        local, peer = peer_check()
        path = pair.LINUX / "peers"
        require(path.parent.resolve() == path.parent and path.parent.stat().st_uid == ROOT_UID
                and not path.parent.stat().st_mode & 0o022)
        if not os.path.lexists(path):
            confirm.publish_verified(path, (local+"\n"+peer+"\n").encode("ascii"), 0o600)
        require(pair.endpoints(path) == (local, peer))
    finally:
        os.close(fd)


def move_record(src, dest):
    require(src.parent == dest.parent and not os.path.lexists(dest))
    src.rename(dest)
    fd = os.open(dest.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def recover(tag):
    require(re.fullmatch("[0-9a-f]{24}", tag))
    root = window.ROOT
    private(root, 0o700)
    window.exclusive(root / "lock")
    window.exclusive("/run/andrea-telegram-setup.lock")
    require(not os.path.lexists(root / "pending"))
    held, retiring, done = (root / (phase + tag) for phase in ("hold-", "retiring-", "restored-"))
    records = list(root.glob("hold-*")) + list(root.glob("retiring-*"))
    require(len(records) == 1 and records[0] in (held, retiring) and not os.path.lexists(done))
    record = records[0]
    private(record, 0o600)
    current, uid, expected = record.read_text("ascii").split()
    require(current == tag and int(uid) > 0 and re.fullmatch("[0-9a-f]{64}", expected))
    account = pwd.getpwuid(int(uid))
    fenced()
    private(READER.parent, 0o700)
    saved = READER.with_name(".andrea-reader.retired-" + tag)
    exists = os.path.lexists(READER)
    if exists:
        private(READER, 0o400)
    if os.path.lexists(saved):
        require(record == retiring and not exists)
        private(saved, 0o400)
    if record == held or exists:
        require(window.state(account) == dict(LoadState="masked", ActiveState="inactive", MainPID="0"))
    if os.path.lexists(pair.LINUX / "scope.complete"):
        require(exists or os.path.lexists(saved))
    require(input("Verify the Mini pilot is unloaded and no poll was admitted. Type OFFLINE to restore: ")
            == "OFFLINE")
    fenced()
    if record == held:
        move_record(held, retiring)
    if exists:
        move_record(READER, saved)
        private(saved, 0o400)
    fenced()
    window.restore(account, tag, expected)
    move_record(retiring, done)


def main(args):
    require(os.getuid() == os.geteuid() == 0)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    if args == ["--check"]:
        fenced()
        peer_check()
        print("Private route, runtime and closed gates verified")
        return
    require(all(os.isatty(i) for i in (0, 1, 2)))
    if args == ["--peers"]:
        install_peers()
        print("Local peer configuration verified")
    else:
        require(len(args) == 2 and args[0] == "--restore-before-poll")
        recover(args[1])
        print("Legacy readiness restored. Verify Telegram polling separately.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        raise SystemExit("Operation incomplete. Preserve both endpoints and inspect recovery state.") from None
