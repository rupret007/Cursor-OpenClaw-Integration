# Andrea Nano status on bobserver

**Staged only.** In Jeff's verified private chat with @andrea_nanobot, send
`status` or ask “What’s the status?” in a new message. The dispatcher uses
the same fixed reader for both, even when chat is paused. It skips the model
and its quota check. Each of the four blocks can also be requested separately.
Letter case and extra spaces around project names do not affect the reply.
A question naming one or two projects, such as
“What’s the status of BandDuder?” or “What’s the status of BandDuder and
Bands?”, returns only those projects' lanes and current work. Only the fixed
project names BandDuder, Bands, Andrea and ConsoleIQ are accepted; repeating a
name returns that project once. A project key may contain digits and is
always matched in full, so a numeric name is never shortened to a
neighbouring name. A multiword project name matched by an exact alias
resolves as one project, never split into separate names. Requests naming more
than two known projects or including extra instructions stay on their
existing routes.
A unique project shorthand, such as “bandd”, selects that project. A shorthand
that matches more than one project, such as “band”, prompts a clarification
without calling the reader or selecting a project. An exact project name always
wins over longer project names sharing its prefix, so “Atlas” selects only
Atlas even when Atlas Blue also exists. A status or lanes filter with no
project after it, such as “lanes:   ” or “What’s the status of   ?”, prompts
for a project name without calling the reader.

If a full status check has no readings or the reader fails, the entire reply
is “Status checks are paused right now.” Partial results keep their Central
times and mark missing readings as unavailable.

An unfamiliar project name in a status question gets a short clarification
request instead of a summary. The private dispatcher answers locally without
calling the reader or a model, and no project readings are shown. If the
question names one or two known projects and an unfamiliar one, the known
projects' readings are shown and the clarification is appended, so the unknown
name never hides the requested statuses.

| Command | What Jeff sees |
| --- | --- |
| `lanes` | Project counts, current items by worker and a timestamped list of idle workers when available. ConsoleIQ shows counts only. |
| `lanes:<project>` | Counts and current work for one named project, with no idle-worker lines. ConsoleIQ shows counts only. Canonical project keys are `bandduder`, `bands`, `andrea-nano` and `consoleiq`. |
| `lanes:<project>,<project>` | Up to two distinct named projects, in the order requested, with no idle-worker lines. A repeated project appears once. |
| `PRs` | Open PR counts including drafts for StoryBoard, RadDadSite, StalemateSite, Cursor-OpenClaw-Integration and ConsoleIQ. |
| `health` | BandDuder's live health and release SHA from its [health endpoint](https://bandduder.com/api/health). |
| `usage` | Grok/Cursor weekly percentage used, MiniMax weekly percentage left and the latest active Claude cooldown. |

Run [the reader](../bin/andrea-status) directly as `bin/andrea-status status`
on bobserver. Substitute a single topic to limit reads. It prints plain text
to stdout. It has no send path or mutation commands.

## How to read the reply

- The five project counts come from `jarvis-ctl status`. The generated
  Jarvis snapshot in `~/.openclaw/workspace/MEMORY.md` supplies in-progress
  IDs and a fallback if that command fails. The reader never runs the snapshot
  writer. When both records carry the same time, an optional revision in the
  `Jarvis status (…, revision N):` header selects the latest revision in either
  order. A newer timestamp wins even when its completion count is lower, so a
  reopened task's recalculated count supersedes an older higher count. It marks
  project evidence over five minutes old stale. A recorded zero count, such
  as 0 done of five tasks, stays visible as 0 and is not reported as missing.
- A record stamped after the current time cannot describe the project yet, so
  it never replaces the current project state. The reader ignores such a
  record and keeps the state an earlier valid record already shows. One minute
  of clock skew between the writer and the reader is tolerated.
- An active Codex or MiniMax assignment can precede a change to the project
  counts. The reader checks unexpired building or repair assignments against
  running services. Completed work awaiting review is excluded. Andrea has
  assignments only. No ConsoleIQ assignments are requested. If a project's
  counts or snapshot are missing, it is labeled unavailable and any verified
  live assignment stays visible alongside the other status blocks.
- A project can be running while some of its workers are idle. The idle line
  names workers the last watchdog report found without a build assignment.
  The reader excludes stopped workers and anyone with a live assignment.
  It marks the line stale after five minutes and omits it if it cannot
  verify the assignments. A worker can start between reports. If its service
  is running but neither an assignment nor an idle reading is confirmed,
  “Running, item unknown” shows the time of the live service check.
- Each GitHub lookup uses a fixed repository and a GET search count.
  An incomplete search is unavailable. The release comes from the live
  service, never from GitHub's most recent merge.
- All times use America/Chicago. The shared week goes stale after one hour
  from the original reading, even when the snapshot is new. For example,
  at 12:50 PM CT a reading from 7:33 AM CT is stale. MiniMax uses the latest
  percentage from a capacity alert, a weekly reset alert or the pacing log.
  A report with an unknown reserve cannot refresh an older measurement.
  MiniMax goes stale after ten minutes. These are display thresholds only.
  The reader checks Claude's two cooldown records directly because the status
  helper can rewrite expired records. Missing readings say unavailable.

## Owner-approved wiring, unapplied

1. Include the staged [private dispatcher](../first-officer/segment1/register.mjs)
   and [reader adapter](../first-officer/segment1/tools.mjs) in the regular
   verified bobserver release. Place the reviewed `bin/andrea-status` at
   `/usr/local/libexec/andrea-status` as a root-owned file in a root-controlled
   directory, readable by the existing service account. The adapter uses
   `/usr/bin/python3 -I -B` with that fixed file and one of the five command
   names or a canonical `lanes:<project>` token. The service account needs its existing status sources, user service
   manager, curl and read access through its local GitHub CLI.
2. Place the [exact skill](../skills/andrea_status/SKILL.md) in the trusted
   private owner's `andrea_status/` skill directory. Merge only the
   [config diff](../skills/andrea_status/openclaw.merge.json) into that
   profile. Preserve all other entries, owner restrictions, `tools.deny`
   and execution approvals. The private handler returns the reply directly
   without a model turn or approval. No general execution tool is granted.
3. Leave the entry disabled if the prerequisites are missing. To withdraw
   the shortcut, remove the added entry or set its `enabled` flag to false.

## Offline proof

From the repository root, run these focused checks with no gateway or Telegram
access. The [Dec 25 replay](../tests/first_officer/fixtures/andrea_status/dec25-turn.json)
uses synthetic text for the 2:33 PM CT incident. It checks the private hook
with and without a reading and detects any model call or quota lookup.
The [Dec 27 sample](../tests/first_officer/fixtures/andrea_status/dec27-capacity.json)
checks six idle workers and a 4% MiniMax reading at 11:43 PM CT that
superseded the 5% pacing sample from 4:49 PM CT.
The [Dec 28 replay](../tests/first_officer/fixtures/andrea_status/dec28-starts.json)
checks the 2:34 AM CT starts after the 2:33 AM CT report. Jeff 1 has a
confirmed item. Jeff 2 and Jeff 3 are running with no confirmed item.
The [three-project replay](../tests/first_officer/fixtures/andrea_status/three-projects.json)
checks each named-project lookup returns only the requested project, and
two-name lookups return only those two projects in the order requested. A
repeated project name returns one status entry.

```sh
python3 -B -m pytest -q -p no:cacheprovider tests/first_officer/test_andrea_status.py
node --test tests/first_officer/andrea-status.test.mjs
```
