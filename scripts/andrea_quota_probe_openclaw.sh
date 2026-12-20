#!/usr/bin/env bash
# Print one OpenClaw usage reading as quota-evidence JSON. Read-only.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -B "${ROOT}/scripts/andrea_quota_probe_openclaw.py" "$@"
