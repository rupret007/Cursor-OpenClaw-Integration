"""One-shot Linux reader. Only a status and optional count leave this process."""

import asyncio
import json
import os
import re
import stat
import struct
import sys

from text_bridge import ReadBridge, require


def unique_fields(pairs):
    require(len(pairs) == len(dict(pairs)))
    return dict(pairs)


def settings(data):
    require(0 < len(data) <= 4096)
    obj = json.loads(data.decode("utf-8"), object_pairs_hook=unique_fields)
    require(isinstance(obj, dict) and set(obj) == {"bind", "peer", "key", "chat", "contact"})
    require(all(isinstance(v, str) and v.strip() == v and v for v in obj.values()))
    require(re.fullmatch(r"iMessage;-;[^,;\s/\\]+", obj["chat"]))
    require(len(obj["contact"]) <= 256 and obj["contact"].isprintable())
    return dict(ANDREA_BRIDGE_ENABLED="1", ANDREA_BRIDGE_SEND="0",
                ANDREA_BRIDGE_BIND=obj["bind"], ANDREA_BRIDGE_PEER=obj["peer"],
                ANDREA_BRIDGE_KEY=obj["key"], ANDREA_BRIDGE_CHATS=obj["chat"],
                ANDREA_SELF_CONTACT=obj["contact"])


def private_access(fd, info, uid, perm):
    # systemd may grant the transient UID a named ACL on a root-owned file.
    # Accept only the observed Linux ACL v2 layout, with no group/other access.
    if info.st_uid == uid:
        return not info.st_mode & 0o077
    if info.st_uid != 0 or info.st_mode & 0o007:
        return False
    unset = 0xffffffff
    entries = [(1, perm, unset), (2, perm, uid), (4, 0, unset),
               (16, perm, unset), (32, 0, unset)]
    expected = struct.pack("<I", 2) + b"".join(struct.pack("<HHI", *e) for e in entries)
    return os.getxattr(fd, "system.posix_acl_access") == expected


def service_config():
    require(not any(k.startswith(("ANDREA_", "BLUEBUBBLES_")) for k in os.environ))
    return reader_credential()


def service_credential(name):
    require(name in ("reader.json", "telegram-upstream", "telegram-local"))
    require(sys.platform == "linux" and os.getuid() == os.geteuid() != 0)
    directory = os.environ["CREDENTIALS_DIRECTORY"]
    require(re.fullmatch(r"/run/credentials/[a-zA-Z0-9_.@-]+\.service", directory))
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC
    parent = os.open(directory, flags | os.O_DIRECTORY)
    try:
        require(private_access(parent, os.fstat(parent), os.getuid(), 5))
        fd = os.open(name, flags | os.O_NONBLOCK, dir_fd=parent)
    finally:
        os.close(parent)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
        require(private_access(fd, info, os.getuid(), 4))
        data = stream.read(4097)
        require(0 < len(data) <= 4096)
        return data


def reader_credential():
    return settings(service_credential("reader.json"))


def main(args):
    require(args in (["--read-health"], ["--self-check"]))
    client = ReadBridge(service_config())
    if args == ["--read-health"]:
        asyncio.run(client.health())
        print("connected; read-only")
    else:
        rows = asyncio.run(client.self_history())
        require(rows)
        print(f"connected; read-only; verified rows={len(rows)}")


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        raise SystemExit("Private reader unavailable") from None
