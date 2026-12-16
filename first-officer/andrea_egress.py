"""Bound the two pilot slices to independent expiring destinations."""
import ipaddress
import math
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import time

HOSTS = {"model": ("chatgpt.com", "auth.openai.com"), "relay": ("api.telegram.org",)}
SLICES = {role: f"andrea{role}.slice" for role in HOSTS}
TABLE = 'andrea_private'
SHARED = ipaddress.IPv4Network((0x64400000, 10))  # RFC 6598
FAMILIES = {"A": 4, "AAAA": 6}
STUB = "127.0.0.53"
ROOT = Path("/sys/fs/cgroup")


def require(ok):
    if not ok:
        raise ValueError("policy unavailable")


def run(*cmd, data=None):
    result = subprocess.run(cmd, input=data, capture_output=True, text=True,
                            env={"PATH": "/usr/sbin:/usr/bin"}, timeout=4, check=True)
    require(len(result.stdout) < 65536)
    return result.stdout


def parse(host, family, answer):
    """Accept only terminal addresses linked to the fixed query name."""
    name = host + "."
    visited = {name}
    ttl = 60
    addresses = set()
    for line in answer.splitlines():
        owner, seconds, zone, kind, value = line.lower().split()
        require(owner == name and zone == "in" and seconds.isdecimal())
        ttl = min(ttl, int(seconds))
        if kind == "cname":
            require(not addresses and len(visited) < 8 and value not in visited
                    and re.fullmatch(r"[a-z0-9.-]{1,253}[.]", value))
            name = value
            visited.add(name)
            continue
        require(kind == family.lower() and "%" not in value)
        ip = ipaddress.ip_address(value)
        require(ip.version == FAMILIES[family] and ip.is_global and not ip.is_multicast
                and not ip.is_reserved and not getattr(ip, "ipv4_mapped", None))
        addresses.add(ip)
        require(len(addresses) <= 16)
    return addresses, ttl


def resolve():
    pools = {role: {} for role in HOSTS}
    fresh = {}
    for role, hosts in HOSTS.items():
        for host in hosts:
            fresh[host] = 0
            for family in FAMILIES:
                start = time.monotonic()
                answer = run("/usr/bin/dig", "-r", "@" + STUB, host + ".", family,
                             "+noall", "+answer", "+ttlid", "+tries=1", "+time=2")
                ips, ttl = parse(host, family, answer)
                if ips:
                    fresh[host] = max(fresh[host], start + ttl)
                for ip in ips:
                    pools[role][ip] = min(pools[role].get(ip, math.inf), start + ttl)
    return pools, min(fresh.values())


def layout():
    lines = [f"create table inet {TABLE}"]
    for role in HOSTS:
        for version in (4, 6):
            lines.append(f"add set inet {TABLE} {role}{version} {{ type ipv{version}_addr; flags timeout; }}")
        lines.append(f"add chain inet {TABLE} {role}")
        prefix = f"add rule inet {TABLE} {role} "
        lines.extend([prefix + f'ip daddr {STUB} oifname "lo" meta l4proto {{ tcp, udp }} th dport 53 accept',
                      prefix + f"ip daddr @{role}4 tcp dport 443 accept",
                      prefix + f"ip6 daddr @{role}6 tcp dport 443 accept"])
        if role == "relay":
            lines.append(f"add set inet {TABLE} mini {{ type ipv4_addr; flags timeout; }}")
            lines.append(prefix + 'ip daddr @mini oifname "tailscale0" tcp dport 38741 accept')
        lines.append(prefix + "drop")
    lines.append(f"add chain inet {TABLE} output {{ type filter hook output priority filter; policy accept; }}")
    for role, unit in SLICES.items():
        lines.append(f'add rule inet {TABLE} output socket cgroupv2 level 1 "{unit}" jump {role}')
    return "\n".join(lines) + "\n"


def update(pools, peer, now):
    peer = ipaddress.IPv4Address(peer)
    require(peer in SHARED)
    lines = []
    grants = {}
    refresh = 15
    for role in HOSTS:
        grants[role] = []
        for version in (4, 6):
            target = f"inet {TABLE} {role}{version}"
            lines.append("flush set " + target)
            for address, expiry in pools[role].items():
                ttl = math.floor(expiry - now)
                if address.version != version or ttl <= 0:
                    continue
                require(1 <= ttl <= 60)
                refresh = min(refresh, max(1, ttl // 2))
                grants[role].append(str(address) + "/" + str(address.max_prefixlen))
                lines.append(f"add element {target} {{ {address} timeout {ttl}s }}")
    lines.extend([f"flush set inet {TABLE} mini", f"add element inet {TABLE} mini {{ {peer} timeout 45s }}"])
    grants["relay"].append(str(peer) + "/32")
    return "\n".join(lines) + "\n", grants, refresh


def grant(role, ips):
    run("/usr/bin/systemctl", "set-property", "--runtime", SLICES[role],
        "IPAddressAllow=", *["IPAddressAllow=" + ip for ip in sorted(ips)])


def nft(data):
    run("/usr/sbin/nft", "-f", "-", data=data)


def slices():
    return tuple((ROOT / name).stat().st_ino for name in SLICES.values())


def endpoint():
    file = Path("/run/andrea-cutover/network")
    info = file.lstat()
    require(file.resolve() == file and stat.S_ISREG(info.st_mode) and info.st_uid == 0
            and info.st_nlink == 1 and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 16)
    return str(ipaddress.IPv4Address(file.read_text("ascii").removesuffix("\n")))


def serve(peer, notify):
    require(os.getuid() == 0 and Path("/run/andrea-cutover/ready").is_file())
    require(ipaddress.IPv4Address(peer) in SHARED)
    route = run("/usr/sbin/ip", "-4", "route", "get", peer).splitlines()[0].split()
    require(route[route.index("dev") + 1] == "tailscale0")
    identity = slices()
    nft(layout())
    previous = {}
    while True:
        pools, fresh_until = resolve()
        batch, grants, interval = update(pools, peer, time.monotonic())
        require(identity == slices())
        nft(batch)
        for role, ips in grants.items():
            if set(ips) != previous.get(role):
                grant(role, ips)
                previous[role] = set(ips)
        require(identity == slices())
        if fresh_until > time.monotonic() and grants["model"] and len(grants["relay"]) > 1:
            notify(b"READY=1\nWATCHDOG=1")
        else:
            interval = 1
        time.sleep(interval)


def main(args):
    if args == ["--check"]:
        pools, fresh_until = resolve()
        require(all(pools.values()) and fresh_until > time.monotonic())
        print("Both pilot destination groups resolved")
    elif args == ["--serve"]:
        peer = endpoint()
        require(os.environ["NOTIFY_SOCKET"] == "/run/systemd/notify")
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
            channel.connect("/run/systemd/notify")
            serve(peer, channel.sendall)
    elif args == ["--clear-grants"]:
        failed = False
        for role in HOSTS:
            try:
                grant(role, [])
            except (OSError, ValueError, subprocess.SubprocessError):
                failed = True
        require(not failed)
    else:
        raise ValueError()


if __name__ == "__main__":
    try:
        main(sys.argv[1:])
    except Exception:
        raise SystemExit("Pilot egress unavailable") from None
