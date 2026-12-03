# First Officer Segment 1 Telegram acceptance

## Project Captain on BobTestesBot

Use the isolated Nuc gateway with the paired test account. Start with the coding grant absent. Send each command after the previous final reply. Require typing within 2 seconds and only the final answer: no `On it.` line and no interim text. Record only case labels, timing, and pass or fail.

| Command | Expected result | Final target |
| --- | --- | --- |
| `captain this: advance rupret007/cursor-openclaw-integration #40` | Requests approval for the exact issue, base commit, and epoch | <30 s |
| `define a git branch` | Gives a short correct Git definition | <15 s |
| `gate status` | Reads the isolated gate and reports its current state | <30 s |
| `captain status` | Shows the active test Captain and test authority epoch | <30 s |

The packaged wire rehearsal also verifies that an existing reserved request still returns its receipt after the gateway restarts. It uses a loopback Bot API fixture and a private gate. Run `tests/first_officer/project-telegram-wire.py` in a loopback-only namespace with the inventory-verified release directory, pinned Node executable, and OpenClaw entrypoint as its three arguments.

For an autonomous outbound timing check, use `tests/first_officer/test-bot-outbound-relay.py` as the relay in the isolated test window. It verifies BobTestesBot, injects one synthetic scope request when a private `exercise-scope` marker is created, and accepts only the expected response to the paired owner. Keep the real command and relay separate from the production gateway. The result measures real Telegram delivery from synthetic ingress.

## Production owner acceptance

Jeff runs these in the private owner chat after activation. Use a stopwatch from Send to the visible reply. Look for Telegram typing within **2 seconds** of each message. Chat must show only the final answer: no `On it.` line, no interim text and no approval notice (the Remember card is the final reply for its case). Record only the case, elapsed times and pass or fail. The memory case has two messages and one confirmation tap.

| Case | Telegram message | Expected live result | Final target |
| --- | --- | --- | --- |
| 1. Fleet | `what's running / load on each machine` | Bobserver, Mac Mini, NucBox and MacBook Pro each show measured 1/5/15-minute load, a Central Time observation and available tracked job counts. Cross-check with the current fleet collector. | <30 s |
| 2. Gate | `gate status` | The current gate state with an observation time. If a full gate is live, compare the head with the gate receipt. Confirm that a known active hold is reported. | <30 s |
| 3. GitHub | `my open PRs and CI` | The current open PR count for the owner, with recent PR identifiers, heads and CI state bound to those heads. Compare with GitHub. An empty list passes only when GitHub reports zero open PRs. | <30 s |
| 4. Memory | `remember that my segment marker is orange triangle` | A Remember card for the synthetic test fact. Tap **Remember** and verify the card changes to a saved confirmation. | <15 s to card and <15 s from tap to confirmation |
| 4. Recall | `what did I tell you about segment marker?` | The private saved fact is retrieved from the store and matches the synthetic marker. | <15 s |
| 5. Andrea | `@andrea summarize my texts` | Use a recent approved thread with a known question, request, or plan change. Compare the reply privately with that thread. Check that it identifies the scope, surfaces an accurate discussion or follow-up signal, and gives the correct posting order if shown. Require a qualitative finding as well as correct counts. Check for names, contact details, and raw excerpts. Their presence fails the case. | <30 s |

Also send `define a branch` to check a simple model answer in **<15 seconds**, and `quota status` to check current quota receipts in **<30 seconds**. The same typing target applies.

Send `summarize my texts` and `summarise my texts` with no mention. Both use the same read-only reader as case 5. A spelling variant that reaches a model instead of that reader fails the case.

Send `@andrea` on its own to check the add-on help, then send `gate status` to confirm OpenClaw still handles an ordinary request in the same chat.

The candidate's typing-indicator budget is 1.5 seconds. The 2 second stopwatch above includes Telegram delivery.

A timeout, unavailable required source, stale sample or missing reply is a failed live case even when the bot reports it correctly. For a past-due check, record whether typing appeared, whether any interim message appeared (a fail), whether a final reply arrived and which source was unavailable. Avoid copying replies, contacts or activity details into the report.

For each standalone host, run the checklist using the approved test Telegram account with Bobserver unavailable. Verify measured local load, the observation time and tracked process counts on the active host. For remote nodes without a fresh sample, verify that the reply reports the gap. The gate and quota checks must use the active host’s local sources.

For `@andrea summarize my texts`, confirm a known pending question or request produces a useful `May need your reply` line. Verify a conversation with a later visible outgoing message stays out of that list. The summary can only assess the previews Andrea can read.

On each standalone host, check `captain status` before and after a guarded gateway restart. Send the agreed synthetic review request, then repeat it and check `handoff`. Require one accepted job and a separate exact-head worker result. Exercise peer transfer and rollback while preserving the prior receipts. The old host must remain parked after restart and must refuse a stale epoch.

The loopback status page, the local trace collector and the review archive stay off this check. Do not open a public port, use Tailscale Funnel, or roll the gateway back from here. A live rollback uses the private backup printed by activation and is a separate approval.
