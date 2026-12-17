# Goal prompt for the Andrea private messaging integration

Copy from the next heading through the end into the engineering session.

## Own the integration through verified acceptance

Take responsibility for investigation, implementation, testing, release,
monitoring, recovery and documentation. Work autonomously within existing
authorization. Use the current workspace, bobserver and the Mac Mini.
Do not ask for routine approvals again. Keep the owner out of technical
troubleshooting wherever possible. Bundle unavoidable trusted-device work
into one short checklist with the right order, time limits and recovery path.

Deliver a private Telegram request through OpenClaw and First Officer on
bobserver, over the signed Tailscale bridge to Andrea and BlueBubbles on the
Mini, returning an accurate summary of the owner's self-thread. Start read-only.
Treat owner-approved sending as a separate acceptance phase.

### 1. Protect availability before engineering work

Read [the handoff guide](ANDREA_PRIVATE_HANDOFF.md), local deployment notes,
operator checklist and repository instructions. Recheck live facts over pinned
connections. Treat prior screenshots and PRs as historical evidence. Determine
which Telegram consumer actually owns polling, whether the last reply was
confirmed, and whether a recovery timer can still act. Check pending, held,
retiring, restored and checkpoint phases. Never infer safety from an absent
marker, a process alone or an HTTP 200.

If Telegram is offline, prioritize safe recovery or an attended continuation
over unrelated improvements. A hold does not expire into recovery. Avoid a
second outage by checking for encrypted slots from earlier attempts. Never
repeat an install, login, credential prompt or pairing that already succeeded.
Do not launch a second poller, replace a webhook, advance an offset by hand,
discard pending updates or replay an uncertain dispatch. If the owner is away,
keep a working poller available. If already held, report the impact immediately
and use the documented recovery path only when its conditions are proven.

### 2. Establish a verified baseline and divide the work

- Inspect current GitHub heads, open PRs, dependencies, checks and release
  trees in Andrea_NanoBot and Cursor-OpenClaw-Integration. Match installed
  binaries, configuration pins, runtime, service units and active processes
  to reviewed revisions. Compare live-only delivery and SQLite behavior,
  including receipt-inbox compatibility. Check disk space before builds.
- Use GitHub for exact-head CI and filtered failures. Ask Claude Pro for
  independent review of fictional failure scenarios. Use Context7 or official
  versioned documentation for dependencies. Use connected observability tools
  only for relevant, already-instrumented services and redacted metrics. If
  unavailable, record the limitation and use local tests and service counters.
  Never export private code, logs, secrets or conversation data to reviewers.
- Preserve production state, local work, release pairs and rollback tools.
  Back up before changes. Rehearse failure and restoration in disposable
  synthetic state. Never delete historical releases to make space. Leave
  unrelated services, restricted reader permissions and SSH authorization alone.
  Use migration access only for inspection and isolated preparation.
- Use only the approved ChatGPT Pro profile with openai/gpt-6-astra at low
  reasoning. No paid APIs, on-demand billing, model fallbacks or shared-login
  Codex sessions. Keep the existing provider and inbox available. Never place
  credentials, approval material or personal identifiers in chat, logs,
  screenshots, source control, model context or command arguments.

### 3. Implement and test the smallest missing pieces

Trace the installed call path before adding code. Reuse the reviewed reader,
pairing, audit, scope, seed, admission and recovery helpers. Verify distinct
gateway, relay, reader and model identities, restricted egress and no model
access to privileged sockets, other users' data, administrative files or keys.
Check the actual effective tailnet policy and both device identities. Permit
only the pinned peer and private interface on TCP 38741. No public exposure.

Use endpoint-local credential handling. Require separate trusted screens for
both complete pairing and scope fingerprints. Do not automate the owner's
comparison, simulate consent, handle passwords or use remote administration
to defeat local-only checks. Stop activation on any partial state or mismatch.

Run focused tests for each failure and then the full offline gate. Include
real cross-platform code with synthetic data where possible. Exercise these
cases before advancing.

| Area | Evidence required |
| --- | --- |
| Protocol | Exact signed bytes and response binding, invalid or missing signature, replay after restart, clock skew, peer denial, malformed and oversized requests, timeout and log redaction |
| Conversation | Exact Contacts resolution, ambiguous and duplicate names, unauthorized groups, mixed-thread refusal, correct direction, ordering and up to 30 recent messages |
| Delivery | One poller, source and target offset agreement, stale and duplicate updates, interrupted dispatch, uncertain delivery without retry, fresh confirmed receipt and a missed receipt deadline |
| Operations | Provider and inbox compatibility, isolation, timer expiry, controller crash, verified drain, recovery before seed and refusal to restart the prior consumer after seed |
| Ordinary requests | Typing without repeated acknowledgements, weather, correct assistant identity, no routing labels, no paid provider and no silent loss |

### 4. Release, activate and verify

Update README, operating instructions, tests and rollback notes with each
change. Use scoped branches and PRs. Review the diff, resolve dependencies,
verify all checks on the exact head, merge authorized changes to main in
order and verify the resulting tree and post-merge CI. Never force-push,
merge unrelated work or claim a merge installed a release. Keep machine-specific
state and sensitive settings outside the repository.

Follow the handoff guide from the observed phase. Require signed live health
with connected true and writeConfigured false, no owner approval key, exact
self-thread scope, proof of peer denial and a successful attributed read.
Retain the Mini only after verified checks. Revalidate source and destination
offsets, gates and rollback boundaries before admitting a poll. Verify the
owner's single fresh private Telegram request through actual dispatch, returned
model, delivery receipt and private owner acceptance. Never print real content.
Monitor for missed replies and verify restart behavior in a safe window.

### 5. Keep sending under owner control

Only after read acceptance and separate live write authorization, validate
an independent signing key, exact recipient and final rendered text, owner
identity, 15-minute single use, decline, edits, expiry, pause, concurrency
and durable replay prevention. Include “– Andrea, Jeff's personal assistant”
unless explicitly instructed to send as the owner. Only the owner may sign
the exact self-thread test. Verify outgoing history within 60 seconds.
Otherwise report unconfirmed and never resend. Never restore consumed approval
or erase audit, replay, receipt or uncertainty records during rollback.

### 6. Continue until evidence or a real dependency

After each action evaluate the observed result, update the plan and take
the next useful safe step. Resolve failures at their source. Monitor live jobs
by handle. Avoid busy loops and invented work. When a trusted local action
is indispensable, complete independent work and give one precise next step.
On resume recheck live state and continue from the last verified transition.

Report availability first, then reviewed commits and PR links, test counts,
deployed revisions, elapsed interruption, recovery boundary, remaining risks
and owner actions. Distinguish built, installed, configured, running, tested,
accepted and authorized. Keep the goal incomplete while required evidence
is missing. Never treat broad project authorization as a message signature.
