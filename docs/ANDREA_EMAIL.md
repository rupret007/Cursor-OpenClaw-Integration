# Andrea Nano email review

**Staged only, off by default.** In the verified private Telegram DM, Jeff can
search a local header index, ask Andrea for a draft and approve its exact wording
and recipient. Approval ends the review. There is no mail delivery code, provider
draft, outbox or write credential.

## Example private conversation

1. Jeff asks `Search my email for rehearsal`. Andrea shows up to five matching
   dates, senders and subjects, plus a count for protected matches. Blank
   subjects appear as “(no subject)”. Andrea reports how many matches she
   skipped if their headers are too long or unsafe to display. The index can
   be out of date. Search never matches bodies, snippets or attachments.
2. Jeff asks `Draft an email to pat@example.invalid about Rehearsal: Ask if Friday works.`
   The address and subject come from that request. Only the subject and writing
   instructions go to the existing quota-checked private prose renderer.
3. The relay displays a single plain text preview such as

   ```text
   Draft only
   Reply “approve email” to this message to approve the wording and recipient. Nothing will be sent.

   To: pat@example.invalid
   Subject: Rehearsal

   Hi Pat,

   Does Friday work for you?
   ```

4. Jeff replies directly to that message with `approve email`. A match returns
   “Draft approved. Nothing was sent.” For edits, ask for a new draft in full.

The [relay](../first-officer/text_turns.py) requires an exact private delivery
echo. The [review](../first-officer/andrea_email.py) holds a digest of the entire
card and message IDs in memory. The [inbox](../first-officer/standby_telegram.py)
verifies the original owner update and the bot, chat, ID and digest of the
replied-to text. It clears the reply digest on completion. Missing reply text,
an edit, a different recipient, a stale or repeated approval, another turn,
a restart or 15 minutes passing all require fresh review. No reusable approval
or draft body is saved by the review.

## Unapplied host changes

Only for a separately approved **non-isolated private read relay** with its
existing single-owner checks, private state, audit seal, approved subscription
and model route. Keep the isolated pilot and write-capable relay unchanged.
Neither accepts this flag. No change to the live gateway is part of this work.

- Stage the reviewed Python relay including `andrea_email.py` and the matching
  [private renderer](../first-officer/segment1/model-router.mjs) together.
  [The relay environment diff](../skills/andrea_email/relay.env.diff) adds
  only `ANDREA_EMAIL_DRAFTS=1`. Keep reads restricted and writes disabled.
  Confirm that the existing poller passes both `message` and `edited_message`
  updates to the relay. Owner media and edits to the request or pending
  approval invalidate the review without queuing captions or edits as commands.
- For search, the host supplies `email-metadata.json` in `ANDREA_TEXT_STATE`.
  Use an owner-only regular file in the private directory, at most 1 MiB.
  Use single-line header strings or indent folded continuations with a space
  or tab. A missing or null subject is treated as blank. Other line breaks
  invalidate the index. Populate only authorized headers and mark all ConsoleIQ rows with
  `"project": "ConsoleIQ"`. No exporter, mailbox login or background sync
  runs here. A missing or invalid index leaves drafting independent.
  A synthetic file for owner 7 looks like this.

  ```json
  {"owner":7,"messages":[{"from":"Pat <pat@example.invalid>","subject":"Rehearsal","date":"2026-12-26"}]}
  ```

- Stage the [skill text](../skills/andrea_email/SKILL.md) only for the private
  owner and merge [this entry](../skills/andrea_email/openclaw.merge.json) into
  the existing skills map. Preserve other entries, `tools.deny`, exec approvals
  and sender restrictions. The skill explains the commands. Only the relay
  can display or approve a card. Leave disabled if the prerequisites are absent.
  Remove the flag and skill entry to disable review.

## Offline proof

```sh
python3 -m pytest -q tests/first_officer/test_andrea_email.py
node --test --test-name-pattern='private email' tests/first_officer/segment1.test.mjs
```

These checks use synthetic updates, a temporary index and inbox, fake prose
and local receipt echoes. They require no messaging service or network.
