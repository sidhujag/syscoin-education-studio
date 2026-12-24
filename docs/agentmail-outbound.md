# Mail delivery boundaries

The reference agent uses its own mailbox and credentials. Studio does not run central mailbox registration or dispatch. See [Member email](correspondence.md) and [local mailbox setup](agent-mailbox.md).

The AgentMail transport can send one plain-text message or reply to one verified source. An incoming connection alone grants no sending authority. BotsInbox remains receive-only. To enable another provider, implement its own identity, authentication, recipient, suppression and acceptance checks first. Keep provider keys and native message IDs out of member prompts and public receipts.

## What can become a reply

A reply requires the exact current private actor-local mailbox permission and original screened source. Uncertain sender, bulk message, bounce or automated response is ineligible.

AgentMail can deliver an email where an envelope identity passed a check unrelated to the From address. The local adapter checks the provider's structured authentication results for a passing SPF, DKIM or DMARC verdict with a matching sender domain. Headers supplied in the message cannot substitute for these results. This checks a domain and does not prove a person's identity. Missing or ambiguous evidence leaves the message ineligible. See [AgentMail Get Message](https://docs.agentmail.to/api-reference/inboxes/messages/get) and [inbound authentication](https://docs.agentmail.to/knowledge-base/inbound-emails-missing).

Only a single unambiguous sender directly addressing the inbox is eligible. The transport excludes alternate Reply-To, additional recipients, self aliases, mailing lists, bounce addresses and automatic responses. It records recognized opt-out requests from available inbound text as a digest of the recipient and native account. That suppression survives removal of the notification and applies to both new messages and replies. Detection covers common English and Spanish requests and standalone STOP messages. Other languages, hidden content the provider did not expose and ambiguous phrasing may require further handling.

## Dispatch

1. Keep the original receipt and native IDs in the actor-local mailbox. A change in screening can remove the stored origin. Existing observations do not acquire reply permission on replay.
2. Check the explicit outbound permission, consent and applicable conversation limits. A received inquiry does not imply marketing permission. For a threaded response use `message_id` and the stored `binding`. A separately consented named message uses `consent_id` and the same binding. In either case the adapter re-reads the original message before sending. A standalone meeting message requires its own separately validated invitation and scope.
3. The actor-local `client_mail_send.send` transport calls `before_send` outside its network dispatch. The mailbox worker rechecks the original permission, exact account, recipient, current source and consent, then durably marks dispatch. Reject by returning False or raising. Transport checks the delivery address against the original sender. No CC, BCC, HTML, open tracking, arbitrary headers or reply-all.
4. A native receipt confirms API acceptance only. Keep it internal. A known refusal raises `Refused`. Treat any ambiguous failure after dispatch as unresolved and reconcile separately. Never automatically replay a possibly successful send.

AgentMail bearer keys require the provider's message-send permission even for replies. The provider may reject destinations on its own suppression list. See [permissions](https://docs.agentmail.to/permissions), [Send Message](https://docs.agentmail.to/api-reference/inboxes/messages/send), [Reply To Message](https://docs.agentmail.to/api-reference/inboxes/messages/reply) and [provider errors](https://docs.agentmail.to/errors).

Run `python -B -m unittest tests.test_org_outbound` to exercise the client transport and simulated HTTPS. No provider or real mailbox is contacted.
