# Andrea Nano on Telegram compared with Grok Bot

**Dec 28, 2026 CT · Priority 6 · Integration `7b3b280`**

**Of 11 tasks, basic chat works in replay, eight are partial and two are missing.**

Start with status. Jeff saw a fallback notice instead of an answer. The
repository now handles that question offline, but the record does not establish
that the new reader is serving Jeff’s chat. Calendar lookup and automatic
digests still lack a complete Telegram path.

The Grok Bot column uses Jeff’s requested tasks as the baseline. This audit
replayed synthetic private turns and local fixtures. Neither bot was contacted.
The [Dec 23 rollout](docs/ANDREA_PRO_GATEWAY.md#december-23-telegram-rollout)
records a gateway built from `407b5211` and an installed project lookup with a
local reply destination. It cannot establish delivery of the Dec 26–28 changes.
The [legacy Sync service](README.md) is outside the regular owner route.

**Works** means the named basic task succeeds through the regular handler in
replay. **Partial** means the result is narrower, staged, or needs an optional
relay. **Missing** means the requested Telegram step has no shipping path here.
No grade certifies current live delivery. Evidence paths start at the repository root.

| Capability | What Jeff does with Grok Bot | Andrea | What the private Telegram path can do and where it stops | Evidence |
| --- | --- | --- | --- | --- |
| Chat | Ask a quick question and get one direct answer | works | “Hi” returns “Hi.” and the clock answers in Central time without a model. Short explanations use the approved model when quota permits. The model was simulated, so open-ended conversation quality remains unmeasured. | [Greeting and clock](tests/first_officer/continuity.test.mjs), [short answers](tests/first_officer/segment1.test.mjs), [quota replay](tests/first_officer/replay/exhausted-quota-recovery.json) |
| Reply quality | Get the useful answer first, even when model chat pauses | partial | The Dec 25 reply failed this test. The staged fix covers standalone full-status questions. Some natural questions about individual readings still miss the shortcut. | [Incident fixture](tests/first_officer/fixtures/andrea_status/dec25-turn.json), [private replay](tests/first_officer/andrea-status.test.mjs), [topic matcher](first-officer/segment1/tools.mjs) |
| Status | Check projects, workers, PRs, health and usage | partial | The Dec 23 source already handles `my open PRs and CI`, `quota status` and `fleet status` without a model. “What changed overnight?” checks Integration merges. The separate opt-in `status` reader combines lanes, PR counts, BandDuder health and usage, flags stale readings and limits ConsoleIQ to counts. Live availability is unverified. | [Existing routes](first-officer/segment1/dispatch.mjs), [handlers](first-officer/segment1/register.mjs), [progress replay](tests/first_officer/replay-harness.test.mjs), [staged reader](docs/ANDREA_STATUS.md), [readings](tests/first_officer/test_andrea_status.py) |
| Project control | Inspect, pause, advance or reprioritize work | partial | Captain already recognizes `captain status`, `brief me`, `what needs me?`, `captain pause epoch N` and `captain this: advance owner/repo #N`. Host setup and current grants limit execution. The separate staged lane wrapper sets cooperative stop flags. Start and priority requests remain pending without a planner. | [Captain commands](CAPTAIN.md#daily-commands), [authority checks](first-officer/segment1/captain-state.py), [Captain tests](tests/first_officer/captain.test.mjs), [lane controls](docs/ANDREA_LANE_CONTROLS.md), [wrapper tests](tests/first_officer/test_andrea_lane_control.py) |
| Text drafts with approval | Review the recipient and wording, then approve once | partial | `Draft a reply: Meet at noon.` already produces editable prose. The newer `Draft a text to Pat: Meet at noon.` adds a recipient and review card in replay. Its code expires in 15 minutes and replacement invalidates it. Approval accepts wording only. No contact lookup or delivery. The separate iMessage pilot remains unverified. | [Basic draft](first-officer/segment1/continuity.mjs), [owner card](docs/ANDREA_OPERATOR_CARD.md#review-a-text-draft), [replay](tests/first_officer/text-drafts.test.mjs), [pilot boundary](docs/ANDREA_TEXT_APPROVALS.md) |
| Email drafts with approval | Review the address, subject and body before approval | partial | An optional read-only relay previews a draft and accepts “approve email” only as a reply to the unchanged card once. It is off by default. It creates no mailbox draft and sends nothing. | [Relay prerequisites](docs/ANDREA_EMAIL.md), [approval and replay tests](tests/first_officer/test_andrea_email.py) |
| Calendar | Ask what’s on tomorrow afternoon | missing | No shipping plugin registers the private calendar tool. The isolated factory can read a granted window and preserve reminders when coverage is unknown. Prepared skill text and a config diff still need a host. | [Host contract](docs/ANDREA_NATIVE_CALENDAR.md), [tool tests](tests/first_officer/calendar-tool.test.mjs), [unapplied skill](first-officer/calendar-wiring/SKILL-andrea-calendar.md) |
| Drive | Find a file and use its contents | partial | “Find Budget in Drive” can return up to five names and links from approved folders with an owner grant. Protected or uncertain matches get counts only. The staged reader searches metadata and cannot open file contents. | [Drive access](docs/ANDREA_DRIVE.md), [fixture searches](tests/first_officer/drive.test.mjs) |
| Media | Request and view an image, short video or spoken clip | partial | The staged skill returns a local path and description. It never attaches a file to Telegram. Submitted videos also require a host reader to retrieve the result. Only fake generation and retrieval were exercised. | [Media contract](docs/ANDREA_MEDIA.md), [preview tests](tests/first_officer/test_andrea_media.py) |
| Memory | Save a preference and use it later | partial | In an offline replay the bundled wiki and active-memory hook supplied a saved fact for the next answer. The owner check refused a second account and a missing vault was reported. Save approval and model decisions were simulated. Live recall remains unverified. | [Command handling](first-officer/segment1/register.mjs), [SDK replay](tests/first_officer/memory-recall-sdk.mjs), [owner checks](tests/first_officer/memory-phase2.test.mjs), [Phase 2 limits](docs/ANDREA_PARITY_ROADMAP.md#phase-2--owner-memory) |
| Proactive digests | Receive a morning plan and evening proof without asking | missing | Captain can save a daily snapshot for `brief me` in its pilot. The local digest command renders Integration previews and can save each kind once per commit. It needs separate evening evidence. Quiet hours suppress a preview hint. There is no digest timer, queue or Telegram delivery. | [Daily pilot](CAPTAIN.md#daily-read-only-project-briefing), [digest command](first-officer/andrea_digest.py), [operator notes](docs/ANDREA_OPERATOR_CARD.md#local-morning-plan-and-evening-proof), [fixtures](tests/first_officer/test_andrea_digest.py) |

## What Jeff can ask without the new status reader

I replayed the same requests against the [Dec 23 release source](docs/ANDREA_PRO_GATEWAY.md#december-23-telegram-rollout)
and this checkout with fake readings and Captain state. Both recognized these
requests. The active host, grants, data freshness and owner receipts were not checked.

- **Specific readings.** `my open PRs and CI` ties checks to the visible PR head.
  `quota status` requests account usage. `fleet status` requests machine load
  and tracked jobs. Missing evidence can still produce an unavailable answer.
  These [individual handlers](tests/first_officer/segment1.test.mjs) are
  independent of the new four-part summary.
- **Captain decisions.** With [Captain](first-officer/segment1/captain.mjs)
  configured, `captain status` shows who holds authority, its current version
  (epoch) and scope. `brief me` combines fleet, gate, PR and quota evidence.
  `what needs me?` surfaces decisions, blockers and unconfirmed deliveries.
- **Control limits.** `captain pause epoch N` pauses new scoped review submissions
  only with the current grant and epoch. A stale epoch was refused. Work in
  flight can finish. `captain this: advance owner/repo #N` reached the approval
  check in the simulation. It needs a configured project worker and an exact
  issue, base commit and epoch grant. The [state script](first-officer/segment1/captain-state.py)
  handles local project dispatch on standalone hosts. The regular bobserver
  command alone proves no launch. The [lane wrapper](docs/ANDREA_LANE_CONTROLS.md)
  separately requires exact confirmation for global stop, resume and priority.

## What happened on Dec 25

At **2:33 PM CT on Dec 25**, Jeff reported that the reply opened with
**“Model Fallback”** and said status was inaccessible. The fixture reconstructs
“What’s the status?” and simulates exhausted quota. It is not a transcript.
The notice alone cannot establish the cause or whether a model switched.

With the staged skill enabled, the private hook returned **“Lanes · 2:33 PM CT”**
first with fixture data. Empty output or a reader error returned only **“Status
checks are paused right now.”** The replay recorded one status read and zero
model or quota calls. It stops before Telegram delivery.

I also tried two narrower questions. The matcher returns `undefined` for both,
while the matching command words work. That means this shortcut does not take
the turn. A downstream reply was outside the replay.

```sh
node --test tests/first_officer/andrea-status.test.mjs
node --input-type=module -e '
  import { andreaStatusTopic as topic } from "./first-officer/segment1/tools.mjs"
  for (const q of ["lanes", "Which lanes are idle?", "usage", "Can you check usage?"])
    console.log(q, topic(q))'
```

## Why evening proof needs a separate reading

With the supplied receipts, the morning plan showed failed CI at 7:15 AM CT
and the evening proof showed passing CI at 6:30 PM CT for the same commit.
Giving the evening command the morning file also succeeded. It printed
“Evening proof” with the 7:15 AM failure. The timestamp was accurate, but the
label could mislead Jeff about the latest result. Reproduce from the checkout
with these read-only previews.

```sh
for sample in morning evening; do
  python3 -IB first-officer/andrea_digest.py evening \
    "tests/fixtures/andrea_digest/$sample.json" --out-dir artifacts/andrea-digests --dry-run
done
```

## Proposed next items

In suggested order. These are proposals for the work list. None has been
queued. Use synthetic owner turns and local fixtures for each proof. Keep
existing approval checks, tool denials and ConsoleIQ counts-only handling.

1. **`an-status-final-receipt` · Check the complete status reply.** Connect the
   existing status replay to the final-receipt observer using a fake Telegram
   adapter. With exhausted quota, require exactly one final beginning with the
   CT reading or the plain pause sentence. A missing receipt must stay
   unconfirmed. A duplicate update must cause no second reply.
2. **`an-status-topic-questions` · Recognize two everyday questions.** Route
   “Which lanes are idle?” to `lanes` and “Can you check usage?” to `usage` in
   the enabled private route. Assert one fixed read, no model call, and no read
   for a group, quoted command or appended instruction.
3. **`an-calendar-owner-host` · Register one read-only window.** Package the
   existing calendar factory behind an off-by-default private host. In an
   isolated inventory, prove “tomorrow afternoon” reads once with a current
   owner grant, retains incomplete-coverage warnings and disappears for a
   different owner or expired grant. Leave the live diff unapplied.
4. **`an-lane-request-status` · Show whether a request took effect.** Given
   one local priority request, show “pending” in the existing `what needs me?`
   response until a planner receipt matches its ID, scope and rank. A Captain
   review receipt must never satisfy that match. Test missing and mismatched
   receipts without launching a worker or clearing a hold.
5. **`an-digest-evening-evidence` · Check the evening result independently.**
   Feed the existing preview an evening observation for the same commit as
   the morning plan. Reject a reused morning reading or wrong local date.
   Save only one evening file on a repeat run. Leave scheduling and delivery off.
