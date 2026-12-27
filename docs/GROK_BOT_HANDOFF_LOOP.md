# Grok Bot handoff loop

`grokbot-send` is one-way: it posts one approved outbox plan and nothing brings
Grok Bot's status or result back. `scripts/grokbot_handoff_loop.py` adds the
return half locally.

## Commands

Put `--test-mode` before the subcommand. For every test command, set
`GROKBOT_INBOX_DIR` to a separate temporary directory outside the production
inbox. Missing, blank or overlapping paths are refused before reading or
writing records or calling the sender. Use a loopback hook and temporary
sender state for test handoffs. Production ignores these overrides.

```sh
# 1. Hand off one approved outbox plan (runs grokbot-send unchanged)
python3 scripts/grokbot_handoff_loop.py handoff ~/work/setup/jarvis/outbox/plan.json

# 2. Record Grok Bot's reply for that handoff id (run by Grok Bot's side or by Jeff)
python3 scripts/grokbot_handoff_loop.py reply --id <id> --status done --result "<text>"

# 3. Show Jeff the short reply text
python3 scripts/grokbot_handoff_loop.py status
python3 scripts/grokbot_handoff_loop.py status --id <id>
```

Statuses are `queued`, `working`, `done`, `blocked`. The handoff id is the
plan's `id`, the same value `grokbot-send` already sends as `X-Jarvis-Plan-Id`.

## Inbox

`~/work/setup/jarvis/grokbot-inbox/` (new directory, new files only), one
mode-600 JSON file per handoff id:

```json
{
  "id": "plan-a",
  "task": "Fix the sample formatter",
  "created_at": "2026-12-26T13:20:00",
  "replies": [{"status": "done", "result": "Patched and tested locally", "at": "..."}]
}
```

Inbox text is untrusted data: it is stored as text, stripped of control
characters, capped at 600 characters, and never executed. The reader labels
every result "from Grok Bot, unverified". Before a record is accepted or
shown, every field is validated (id, text types, timestamps, and a reply
sequence of at most one `working` note followed by at most one final reply);
anything else fails closed. Stored text is sanitized and capped again on the
way to the screen.

## What is refused

- `grokbot-send` is never edited or bypassed. Its 4/day cap, shared-week gate,
  mode-600 hook file and fail-closed state handling still decide whether
  anything is posted. A refusal is passed through with its exit code and
  nothing is recorded.
- An unknown handoff id is refused.
- A handoff takes at most one `working` note and then one final reply
  (`done` or `blocked`). A second `working`, a second final reply, or any
  reply after a final one is refused as a duplicate.
- A second handoff of an id already in the inbox is refused before anything
  is sent. The wrapper holds the inbox lock while reading the plan, checking
  the id, sending and recording. The sender reads a private temporary copy
  of those exact bytes, so replacing the outbox file cannot change the task.
- A successful send must report `sent` and the same `id`. If confirmation is
  missing or mismatched, the wrapper exits with code 4 and records nothing.
  Check the sender's history before retrying because the post may have succeeded.
- A corrupt inbox file fails closed.

A handoff is never approval to send, post or spend.

## Offline check

Run `python3 -B -m unittest discover -s tests -p test_grokbot_handoff_loop.py`.
The tests use a temporary home, state and inbox, and a loopback HTTP server.
They exercise the installed `~/work/setup/tools/grokbot-send` in test mode
when present. Otherwise a fixture simulates its responses, so the tests
verify how the wrapper handles refusals. Only a run with the installed
sender verifies the sender's own guards.
