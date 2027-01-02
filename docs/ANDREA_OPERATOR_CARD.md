# Andrea operator card

Open Andrea in the existing private Telegram chat with @andrea_nanobot when
Grok is unavailable or when you want to avoid spending Grok’s allowance.
Andrea answers on her own. She does not read Grok’s private memory, and she
does not send messages because a draft or a summary looked right.

## Prompts that are covered

- `Hi`
- `What time is it?` — in Andrea Sync direct intents, use the task owner's saved time zone
- `What’s the weather in Dallas tomorrow?`
- `My open PRs and CI`
- `What changed in this repo?` — needs fresh authorized check evidence for job-level status; otherwise she says the evidence is unavailable
- `Review this diff:` followed by the diff
- `Summarize my texts` — iMessage reader. If that bridge is offline, she says so and does not call the inbox empty
- `Summarize my messages` — she asks whether you mean Telegram or iMessage
- `Draft a reply: I’ll be there at 6.` — the reply starts with “Draft only. Nothing was sent.”
- `Draft a text to Sam Lee: I’ll be there at 6.` — [review the exact wording](#review-a-text-draft) in the private chat

## Review a text draft

The regular private Telegram route supports this flow in the repository.
It has only been tested offline. Give Andrea the recipient label and exact
wording. She does not look up a contact or read a thread.

```text
Draft only. Nothing was sent.
To: Sam Lee

I’ll be there at 6.

To approve within 15 minutes, reply “Approve draft 73ce890ab924ef16”.
```

Copy the command from your own card into the same chat. If you use Telegram’s
Reply feature, the entire original card must be available and match exactly.
To change the recipient or wording, request a new draft. The old code stops
working after replacement, another instruction, approval, expiry or restart.
“Yes” and “send it” cannot approve a draft.

Approval confirms the wording once. It creates no delivery permission and
contacts no bridge. Even with the optional [iMessage pilot](ANDREA_TEXT_APPROVALS.md)
configured, the draft command above and its approval stay on the local route.
The existing First Officer hook includes this handler through `stage.py`.
No new skill, gateway configuration or tool permission is required.

Run `node --test tests/first_officer/text-drafts.test.mjs` for the offline replay.
Set `FO_TEST_OPENCLAW_DIR` to an isolated OpenClaw 2026.11.5 package directory
to also check that its Telegram formatter preserves literal markup in the
recipient and body. The test needs no bot or running gateway.

## Transfer one task

Paste a brief, then wait for Andrea to repeat the next step. Example:

```text
Task     Fix timezone rollover in the sample forecast formatter
Owner    Andrea for this task only
Revision 3, verify the current branch head before editing
Done     Reproduced the midnight failure with a synthetic fixture
Evidence Local test failed as expected, no remote changes
Next     Fix date conversion and rerun the fixture
Limits   Local changes only, no deployment or outgoing messages
Unknown  Whether the upstream fix has already landed
```

She will refuse a stale revision, a different owner, or a second copy of an
operation that already ran. On the way back, she returns the updated brief.
The previous worker has to be stopped before that handback is accepted.
Transfer does not authorize a send, merge, or deploy.

## Verified limitations

- Synthetic tests cover the prompts above. They are not a live Telegram delivery or a live iMessage read.
- The private iMessage pilot is separate and offline. A bridge outage does not block weather, a diff review, a project brief, or ordinary chat.
- Weather is downtown Dallas only, from the National Weather Service, and it will say when the forecast is old or unavailable.
- Model work stays on `openai/gpt-6-astra` with the `openai:jeff-pro` profile at low reasoning. A paid fallback is rejected before it is contacted. A model call also waits for a current subscription reading; if that reading is missing or used up, Andrea says so and does not switch routes.
- Nothing in this chat signs or sends an iMessage.
- Phase 1 MCP is a repository profile only. It allowlists `get_current_time`, `convert_time`, and `get_time_ago` and denies write and send tools. It is not loaded on the live gateway. Confirm it with `python3 -B first-officer/mcp_phase1.py check` and `node --test tests/first_officer/mcp-phase1.test.mjs`. Roll the repository change back with `git revert` of the Phase 1 commit. Do not restart bobserver to undo it.
- Phase 2 memory is a repository profile only. It enables bundled `active-memory` and `memory-wiki` for the private Telegram owner and keeps Grok’s memory unread. The pre-reply recall hook is enabled only on `active-memory`. Seed the wiki with `scripts/seed_memory_wiki.sh` (`--dry-run` by default; `--apply` creates a missing vault under the live agent, or `main`, and does not overwrite existing notes). It is not loaded on the live gateway. Confirm it with `python3 -B first-officer/memory_phase2.py check` and `node --test tests/first_officer/memory-phase2.test.mjs`. Roll the repository change back with `git revert` of the Phase 2 commit. Do not restart bobserver to undo it.
- Phase 3 policy is a repository profile only. It enables the bundled `policy` plugin, keeps draft, approve, and send separate on the existing Andrea_NanoBot bridge, and lets sub-agents and automations run only behind that policy and the quota check. It does not send, and it is not loaded on the live gateway. Confirm it with `python3 -B first-officer/policy_phase3.py check` and `node --test tests/first_officer/policy-phase3.test.mjs`. Roll the repository change back with `git revert` of the Phase 3 commit. Do not restart bobserver to undo it.
- Phase 4 browser and documents is a repository profile only. It enables bundled `web-readability`, `document-extract`, `browser`, and `cua-computer` behind the Phase 3 policy guard and the quota check. It does not fetch a page, submit a form, or read a private home path, and it is not loaded on the live gateway. Confirm it with `python3 -B first-officer/browser_phase4.py check` and `node --test tests/first_officer/browser-phase4.test.mjs`. Roll the repository change back with `git revert` of the Phase 4 commit. Do not restart bobserver to undo it.
- Phase 5 voice is a repository profile only. It enables bundled `talk-voice` on the local system provider, behind the Phase 3 policy guard and the quota check. It does not speak, place a call, send a message, or read a private home path, and it is not loaded on the live gateway. Confirm it with `python3 -B first-officer/voice_phase5.py check` and `node --test tests/first_officer/voice-phase5.test.mjs`. Roll the repository change back with `git revert` of the Phase 5 commit. Do not restart bobserver to undo it. The Phase 0 through Phase 5 operator rollout is `scripts/rollout_andrea_phases_0_5.sh`. Dry-run is the default. Pass `--openclaw` and `--verify-install` to validate the merged candidate in a temp file. Live `~/.openclaw` changes need `--allow-live` and a local TTS engine such as `espeak-ng`. A safe quota probe is optional; with none, apply continues degraded and does not run `codex` against `~/.codex-jeff`. `scripts/andrea_quota_probe.sh` reads `QUOTA_READING_FILE` and does not launch a model CLI. `scripts/verify_andrea_plugins_0_5.sh --config <merged.json>` is read-only: headless `cua-computer` no-display and `talk-voice` realtime-off are expected skips. The parity roadmap has the bobserver pin and rollback sequence. Live bobserver stays untouched until that command is run on the host.

## Reading Andrea's health

`python3 -B first-officer/andrea_health.py` (add `--transport` on bobserver;
see [ANDREA_PRO_GATEWAY.md](ANDREA_PRO_GATEWAY.md) for the full read-only
procedure) prints one JSON line. Two fields are new in Round 14:

- `quota` is a label for the subscription evidence file: `fresh` is the only
  state a model turn may use. `missing`, `stale`, `exhausted`, and
  `unreadable` all mean a real model turn fails closed and Andrea answers in
  plain language instead — that is expected, not a bug, and local tools
  (weather, time, greetings, repo status) never need this file at all.
  `paidFallback` means the evidence itself points at a paid or alternate
  route; it is reported separately from `unreadable` so an operator can tell
  "the gate is doing its job" apart from "the evidence file is corrupt".
- `quota_remaining` is the reading's own remaining-quota number when `quota`
  is `fresh`, `stale`, `exhausted`, or `paidFallback`; it is `null` whenever
  the file is `missing` or `unreadable`, since there is nothing real to
  report. This number comes straight from the evidence file; health never
  invents or estimates it.

The rest of the line is unchanged: `ok` is false if any policy check,
startup check, or queue count is wrong, including `stalled_inbound`,
`stalled_outbound`, `stalled_session_inputs`, and `orphaned_resume_ids`. None
of this prints chat content, sender IDs, or credentials.

## If a reply does not show up

Do not send the same request again while the result is unclear. Check the
gateway with the read-only health command above and in
[ANDREA_PRO_GATEWAY.md](ANDREA_PRO_GATEWAY.md). Do not start a second Telegram
poller. Roll back an installer-managed release only with its saved backup:

```sh
python3 first-officer/install.py rollback "$BACKUP"
```

Leave the private bridge unloaded until its own re-entry checklist is ready.

For what the synthetic suite proves, see the
[standby capability matrix](ANDREA_STANDBY_CAPABILITY_MATRIX.md).
The longer path to Grok Bot parity, using bundled OpenClaw plugins before
new code, is the [parity roadmap](ANDREA_PARITY_ROADMAP.md).

## Missed reply checkpoints

With a persistent ledger, First Officer checks pending rows at registration
and every 30 seconds while the monitor runs. A row older than three minutes
can produce a local warning. This is a local processing signal. A returned
answer does not establish Telegram delivery, and a missing warning does not
guarantee a reply.

- **Missed reply** means the monitor saved the diagnostic marker. Inspect
  the existing delivery receipt before deciding what happened. Never replay
  the request based on this warning.
- **Continuity missed-reply check failed** means the monitor could not save
  its result. It can retry the diagnostic on another tick. It sends nothing.
- **Request held without retry** means tracking could not safely begin.
  The dispatch handler did not run. Check the existing job before taking
  action. There is no automatic queue for this request.

Check private file ownership, free space, directory mode 0700, file mode
0600 and whether an older registration remains. Preserve the ledger.
A stale registration must reopen the current file under the approved
service recovery procedure. Never replace newer state with an old copy.
The snapshot comparison assumes a single writer. It does not coordinate
concurrent processes. A crash between saving the marker and writing the
log can lose a warning. Memory-only operation has no restart guarantee.

For rollback, restore the previous application revision under the normal
release procedure while retaining the current version 1 ledger. Confirm
one writer and verify a synthetic pending and accepted row before resuming.
The previous version lacks the stale registration protection.

## Checking the clock

In the Andrea Sync direct-intent path, ask “What time is it?” for the
task owner's saved local date, time and offset. Ask “What time is it in
UTC?” to bypass the preference. A missing or invalid zone needs clarification.
A cleared timezone takes precedence over any older time_zone entry.
Named places require clarification. This change does not alter the separate
First Officer clock or calendar provider.

For rollback, revert the clock code and its matching server test pin together.
Leave stored preferences intact. Older versions can display host-local time.

Ask for the time first when combining it with a weather question. A location
before the clock can refer to either request, so Andrea asks for clarification.

## Local morning plan and evening proof

[Andrea's digest command](../first-officer/andrea_digest.py) reads one recorded
[Captain project receipt](../CAPTAIN.md#daily-read-only-project-briefing).
The morning plan suggests the next check for Integration. The evening proof
reports the recorded CI result for that commit. Neither verifies a merge or
deployment. The time on each digest is the observation time in Central time.

Run from the checkout with the two synthetic receipts. The first loop previews
both texts without creating files. The second saves them locally.

```sh
samples=tests/fixtures/andrea_digest
out=artifacts/andrea-digests
for kind in morning evening; do
  python3 -IB first-officer/andrea_digest.py "$kind" "$samples/$kind.json" --out-dir "$out" --dry-run
done
for kind in morning evening; do
  python3 -IB first-officer/andrea_digest.py "$kind" "$samples/$kind.json" --out-dir "$out"
done
```

Use a separate private output directory for real receipts. Supply a fresh
observation for each run. The command reads the receipt's Central `date`,
Unix `observed` time in seconds, `projects` and `recommended`. It needs the
Integration row's full `head` SHA and `ci`. Other projects are omitted from
the Integration line. An evening receipt may also carry a top-level
`completions` list of `repository`, optional `issue`, single-line `summary` and
`completed` (Unix seconds) records. Evening proof groups them under a
`Completed · <repository>` heading for each project, even when the records are
interleaved, and lists each project's work from earliest to latest completion
time in Central time. A record without a valid `completed` time fails. The
`Completed · ConsoleIQ` section shows only the task count. It omits repository
paths, issue numbers and summaries. Invalid records fail before preview or
save, and morning plans omit completions.

A receipt with no projects and no recommendation renders a brief empty-day
summary (`<kind>-empty-<date>.txt`) that reports no recorded Integration work
and makes no completion, CI or deployment claim.

Use a reading from before noon CT for a morning plan. Evening proof requires
a reading from 6 PM CT or later, when the overnight progress window begins.
Both use the receipt's Central date. A reading outside the requested window
fails before preview or save, leaving the SHA available for a valid reading.
The daily pilot saves only one observation per day, so it cannot supply both.
The summary heading shows the Central calendar year, including on
December 31 and January 1.

Each mode-0600 file is named `morning-<full SHA>.txt` or `evening-<full SHA>.txt`.
Keep the files in place to suppress repeats across restarts and dates.
After a save, `--dry-run` still shows the supplied reading, even if CI has
changed for that SHA. It leaves the original file unchanged and omits the
“Would push” line.

When run from 10 PM until 7 AM in `America/Chicago`, the command still prepares the
digest but omits the “Would push” line. That line is only a preview on
standard output. No timer is installed, no message is queued and there is
no send option. Scheduling and delivery remain off pending Jeff's approval.

## Planned versus done

[Andrea's progress preview](../first-officer/andrea_progress.py) compares one
morning's task plan with that evening's completion record. It prints the
unfinished morning tasks in their own section and the completed work in
another. A completion counts only when it names a planned task and carries
evidence. Unverified, unplanned, repeated and other-day records are not
counted. The morning plan must be a reading from before noon CT and the
evening record one from 6 PM CT or later, both on the same Central date.

```sh
samples=tests/fixtures/andrea_digest
python3 -IB first-officer/andrea_progress.py "$samples/tasks-morning.json" "$samples/tasks-evening.json"
```

The plan is a JSON object with `date`, `observed` and `tasks`, where each task
has an `id` and `text`. The evening record has `date`, `observed` and
`completed`, where each record has an `id` and `evidence`. If a record also
specifies a `status`, it must be `finished` or `completed` to count. A record's
own `date`, if present, must match the evening date. Each section shows
only a count for ConsoleIQ tasks, even if only the evidence mentions the
project. The preview saves no file, queues nothing and has no send option.

## Overnight progress

The optional [OpenClaw project tool](ANDREA_OPENCLAW_EVIDENCE.md) gives the agent a way
to choose an evidence window from conversation. It is disabled by default.
Use the [isolated turn check](ANDREA_OPENCLAW_EVIDENCE.md#rehearse-a-telegram-turn)
to distinguish a withheld tool from a model that never selected it.
The following direct requests still use the existing First Officer path.

In the private owner chat, ask “Andrea, what changed overnight?” or
“Did we make any project progress overnight?” The First Officer route on
bobserver checks up to 90 merged pull requests from Integration main.
It uses the configured user time zone. Overnight starts at 6 PM on the
previous local date and ends at 6 AM today or the question time, whichever
comes first. “Since midnight” and “in the last 48 hours” are also supported.

The answer lists up to five PR numbers and short commit IDs, with counts
and a window. It excludes titles, descriptions and chat content. A full
page budget can leave older results unchecked. No matches in the checked
records cannot establish that no work occurred. Other repositories,
including NanoBot, are outside this lookup.

Within five minutes in the same conversation, try “And Andrea?” or
“What went live?” The follow-up keeps the original time window. A merge
alone cannot verify a deployment, health or current blockers. No work,
messages or deployments are authorized by the question. Mixed messaging
instructions remain with the private reader. The brokered standby path
does not perform this GitHub lookup.

If results are unavailable, check the configured zone, read access and
freshness before asking again. Never resend an earlier message or reset
approvals for this check. Roll back the progress change as a unit so the
relay and First Officer keep matching. No data migration is required.

## Schedule windows

In Andrea Sync, try “What’s on my calendar tomorrow?” or “What’s on my schedule tonight?” Check the date and zone in the header. Morning runs from local midnight to noon, afternoon from noon to 18:00, and evening or night from 18:00 to the next midnight. The start is inclusive and the end is exclusive. Overlapping appointments count. The first eight entries combine appointments and reminders. The reminder query counts the full matching window before limiting the preview. For example, one appointment and 15 reminders give eight visible entries and eight more. Excluded accounts and canceled reminders do not change the count.

If the calendar is unavailable, keep the warning with any known reminders. Never infer that an unverified time is free. A request about availability does not authorize a message. These checks test the Sync service with a resolved time window. The optional OpenClaw project tool has no calendar permission.

The task needs an identified principal and valid saved time zone. For a weekday or unsupported time qualifier expect a clarification. Use today or tomorrow with a supported daypart. When a clock repeats, use explicit offsets in event data. An ambiguous local timestamp can leave coverage incomplete.

The calendar adapter filters tagged rows by principal. The local macOS adapter and untagged data, including empty lists, require a matching deployment binding in `ANDREA_CALENDAR_OWNER_PRINCIPAL_ID`. An unbound source stays unavailable. Check the binding and feed validity if only reminders appear. Missing coverage leaves availability unknown. Never use a shared default identity to suppress that warning.

This change does not provision calendars or activate a gateway. Rehearse on Linux with synthetic fixtures using `python -m pytest tests/test_calendar_unavailable.py tests/test_schedule_and_control_routing.py tests/test_principal_clock.py`. To roll back the source, revert the calendar squash through CI as a unit including its server fence. Preserve deployment configuration and reminder data.
