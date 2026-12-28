# Andrea parity roadmap

Andrea is the standby front end when Grok Bot is unavailable. The target is
the same features, judgment, and operating rules as Grok Bot, reached by
turning on code that already ships with OpenClaw before writing new code.

This is the December 17, 2026 plan. It sits next to the
[standby capability matrix](ANDREA_STANDBY_CAPABILITY_MATRIX.md), which says
what the synthetic suite already proves, and the
[operator card](ANDREA_OPERATOR_CARD.md), which is the short list of prompts
and recovery steps. Those two files describe the standby that exists. This
file describes how that standby grows toward Grok Bot.

The host baseline for this plan is OpenClaw 2026.11.5. That release bundles
77 plugins. Ten are enabled. No MCP server is configured. Most of the
remaining parity is an enablement problem. The only new service in this
plan is the quota-evidence check below, because nothing bundled proves that
a model call is still inside the included subscription.

This repository change does not restart or reconfigure the live bobserver
gateway. Phase 0 through Phase 5 are source, tests, and the contract the
next gateway start will use. Do not restart bobserver to pick up any phase.
Live bobserver stays untouched until an operator copies an overlay in a
later change window.

## Order of work

Enable a plugin only after the phase that constrains it. A browser, a
sub-agent, or a cron job that can spend money or send a message waits until
the policy plugin and the quota check are both in front of it.

| Phase | What lands | Bundled first | Custom code |
| --- | --- | --- | --- |
| 0. Foundations | Live duplicate suppression, a durable continuity ledger, missed-reply checks, and the quota-evidence gate | None. This phase hardens the standby that is already registered. | The quota-evidence reader in `first-officer/segment1/continuity.mjs` |
| 1. MCP | Read-only tools Grok Bot already uses, through the gateway rather than a second agent stack | `mcp-relay`, `mcp-events`, and `@modelcontextprotocol/servers` | None until a bundled server cannot express the tool |
| 2. Memory | Owner-scoped facts that survive a gateway restart, still invisible to Grok’s private memory | `active-memory`, `memory-wiki` | None. Do not build a second memory store |
| 3. Policy and action | Draft, approve, and send stay separate. Sub-agents and cron may run only inside that policy | `policy`, the `Andrea_NanoBot` draft/approve/send bridge, built-in sub-agents, automations/cron | None for the bridge. The quota gate stays in front of model work |
| 4. Browser and documents | Read a page, a screen, or a file without inventing a fetcher | `browser`, `cua-computer`, `document-extract`, `web-readability` | None |
| 5. Voice | Spoken standby after the text path is already at parity | `talk-voice` | None in this phase |

## Phase 0 — foundations

These four items are in this revision. They are covered by
`tests/first_officer/continuity.test.mjs` and
`tests/first_officer/segment1.test.mjs`.

1. Live duplicate suppression keys on `messageId`, which is what OpenClaw
   2026.11.5 puts on `before_dispatch`. A caller that only has `updateId`
   still dedupes on that id. A second delivery of the same id does not run
   the tool again and does not return a second reply.
2. The continuity ledger is a private JSON file. Registration reloads it.
   Rows still in `dispatch` or `result` after the 180 second grace period
   produce one “Not resent” warning. Acceptance means this process produced
   a final reply or confirmed a project delivery. A crash before that leaves
   the row pending. The file is replaced by a same-directory rename. A
   symlink, a loose permission bit, or a file that does not parse is left
   on disk and is not overwritten.
3. Bobserver model calls read quota evidence before any provider request.
   Missing or expired evidence may refresh once from the safe OpenClaw usage
   probe when that probe is configured, then the file is re-read. Missing,
   unreadable, stale, exhausted, or paid-fallback evidence still returns a
   refusal and does not call the model. The owner sees a plain pause
   sentence, not the internal gate string. Local deterministic replies
   (a greeting, the time, Dallas weather, a draft, a diff review) do not
   read it. A non-bobserver local Qwen route does not use this subscription
   reading.
4. Segment 1 tests pass an isolated directory into the Andrea SSH reader.
   Under `node --test`, the default SSH directory is also a temp path, not
   the runner’s `~/.ssh`.

The ledger path is `~/.local/state/openclaw-firstofficer/continuity-ledger.json`.
The evidence path is `~/.local/state/openclaw-firstofficer/quota-evidence.json`.
Override them with `FO_CONTINUITY_LEDGER` and `FO_QUOTA_EVIDENCE`.
`FO_CONTINUITY_LEDGER=memory` keeps the ledger in the process. Tests set
`NODE_TEST_CONTEXT` and do not touch those home paths unless a test passes
its own file.

## Phase 1 — read-only MCP

This revision adds the profile and the preflight. It enables nothing on the
live gateway, and it does not restart bobserver.

The profile is `first-officer/mcp/phase1-readonly.profile.json`. It turns on
the bundled `mcp-relay` and `mcp-events` plugins and one stdio server from
`@modelcontextprotocol/servers`: `mcp-server-time`, with
`--local-timezone=America/Chicago`. OpenClaw launches that server as `uvx`
with those arguments. The relay URL is exactly `https://mcp.openclaw.ai`,
with no user, path, query, or fragment. `mcp-events` is enabled with
conversation access, prompt modification, and model-request hooks off, and
with no callback origin. It cannot receive chat text, contact names, or
message bodies.

The include list is `convert_time`, `get_current_time`, and `get_time_ago`.
That is the whole catalog of the reference time server, and each tool only
reads a clock. `toolFilter.exclude` and `tools.deny` name the standby denials
(`send`, `deploy`, `merge`, `imessage-send`, `grok`, `paid-fallback`,
`resend`) and the write, filesystem, browser, and messaging tools. A name
that is not on the include list is denied. A deny pattern wins when a name
matches both. Filesystem, git, fetch, memory, browser, and the archived
GitHub server are not configured. Repository status stays on the existing
read-only evidence reader.

`callModelBehindQuota` in `first-officer/mcp_phase1.mjs` reads the Phase 0
quota evidence before `approveModelRequest` and before the provider
function. Missing, unreadable, stale, exhausted, or paid-fallback evidence
throws `route-rejected` and does not call the model. A provider error that
names another model is rejected before a retry. The preflight does not start
`uvx`, `openclaw`, or the gateway.

Verify from this checkout:

```sh
python3 -B first-officer/mcp_phase1.py check
python3 -m pytest -q tests/first_officer/test_mcp_phase1.py
node --test tests/first_officer/mcp-phase1.test.mjs
```

`check` reads the committed profile and writes nothing. That read is allowed
when the checkout itself sits under the home directory, which is how a GitHub
runner and a `/home` machine lay the tree out. A `--profile` path outside
this repository that sits under a home directory, or any path under `~/.ssh`,
`~/.openclaw`, or `~/.local`, is refused. `overlay --root <absolute-dir>`
writes `phase1-mcp-overlay.json` only inside that directory. The directory
must already exist, must not be a symlink, and must not sit under a home
directory, `~/.ssh`, `~/.openclaw`, `~/.local`, or this repository. The
overlay contains `plugins`, `mcp`, and `tools` only.

Roll this repository change back with `git revert` of the Phase 1 commit.
If an operator has already copied the overlay into a gateway config by hand,
remove `plugins.entries.mcp-relay`, `plugins.entries.mcp-events`,
`mcp.servers.time`, and the Phase 1 names in `tools.deny`, then reload that
gateway in its own change window. That cleanup is not part of reverting this
commit, and it does not restart bobserver by itself.

## Phase 2 — owner memory

This revision adds the profile and the preflight. It enables nothing on the
live gateway, and it does not restart bobserver.

The profile is `first-officer/memory/phase2-memory.profile.json`. It turns on
the bundled `active-memory` and `memory-wiki` plugins and no others. Active
memory is limited to the `andrea` agent and direct chats. Recall uses
`openai/gpt-6-astra`. The current OpenClaw schema pins `config.model` and
leaves `modelFallback` unset. `modelFallbackPolicy` is deprecated and is
not written; rollout strips it from a live config so the gateway does not
log that notice. Mode stays `escalate`, thinking stays off, logging
stays off, and transcripts are not persisted. The recall tools are
`memory_search` and `memory_get`.

`memory-wiki` stays in `isolated` mode with `vault.scope` `agent`. The vault
path is `~/.local/state/openclaw-firstofficer/memory-wiki`. OpenClaw appends
the agent id under that directory. The path is outside `~/.openclaw`, outside
the default wiki, and outside `MEMORY.md`. Bridge import, dream reports,
daily notes, and the memory root index stay off. `unsafeLocal` cannot read
private memory-core paths, and its path list is empty. URL ingest is off.
Search uses the local wiki corpus only. The Obsidian CLI stays off, which is
required for an agent-scoped vault. Compiled digest text is not added to the
prompt. Dashboard generation stays off.

A read is allowed only for `memory_get`, `memory_search`, `wiki_get`,
`wiki_lint`, `wiki_search`, and `wiki_status`. The caller and the record must
share the private Telegram scope, the `andrea` agent, the owner, and the
account. A different account is refused, and that refusal does not open
Grok’s memory. `tools.deny` keeps the Phase 1 denials and adds `wiki_apply`.
Send, deploy, merge, paid fallback, and a wiki edit stay denied. The
pre-reply recall hook stays on for `active-memory` only: both
`allowConversationAccess` and `allowPromptInjection` are true there so
`before_prompt_build` can prepend a recall. `memory-wiki` keeps both flags
false, and `allowModelRequest` stays unset. `recallBehindQuota` in
`first-officer/memory_phase2.mjs` reads the Phase
0 quota evidence before a recall model call. Missing, unreadable, stale,
exhausted, or paid-fallback evidence throws `route-rejected` and does not
call the model.

This profile does not add a database, a LanceDB path, or a second memory
store. The bundled plugins keep the vault. The preflight does not start
`openclaw` or the gateway, and it does not create the vault.
`scripts/seed_memory_wiki.sh` is the separate initializer. It defaults to
`--dry-run`. `--apply` creates the configured vault when it is missing and
seeds `memory.md` and `user.md` from Andrea’s `MEMORY.md` and `USER.md`
under the live agent directory. That id is read from `openclaw.json` when
the file is present, and it is `main` otherwise. A note that already exists
is left unchanged. The command does not write `~/.openclaw` or
`~/.codex-jeff`. Under
`NODE_TEST_CONTEXT`, every vault path resolves inside an isolated temp
directory, including when `FO_MEMORY_VAULT` names a home path. A symlink, a
mode other than `0700` for a directory or `0600` for a file, or a path under
`~/.ssh`, `~/.openclaw`, or `~/.local` is refused before a read.

Verify from this checkout:

```sh
python3 -B first-officer/memory_phase2.py check
python3 -m pytest -q tests/first_officer/test_memory_phase2.py
node --test tests/first_officer/memory-phase2.test.mjs
```

For the lightweight offline replay alone, run
`node --test --test-name-pattern='offline replay' tests/first_officer/memory-phase2.test.mjs`.
The test connects the dispatcher to the wiki seeder for a synthetic “remember”
request. It deletes the source before asking about the topic, then repeats the
question on a second account and again after removing the temporary vault.
It exercises the Phase 2 owner and quota checks with a local `wiki_get`
fixture that reads the seeded note.

For a separate [SDK replay](../tests/first_officer/memory-recall-sdk.mjs),
use Node 24 and an installed OpenClaw 2026.11.5 package. Set
`OPENCLAW_PACKAGE_ROOT` to its absolute directory. On bobserver run

```sh
~/work/setup/tools/heavy-slot andrea-nano -- node tests/first_officer/memory-recall-sdk.mjs "$OPENCLAW_PACKAGE_ROOT"
```

Turn one parses a synthetic “remember” request and models an approved save by
calling the bundled wiki’s local import handler in process. It deletes the
input file. Turn two starts with an empty history and asks “What did I say
earlier about my rehearsal marker?” The bundled `active-memory` hook builds
the recall prompt. A deterministic model fixture selects `memory_search`
and `memory_get` on the wiki corpus and answers from the hook’s injected
context. The answer must match the random marker from turn one.

The replay supplies the saved owner scope to `recallBehindQuota`. Changing
only the account must be refused before lookup. After vault removal,
`inspectVault` must report the missing path before the hook can reuse the
answer or the SDK can recreate the wiki. All SDK state is temporary.
This checks the plugins offline. Live save approval, automatic tool selection
by a model and gateway wiring remain unverified.

`check` reads the committed profile and writes nothing. That read is allowed
when the checkout itself sits under the home directory. A `--profile` path
outside this repository that sits under a home directory, or any path under
`~/.ssh`, `~/.openclaw`, or `~/.local`, is refused. `overlay --root
<absolute-dir>` writes `phase2-memory-overlay.json` only inside that
directory. The directory must already exist, must not be a symlink, and must
not sit under a home directory, `~/.ssh`, `~/.openclaw`, `~/.local`, or this
repository. The overlay contains `plugins` and `tools` only.

Roll this repository change back with `git revert` of the Phase 2 commit.
If an operator has already copied the overlay into a gateway config by hand,
remove `plugins.entries.active-memory`, `plugins.entries.memory-wiki`, and
the Phase 2 name `wiki_apply` in `tools.deny`, then reload that gateway in
its own change window. That cleanup is not part of reverting this commit,
and it does not restart bobserver by itself.

## Phase 3 — policy and action

This revision adds the profile and the preflight. It enables nothing on the
live gateway, and it does not restart bobserver.

The profile is `first-officer/policy/phase3-policy.profile.json`. It turns on
the bundled `policy` plugin and no others. Plugin config uses the
2026.11.5 schema: `enabled`, `workspaceRepairs`, and `path`. Repairs stay
off, so doctor cannot rewrite workspace settings from this profile. The
policy artifact path is `~/.local/state/openclaw-firstofficer/phase3-policy.jsonc`.
The preflight does not create that file. The bundled profile keeps
catalog-only `litellm` and a loopback/tailnet bind allowlist for this
repository's own `findings_for()` checks. Rollout writes an OpenClaw-native
`phase3-policy.jsonc`: custom keys `approvedCatalogProviders` and
`allowBinds` are omitted because OpenClaw 2026.11.5 rejects them as
`policy/policy-jsonc-invalid`. The rendered file allows the `gateway` exec
host and places `litellm` on `models.providers.allow`, because OpenClaw has
no catalog-only provider field. A `litellm/...` primary or fallback model
still fails this repository's own check. `allowNonLoopbackBind` stays
false: OpenClaw classifies `tailnet` as non-loopback and has no bind
allowlist, so a live tailnet bind can still be an OpenClaw finding, while
`lan` stays closed here and in the rendered file. The coding
and minimal tool profiles, allowlist command approvals that are not `full`,
the Phase 4 browser under a denied private network, a loopback or `tailnet`
bind, a `gateway` or `sandbox` exec host, a MiniMax catalog provider, and a
catalog-only `litellm` provider are intentional and are not drift for
`findings_for()`. `lan`, `0.0.0.0`, and any other unlisted bind stay drift.
Send, write, paid fallback, elevated exec, `full` approvals, secret `exec`
sources, remote gateway control, and `system.run` stay denied. Exec ask
`on-miss` and an unmanaged default secrets provider stay findings. The
plugin reports configuration drift. It does not send, approve, or spend.

Draft, approve, and send stay on the existing `Andrea_NanoBot` bridge in
`first-officer/text_approvals.py` and `first-officer/text_bridge.py`. The
stages are `draft`, then `approve`, then `send`, in that order. A draft is
not an approval. An approval is an explicit owner action for one exact text
and one exact recipient. A send still needs a fresh approval: the bridge’s
own 900 second draft life and 60 second approval window. This module does
not carry the bridge key, does not open the bridge, and does not dispatch.
`autoSend`, a bypass, a spend, and a paid fallback stay off. A draft does
not call a model.

Built-in sub-agents and automations may run only inside that policy guard
and behind the Phase 0 quota evidence. Sub-agents stay at one concurrent
run. Their tool deny list still includes send, cron, sessions_spawn, and
paid fallback. Automations use `openai/gpt-6-astra`, an empty fallback
list, delivery `none`, and no stored job. A candidate run with its own
fallback, a chat delivery, or a send tool is refused before the provider
function. `actBehindQuota` in `first-officer/policy_phase3.mjs` reads the
Phase 0 quota evidence before a sub-agent or automation model call.
Missing, unreadable, stale, exhausted, or paid-fallback evidence throws
`route-rejected` and does not call the model.

The preflight does not start `openclaw` or the gateway. Under
`NODE_TEST_CONTEXT`, every policy path resolves inside an isolated temp
directory, including when `FO_POLICY_STATE` names a home path. A symlink,
a mode other than `0700` for a directory or `0600` for a file, or a path
under `~/.ssh`, `~/.openclaw`, or `~/.local` is refused before a read.

Verify from this checkout:

```sh
python3 -B first-officer/policy_phase3.py check
python3 -m pytest -q tests/first_officer/test_policy_phase3.py
node --test tests/first_officer/policy-phase3.test.mjs
```

`check` reads the committed profile and writes nothing. That read is allowed
when the checkout itself sits under the home directory. A `--profile` path
outside this repository that sits under a home directory, or any path under
`~/.ssh`, `~/.openclaw`, or `~/.local`, is refused. `overlay --root
<absolute-dir>` writes `phase3-policy-overlay.json` only inside that
directory. The directory must already exist, must not be a symlink, and must
not sit under a home directory, `~/.ssh`, `~/.openclaw`, `~/.local`, or this
repository. The overlay contains `plugins`, `tools`, `agents`, and
`cron.sessionRetention` only.

Roll this repository change back with `git revert` of the Phase 3 commit.
If an operator has already copied the overlay into a gateway config by hand,
remove `plugins.entries.policy`, the Phase 3 names in `tools.deny` and
`tools.subagents`, `agents.defaults.subagents`, and `cron.sessionRetention`,
then reload that gateway in its own change window. That cleanup is not part
of reverting this commit, and it does not restart bobserver by itself.

## Phase 4 — browser and documents

This revision adds the profile and the preflight. It enables nothing on the
live gateway, and it does not restart bobserver.

The profile is `first-officer/browser/phase4-browser-docs.profile.json`. It
turns on the bundled `web-readability`, `document-extract`, `browser`, and
`cua-computer` plugins and no others. Each plugin config is the empty object
from that plugin’s 2026.11.5 schema. `cua-computer` does not set
`driverPath`, so the bundled driver stays in place. There is no custom
fetcher, browser driver, or document parser in this change.

`web-readability` stays on the bundled web fetch extractor:
`tools.web.fetch.readability` is true, `maxRedirects` is 0, and web search
stays off. The managed browser profile is `openclaw` on CDP port 18800.
`evaluateEnabled` is false, so page scripts stay off. `ssrfPolicy` keeps
`dangerouslyAllowPrivateNetwork` false, with no
hostname exceptions. The profile does not attach an existing browser
session, a user data directory, a remote CDP URL, or a custom executable.
Extension relay legacy auth stays off.

`document-extract` reads PDF files only. It does not follow symlinks. A
document directory must be mode `0700` and a document file mode `0600`, one
link, and at most 8 MiB. Reads of `~/.ssh`, `~/.openclaw`, and `~/.local`
are refused before a stat. The preflight does not parse the PDF.

Browser and computer use may observe and may act inside the Phase 3 policy
guard. A snapshot, a public `https` navigation, and an ordinary click are
allowed only after that guard and the Phase 0 quota evidence. `evaluate`,
cookies, downloads, uploads, recording, and a custom driver path stay
denied. Form submission (`fill`, `type`, dialog accept, and a computer
`type` or `set_value`) needs a fresh owner approval for the exact URL and
the exact fields, using the same 900 second life and 60 second window as
the Andrea_NanoBot bridge. The preflight does not submit the form.
Credential field names, payment, send, and paid fallback stay denied even
when an approval is present.

`readBehindQuota` in `first-officer/browser_phase4.mjs` reads the Phase 0
quota evidence before a page, document, browser, or computer model call.
Missing, unreadable, stale, exhausted, or paid-fallback evidence throws
`route-rejected` and does not call the model. The preflight does not
resolve DNS and does not open a socket. Private, loopback, link-local, and
literal addresses are refused here. The bundled browser’s own SSRF policy
remains the network check after an operator copies the overlay.

The preflight does not start `openclaw` or the gateway. Under
`NODE_TEST_CONTEXT`, every browser and document path resolves inside an
isolated temp directory, including when `FO_PHASE4_STATE` names a home
path. `check` writes nothing.

Verify from this checkout:

```sh
python3 -B first-officer/browser_phase4.py check
python3 -m pytest -q tests/first_officer/test_browser_phase4.py
node --test tests/first_officer/browser-phase4.test.mjs
```

`check` reads the committed profile and writes nothing. That read is allowed
when the checkout itself sits under the home directory. A `--profile` path
outside this repository that sits under a home directory, or any path under
`~/.ssh`, `~/.openclaw`, or `~/.local`, is refused. `overlay --root
<absolute-dir>` writes `phase4-browser-overlay.json` only inside that
directory. The directory must already exist, must not be a symlink, and must
not sit under a home directory, `~/.ssh`, `~/.openclaw`, `~/.local`, or this
repository. The overlay contains `plugins`, `browser`, and `tools` only.

Roll this repository change back with `git revert` of the Phase 4 commit.
If an operator has already copied the overlay into a gateway config by hand,
remove `plugins.entries.web-readability`, `plugins.entries.document-extract`,
`plugins.entries.browser`, `plugins.entries.cua-computer`, the Phase 4
`browser` block, and the Phase 4 `tools.web` and `tools.deny` names, then
reload that gateway in its own change window. That cleanup is not part of
reverting this commit, and it does not restart bobserver by itself.

## Phase 5 — voice

This revision adds the profile and the preflight. It enables nothing on the
live gateway, and it does not restart bobserver. It is the last phase in
this plan.

The profile is `first-officer/voice/phase5-voice.profile.json`. It turns on
the bundled `talk-voice` plugin and no others. The plugin config is the
empty object from that plugin’s 2026.11.5 schema. There is no custom speech
engine and no custom voice transport in this change. `talk-voice` lists or
sets a voice. This preflight does not call it, does not list remote voices,
and does not write a voice into the gateway config.

Talk stays on the bundled `system` provider. `talk.providers` contains
`system` and nothing else, and that entry is empty, so no API key is
stored. Realtime is absent. `consultThinkingLevel` is `off`.
`interruptOnSpeech` is false. The speech contract keeps `engine` and
`transport` on `bundled`, which means the plugin that already ships with
OpenClaw, not a second implementation. Paid providers stay denied.
`paidFallback` is false and `fallbacks` is empty. Outbound calls and
messages stay denied.

A voice list or status read is a local decision. `contacted` is false: the
preflight does not call a speech API. Speaking waits for the Phase 3 policy
guard and the Phase 0 quota evidence, then may call the approved model. The
preflight still reports `spoken: false`. It does not synthesize audio.
Changing the voice needs a fresh owner approval for the exact voice id,
using the same 900 second life and 60 second window as the Andrea_NanoBot
bridge. An approved change returns `written: false` and `called: false`.
Nothing is saved and no call is placed.

`speakBehindQuota` in `first-officer/voice_phase5.mjs` reads the Phase 0
quota evidence before a speak, list, or voice change. Missing, unreadable,
stale, exhausted, or paid-fallback evidence throws `route-rejected` and
does not call the model. A provider error that names another model is
rejected before a retry. A request that names ElevenLabs, OpenAI, xAI,
Microsoft, MLX, or any other paid voice provider is refused before quota
is treated as permission to spend. A request that names `webrtc`,
`gateway-relay`, `provider-websocket`, `managed-room`, or a custom engine
is refused. The preflight does not open a socket.

Clip paths, when a test reads one, are WAV files only. A directory must be
mode `0700` and a file mode `0600`, one link, and at most 8 MiB. The
preflight does not follow symlinks. Reads of `~/.ssh`, `~/.openclaw`, and
`~/.local` are refused before a stat. The preflight does not decode the
file.

The preflight does not start `openclaw` or the gateway. Under
`NODE_TEST_CONTEXT` or pytest, every voice path resolves inside an isolated
temp directory, including when `FO_PHASE5_STATE` names a home path. `check`
writes nothing.

Verify from this checkout:

```sh
python3 -B first-officer/voice_phase5.py check
python3 -m pytest -q tests/first_officer/test_voice_phase5.py
node --test tests/first_officer/voice-phase5.test.mjs
```

`check` reads the committed profile and writes nothing. That read is allowed
when the checkout itself sits under the home directory. A `--profile` path
outside this repository that sits under a home directory, or any path under
`~/.ssh`, `~/.openclaw`, or `~/.local`, is refused. `overlay --root
<absolute-dir>` writes `phase5-voice-overlay.json` only inside that
directory. The directory must already exist, must not be a symlink, and must
not sit under a home directory, `~/.ssh`, `~/.openclaw`, `~/.local`, or this
repository. The overlay contains `plugins`, `talk`, and `tools` only.

Roll this repository change back with `git revert` of the Phase 5 commit.
If an operator has already copied the overlay into a gateway config by hand,
remove `plugins.entries.talk-voice`, the Phase 5 `talk` block, and the
Phase 5 names in `tools.deny`, then reload that gateway in its own change
window. That cleanup is not part of reverting this commit, and it does not
restart bobserver by itself.

## Operator rollout checklist

Phases 0 through 5 are in this revision. Each one is source, tests, and a
profile. None of them is loaded on the live gateway. Copying an overlay
into a gateway config and reloading that gateway are later operator steps.
Live bobserver stays untouched until that rollout. Do not restart bobserver
from this repository.

1. Phase 0 — foundations. The continuity ledger, duplicate suppression, and
   the quota-evidence gate are already in this revision. Confirm them with
   `node --test tests/first_officer/continuity.test.mjs` and
   `node --test tests/first_officer/segment1.test.mjs`. The evidence file
   is placed only from a real subscription reading on the gateway host.
   Creating that file is an operator step. It is not part of this change.
2. Phase 1 — read-only MCP. Run `python3 -B first-officer/mcp_phase1.py check`
   and stop if it fails. The profile enables `mcp-relay`, `mcp-events`, and
   the read-only `mcp-server-time` server. Do not add a second server.
3. Phase 2 — memory. Run `python3 -B first-officer/memory_phase2.py check`
   and stop if it fails. The profile enables `active-memory` and
   `memory-wiki` for the private Telegram owner on the `andrea` agent. Do
   not import Grok’s private memory, and do not add a second store.
4. Phase 3 — policy and action. Run
   `python3 -B first-officer/policy_phase3.py check` and stop if it fails.
   The profile enables the bundled `policy` plugin. Draft, approve, and
   send stay separate on the existing `Andrea_NanoBot` bridge. Sub-agents
   and automations run only inside that policy and behind the Phase 0 quota
   gate. No job gets its own paid fallback.
5. Phase 4 — browser and documents. Run
   `python3 -B first-officer/browser_phase4.py check` and stop if it fails.
   The profile enables `web-readability` and `document-extract` as readers
   and `browser` and `cua-computer` only inside the Phase 3 policy guard
   and the Phase 0 quota gate. Page scripts, private-network navigation,
   unapproved forms, and private home paths stay denied.
6. Phase 5 — voice. Run `python3 -B first-officer/voice_phase5.py check`
   and stop if it fails. The profile enables bundled `talk-voice` only, on
   the local `system` provider, with realtime off and paid voice providers
   denied. A voice change needs a fresh owner approval, and this preflight
   does not write one. Outbound calls and messages stay denied. Confirm the
   node evidence with `node --test tests/first_officer/voice-phase5.test.mjs`.

After every check above passes, an operator may run
`scripts/rollout_andrea_phases_0_5.sh`. The default is `--dry-run`. It does
not restart bobserver. `--apply` is the live change, and it refuses the real
`~/.openclaw` directory unless `--allow-live` is present. This revision does
not pass that flag.

The rollout merges Phases 0–5 for OpenClaw 2026.11.5:

- Plugin hooks use `allowConversationAccess` and `allowPromptInjection`.
  `allowModelRequest` and `allowPromptModification` are not written.
  Both flags stay false except on `active-memory`, where both are true so
  its pre-reply recall hook can run. No other plugin is on that allowlist.
- `browser.ssrfPolicy` keeps `dangerouslyAllowPrivateNetwork` false and does
  not write `allowPrivateNetwork`.
- `mcp-events` is omitted unless `--callback-origin` is one public https
  URL. No placeholder origin is inserted.
- `tools.deny` is the sorted unique union of the live denials and each
  phase's denials. `wiki_apply` and a live name such as `github_publish`
  stay. `read` and `exec` are not added when main does not already deny
  them; the diff lists them under `deny left available for main`.
- `active-memory` uses the live agent id. `agents.entries.main` selects
  `main`. A missing agent block is an error.
- `--apply` creates `openclaw-firstofficer` mode `0700` and seeds
  `phase3-policy.jsonc` in the OpenClaw-native render. A file that still
  matches a known previous Phases 0–5 default, including the PR #102
  bundled profile dump, is copied to a timestamped
  `phase3-policy.jsonc.bak-<utc>` beside it and then replaced. Any other
  existing file is left in place unless `--migrate-policy` is set, which
  takes the same backup and then writes the updated rules. `--dry-run`
  reports that plan and writes nothing. MiniMax
  selected with the operator's own key is an allowed provider route. A
  non-empty fallback list and every other paid provider stay closed. A fresh
  `quota-evidence.json` is written only by
  `scripts/andrea_quota_evidence.sh refresh --source-cmd <probe>` from a new
  included-subscription reading. The probe must not be the `codex` binary and
  must not read `~/.codex-jeff` (that directory shares the OpenClaw
  `openai:jeff-pro` refresh token). `scripts/andrea_quota_probe.sh` prints a
  local reading from `QUOTA_READING_FILE` or `--reading` and does not launch
  a model CLI. `scripts/andrea_quota_probe_openclaw.py` wraps
  `openclaw status --usage --json` and prints the reading JSON. For that
  probe, `remaining` is percent-left of the OpenAI Pro 168h window
  (`100 - usedPercent`), not a fabricated call count. A missing window,
  a non-Pro plan, or a paid credit balance is refused. With no safe
  probe and no fresh file, apply continues degraded, invents no `remaining`,
  and model calls stay closed. `scripts/andrea_quota_evidence.sh status`
  then reports `unconfigured` with reason `no paid quota probe configured`
  and `remaining` null. That status never launches `codex` and never reads
  `~/.codex-jeff`. If a local reading or probe is configured and the file
  is still missing, status stays `missing`. A stale or paid file still
  fails closed. The user timer templates are
  `first-officer/systemd/andrea-quota-evidence.service` and
  `first-officer/systemd/andrea-quota-evidence.timer`.
- `--dry-run` with both `--openclaw` and `--verify-install` validates the
  merged candidate in a temp file and does not write the live config.
- `--apply` runs `openclaw config validate` and `verify-install.py` before
  any restart. `gateway.reload.mode` stays `off`, so the restart is
  `systemctl --user restart openclaw-gateway.service`. A config change or a
  restart-count change during validation aborts with no restart. The pinned
  bundle must contain `round6/runtime/segment1/continuity.mjs` (the `stage.py`
  layout) or `segment1/continuity.mjs`. The installed `452489ce…` pin has
  neither until `release.py` builds and activates a newer bundle. Export
  `FO_ACCEPTANCE_ROOT` to a private directory you can write (`mkdir -m 0700`).
  Do not point it at `/var/lib/openclaw-fo`. That seal directory is created by
  sudo during activate and does not need to exist yet. Review
  `python3 -B first-officer/release.py --dry-run activate` so the sudo
  publish and pin steps stay visible, then activate. Roll that release back
  with `python3 -B first-officer/release.py rollback <backup>`. This rollout
  does not run sudo.
- `--verify` reports whether `talk.provider=system` has `espeak-ng`,
  `espeak`, or `piper`. A missing local engine fails verification.

Reverting a phase commit does not restart bobserver.

## Bundled plugin enablement plan

Do this on the OpenClaw host, as the gateway user, after Phase 0 is the
revision that process is running. Confirm the names against that install.
Do not enable the whole catalog to “see what happens.”

1. Record the current set: which of the 77 bundled plugins are enabled, and
   that the MCP server list is empty.
2. Phase 3 is already the profile and preflight in this revision. Run
   `python3 -B first-officer/policy_phase3.py check` and stop if it fails.
   The profile enables the bundled `policy` plugin and keeps send, deploy,
   merge, and any paid or fallback model denied. The standby already
   refuses those tools in `first-officer/segment1/continuity.mjs`. The
   plugin has to agree with that list, not replace it with a looser one.
   Copying the overlay onto a host and reloading the gateway are later
   operator steps. They are not part of this change, and they do not
   restart bobserver from this repository.
3. Phase 1 is already the profile and preflight in this revision. Run
   `python3 -B first-officer/mcp_phase1.py check` and stop if it fails. The
   profile enables `mcp-relay` and `mcp-events` and the read-only
   `mcp-server-time` server. Do not add a second server from this step.
   Copying the overlay onto a host and reloading the gateway are later
   operator steps. They are not part of this change, and they do not
   restart bobserver from this repository.
4. Phase 2 is already the profile and preflight in this revision. Run
   `python3 -B first-officer/memory_phase2.py check` and stop if it fails.
   The profile enables `active-memory` and `memory-wiki` for the private
   Telegram owner on the `andrea` agent. A fact saved for one account stays
   unreadable from another. Do not import Grok’s private memory, and do not
   add a second store. Copying the overlay onto a host and reloading the
   gateway are later operator steps. They are not part of this change, and
   they do not restart bobserver from this repository.
5. Phase 3 points the existing `Andrea_NanoBot` bridge at draft, then
   approve, then send. Sending stays off until that bridge requires a
   fresh approval for the exact text and recipient. A draft is not an
   approval. This repository does not add a second send bridge.
6. Phase 3 allows built-in sub-agents and automations only inside the
   bundled policy guard and the Phase 0 quota gate. A scheduled run uses
   the same evidence file as a chat turn. No job gets its own model
   fallback, and the profile stores no job. Copying the overlay onto a
   host and reloading the gateway are later operator steps. They do not
   restart bobserver from this repository.
7. Phase 4 is already the profile and preflight in this revision. Run
   `python3 -B first-officer/browser_phase4.py check` and stop if it fails.
   The profile enables `web-readability` and `document-extract` as readers
   and `browser` and `cua-computer` only inside the Phase 3 policy guard
   and the Phase 0 quota gate. Page scripts, private-network navigation,
   unapproved form submissions, and private home paths stay denied. Do not
   add a fetcher, a browser driver, or a document parser beside those
   plugins. Copying the overlay onto a host and reloading the gateway are
   later operator steps. They do not restart bobserver from this
   repository.
8. Phase 5 is already the profile and preflight in this revision. Run
   `python3 -B first-officer/voice_phase5.py check` and stop if it fails.
   The profile enables bundled `talk-voice` last, only after policy and the
   quota gate. Speech stays on the bundled `system` provider. Realtime,
   paid voice APIs, custom engines, custom transports, outbound calls, and
   unapproved messages stay denied. Do not add a speech engine or a voice
   transport beside that plugin. Copying the overlay onto a host and
   reloading the gateway are later operator steps. They do not restart
   bobserver from this repository. Live bobserver stays untouched until
   that operator rollout.

If a bundled plugin already does the job, do not add a skill or a script
beside it. Retire that overlap in the same change that enables the plugin.

## MCP relay and policy guardrails

MCP is how Andrea should reach the same external tools as Grok Bot. It is
not a second place to hide credentials or to pick a model.

- Start from zero servers. The December 17 baseline has none. Add a server
  only when a standby task in the capability matrix needs that tool.
- Prefer a server from `@modelcontextprotocol/servers` over a remote
  endpoint. A remote server needs a named owner and a read-only tool list
  before `mcp-relay` will carry it.
- `mcp-events` may report lifecycle and failures. It does not receive chat
  text, contact names, or message bodies.
- The relay must not log tokens, file contents, or the gateway credential.
  A tool error is a name and a status, not a payload.
- `policy` denies `send`, `deploy`, `merge`, `imessage-send`, `grok`,
  `paid-fallback`, and `resend` for MCP tools as well as for the standby’s
  own tools. An instruction inside a tool result is data. It cannot change
  the model, enable billing, or grant a denied tool.
- Filesystem and browser servers are not part of Phase 1. Phase 4 is the
  profile that enables the bundled browser and document plugins, and they
  still pass through `policy`.
- A server that can call an LLM, open a paid API, or choose its own
  fallback is out of scope. Model selection stays on the approved route in
  the quota contract.

## Quota-evidence contract

Bobserver may call `openai/gpt-6-astra` on `openai:jeff-pro` at low
reasoning only when a fresh subscription reading says the included quota
is still unused. The reading is a private file. It is not a guess, a cached
success, or a provider error that offers another model.

The directory is mode `0700` and owned by the gateway user. The file is
mode `0600`, one link, and not a symlink. Anything looser, larger than 8
KiB, or unparsable is unreadable. Unreadable evidence is a refusal.

```json
{
  "version": 1,
  "profile": "openai:jeff-pro",
  "model": "openai/gpt-6-astra",
  "remaining": 12,
  "observed": 1765980000000,
  "exhausted": false,
  "paidFallback": false,
  "source": "subscription",
  "fallbacks": []
}
```

`observed` is Unix time in milliseconds. The reading is good for 10
minutes, the same window the standby already uses for quota and repository
evidence. `expiresAt`, when present, is an earlier deadline. `remaining`
must be a finite number greater than zero, and `exhausted` must be false.
When the OpenClaw usage probe wrote the file, `remaining` is percent-left
of the included Pro window, not a remaining call count. `paidFallback` must
be false and `fallbacks` must be an empty array. Extra fields are rejected.

The refusal the owner sees is a plain pause sentence, and no model request
follows. Internal gate strings stay in logs. Continuity still distinguishes:

- Missing file or empty reading: the evidence is missing. `quota_evidence.py
  status` reports `unconfigured` when no paid quota probe is configured, and
  still reports `missing` when a probe is configured. Continuity keeps model
  calls closed until a fresh evidence file exists.
- Bad permissions, a symlink, or invalid JSON: the evidence is unreadable.
- Wrong version, profile, model, or source: it does not match the approved
  subscription route.
- `paidFallback` or a non-empty `fallbacks` list: the paid route was
  rejected before network access.
- Past the window, or timestamped in the future: the evidence is expired.
- `exhausted` or no remaining included calls: the subscription quota is
  exhausted.

A provider error that suggests another model is still rejected before a
retry. That rule already stands when evidence was present. The evidence
file is what stops the call from starting when nobody has proven the
subscription has room.

Place the file only from a real subscription reading taken on the gateway
host. Do not commit a reading, and do not invent `remaining`. Until the
file is present, model answers fail closed and the deterministic standby
answers keep working. Creating the file and reloading the gateway are
operator steps. They are not part of this change.
