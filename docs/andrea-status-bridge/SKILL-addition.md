# Prepared skill text for `jarvis-projects` (NOT applied)

Owner-approved step: append this section to
`~/.openclaw/workspace/skills/jarvis-projects/SKILL.md` on bobserver.
Nothing here has been applied; the live skill and config are unchanged.

```markdown
## Status (read-only, no approval needed)
- status | lanes | prs | health | usage -> /home/rupret007/work/andrea-nano-1226/Cursor-OpenClaw-Integration/bin/andrea-status [topic]
- Run it with no shell and no extra arguments. It only reads. Reply with its output as is.
- It prints one short block per topic with every time in CT and marks old readings "stale".
  Do not add your own numbers, do not smooth over a stale label, do not call jarvis-ctl yourself
  for a status question.
- ConsoleIQ, AdoptIQ, TACTrack and Cisco: counts and running/stopped only. Never add item text
  or pull request titles for them.
- If a block says "Not available right now", say so; do not guess.
- This command is the only status route. Anything that starts, stops, adds, plans, sends or
  merges still needs Jeff's explicit go in his own message.
```
