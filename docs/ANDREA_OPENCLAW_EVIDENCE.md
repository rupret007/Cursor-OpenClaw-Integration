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
