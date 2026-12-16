"""Attended read-only pairing. Public frames only. No service activation."""
import hashlib
import ipaddress
import os
from pathlib import Path
import re
import resource
import signal
import socket
import stat
import subprocess
import sys
from contextlib import contextmanager

DOMAIN = b"andrea/read-only/pair/v1"
TAILNET = ipaddress.IPv4Network((0x64400000, 10))
PORT = 38741
MAC = Path("/Library/AndreaPilot")
LINUX = Path("/etc/andrea-pilot")
PINS = {
    "bob": (
        ("/opt/andrea-read-7f46f979/node", "33a44002e9325102d5c6b62ded489d780fa5de598991538bc3c83187718ce48f"),
        ("/opt/andrea-read-pair-7d26e5a8-v2/pairing.mjs", "b1551c8a5678d284a612307a59ec4e5398c9bbb6293625b9fd7cddbe74a1fb42"),
    ),
    "mini": (
        ("/Library/AndreaPilot/release/bin/node", "5c899797c4eb8f1db5563eea56538342ddb3e9276ee1b04a5a1f0f1023d2b011"),
        ("/Library/AndreaPilot/pairing.mjs", "3c5bfbb66ef9c218392e713198c4ac6578be5b40e3ea373d3a01ae9326921c91"),
    ),
}


def require(ok):
    if not ok:
        raise ValueError("pairing refused")


def verify(role):
    for name, expected in PINS[role]:
        path = Path(name)
        info = path.lstat()
        require(path.resolve() == path and stat.S_ISREG(info.st_mode) and info.st_uid == 0
                and info.st_nlink == 1 and not info.st_mode & 0o222)
        hasher = hashlib.sha256()
        with path.open("rb") as stream:
            for part in iter(lambda: stream.read(1048576), b""):
                hasher.update(part)
        require(hasher.hexdigest() == expected)


def endpoints(path):
    info = path.lstat()
    require(path.resolve() == path and stat.S_ISREG(info.st_mode) and info.st_uid == 0
            and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 32)
    local, peer = path.read_text("ascii").splitlines()
    require(local != peer and all(ipaddress.IPv4Address(ip) in TAILNET for ip in (local, peer)))
    return local, peer


def interface(role, peer):
    if role == "bob":
        route = subprocess.check_output(["/usr/sbin/ip", "-4", "route", "get", peer],
                                        stderr=subprocess.DEVNULL, timeout=5).split()
        require(route[route.index(b"dev") + 1] == b"tailscale0")
        return "tailscale0"
    route = subprocess.check_output(["/sbin/route", "-n", "get", peer],
                                    stderr=subprocess.DEVNULL, timeout=5)
    match = re.findall(rb"^\s*interface: (utun[0-9]+)$", route, re.M)
    require(len(match) == 1)
    return match[0].decode("ascii")


@contextmanager
def connect(role, local, peer):
    device = interface(role, peer)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(75)
        if role == "bob":
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BINDTODEVICE, device.encode() + b"\0")
            sock.bind((local, 0))
            sock.connect((peer, PORT))
            require(sock.getsockname()[0] == local and sock.getpeername() == (peer, PORT))
            yield sock
        else:
            # Darwin IP_BOUND_IF from netinet/in.h
            sock.setsockopt(socket.IPPROTO_IP, 25, socket.if_nametoindex(device))
            sock.bind((local, PORT))
            sock.listen(1)
            client, address = sock.accept()
            with client:
                sock.close()
                require(address[0] == peer and client.getsockname() == (local, PORT))
                yield client


def line(stream, size):
    raw = stream.readline(size + 2)
    require(len(raw) == size + 1 and raw.endswith(b"\n") and re.fullmatch(b"[0-9a-f]+", raw[:-1]))
    return raw[:-1]


def exchange(role, conn, proc, approve, expected=b"staged"):
    require(role in PINS)
    conn.settimeout(105)
    with conn.makefile("rb") as wire:
        own = line(proc.stdout, 88)
        conn.sendall(own + b"\n")
        peer = line(wire, 88)
        require(peer != own)
        bob, mini = (own, peer) if role == "bob" else (peer, own)
        transcript = hashlib.sha256(DOMAIN + b"|screens|" + bob + mini).hexdigest()
        require(approve(transcript))
        other = b"mini" if role == "bob" else b"bob"
        pin = hashlib.sha256(DOMAIN + b"|" + other + b"|" + peer).hexdigest().encode()
        proc.stdin.write(pin + b"\n" + peer + b"\n")
        proc.stdin.flush()
        if role == "mini":
            conn.sendall(line(proc.stdout, 64) + b"\n")
        proc.stdin.write(line(wire, 64) + b"\n")
        proc.stdin.flush()
        if role == "bob":
            conn.sendall(line(proc.stdout, 64) + b"\n")
        require(proc.stdout.readline(20) == expected + b"\n")
        proc.stdin.close()
        require(proc.wait(timeout=8) == 0 and not proc.stdout.read(1))
        # A pending key alone is never sufficient for activation.
        conn.sendall(b"staged " + transcript.encode() + b"\n")
        require(wire.readline(74) == b"staged " + transcript.encode() + b"\n")
        return transcript


def approve(transcript):
    print("Compare every group on both trusted screens before continuing.")
    print(" ".join(transcript[i:i+8] for i in range(0, 64, 8)), flush=True)
    return input("If identical, enter MATCH. Otherwise close this window. ").strip() == "MATCH"


def command(role):
    node, worker = (pair[0] for pair in PINS[role])
    if role == "mini":
        return [node, worker], dict(cwd=str(MAC / "state"), user=489, group=489, extra_groups=[])
    cmd = ["/usr/bin/systemd-run", "--pipe", "--wait", "--quiet", "--collect", "--expand-environment=no"]
    for prop in ("DynamicUser=yes", "User=andrea-read-pair", "PrivateNetwork=yes", "PrivateTmp=yes",
                 "PrivateDevices=yes", "ProtectHome=yes", "ProtectSystem=strict", "NoNewPrivileges=yes",
                 "StateDirectory=andrea-read-pair", "StateDirectoryMode=0700", "CapabilityBoundingSet=",
                 "TemporaryFileSystem=/run:ro", "WorkingDirectory=/var/lib/andrea-read-pair",
                 "UMask=0077", "RuntimeMaxSec=125", "LimitCORE=0"):
        cmd.extend(["-p", prop])
    return [*cmd, node, worker], {}


def check_pending(role, state):
    require(state.resolve() == state)
    parent = state.lstat()
    key = (state / "reader-key.pending").lstat()
    require(stat.S_ISDIR(parent.st_mode) and stat.S_IMODE(parent.st_mode) == 0o700
            and stat.S_ISREG(key.st_mode) and stat.S_IMODE(key.st_mode) == 0o600
            and key.st_size == 32 and key.st_nlink == 1
            and key.st_uid == parent.st_uid == key.st_gid == parent.st_gid)
    require(key.st_uid == 489 if role == "mini" else 61184 <= key.st_uid <= 65534)


def read_receipt(receipt):
    info = receipt.lstat()
    require(receipt.resolve() == receipt and stat.S_ISREG(info.st_mode)
            and stat.S_IMODE(info.st_mode) == 0o600 and info.st_nlink == 1
            and info.st_uid == 0 and info.st_size == 65)
    value = receipt.read_bytes()
    require(re.fullmatch(b"[0-9a-f]{64}\n", value))
    return value[:-1].decode("ascii")


def main(args):
    require(os.getuid() == os.geteuid() == 0 and args in (["--check"], ["--pair"], ["--receipt"]))
    require(sys.platform in ("darwin", "linux"))
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    role = "mini" if sys.platform == "darwin" else "bob"
    base = MAC if role == "mini" else LINUX
    state = MAC / "state" if role == "mini" else Path("/var/lib/private/andrea-read-pair")
    receipt = base / "pair.complete"
    verify(role)
    if args == ["--receipt"]:
        require(os.isatty(1))
        check_pending(role, state)
        print("Completed public pairing fingerprint", read_receipt(receipt))
        return
    require(not os.path.lexists(receipt) and not os.path.lexists(state / "reader-key.pending"))
    if role == "mini":
        require(not os.path.lexists(state / ".env"))
        require(subprocess.run(["/bin/launchctl", "print", "system/com.andrea.private-read-pilot"],
                               capture_output=True, timeout=5).returncode != 0)
    else:
        require(not os.path.lexists("/etc/credstore.encrypted/andrea-reader"))
    if args == ["--check"]:
        print("Pairing worker verified. No key generated.")
        return
    require(all(os.isatty(n) for n in (0, 1, 2)))
    if role == "bob":
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import andrea_audit
        andrea_audit.held()
        require(andrea_audit.worker(andrea_audit.STATE, andrea_audit.ANCHOR, "verify") == b"verified")
    local, peer = endpoints(base / "peers")
    cmd, options = command(role)
    signal.alarm(210)
    with connect(role, local, peer) as conn:
        with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env={"PATH": "/usr/bin:/bin"}, **options) as proc:
            try:
                transcript = exchange(role, conn, proc, approve)
            finally:
                if proc.poll() is None:
                    proc.kill()
    check_pending(role, state)
    with receipt.open("x") as stream:
        stream.write(transcript + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    require(read_receipt(receipt) == transcript)
    print("Pending key staged. Verify both receipts separately before activation.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        raise SystemExit("Pairing stopped. Preserve pending state. No activation.") from None
