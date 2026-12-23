# Andrea project evidence in OpenClaw

This optional plugin gives OpenClaw a single read-only capability. It lets
the model interpret a question such as “How much actually landed while I
slept?” and choose a time window using the current conversation. No new
phrases were added to the Telegram classifier.

## Contract

`andrea_project_progress` takes one field, `period`. It accepts `overnight`,
`today` or `48h`. The model should clarify an ambiguous window. Each call
computes fresh bounds in the configured user time zone. Overnight uses the
previous date at 18:00 through today at 06:00, capped at the current instant.
Today starts at local midnight. The rolling window ends at lookup time.
The native tool does not save a conversation or reuse the direct route's
five-minute window. A rolling follow-up can therefore include newer results.

The existing fixed GitHub reader checks Integration main only, up to three
pages of 30 records. It returns a bounded report with up to five PR references,
coverage and deployment uncertainty. A later page may still exist. The model
receives no PR titles, descriptions, message history or authentication data
from this tool. It cannot change the repository, send, approve or deploy.
GitHub CLI access remains a host dependency. The plugin does not select a
provider or run a model. Keep the approved subscription, quota and no-fallback
policy enforced by the host.

## Verify without a gateway

Run on Linux using Node 24 and a trusted installed OpenClaw CLI entry.
Use a new private directory for each package. The verifier creates its own
temporary home, config and state. It retains the isolated output for review.

```sh
node --test tests/first_officer/project-brief.test.mjs tests/first_officer/replay-harness.test.mjs
node first-officer/andrea-evidence/verify-offline.mjs /absolute/path/to/openclaw.mjs
```

The verifier builds a standalone directory, validates SDK metadata and checks
that runtime inspection loads exactly the declared tool. It supplies no
Telegram account, agent credentials or GitHub data. To prepare a candidate
without installation, run `node first-officer/andrea-evidence/package-offline.mjs NEW_DIRECTORY`.
The source imports shared modules from the repository. Load only the resulting
self-contained directory in a compatible OpenClaw host. The host supplies its SDK. The package declares the tested OpenClaw peer version.
Run the offline verifier again before accepting any host upgrade. Do not install another host as a dependency.

## Rehearse a Telegram turn

An available plugin can still be invisible to the agent. In the pinned
conductor the default prompt hook returns an empty allowlist, the call hook
requires an approval plan and the quick answer can consume a question first.
The opt-in candidate lets OpenClaw interpret unfamiliar wording after the
subscription check. Existing direct handlers retain priority. This changes
all eligible simple questions, so compare latency and quota before rollout.

On bobserver use a reviewed code-only release supported by stage.py, an
empty private destination and the trusted OpenClaw 2026.11.5 installation.
Use Node 24 for both SDK tests. From the checkout, with BASE and SDK set
to the verified release directory and OpenClaw package root, run

```sh
set -eu
umask 077
scratch=$(mktemp -d)
mkdir "$scratch/home" "$scratch/tmp" "$scratch/stage"
release=$(python3 -IB first-officer/stage.py "$BASE" "$scratch/stage" --native-evidence)
for mode in withheld registered dispatch; do
  env -i PATH=/usr/bin:/bin HOME="$scratch/home" TMPDIR="$scratch/tmp" \
    timeout 80 "$(command -v node)" tests/first_officer/openclaw-native-turn.mjs \
    "$SDK" "$scratch/stage/first-officer-$release" "$mode"
done
```

Without the staging flag, the dispatch mode must fail the quick-answer assertion.
The flag changes only a staging copy. It does not install a plugin, modify
a running service or enable the release tool to activate this candidate.
An unexpected conductor layout must stop staging. Discard the candidate
from consideration and keep the verified release if any check fails.

Run each mode in a fresh process. Both loader checks use the staged
conductor and exec guard entry points from the installer.

- `withheld` omits the conductor's conversation access in the synthetic
  config. OpenClaw 2026.11.5 loads the plugin and keeps dispatch and call
  hooks but omits the prompt and pre-run hooks. The policy must reject
  deferral. Verify a positive policy control with the grant restored.
- `registered` grants conversation access to the conductor only in that
  fixture. Check the actual registry, private audience, pre-run gate,
  prompt allowlist and wrapped read against a duplicate and a different user.
- `dispatch` uses a synthetic conductor API for receipt, revocation and
  proposal cases and the host SDK for the audience and tool wrapper.
  It exercises quick chat with and without conversation access. The
  loader modes never invoke the real Telegram adapter or a completion.

Telegram is disabled. The test scripts
the model's selection and substitutes a synthetic GitHub result. It checks
exhaustion at dispatch and before inference, a repeated Telegram ID, owner
and non-owner, an empty effective grant, owner revocation, a blocked repeat,
partial results and approval decisions. Apply the embedded runner's final
allowlist filter. Raw tool construction alone can include a withheld tool.
An approval proposal is checked in memory only. No command is executed.
Version-specific internal imports belong only to this test. Revalidate them
on SDK upgrade. CLI discovery and [tools.effective](https://docs.openclaw.ai/gateway/protocol/operator-methods)
alone do not test a model turn.

### Candidate boundaries

- The pilot requires an exact one-tool policy, both evidence switches,
  the conductor's existing single Astra route with low reasoning, the
  single Pro profile and no fallback. It excludes standby and socket mode.
  The conductor must already have explicit
  `hooks.allowConversationAccess` and permit prompt hooks. Never grant
  access to live conversations to satisfy this test. Verify registration before
  rollout. Require the pre-run hook and both tool hooks to be registered.
  The runtime policy checks configuration. It cannot prove that a separate
  host policy or loading error has not suppressed an individual hook.
- On this build the [knowledge provider](https://docs.openclaw.ai/plugins/knowledge/memory-provider)
  supplied a current owner-private audience. A memory-core control did
  not. A missing audience withholds the tool. Never switch a live memory
  provider just to satisfy a test.
- Admission lasts at most 60 seconds. The hook checks the same run,
  session, owner, model policy and active audience before one read. It
  blocks conflicting proposals. A pending approval still requires an exact
  command and explicit gateway approval. A one-tool host policy may keep
  exec unavailable. Never broaden access to make a rehearsal pass.
- A deferred question stays pending until the private final queue has
  [sufficient delivery evidence](#verify-a-deferred-reply). Inspect the
  missed-reply alert after three minutes. Never resend automatically.
- Refresh the existing subscription evidence independently. The pilot
  rechecks it at offer, before the agent run and at the tool call. Rebuilding
  the prompt cannot extend an active grant. These checks do not establish
  the upstream provider's actual remaining allowance.
- For comparison use the same synthetic records and unseen questions
  for both assistants. Score tool availability, actual selection, correct
  window, citations, unsupported claims, refusal, delivery and latency
  separately. Preserve failures and unknowns. An unauthorized read,
  duplicate effect or paid route fails the pilot.

## Verify a deferred reply

The dispatch rehearsal uses the installed OpenClaw sent-event mapper to
simulate identical final answers, repeated receipts, an unrelated session
and reversed arrival order. These are local fixtures. They do not test
provider delivery, read receipts or how the model chose its tool.

1. Check that dispatch reserved the incoming message. A handoff or an
   outgoing payload alone leaves that reservation pending.
2. Check that the exact prompt was unique, the content matches the final
   queue and a successful receipt has a positive [Telegram message ID](https://core.telegram.org/bots/api#message)
   in the same private chat, account and session. Conflicting session, run
   or destination information must leave the question pending.
3. A matching run ID can disambiguate equal queued replies in either
   order. If the host omits that ID, an ambiguous answer stays unconfirmed,
   even after its neighbor leaves the queue. The [hook contract](https://docs.openclaw.ai/plugins/hooks/messages)
   makes correlation fields dependent on the delivery path. When both
   run and session ID are absent, a reused session key and a previously
   unseen delayed receipt for identical text can be indistinguishable
   from a new answer after the old queue entry expires. Verify history
   independently before relying on a confirmation across a session reset.
4. The pilot keeps up to 1,024 recent receipt IDs for a five-minute
   window per private registration. As IDs expire or capacity is reached,
   the highest retired ID becomes a lower bound. Older IDs can no longer
   acknowledge a question. This deliberately leaves some legitimate
   out-of-order observations unconfirmed. Direct-only queues retain
   their trace behavior for missing or numeric IDs. They cannot accept
   a deferred question. A failed deferred send can be traced once with
   matching run evidence. It cannot close the pending question or
   prevent a later success. No message bodies are added to the ledger.
   Pending ledger rows survive restarts. The in-memory queue and ID
   history do not. Never infer exactly-once delivery across restarts.
5. Treat an alert as a request to inspect delivery evidence. A late
   receipt, a transformed answer or a missing callback can all leave an
   unconfirmed row. Never infer that resending is safe. See [OpenClaw
   retry policy](https://docs.openclaw.ai/concepts/retry).

To roll back the source, revert the focused receipt change through CI.
Keep the pilot off and preserve the current ledger and delivery history.
There is no storage migration or background sender.

## Acceptance before live use

1. Keep the live plugin disabled until a separate rollout. Back up the existing
   host configuration and record the running revision and rollback target.
   Confirm the same version passes the offline check. Tested with OpenClaw 2026.11.5.
2. For an authorized pilot, review the plugin allowlist and the effective
   main agent tool policy. The plugin entry and its nested config.enabled
   must both be true. Grant only this optional tool. Keep all existing denials.
3. Check the actual private Telegram inventory. The host must supply an
   external owner turn, main agent, default account, matching private sender
   and route, an owner-private audience, active OpenAI Astra model, current
   audience and invocation assertions and a matching single owner in both
   the DM allowlist and approval configuration. Missing evidence denies the
   lookup. Never synthesize those fields to make a live session pass.
4. Trace whether the turn reaches the OpenClaw agent. Existing direct answers,
   private reader and simple chat can intercept turns before tool selection.
   Their authorization and approval invalidation remain intact. A successful
   CLI inspection alone cannot demonstrate channel availability or answer quality.
5. Compare unfamiliar wording, follow-ups, missing data, another sender and
   a mixed request against synthetic known outcomes. Record route, outcome,
   elapsed time and counts only. Confirm no sends, duplicate effects or
   unsupported claims of deployment. Keep writes separately approved.
6. On failure disable the plugin and remove its specific tool grant through
   the approved configuration rollback. Verify the inventory and legacy
   paths again. Revert the source change as a unit through CI if needed.

## Reading project times and diagnosing absent replies

The five displayed merges carry their local date, time and short zone from the verified merge timestamp. The full reporting window still identifies the configured zone. Repeated wall hours can have different offsets. A count can be a lower bound. Use a deployment and health receipt for the same revision and environment before claiming a change is live. Only the fixed Integration repository is read. Titles, bodies and other free text from a pull request remain excluded.

On the operator's existing transport health report, `unconfirmed_replies` and `failed_replies` still govern alerting. `reply_stages` is a breakdown of these already counted exchanges. Each unresolved exchange contributes to one category. Use the last timestamp with a fixed precedence for ties. Failed delivery takes priority until there is a matched success.

| Label | What is known | Follow-up |
| --- | --- | --- |
| inbound_only | No later stage was observed for this exchange. | Check eligibility, dispatch and queue state. Missing telemetry is possible. |
| route_selected | A route was selected. | Compare against call records before attributing provider usage. |
| model_activity | An output or call event was observed. | Check finalization and delivery records. |
| model_error | A model failure was recorded. | Review the redacted failure category and quota. Do not enable a fallback. |
| reply_prepared | A final answer was prepared. | Reconcile the receipt with Telegram. Do not resend on a timeout. |
| delivery_failed | A matched failure was recorded with no matched success. | Check transport evidence and the original idempotency record. |

An exchange without a matching receipt enters the unconfirmed count after 180 seconds. The reporting window is two hours. Aging out does not prove success. A receipt establishes transport acceptance only. If the trace is unreadable, rely on the existing failed health check. Check `reply_stage_status` with the breakdown. Invalid observations return `invalid_progress` and a 4,096-key overflow returns `capped`. Both withhold detail. Repeated starts for the same exchange at different timestamps report `ambiguous_inbound`, withhold detail and fail the transport consistency check. Identical repeated starts are safe. The original alert counts still apply. No identifiers or message content appear in the breakdown. Never infer human delivery from a model or payload event.

The selected route and provider event now share the router's provider value. Model call and output events retain the reported provider, even when different. Stage into a fresh, private directory and inspect both fields. An earlier pinned release must reject changed modules. Do not repin, replace the old target or activate as part of this test. Preserve the known-good pair for rollback.

## Overlapping progress requests

If a newer check finishes first, Andrea can point to that report instead of returning a late count or timeout. This applies within one running direct dispatcher when the owner, conversation, session identifiers, time zone, period, displayed window and focus match. The newer read must finish pagination for Integration and be at least as current as the delayed result. A partial page or a failed lookup cannot displace another answer. Completing an Integration lookup says nothing about other repositories, production deployment or Telegram delivery.

A follow-up such as “And Andrea?” reuses the original reporting window for less than five minutes and reads fresh evidence. A changed or missing previously supplied session key or ID prompts for a window. Malformed identifiers cannot establish shared context. Hosts that supply neither identifier retain owner and conversation scoping. A session reset with unchanged identifiers cannot be detected here. Independent native tool calls still require their own period.

To test offline, run `node --test tests/first_officer/replay-harness.test.mjs` on Node 24. Check for separate answers across conversations and for preserved uncertainty when a source fails. To roll back the source change, revert the release commit through review and rerun the replay and standby tests. Preserve the inbox, effect records and continuity ledger. No migration is required.

## Quota and permission recovery

The optional private evidence profile permits one project tool. Adding another tool to its allowlist invalidates that profile. When the pre-run hook is registered, an invalid opted-in profile blocks the eligible Telegram run before inference. Recheck the hook registration and the exact model, account and tool configuration in isolation. Restore the last reviewed configuration through the release process.

A failed quota check, audience exception or owner change consumes an outstanding grant. A later recovery cannot restore it. Start a fresh authorized turn and check that only one read succeeds. Keep any earlier send with an uncertain outcome on hold. No retry, weather permission or calendar permission is added by these changes.

Use the offline tests in `tests/first_officer/project-brief.test.mjs` and `tests/first_officer/test_andrea_health.py`. Source changes create new release bytes. Rebuild and verify a separate inventory before any activation decision. Previous release pins must continue to reject changes.

## Testing a deployment follow-up

The optional project tool still takes only `period`. With verifiedReleases omitted, the packaged plugin and direct route continue
to withhold live status. A model cannot supply a receipt. The synthetic
test adapter is installed only in a new temporary test package.

Run the earlier staging procedure, then use the same private directories.

```sh
env -i PATH=/usr/bin:/bin HOME="$scratch/home" TMPDIR="$scratch/tmp" \
  timeout 85 "$(command -v node)" tests/first_officer/openclaw-native-turn.mjs \
  "$SDK" "$scratch/stage/first-officer-$release" registered receipt
```

The registered test chooses the tool explicitly. The synthetic host reader
sees only an abort signal. It provides an active deployment, a separate
healthy runtime observation and a synchronous `isCurrent()` check. The two
observations must agree on the Integration repo, environment
`bobserver/andrea`, full merge SHA, bundle digest and unique activation
(32 lowercase hex characters). Both times are Unix milliseconds. The merge
and activation must fall inside the requested period, in that order. Health
must follow activation, may be outside that period and expires after 60 seconds.
Only a unique matching merge among the checked records is named. Coverage
remains partial. A deployment of an older merge, a rebuild with a different
SHA or other changes carried in the release may be omitted.

A host reader must bound its reads, honor cancellation and withhold the
result if the service, monitor, release or owner changes during verification.
A stale snapshot at lookup leaves live status unknown. A last-moment change
after formatting withholds the entire tool result. This cannot establish
that a release is still active after the tool returns. Recheck freshness
before any eventual channel delivery. Do not enable an adapter until real
host provenance and revocation, the model's choice of tool, and final answer
accuracy have been tested separately. Remove the isolated candidate from
consideration on any failure. No running service depends on it.

## bobserver release records

The optional native profile can read the December 23 rollout. The new
`verifiedReleases` boolean defaults to false in the andrea-evidence plugin.
It must be true in both the configured plugin and its active runtime. The
staged direct path also requires the existing native profile, Telegram owner
and model restrictions. It retains the five-minute, same-session project
window for “What went live?”. No new chat phrases or model arguments are
needed. Standby and the ordinary unmodified installation remain unchanged.

The reader joins these records on bobserver.

1. The root-owned service pin and SHA256SUMS digest identify the approved
   regular bundle. An isolated rebuild of source 407b5211 against base
   452489ce produced exactly 48dade52. The full digests and SHA are in
   `first-officer/segment1/host-release.mjs`.
2. The latest two verifier events must show the reviewed transition from
   8ca247ad to 48dade52 in distinct invocations. A restart with the same
   digest, another transition or missing history yields unknown. The
   activation time is the verifier timestamp, not polling readiness.
3. The current user service must be running under the matching invocation.
   The latest successful health unit and its own stdout record must agree
   on the same boot after activation. Require verified bundle, healthy
   private transport, expected profile and zero unconfirmed or failed
   replies. The monitor samples about every five minutes. Only a sample
   no older than 60 seconds can support a positive answer. Expect unknown
   between samples. Do not trigger a refresh on every message.
4. Recheck unit identities and pins after reads and again before formatting.
   A result expires after five seconds of host lookup. No model arguments
   select commands, repositories, log filters, environment or principals.
   This trusts the host and its existing service account, not a remote
   attestation. A compromise of that account is outside this evidence model.

Run `node tests/first_officer/host-release-check.mjs` as the service user on
bobserver for the December 23 fixture window. This operator check reads real
GitHub metadata and the user journal. It creates synthetic identities and
intercepts typing and replies locally. Keep those identities out of a live
session. Run once outside and once just inside a fresh monitor interval.
The replay depends on the current date and visible PR history. After the
window expires it cannot attest this particular example. Run the portable
tests in project-brief.test.mjs for repeatable synthetic results.

An opt-in setting in source does not install or enable a plugin. Before a
future rollout rebuild the candidate in isolation, independently validate
the actual source-to-inventory mapping and expected previous release, and
review any changes to the service or monitor contract. This reader cannot
identify a newly built regular bundle without a new reviewed mapping.
Do not embed a bundle's own digest in its input files. Prefer a separate
reviewed release catalog outside the bundle for future transitions.
Keep the switch off if any binding is unknown. To back out, remove the
optional setting via the normal approved configuration rollback, verify
the old unverified response and retain prior records. No scheduler,
database mutation, send or restart is part of this check.
