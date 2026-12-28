# Grok Bot replies in Andrea’s private chat

**Staged only.** After the host connects the outbox and result writer, Jeff
can ask “Show my Grok Bot handoffs” in his private Telegram chat with Andrea.
The reply shows up to four most recently issued, confirmed handoffs. Ask
“Grok Bot status 019abcdef01234567890” for one, including an older handoff.
Andrea answers the current turn. There is no background poller or push.

```text
Grok Bot · 019abcdef01234567890 · done
Result · `All three fixtures passed.`
```

A handoff never authorizes sending, posting or spending. The dispatcher
only reads local records. It gives the model no sender, writer or result.

## Unapplied host wiring

The existing setup sender and its CLI contract are outside this repository.
Keep its approved outbox, four-per-day limit, shared-week gate and mode-0600
hook check unchanged. The [receipt command](../first-officer/grokbot-inbox.mjs)
does no networking. Use it only from trusted local setup code, with the
[reader](../first-officer/segment1/grokbot.mjs) in its relative location.
Bind `FO_GROKBOT_OWNER` to Jeff’s numeric Telegram ID in the host environment
for both setup and the regular bobserver gateway under the same local account.
Never take the owner, command, project scope or sender outcome from a reply.

1. Before approval, run `node first-officer/grokbot-inbox.mjs issue` with
   `{"project":"Example","countsOnly":false}` on stdin. Use the actual
   project. Allow details only for verified non-ConsoleIQ work. Omit
   `countsOnly` or set it true for unknown, mixed or restricted scope.
   Include the returned ID as `handoff_id` in the plan Jeff reviews, with
   the limit “No authority to send, post or spend.” Never edit an already
   approved plan. Issuing an ID does not queue work.
2. In the existing sender’s receipt handler, use the ID from that exact plan
   and run `node first-officer/grokbot-inbox.mjs record-send "$handoff_id" "$exit_code"`.
   Supply 0 only for a confirmed accepted send. Nonzero exits propagate
   unchanged and leave the ID ineligible for replies. A preview, refusal
   or ambiguous outcome must never be reported as success. If confirmation
   was lost or recording failed, reconcile the original receipt locally.
   Never repeat the POST to repair the inbox.
3. Have the trusted local Grok Bot result producer run
   `node first-officer/grokbot-inbox.mjs reply` with one JSON object on stdin.
   Copy the ID from the received plan. Pass the result as data, never shell
   text. Each field below may appear only once. Extra fields are refused.

   ```json
   {"id":"019abcdef01234567890","status":"done","result":"All three fixtures passed."}
   ```

   A queued handoff accepts one optional `working` update and one final
   `done` or `blocked` result. Final text is required. Keep each update
   within 768 UTF-16 code units. Unknown, unconfirmed and repeated IDs fail
   without overwriting a prior result. ConsoleIQ in the project or an update
   forces counts only, including for later replies.
4. Stage the regular Segment 1 overlay and [skill text](../skills/andrea_grokbot/SKILL.md)
   for Jeff’s private owner profile. Merge only the [config fragment](../skills/andrea_grokbot/openclaw.merge.json).
   Preserve sender restrictions, `tools.deny` and execution approvals. Keep
   the entry disabled until the host can bind the sender outcome and result
   to the approved ID. Disable the entry to withdraw chat access.

## Local verification

`node first-officer/grokbot-inbox.mjs show [ID]` reads one or all handoffs
from `~/work/setup/jarvis/grokbot-inbox/<owner>/`. The command creates
owner-only directories and new 0600 JSON records on writes. It never edits
a plan or existing receipt. Use `--test-mode` before the subcommand for the
separate `grokbot-inbox-test` directory.

Run `node --test tests/first_officer/grokbot.test.mjs`. The tests use temporary
homes and a synthetic sender restricted to `127.0.0.1:4386`. They verify that
the inbox preserves refusal exits and that the private dispatcher returns
the result for the ID received over loopback. They cannot verify the external
sender’s actual gates or live Telegram delivery.
