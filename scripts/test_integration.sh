#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CLI="${BASE_DIR}/scripts/cursor_openclaw.py"
TEST_FILE="${BASE_DIR}/tests/test_cursor_openclaw.py"

echo "[1/12] Validate required files..."
for f in "$CLI" "$TEST_FILE" "${BASE_DIR}/README.md" "${BASE_DIR}/GUARDRAILS.md" "${BASE_DIR}/.env.example" "${BASE_DIR}/requirements-test.txt" "${BASE_DIR}/docs/ANDREA_OPENCLAW_HYBRID_SKILLS.md" "${BASE_DIR}/docs/ANDREA_LOCKSTEP_ARCHITECTURE.md" "${BASE_DIR}/docs/ANDREA_LOCKSTEP_REVIEW_FINDINGS.md" "${BASE_DIR}/docs/ANDREA_TELEGRAM_TRI_LLM_SPRINT.md" "${BASE_DIR}/docs/ANDREA_ALEXA_INTEGRATION.md" "${BASE_DIR}/docs/ANDREA_ALEXA_USER_SETUP.md" "${BASE_DIR}/docs/ALEXA_CLOUD_EDGE_TEMPLATE.md" "${BASE_DIR}/scripts/setup_admin.sh" "${BASE_DIR}/scripts/env_loader.py" "${BASE_DIR}/scripts/cursor_api_common.py" "${BASE_DIR}/scripts/handoff_context.py" "${BASE_DIR}/scripts/exhaustive_feature_check.sh" "${BASE_DIR}/scripts/alexa_edge_lambda.py" "${BASE_DIR}/scripts/andrea_capabilities.py" "${BASE_DIR}/scripts/andrea_doctor_receipt.py" "${BASE_DIR}/scripts/andrea_experience_cycle.py" "${BASE_DIR}/scripts/andrea_reliability_probes.sh" "${BASE_DIR}/scripts/dotenv_set_key.py" "${BASE_DIR}/scripts/openclaw_apply_openai_key.sh" "${BASE_DIR}/scripts/andrea_readiness_grade.py" "${BASE_DIR}/scripts/andrea_security_sanity.sh" "${BASE_DIR}/scripts/andrea_slo_check.sh" "${BASE_DIR}/scripts/andrea_doctor.sh" "${BASE_DIR}/scripts/andrea_model_guard.sh" "${BASE_DIR}/scripts/andrea_openclaw_enforce.sh" "${BASE_DIR}/scripts/andrea_release_gate.sh" "${BASE_DIR}/scripts/andrea_services.sh" "${BASE_DIR}/scripts/andrea_slo_telegram.sh" "${BASE_DIR}/scripts/andrea_slo_telegram_probe.py" "${BASE_DIR}/scripts/andrea_sync_server.py" "${BASE_DIR}/scripts/andrea_sync_health.py" "${BASE_DIR}/scripts/andrea_sync_cursor_report.py" "${BASE_DIR}/scripts/andrea_sync_publish_capabilities.py" "${BASE_DIR}/scripts/andrea_sync_openclaw_hybrid.py" "${BASE_DIR}/scripts/andrea_kill_switch.sh" "${BASE_DIR}/scripts/andrea_lockstep_telegram_e2e.py" "${BASE_DIR}/scripts/andrea_communication_smoke.sh" "${BASE_DIR}/scripts/andrea_full_cycle.sh" "${BASE_DIR}/scripts/andrea_wrap_up_prereqs.sh" "${BASE_DIR}/scripts/macos/install_andrea_launchagents.sh" "${BASE_DIR}/scripts/macos/andrea_launchagent_lib.sh" "${BASE_DIR}/scripts/macos/andrea_openclaw_gateway_refresh.sh" "${BASE_DIR}/scripts/macos/andrea_post_login_bootstrap.sh" "${BASE_DIR}/scripts/macos/com.andrea.andrea-post-login-bootstrap.plist.template" "${BASE_DIR}/scripts/macos/com.andrea.andrea-localtunnel.plist.template" "${BASE_DIR}/scripts/macos/com.andrea.openclaw-gateway-refresh.plist.template"; do
  [[ -f "$f" ]] || { echo "Missing file: $f" >&2; exit 1; }
done
bash -n "${BASE_DIR}/scripts/setup_admin.sh"
bash -n "${BASE_DIR}/scripts/exhaustive_feature_check.sh"
bash -n "${BASE_DIR}/scripts/andrea_reliability_probes.sh"
bash -n "${BASE_DIR}/scripts/openclaw_apply_openai_key.sh"
bash -n "${BASE_DIR}/scripts/andrea_security_sanity.sh"
bash -n "${BASE_DIR}/scripts/andrea_slo_check.sh"
bash -n "${BASE_DIR}/scripts/andrea_doctor.sh"
bash -n "${BASE_DIR}/scripts/andrea_model_guard.sh"
bash -n "${BASE_DIR}/scripts/andrea_openclaw_enforce.sh"
bash -n "${BASE_DIR}/scripts/andrea_release_gate.sh"
bash -n "${BASE_DIR}/scripts/andrea_services.sh"
bash -n "${BASE_DIR}/scripts/andrea_slo_telegram.sh"
bash -n "${BASE_DIR}/scripts/andrea_kill_switch.sh"
bash -n "${BASE_DIR}/scripts/andrea_communication_smoke.sh"
bash -n "${BASE_DIR}/scripts/andrea_full_cycle.sh"
bash -n "${BASE_DIR}/scripts/andrea_wrap_up_prereqs.sh"
bash -n "${BASE_DIR}/scripts/macos/install_andrea_launchagents.sh"
bash -n "${BASE_DIR}/scripts/macos/andrea_launchagent_lib.sh"
bash -n "${BASE_DIR}/scripts/macos/andrea_openclaw_gateway_refresh.sh"
bash -n "${BASE_DIR}/scripts/macos/andrea_post_login_bootstrap.sh"
bash -n "${BASE_DIR}/scripts/macos/andrea_localtunnel.sh"
bash -n "${BASE_DIR}/scripts/rollout_andrea_phases_0_5.sh"
bash -n "${BASE_DIR}/scripts/andrea_quota_evidence.sh"
bash -n "${BASE_DIR}/scripts/andrea_quota_probe.sh"
bash -n "${BASE_DIR}/scripts/andrea_quota_probe_openclaw.sh"
bash -n "${BASE_DIR}/scripts/install_andrea_quota_timer.sh"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_quota_probe_openclaw.py"
bash -n "${BASE_DIR}/scripts/seed_memory_wiki.sh"
bash -n "${BASE_DIR}/scripts/verify_andrea_plugins_0_5.sh"
python3 -m py_compile "${BASE_DIR}/first-officer/phases_0_5_rollout.py"
python3 -m py_compile "${BASE_DIR}/first-officer/quota_evidence.py"
python3 -m py_compile "${BASE_DIR}/first-officer/verify_plugins_0_5.py"
python3 -m py_compile "${BASE_DIR}/scripts/env_loader.py"
python3 -m py_compile "${BASE_DIR}/scripts/cursor_api_common.py"
python3 -m py_compile "${BASE_DIR}/scripts/handoff_context.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_capabilities.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_doctor_receipt.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_readiness_grade.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_slo_telegram_probe.py"
python3 -m py_compile "${BASE_DIR}/scripts/dotenv_set_key.py"
python3 -m py_compile "${BASE_DIR}/scripts/alexa_edge_lambda.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_experience_cycle.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_sync_server.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_sync_health.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_sync_cursor_report.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_sync_publish_capabilities.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_sync_openclaw_hybrid.py"
python3 -m py_compile "${BASE_DIR}/scripts/andrea_lockstep_telegram_e2e.py"
while IFS= read -r _py; do
  python3 -m py_compile "$_py"
done < <(find "${BASE_DIR}/services" -name "*.py" 2>/dev/null | sort)
for f in "${BASE_DIR}/first-officer/litellm/configure.py" "${BASE_DIR}/first-officer/usage/track.py" \
         "${BASE_DIR}/first-officer/release.py" "${BASE_DIR}/first-officer/lanes/queue.py" \
         "${BASE_DIR}/first-officer/tracing/deliver.py" "${BASE_DIR}/first-officer/qa/flaky.py" \
         "${BASE_DIR}/first-officer/status/publish.py" \
         "${BASE_DIR}/first-officer/acceptance/cycle.py" \
         "${BASE_DIR}/first-officer/pilot/rehearse.py" \
         "${BASE_DIR}/first-officer/pilot/rollback_drill.py" \
         "${BASE_DIR}/first-officer/privacy/scan.py" \
         "${BASE_DIR}/first-officer/archive.py" \
         "${BASE_DIR}/first-officer/pinhttp.py" \
         "${BASE_DIR}/first-officer/guard/sanitize.py" \
         "${BASE_DIR}/first-officer/guard/restricted_fetch.py" \
         "${BASE_DIR}/first-officer/guard/boundary.py" \
         "${BASE_DIR}/first-officer/mcp_phase1.py" \
         "${BASE_DIR}/first-officer/memory_phase2.py" \
         "${BASE_DIR}/first-officer/policy_phase3.py" \
         "${BASE_DIR}/first-officer/browser_phase4.py" \
         "${BASE_DIR}/first-officer/voice_phase5.py"; do
  [[ -f "$f" ]] || { echo "Missing file: $f" >&2; exit 1; }
  python3 -m py_compile "$f"
done
for f in "${BASE_DIR}/TEST-NOW.md" "${BASE_DIR}/JEFF-ACTIONS.md"; do
  [[ -f "$f" ]] || { echo "Missing file: $f" >&2; exit 1; }
done

echo "[2/12] Guardrails registry invariant..."
python3 -m pytest -q "${BASE_DIR}/tests/test_guardrails_registry.py"

echo "[3/12] Python syntax compile..."
python3 -m py_compile "$CLI"

echo "[4/12] Unit tests..."
python3 "${BASE_DIR}/first-officer/privacy/scan.py"
python3 -m pytest -q "${BASE_DIR}/tests"

echo "[5/12] Cursor handoff skill tests..."
python3 -m unittest discover -s "${BASE_DIR}/skills/cursor_handoff/tests" -p "test_*.py"

echo "[6/12] Dry-run create payload..."
CURSOR_API_KEY="dummy_test_key" python3 "$CLI" \
  --json create-agent \
  --prompt "Test prompt" \
  --repository "https://github.com/foo/bar" \
  --ref main \
  --branch-name "cursor/test" \
  --dry-run >/dev/null

CURSOR_API_KEY="dummy_test_key" python3 "$CLI" \
  --json create-agent \
  --intent code-review \
  --repository "https://github.com/foo/bar" \
  --ref main \
  --branch-name "cursor/intent-only" \
  --dry-run >/dev/null

CURSOR_API_KEY="dummy_test_key" python3 "$CLI" \
  --json followup \
  --id "bc-abc123" \
  --prompt "Continue the offline check." \
  --dry-run >/dev/null

echo "[7/12] Diagnostic command..."
CURSOR_API_KEY="dummy_test_key" python3 "$CLI" --json diagnose >/dev/null

echo "[8/12] Andrea security sanity (non-strict)..."
bash "${BASE_DIR}/scripts/andrea_security_sanity.sh"

echo "[9/12] Andrea reliability probes..."
bash "${BASE_DIR}/scripts/andrea_reliability_probes.sh" --offline

echo "[10/12] Readiness grade (informational; may be B/C on minimal env)..."
echo "Operator path bash scripts/andrea_doctor.sh --offline is asserted in tests/test_andrea_readiness_grade.py"
python3 "${BASE_DIR}/scripts/andrea_readiness_grade.py" --offline || true

echo "[11/12] Exhaustive offline feature check..."
RUN_LIVE_API=0 bash "${BASE_DIR}/scripts/exhaustive_feature_check.sh"

echo "[12/12] Optional live communication smoke (RUN_COMM_SMOKE=1)..."
if [[ "${RUN_COMM_SMOKE:-0}" == "1" ]]; then
  bash "${BASE_DIR}/scripts/andrea_communication_smoke.sh"
else
  echo "(Skip: set RUN_COMM_SMOKE=1 with ANDREA_SYNC_URL / TELEGRAM_BOT_TOKEN for live checks)"
fi

echo "All integration checks passed."
