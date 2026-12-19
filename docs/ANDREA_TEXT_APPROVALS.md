# Private iMessage approvals

Check the [restored gateway handoff](ANDREA_RESTORED_GATEWAY.md) before using any bootstrap or held-window instructions below. A recovered gateway with occupied credential slots must skip fresh provisioning. The pilot remains read-only until separate write authorization.

[Flow diagram in Paper](https://app.paper.design/file/01M9X3074N96Q09YJ9GF4YQDDD)

| Capability | Verified boundary | Remaining work |
| --- | --- | --- |
| Find a chat | Mac tests cover exact title, Contacts and scope. Ambiguity requires a choice | Confirm self-thread lookup on the Mini |
| Read a chat | Last 30 normalized messages with Contacts names and no attachment hydration | Check real ordering and contact permissions |
| Draft | Fake Pro runtime and synthetic thread verify prose-only model contract and receipt binding | Check tone and visible introduction in Jeff’s Telegram |
| Approve | Original private owner evidence, expiry, replay, decline, edit and restart covered | Verify actual Telegram metadata |
| Send and verify | Fake provider and exact outgoing Mac receipt tests pass | Jeff-approved self-thread only |
| Audit | First Officer chain records authorization time, chat hash, exact text hash and approval ID | Verify deployed anchor and live audit |
| Other integrations | Deferred until Jeff verifies texts | Inventory before extending permissions |

## Contract

New texts open with “Hi Travis, this is Andrea, Jeff's personal assistant.” or a greeting without a name for groups and uncertain names. Replies to Jeff skip this introduction. Only an original, verified private instruction from Jeff can request “send as me”. The relay requires its paired `ANDREA_TEXT_OWNER`. Sync uses that ID, then a private `TELEGRAM_CHAT_ID`, then the single owner verified by OpenClaw's Telegram allowlist, command owner and approver settings. If it cannot verify the owner, it declines the change.

Format new drafts before review. Keep the exact text and binding of existing cards, including older cards with a trailing signature.

The adapter supplies the trusted private Telegram message and the configured owner. Never accept owner identity or approval data from the model or the thread. Supply the canonical BlueBubbles chat identifier and the human-readable destination separately. Show the exact card as plain text. Call `presented` only after a successful Telegram receipt for this owner, with the actual returned message ID and visible text. A new request supersedes the previous draft. For an edit or “send as me”, show a replacement and wait for a new “send”.

A draft expires 15 minutes after preparation. The local SQLite transaction consumes it before writing the audit entry. A crash or audit failure cannot make the same approval available again. An audit entry proves authorization to attempt delivery, not a successful send. The Mac must independently enforce the deadline and one-use approval ID before provider access. The local confirmation loop requires the same chat, provider GUID, outbound direction and exact text. After 60 seconds report “not confirmed”. Never reissue an ambiguous send.

## Offline verification

Run `python3 -m pytest -q tests/first_officer/test_text_approvals.py tests/first_officer/test_text_bridge.py tests/first_officer/test_cycle.py` on Linux. Tests use a private temporary directory and a fake transport. No credentials, Telegram API calls or real sends are needed.

## Release boundary

The optional relay must stay disconnected until Jeff authorizes installation. No background poller is started by the relay. Before writing the first send entry, upgrade every reader of the First Officer audit chain to understand the new action. Keep the updated audit reader available on rollback. Never truncate the journal or restore an earlier approval database to retry an attempt.


## Mini connection and health

Pair with Andrea_NanoBot PRs 61–63. On bobserver use the service's private environment, never command-line values. Set ANDREA_BRIDGE_BIND to bobserver's numeric Tailscale address and ANDREA_BRIDGE_PEER to the Mini's address, the reverse of the Mac settings. The Linux client binds to tailscale0 and uses TCP 38741. Provision ANDREA_BRIDGE_KEY separately from ANDREA_TEXT_APPROVAL_KEY through a secure administrator channel. Each is an independent 32-byte random value represented as lowercase hex. Omit the approval key for initial read checks. Keep both out of agent and tool environments.

After installation approval, run `python3 first-officer/text_bridge.py` as the service user with ANDREA_BRIDGE_ENABLED set to 1 and ANDREA_TEXT_OWNER set to the paired owner in the private service configuration. The probe sends only signed health and reports connectivity and whether writes are configured. Time skew beyond 30 seconds fails authentication. Check the Mac's local BlueBubbles health separately. Disable the bridge on both hosts on failure. Do not retry a send or roll back approval records.

## Jeff's live check after approval

1. Restrict both chat lists to your own self-thread. Verify the signed probe reports read-only. Ask Andrea for the last messages there. Confirm the names and order.
2. Ask for a good morning draft. Check the destination, exact wording and introduction. Decline it, then say “send”. Check Messages for zero deliveries.
3. Ask for another draft and change its wording. Reply “send” to the old card. Verify nothing arrives. Let the replacement expire for 15 minutes and check that “send” still does nothing.
4. After explicitly enabling the self-thread test, request a fresh draft, approve once with “send”, and compare the one outgoing bubble to the card. Check the audit record. Repeat “send” and verify there is no second bubble. A “not confirmed” result requires manual inspection before any new draft.
5. Request a new draft with “send as me”. Verify the introduction disappears and that this alone sends nothing. Cancel it. Disable writes if any check fails.


## Pilot release and recovery

The relay is optional. Do not point a live gateway at it before Jeff approves installation. The original OpenClaw long poller continues to own Telegram updates. The local service verifies their original metadata because the normalized hook does not expose forwarding evidence. Messages unrelated to the text workflow go back to ordinary dispatch. This pilot supports fixed-length requests and responses up to 20 MB. Streaming uploads are unsupported. If normal bot traffic depends on streaming, defer the pilot.

### Private prerequisites

- On the Mini verify SSH host identity through a trusted admin channel, check BlueBubbles loopback, Contacts permissions and Tailscale ACL, then use the Mac runbook. Do not repurpose the restricted summary SSH identity. Keep writes disabled and allow only Jeff’s own self-thread.
- On bobserver use the reviewed Python checkout and a dedicated non-model service running `python3 -B first-officer/text_gateway.py` under a dedicated non-root OS identity distinct from the gateway and model users. Supply the bridge settings described above, ANDREA_TELEGRAM_BOT_ID, an empty private 0700 ANDREA_TEXT_STATE directory for the first run and the established sealed ANDREA_AUDIT_ROOT. Reuse the existing local service credential for TELEGRAM_BOT_TOKEN without exporting it to a chat, model or another host. The credential for the separate test bot is unsuitable.
- ANDREA_TELEGRAM_LOCAL is an independent local-only Bot API shaped identifier with the real bot’s numeric prefix and at least 40 random URL-safe characters. Supply this to the gateway and relay via private service configuration. Only the relay needs the real bot credential for this route. Keep the Mac approval and bridge keys outside the OpenClaw plugin and agent environments. Never echo or commit any value.
- Verify both service identities and the paired owner before activation. Require a root-owned production audit seal matching the relay’s own chain. The relay refuses to start with only an offline chain. Verify the service account owns its private state and audit directory. Never move, re-own or reset an existing audit chain to make the check pass. If the existing seal belongs to a different service, stop for an approved audit plan. The relay checks the real bot identity, absence of a webhook, private storage and the audit chain at startup. On restart, draft cards and interrupted approvals become unusable.

### Switch checklist

1. Record current health and release inventory. Back up the current local service configuration before each change. Rehearse restoration with disposable copies and fake service control. Keep the old release available. Never revert either one-use ledger or the audit log.
2. Start the relay only after approval. Check `http://127.0.0.1:38742/readyz` on bobserver. Before the switch expect ready true and polling false. Run the signed Mini probe. Verify the read-only result before proceeding.
3. Build with `first-officer/stage.py` from the verified active inventory and reviewed Git head. Use `first-officer/install.py prepare` with a new private backup path, `--text-relay`, `--from-release`, `--release` and `--candidate`. This binds the local API root and a local credential reference into the saved candidate. Use the normal verified release publication and `verify-candidate` steps. Do not bypass a verifier failure.
4. With approval, use `install.py activate` on that backup. It refuses to stop the gateway if relay preflight fails. It needs two healthy samples in one gateway invocation and recent upstream polling. Failed startup automatically restores the prior config and service pin. After activation verify polling true, a normal Telegram greeting, the correct model and the read-only self-thread check. Enable writes separately only for Jeff’s authorized test.
5. On a wrong owner, duplicate, unexpected provider, loss of polling or unverified receipt, disable Mac writes first. Run `python3 first-officer/install.py rollback BACKUP_DIRECTORY` with this release’s saved backup, even when the relay is unavailable. Confirm the previous gateway is ready and receiving Telegram updates before stopping the relay and restoring prior service environment settings. Preserve delivery evidence and inspect Messages for any uncertain send. Do not reissue it.

### Owner examples

Use “read chat Test Group”, “look at Test Group and send a funny good morning text”, “make it shorter”, “send as me”, “cancel” or “send”. Only the final standalone approval can authorize the currently displayed draft. A new unrelated original message also retires the card. Ask for a fresh draft after any restart.

## Standalone read-only pilot

Use this before any owner or Telegram integration. Do not change the running
gateway, existing SSH reader, or Mac production release. Require separate
deployment approval, reviewed pinned builds, the dedicated Mac self-thread
pilot, and effective tailnet access limited to bobserver on TCP 38741.
Verify another peer is denied. No proxies, tunnels, or automatic retries.

Use a private service account separate from OpenClaw and the model. Provision
ANDREA_BRIDGE_KEY only in that service and the Mac pilot. Keep secrets out of
arguments, service definitions, shell history, shared environments and logs.
Set ANDREA_BRIDGE_BIND to bobserver's tailnet IPv4 and ANDREA_BRIDGE_PEER to
the Mini's (the reverse of the Mac configuration). Set ANDREA_BRIDGE_ENABLED=1,
ANDREA_BRIDGE_SEND=0, one raw canonical self GUID in ANDREA_BRIDGE_CHATS and
the exact Contacts display name in ANDREA_SELF_CONTACT. Omit ANDREA_TEXT_OWNER
and ANDREA_TEXT_APPROVAL_KEY. Run the reviewed Python 3.11+ installation in
that isolated service context only after approval.

1. Run `python3 -B first-officer/text_bridge.py --read-health`. Require authenticated
   connected=true and writeConfigured=false. Missing or ambiguous status fails.
2. Run `python3 -B first-officer/text_bridge.py --self-check`. Require one
   exact direct match and 1–30 unique messages in chronological order.
   Only the result and count are printed. Empty history is inconclusive.
3. The structured ReadBridge.self_history() result is private. Only pass it
   to a separately authorized owner-only workflow. The probe does not change
   routing or grant a model access to credentials or conversation history.

On any failure leave the existing reader selected. Stop only approved pilot
components, confirm the port is closed and recheck production health. Preserve
all databases, nonce records, receipts and approvals. Never retry a send.

### Linux operator probe with service credentials

Prefer `first-officer/andrea_read_probe.py` for an isolated one-shot Linux
service. Use the same two probe flags above. Never supply a key in argv,
the environment, a unit definition or logs. After separate provisioning
approval use systemd LoadCredential for a private `reader.json` containing
only the five string fields `bind`, `peer`, `key`, `chat` and `contact`.
Use the same addresses, raw self GUID and exact Contacts name as above.
The probe fixes sending off and rejects inherited Andrea or BlueBubbles
settings. It accepts a private service-owned credential or a root-owned
credential with an exact named service UID ACL. Unexpected layouts fail closed.

Keep the reviewed Python modules on a read-only path outside user homes.
Use a separate DynamicUser, NoNewPrivileges, ProtectHome and a strict
filesystem policy. Verify the gateway and model cannot gain administrator
access before provisioning. A successful synthetic service run does not
establish this. Keep the service disabled pending approval. On failure
let the one-shot process exit and retain the original reader.

### Optional paired OpenClaw summary after operator acceptance

This is a separate routing change requiring approval. Keep the approved Mac
pilot and scoped settings. In the isolated Telegram relay only, set
ANDREA_SELF_READ_ONLY=1 and supply the existing paired ANDREA_TEXT_OWNER for
inbox verification. Keep ANDREA_BRIDGE_SEND=0 and the approval key absent.
The owner identifier stays local to the relay. Do not give the OpenClaw
process the service environment. Retain a single Telegram poller.

A verified private owner request such as `@andrea summarize my texts`
can produce one summary task for the existing private turn renderer. No
recipient lookup from user input, draft cards, or iMessage sends are
supported in this mode. The relay can reply on Telegram, so do not activate
it until that communication and scoped processing by the pinned Pro model
are expressly authorized. During validation use fake adapters only. Check
unrelated requests still route normally. On failure revert the paired
OpenClaw routing and service definitions together per the release plan.
Keep the replay and audit stores intact. Never fall back to general write
mode to troubleshoot a read failure.

### Systemd credential mode for the summary relay

Use a dedicated unprivileged relay service separate from the model and
poller. Give only the relay the same reader.json credential format and
permissions as the offline probe. Set ANDREA_READER_CREDENTIAL=1,
ANDREA_SELF_READ_ONLY=1, ANDREA_BRIDGE_ENABLED=1 and ANDREA_BRIDGE_SEND=0.
Keep the paired owner, bot ID, state, audit root and local endpoint settings.
Omit all other ANDREA_ and BLUEBUBBLES_ variables, including empty ones.
The key, contact, chat and addresses come only from the service credential.
Never pass the credential directory or its contents to OpenClaw.

Either the opt-in flag or systemd's CREDENTIALS_DIRECTORY selects this
strict path. Both must be present. Existing services with unrelated systemd
credentials must be reviewed before upgrade. Invalid settings or credential
access failures stop initialization before Telegram verification. No write
client is constructed. This change covers the bridge credential only.
Telegram authentication, host isolation, audit sealing and authorization
for a live reply remain separate deployment requirements.

## Check the isolated Telegram pilot

Use `andrea_pilot_health.py` inside the paired gateway and relay network
namespace. Run it as the unprivileged relay UID with a clean environment.
Set `PILOT_GATEWAY_PORT` to the gateway's HTTP loopback port. For an
acceptance test set `ANDREA_TEXT_STATE` to the absolute, resolved private
relay state directory. Neither mode requires a bot token or a bridge key.

```sh
python3 -IB first-officer/andrea_pilot_health.py
python3 -IB first-officer/andrea_pilot_health.py --watch-one
```

The first command requires gateway readiness and a recent upstream poll
reported by the relay on loopback port 38742. A fresh poll can contain
zero updates. A successful check says nothing about the Mac connection
or whether a particular request got a reply. Check signed read health
separately and require connected true and writeConfigured false.

Use the second command only during a quiet acceptance window. Confirm
the host clock is synchronized. Wait for the watching prompt. The owner
can then request one self-thread summary in the private bot conversation.
Allow 120 seconds for a new owner inbox row and a confirmed final Telegram
receipt. The check revalidates both endpoints and requires cleared inbox
text. It queries metadata and a null predicate without retrieving the
message body. It writes no receipts and never sends or retries a message.

- Exit 0 means the selected check passed. Confirm answer quality with the
  owner. A Telegram receipt cannot prove iMessage delivery.
- Exit 1 means unavailable, missing, uncertain or ambiguous evidence. If
  polling is stale, inspect the single poller before touching offsets.
  If an owner turn lacks a final receipt, reconcile its outcome without
  resending. Multiple new turns invalidate the single-turn check.
- Exit 2 means invalid arguments or an unsupported port. Keep the gateway
  port distinct from the relay port.

Ordinary commands can bypass the private handler. Do not use this test
as a general per-message delivery metric. During rollback, drain the new
poller and keep the bridge credential inaccessible to the prior gateway
before restoring its consumer. Preserve the inbox, audit, consumed
approvals and replay records.

## Isolated relay startup

Use the explicit `--isolated` option with the systemd reader settings above.
The legacy invocation without this flag still expects environment tokens.
Do not use that invocation in the private pilot. The following fragment
describes credential names only. It is not a complete service unit.

```ini
[Service]
LoadCredential=reader.json:/etc/andrea-pilot/reader.json
LoadCredential=telegram-upstream:/etc/andrea-pilot/telegram-upstream
LoadCredential=telegram-local:/etc/andrea-pilot/telegram-local
ExecStart=/usr/bin/python3 -B /opt/andrea-relay/current/first-officer/text_gateway.py --isolated
```

Use a clean service environment and a root-owned package directory.
Adjust the absolute executable path to the verified release. Source
files must be individually protected. Use a dedicated non-root service
identity and systemd credential mounts. Never point LoadCredential at
a combined environment file or export real tokens through shell commands.
Do not set TELEGRAM_BOT_TOKEN or ANDREA_TELEGRAM_LOCAL on the isolated
relay, even to an empty value. It requires both credentials, accepts at
most one trailing LF, and validates the pinned bot identity and distinct
values before Telegram verification. Missing or conflicting inputs stop
startup. No fallback to environment tokens occurs.

Only the relay gets the upstream credential and reader.json. The isolated
poller needs the separate local credential for its authenticated loopback
adapter. Keep that adapter inaccessible to other identities and tools.
The model worker gets none of the three. Verify the sealed audit chain,
private state and trust paths before starting. Ensure the previous
poller has drained and cannot restart before permitting live polling.
On failure withdraw the new consumer before restoring the old one.
Never replay a turn with uncertain delivery.

### Private socket activation on Linux

Run the relay with Python and the arguments `--isolated --socket`.
The static andrea-read-relay.socket and andrea-read-relay.service
templates in first-officer/systemd keep polling on a private loopback.
They have no automatic boot target. Supply these settings to the
poller unit so it joins the socket's network before opening a connection.

```ini
[Unit]
BindsTo=andrea-read-relay.socket
After=andrea-read-relay.socket
JoinsNamespaceOf=andrea-read-relay.socket

[Service]
PrivateNetwork=yes
```

Start the socket first and recreate both if the namespace changes.
Keep the unprivileged
relay in the host network with restricted Telegram and Tailscale egress.
The relay requires exactly one named listening TCP descriptor on fd 3.
Linux network cookies detect accidental use of the relay's own network.
They cannot establish which other namespace was selected. Before handoff,
verify the listener exists only inside the intended poller namespace,
that the host and model cannot connect, and that the poller can authenticate.
Never run a second standalone listener alongside this mode.

For rollback first stop admitting polls, drain outstanding work and record
the last confirmed offset. Stop the socket and service together to prevent
reactivation. Check both are inactive before restoring the previous poller.
Reconcile interrupted requests against durable receipts before continuing.

#### Preflight for the static relay

Keep the socket stopped until the previous consumer is fenced. The
supervisor must hold the exclusive cutover lock through startup and
rollback. It must verify hashes and ownership of /opt/andrea-relay and
the installed Python modules. Initialize the empty private audit state
under the relay UID and independently install its root-owned seal at
/etc/andrea-pilot/anchor. Preserve all existing state across restarts.
Supply the three encrypted service credentials named in the unit.
Encryption must bind to the credential names used by LoadCredentialEncrypted.
Require an authenticated, read-only self-thread health check first.
Allow egress to the approved Telegram destinations and Mini through a
protected local drop-in and restrict ports separately. The default only
permits the stub resolver. Do not grant the relay a model credential.

Use a new root-owned mode 0700 directory /run/andrea-cutover. Write its
identity file as root mode 0600 with exactly three verified decimal
values, ANDREA_TEXT_OWNER, ANDREA_TELEGRAM_BOT_ID and PILOT_START_OFFSET.
No credentials belong in this file. The offset must equal one plus the
last completed update from the verified, drained default account. Never
guess or reuse an earlier cutover value. Under the cutover directory
create a root-owned poll directory mode 0711 and an empty, regular
root-owned poll/permit mode 0600 with one link. Create the ready marker last.
The relay mounts only the poll subdirectory read-only. Bind the directory
so removing the permit on the host is visible inside the service.
Upgrade the unit and relay together. A missing permit prevents startup.
This marker guards against accidental startup and cannot establish
exclusive poller ownership by itself.

The activated relay refuses startup without that offset. It rejects
unverified jumps, overlapping polls, duplicate JSON fields, webhook
replacement, logout and queue purges before forwarding. It allows a
repeat of the current offset after transport uncertainty. Later offsets
must follow an update observed in a successfully ingested batch. A
polling acknowledgement alone does not prove delivery. Check both
the gateway and the fresh receipt before accepting the cutover.
Remove the ephemeral gate on shutdown. After a failed relay, drain the
poller, reconcile receipts and derive a fresh offset before restarting.

### Optional isolated Pro worker for the read pilot

The candidate requires Linux, Node 24 and the reviewed OpenClaw runtime
pinned in `andrea-pro-worker.mjs`. Pin and verify that runtime before
installing. Stage the worker and its sibling `segment1` directory
(model-router.mjs, tools.mjs and pro-socket.mjs) together under a new
root-owned, read-only release. Verify its hashes. Pin /opt/andrea-pro
to that release before loading the units. Preserve the previous target.
Keep the worker outside the gateway overlay. The gateway overlay includes
the socket client and must be rebuilt with stage.py.

1. Confirm the existing isolated OAuth profile, its exclusive use and
   its protected state directory. Keep the profile on its original host.
   Never use a model login as a bridge credential. Confirm no API key
   provider or fallback is configured. Confirm the runtime supports the
   pinned completion API using only a fictional summary.
2. Reserve a dedicated andrea-poller group for the confined gateway only.
   Check all primary and supplementary members. Keep the model, relay,
   interactive users and unrelated service accounts out of it. Validate
   the two files in first-officer/systemd with systemd-analyze verify.
   Load the socket with its matching service template. Keep it disabled
   until the gateway boundary is proven. The template accepts one
   connection on descriptor zero. Requests and replies end with a write
   half-close. No payload belongs in arguments, logs or unit metadata.
3. Hide the host /run tree in all three services. Give only the gateway
   a read-only bind mount of /run/andrea-model and membership in the
   socket group. Set FO_ANDREA_PRO_SOCKET=1 only there. Verify the mode
   and mount before polling. The gateway needs no provider credentials.
   The worker needs a read-only mount of the resolver file on this host.
   Test private network denial and enforce the approved provider egress
   policy separately. The unit denies network access by default except for
   the DNS stub address. Use a protected host-local drop-in to permit only approved provider destinations. Verify enforcement and fail closed on address changes.
4. Prove a 30-row synthetic summary and a quick question. Confirm the
   provider and returned model, no tools and no fallback. Verify a bad
   frame, a denied client and a stopped socket fail closed. Test ordinary
   commands and polling across a restart. Live acceptance still requires
   a fresh Telegram receipt and owner review. Drafts are unsupported.

To revert, drain the poller first and preserve its offset and receipts.
Stop andrea-pro.socket and let any active andrea-pro@ instance finish or
time out. Verify the listener is absent. Restore the previous release
target and paired gateway configuration as a unit, keeping the isolated
profile and audit state intact. Never remove the selector on a running
pilot to recover from a worker failure. Resume only one verified poller.

### Transfer a completed Telegram cursor once

The pinned OpenClaw Telegram runtime binds a v3 cursor to a bot ID and
a token fingerprint. Changing from the original credential to the
local relay credential invalidates that binding. Copying the old database
into the pilot would also disclose unrelated state.

Use first-officer/andrea-offset.mjs only under a trusted cutover supervisor.
Install that file with andrea_handoff.py as root-owned, read-only code in
/opt/andrea-handoff. Invoke the Python wrapper with python3 -IB, the mode
and the legacy service account name. It creates private network namespaces
and passes bounded packets through anonymous pipes between service identities.
It does not stop services or prove exclusive poll ownership.

1. Pin both releases and verify the source account, backups and recovery
   path. Inhibit automatic restarts, drain the old poller, and hold both
   pollers stopped under one exclusive lock. Verify no outstanding dispatch,
   unresolved delivery, webhook, or pending ingress. A completed ingress
   event alone does not prove receipt. Never reset a pending update.
2. Use --check-source for a non-mutating check even before the outage.
   The snapshot stage mounts only the source database and existing WAL
   and SHM sidecars read-only under its original owner, with no credentials.
   A live snapshot is diagnostic only. For verification and seeding the user
   manager must report the legacy gateway masked, inactive and PID zero,
   both pilot markers must be absent and the pilot services stopped.
   Confirm the effective mask survives reboot. Run --verify to repeat the
   snapshot and compare the bot binding in an isolated dynamic service
   with telegram-upstream and telegram-local but no source mount. The
   binding checks consistency, not the provenance of an untrusted database.
   Never log, persist or accept a caller-supplied packet.
3. Use the attended andrea_seed.py --prepare procedure below once.
   It repeats verification, then gives
   the seeder only telegram-local and a new private state directory.
   The seeder initializes the schema through the pinned OpenClaw runtime.
   It authenticates the cursor, checks freshness, fences concurrent
   initialization, and writes through the installed OpenClaw offset API.
   Verify both exits and the readback before enabling a single poller.
   The fence remains even after a failed write. Never clear it to retry.
4. Use the same local credential via Telegram tokenFile for polling.
   Verify the first getUpdates offset equals the transferred cursor plus
   one before forwarding it. Never use a negative offset, a queue purge
   or an arbitrary increment to resolve a mismatch. On normal restarts,
   use the existing state directory without either helper.

If the transfer fails before polling, leave the failed destination
isolated. Confirm no pilot is polling before lifting the old supervisor
inhibit. After polling starts, drain and reconcile fresh receipts and
acknowledgements before rollback. This helper cannot rewind an existing
store or perform reverse migration. Never resume an old snapshot or
automatically replay an uncertain turn.

### Isolated poller launch and recovery

Use andrea-read-poller.service only under the cutover supervisor. It has
no boot target and no automatic restart. The gateway starts with one
allowlisted private owner, no groups, no tools, no execution approvals,
no provider login and no fallback. The model service handles Pro requests
separately. The gateway binds loopback in the relay socket's private
network. Never run the generated config on the host network.

1. Install the reviewed launcher under /opt/andrea-poller. Stage the
   gateway overlay from this revision with the pinned baseline. Verify
   the complete SHA256SUMS inventory against MANIFEST in andrea_poller.py.
   Install it in the root-protected location in the service template.
   Never edit a release in place. Update pins and test the full path on
   any Node, OpenClaw or plugin change.
2. Require the verified model socket and read-only relay preflight.
   Check that andrea-poller has no permanent account members, including
   primary group assignments. Only the transient gateway should receive
   this supplementary group. Never add the interactive account.
3. Stop and fence the prior consumer. Complete the cursor transfer under
   the poller's identity before starting the unit. Use StateDirectory
   andrea-poller with mode 0700. Set OPENCLAW_STATE_DIR for the seeder
   to /var/lib/private/andrea-poller/state. Verify the state owner after
   systemd applies its private directory mapping. Preserve the directory
   on restart. A stale, mismatched or undrained store requires inspection.
4. Supply the local encrypted credential to the poller and relay. Both
   OpenClaw tokenFile and First Officer direct requests must resolve the
   same telegram-local file. In pilot mode the latter refuse inline
   tokens, alternate files or other destinations. Verify the startup
   credential directory contains only that file. The upstream credential
   and reader remain with the relay. The launcher passes a clean process
   environment and writes only a temporary config under PrivateTmp.
5. Start the socket before the gateway. Check the poller namespace has
   only loopback and the host cannot reach either listener. Port 39743
   provides gateway readiness, 38742 provides relay polling status.
   Require a recent poll and a fresh confirmed private receipt. Plugin
   discovery or getUpdates success alone cannot prove direct replies.

For rollback, remove /run/andrea-cutover/ready to block reactivation,
then unlink /run/andrea-cutover/poll/permit without replacing its parent.
This closes admission on the next check. A poll already admitted can
still finish. Check relay /readyz inside the private network. Require
ready=false, polling=false, draining=true and pollInFlight=false within
90 seconds. Missing evidence or timeout requires reconciliation with both
consumers fenced. Revocation latches until the relay exits. Never recreate
the permit to resume a running relay. A drained poll can still have
queued work. Check ingress, inbox and reply receipts independently.

Drain dispatch before stopping the
gateway. Verify the poller process has exited. Stop the relay socket
and service, then the model socket after any request finishes. Preserve
all databases, receipt evidence and the last accepted offset. Reconcile
pending or uncertain work before resuming a single prior consumer. Never
replay an ambiguous message or revert to a stale state directory.

### Poller health supervision

Install andrea_supervisor.py under /opt/andrea-supervisor as root-owned
read-only code. Install andrea-supervisor.service, andrea-revoke.service
and the matching andrea-read-poller.service together. Verify unit loading,
the installed relay health helper and the poll permit bind before cutover.
Keep all units static. Do not start this stack for an existing consumer.

The poller requires an armed watchdog in the private socket network.
The watchdog receives no credentials or inbox access. Its initial READY
notification permits gateway startup. Require the subsequent "Gateway and
polling ready" status and a fresh private receipt for acceptance. An
initial 120-second deadline bounds startup, with probes every five seconds
plus HTTP latency. After readiness, three consecutive failures end the
monitor. A stuck process misses its 20-second systemd watchdog deadline.

A separate oneshot service removes the two host admission markers on
watchdog failure or normal exit. Verify both files disappeared and the
relay reports drained. A private /run inside the watchdog cannot provide
that host cleanup. Check the result of andrea-revoke.service separately.
If either marker persists, invoke the manual rollback above. For planned
shutdown revoke first, drain, reconcile, then stop the poller before
stopping its supervisor. Verify no pending revocation job remains before
creating a fresh gate directory for a future attempt.

This fail-safe stops new polls. It does not transfer the cursor, resolve
uncertain delivery or restart the previous consumer. Keep the old consumer
fenced until that reconciliation succeeds.

### Expiring network access

Use the matching andrea-egress.service, andreamodel.slice, andrearelay.slice,
relay, poller and Pro template together. Each slice is exclusively for the
named workload. Never attach another service to either slice. Keep the units
static and the original per-service deny defaults. No controller is needed
for the offline private-network fixtures.

Before cutover verify the two dedicated slices are unused, no stale runtime
grants exist, and the inet andrea_private table is absent. Require cgroup v2,
working systemd address filters, nft socket cgroupv2 support, the local stub
resolver and dig. Install the reviewed andrea_egress.py read-only under
/opt/andrea-egress. Run its --check mode to test DNS only. Verify the Mini
identity and policy independently. Put only the pinned Mini Tailscale IPv4
address with optional final LF in /run/andrea-cutover/network as root, mode
0600. Do this before creating the ready marker. Never put keys in this file.

Start the controller as part of the supervised handoff. Its nft output chain
selects the two dedicated slice ancestors only. Both can query the local
stub on port 53. Model HTTPS is limited to addresses resolved for chatgpt.com
and auth.openai.com. Relay HTTPS uses api.telegram.org. Only the relay gets
the fixed Mini endpoint on tailscale0 TCP 38741. IP filters cannot distinguish
hostnames on shared addresses. Preserve the fixed application destinations,
TLS certificate checks and signed bridge authentication.

The service installs the default drops before granting slice addresses.
Each refresh replaces the sets in one nft transaction, with up to 60 seconds
of lifetime bounded by address and alias TTLs. The Mini entry expires after
45 seconds. Rules apply to existing data as well as new connections. Verify
both slice memberships, host path, approved connections and denials before
acceptance. Recheck after firewall maintenance. Never flush the host ruleset.

For planned shutdown revoke and drain first. Stop the pilot consumers and
sockets, then the controller. Check both runtime IPAddressAllow properties
are empty and no pilot processes remain. The deny chains intentionally
survive controller exit. After checking ownership against the installed
policy, remove only the pilot inet andrea_private table before releasing
the dedicated slices or restarting. If cleanup fails keep both consumers
fenced. Never reuse rules referencing a removed cgroup. Reconcile receipts
and the cursor before resuming a previous consumer.

### Local Telegram credential setup

Install andrea_provision_telegram.py alongside the matching andrea_handoff.py
as root-owned, read-only code. Run only in a trusted operator terminal on
the service host, with recording disabled. Never paste credentials in chat,
a command, a config file, a log or a remote support session.

Before setup, back up the original user unit and enablement metadata in
protected storage. Confirm the old consumer has drained. Require an effective
persistent /dev/null mask at the original user unit path and no listener on
the old gateway port. Keep independent model and privileged account isolation
in place. These checks cannot prove that all other privileged workloads are
safe. Do not create either admission marker. Under the cutover supervisor
run python3 -IB with this tool, --check and the source account name. It
requires empty credential slots. It does not stop or mask a service.

Only during attended cutover, repeat with --provision. At the hidden prompt
the owner supplies the existing production bot credential. The tool refuses
a mismatch with the drained source and creates a different local token with
the same bot identity. It uses systemd-creds with the host key and separate
credential names. This protects files at rest from ordinary accounts. It
cannot protect against host administrators. On first use systemd may create
a persistent host key. Keep that key on this host and preserve it for recovery.

The tool refuses replacement and verifies both encrypted values before
publishing them. A crash can leave a partial pair. On any error leave
admission closed and check presence only. Never replace or remove an existing
credential automatically. With both files present run the handoff helper
with --verify under the same fences. Require success before seeding.
If setup fails before the pilot has polled, preserve any staged files,
verify no competing consumer, and restore the original unit and enablement
from the protected backup. After polling use the full reconciliation process.

### Pre-poll recovery window on Linux

Install andrea_window.py read-only as /opt/andrea-window/andrea_window.py
in a root-controlled directory. Create /var/lib/andrea-window root-only
mode 0700. Run with python3 -IB as root. Keep the legacy unit enabled.
Use --check with the source account to validate the current gateway and
closed pilot. This check does not prove that an outage is safe. Confirm
independent recovery access, drained ingress and delivery, operator presence
and all other preflight gates before invoking --arm with the same account.

The helper writes a pending record and arms a separate four-minute system
timer before requesting a graceful stop. It abandons setup if the gateway
does not become inactive within 35 seconds. No forced termination. It
atomically exchanges the unit for a persistent mask as its owner, retaining
the original inode in a hidden sibling with the window ID. It leaves the
enablement link intact. Keep the pending record and original unit private.
The timer survives terminal loss but not a host reboot. Its deadline starts
recovery, which also waits for any running credential operation and normal
gateway startup. The timer cannot bound an unresponsive system manager.

Only run the local Telegram credential step within this window. Never
create the cutover directory, install a reader credential or seed the new
consumer while recovery is pending. Allow the timer to restore the original
unit, or run --recover with the window ID to recover early. After a reboot
check the pending record locally and use the same recovery command if still
eligible. Confirm enabled, active, HTTP readiness and actual polling.

For an attended handoff only, --hold with the window ID checks the mask and
re-verifies the bot binding before retiring the pending record under lock.
Confirm the hold record exists and no pending record remains before proceeding.
This ends automatic restoration. The legacy service stays masked. Proceed
only with an independent recovery path. The helper refuses automatic
restoration when pilot state or activation markers exist. Preserve all state
and reconcile manually after any possible poll. Never delete the evidence to
force a restore.

### Audit bootstrap and attended endpoint pairing

Run the installed helpers with python3 -IB in private, unrecorded terminals.
Use an independent trusted console on each host. Do not run production
pairing through the migration SSH session, a bot, a model tool or a relay
sharing the model account. Keep the Mini provider and receipt service on.
Verify signed software inventory, the peer device identities, exact local
interfaces, tailnet access policy and a denied peer before pairing.

1. Before maintenance use andrea_audit.py --check to verify absence of
   production state for a first installation. The separate --rehearse
   path creates synthetic state under a unique name. Do not reset a real
   chain for a retry. Install the Linux tools and matching andrea_handoff.py
   together as root-owned, read-only files. Install andrea_pair.py on the
   Mini independently, also root-owned and read-only. On each endpoint
   --check verifies worker and runtime pins without creating a key.
2. After the verified hold, run andrea_audit.py --initialize once on
   Linux. It takes the window lock, checks the legacy mask and bot binding,
   creates the empty service state offline, records a dry run, exports
   the initial seal and verifies it in a second isolated invocation.
   Protect /etc/andrea-pilot/anchor and the private service state together.
   Run --verify under the same fences to check an existing installation.
   If installation stops partway, preserve the files and investigate.
3. The root-owned peers file in /etc/andrea-pilot on Linux or
   /Library/AndreaPilot on the Mini must contain exactly two ASCII lines,
   the local and remote verified Tailscale IPv4 addresses in that order.
   Use a new regular file, mode 0600, no links. Never use a public route.
   The separate cutover network file still requires the Mini address only.
4. At the Mini console launch andrea_pair.py --pair, then launch the
   same command on Linux within 75 seconds. The temporary Mini listener
   binds its private address and tunnel interface on port 38741. It
   accepts one peer and closes the listening socket. The signer and Linux
   worker generate independent ephemeral key material under restricted UIDs.
   Compare every group of the public transcript fingerprint directly on
   the two screens. Only for an exact match enter MATCH on both within
   the worker deadline. Abort on any difference. No keys are displayed.
5. Require successful exit on both hosts. On each run --receipt and
   compare the completed fingerprints again. Never accept just one local
   receipt. A crash can leave one or both pending files. Do not turn a
   pending key into an active credential after an incomplete exchange.
   Preserve both sides for separate recovery. No automatic retry,
   replacement, configuration publication, permanent listener or send
   is part of pairing. This operation does not prove live bridge health.

### Confirm read scope before activation

Use the same reviewed revision of andrea_confirm.py and andrea_pair.py in a
root-controlled directory. Keep the Linux gateway fenced and the Mini pilot
unloaded. Verify both pair receipts as above. Use independent trusted terminals
with no recording or forwarding. Never enter identifiers in shell commands.

1. On Linux run sudo /usr/bin/python3 -IB /opt/andrea-confirm/andrea_confirm.py --confirm.
   Enter the canonical self handle locally with the country prefix or exact
   email spelling. Pause at the Contacts prompt.
2. On the Mini run sudo /usr/bin/python3 -IB /Library/AndreaPilot/andrea_confirm.py --confirm.
   Complete the hidden Contacts name prompt on Linux within 75 seconds.
   The Mini derives the single canonical direct thread from the owner configuration
   and checks provider health. Contacts resolution still requires a live probe.
3. Each side verifies the other's proof over fresh challenges, pairing receipt,
   endpoints and scope before creating its local read configuration. Linux uses
   host encryption. The Mini writes as the signer. Neither starts a service.
4. Require success on both. Repeat both commands with --status replacing
   --confirm. Compare all 64 scope fingerprint characters directly. Status checks
   file metadata and a completion marker. It does not establish live health.
   For any interruption, mismatch or existing partial state, keep both pilots
   off, preserve all files and use the documented legacy rollback. Never promote
   a one-sided configuration or overwrite an existing pair.

### Linux peer setup and recovery after a hold

Install andrea_attended.py beside the matching audit, pair, confirm, handoff
and window modules in /opt/andrea-attended. Use a root-only directory and
read-only code. Keep the pinned /opt/andrea-window/andrea_window.py installed
for the unit owner. Provision a new root-owned endpoints file in the attended
directory, mode 0600, with the approved local and remote private IPv4 addresses
on separate lines. Independently verify device identity and effective ACLs.
The helper checks local routing and pins. It cannot verify the remote screen.

Run /usr/bin/python3 -IB /opt/andrea-attended/andrea_attended.py as root
with one of these options in an unrecorded trusted operator terminal.

- Before maintenance, --check checks the closed gates, worker and route.
- After the hold and successful audit initialization, --peers installs the
  pins in the pilot directory under the maintenance lock. Running it again
  verifies the existing file without replacing it.
- For a failed held window **before seeding or admitting any poll**, unload
  the Mini pilot and verify the listener is absent. Leave the provider and
  receipt service running. Confirm no cutover, polling or in-flight work has
  occurred. Run --restore-before-poll WINDOW_ID with the original window ID.
  Type OFFLINE only after independent verification. The command refuses
  missing or ambiguous holds, active workers, an existing cutover directory
  or poller state. Never remove these gates to force a restore.

Recovery retires the hold first, moves any encrypted reader to a hidden
window-specific sibling and restores the saved legacy unit through the
existing owner helper. It retains the audit, pending keys, scope receipts
and encrypted files. If interrupted, inspect the retiring record and resume
with the same command and ID only if the same pre-poll conditions still hold.
A completed record cannot be used twice. Do not reuse the retired credentials
for a new window. Check legacy readiness, unique polling and fresh reply
evidence separately. If seeding, admission or delivery may have happened,
use supervised drain and offset reconciliation instead. Never rewind offsets
or retry uncertain sends.

### Commit the first checkpoint

Use the same reviewed versions of andrea_seed, andrea_read_accept,
andrea_handoff, andrea_attended,
andrea_audit, andrea_window, andrea_confirm and andrea_pair together in a
root-controlled directory. Pin its endpoints file as above. Do not invoke
an older handoff script with --seed. That command bypasses the hold transition.

Complete both receipt comparisons before starting the Mini read-only job.
Keep the trusted fingerprints available on both operator consoles. Verify
the approved and denied peer paths, replay and scope denial, isolation and
rollback independently. Confirm no unprocessed legacy turn. Do not create
the cutover directory or start the relay yet.

Run sudo /usr/bin/python3 -IB /opt/andrea-admit/andrea_seed.py --prepare
in the trusted Linux terminal. Compare both fingerprints again. Enter the
independently verified owner ID twice without echo. Repetition catches
typos only. The helper obtains the bot ID from the local credential in a
separate offline service. A second transient service gets only the reader
credential. It checks authenticated read-only health, repeats the identical
health request inside the allowed time window, checks a damaged signature
and requests a fixed fictional address under example.invalid. All three
negative controls must return an empty 403. A timeout, expired replay window
or other error fails the check. No arbitrary address or write operation is
accepted. A fresh signed health response, exact Contacts match and 1 to 30
ordered self-thread rows must then succeed. No row or owner ID is printed.
Keep the nonce ledger intact. These checks do not replace the independent
network denial check.

SEED commits the transition after fresh cursor verification. The helper
holds the maintenance and provisioning locks. It renames hold-ID to
seeding-ID and syncs the directory before the first seed write. On success,
identity-ID in /var/lib/andrea-window contains only the owner, bot ID and
next offset, mode 0600. The final record is seeded-ID. This step grants no
poll permit. The launch procedure must require a unique completed record,
revalidate the legacy mask and installed checkpoint, and publish the
admission gates last.

If hold-ID still exists and no polling state exists, the pre-poll recovery
procedure applies. After seeding-ID or seeded-ID exists, preserve everything.
Do not recreate a hold or rerun seeding. Use manual offset reconciliation.

### Supervised Mini startup and shutdown

The attended operator uses the local Mini console. Use the reviewed
andrea_mini.py, andrea_confirm.py, andrea_pair.py and
com.andrea.private-read-pilot.plist together in /Library/AndreaPilot,
root-owned single-link files with mode 0444. Preserve the release, rollback
tree, existing provider, receipt process and signer state. Keep the plist
outside automatic launch directories. Never use a general login session,
model, SSH relay or migration key to activate the job.

1. Run /usr/bin/python3 -IB /Library/AndreaPilot/andrea_mini.py --check-release
   before the maintenance window. This checks the two 7052-file trees,
   launcher and absence of a loaded job or visible listener. Verify both
   peers, effective tailnet policy and isolation separately.
2. After the attended pairing and both scope receipts succeed, use sudo
   with the same Python command and --start. Keep the Linux console ready.
   Verify both full fingerprints independently. The controller checks the
   signed launcher, current provider scope and health, credential bytes as
   the signer, route and account isolation. No approval key or write flag
   is allowed. A changed helper or plist requires a reviewed pin update.
3. The guard bootstraps only the system job from the private plist. It
   requires the expected root parent, both worker UIDs and exactly one
   listener on the configured private address owned by the signer. Within
   four minutes verify the denied peer and run the Linux --prepare procedure
   through the successful authenticated self-thread check. Leave SEED pending.
   Enter KEEP on the Mini only after those checks succeed. Wait for the
   retention result before continuing on Linux. A local bind alone proves
   neither peer policy nor a successful read.
4. On rejection, EOF or timeout the guard unloads the job. A second process
   watches the guard pipe for termination. A remaining launch.pending blocks
   another start. Verify the result independently, especially after a crash.
   A reboot does not automatically load this job. Keep the pilot offline
   after a failed check. Never remove the pending file by hand.
5. For manual rollback use the same sudo command with --stop. It verifies
   the loaded path before bootout and checks that tracked workers and the
   local listener disappear. Confirm port closure from Linux too. Recheck
   the existing provider and inbox. No signer data, replay records or
   launch evidence should be erased. Do not resume a previous Telegram
   consumer without following the appropriate cursor recovery procedure.

### First polling admission and emergency drain

Use the current checkpoint and admission tools together under
/opt/andrea-admit, root-owned mode 0500. Include the matching audit, pair,
handoff, confirm, attended, window, seed, read acceptance and admit Python
files as mode 0400. Install the two approved addresses as endpoints mode
0600. Create inventory.json mode 0400 from the reviewed Git blobs, mapping
absolute deployment paths to lowercase SHA-256. Include the eight pilot
service and socket definitions plus andrea_read_probe, text_gateway,
text_bridge, andrea_pilot_health, andrea_poller, andrea_supervisor and
andrea_egress in their installed locations. Never generate trusted pins
from an unverified deployment.

Use sudo /usr/bin/python3 -IB /opt/andrea-admit/andrea_admit.py with
one of the following options. Use a trusted terminal for all live steps.

- Before interrupting the legacy gateway, --check verifies pinned files,
  static inactive definitions, no overrides or pending jobs, the model
  socket group, route and destination resolution. It opens no gates.
- Once the Mini has passed its peer checks and retained its read-only job,
  use the current --prepare checkpoint procedure above. Keep the old
  consumer masked. Confirm no other Telegram poller or webhook and no
  unfinished legacy dispatch. Verify the separate Pro login, account
  separation, egress filtering and healthy provider before proceeding.
- --admit is for a unique seeded record only. Type POLL once with Jeff
  present. After that prompt the helper checks the sealed audit,
  scope markers, signed reader, private route, bot and checkpoint binding,
  original consumer mask and the exact saved offset under the poller UID.
  It arms a seven-minute system timer before recording admitting-ID.
  Network and identity files precede the permit, then ready is published
  last. The poller starts through its existing systemd dependencies.
- Wait for the receipt prompt before Jeff asks Andrea in a private Telegram
  chat to summarize his self-thread. Allow one turn only and keep the
  summary private. The two-minute receipt check requires a newly confirmed
  cleared inbox row, fresh polling and the same poller, relay and supervisor
  invocations. A successful check records admitted-ID. Verify the timer is
  disarmed and both gates and the watchdog remain healthy. Jeff must still
  verify the actual summary. No write capability is authorized by a receipt.
- On failure, expiry, operator loss or any ambiguity, check both gates
  independently. Use --drain to revoke immediately and wait for a drained
  poll in the private socket namespace. An unavailable relay or timeout
  leaves drain unverified. Keep both consumers fenced. The timer only
  revokes polling. It never starts the prior consumer or reconciles offsets.
  A remaining admitting-ID or admitted-ID is evidence of possible polling,
  even if no receipt arrived. Preserve it across reboot and follow the
  manual drain and reconciliation procedure above. Never recreate markers
  or force a second admission. The runtime gates do not survive a reboot.
