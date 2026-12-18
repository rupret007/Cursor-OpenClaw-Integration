#!/usr/bin/env bash
# Print one local subscription reading as JSON. Does not launch a model CLI.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -B "${ROOT}/first-officer/quota_evidence.py" probe "$@"
