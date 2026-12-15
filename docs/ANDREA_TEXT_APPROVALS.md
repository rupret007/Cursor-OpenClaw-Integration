# Private iMessage approvals

[Flow diagram in Paper](https://app.paper.design/file/01M9X3074N96Q09YJ9GF4YQDDD)

| Capability | Verified boundary | Remaining work |
| --- | --- | --- |
| Find a chat | Andrea_NanoBot has Contacts resolution and thread lookup | Restrict to exact matches, disambiguate and enforce approved scope |
| Read a chat | Existing gateway can read bounded summaries | Wire the last 30 messages and author names through the scoped Mac bridge |
| Draft | Local ledger binds recipient and exact signed text to a Telegram receipt | Generate from thread context and register the actual Telegram presentation |
| Approve | Synthetic private-owner tests cover expiry, replay, decline and replacement | Verify real Telegram input on the owner account |
| Send and verify | Injected transport proves one attempt and exact outgoing message matching | Integrate the Mac message-action engine and test with a self-thread |
| Audit | Existing First Officer chain records authorization time, chat hash, exact text hash and approval ID | Verify against the deployed audit root before activation |

## Contract

The adapter supplies the trusted private Telegram message and the configured owner. Never accept owner identity or approval data from the model or the thread. Supply the canonical BlueBubbles chat identifier and the human-readable destination separately. Show the exact card as plain text. Call `presented` only after a successful Telegram receipt for this owner, with the actual returned message ID and visible text. A new request supersedes the previous draft. For an edit or “send as me”, show a replacement and wait for a new “send”.

A draft expires 15 minutes after preparation. The local SQLite transaction consumes it before writing the audit entry. A crash or audit failure cannot make the same approval available again. An audit entry proves authorization to attempt delivery, not a successful send. The Mac must independently enforce the deadline and one-use approval ID before provider access. The local confirmation loop requires the same chat, provider GUID, outbound direction and exact text. After 60 seconds report “not confirmed”. Never reissue an ambiguous send.

## Offline verification

Run `python3 -m pytest -q tests/first_officer/test_text_approvals.py tests/first_officer/test_text_bridge.py tests/first_officer/test_cycle.py` on Linux. Tests use a private temporary directory and a fake transport. No credentials, Telegram API calls or real sends are needed.

## Release boundary

This module has no live entry point. It must stay disconnected until the bridge, Telegram adapter and rollback rehearsal are complete and Jeff authorizes installation. Before writing the first send entry, upgrade every reader of the First Officer audit chain to understand the new action. Keep the updated audit reader available on rollback. Never truncate the journal or restore an earlier approval database to retry an attempt.


## Mini connection and health

Pair with Andrea_NanoBot PRs 61–63. On bobserver use the service's private environment, never command-line values. Set ANDREA_BRIDGE_BIND to bobserver's numeric Tailscale address and ANDREA_BRIDGE_PEER to the Mini's address, the reverse of the Mac settings. The Linux client binds to tailscale0 and uses TCP 38741. Provision ANDREA_BRIDGE_KEY separately from ANDREA_TEXT_APPROVAL_KEY through a secure administrator channel. Each is an independent 32-byte random value represented as lowercase hex. Omit the approval key for initial read checks. Keep both out of agent and tool environments.

After installation approval, run `python3 first-officer/text_bridge.py` as the service user with ANDREA_BRIDGE_ENABLED set to 1 and ANDREA_TEXT_OWNER set to the paired owner in the private service configuration. The probe sends only signed health and reports connectivity and whether writes are configured. Time skew beyond 30 seconds fails authentication. Check the Mac's local BlueBubbles health separately. Disable the bridge on both hosts on failure. Do not retry a send or roll back approval records.

## Jeff's live check after approval

1. Restrict both chat lists to your own self-thread. Verify the signed probe reports read-only. Ask Andrea for the last messages there. Confirm the names and order.
2. Ask for a good morning draft. Check the destination, exact wording and signature. Decline it, then say “send”. Check Messages for zero deliveries.
3. Ask for another draft and change its wording. Reply “send” to the old card. Verify nothing arrives. Let the replacement expire for 15 minutes and check that “send” still does nothing.
4. After explicitly enabling the self-thread test, request a fresh draft, approve once with “send”, and compare the one outgoing bubble to the card. Check the audit record. Repeat “send” and verify there is no second bubble. A “not confirmed” result requires manual inspection before any new draft.
5. Request a new draft with “send as me”. Verify the signature disappears and that this alone sends nothing. Cancel it. Disable writes if any check fails.
