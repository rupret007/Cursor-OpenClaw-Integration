# Andrea on bobserver

For development priorities, standby acceptance tests and safe transfer
between assistants, use the [Grok Bot handoff](GROK_BOT_ANDREA_HANDOFF.md).
Jeff’s short version is the [operator card](ANDREA_OPERATOR_CARD.md). The
[standby matrix](ANDREA_STANDBY_CAPABILITY_MATRIX.md) lists what synthetic
tests cover. A private iMessage outage must not block a greeting, a Dallas
forecast, a diff review, or a pasted project brief. Model calls stay on
`openai/gpt-6-astra` via `openai:jeff-pro` at low reasoning. Quota expiry,
an exhausted subscription, and any paid or alternate provider suggestion are
rejected before another network call. Do not resend a reply when delivery is
uncertain.

After a pre-seed restore, use the [restored gateway handoff](ANDREA_RESTORED_GATEWAY.md) before preparing another maintenance window.

**During a private read handoff**, follow the [pilot recovery procedure](ANDREA_PRIVATE_HANDOFF.md)
before applying any normal gateway restart or rollback instructions below.
The old gateway may be intentionally masked to prevent duplicate Telegram polling.

The Telegram backup runs as rupret007's openclaw-gateway user unit. First Officer uses openai/gpt-6-astra with the openai:jeff-pro subscription profile and low reasoning. The owner hook discards all fallback suggestions. The installer restricts gateway policy and both plugin model lists. The independent local standby keeps its loopback Qwen route. Never run Codex with the shared login, enable API billing, or copy credentials.

## December 23 Telegram rollout

On December 23, 2026, the regular bobserver gateway switched from inventory `8ca247ad` to `48dade52` built from [Integration 407b5211](https://github.com/rupret007/Cursor-OpenClaw-Integration/commit/407b5211ecb035f6ddc7ce3150b4f45104e99770). The original user unit resumed isolated polling at 01:09:46 Central, 99 seconds after shutdown began. This measures the interval between log events. It does not measure delivery latency. The provider label now comes from the selected router. The account policy remains private, Pro-only, Astra at low reasoning with no fallback.

The build used the regular `452489ce` source inventory. The private operator tooling verified the exact prior and target inventories and the provider-label transform, preserving receipt handling, plugin entry points and bridge code. The installed gateway passed readiness, transport and rollback verification. The existing health timer now reports missing-reply stages. Its check during the restart failed and its post-switch check passed. The separate quota reader experienced intermittent rejected readings before and after the switch. Check freshness independently of gateway readiness. Never change the expiry or use a paid fallback to recover.

An installed-handler replay used a local reply destination and two real read-only repository queries. It found #136 and its merge hash, separated sessions, rejected four unauthorized contexts and required deployment evidence for live status. It made zero model calls. This is not proof of an owner round trip. For acceptance, ask about project progress since midnight, follow up about live status and send a greeting. Correlate each inbound with its own final receipt and independently check the model route for any model-backed reply. Never publish message content or identifiers. The optional native calendar, private iMessage pilot and experimental job transfer were not activated.

### Recovery for this switch

Use the private switch directory on bobserver from the operator record. The version of the generic installer on this source revision does not recognize the running overlay as a build base. Do not restage an installed overlay or swap only the service pin.

1. Check for work in flight and other release activity. Run `"$backup/rollback.sh" --check` to verify the current pair and prior release. Stop on drift. Keep the audit seal and all delivery and approval records.
2. For an approved gateway recovery use `"$backup/rollback.sh" --restore` under the service account. This takes the release lock, restores both the prior config and systemd pin, then checks transport. Verify the old inventory, stable invocation, healthy loop, fresh polling and queue counts independently.
3. For a monitor-only regression, wait for the health job to be idle. Run `"$backup/monitor/restore.sh" --check` and then `"$backup/monitor/restore.sh" --restore` before checking the original health job. This leaves the gateway and quota timer alone.
4. Never replay an uncertain message. Use the [stage diagnostics](ANDREA_OPENCLAW_EVIDENCE.md#reading-project-times-and-diagnosing-absent-replies) and reconcile existing receipts.

## Before switching

Use the release workflow in first-officer/release.py with a reviewed commit, the installed inventory digest as --from-release and a fresh private backup directory. The December 14 weather release starts with 74a18ac1. The narrow summary and receipt release starts with 452489ce. It already tracks direct replies but still needs the router adapter upgrade when staging the next full bundle. Keep its receipt hooks intact. Verify the entire digest against the approved inventory in stage.py. Keep the old immutable release and the matching config and systemd pin together. Validate the candidate before stopping the unit. For a Pro-only rollback, start from a known working Pro release. Never activate an old LiteLLM plan.

## Project questions on the existing private gateway

The project-only upgrade pairs the verified `fc260b8f` installation with
`8ca247ad`, the regular bundle built from Integration `7b82a289` and the
supported `452489ce` source. The full digests are in `first-officer/stage.py`.
The installed overlay is eligible only as a prior switch and rollback
target. Never apply a second set of receipt transforms to it. Keep both
original plugin entry points. This path leaves the separate
[native evidence pilot](ANDREA_OPENCLAW_EVIDENCE.md) off.

Use a private operator directory with the existing audit chain, the
pinned clean source for the build, the tested release tools for the switch,
and Node 24. Check the active invocation and the read-only transport
diagnostic first. Ensure a complete private backup and sufficient time for
rollback. Run `release.py --dry-run activate` with the reviewed digest,
private archive and fresh backup parent, and the actual prior digest as
`--from-release`. Verify the archive inventory and dry-run steps before
the attended activation. This exact transition checks unchanged bridge
code and a read of approved Integration metadata. It makes no private
message query. All other releases retain their original preflight.

The installer preserves an explicit reporting zone, uses America/Chicago
when absent and rejects invalid zones. Validate the owner preference
before use. A busy Telegram queue, missing consent, quota uncertainty
or failed health check blocks the switch. Verify the new invocation,
two plugin paths, new bundle digest, model, poll freshness and queue
counts. A failed transport check restores and rechecks the prior pair.
Keep the private switch directory. To reverse the switch from the same
release tooling and service account, run
`python3 -B first-officer/release.py rollback "$BACKUP_PARENT/switch"`
and verify `python3 -B first-officer/andrea_health.py --transport`.
Leave all delivery history and pending inputs intact. Never retry a
message to prove recovery.

An owner can ask “What changed since midnight?” followed by “What went
live?” The answer covers the Integration main branch. A partial count is
a lower bound. A merge cannot establish deployment. Verify an actual
owner turn separately. A successful local read and a fresh Telegram poll
cannot prove that a reply reached the owner.

## Health and recovery

As rupret007 on bobserver, check the user service and loopback readiness. The installer waits up to 120 seconds for two consecutive probes two seconds apart showing active service, ready core, no failing components and no reported event loop degradation. A failed switch restores the saved config and pin, reloads systemd, starts the old release and checks readiness again. A failed recovery needs operator attention. Activation and rollback require the same active systemd invocation before and after both probes. A restart or failed probe resets the streak. Results arriving at or after the 120-second deadline cannot pass. During warm-up the top-level readiness flag can turn true while eventLoop.degraded is still true. Wait for both complete samples before checking Telegram transport.

```sh
python3 -B first-officer/andrea_health.py --transport
systemctl --user is-active openclaw-gateway
curl -fsS --max-time 3 http://127.0.0.1:18789/readyz
journalctl --user -u openclaw-gateway --since '5 minutes ago' -o cat |
  grep -oE 'spooled updateId=[0-9]+|quick-answer completed model=openai/gpt-6-astra|model overridden to gpt-6-astra|isolated polling ingress started|keeping for retry'
```

The read-only diagnostic exits nonzero if evidence is missing, the current service invocation lacks the verified bundle, expected model or polling startup, policy drifts, or a Telegram queue has a failure or work older than three minutes. It also counts stale main-session inputs and restart references without a matching queued input in the current session. It emits no chat text, sender IDs or credentials. A resume warning records a skipped restore earlier in the current boot. It remains visible after recovery. Use the live counts to distinguish a leftover marker from the historical warning. Never replay a cancelled input or clear unrelated session data. Check recent deliveries before considering a restart. A healthy result alone cannot prove a reply reached Telegram.

### Five-minute monitor

On bobserver the per-user andrea-pro-health.timer runs the read-only check from ~/.local/share/andrea-pro-health. Inspect its last report with `journalctl --user -u andrea-pro-health.service -n 5 -o cat`. It never restarts the gateway. A failed check warrants investigation.

The latest polling event in the current service invocation wins. Failure, stall, stop or a different account require a new default-account start. The latest model and verified bundle must match configuration. A mid-probe restart or configuration edit invalidates the sample. This single-account monitor expects one private sender matching both the Telegram owner and the approval list. Verify that identity separately when provisioning. The optional `--transport` check on bobserver detects a silent polling stall even when no one has sent a message. It reads recorded channel state through the local CLI in a transient user unit with the existing gateway credential reference. The monitor never reads credentials, starts another poller, probes Telegram or displays raw responses. Omit this flag on hosts lacking that installation.

The timer uses the flag. A false `telegram_status_available` means the CLI failed or returned an unusable account list. A false `telegram_connected` means the expected default polling account is not ready. A false `telegram_fresh` means the last transport activity is missing, predates the account start, is in the future or exceeds three minutes. Check the clock, current service logs and next sample before restarting anything. At five-minute intervals, detection can take roughly eight minutes. A healthy poll still does not prove model access or message delivery.

### Detecting missing replies

With `--transport`, the timer reads the four local First Officer exchange logs and reports counts for the last two hours. A matched final Telegram send clears an exchange, including a late success. A generated answer, typing indicator, completed ingress or another exchange's success cannot clear it. No message content or identifiers appear in the report.

- `failed_replies` counts exchanges with an explicit send error and no success.
- `unconfirmed_replies` counts other admitted turns older than three minutes without a matching receipt. A missing receipt can also mean lost telemetry. Check again before taking action.
- A false `reply_trace_readable` indicates bad trace data or permissions. Missing rotations are normal. An empty or absent trace supplies no per-turn evidence.
- A false `telegram_reply_activity` flags invalid inbound timing or a current-account inbound older than three minutes with no subsequent outbound activity. This covers the latest untraced shortcut such as weather. Intentional silence can trigger it and later traffic can mask a missed shortcut. It resets on account restart. Never use it as proof of delivery.

Releases built with direct receipts register handled owner text finals (including greetings and Dallas forecasts) in the existing send queue. They record a random exchange and timing without the prompt or answer. Pass-through and intentionally textless results create no shortcut record. Correlation starts when the handler returns a final. The queue matches exact text in memory for five minutes, in registration order for identical replies. A restart, formatting change or an expired match can lose evidence. Duplicate identical replies cannot be distinguished if Telegram reports them out of order. Keep the account activity check for these gaps and older releases.

The opt-in native pilot applies [additional checks to deferred questions](ANDREA_OPENCLAW_EVIDENCE.md#verify-a-deferred-reply).
For those questions, verify the continuity ledger independently. A direct
shortcut trace cannot establish that a different agent turn was answered.

Inspect the next sample and current gateway errors locally. Confirm the owner still needs an answer before responding. Never replay a queued message automatically. The monitor neither sends messages nor changes gateway state. To roll back the monitor, restore the backed-up script and run `systemctl --user start andrea-pro-health.service`.

To update the monitor, test the three Python files (andrea_health.py, install.py and stage.py) in a private directory against the live read-only checks. Back up the installed files first. Replace only changed files atomically, run `systemctl --user start andrea-pro-health.service` and verify the journal result. If it fails, restore the saved files and repeat the check. Leave the gateway running.

Ask Jeff to send Hi to @andrea_nanobot. Match the update timestamp with the completion log and one final reply. Typing is expected. If delivery is unclear, inspect only status, attempts and completion time in channel_ingress_events. Leave completed markers intact. Check delivery_queue_entries before taking any recovery action. Never replay the whole queue.

Ask for the weather in Dallas tomorrow. This read-only handler uses the fixed downtown Dallas National Weather Service grid FWD/89,104 and Central dates. It sends no chat content, rejects redirects and refuses data aged 24 hours or more. A small built-in table of other US cities (Austin, Houston, and the rest of `first-officer/segment1/weather.mjs`) resolves through `api.weather.gov` `/points` then `/gridpoints`; a non-US or unlisted place gets an explicit unavailable reply instead. A source outage should produce an explicit unavailable response.

For a manual rollback of an installer-managed release, supply the exact private preparation directory. The installer checks both live files against that plan before replacing either.

```sh
python3 first-officer/install.py rollback "$BACKUP"
```

The December 14 emergency copies predate installer plans. Use the root-owned switch.sh rollback supplied with that specific copy instead. Recheck readiness and Telegram after any restore. Never restore the pre-Pro provider configuration to resolve a weather outage.

## Offline checks

```sh
node --test tests/first_officer/segment1.test.mjs
python3 -m pytest -q tests/first_officer/test_install.py tests/first_officer/test_release.py
```
