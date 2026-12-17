# Recover or continue the private read pilot

Use this guide with the installed, verified Windows and Mini operator consoles.
The menu numbers describe those consoles. If the menus differ, check their source
against the installed release before proceeding. This page contains no live state.

## Decide what can run

First inspect both actual service managers, the legacy gateway mask and readiness,
the Mini pilot and its listener, provider and receipt inbox, and the Linux recovery
timer. Inspect only phase names under the [window helper](../first-officer/andrea_window.py)
state directory. Check for offset state, open polling gates, active dispatch and
unfinished receipts separately. Do not display file contents, process arguments,
identifiers or message logs. Conflicting evidence takes priority over menu guidance.

| Observed state | Next safe action |
| --- | --- |
| Restored window, old gateway serving, existing credentials or audit | [Follow the recovery handoff](ANDREA_RESTORED_GATEWAY.md). Preserve state. Skip fresh setup and all held-window actions. |
| Old consumer healthy, pilot closed, no prior setup | Keep serving. Run offline verification first. Plan an attended interruption only with recovery access ready. |
| Pending window | Check the independent recovery timer. Do not pair, seed or start another window. If interrupted, verify restoration and fresh polling. A missing timer with pending state requires investigation. |
| Hold with no checkpoint transition, both pollers stopped | Telegram is offline. The timer cannot restore this phase. Continue pairing now if both screens are attended, or use guarded recovery below. Do not wait for CI to restore service. |
| Pairing partly staged or fingerprints differ | Leave activation off. Preserve both pending objects and receipts. Reconcile the two endpoints before any retry. |
| Seeding, seeded, admitting, admitted, any possible polling or conflicting evidence | Keep the old consumer masked. If polling is unsafe, revoke and verify drain with Windows 7. Reconcile offsets, outstanding dispatch and receipts before changing consumers. Never reconstruct a hold. |
| Admitted with fresh receipt and healthy services | Ask the owner to verify the result privately. Confirm continued polling, monitoring and restart behavior before declaring acceptance. |

### Recover while held

Verify that the first checkpoint transition never began, no pilot poll or
outstanding dispatch is possible, and the previous configuration is intact.
If loaded, stop only the Mini pilot with Mini 7. Verify the listener is gone.
Keep the provider and receipt inbox running. Use Windows 8 with the original
window ID locally and follow the [guarded restore](../first-officer/andrea_attended.py).
Verify old gateway readiness, fresh polling, stable offset progression and
absence of a second consumer. Preserve encrypted slots, retired keys, audit
and receipt records. If recovery fails or slots remain occupied, investigate
before another attempt. Never manually unmask, delete slots or reset offsets.

## Continue with both screens available

1. **Only for a fresh window.** Verify Mini 1 installation and Windows 1 preflight.
   Confirm outstanding replies on the phone, a quiet Telegram interval of at least
   two minutes, empty delivery queue, isolation and independent recovery access.
   Windows 2 interrupts Telegram after FENCE. The recovery timer starts before
   shutdown and runs for four minutes. The existing production bot credential
   goes only into the [hidden 90-second prompt](../first-officer/andrea_provision_telegram.py).
   Keep the window ID locally. A successful hold ends automatic restoration.
2. **From a verified hold.** Confirm audit integrity, peer pins and no partial
   pair. Start Mini 2, then Windows 3 within 75 seconds. Compare every group
   independently on both screens before entering MATCH on each. Check Mini 3
   against the completed Linux receipt. A temporary connection test can consume
   the one-shot listener, so do not probe it while pairing.
3. **Bind the self-thread.** Windows 4 takes the exact self handle. Pause at
   the Contacts prompt, complete Mini 4, then finish Windows 4. Compare Mini 5
   and Windows 9 for matching scope and check both pairing receipts. Keep all
   values local. Never substitute a different conversation for an empty result.
4. **Verify live reads.** Mini 6 starts a supervised read-only window after
   comparison. During its separate four-minute window run Windows 5. Require
   positive Linux connectivity before and after denial from a distinct peer.
   Compare both proofs and enter the verified numeric owner ID at the hidden
   prompts. Require [authenticated acceptance](../first-officer/andrea_read_accept.py).
   Wait at SEED. Only after success enter KEEP on the Mini and verify retention.
   If verification fails, unload the pilot and assess guarded recovery.
5. **Transfer ownership once.** Verify recovery access and an available owner
   before SEED. This [checkpoint transition](../first-officer/andrea_seed.py)
   ends the pre-poll recovery path. It cannot prove that production dispatch works.
   Windows 6 repeats peer checks. The [admission helper](../first-officer/andrea_admit.py)
   verifies the source binding and destination offset before polling. Never
   supply a manual offset, run a standalone seed or drop pending updates.
6. **Prove delivery.** Use POLL with the owner present. Wait for the explicit
   receipt prompt before one private Telegram request for a self-thread summary.
   Do not send a second request while watching. Require fresh polling, unchanged
   service invocations, one confirmed reply and private owner review. Failure
   invokes revocation. The independent seven-minute timer also closes gates if
   the controller disappears. Neither path starts the old gateway. Verify drain
   and reconcile uncertainty without resending.

Record phase, elapsed outage, release revisions, pass/fail evidence and the
next safe action. Keep content, fingerprints, credentials and IDs out of reports.
This procedure grants no permission to send an iMessage.
