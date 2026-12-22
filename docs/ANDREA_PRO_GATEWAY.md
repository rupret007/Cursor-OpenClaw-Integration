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

## Before switching

Use the release workflow in first-officer/release.py with a reviewed commit, the installed inventory digest as --from-release and a fresh private backup directory. The December 14 weather release starts with 74a18ac1. The narrow summary and receipt release starts with 452489ce. It already tracks direct replies but still needs the router adapter upgrade when staging the next full bundle. Keep its receipt hooks intact. Verify the entire digest against the approved inventory in stage.py. Keep the old immutable release and the matching config and systemd pin together. Validate the candidate before stopping the unit. For a Pro-only rollback, start from a known working Pro release. Never activate an old LiteLLM plan.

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

### Background subscription evidence

An OpenClaw status read can take more than 25 seconds including local
startup. The configured OpenClaw probe gets 45 seconds inside a 50-second
writer timeout. Explicit chat refreshes keep their previous deadlines.
A timeout never renews evidence. The two-minute reading check and
ten-minute evidence expiry still apply. Check the timer result and
reading age separately. A healthy gateway can have stale quota data.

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
