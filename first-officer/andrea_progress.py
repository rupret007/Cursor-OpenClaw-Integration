"""Preview one morning's planned tasks against that evening's completion record."""

import argparse
import json
from pathlib import Path
import runpy
import sys


# Reuse the digest's check by path, so the command also runs under `python3 -IB`.
_digest = runpy.run_path(str(Path(__file__).resolve().parent / "andrea_digest.py"))
planned_versus_done = _digest["planned_versus_done"]
ObservationTimeError = _digest["ObservationTimeError"]


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="Recorded morning plan (JSON)")
    parser.add_argument("evening", type=Path, help="Recorded evening completion record (JSON)")
    args = parser.parse_args(argv)
    try:
        summary = planned_versus_done(
            json.loads(args.plan.read_text(encoding="utf-8")),
            json.loads(args.evening.read_text(encoding="utf-8")),
        )
    except ObservationTimeError as error:
        print(error, file=sys.stderr)
        return 1
    except (OSError, ValueError, TypeError, OverflowError, RecursionError):
        print("Need a valid morning plan and evening record.", file=sys.stderr)
        return 1
    print(summary["text"], end="")
    print("Preview only. Nothing saved or sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
