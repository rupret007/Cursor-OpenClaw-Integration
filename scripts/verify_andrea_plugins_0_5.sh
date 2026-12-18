#!/usr/bin/env bash
# Read-only registration and health check for the nine Phases 0-5 plugins.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -B "${ROOT}/first-officer/verify_plugins_0_5.py" "$@"
