"""Check the packaged gateway's synthetic trace with the production monitor offline."""

import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "first-officer"))
from andrea_health import reply_counts, trace_rows


def verify(directory, keys):
    if len(keys) != 3 or len(set(keys)) != 3:
        raise ValueError("Expected distinct synthetic turns")
    rows = [row for row in trace_rows(directory) if row[1] in keys]
    if len(rows) != 6:
        raise ValueError("Expected three inbound events and three final sends")
    now = max(row[0] for row in rows)

    def expect(events, stamp, failed, missing):
        if reply_counts(events, stamp) != {"failed_replies": failed, "unconfirmed_replies": missing}:
            raise ValueError("Unexpected receipt health")

    # Two identical greetings, one unsuccessful, followed by a successful forecast.
    # Suppress only the second greeting's receipt. The forecast must not clear it.
    gap = [row for row in rows if not (row[1] == keys[1] and row[2] == "delivery")]
    expect(rows, now, 1, 0)
    expect(gap, now + 180_001, 1, 1)
    expect(reversed(rows), now + 180_001, 1, 0)
    for key, failed in zip(keys, (1, 0, 0), strict=True):
        expect([row for row in rows if row[1] == key], now + 180_001, failed, 0)


if __name__ == "__main__":
    verify(Path.home() / ".openclaw/logs/conductor", json.load(sys.stdin))
