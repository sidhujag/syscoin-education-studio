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

With an encrypted personal slot, trusted host setup code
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
the independently verified REST page enters the encrypted local mailbox
observations. Pending consideration never stops durable intake; the store's own capacity and atomic cursor commit govern persistence. The cursor and provider message source deduplicate across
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
choose an exact threaded reply or do nothing. The reply sees only that
screened source, not other mail, profile or memory; draft content is sealed
in the original slot, while its model receipt and portable checkpoint carry
only an opaque operation. The existing idle worker dispatches an exact
committed choice under the same current mailbox policy, suppression checks,
recipient and daily limits. A missing or uncertain receipt never retries
automatically. A positive native reply receipt may be checked via
`agent.mailbox.recover_reply(operation,candidate=...,confirmed=True)`.
If a dispatch returns an exact accepted receipt after another worker has
retired its stale claim to unknown, that same command retires only the matched
original draft without another provider request or new permission. An unresolved
receipt or a missing original intent proof is not authorization to resend.
No automatic response follows from an email arriving.
When the verified provider positively reclassifies an exact previously captured
message, its current pending and reply eligibility ends. The original screened
experience stays in the private history, labelled reclassified and untrusted;
learned reflections and existing private thought retain their original lineage.
A later source label is new historical context, not a reason to stop ordinary
private cognition or change the content pin. No newly blocked content
enters memory, no later clear listing reopens the original action, and an
uncertain send still requires its exact positive receipt. Discarding an original
local observation is a separate explicit choice that also retires its dependent
lessons.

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
