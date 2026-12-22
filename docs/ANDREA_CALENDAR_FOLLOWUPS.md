# Private calendar follow-ups

The Sync reader accepts structured time windows. CalendarFollowup adds a short-lived way to finish a missing date. This is a library contract for an isolated host. It is not registered as an OpenClaw tool or enabled on Telegram. An injected clock must be timezone-aware. Existing callers that omit the clock still use the reader's current time.

## Host contract

1. Keep one instance per verified private session in a single process. Resolve the principal, account, channel, private session, unique question ID, permission revision and saved IANA zone outside the model. The current callback must check the actual inbound reply link and current grant each time. Return None on a mismatch, STOP, missing authority or failed verification. Change the revision on revocation and regrant. Never reconstruct pending questions from a transcript.
2. Deduplicate inbound updates before calling ask. Supply only a structured morning or afternoon period when the date is missing. Return the clarification to the same session. A new ask supersedes pending and in-flight work. An unrelated turn must invalidate the linked question. Use the existing schedule reader directly for complete, authorized windows.
3. Pass only today or tomorrow to answer with a read-only store and an aware host clock. The pending question is consumed before lookup, including when a read fails. Discard on denial, changed scope, backwards clock, five elapsed minutes, local date change or restart. A missing result needs fresh context. Never replay the previous read or expose exception details.
4. Check authorization and the question link again at delivery. Preserve provider coverage warnings even with known reminders. Never claim a partial calendar proves availability. No send permission follows from this read.

No durable deduplication across processes is provided. A future transport must prove update deduplication, binding, final delivery checks and restart behavior independently. This does not change existing permissions, storage, routes or launch configuration.

## Verification and recovery

Run `python -m pytest -q tests/test_calendar_continuity.py tests/test_calendar_unavailable.py tests/test_schedule_and_control_routing.py tests/test_guardrails_registry.py` on Linux with synthetic state. The suite covers competing replies, overlapping questions, DST, partial coverage and cross-session denial. See GR-022i.

To roll back, revert the reviewed change through CI. No data migration, service restart or secret change is needed for this source-only release.
