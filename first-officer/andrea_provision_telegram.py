"""Operator-only Telegram setup. Run with the pinned handoff helper and a private TTY."""
import getpass
import hashlib
import hmac
import json
import os
from pathlib import Path
import pwd
import re
import resource
import secrets
import signal
import stat
import subprocess
import sys
import fcntl
import tempfile
import time
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
import andrea_handoff as handoff

NAMES = ("telegram-upstream", "telegram-local")


def require(ok):
    if not ok:
        raise ValueError("refused")


def check_binding(packet, token):
    require(re.fullmatch(rb"[1-9][0-9]{5,11}:[A-Za-z0-9_-]{30,128}", token))
    body, proof = packet.split(b".")
    issued, cursor = json.loads(body)
    require(type(issued) is int and 0 <= time.time_ns() // 1000000 - issued < 60000)
    require(type(cursor) is int and 0 <= cursor < (1 << 53) - 1)
    bot = token.split(b":")[0].decode("ascii")
    fields = ["andrea/source/default/v1", body.decode("ascii"), bot, hashlib.sha256(token).hexdigest()[:16]]
    expected = hashlib.sha256(json.dumps(fields, separators=(",", ":")).encode()).hexdigest()
    require(hmac.compare_digest(proof, expected.encode()))
    return bot


def crypt(mode, name, payload):
    require(mode in ("encrypt", "decrypt") and name in NAMES)
    args = ["/usr/bin/systemd-creds", mode, "--name=" + name]
    if mode == "encrypt":
        args.append("--with-key=host")
    result = subprocess.run([*args, "-", "-"], input=payload, capture_output=True, check=True,
                            timeout=10, env={"PATH": "/usr/bin:/bin"})
    require(0 < len(result.stdout) <= 16384)
    return result.stdout


def store_ready():
    root = handoff.STORE
    info = root.lstat()
    require(root.resolve() == root and stat.S_ISDIR(info.st_mode)
            and info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700)
    require(all(not os.path.lexists(root / ("andrea-" + name)) for name in NAMES))


def provision(uid, prompt):
    store_ready()
    handoff.fenced(uid)
    upstream = prompt()
    handoff.fenced(uid)
    bot = check_binding(handoff.snapshot(uid), upstream)
    local = (bot + ":" + secrets.token_urlsafe(48)).encode("ascii")
    require(not hmac.compare_digest(local, upstream))
    root = handoff.STORE
    with tempfile.TemporaryDirectory(dir=root) as folder:
        for name, value in zip(NAMES, (upstream, local)):
            encrypted = crypt("encrypt", name, value)
            require(hmac.compare_digest(crypt("decrypt", name, encrypted), value))
            file = Path(folder) / name
            with file.open("xb") as stream:
                stream.write(encrypted)
                stream.flush()
                os.fsync(stream.fileno())
            file.chmod(0o400)
        handoff.fenced(uid)
        store_ready()
        for name in NAMES:
            os.link(Path(folder) / name, root / ("andrea-" + name))
        fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    handoff.transfer(uid)


def check_mask(owner):
    entry = Path(owner.pw_dir) / ".config/systemd/user/openclaw-gateway.service"
    require(entry.is_symlink() and os.readlink(entry) == "/dev/null")
    result = subprocess.run(["/usr/bin/ss", "-Hlt", "sport = :18789"],
                            capture_output=True, timeout=4, check=True)
    require(not result.stdout.strip())


def prompt():
    require(all(os.isatty(n) for n in (0, 1, 2)))
    warnings.simplefilter("error", getpass.GetPassWarning)

    def timeout(*_):
        raise TimeoutError()

    previous = signal.signal(signal.SIGALRM, timeout)
    signal.alarm(90)
    try:
        return getpass.getpass("Existing production bot credential (hidden): ").encode("ascii")
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def main(args):
    require(os.getuid() == os.geteuid() == 0 and len(args) == 2)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    mode, owner = args
    account = pwd.getpwnam(owner)
    uid = account.pw_uid
    require(uid > 0)
    check_mask(account)
    lock = os.open("/run/andrea-telegram-setup.lock",
                   os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if mode == "--check":
        store_ready()
        handoff.fenced(uid)
        print("Fences and empty credential slots verified")
    else:
        require(mode == "--provision")
        provision(uid, prompt)
        print("Encrypted service credentials verified. Both consumers remain fenced.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        raise SystemExit("Provisioning refused. Inspect gates and credential presence before recovery.") from None
