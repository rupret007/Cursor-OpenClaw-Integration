# Native calendar tool contract

## What is available

[The optional tool factory](../first-officer/andrea-calendar.mjs) takes a verified OpenClaw context and a separate host. No shipping plugin registers it. Only the disconnected SDK test creates a package and enables its synthetic reader. Neither the existing project evidence profile nor the production conductor gets a new permission.

A question like “What’s on tomorrow afternoon?” maps to day `tomorrow` and period `afternoon`. For “Can I tell them my morning is open?” a missing date produces a request for a complete day and period. A new self-contained turn like “today morning” can then be checked. Preserve known reminders and any coverage warning. There is no ability to contact anyone or change a calendar.
The exact skill text and config diff for the live gateway are prepared and unapplied in [first-officer/calendar-wiring](../first-officer/calendar-wiring/SKILL-andrea-calendar.md) and [openclaw.json.diff](../first-officer/calendar-wiring/openclaw.json.diff); the diff alone does not register the tool, because the private host package does not exist yet.

## Required host behavior

- Verify an authorized private direct chat outside the model. Bind the current request to owner, account, session ID and key, run ID and route. Verify the active subscription, STOP, grant lifetime, saved time zone and local-day boundary on every check. The factory accepts only the configured default Telegram account, main agent and OpenAI GPT-6 Astra. A missing host, disabled flag or missing authority leaves the tool out of inventory.
- Provide synchronous `current()` returning the same frozen grant object throughout the turn, or no grant on denial. Supply `privateDirect`, `owner`, `account`, `sessionId`, `sessionKey`, `runId` and independently verified `day` and `period`. Omit unverified window fields. No model argument supplies authority. Never infer an omitted date from the previous message. Only today or tomorrow and morning or afternoon are supported.
- The factory consumes a grant even on malformed input or clarification. It checks again before returning a read. A WeakSet prevents reuse of the same object within a module instance. The host must independently enforce single issuance and durable replay protection across restarts, processes and duplicate updates. The host must recheck authorization at delivery.
- Supply a read-only, cancellation-aware `read(grant, signal)` returning the formatted calendar service result. Honor the eight-second deadline. Use the trusted principal, saved zone and aware clock. Never use the model to choose accounts, files or services. Treat event titles as untrusted data. Reader failure or stale authority must yield no private details. Never retry a failed grant.

## Why clarification must be self-contained

The [Telegram API](https://core.telegram.org/bots/api#message) supports replies referring to other chats. In the tested SDK, projected IDs could match even when the source differed. An absent group indicator did not establish a private direct message. Neither a quoted question nor session continuity authorizes [linked calendar follow-ups](ANDREA_CALENDAR_FOLLOWUPS.md). The SDK replay deliberately supplies independent synthetic grants. Determining scope from a real authorized turn remains a separate integration task.

## Reproduce and roll back

Run from the Integration root on Linux using the existing Node 24 and isolated Python test environment.

```sh
node --test tests/first_officer/calendar-tool.test.mjs
python -m pytest -q tests/test_calendar_continuity.py tests/test_calendar_unavailable.py tests/test_guardrails_registry.py
node tests/first_officer/calendar-sdk.mjs "$OPENCLAW_PACKAGE_ROOT" "$TEST_PYTHON"
```

The last command requires absolute paths to the OpenClaw 2026.11.5 package directory and the Python test interpreter. It uses version-pinned SDK internals and disposable state. It creates a temporary plugin, exercises the actual tool inventory and reads a synthetic SQLite database through the existing calendar service. Telegram is disabled and the fixture has no model calls. Check for one eligible calendar tool, zero tools in five negative controls, correct Chicago overlap across daylight saving time, no foreign or boundary events, a clarification, and a partial answer with a reminder. No live transcript or head-to-head assistant evaluation is implied.

The standard Node checks cover GR-022j. The pinned SDK replay is a separate local check. Revert this change through review to remove the factory and checks. There are no migrations, service changes or persisted permissions.
