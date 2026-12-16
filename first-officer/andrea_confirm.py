"""Complete an attended pair with two endpoint-local, read-only configurations."""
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
import tempfile
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
import andrea_pair as pair
from andrea_pair import require

DOMAIN = b"andrea/read-only/confirm/v1"
OWNER = """
import {pilotScope,pilotConnected} from '/Library/AndreaPilot/release/dist/andrea-owner-reader.js';
import {readEnvFile} from '/Library/AndreaPilot/release/dist/env.js';
import {resolveBlueBubblesSelfThreadConfig} from '/Library/AndreaPilot/release/dist/bluebubbles-self-thread.js';
const root = process.argv[1];
const env = readEnvFile(['BLUEBUBBLES_ENABLED','BLUEBUBBLES_BASE_URL','BLUEBUBBLES_PASSWORD',
 'BLUEBUBBLES_CHAT_SCOPE','BLUEBUBBLES_ALLOWED_CHAT_GUIDS','BLUEBUBBLES_ALLOWED_CHAT_GUID',
 'BLUEBUBBLES_CANONICAL_SELF_THREAD_JID'], root);
const raw = env.BLUEBUBBLES_CANONICAL_SELF_THREAD_JID;
if (!raw) process.exit(1);
const canonical = resolveBlueBubblesSelfThreadConfig(env).canonicalJid;
if (canonical !== (raw.startsWith('bb:') ? raw : 'bb:' + raw)) process.exit(1);
const chat = canonical.slice(3);
const config = pilotScope({chats:[chat]}, env);
if (config.sendEnabled !== false || config.allowedChatGuids.length !== 1) process.exit(1);
if (!await pilotConnected(readEnvFile(['BLUEBUBBLES_CONTROL_PORT','BLUEBUBBLES_CONTROL_TOKEN'],root))) process.exit(1);
process.stdout.write(chat);
"""


def direct(chat):
    require(isinstance(chat, str) and len(chat) <= 256 and re.fullmatch(
        r"iMessage;-;(?:[+][1-9][0-9]{6,14}|[a-zA-Z0-9._+%-]+@[a-zA-Z0-9.-]+[.][a-zA-Z]{2,})", chat))
    return chat


def owner_scope():
    owner = pwd.getpwuid(501)
    root = Path(owner.pw_dir) / "Andrea_NanoBot"
    require(root.resolve() == root)
    info = (root / ".env").lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == 501
            and stat.S_IMODE(info.st_mode) == 0o600)
    options = dict(user=501, group=owner.pw_gid, extra_groups=[]) if os.getuid() == 0 else {}
    require(os.getuid() in (0, 501))
    result = subprocess.run([pair.PINS["mini"][0][0], "--input-type=module", "-e", OWNER, str(root)],
                            cwd="/var/empty", stdin=subprocess.DEVNULL, capture_output=True,
                            env={"PATH": "/usr/bin:/bin"}, timeout=18, check=True, **options)
    return direct(result.stdout.decode("ascii"))


def key_at(state):
    fd = os.open(state / "reader-key.pending", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == state.stat().st_uid
                and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600)
        key = stream.read(33)
        require(len(key) == 32)
        return key


def handshake(role, conn, key, receipt, chat, local, peer, publish):
    require(role in ("bob", "mini") and len(key) == 32)
    other = "mini" if role == "bob" else "bob"
    nonce = secrets.token_hex(32).encode()
    conn.settimeout(30)
    with conn.makefile("rb") as wire:
        conn.sendall(nonce + b"\n")
        remote = pair.line(wire, 64)
        require(nonce != remote)
        bob, mini = (local, peer) if role == "bob" else (peer, local)
        left, right = (nonce, remote) if role == "bob" else (remote, nonce)
        context = b"\0".join((DOMAIN, receipt.encode(), direct(chat).encode(),
                              bob.encode(), mini.encode(), left, right))
        def proof(who, phase):
            return hmac.new(key, context + b"\0" + who.encode() + b"\0" + phase, hashlib.sha256).hexdigest().encode()

        for phase in (b"matched", b"installed"):
            conn.sendall(proof(role, phase) + b"\n")
            require(hmac.compare_digest(pair.line(wire, 64), proof(other, phase)))
            if phase == b"matched":
                publish()
        return hashlib.sha256(left + right + receipt.encode()).hexdigest().encode()


def write_once(dest, payload, mode):
    require(not os.path.lexists(dest))
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        file = Path(tmp) / "sealed"
        with file.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fchmod(stream.fileno(), mode)
            os.fsync(stream.fileno())
        os.link(file, dest)
    fd = os.open(dest.parent, os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish_verified(dest, payload, mode):
    write_once(dest, payload, mode)
    fd = os.open(dest, os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDONLY)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid()
                and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == mode
                and info.st_size == len(payload))
        require(hmac.compare_digest(stream.read(len(payload) + 1), payload))


def encrypted(data):
    def operation(mode, blob):
        args = ["/usr/bin/systemd-creds", mode, "--name=reader.json"]
        if mode == "encrypt":
            args.append("--with-key=host")
        return subprocess.run([*args, "-", "-"], input=blob, capture_output=True, check=True,
                              timeout=6, env={"PATH": "/usr/bin:/bin"}).stdout
    result = operation("encrypt", data)
    require(0 < len(result) < 16384 and hmac.compare_digest(operation("decrypt", result), data))
    return result


def config(role, local, peer, key, chat, contact):
    direct(chat)
    require(len(key) == 32 and local != peer)
    import ipaddress
    require(all(ipaddress.IPv4Address(ip) in pair.TAILNET for ip in (local, peer)))
    if role == "mini":
        return (f"ANDREA_BRIDGE_ENABLED=1\nANDREA_BRIDGE_SEND=0\nANDREA_BRIDGE_BIND={local}\n"
                f"ANDREA_BRIDGE_PEER={peer}\nANDREA_BRIDGE_CHATS={chat}\n"
                f"ANDREA_BRIDGE_KEY={key.hex()}\n").encode("ascii")
    require(role == "bob" and 0 < len(contact) <= 256 and contact.isprintable()
            and contact == contact.strip())
    return json.dumps(dict(bind=local, peer=peer, key=key.hex(), chat=chat, contact=contact),
                      ensure_ascii=False, separators=(",", ":")).encode()


def status(marker, dest, uid, mode):
    for path, expected in ((dest, mode), (marker, 0o600)):
        info = path.lstat()
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == uid
                and stat.S_IMODE(info.st_mode) == expected and 0 < info.st_size < 16384)
    fd = os.open(marker, os.O_NOFOLLOW | os.O_NONBLOCK | os.O_RDONLY)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(fd)
        require(os.path.samestat(info, opened) and opened.st_size == 65)
        value = stream.read(66)
    require(re.fullmatch(b"[0-9a-f]{64}\n", value))
    return value[:-1].decode("ascii")


def main(args):
    require(sys.platform in ("darwin", "linux"))
    role = "mini" if sys.platform == "darwin" else "bob"
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    pair.verify(role)
    if args == ["--check-owner"]:
        require(role == "mini")
        owner_scope()
        print("Canonical self-thread allowed and provider connected")
        return
    require(args in (["--confirm"], ["--status"]) and os.getuid() == os.geteuid() == 0)
    require(all(os.isatty(i) for i in (0, 1, 2)))
    base = pair.MAC if role == "mini" else pair.LINUX
    state = pair.MAC / "state" if role == "mini" else Path("/var/lib/private/andrea-read-pair")
    pair.check_pending(role, state)
    receipt = pair.read_receipt(base / "pair.complete")
    local, peer = pair.endpoints(base / "peers")
    marker = (state if role == "mini" else base) / "scope.complete"
    if role == "mini":
        require(subprocess.run(["/bin/launchctl", "print", "system/com.andrea.private-read-pilot"],
                               capture_output=True, timeout=5).returncode != 0)
        dest = state / ".env"
        if args == ["--status"]:
            print("Scope fingerprint", status(marker, dest, 489, 0o600))
            return
        chat, contact = owner_scope(), None
    else:
        import andrea_audit as audit
        audit.held()
        require(audit.worker(audit.STATE, audit.ANCHOR, "verify") == b"verified")
        dest = Path("/etc/credstore.encrypted/andrea-reader")
        require(dest.parent.resolve() == dest.parent and dest.parent.stat().st_uid == 0
                and stat.S_IMODE(dest.parent.stat().st_mode) == 0o700)
        if args == ["--status"]:
            print("Scope fingerprint", status(marker, dest, 0, 0o400))
            return
        warnings.simplefilter("error", getpass.GetPassWarning)
        chat = direct("iMessage;-;" + getpass.getpass("Your exact self-thread phone (+country code) or email: "))
        contact = getpass.getpass("Exact self contact name in Contacts: ")
    require(not os.path.lexists(dest) and not os.path.lexists(marker))
    signal.alarm(120)
    with pair.connect(role, local, peer) as conn:
        if role == "mini":
            os.setgroups([])
            os.setgid(489)
            os.setuid(489)
            require(0 not in os.getgroups())
            require(os.getuid() == os.geteuid() == os.getgid() == os.getegid() == 489)
        key = key_at(state)
        data = config(role, local, peer, key, chat, contact)
        def publish():
            if role == "bob":
                publish_verified(dest, encrypted(data), 0o400)
            else:
                publish_verified(dest, data, 0o600)
        proof = handshake(role, conn, key, receipt, chat, local, peer, publish)
        publish_verified(marker, proof + b"\n", 0o600)
    print("Read-only configuration confirmed. No service started.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        raise SystemExit("Confirmation failed. Preserve both endpoints and keep the pilot off.") from None
