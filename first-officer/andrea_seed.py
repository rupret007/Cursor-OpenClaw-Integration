"""Single-use operator checkpoint. Never create admission gates or start polling."""
import getpass
import hmac
import ipaddress
import os
from pathlib import Path
import re
import resource
import subprocess
import sys
import warnings

sys.path.insert(0, str(Path(__file__).resolve().parent))
import andrea_attended as attended
import andrea_handoff as handoff
from andrea_attended import audit, confirm, pair, require, window

IMPORT = """import sys
sys.path.insert(0, '/opt/andrea-relay/first-officer')
import andrea_read_probe as probe
"""
BOT = IMPORT + """
import re
token = probe.service_credential("telegram-local")
if not re.fullmatch(rb"[1-9][0-9]{5,11}:[A-Za-z0-9_-]{30,}", token):
    sys.exit(1)
sys.stdout.buffer.write(token.split(b":", 1)[0])
"""
READ = IMPORT + """
import asyncio
config = probe.service_config()
if sys.stdin.read(64).splitlines() != [config["ANDREA_BRIDGE_BIND"],config["ANDREA_BRIDGE_PEER"]]:
    sys.exit(1)
rows = asyncio.run(probe.ReadBridge(config).self_history())
if not 1 <= len(rows) <= 30:
    sys.exit(1)
print("verified")
"""


def isolated(peer=None):
    cmd = ["/usr/bin/systemd-run", "--quiet", "--wait", "--pipe", "--collect",
           "--expand-environment=no"]
    props = [p for p in handoff.BASE if p not in ("PrivateNetwork=yes", "RuntimeMaxSec=35")]
    props.extend(["DynamicUser=yes", "RuntimeMaxSec=65"])
    if peer is None:
        props.extend(["PrivateNetwork=yes", handoff.credential("telegram-local")])
        data = b""
    else:
        local, remote = peer
        require(local != remote and all(ipaddress.IPv4Address(ip) in pair.TAILNET for ip in peer))
        props.extend(["IPAddressDeny=any", "IPAddressAllow="+remote+"/32",
                      "RestrictAddressFamilies=AF_INET AF_UNIX",
                      "LoadCredentialEncrypted=reader.json:"+str(attended.READER)])
        data = (local+"\n"+remote+"\n").encode("ascii")
    for prop in props:
        cmd.extend(["-p", prop])
    result = subprocess.run([*cmd, "/usr/bin/python3", "-IB", "-c", BOT if peer is None else READ],
                            env=window.ENV, input=data, capture_output=True, check=True, timeout=75)
    if peer is None:
        require(re.fullmatch(rb"[1-9][0-9]{5,11}", result.stdout))
        return result.stdout.decode("ascii")
    require(result.stdout == b"verified\n")


def validate_ids(owner, bot):
    require(re.fullmatch("[1-9][0-9]{0,15}", owner) and int(owner) < 2**53)
    require(re.fullmatch("[1-9][0-9]{5,11}", bot) and owner != bot)


def identity(owner, bot, packet):
    validate_ids(owner, bot)
    match = re.fullmatch(rb"\[[0-9]+,(0|[1-9][0-9]{0,15})\]\.[0-9a-f]{64}", packet)
    require(match and int(match[1])+1 < 2**53)
    return (f"ANDREA_TEXT_OWNER={owner}\nANDREA_TELEGRAM_BOT_ID={bot}\n"
            f"PILOT_START_OFFSET={int(match[1])+1}\n").encode("ascii")


def proofs():
    pair.check_pending("bob", Path("/var/lib/private/andrea-read-pair"))
    receipt = pair.read_receipt(pair.LINUX / "pair.complete")
    scope = confirm.status(pair.LINUX / "scope.complete", attended.READER, 0, 0o400)
    for label, expected in (("pairing", receipt), ("scope", scope)):
        print("Compare the Mini's completed", label, "fingerprint with this one")
        print(" ".join(expected[i:i+8] for i in range(0, 64, 8)), flush=True)
        require(hmac.compare_digest(input("Enter MATCH only for identical fingerprints: "), "MATCH"))


def prepare():
    root = window.ROOT
    fd = audit.held()
    try:
        window.exclusive("/run/andrea-telegram-setup.lock")
        attended.fenced()
        require(not any(p for pattern in ("retiring-*", "seeding-*", "seeded-*")
                        for p in root.glob(pattern)))
        held, = root.glob("hold-*")
        attended.private(held, 0o600)
        tag, uid, _ = held.read_text("ascii").split()
        require(held.name == "hold-"+tag and re.fullmatch("[a-f0-9]{24}", tag))
        require(audit.worker(audit.STATE, audit.ANCHOR, "verify") == b"verified")
        peers = attended.peer_check()
        require(pair.endpoints(pair.LINUX/"peers") == peers)
        proofs()
        bot = isolated()
        owner = getpass.getpass("Verified Telegram owner numeric ID (hidden): ")
        require(owner == getpass.getpass("Repeat owner ID (hidden): "))
        validate_ids(owner, bot)
        print("Checking read-only health and exact self-thread history. No content will be displayed.")
        isolated(peers)
        target = root / ("identity-"+tag)
        require(not os.path.lexists(target))
        seeding = root / ("seeding-"+tag)
        require(input("End pre-poll restoration and seed the checkpoint once? Type SEED: ") == "SEED")

        def commit():
            attended.fenced()
            attended.move_record(held, seeding)

        packet = handoff.transfer(int(uid), seed=True, before_seed=commit)
        confirm.publish_verified(target, identity(owner, bot, packet), 0o600)
        attended.move_record(seeding, root / ("seeded-"+tag))
    finally:
        os.close(fd)


def main(args):
    require(args == ["--prepare"] and os.getuid() == os.geteuid() == 0)
    require(all(os.isatty(i) for i in (0, 1, 2)))
    warnings.simplefilter("error", getpass.GetPassWarning)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    os.umask(0o077)
    prepare()
    print("Checkpoint verified. Polling remains disabled.")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except (Exception, KeyboardInterrupt):
        raise SystemExit("Preparation incomplete. Inspect hold or seeding state. Never retry a partial seed.") from None
