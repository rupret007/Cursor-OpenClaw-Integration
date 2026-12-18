#!/usr/bin/env bash
# Initialize the memory-wiki vault. Dry-run is the default. --apply writes.
# The agent directory is the live OpenClaw agent, or main when no config is present.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
exec python3 -B "${ROOT}/first-officer/memory_phase2.py" seed "$@"
