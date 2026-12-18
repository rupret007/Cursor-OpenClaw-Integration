#!/usr/bin/env bash
# Dry-run by default. --apply restarts OpenClaw only after validation.
# Changing the live ~/.openclaw directory requires --allow-live.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -B "${ROOT}/first-officer/phases_0_5_rollout.py" "$@"
