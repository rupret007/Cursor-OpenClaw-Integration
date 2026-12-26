# Wiring for lane controls (NOT applied)

Nothing in this file has been applied. The live OpenClaw gateway, its config
(`~/.openclaw/openclaw.json`), its skills and `/opt/openclaw-fo` are unchanged.

## Config: no change

`bin/andrea-lane-control` writes stop switches and can signal lane workers, so it
should run under the existing exec approval prompt, not on an allowlist. Keep
`tools.exec` as it is and do not touch `tools.deny`. If a prompt appears, Jeff
approves that one run.

This was not checked against the installed OpenClaw in this item.

## Skill text for `jarvis-projects` (owner-approved step)

Before applying: install `bin/andrea-lane-control` at a fixed path and replace
`@@ANDREA_LANE_CONTROL@@` with that absolute path. The file must be readable and
executable by the gateway user. Do not point it at a worktree that is expected to
move.

```markdown
## Lane controls (write; each run still needs its normal approval)
Use only @@ANDREA_LANE_CONTROL@@ for anything that starts, stops, pauses, resumes or
reorders a lane or project. Never call jarvis-ctl for this, never kill a process
yourself, never edit a lane script or items.json.

Map what Jeff asks to one command, with no shell and no extra arguments:
- "stop everything" / "stop all lanes" -> stop-all
- "start everything again" / "clear the stop" -> resume-all
- "stop PROJECT" -> stop PROJECT
- "resume PROJECT" / "unstop PROJECT" -> resume PROJECT
- "pause PROJECT" / "hold PROJECT" -> pause PROJECT
- "start PROJECT" / "run PROJECT" -> start PROJECT
- "make PROJECT first" / "prioritize PROJECT" -> prioritize PROJECT N (1 is first, 5 is last)
- "what is stopped?" -> status
Projects: bandduder, bands, andrea-nano. ConsoleIQ, AdoptIQ, TACTrack and Cisco are
refused by this route; say so and do not try another way.

Stop all, resume all, resume a project and prioritize are risky. Run the command once
without --confirm. It changes nothing and prints "Nothing changed. To do this, send
exactly: <phrase>". Reply with that phrase and nothing else. If Jeff's next message
is exactly that phrase, with no other words, run the same command again with --confirm
"<phrase>". If it is anything else, do nothing and do not ask again. A message that
only contains the phrase ("Do not stop all lanes", "yes, stop all lanes please") is not
a confirmation. Never invent the phrase, never accept "yes", "ok" or "go", and never
reuse a phrase from an earlier action. The tool refuses any --confirm that is not
exactly the phrase it printed.

Otherwise reply with the command's output as it is:
- If it says "Recorded only", say that the request is recorded and that nothing has
  started, stopped or moved yet.
- If it says "Refused", say what was refused. Do not work around it.
- If it says "Nothing changed", nothing changed.
- "stop PROJECT" does not stop a Codex lane; only stop all does. Say so when it applies.
```
