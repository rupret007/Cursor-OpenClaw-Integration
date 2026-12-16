"""Attended Mini launch and bounded rollback for the read-only pilot."""
import fcntl
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import resource
import secrets
import select
import stat
import subprocess
import sys
import time

BASE = Path("/Library/AndreaPilot")
PINS = {
    "release": "ffe0497ab77fd5c3bd4700eacd8901e2102ad644bdf2e18693c49d70378e8ed2",
    "release.before-db20153": "8e9c6ec8c79155ca312c9e02326c948c3847fc0e1e9d2eef3e5b29ae0a261464",
}


def check(ok):
    if not ok:
        raise ValueError("Pilot verification failed")


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify(folder, pin):
    items = []
    check(folder.resolve() == folder)
    for p in (folder, *folder.rglob("*")):
        info = p.lstat()
        check(info.st_uid == 0)
        if stat.S_ISDIR(info.st_mode):
            check(stat.S_IMODE(info.st_mode) == 0o555)
            continue
        n = p.relative_to(folder).as_posix()
        check(stat.S_ISREG(info.st_mode) and n.isprintable() and info.st_nlink == 1)
        check(stat.S_IMODE(info.st_mode) == (0o555 if n == "bin/node" else 0o444))
        items.append((digest(p.read_bytes())+"  "+n+"\n").encode())
    check(len(items) == 7052 and digest(b"".join(sorted(items))) == pin)


LABEL = "com.andrea.private-read-pilot"
JOB = "system/" + LABEL
PLIST = BASE / (LABEL + ".plist")
SCRIPT = BASE / "andrea_mini.py"
PENDING = BASE / "launch.pending"
ENV = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "LC_ALL": "C"}
TIMEOUT = 240
FILES = {
    "andrea_confirm.py": "7dc26241aafa9f1c0a2fcda243e05c57d66bbbc3a5696dca3d5f6aa5e46d768d",
    "andrea_pair.py": "5243211c1b5a56bb81e42ae17cfc7f1ae12181ae8acf45dc4410f6b605cb3bde",
    "com.andrea.private-read-pilot.plist": "44eb04aed26dccc5cd44b1ebdd565259e73ac1e1aea2cbacf82522a1b4a72a68",
}


def run(*args, timeout=12):
    return subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True,
                          env=ENV, cwd="/var/empty", timeout=timeout)


def release():
    check(BASE.resolve() == BASE and BASE.stat().st_uid == 0 and not BASE.stat().st_mode & 0o022)
    path = BASE/"pair"
    info = path.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022)
    check(digest(path.read_bytes()) == "a04f77cc2e1c7c36942739174974b8b1ad8e86f449847fc2cf1a6cfff1990c71")
    run("/usr/bin/codesign", "--verify", "--strict", str(path)).check_returncode()
    for name, pin in PINS.items():
        verify(BASE/name, pin)


def installed():
    check(Path(__file__).resolve() == SCRIPT and BASE.resolve() == BASE)
    check(BASE.stat().st_uid == 0 and not BASE.stat().st_mode & 0o022)
    for path in [SCRIPT, *(BASE/name for name in FILES)]:
        info = path.lstat()
        check(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
              and stat.S_IMODE(info.st_mode) == 0o444)
        if path != SCRIPT:
            check(digest(path.read_bytes()) == FILES[path.name])
    sys.path.insert(0, str(BASE))
    import andrea_confirm
    return andrea_confirm


def signer_check(config, local, peer, chat):
    check(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 489)
    state = BASE/"state"
    expected = config.config("mini", local, peer, config.key_at(state), chat, None)
    fd = os.open(state/".env", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == 489
              and stat.S_IMODE(info.st_mode) == 0o600)
        check(hmac.compare_digest(stream.read(len(expected)+1), expected))


def preflight():
    config = installed()
    release()
    pair = config.pair
    pair.verify("mini")
    state = BASE/"state"
    pair.check_pending("mini", state)
    receipt = pair.read_receipt(BASE/"pair.complete")
    scope = config.status(state/"scope.complete", state/".env", 489, 0o600)
    local, peer = pair.endpoints(BASE/"peers")
    iface = pair.interface("mini", peer)
    result = run("/sbin/ifconfig", iface)
    result.check_returncode()
    check(b"inet "+local.encode()+b" " in result.stdout)
    data = json.dumps([local, peer, config.owner_scope()]).encode("ascii")
    subprocess.run(["/usr/bin/python3", "-IB", str(SCRIPT), "--signer-check"], input=data,
                   capture_output=True, cwd="/var/empty", user=489, group=489, extra_groups=[],
                   env=ENV, check=True, timeout=10)
    run(str(BASE/"pair"), "probe", "501", timeout=18).check_returncode()
    return local, receipt, scope


def job():
    result = run("/bin/launchctl", "print", JOB)
    if result.returncode:
        check(b"Could not find service" in result.stderr)
        return None
    fields = [line.strip() for line in result.stdout.splitlines()]
    check(b"path = "+os.fsencode(PLIST) in fields)
    pids = [int(line[6:]) for line in fields if re.fullmatch(rb"pid = [0-9]+", line)]
    check(len(pids) <= 1)
    return pids[0] if pids else 0


def listeners():
    result = run("/usr/sbin/lsof", "-nP", "-a", "-iTCP:38741", "-sTCP:LISTEN", "-Fpun")
    check(not result.stderr)
    if result.returncode == 1 and not result.stdout:
        return []
    result.check_returncode()
    entries = []
    pid = uid = None
    for line in result.stdout.decode("ascii").splitlines():
        if line.startswith("p"):
            pid, uid = int(line[1:]), None
        elif line.startswith("u"):
            uid = int(line[1:])
        elif line.startswith("n"):
            entries.append((pid, uid, line[1:]))
    check(entries)
    return entries


def processes():
    result = run("/bin/ps", "-axo", "pid=,ppid=,uid=")
    result.check_returncode()
    return {pid: (parent, uid) for pid, parent, uid in
            (map(int, row.split()) for row in result.stdout.splitlines())}


def family(pid, table):
    if not pid:
        return set()
    return {pid} | {child for child, (parent, _) in table.items() if parent == pid}


def running(pid, local):
    check(pid > 1 and job() == pid)
    table = processes()
    check(table.get(pid) == (1, 0))
    group = family(pid, table)
    children = {table[p][1]: p for p in group if p != pid}
    check(len(group) == 3 and set(children) == {489, 501})
    check(listeners() == [(children[489], 489, local+":38741")])
    return group


def stop(known=()):
    pid = job()
    tracked = set(known) | family(pid, processes())
    if pid is not None:
        run("/bin/launchctl", "bootout", JOB, timeout=20).check_returncode()
    deadline = time.monotonic()+15
    while job() is not None or tracked.intersection(processes()) or listeners():
        check(time.monotonic() < deadline)
        time.sleep(0.5)


def idle():
    for directory in ("/Library/LaunchDaemons", "/Library/LaunchAgents"):
        check(not os.path.lexists(Path(directory)/PLIST.name))
    check(job() is None and not listeners())


def supervise(local, accept):
    idle()
    known = set()
    keep = False
    try:
        run("/bin/launchctl", "bootstrap", "system", str(PLIST)).check_returncode()
        check(job() == 0)
        result = run("/bin/launchctl", "kickstart", "-p", JOB, timeout=25)
        result.check_returncode()
        pid = int(result.stdout.strip())
        check(pid > 1)
        deadline = time.monotonic()+20
        while not listeners():
            check(job() == pid and time.monotonic() < deadline)
            time.sleep(0.5)
        known = running(pid, local)
        check(accept())
        check(running(pid, local) == known)
        keep = True
    finally:
        if not keep:
            stop(known)


def wait_for_operator():
    print("BOUND", flush=True)
    ready, _, _ = select.select([0], [], [], TIMEOUT)
    return bool(ready) and os.read(0, 16) == b"KEEP\n"


def sync_base():
    fd = os.open(BASE, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def begin():
    with PENDING.open("xb") as stream:
        os.fchmod(stream.fileno(), 0o600)
        stream.write(b"read-only launch\n")
        stream.flush()
        os.fsync(stream.fileno())
    sync_base()


def archive(result):
    check(result in ("kept", "rolled-back"))
    info = PENDING.lstat()
    check(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == os.getuid()
          and stat.S_IMODE(info.st_mode) == 0o600)
    target = BASE / ("launch."+result+"."+secrets.token_hex(16))
    check(not os.path.lexists(target))
    PENDING.rename(target)
    sync_base()


def watch():
    check(stat.S_ISFIFO(os.fstat(0).st_mode) and PENDING.is_file())
    print("ARMED", flush=True)
    # EOF also arrives if the launch guard dies without running its finally block.
    select.select([0], [], [], TIMEOUT+150)
    if os.path.lexists(PENDING):
        stop()
        archive("rolled-back")


def guarded(local, fd):
    idle()
    begin()
    with subprocess.Popen(["/usr/bin/python3", "-IB", str(SCRIPT), "--watch"],
                          cwd="/var/empty", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          start_new_session=True, env=ENV, pass_fds=(fd,)) as watcher:
        try:
            check(watcher.stdout.readline(16) == b"ARMED\n")
            supervise(local, wait_for_operator)
            check(watcher.poll() is None)
            archive("kept")
        finally:
            watcher.stdin.close()
            check(watcher.wait(timeout=75) == 0)


def start():
    local, receipt, scope = preflight()
    for name, value in (("Pairing", receipt), ("Scope", scope)):
        print(name, " ".join(value[n:n+8] for n in range(0, 64, 8)))
    check(input("Compare both on Linux. For identical values and verified isolation type MATCH: ") == "MATCH")
    with subprocess.Popen(["/usr/bin/python3", "-IB", str(SCRIPT), "--guard"],
                          cwd="/var/empty", stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          start_new_session=True, env=ENV) as guard:
        try:
            guard.stdin.write((local+"\n").encode("ascii"))
            guard.stdin.flush()
            check(guard.stdout.readline(16) == b"BOUND\n")
            print("Four minutes to verify Linux reads and denied peer. Leave SEED pending.")
            print("Type KEEP after verification or Return to unload.", flush=True)
            ready, _, _ = select.select([0, guard.stdout], [], [], TIMEOUT)
            if 0 in ready and guard.stdout not in ready and os.read(0, 32) == b"KEEP\n":
                guard.stdin.write(b"KEEP\n")
                guard.stdin.flush()
        finally:
            guard.stdin.close()
        check(guard.wait(timeout=145) == 0)
    print("Read-only listener retained. Polling is still separate.")


def main(args):
    check(sys.platform == "darwin")
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    if args == ["--check-release"]:
        release()
        idle()
        print("Release, rollback, launcher and offline status verified")
        return
    if args == ["--signer-check"]:
        signer_check(installed(), *json.loads(sys.stdin.buffer.read(1024)))
        return
    check(os.getuid() == os.geteuid() == 0)
    if args == ["--watch"]:
        watch()
        return
    if args == ["--guard"]:
        check(stat.S_ISFIFO(os.fstat(0).st_mode))
        fd = os.open(SCRIPT, os.O_RDONLY | os.O_NOFOLLOW)
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        local, _, _ = preflight()
        check(os.read(0, 32) == (local+"\n").encode("ascii"))
        guarded(local, fd)
        return
    check(all(os.isatty(i) for i in (0, 1, 2)))
    if args == ["--stop"]:
        stop()
        if os.path.lexists(PENDING):
            fd = os.open(SCRIPT, os.O_RDONLY | os.O_NOFOLLOW)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if os.path.lexists(PENDING):
                archive("rolled-back")
        print("Pilot unloaded and local port closed. Verify remotely too.")
    elif args == ["--start"]:
        start()
    else:
        raise ValueError()


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        raise SystemExit("Pilot operation incomplete. Verify job and port before proceeding.") from None
