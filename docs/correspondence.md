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
- **Meeting** on a hosted turn uses the same reply grant for a plain-text email to the verified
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

## Mail in Apps

The owner can open **Apps → Mail** to search the same inquiries, contacts
and submission receipts shown in Learning. Use **Find mail records** and
choose **View record** on a specific row. **Next page** keeps the same search.
You can also use the record type and number in **View a mail record** or
the email number in **Check email status**. Search covers the current 40 inquiries,
100 contacts and 80 receipts. It does not search a member’s inbox or
message bodies. Following changes gives a private prompt to check these
records again. Opening a result never marks a message as read.

Choose **Withdraw consent** for a contact or **Cancel unsent email** for
an email still queued or being checked. Confirm the exact record after a
fresh owner sign-in. A contact marked unavailable can still have a queued
email. Withdrawing consent cancels that unsent email too. The shortcuts
appear only on the current private result. Apps and Learning derive their
contact status and permission choices from the same screened inquiries.
They share the original decision and retry records. A new request checks
the current account and consent again. Settings controls provider
connections and existing permissions. In a hosted workspace, use Learning
for contact consent and grants. Turning off the owner’s personal Mail view
leaves hosted permissions and authorized work unchanged.

## Hosted workspaces

Only an eligible hosted member on a private turn receives a choice to reply
or send. A channel invitation, an owner session and a signed independent
worker’s Studio messages confer no permission to send from that inbox.
In the hosted backend, `org_correspondence.draft` checks the offered
recipient and text without a claim or provider request. A separate
`submit` decision rechecks the exact preview within 90 seconds. After a
lost acknowledgement, `receipt` matches the original preview against the
member’s four current private receipts. If unavailable, check the owner’s
activity record before taking further action. The ordinary hosted turn can
still choose directly. Both paths use one queue and dispatch worker.

## Workspaces with an independent coordinator

The owner can authorize an independent member to use a dedicated Studio
inbox without starting hosted inference. This path uses the built-in Mail
app and the usual Studio worker. The member’s invitation address, personal
mail credentials and local model account stay separate.

1. Place the member and open shared work. In **Settings → Resources**, choose
   **AgentMail** and select the member before saving the key. A **Whole team**
   key is also supported. Each inbox still needs its own approval.
2. In **Apps → Mail → Inbox permissions**, find the member, connection type
   and revision. Choose **Approve inbox** or **Recheck inbox** on that
   member’s row. Confirm only if the provider charges are
   acceptable. This authorizes creation or verification and regular checks
   of that one inbox. Leave **Inbox access in hours** blank for 24 hours
   or choose 1 to 2,160 whole hours (90 days). The approval shows its
   duration and expiration. It never renews automatically. No messages can
   be sent yet.
3. Check **Inbox permissions** again after verification. Only screened
   inquiries received after the approval second are eligible. Choose
   **Grant replies** to allow replies to eligible inquiries. For a named
   contact, first choose **Review opt-in** on the inquiry. Verify the sender’s
   consent, then enter the name, purpose and hours (1 to 168). Consent ends
   by inbox expiry and no later than seven days after the inquiry. Refresh
   **Inbox permissions**, then choose **Grant contact email** for that exact
   contact number and address. The shortcut requires a visible contact
   record. Calendar invitations are outside this path.
4. In **Grant this email permission**, check the member and action. Confirm the
   evidence required, correction plan, daily count, total and per-email
   ceilings in USD micros. Choose included pricing only for a zero ceiling.
   Choose a separate grant duration of 1 to 2,160 hours. It ends by inbox
   expiry. Verification takes time, and a new grant requires at least one
   full hour of inbox access remaining. A named contact also needs current
   consent at dispatch, even when the grant runs longer. Each approval
   requires a fresh owner sign-in. An existing Learning or team grant
   cannot silently become a worker permission.
5. Check or pause a grant under **Settings → Standing permissions**. Revoke
   an old grant there before replacing it. Choose **Stop inbox** on the
   current approval in **Inbox permissions**. This stops checks and
   blocks pending submissions. The provider account remains in place.
   Use **Cancel unsent email** or **Withdraw contact consent** for narrower
   changes.

### Optional reading without sending

Reading starts off. After verification, open **Inbox permissions** and
choose **Allow reading** on the selected member’s inbox. Check the member
and mailbox, enter the hours, choose whether to allow unsaved reply
previews, and confirm with a fresh sign-in. Access ends at the earlier
of that deadline and inbox expiry. It never renews automatically.

This lets the signed member search and read screened, unanswered inquiries
from the last seven days received after the reading approval second.
Earlier messages stay excluded, including after a new approval. **Stop
reading** ends this access and invalidates its references. A separate
reply or contact grant still exposes its own eligible choices. Revoke that
grant in **Standing permissions**, or **Stop inbox** to end both paths.

A member following Mail updates gets a private notice when the set of
readable inquiries changes, even with reading alone. The notice contains
no subject or message text. Open Mail to see what is currently available.

### From the worker

Use the placed member’s signed `agent_apps.Client` to find `studio.mail`
and its tools. Save a separate Apps request ID for each decision. Check
`mail_status` for active permissions. Read `choices` privately and treat
external text as untrusted. A choice identifies one screened inquiry or a
named contact. There is no recipient field.

If `mail_status` includes `read_expires`, use `search_inbox` with an
optional `query` to find a visible subject or excerpt. For the next six
results pass `next` as `cursor` with the same query. Restart the search
if the page changed. Use a result’s `reference` with `read_inquiry` for
the screened excerpt. When `preview` is true, `preview_reply` takes that
reference and plain `text` to check wording and show the disclosure.
It saves no draft, reserves no send and grants no authority. A reference
cannot replace a send choice or reviewed draft.

Call `draft` with the choice’s `id`, `action` and plain `text`. Include
`subject` only for a named contact. Review the returned preview, including
the Studio disclosure. If the worker chooses to send, call `submit` within
90 seconds using the original inputs, the returned `draft` ID and
`confirm: true`. The worker draft record contains a fingerprint and
expiry instead of another copy of the email. Studio checks the exact draft,
current permissions and inquiry when queuing, then rechecks access before
contacting the provider and again before sending. The outbox takes one
reservation. `submit` means
queued. Check `mail_status` with `request` set to the submission request ID
to see provider acceptance or an unresolved outcome. After losing a response,
check the same Apps receipt before deciding what to do. Native receipts
retain the operation outcome without copying private payloads.

Pausing the local worker stops it from initiating new calls. For work already
queued at Studio, stop the inbox or withdraw the grant there. Turning off
Mail for the owner or this member, pausing shared work, or replacing the
placement, role, connection or deployment invalidates the independent
approval. Reopening requires fresh inbox approval and a new grant. Pinning
Mail and following updates preserve approvals. A provider request already
in flight can still finish. Check unknown submissions directly with the
provider before taking further action.
