# Andrea private iMessage handoff · December 16, 2026

**December 17 follow-up.** The installed read-only transport check subsequently
reported fresh Telegram polling, the expected model and profile, and no stalled,
failed or unconfirmed work in its counters. This resolves the earlier polling
diagnostic gap. A new owner-observed reply and live private read remain unproven.
See the [Grok Bot developer handoff](GROK_BOT_ANDREA_HANDOFF.md).

**Leave the original Telegram gateway serving.** Recovery completed before
the first pilot checkpoint transfer. The private read pilot is offline.
Do not repeat Windows 2, reuse the old window ID, start pairing from the
restored state or clear encrypted slots. Recheck current state before acting
on this historical record.

## What happened

The Mini completed its offline installation and isolation checks. Windows
verified the installed helpers, release pins and private network policy.
During supervised maintenance the original gateway was stopped and masked.
The two Telegram credentials were provisioned locally, the sealed audit was
verified and the Linux peer configuration passed. The operator entered a hold,
which ended automatic restoration. Pairing did not finish. The hold record
was about 20 minutes old at one observation. Exact user-visible outage duration
was not measured.

Before recovery we checked the Mini listener and job were absent, the old
gateway was masked, the backup digest matched, no checkpoint transition or
admission was recorded, and the pilot services and gates were closed. The
source ingress was quiet and the durable delivery queue empty. The installed
[attended recovery tool](../first-officer/andrea_attended.py) restored the
original unit and recorded the restored phase. No manual offset was supplied.

## Evidence at handoff

| Surface | Observed | Still unproven |
| --- | --- | --- |
| Original gateway | Unit loaded and active, zero restarts at inspection, readiness HTTP 200, active Telegram connections with data exchange | Channel status was unavailable. A fresh successful poll, model attribution and a delivered reply need independent confirmation. |
| Linux pilot | Poller and supervisor inactive, no active recovery timer, both encrypted Telegram slots occupied, reader slot empty, no pending Linux reader key | Existing credential binding must be revalidated inside an isolated service before reuse. |
| Audit | Verified during the hold. After restoration the normal verifier refused to run, as expected from its [hold requirement](../first-officer/andrea_audit.py). | No current integrity claim. Do not initialize again or bypass the hold check. |
| Mac Mini | Existing Andrea provider and receipt inbox processes present. Pilot unloaded, no active socket on TCP 38741, no completed pairing or scope receipt observed. | Private pending key state was restricted. Check locally before any retry. Process presence alone does not certify provider delivery. |
| Private bridge | Installed offline. Synthetic signed request, replay, signature and scope tests previously passed. | No live authenticated read, negative network test, production summary, owner acceptance or send authorization. |

## Source and test history

The integration baseline was [9f66375](https://github.com/rupret007/Cursor-OpenClaw-Integration/commit/9f6637555e4c6a7a919427759094b05dfc623101).
The companion source baseline was [dcb5d4d](https://github.com/rupret007/Andrea_NanoBot/commit/dcb5d4de4b55596a081dd904b8f550308d515490).
These are Git revisions. Match active binaries and service pins independently.

- [#84](https://github.com/rupret007/Cursor-OpenClaw-Integration/pull/84)
  added signed read acceptance. Nine synthetic frames exercised Linux and
  Mini code with a fictional provider and disposable ledger.
- [#85](https://github.com/rupret007/Cursor-OpenClaw-Integration/pull/85)
  added supervised admission. The installed admission bundle came from
  `c60ebd2454dd4be2b21a2ff57a8e1bef238058bf`. Earlier testing covered 364
  focused cases plus isolated offset rejection, receipt watching, drain and
  independent timer revocation. Use the guarded admission bundle for seed
  preparation. Never use the historical standalone seed.
- [#86](https://github.com/rupret007/Cursor-OpenClaw-Integration/pull/86)
  documented handoff and recovery. Its [main CI](https://github.com/rupret007/Cursor-OpenClaw-Integration/actions/runs/49981800996)
  reported 1,695 passing tests. Fifteen local console checks and nine Node
  tests also passed. Counts may overlap. No offline test proves live delivery.

## Next work, in order

1. **Confirm availability without disrupting the owner.** Check the active
   unit, readiness, a recent successful poll, offset consistency, outstanding
   dispatch and a confirmed receipt from a normal owner turn. If the channel
   diagnostic still fails, diagnose its permissions and runtime with redacted
   output. Never call a separate Telegram poller to test the bot.
2. **Implement safe re-entry before another interruption.** The [fresh
   provisioner](../first-officer/andrea_provision_telegram.py) requires empty
   slots. The [window helper](../first-officer/andrea_window.py) and audit
   checks also enforce phase boundaries. Design a separate, tested path for
   restored records. Verify both encrypted credentials against the expected
   bot and source checkpoint inside the authorized service boundary. Preserve
   the original audit chain. Refuse partial, stale or mismatched state before
   shutdown. This path has not been implemented.
3. **Minimize the human window.** Prove isolation before moving any key step
   earlier. Rehearse loss of either console, timer expiry, partial pairing
   and a failed retention check with synthetic data. Require independent device
   comparisons. Keep operating normally while waiting for the owner.
4. **Validate reads.** Follow the [phase guide](ANDREA_PRIVATE_HANDOFF.md)
   only from a newly verified eligible state. Require a private peer allow
   and deny test, signed health with writes disabled, exact self-thread
   Contacts resolution and up to 30 ordered messages with sender attribution.
   Require replay and cross-thread denial. Keep content out of diagnostics.
5. **Prove the handoff.** Validate the old and new offsets before admission.
   Require a single poller, fresh receipt, unchanged service invocations,
   private owner review, monitoring and restart verification. Once seeding
   may have begun, keep the old consumer masked. Revoke and drain first,
   reconcile offsets and delivery uncertainty, and never blindly resend.
6. **Keep writes separate.** Only after read acceptance and explicit write
   authorization, test exact recipient and final text binding, independent
   single-use owner approval, expiry, pause, decline and concurrency. No
   live send without the owner's exact signature. Verify outgoing history
   within 60 seconds or record unconfirmed without retry.

Use the [full engineering goal](ANDREA_COMPLETION_GOAL.md) for continuation.
Preserve the working provider, inbox, immutable releases, audit, receipts,
nonce records and consumed approvals. Keep all private values on the devices.
