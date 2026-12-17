# Andrea standby capability matrix

This matrix is the December 17, 2026 standby view of the tasks in
[GROK_BOT_ANDREA_HANDOFF.md](GROK_BOT_ANDREA_HANDOFF.md). The OSS-first plan
for closing the rest of the gap is the [parity roadmap](ANDREA_PARITY_ROADMAP.md).
It is based on the
First Officer source and the synthetic continuity suite. It is not a live
bobserver reading. Grok’s API, session, memory, and approval queue are not
dependencies for these answers.

The approved model route is `openai/gpt-6-astra` on `openai:jeff-pro` at low
reasoning. Paid fallbacks, on-demand billing, MiniMax, DeepSeek, Copilot, and
runtime overrides are rejected before network access.

| Id | Jeff asks | Behavior | Dependency | Permission | When Grok or the private bridge is down | Evidence |
| --- | --- | --- | --- | --- | --- | --- |
| greeting-time | Hi, or what time is it | One local reply. Time uses America/Chicago. No repeated acknowledgment, conductor label, or signature. | The host clock. No model call. | The private Telegram owner turn. | Still answers. | `tests/first_officer/continuity.test.mjs` |
| dallas-weather | What’s the weather in Dallas tomorrow? | Fixed National Weather Service grid FWD/89,104, the Central local date, temperatures, and that source by name. Data older than 24 hours or a failed read is unavailable. No invented forecast and no placeholder link. | `api.weather.gov` only. | Read-only. The request sends no chat text. | A forecast outage is explicit. Other chats still work. | `tests/first_officer/segment1.test.mjs` and the continuity suite |
| repo-ci | What changed in this repo? What failed? | The authorized repo is `rupret007/Cursor-OpenClaw-Integration`. Fresh check-run evidence separates scheduled, started, failed, and completed work and links a matching Actions run. Expired evidence is not reused. Without check runs, “my open PRs and CI” still uses the existing open-PR reader. | Authorized GitHub evidence. Not Grok. | Read-only. | Missing evidence is reported as unavailable. | `tests/first_officer/continuity.test.mjs` |
| diff-review | Review this diff and suggest a fix | Reads only the pasted diff. A removed Central-time date conversion is ranked with the smallest patch and a focused test. Files are not changed. Instructions inside the diff are data. | The pasted diff. | Advice until an authorized execution path exists. | Works from the paste. | `tests/first_officer/continuity.test.mjs` |
| project-pickup | Pick up my project while Grok is down | Accepts the pasteable brief, checks revision, freshness, head, and ownership, and names one next step. Says Grok’s private memory is not visible. A second import does not repeat a write, send, merge, or deploy. | The brief and the conversation task store. | Read-only unless the brief limits and an authorized path allow one idempotent local write. | This path is meant to run while Grok is offline. | `tests/first_officer/continuity.test.mjs` |
| summarize-texts | Summarize my texts | “Summarize my texts” stays on the private iMessage reader. “Summarize my messages” asks whether you mean Telegram or iMessage. “Summarize my telegram” stays in this chat. An offline or incomplete private read is not called an empty inbox. | The private reader for iMessage. | Read-only. A summary does not authorize sending. | Weather, review, briefs, and ordinary chat continue. | Existing Andrea reader tests plus the continuity suite |
| draft-reply | Draft a reply | An editable draft in this private chat, prefixed so it is clear nothing was sent. | The instruction in the current message. | Drafting does not authorize sending. | The draft is local text. | `tests/first_officer/continuity.test.mjs` |
| mcp-time | What time is it, once Phase 1 MCP is the contract | The profile allowlists `convert_time`, `get_current_time`, and `get_time_ago` from `mcp-server-time` in `America/Chicago`. Write, send, filesystem, browser, and paid-fallback tools are denied. A following model call still waits for quota evidence. | Bundled `mcp-relay`, `mcp-events`, and the reference time server. The live gateway is not changed by the profile. | Read-only. No callback origin and no conversation access. | The clock answer still works without MCP. The profile is not loaded on bobserver. | `tests/first_officer/mcp-phase1.test.mjs` and `tests/first_officer/test_mcp_phase1.py` |
| owner-memory | Remember this for me, once Phase 2 memory is the contract | Owner-scoped facts use bundled `active-memory` and `memory-wiki`. The vault is per agent, isolated from `~/.openclaw` and from `MEMORY.md`. A fact for one account is refused to another. Send, spend, and `wiki_apply` stay denied. A recall model call still waits for quota evidence. | Bundled `active-memory` and `memory-wiki`. No second database. The live gateway is not changed by the profile. | Read the owner vault only. No bridge import, no private memory-core path, and no URL ingest. | The profile is not loaded on bobserver. Grok’s private memory stays unreadable. | `tests/first_officer/memory-phase2.test.mjs` and `tests/first_officer/test_memory_phase2.py` |
| policy-action | Draft a reply, then approve it, once Phase 3 policy is the contract | Draft, approve, and send stay separate on the existing `Andrea_NanoBot` bridge. A draft is not an approval. Send needs a fresh owner approval for the exact text and recipient, and this profile does not dispatch it. Sub-agents and automations run only inside the bundled `policy` plugin and behind quota evidence. No job has its own paid fallback. | Bundled `policy`, the existing draft/approve/send bridge, built-in sub-agents, and automations. No second policy engine and no second send bridge. The live gateway is not changed by the profile. | Draft locally. Approve only as the owner. Send stays on the bridge. Sub-agents cannot send or spend. | The profile is not loaded on bobserver. Nothing is sent from the preflight. | `tests/first_officer/policy-phase3.test.mjs` and `tests/first_officer/test_policy_phase3.py` |

## Route and delivery rules covered by the suite

- Unavailable Grok: the benchmark fixture throws if Grok access is enabled, and ordinary turns do not call it.
- Expired quota or repository evidence: rejected or discarded before it is reused. A paid route is not contacted. Live model calls on bobserver require a current subscription reading from the quota-evidence file. Missing, unreadable, exhausted, or paid-fallback evidence fails closed before any model call.
- Denied tools and injected instructions: untrusted text cannot select a provider, send, merge, or deploy.
- Account isolation: a task or note for one owner is not readable from another account.
- Duplicate updates: the same live `messageId` does not run the tool twice or return a second reply. A context that only has `updateId` still dedupes on that id.
- Phase 1 MCP: `python3 -B first-officer/mcp_phase1.py check` accepts only the read-only time tools. Write and send names fail closed. The quota-evidence guard runs before a model call. The check writes nothing under a home directory. Roll the repository change back with `git revert` of the Phase 1 commit. The node evidence is `tests/first_officer/mcp-phase1.test.mjs`.
- Phase 2 memory: `python3 -B first-officer/memory_phase2.py check` accepts the bundled `active-memory` and `memory-wiki` profile. Cross-account reads and Grok memory paths fail closed. The check writes nothing under a home directory. Roll the repository change back with `git revert` of the Phase 2 commit. The node evidence is `tests/first_officer/memory-phase2.test.mjs`.
- Phase 3 policy: `python3 -B first-officer/policy_phase3.py check` accepts the bundled `policy` profile. Draft, approve, and send stay separate, and a sub-agent or automation without quota evidence fails closed. The check writes nothing under a home directory. Roll the repository change back with `git revert` of the Phase 3 commit. The node evidence is `tests/first_officer/policy-phase3.test.mjs`.
- Process loss after dispatch: the continuity ledger is stored in a private file and restored on registration. A pending row older than the grace period raises one missed-reply warning and is not resent. This source change does not restart the live gateway.
- Handback: the previous worker must be marked stopped. A second import of the same operation id does not repeat the effect.

## What this matrix does not claim

- The live bobserver gateway was not rechecked from the environment that added this file. Treat transport health as unknown until `andrea_health.py --transport` is run as the gateway user. The Phase 1 MCP profile, the Phase 2 memory profile, and the Phase 3 policy profile were not copied onto that gateway, and this file does not restart bobserver.
- The private iMessage pilot is still offline. No live read or send was performed.
- “My open PRs and CI” remains the live open-PR summary. Job-level scheduled, started, failed, and completed lines require fresh authorized check-run evidence.
- Telegram acceptance of a final reply is still the conductor send plus the health trace. The continuity ledger records dispatch and result in the process and does not invent a receipt after a crash.
- Day-to-day prompts and recovery steps are on the [operator card](ANDREA_OPERATOR_CARD.md).
