# Andrea Nano lane controls

**Staged only.** The [wrapper](../bin/andrea-lane-control) accepts one plain
instruction from Jeff. It uses local files only. It never enumerates or
signals processes, runs a launcher, edits a lane script or changes a queue.
It has no dependency on a live gateway.

| Jeff asks | Effect |
| --- | --- |
| “Stop all lanes” or “Stop all projects” | After `stop all lanes` confirmation, create `~/work/state/JARVIS_STOP`. |
| “Resume all lanes” | After confirmation, remove only that global flag. Project holds remain. |
| “Stop Bands” | Create the missing `STOP` and `m4/STOP` files under the Bands job. |
| “Resume Bands” | After confirmation, record a resume request and remove only the project's existing stop files. |
| “Start Andrea Nano” or “Pause BandDuder” | Record a planner request. A start cannot release a stop. |
| “Put Bands first”, “Make Bands priority 2” or “Prioritize Bands 3” | After confirmation, record rank 1, 2 or 3. Ranks run from 1 (first) to 5 (last). |
| “Stop the codex-jeff-2 lane” | Record a request for that worker alone. A shared job switch would affect other workers. |
| “Pause the Travis lane” or “Pause lane Travis” | Record a pause for `codex-travis` alone. |
| “Prioritize the Jeff 2 lane 3” | Ask for `prioritize codex-jeff-2 3` and record rank 3 only after an exact reply. |

Use `lane` or `project` before or after a name. The short labels in
[Andrea's status reply](ANDREA_STATUS.md) require that scope. Use `lane Candace`,
`lane Travis` or `lane Jeff 1` through `lane Jeff 4` for the corresponding
Codex worker. Use `project Andrea` for Andrea Nano. The wrapper refuses
bare names like “Stop Andrea” and ambiguous labels like “Pause lane MiniMax”.
Use the full M4 worker ID below for a specific MiniMax lane.
“Bands lane” could mean the whole Bands project or one of its workers.
The wrapper suggests both forms and makes no changes until Jeff chooses.

All five actions accept a single named worker. These worker requests go to
the planner. Global and project stops are cooperative. A running worker
may finish work before checking a flag. Codex checks the global switch
and ignores the two project flags. Clearing the global switch launches
nothing. To release a project hold, resume that project separately.

**Temporary stops.** If an existing project `STOP` contains the supervisor's
`HANDOVER` marker, the wrapper preserves it, warns Jeff and creates only
missing flags. The supervisor can remove that marker and restart work
without a confirmed resume. The warning also appears on previews and
repeat stops. A durable project stop requires another stop request after
the supervisor releases the marker.

## Preview and confirmation

Run from the checkout with a fixture HOME containing the job folders.
These commands only preview changes.

```sh
bin/andrea-lane-control --dry-run "stop all lanes"
bin/andrea-lane-control --dry-run "resume bands"
bin/andrea-lane-control --dry-run "make bands first"
```

A preview shows the missing directories, file changes, complete proposed
request and any required confirmation. The timestamp and resulting request
ID are for the instant of the preview. A later call plans against its own
clock and current flags.

Stop all, every resume and every priority change return exit 3 and one
prompt unless confirmed. For example, “Make Bands first” asks Jeff to
reply exactly `prioritize bands 1`. The command-line equivalent after that
reply is `bin/andrea-lane-control "make bands first" --confirm "prioritize bands 1"`.
ASCII capitalization may differ, so `Prioritize Bands 1` also works.
The wrapper records the canonical lowercase phrase. A different target,
rank, spacing, punctuation, extra word, repeated option or generic yes
is refused. The wrapper keeps no pending confirmation file. The verified
caller must bind the next reply to the original request. Every resume is
guarded because a planner can also hold a worker without a local flag.

Exit 0 means the displayed changes were applied, previewed or unnecessary.
Exit 2 means refused input. Exit 1 indicates an I/O failure or missing time
zone data. Check the switches and request folder before retrying.
Changes to multiple files are separate filesystem operations. The wrapper
publishes a complete resume request before clearing any project flags.

## Host and planner contract

Use Python 3.10 or newer with `America/Chicago` available from the system
time zone database or the Python `tzdata` package. If that zone is missing,
the wrapper cannot timestamp a planner request. It reports that controls
are unavailable and leaves project stops in place.

The paths follow the job layout recorded in this repository's earlier
lane-control draft (`9d36eb5`) and the worker names in the status reader
(`1bce4e9`). Recheck them on the intended host before enabling the skill.

| Project | Existing job directory |
| --- | --- |
| `bandduder` | `~/work/bandduder-1224` |
| `bands` | `~/work/bands-1224/day` |
| `andrea-nano` | `~/work/andrea-nano-1226` |

Worker IDs are `m4-bandduder`, `m4-bandduder-2`, `m4-bands`, `m4-andrea-nano`,
`codex-candace`, `codex-travis`, `codex-jeff`, `codex-jeff-2`, `codex-jeff-3`
and `codex-jeff-4`. Unknown targets, protected services and private project
names are unavailable. The wrapper refuses linked directories below HOME
and linked stop files. An existing flag is never overwritten.

Read complete `*.json` files from
`~/work/state/andrea-lane-control/requests/`. Each owner-only file holds one
pending action. Its filename is the ID plus `.json`. Exactly one of `project`
and `lane` identifies the scope. Only a priority request has a numeric
`priority`. Only guarded requests carry a confirmation. Times use US Central
with an explicit offset.

```json
{"id":"20261226-235004-123456-0600-prioritize-bands","action":"prioritize","priority":1,"status":"pending","source":"andrea-nano","requested_at":"2026-12-26T23:50:04.123456-06:00","confirmed":"prioritize bands 1","project":"bands"}
```

No planner is installed by this change. A consumer must validate the
scope and confirmed phrase, deduplicate by ID, respect current stops and
check the actual assignment before dispatch. A start never clears a
hold or overrides an earlier worker stop. Only a confirmed resume for the
same scope can release it. Keep the existing launcher checks. In particular,
`jarvis-ctl start` supports only `bandduder` and `bands`. Leave unsupported
requests pending.

## Unapplied owner wiring

Stage [SKILL.md](../skills/andrea_lane_control/SKILL.md) and
[andrea-lane-control](../bin/andrea-lane-control) together in the trusted
private owner's `andrea_lane_control/` skill directory outside model-writable
storage. The fixed command reads one JSON object from standard input.
Only the verified host can establish the owner, conversation and next
reply. Keep the skill disabled if the host cannot enforce that boundary,
supply the correct HOME or approve the specific invocation and input.

Merge only [this config fragment](../skills/andrea_lane_control/openclaw.merge.json)
into that owner's profile after separate approval. Preserve sender checks,
`tools.deny` and execution approvals. No gateway or live skill was changed.

Run `python3 -B -m pytest -q -p no:cacheprovider tests/first_officer/test_andrea_lane_control.py`
for the offline temporary-HOME checks.
