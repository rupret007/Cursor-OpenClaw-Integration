"""Read-only pilot checks. Run inside the relay network namespace as its UID."""
import http.client
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import time
from contextlib import closing


def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError()
    return dict(pairs)


def ready(port, relay=False):
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request("GET", "/readyz")
        response = connection.getresponse()
        raw = response.read(4097)
        if response.status != 200 or len(raw) > 4096:
            return False
        data = json.loads(raw, object_pairs_hook=unique)
        return (isinstance(data, dict) and data.get("ready") is True
                and not data.get("failures") and not data.get("degraded")
                and (not relay or data.get("polling") is True))
    except (ValueError, OSError, http.client.HTTPException):
        return False
    finally:
        connection.close()


def healthy(port):
    return ready(port) and ready(38742, relay=True)


def open_inbox(folder):
    file = folder / "telegram-inbox.sqlite"
    directory = folder.lstat()
    info = file.lstat()
    if not (os.getuid() == os.geteuid() != 0 and folder.is_absolute() and folder.resolve() == folder
            and stat.S_ISDIR(directory.st_mode) and stat.S_ISREG(info.st_mode)
            and directory.st_uid == info.st_uid == os.getuid()
            and info.st_nlink == 1 and not (info.st_mode | directory.st_mode) & 0o077):
        raise ValueError()
    db = sqlite3.connect(file.as_uri() + "?mode=ro", uri=True, timeout=1)
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def baseline(db):
    last = db.execute("SELECT COALESCE(MAX(message_id),0) FROM inbox").fetchone()[0]
    return last, int(time.time())


def receipt(db, start):
    # Only for a quiet, single-turn acceptance window. Ordinary commands may bypass the relay.
    last, since = start
    rows = db.execute("""SELECT outcome='confirmed', outcome IS NULL, text IS NULL,
                                sent_at BETWEEN ? AND ?
                         FROM inbox WHERE message_id>? LIMIT 2""",
                      (since, int(time.time()), last)).fetchall()
    if not rows:
        return "waiting"
    if len(rows) != 1:
        return "ambiguous"
    confirmed, pending, cleared, fresh = rows[0]
    if not fresh:
        return "unconfirmed"
    if pending:
        return "pending"
    return "confirmed" if confirmed and cleared else "unconfirmed"


def main(args):
    if args not in ([], ["--watch-one"]):
        return 2
    try:
        port = int(os.environ.get("PILOT_GATEWAY_PORT", "0"))
    except ValueError:
        return 2
    if not 1 <= port <= 65535 or port == 38742:
        return 2
    if not healthy(port):
        print("Gateway or polling unavailable")
        return 1
    if not args:
        print("Gateway ready and relay polling recent")
        return 0
    with closing(open_inbox(Path(os.environ["ANDREA_TEXT_STATE"]))) as db:
        start = baseline(db)
        print("Watching one new private turn", flush=True)
        deadline = time.monotonic() + 120
        result = "waiting"
        while time.monotonic() < deadline:
            result = receipt(db, start)
            if result not in ("waiting", "pending"):
                if (result == "confirmed" and healthy(port) and receipt(db, start) == result
                        and time.monotonic() < deadline):
                    print("One fresh private Telegram receipt confirmed")
                    return 0
                print("Acceptance failed or ambiguous")
                return 1
            time.sleep(1)
        print("No new owner turn" if result == "waiting" else "Owner turn has no final receipt")
        return 1


if __name__ == "__main__":
    try:
        raise SystemExit(main(sys.argv[1:]))
    except Exception:
        raise SystemExit("Pilot verification unavailable") from None
