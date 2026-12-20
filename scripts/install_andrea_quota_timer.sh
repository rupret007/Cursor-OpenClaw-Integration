#!/usr/bin/env bash
# Dry-run the Andrea quota timer install. Live enable waits for Jeff's change window.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APPLY=0
for arg in "$@"; do
  case "$arg" in
    --apply|--enable|--now) APPLY=1 ;;
    --dry-run) APPLY=0 ;;
    -h|--help)
      echo "Usage: bash scripts/install_andrea_quota_timer.sh [--dry-run]"
      echo "Prints the timer install plan. Does not copy units, enable timers, or restart services."
      exit 0
      ;;
    *)
      echo "Unknown argument: $arg" >&2
      exit 2
      ;;
  esac
done

echo "Quota timer install plan (dry-run):"
echo "  writer: ${ROOT}/first-officer/quota_evidence.py -> ~/.local/lib/andrea/quota_evidence.py"
echo "  probe:  ${ROOT}/scripts/andrea_quota_probe_openclaw.py -> ~/.local/lib/andrea/andrea_quota_probe_openclaw.py"
echo "  unit:   ${ROOT}/first-officer/systemd/andrea-quota-evidence.service"
echo "  timer:  ${ROOT}/first-officer/systemd/andrea-quota-evidence.timer"
echo "  env:    QUOTA_SOURCE_CMD=\$HOME/.local/lib/andrea/andrea_quota_probe_openclaw.py"
echo "  dest:   QUOTA_EVIDENCE_PATH=\$HOME/.local/state/openclaw-firstofficer/quota-evidence.json"
echo "This command does not install, enable, or start the timer."
echo "Live install waits for Jeff's change window after merge."

if [[ "$APPLY" -eq 1 ]]; then
  echo "Refusing --apply in this revision. Live timer install needs Jeff's change window." >&2
  exit 2
fi
