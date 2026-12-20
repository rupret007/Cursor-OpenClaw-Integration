# Guardrails

Every bug, CI failure, regression, or review catch adds a permanent lint rule, type or schema boundary, or CI invariant test in the same pull request. The guardrail stays in the tree after the incident is closed, so the same failure cannot return unnoticed.

| ID | Failure class | Incident | Guardrail | Test/CI location |
| --- | --- | --- | --- | --- |
| GR-001 | Misrouted local tool | Everyday local tool lookups (Dallas weather) misclassified as model turns and blocked by missing quota evidence | Dallas weather uses a deterministic token classifier and the local National Weather Service lookup. Missing quota evidence must not block that path. Real bobserver model turns still fail closed when quota evidence is missing, exhausted, or a paid fallback. | `tests/first_officer/dallas-weather-quota.test.mjs`, loaded by `tests/first_officer/segment1.test.mjs` in `.github/workflows/pull-request-integration.yml` job `first-officer-segment1` |
| GR-000a | Paid route / quota | Model calls without current subscription evidence | `assessQuotaEvidence`, `readQuotaEvidence`, and `approveModelRequest` fail closed on missing, stale, exhausted, unreadable, or paid-fallback evidence before a model call. | `tests/first_officer/continuity.test.mjs` |
| GR-000b | Local forecast integrity | Stale or invented Dallas forecast | The Dallas lookup uses the fixed NWS grid, Central dates, and rejects stale data. Chat content is not sent upstream. | `tests/first_officer/segment1.test.mjs` |
| GR-000c | Intent false positive | Rain-check, wind-down, and similar idioms treated as weather | Weather needs a weather frame. Idioms and condition words without context are not weather. | `tests/test_intent_classifier.py` |
| GR-013 | Round 13 memory isolation | Sync ignored the current turn and could trust stale identity metadata | Rank selected notes against the turn, require matching channel bindings for Telegram and iMessage, and charge refused notes against the cap. | `tests/test_memory_retrieval_ranking.py`, `tests/test_memory_cross_channel_isolation.py` |
