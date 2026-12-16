"""One attended admission, guarded by a system timer and a private receipt."""
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import resource
import stat
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import andrea_seed as seed
from andrea_seed import attended, audit, confirm, handoff, pair, require, window

GATE = Path("/run/andrea-cutover")
SYSTEM = "/usr/bin/systemctl"
POLLER = "andrea-read-poller.service"
RELAY = "andrea-read-relay.service"
SOCKET = "andrea-read-relay.socket"
SUPERVISOR = "andrea-supervisor.service"
REVOKE = "andrea-revoke.service"
ROOT = window.ROOT
UNIT_DIR = Path("/etc/systemd/system")
UNITS = (*attended.UNITS, REVOKE, "andrea-pro@.service")
HEALTH = "/opt/andrea-relay/first-officer/andrea_pilot_health.py"
OVERLAY = ("BindReadOnlyPaths=/opt/andrea-gateway-10577328/first-officer-"
           "105773282257c02c960751d090c5d1a3bf7bdd84f71d6cd1fc38a8f4d0862cb1:/opt/andrea-first-officer")
OFFSET = """
import sys
sys.path[:0]=['/opt/andrea-relay/first-officer','/opt/andrea-poller']
import andrea_poller as poller
poller.verify_release()
token = poller.service_credential('telegram-local')
poller.check_offset(poller.STATE, token, sys.stdin.buffer.read(32).decode('ascii'))
print('verified')
"""
DRAIN = """
import http.client,json,time
deadline = time.monotonic()+90
while time.monotonic()<deadline:
    conn = http.client.HTTPConnection('127.0.0.1',38742,timeout=3)
    try:
        conn.request('GET','/readyz')
        res=conn.getresponse()
        raw=res.read(4097)
        if res.status!=200 or len(raw)>4096: raise ValueError()
        state=json.loads(raw)
        if (state.get('ready') is False and state.get('polling') is False and
            state.get('draining') is True and state.get('pollInFlight') is False):
            print('drained')
            break
    finally:
        conn.close()
    time.sleep(1)
else:
    raise TimeoutError()
"""


def ctl(*args, timeout=12):
    return window.run(SYSTEM, *args, timeout=timeout)


def prop(unit, key):
    return ctl("show", unit, "-p", key, "--value")


def inventory():
    manifest = HERE/"inventory.json"
    attended.private(manifest, 0o400)
    pins = json.loads(manifest.read_bytes())
    require(isinstance(pins, dict) and len(pins) >= 15)
    for name, expected in pins.items():
        path = Path(name)
        info = path.lstat()
        require(path.is_absolute() and stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and not info.st_mode & 0o022 and hashlib.sha256(path.read_bytes()).hexdigest() == expected)
    for name in UNITS:
        source = str(UNIT_DIR/name)
        require(source in pins)
        unit = name.replace("@.", "@preflight.")
        fields = ctl("show", unit, "-p", "LoadState,ActiveState,FragmentPath,DropInPaths,"
                     "UnitFileState,NeedDaemonReload,Job").decode().splitlines()
        require(dict(row.split("=", 1) for row in fields) == dict(
            LoadState="loaded", ActiveState="inactive", FragmentPath=source,
            DropInPaths="", UnitFileState="static", NeedDaemonReload="no", Job=""))
    group = grp.getgrnam("andrea-poller")
    require(not group.gr_mem and not any(p.pw_gid == group.gr_gid for p in pwd.getpwall()))
    require(not ctl("list-units", "andrea-pro@*.service", "--no-legend", "--plain",
                    "--state=active,activating,deactivating,reloading"))
    require(not os.path.lexists(GATE))
    window.run("/usr/bin/python3", "-IB", "/opt/andrea-egress/andrea_egress.py", "--check", timeout=25)
    return attended.peer_check()


def transient(properties, command, timeout):
    cmd = ["/usr/bin/systemd-run", "--quiet", "--wait", "--pipe", "--collect",
           "--expand-environment=no"]
    for p in handoff.BASE:
        if not p.startswith("RuntimeMaxSec="):
            cmd.extend(["-p", p])
    for p in ("DynamicUser=yes", f"RuntimeMaxSec={timeout}", *properties):
        cmd.extend(["-p", p])
    return [*cmd, "/usr/bin/python3", "-IB", *command]


def verify_offset(start):
    require((Path(handoff.STATE)/"state/openclaw.sqlite").is_file())
    cmd = transient(["User=andrea-read-poller", "StateDirectory=andrea-poller",
                     "StateDirectoryMode=0700", OVERLAY, handoff.credential("telegram-local")], ["-c", OFFSET], 40)
    result = subprocess.run(cmd, input=start, capture_output=True, timeout=48, check=True, env=window.ENV)
    require(result.stdout == b"verified\n")


def checkpoint():
    require(not os.path.lexists(ROOT/"pending"))
    for pattern in ("hold-*", "retiring-*", "seeding-*", "admitting-*", "admitted-*"):
        require(not list(ROOT.glob(pattern)))
    record, = ROOT.glob("seeded-*")
    attended.private(record, 0o600)
    tag, uid, digest = record.read_text("ascii").split()
    require(re.fullmatch("[a-f0-9]{24}", tag) and record.name == "seeded-"+tag
            and int(uid) > 0 and re.fullmatch("[a-f0-9]{64}", digest))
    identity = ROOT/("identity-"+tag)
    attended.private(identity, 0o600)
    data = identity.read_bytes()
    match = re.fullmatch(rb"ANDREA_TEXT_OWNER=([1-9][0-9]{0,15})\nANDREA_TELEGRAM_BOT_ID=([1-9][0-9]{5,11})\n"
                         rb"PILOT_START_OFFSET=([1-9][0-9]{0,15})\n", data)
    require(match and int(match[3]) < 2**53)
    owner, bot = match[1].decode(), match[2].decode()
    seed.validate_ids(owner, bot)
    legacy_mask(int(uid))
    require(seed.isolated() == bot)
    require(seed.identity(owner, bot, handoff.attest(handoff.snapshot(int(uid)))) == data)
    verify_offset(match[3])
    return tag, int(uid), data


def legacy_mask(uid):
    unit = Path(pwd.getpwuid(uid).pw_dir)/".config/systemd/user/openclaw-gateway.service"
    require(unit.is_symlink() and os.readlink(unit) == "/dev/null")
    handoff.fenced(uid)


def gates(peer, identity):
    GATE.mkdir(mode=0o700)
    for name, value in (("network", (peer+"\n").encode("ascii")), ("identity", identity)):
        confirm.publish_verified(GATE/name, value, 0o600)
    directory = GATE/"poll"
    directory.mkdir(mode=0o700)
    directory.chmod(0o711)
    confirm.publish_verified(directory/"permit", b"", 0o600)
    confirm.publish_verified(GATE/"ready", b"", 0o600)


def enabled():
    for marker in (GATE/"ready", GATE/"poll/permit"):
        info = marker.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
                and info.st_size == 0 and stat.S_IMODE(info.st_mode) == 0o600)


def revoke():
    if not os.path.lexists(GATE):
        return
    attended.private(GATE, 0o700)
    ctl("start", REVOKE)
    require(not any(os.path.lexists(p) for p in (GATE/"ready", GATE/"poll/permit")))


def drain():
    revoke()
    require(prop(SOCKET, "ActiveState") == prop(RELAY, "ActiveState") == b"active")
    cmd = transient(["JoinsNamespaceOf="+SOCKET, "RestrictAddressFamilies=AF_INET"],
                    ["-c", DRAIN], 95)
    require(window.run(*cmd, timeout=102) == b"drained")
    print("Polling drained. Reconcile outstanding dispatch and offsets before changing consumers.")


def healthy():
    enabled()
    return (prop(SUPERVISOR, "StatusText") == b"Gateway and polling ready"
            and all(prop(unit, "ActiveState") == b"active" for unit in attended.UNITS))


def invocations():
    ids = tuple(prop(unit, "InvocationID") for unit in (POLLER, RELAY, SUPERVISOR))
    require(len(set(ids)) == 3 and all(re.fullmatch(b"[0-9a-f]{32}", i) for i in ids))
    return ids


def receipt():
    cmd = transient(["JoinsNamespaceOf="+SOCKET, "User=andrea-read-relay", "StateDirectory=andrea-relay",
                     "StateDirectoryMode=0700", "Environment=PILOT_GATEWAY_PORT=39743",
                     "Environment=ANDREA_TEXT_STATE=/var/lib/private/andrea-relay/state"],
                    [HEALTH, "--watch-one"], 145)
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, env=window.ENV) as proc:
        require(proc.stdout.readline(80) == b"Watching one new private turn\n")
        print("Jeff can now request a self-thread summary privately in Telegram.", flush=True)
        require(proc.stdout.readline(80) == b"One fresh private Telegram receipt confirmed\n")
        require(proc.wait(timeout=10) == 0)


def admit(tag, uid, data, peer):
    timer = "andrea-admission-"+tag
    starting = ROOT/("admitting-"+tag)
    legacy_mask(uid)
    deadline = time.monotonic()+390
    window.run("/usr/bin/systemd-run", "--quiet", "--collect", "--unit="+timer,
               "--on-active=420s", "--timer-property=AccuracySec=1s", SYSTEM, "start", REVOKE)
    success = False
    try:
        require(ctl("is-active", timer+".timer") == b"active")
        legacy_mask(uid)
        attended.move_record(ROOT/("seeded-"+tag), starting)
        require(time.monotonic() < deadline)
        gates(peer, data)
        require(ctl("is-active", timer+".timer") == b"active")
        enabled()
        ctl("start", POLLER, timeout=75)
        window.wait_for(healthy, 125)
        expected = invocations()
        receipt()
        require(healthy() and invocations() == expected and time.monotonic() < deadline)
        require(ctl("is-active", timer+".timer") == b"active")
        attended.move_record(starting, ROOT/("admitted-"+tag))
        ctl("stop", timer+".timer")
        require(healthy() and invocations() == expected)
        success = True
    finally:
        if not success:
            revoke()


def main(args):
    require(os.getuid() == os.geteuid() == 0)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    if args == ["--check"]:
        inventory()
        print("Closed pilot units, code, destinations and route verified")
        return
    require(all(os.isatty(i) for i in (0, 1, 2)))
    if args == ["--drain"]:
        drain()
        return
    require(args == ["--admit"])
    attended.private(ROOT, 0o700)
    window.exclusive(ROOT/"lock")
    window.exclusive("/run/andrea-telegram-setup.lock")
    require(input("After live peer denial and Mini retention, type POLL for the owner test: ") == "POLL")
    peers = inventory()
    require(pair.endpoints(pair.LINUX/"peers") == peers)
    require(audit.worker(audit.STATE, audit.ANCHOR, "verify") == b"verified")
    pair.read_receipt(pair.LINUX/"pair.complete")
    confirm.status(pair.LINUX/"scope.complete", attended.READER, 0, 0o400)
    seed.isolated(peers)
    tag, uid, data = checkpoint()
    require(inventory() == peers)
    admit(tag, uid, data, peers[1])
    print("Fresh private receipt confirmed. Owner review of the summary still required.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        raise SystemExit("Admission incomplete. Verify revocation and reconcile both consumers.") from None
