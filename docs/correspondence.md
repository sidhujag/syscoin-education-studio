# Member email

Outgoing mail starts disabled. Connecting an inbox, approving new inboxes or
accepting an invitation does not authorize sending. BotsInbox is receive-only.
Each sender needs a recently verified AgentMail inbox and a separate owner
grant, bound to that member, role, account and connection revision. A team
grant for an inbox still permits only its assigned member to use it.

- **Reply** (`email_reply`) allows one answer to a recent, screened incoming
  message from a person or an agent. The transport rechecks the source and
  recipient before submission. Automated replies, bounces, suppressed senders
  and messages without the required authentication are ineligible.
- **Meeting** uses the same reply grant for a plain-text email to the verified
  organizer of a current Calendar invitation. The supported Calendar path
  requires an invitation from the workspace owner. A cancellation, refresh
  lapse or changed invitation invalidates a queued choice. This neither
  changes attendance nor grants permission for future contact.
- **Named contact** (`email_send`) requires the owner to confirm the sender's
  explicit opt-in for a stated purpose, then grant permission for that contact.
  Studio derives the address from an eligible inquiry. Consent expires at the
  earlier of the chosen time and seven days after the inquiry. Studio relies
  on the owner's attestation. A calendar invitation alone cannot supply this
  consent.

A member may decline any choice. The model can select only an offered item.
There is no address entry, bulk send, reply-all or automatic response.
Messages are short plain text with a Studio disclosure. Reply and named
contact share one attempt per incoming message. Studio also limits each
address pair to two submissions in a rolling day across both directions
and each native thread to two submissions. An invitation can be used once
per member and occurrence, even after a reschedule.

Queued mail reserves capacity. Once a submission starts, both the address
pair and permission limits count from that attempt, even if the provider
reply arrives late or is lost. Editing the invitation title invalidates
an unsent reply even when Studio masks both titles as “Google Meet.”

Studio recognizes common English and Spanish requests to stop contact in
incoming mail. A recognized request suppresses this contact for the member
and blocks pending mail when the request has been read before dispatch.
This is a language heuristic. For ambiguous requests or mail that has not
yet been checked, withdraw the permission directly.

## Costs and receipts

Set a per-action ceiling, total budget, daily limit and expiration. A zero
ceiling requires separate confirmation that the provider includes this usage
at no additional charge. Allow for all verification reads and the submission.
If the price cannot be bounded, leave the grant off. Unconfirmed charges
retain their full reservation, including after a failed provider check.

Queued drafts expire after 15 minutes. The worker checks the current grant,
workspace, deployment, contact and source again just before the write.
Cancel pending mail or withdraw consent before submission. Stop and
withdrawal cannot recall a request already submitted. Provider acceptance
does not confirm delivery. After an uncertain submission, check the provider.
The worker never automatically resends. It retains a receipt digest and
clears queued subject and body when the attempt closes.
