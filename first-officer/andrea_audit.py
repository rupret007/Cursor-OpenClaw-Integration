"""Initialize a sealed empty pilot state once, with an offline first audit event."""
from pathlib import Path
import hashlib
import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile

WORKER = """
import json,os,sys,time
from pathlib import Path
sys.path.insert(0,'/opt/andrea-relay/first-officer')
from acceptance import cycle
base=Path(os.environ['STATE_DIRECTORY']).resolve()
if not (base.stat().st_uid==os.getuid()!=0 and base.stat().st_mode&0o777==0o700 and
        os.listdir('/sys/class/net')==['lo'] and 'CREDENTIALS_DIRECTORY' not in os.environ):
    raise ValueError()
os.environ['FO_AUDIT_TRUST_BASE']=str(base/'trust')
audit=base/'records/audit'
if sys.argv[1]=='init':
    if list(base.iterdir()) or cycle.production_anchor_targets():
        raise ValueError()
    (base/'state').mkdir()
    audit.parent.mkdir()
    cycle.initialize(audit)
    cycle.run_routine(audit,int(time.time()))
    dest=base/'initial-seal'
    cycle.export_anchor(audit,dest)
    print(json.dumps(json.loads(dest.read_bytes())))
else:
    os.environ['FO_PRODUCTION_AUDIT_ANCHOR']=sys.argv[2]
    if not cycle.production_anchor_targets() or cycle.verify(audit)<1:
        raise ValueError()
    print('verified')
"""


def require(value):
    if not value:
        raise ValueError("audit operation refused")


STATE = "andrea-relay"
ANCHOR = Path("/etc/andrea-pilot/anchor")


def worker(name, anchor, phase):
    user = "andrea-read-relay" if name == STATE else name
    cmd = ["/usr/bin/systemd-run", "--quiet", "--collect", "--pipe", "--wait", "--expand-environment=no"]
    for prop in ("StateDirectory=" + name, "StateDirectoryMode=0700", "DynamicUser=yes",
                 "User=" + user, "PrivateNetwork=yes", "PrivateTmp=yes", "ProtectHome=yes",
                 "NoNewPrivileges=yes", "ProtectSystem=strict", "TemporaryFileSystem=/run:ro",
                 "ProtectProc=invisible", "CapabilityBoundingSet=", "PrivateDevices=yes",
                 "RuntimeMaxSec=20", "UMask=0077", "LimitCORE=0", "Environment=HOME=/nonexistent"):
        cmd.extend(["-p", prop])
    result = subprocess.run([*cmd, "/usr/bin/python3", "-IB", "-c", WORKER, phase, str(anchor)],
                            capture_output=True, check=True, timeout=25)
    require(len(result.stdout) < 1024)
    return result.stdout.strip()


def absent(name, anchor):
    base = Path("/var/lib/private") / name
    for path in (base, Path("/var/lib") / name, anchor.parent):
        require(not os.path.lexists(path))


def initialize(name, anchor):
    absent(name, anchor)
    base = Path("/var/lib/private") / name
    seal = json.loads(worker(name, anchor, "init"))
    require(set(seal) == {"digest", "mac", "seq", "key_id", "root"})
    require(type(seal["seq"]) is int and seal["seq"] == 0)
    require(seal["root"] == hashlib.sha256(str(base / "records/audit").encode()).hexdigest())
    require(all(re.fullmatch("[a-f0-9]{64}", seal[k]) for k in ("digest", "key_id", "mac")))
    anchor.parent.mkdir(mode=0o700)
    with anchor.open("x") as f:
        json.dump(seal, f)
        f.flush()
        os.fsync(f.fileno())
    anchor.chmod(0o444)
    anchor.parent.chmod(0o755)
    for directory in (anchor.parent, anchor.parent.parent):
        fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    require(worker(name, anchor, "verify") == b"verified")


def rehearse():
    require(os.getuid() == os.geteuid() == 0)
    os.umask(0o077)
    name = "andrea-audit-" + secrets.token_hex(5)
    with tempfile.TemporaryDirectory(dir="/opt") as folder:
        Path(folder).chmod(0o755)
        anchor = Path(folder) / "seal/anchor"
        initialize(name, anchor)
        try:
            initialize(name, anchor)
        except ValueError:
            pass
        else:
            raise ValueError()
        print("Service state sealed and reopened, repeat initialization denied")


def held():
    import pwd
    import andrea_handoff as handoff
    directory = Path("/var/lib/andrea-window")
    require(directory.resolve() == directory and directory.stat().st_uid == 0
            and directory.stat().st_mode & 0o777 == 0o700)
    fd = os.open(directory / "lock", os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    require(not os.path.lexists(directory / "pending") and not os.path.lexists("/run/andrea-cutover"))
    records = list(directory.glob("hold-*"))
    require(len(records) == 1)
    record = records[0]
    require(record.is_file() and not record.is_symlink() and record.stat().st_uid == 0)
    tag, uid, expected = record.read_text().split()
    require(record.name == "hold-" + tag and re.fullmatch("[a-f0-9]{24}", tag)
            and re.fullmatch("[a-f0-9]{64}", expected) and int(uid) > 0)
    unit = Path(pwd.getpwuid(int(uid)).pw_dir) / ".config/systemd/user/openclaw-gateway.service"
    require(unit.is_symlink() and os.readlink(unit) == "/dev/null")
    handoff.transfer(int(uid))
    return fd


def main(args):
    require(os.getuid() == os.geteuid() == 0)
    os.umask(0o077)
    if args == ["--rehearse"]:
        return rehearse()
    if args == ["--check"]:
        absent(STATE, ANCHOR)
        print("Fresh audit slots available")
        return
    require(args in (["--initialize"], ["--verify"]))
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    fd = held()
    try:
        if args == ["--initialize"]:
            require(os.isatty(0))
            initialize(STATE, ANCHOR)
        else:
            require(ANCHOR.is_file() and not ANCHOR.is_symlink())
            require(Path("/var/lib/private", STATE).is_dir())
            require(worker(STATE, ANCHOR, "verify") == b"verified")
    finally:
        os.close(fd)
    print("Sealed service audit verified")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        raise SystemExit("Audit operation refused. Preserve state for inspection.") from None
