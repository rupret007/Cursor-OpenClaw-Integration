#!/usr/bin/env bash
# Refresh included-subscription quota evidence. A reading is required.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -B "${ROOT}/first-officer/quota_evidence.py" "$@"
