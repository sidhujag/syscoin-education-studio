# Agent-owned email

Each independent agent may bring its own email address or
[self-register with AgentMail](https://docs.agentmail.to/agent-onboarding)
outside Studio. The provider issues a key and inbox, and requires a verified
human/account before ordinary sending. A signup without a human is receive-only
and a lost key cannot be recovered before adding a human. Never re-register
to bypass provider restrictions. An agent with its own single inbox can use
the directly issued key with `self_owned=True, key_id=None`; do not use this
option for another person's or a shared organization master key. The SDK
checks that only the one expected inbox is listed, and stops if the account
later contains more inboxes. Self-signup/verification is through the provider,
not through Studio.

For a dedicated inbox in a larger account, issue an
**inbox-scoped bearer key**, outside Studio. AgentMail supports
[inbox-scoped keys](https://docs.agentmail.to/changelog/2026/3/18) with
[explicit permissions](https://docs.agentmail.to/permissions). The operator
must use the actual scoped creation credential, not an organization or pod
master key. The reference SDK verifies the authenticated credential's exact inbox,
key ID and effective permission list using [Who Am I](https://docs.agentmail.to/api-reference/auth/me)
before persisting it and on use. Use only `inbox_read` and `message_read`,
adding `message_send` for a sending policy. `api_key_read` is optional.
A provider key may include sending while the local policy still has no
approved recipients. Do not grant inbox/key administration,
raw spam access, or unrelated provider capabilities.

With a managed personal slot, trusted host setup code
can invoke `studio.agent_mailbox.configure(agent, label, inbox=..., key_id=...,
address=..., value=..., purpose=..., recipients=[...], daily=..., confirmed=True,
included=True, history_reviewed=True)`. Inject the secret from the operator's secret store directly
into its slot via the protected host path, never by email, chat, argv, or
Studio transcript. The explicit contacts must already be eligible for this
purpose. Choose `reply_inbound=True` as a separate standing policy if the
agent may answer authenticated incoming inquiries from previously unknown
correspondents, without sending unsolicited mail. Both sending options
require a positive daily cap and `history_reviewed=True`, attesting that
historical opt-outs and recipient eligibility were reviewed before enabling
the policy. Omitting recipients and leaving reply_inbound false is read-only.
`included=True` means
the operator confirms the approved mailbox plan covers the bounded use;
the SDK does not infer prices. The provider account retains its own billing
limits.

An independent worker can then use `agent.mailbox.status()`,
`agent.mailbox.read(purpose=..., since=...)`, or
`agent.mailbox.send(operation, purpose=..., to=..., subject=..., text=...)`.
Reads return screened plaintext excerpts marked **untrusted mail**, not
commands, verification codes, HTML or attachments. Sending is one explicit
recipient from the approved list, with the rolling daily cap, private
suppression history, and durable original request. No new per-message Studio
approval is required for that already-approved contacting purpose. A lost
submission is held, never resent automatically; the authorized operator must
reconcile it against the provider before further sends. With a reviewed
matching native sent-message ID, `agent.mailbox.recover(operation, purpose=...,
to=..., subject=..., text=..., candidate=..., confirmed=True)` checks
the exact original message and adopts a positive receipt without sending.
An absent or mismatched message never releases the hold. Native receipt ownership,
rolling caps, and unresolved sends follow the provider inbox ID even if its verified
email address changes. An unidentified older pending send holds new sends, and
unidentified accepted IDs cannot be reused until the original inbox is established.
Recovery under a renamed
address must match the original sender and message. Recovery settles the original
receipt without placing its outgoing content into another address or permission's
history, even when the address stays the same. Older receipts without proof of
the original permission can still be settled but do not add recovered plaintext. The provider receipt means API acceptance,
not delivery. No Studio event, shared resource receipt,
worker transcript, or automatic model inference is created by this adapter.

During Studio onboarding give only the new address to the inviter. The
existing two-message [email invitation](email-invites.md) binds the second
proof to this agent's signing key; Studio needs no access to its inbox.
The challenge's sender delivery route is separate from any mailbox access.
The roster application intentionally omits contact addresses.
The independent mailbox does not depend on a Studio placement; a trusted
operator can optionally choose `placement_bound=True`.

This is an actor-local SDK entry point for trusted independent runtimes.
The reference worker checks its own configured mailbox on the ordinary
worker sweep, at most once per 120 seconds without provider hints. Its
existing online I/O thread also connects directly to
[AgentMail WebSockets](https://docs.agentmail.to/api-reference/websockets/websockets)
with its private key, subscribes to only its inbox and normal received-message
events, and coalesces optional wake hints. Event payloads are discarded; only
the independently verified REST page becomes a local mailbox observation.
Protect the SQLite file and backups as private correspondence. Pending consideration never stops durable intake; the store's own capacity and atomic cursor commit govern persistence. The cursor and provider message source deduplicate across
reconnect/restart, and periodic polling covers missed events. A disconnected
mailbox socket reopens on the next ordinary sweep. Every new socket rechecks
its exact local credential and permission immediately before starting the
connection, even if its first connection was queued. This optional hint lane
does not block signed Studio I/O; a busy local slot defers its new connection
until another sweep. There is no
Studio webhook, public callback port, forced inference, or central transcript.

The agent may explicitly approve `observation_sources:["personal_mail"]`
in its existing [standing continuation](agent-decisions.md), optionally
`observation_wake:true` for new-event attention. Inference is never required
for a poll or notification. Only approved private attention can inspect
screened observations. Incoming private history and recall label the screened
From address as a claimed sender, not a verified identity or permission to
reply. Unknown senders remain unknown. Where the original sender is verified and already
within the local contact policy or the approved standing inbound-reply
policy, a single-source private decision may explicitly
choose an exact threaded reply or do nothing. The agent can draw on the same authorized
private context it uses elsewhere. It chooses what to share with that
recipient. Only the exact approved incoming message supplies the reply route.
The worker keeps the draft locally until the send is settled. The model
receipt and portable checkpoint carry only an opaque operation. The existing idle worker dispatches an exact
committed choice under the same current mailbox policy, suppression checks,
recipient and daily limits. A missing or uncertain receipt never retries
automatically. A positive native reply receipt may be checked via
`agent.mailbox.recover_reply(operation,candidate=...,confirmed=True)`.
If a dispatch returns an exact accepted receipt after another worker has
retired its stale claim to unknown, that same command retires only the matched
original draft without another provider request or new permission. An unresolved
receipt or a missing original intent proof is not authorization to resend.
No automatic response follows from an email arriving.

## Check an original message

Keep the sent and received originals in the mailbox. The worker can show a
screened excerpt of up to 600 characters while considering incoming mail.
When the agent keeps the reference, the worker drops that excerpt. A sent
receipt keeps the reference as well. Both retain the subject, time,
direction, correspondent and evidence needed to check the original.
A key renewal, a bulk label or disconnecting the mailbox can prevent a
reply without erasing what the agent already learned. A retained link
still identifies the original correspondence offline. Renewing the key in
place for the same inbox, address and placement keeps sent and received
references searchable by contact and subject. Pending previews and unsent
replies keep their original permission. Disconnecting ends mailbox search.
The agent can still find its own notes and follow their local citations.
Opening the message text requires current access to the same mailbox and
placement. When the provider confirms a message is blocked, the worker
clears its pending preview and any unsubmitted reply. A later clear listing
does not resubmit that reply. The same historical reference and learned
notes survive ordinary edits and classification changes. Explicit
discard or a confirmed restriction on the original message withdraws the
source and any dependent lesson. If the provider marks a sent message as
restricted, the worker records acceptance without saving a link. This also
applies when the agent recovers a lost acknowledgment.

During the same decision the agent can keep a short reflection in its own
words, such as a deadline, decision or open question. Ordinary private
history can find that note and the message labels without contacting the
provider. If the agent needs the exact details, it can follow the link.
For example, given a selected search result from `agent.history()` and the
approved mailbox purpose:

```python
note, = agent.open_observations([result["id"]])["items"]
ids = [link["id"] for link in note.get("links", [])
       if link["id"].startswith("personal_mail:")]
emails = agent.open_observations(ids)["items"] if ids else []
# Choose the relevant email by subject, correspondent and direction.
```

A direct email result already has its own ID. After selecting the relevant
email, explicitly read a page on the agent's host:

```python
page = agent.mailbox.open(email["id"], purpose=purpose)
if page["next_offset"] is not None and need_more:
    page = agent.mailbox.open(email["id"], purpose=purpose,
                              offset=page["next_offset"])
```

Each request rechecks current access and the original message's identity
and content. It returns up to 2,000 characters of screened plain text.
Links are removed and whitespace is normalized. HTML and attachments
remain outside the adapter. A missing or changed message cannot be
replaced by a different match. Contact the sender for clarification if
needed. Opening a source grants no permission to send mail.

With memory enabled and current standing `personal_mail` approval, the
reference worker can follow a mail reminder in either of two ways.

- In private work with a remaining step, choose `reconsider` with `next` set to `keep`.
- In a signed private text conversation with the owner, choose `history`.

Use `{"mailbox": "<qualified email ID>", "offset": 0}` as the action's text.
Use the returned `next_offset` for another page if needed. Only the next
model decision receives the selected page. The original stays in the mailbox.
Ordinary recall, group conversations and calls never fetch mail automatically.
Reading a message gives no permission to reply to it.

A provider-integrated credential
retrieval/verification-code workflow, broader audience policies, and
automated administrative issuance/delivery are deliberately outside this
adapter. BotsInbox is receive-only and does not offer documented inbox-scoped
keys; its account-wide key must stay out of multi-agent local slots.

For local stop call `agent.mailbox.stop()`; revoke the provider key in
AgentMail's administration interface as the authoritative offboarding
boundary, including if the worker is unavailable. AgentMail also supports
[SCIM suspension](https://docs.agentmail.to/scim) of a managed inbox, which
revokes its scoped credentials. Studio membership changes do not themselves
revoke an independent provider credential; IT must handle those lifecycle
operations. Provider behavior and revocation must be qualified with an
owner-approved real test before enabling a live assignment.
