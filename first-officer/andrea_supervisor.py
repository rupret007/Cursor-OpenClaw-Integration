"""Poller admission watchdog. Only PID 1 handles the two root-owned gates."""
import os
from pathlib import Path
import socket
import sys
import time

from andrea_pilot_health import healthy

STARTUP = 120
INTERVAL = 5
MAX_MISSES = 3


def monitor(probe, notify, clock=time.monotonic, sleep=time.sleep):
    deadline = clock() + STARTUP
    live = False
    misses = 0
    notify(b"READY=1\nSTATUS=Armed, awaiting gateway and polling")
    while True:
        if not live and clock() >= deadline:
            return 1
        ok = probe()
        if not live and clock() >= deadline:
            return 1
        if ok:
            live = True
            misses = 0
            status = b"Gateway and polling ready"
        elif live:
            misses += 1
            if misses >= MAX_MISSES:
                return 1
            status = b"Health check missed"
        else:
            status = b"Awaiting gateway and polling"
        notify(b"WATCHDOG=1\nSTATUS=" + status)
        sleep(INTERVAL if live else max(0, min(INTERVAL, deadline - clock())))


def main():
    if (os.getuid() == 0 or os.listdir("/sys/class/net") != ["lo"]
            or os.environ.get("NOTIFY_SOCKET") != "/run/systemd/notify"
            or os.environ.get("WATCHDOG_USEC") != "20000000"
            or "CREDENTIALS_DIRECTORY" in os.environ
            or any(os.path.lexists(Path("/run") / name) for name in (
                "systemd/private", "docker.sock", "andrea-model", "andrea-cutover", "user"))):
        return 1
    with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as channel:
        channel.settimeout(1)
        channel.connect("/run/systemd/notify")
        return monitor(lambda: healthy(39743), channel.sendall)


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception:
        sys.exit(1)
