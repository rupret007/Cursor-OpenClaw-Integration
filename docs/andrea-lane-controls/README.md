# Safe lane controls from Andrea Nano (prepared, not wired)

`bin/andrea-lane-control` is a control wrapper. It never starts a lane script, never
edits a lane script, and never calls `jarvis-ctl`. Each command writes only the switch
it names, or records one request file.

## What each control does

| Jeff asks | Command | What changes |
| --- | --- | --- |
| "stop everything" | `stop-all --confirm "stop all lanes"` | writes `~/work/state/JARVIS_STOP`, then SIGTERM to lane workers |
| "start everything again" | `resume-all --confirm "resume all lanes"` | removes `~/work/state/JARVIS_STOP` |
| "stop bandduder" | `stop bandduder` | writes `STOP` and `m4/STOP` in the bandduder job folder |
| "resume bandduder" | `resume bandduder --confirm "resume bandduder"` | removes those two files, records a resume request |
| "pause bands" | `pause bands` | records a pause request |
| "start bands" | `start bands` | records a start request |
| "make bandduder first" | `prioritize bandduder 1 --confirm "prioritize bandduder 1"` | records a prioritize request (1 = first, 5 = last) |
| "what's stopped?" | `status` or `requests` | reads only |

`--dry-run` prints exactly the steps a real run would take and changes nothing.

Risky controls (stop all, resume all, resume a project, prioritize) print one line,
`Nothing changed. To do this, send exactly: <phrase>`, and stop. A `--confirm` that
names another action is refused, for plain controls too.

## Switches the lanes already read (read from the scripts on bobserver, Dec 26 2026)

- `go3.sh`, `m4-lane.sh`, `codex-lane.sh` and `jarvis-ctl` all check
  `~/work/state/JARVIS_STOP`.
- `m4-lane.sh` checks `$JOB/m4/STOP`; `go3.sh` checks `$JOB/STOP`.
- `codex-lane.sh` reads no per-job stop file. `stop PROJECT` does not stop a Codex
  lane; only `stop-all` does.
- The `.off` files (`m4-lanes.off`, `codex-lanes.off`, `claude-plan.off`) belong to
  the lane scripts. This wrapper never writes them.

Projects: `bandduder`, `bands`, `andrea-nano`. ConsoleIQ, AdoptIQ, TACTrack and Cisco
are refused by name.

The wrapper refuses symlinks in paths to switches and request destinations under
`HOME`, including the project's `m4` directory. It opens each destination directory
before changing any flag, creates files exclusively and removes flags relative to
the open directory. A link cannot redirect a stop or resume into another job.

## Process safety

A process is a lane worker only when the lane script is the executable itself or the
script an interpreter is running (`go3.sh`, `m4-lane.sh`, `minimax-code`,
`codex-lane.sh`, `codex-lanes/run-lane.sh`), and `/proc/<pid>/exe` is that script or an
interpreter. The script must immediately follow the interpreter or its `--` separator.
The wrapper skips processes with other interpreter options. In
`python3 -W go3.sh unrelated.py`, the lane name is an option value. Editors and searches such as
`vim go3.sh` and `grep minimax-code` are also excluded.

A process is never signaled when its command line contains `openclaw`, `andrea_health`,
`andrea-health`, `systemd` or `sshd`, when it is PID 1, when its command line, start
time or executable cannot be read, or when it is this process or one of its parents. So a
control asked for from inside a lane never stops that lane's own launcher.

Each `stop-all` step records the worker's PID, argument vector and start time. Before
rechecking the arguments, start time and worker protections, the wrapper opens a
Linux PID file descriptor. It sends SIGTERM only through that descriptor, so a
replacement process cannot receive the signal if the worker exits after the check.
If PID descriptors are unavailable or verification fails, the kill switch remains
active and the wrapper reports skipped signals.

## Requests for the planner

Pause, start, resume and prioritize write one file each:
`~/work/state/andrea-lane-control/requests/<time>-<action>-<project>.json`, mode 0600.

```json
{"id": "20261226-131500-pause-bands", "action": "pause", "project": "bands",
 "priority": null, "status": "pending", "source": "andrea-nano",
 "requested_at": "2026-12-26T13:15:00-06:00", "confirmed": null}
```

Nothing acts on a request by itself. A planner reads the directory (or runs
`andrea-lane-control requests`), acts, and is responsible for marking it handled.
`status` counts the requests; it does not know whether any were acted on.

## Not done here

- The live OpenClaw skill and config are unchanged. See `WIRING.md`.
- No planner reads these requests yet.
- `start` is a request only. The real launcher is still `jarvis-ctl start`, which
  checks server capacity and model choice; this wrapper does not duplicate it.
