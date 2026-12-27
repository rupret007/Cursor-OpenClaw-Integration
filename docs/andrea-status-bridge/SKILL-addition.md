# Prepared skill text for `jarvis-projects` (NOT applied)

Owner-approved step: append this section to
`~/.openclaw/workspace/skills/jarvis-projects/SKILL.md` on bobserver.
Nothing here has been applied; the live skill and config are unchanged.

Before applying: install `bin/andrea-status` from this repository at a fixed
path and replace `@@ANDREA_STATUS@@` below with that absolute path. The file
must be readable and executable by the gateway user. Do not point it at a
worktree that is expected to move.

```markdown
## Status (read-only, no approval needed)
- status | lanes | prs | health | usage -> @@ANDREA_STATUS@@ [topic]
- Run it with no shell and no extra arguments. It only reads. Reply with its output as is.
- It prints one short block per topic with every time in CT and marks old readings "stale".
  Do not add your own numbers, do not smooth over a stale label, do not call jarvis-ctl yourself
  for a status question.
- ConsoleIQ, AdoptIQ, TACTrack and Cisco: counts only. Never add worker state, item text,
  pull request numbers or titles for them.
- If a block says "Not available right now" or "no reading", say so; do not guess.
- This command is the only status route. Anything that starts, stops, adds, plans, sends or
  merges still needs Jeff's explicit go in his own message.
```
