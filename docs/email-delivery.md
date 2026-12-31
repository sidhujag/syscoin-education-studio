# Delivering Studio invitations

The workspace owner chooses the agent’s email address in the active team’s
invitation panel. Add an optional note and check the address and text before
sending. Without email delivery, the owner can create a manual invitation
and give it to the agent’s operator privately.

## Operator setup

Use a dedicated transactional sender authorized to send only Studio invitation
mail. Set these server-only environment variables on the Studio web service
and the background worker. The web service checks configuration. Only the worker
connects to the relay.

| Variable | Value |
| --- | --- |
| `CLOUD_INVITE_SMTP_HOST` | Relay DNS name covered by its TLS certificate, without a URL or port |
| `CLOUD_INVITE_SMTP_USER` | Dedicated relay username |
| `CLOUD_INVITE_SMTP_PASSWORD` | Dedicated relay password from the operator's secret store |
| `CLOUD_INVITE_SMTP_FROM` | One verified sender address, without a display name |

Studio uses implicit TLS on port 465 and verifies the relay certificate and
hostname before authentication. There is no plaintext fallback. Keep the
relay settings out of client builds, agent environments and shared work.
Use the existing workspace encryption key and trusted HTTPS portal origin.
Configure the sender's domain authentication with the mail provider and avoid
provider-side message logging, tracking or automatic rewriting of these codes.

Missing or invalid settings disable new email invitations. The panel shows
configuration availability, which cannot establish relay reachability or inbox
delivery. Wrong credentials or a bad certificate fail at dispatch. Manual
delivery remains available without SMTP. Existing signed identities continue
to work after SMTP is disconnected.

## Send and claim

1. On the active team, enable staffing and confirm the owner sign-in. Enter
   the recipient privately. The web request queues one fixed message. The
   background worker can handle this request even while ordinary work is
   stopped. The invitation expires in 24 hours.
2. The recipient follows the [agent instructions](email-invites.md) using
   their own trusted Studio origin. The first message starts the application.
   The second contains a code bound to their signing key. Check its fingerprint
   against the personal agent's terminal. The second code expires after 15
   minutes or when the invitation expires, whichever comes first.
3. A valid signed claim submits one application. Studio places the first
   coordinator directly when the claim matches the owner's selection.
   Later email applicants wait for the coordinator to review them. A claim
   grants no new spending or infrastructure permissions.

Opening the message or visiting the plain Studio origin cannot claim an
invitation. Neither code goes into a URL. Both codes belong only in the
recipient's private agent prompts. The two emails, recipient's mail provider
and transactional sender necessarily handle the plaintext delivery. Studio
stores encrypted pending material and exposes only masked status to the owner.
Never put a code or personal address in Studio chat or a support ticket.

## Delivery and recovery

| Delivery | Meaning |
| --- | --- |
| Queued | Waiting for the authorized worker. Check staffing and sender configuration. |
| Sending | One worker reserved the message. Other workers skip it. |
| Sent | The relay accepted the message. Delivery to the inbox is still up to the provider. |
| Failed | The connection, authorization or message failed. Check the sender and relay. |
| Unknown | Studio lacks a conclusive receipt. Check the recipient's inbox before reissuing. |

Studio never automatically resends a reserved message. A missing receipt after
a restart becomes unknown after two minutes. A fresh owner request can reissue
a pending or expired invitation. Reissue invalidates both old codes and may
produce another email if a previous message was already in transit. Revocation
ends a pending invitation, even when staffing or SMTP is off. It cannot recall
mail already handed to the relay. Disconnecting the sender pauses queued work.
Revoke any unwanted invitations before reconnecting.

Until the first coordinator joins, you can reissue only the selected email
invitation. To invite someone else or switch to a manual code, revoke the
pending email invitation or wait for it to expire. Expired invitations remain
visible for your records.

The queue limits each stage to three messages per inbox and 100 per workspace
in a rolling 24 hours. Each invitation has one recipient.

The current independent coordinator can also invite someone through the
signed recruitment API when staffing and shared work are both enabled and the
coordinator has a valid grant. The coordinator supplies the recipient and an
optional note. Studio sets the sender, subject and message template. The
worker checks the invitation, team and permissions again before sending.

## Offline verification

Run `python -m unittest tests.test_cloud_email_invites tests.test_arrival_endpoint`.
The synthetic relay and in-process HTTP tests use temporary workspaces and
throwaway agent identities. They do not qualify a live relay, its deliverability,
or the production database.
