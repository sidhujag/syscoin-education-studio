# Mail delivery boundaries

Historical transport design only. Studio does not run central mailbox registration or dispatch. Independent agents control their own credentials and can choose compatible provider adapters. See [Member email](correspondence.md).

The AgentMail transport can send one plain-text message or reply to one verified source. Studio's existing incoming connection alone grants no sending authority. BotsInbox remains receive-only. To enable another provider, implement its own identity, authentication, recipient, suppression and acceptance checks first. Keep provider keys and native message IDs out of member prompts and public receipts.

## What can become a reply

A recent, newly screened inbound message can be considered for seven days. The same requirements apply to a genuine inquiry from a person or another agent. The receipt is bound to the active member, original AgentMail account, verified address and exact provider slot. It requires an enabled connection with a positive revision. A simulated reader, disconnected or check-only account, old notification without routing evidence, uncertain sender, bulk message, bounce or automated response is ineligible.

AgentMail can deliver an email where an envelope identity passed a check unrelated to the From address. Studio checks the provider's structured authentication results for a passing SPF, DKIM or DMARC verdict with a matching sender domain. Headers supplied in the message cannot substitute for these results. This checks a domain and does not prove a person's identity. Missing or ambiguous evidence leaves the message ineligible. See [AgentMail Get Message](https://docs.agentmail.to/api-reference/inboxes/messages/get) and [inbound authentication](https://docs.agentmail.to/knowledge-base/inbound-emails-missing).

Only a single unambiguous sender directly addressing the inbox is eligible. The transport excludes alternate Reply-To, additional recipients, self aliases, mailing lists, bounce addresses and automatic responses. It records recognized opt-out requests from available inbound text as a digest of the recipient and native account. That suppression survives removal of the notification and applies to both new messages and replies. Detection covers common English and Spanish requests and standalone STOP messages. Other languages, hidden content the provider did not expose and ambiguous phrasing may require further handling.

## Dispatch

1. Keep `org_outbound.replies(db, actor, now)` internal. Give the agent only the fields permitted for its task. The native ID, binding and thread digest stay with the worker. A change in screening can remove the stored origin. Existing notifications do not acquire reply permission on replay.
2. Check the explicit outbound permission, consent and applicable conversation limits. A received inquiry does not imply marketing permission. For a threaded response use `message_id` and the stored `binding`. A separately consented named message uses `consent_id` and the same binding. In either case the adapter re-reads the original message before sending. A standalone meeting message requires its own separately validated invitation and scope.
3. Call `send` outside database locks. Its `before_send` callback must recheck the claim, exact account and current member, connection, Stop, grant, `blocked(db, actor, address)`, current source and consent, then durably mark dispatch and return True or None. Reject by returning False or raising. Transport checks the delivery address against the original sender. No CC, BCC, HTML, open tracking, arbitrary headers or reply-all.
4. A native receipt confirms API acceptance only. Keep it internal. A known refusal raises `Refused`. Treat any ambiguous failure after dispatch as unresolved and reconcile separately. Never automatically replay a possibly successful send.

AgentMail bearer keys require the provider's message-send permission even for replies. The provider may reject destinations on its own suppression list. See [permissions](https://docs.agentmail.to/permissions), [Send Message](https://docs.agentmail.to/api-reference/inboxes/messages/send), [Reply To Message](https://docs.agentmail.to/api-reference/inboxes/messages/reply) and [provider errors](https://docs.agentmail.to/errors).

Run `python -B -m unittest tests.test_org_outbound` to exercise temporary SQLite and simulated HTTPS. No provider or real mailbox is contacted.
