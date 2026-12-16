"""Attended pre-poll maintenance only. Never restore after pilot admission."""
import ctypes
import fcntl
import hashlib
import os
from pathlib import Path
import pwd
import re
import secrets
import stat
import subprocess
import sys
import time

UNIT = "openclaw-gateway.service"
SCRIPT = "/opt/andrea-window/andrea_window.py"
ROOT = Path("/var/lib/andrea-window")
LIMIT = 240
ENV = {"PATH": "/usr/sbin:/usr/bin:/bin"}


def require(ok):
    if not ok:
        raise ValueError("maintenance refused")


def run(*args, timeout=12):
    return subprocess.run(args, check=True, capture_output=True, env=ENV,
                          timeout=timeout, stdin=subprocess.DEVNULL).stdout.strip()


def digest(file):
    fd = os.open(file, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()
                and info.st_nlink == 1 and info.st_size <= 1048576 and not info.st_mode & 0o022)
        return hashlib.file_digest(stream, "sha256").hexdigest()


def mask(file, tag, expected, restore):
    # Run only as the unit owner. The untouched original inode is the backup.
    require(os.getuid() == os.geteuid() != 0 and file.parent.resolve() == file.parent)
    require(re.fullmatch("[a-f0-9]{24}", tag))
    saved = file.with_name("." + file.name + ".before-" + tag)
    if restore and not file.is_symlink():
        require(digest(file) == expected)
        return
    original, other = (saved, file) if restore else (file, saved)
    require(digest(original) == expected)
    if not restore:
        saved.symlink_to("/dev/null")
    require(other.is_symlink() and os.readlink(other) == "/dev/null")
    exchange = ctypes.CDLL(None, use_errno=True).renameat2
    require(exchange(-100, os.fsencode(file), -100, os.fsencode(saved), 2) == 0)
    fd = os.open(file.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    require(digest(other) == expected and os.readlink(original) == "/dev/null")


def legacy(account, *args):
    return run("/usr/sbin/runuser", "-u", account.pw_name, "--", "/usr/bin/env", "-i",
               "XDG_RUNTIME_DIR=/run/user/" + str(account.pw_uid), "/usr/bin/systemctl", "--user", *args)


def owner(account, *args):
    return run("/usr/sbin/runuser", "-u", account.pw_name, "--", "/usr/bin/env", "-i",
               "/usr/bin/python3", "-IB", SCRIPT, *args)


def state(account):
    raw = legacy(account, "show", UNIT, "-p", "ActiveState", "-p", "LoadState", "-p", "MainPID")
    return dict(line.split("=", 1) for line in raw.decode().splitlines())


def closed():
    for name in ("/run/andrea-cutover", "/var/lib/andrea-poller", "/var/lib/private/andrea-poller",
                 "/etc/credstore.encrypted/andrea-reader"):
        require(not os.path.lexists(name))
    for name in ("andrea-read-poller.service", "andrea-read-relay.socket", "andrea-read-relay.service",
                 "andrea-egress.service", "andrea-supervisor.service"):
        require(run("/usr/bin/systemctl", "show", name, "-p", "ActiveState", "--value") == b"inactive")


def ready(account):
    s = state(account)
    return (s["LoadState"] == "loaded" and s["ActiveState"] == "active" and int(s["MainPID"]) > 0
            and legacy(account, "is-enabled", UNIT) == b"enabled"
            and subprocess.run(["/usr/bin/curl", "-q", "--noproxy", "*", "--max-time", "3", "-s",
                                "-o", "/dev/null", "-w", "%{http_code}", "http://127.0.0.1:18789/readyz"],
                               capture_output=True, timeout=5, env=ENV).stdout == b"200")


def wait_for(check, seconds):
    deadline = time.monotonic() + seconds
    while not check():
        require(time.monotonic() < deadline)
        time.sleep(1)


def restore(account, tag, expected):
    closed()
    owner(account, "--restore-file", tag, expected)
    legacy(account, "daemon-reload")
    closed()
    require(state(account)["LoadState"] == "loaded")
    legacy(account, "--no-block", "start", UNIT)
    wait_for(lambda: ready(account), 90)


def exclusive(path, wait=False):
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX | (0 if wait else fcntl.LOCK_NB))
    return fd


def handover(account):
    require(os.isatty(0))
    closed()
    require(state(account) == {"ActiveState": "inactive", "LoadState": "masked", "MainPID": "0"})
    run("/usr/bin/python3", "-IB", "/opt/andrea-handoff/andrea_handoff.py",
        "--verify", account.pw_name, timeout=100)
    closed()


def arm(account, tag, expected):
    closed()
    require(ready(account))
    timer = "andrea-recover-" + tag
    run("/usr/bin/systemd-run", "--quiet", "--collect", "--unit=" + timer,
        "--on-active=" + str(LIMIT) + "s", "--timer-property=AccuracySec=1s",
        "-p", "RuntimeMaxSec=360", "-p", "UMask=0077", "-p", "LimitCORE=0",
        "/usr/bin/python3", "-IB", SCRIPT, "--recover", tag)
    require(run("/usr/bin/systemctl", "is-active", timer + ".timer") == b"active")
    try:
        legacy(account, "--no-block", "stop", UNIT)
        wait_for(lambda: state(account)["ActiveState"] == "inactive", 35)
        closed()
        owner(account, "--mask-file", tag, expected)
        legacy(account, "daemon-reload")
        require(state(account) == {"ActiveState": "inactive", "LoadState": "masked", "MainPID": "0"})
        require(not run("/usr/bin/ss", "-Hlt", "sport = :18789"))
    except BaseException:
        restore(account, tag, expected)
        raise


def main(args):
    mode = args[0]
    if os.getuid() != 0:
        file = Path(pwd.getpwuid(os.getuid()).pw_dir) / ".config/systemd/user" / UNIT
        if args == ["--digest"]:
            print(digest(file))
        else:
            require(len(args) == 3 and mode in ("--mask-file", "--restore-file"))
            mask(file, args[1], args[2], mode == "--restore-file")
        return
    require(len(args) == 2 and mode in ("--check", "--arm", "--recover", "--hold"))
    os.umask(0o077)
    require(ROOT.resolve() == ROOT and ROOT.stat().st_uid == 0 and stat.S_IMODE(ROOT.stat().st_mode) == 0o700)
    # Keep both locks for the process lifetime, including during restoration.
    exclusive(ROOT / "lock", mode == "--recover")
    pending = ROOT / "pending"
    if mode in ("--recover", "--hold"):
        tag = args[1]
        require(re.fullmatch("[a-f0-9]{24}", tag))
        if not pending.exists() and mode == "--recover":
            return
        current, uid, expected = pending.read_text().split()
        require(current == tag)
        account = pwd.getpwuid(int(uid))
        exclusive("/run/andrea-telegram-setup.lock", mode == "--recover")
        if mode == "--recover":
            restore(account, tag, expected)
        else:
            handover(account)
        pending.rename(ROOT / (mode[2:] + "-" + tag))
        return
    account = pwd.getpwnam(args[1])
    require(account.pw_uid > 0 and not pending.exists())
    closed()
    require(ready(account))
    expected = owner(account, "--digest").decode()
    require(re.fullmatch("[a-f0-9]{64}", expected))
    if mode == "--check":
        print("Pre-poll maintenance prerequisites passed")
        return
    require(all(os.isatty(n) for n in (0, 1, 2)))
    tag = secrets.token_hex(12)
    with pending.open("x") as record:
        record.write(f"{tag} {account.pw_uid} {expected}\n")
        record.flush()
        os.fsync(record.fileno())
    arm(account, tag, expected)
    print("Temporary maintenance fence armed. Recovery window ID", tag)


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        raise SystemExit("Maintenance unavailable. Check the recovery timer and both gates.") from None
