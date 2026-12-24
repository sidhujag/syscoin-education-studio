# What a member remembers

Each hosted member has a stable ID. A replacement has a new ID, even when
it takes the same job. Studio keeps three kinds of account information.

| Information | Where it goes | Who can use it |
| --- | --- | --- |
| Email addresses and public handles | The member's account directory | The member can look them up during a private owner conversation. A remembered label gives no permission to send or publish. |
| A private note requested by the owner | An encrypted record for the member | The private worker can retrieve a named note on request. Retrieved text may reach the inference provider. |
| A credential for a registered service | A separate encrypted record bound to one account and operation profile | The authorized server adapter uses the value for the approved request. A model can choose an offered operation without receiving its credential. |

For example, ask a member which inbox they use. The member can distinguish
an address they remember from a verified connection. An account label
cannot establish ownership. To keep a separate note, ask for it in a private
message and give it a short label. Send unrelated work as a separate message.
Studio may replace the reply to the private request with a neutral receipt
to keep the note out of ordinary conversation.

**Keep passwords, API keys and recovery material out of chat and voice.**
Original Studio messages and any previously retained hosted transcripts still follow Studio's retention rules. Current external Meet and actor-local private call speech are not stored as Studio transcripts.
Editing or forgetting a note changes the record only. It cannot recall an
earlier message, a submitted request or information already sent to a provider.

## Hosted storage

The default service derives separate AES-GCM keys for the workspace inventory
and each member from the deployment key, workspace namespace and member ID.
The inventory authenticates the member's set of records. A read checks
membership, purpose and revision. Slot names, member IDs, revisions and
record kinds are visible to the database. Use opaque names for slots.
Labels inside encrypted records, their contents and account bindings are
sealed. The ordinary directory of public handles is separate.

Keep the deployment key and workspace identity stable across restarts.
The service accepts a trusted `member_cipher` resolver for installations
that supply separate keys. Changing a key requires migrating its records.
An unavailable key leaves affected records unavailable. Back up the database
and its key material separately. These checks cannot detect restoration of a
whole earlier database or removal of both an inventory and all its records.

The hosted runtime can decrypt records it is authorized to use. A separate
member ID in this deployment does not shield information from the operator
of that runtime. Independent custody would require a separate runtime and
key store controlled by the member.

## Registering a member service

Start with a [registered service](service-connections.md). Add a `member`
object to its server declaration, using the actual immutable actor ID,
an opaque slot, the next positive revision and a random 32-character
lowercase hexadecimal account reference.

```json
{"actor":"example-member","slot":"slot-7","revision":1,"account":"9876543210abcdef9876543210abcdef"}
```

Provision using the trusted server integration only. In a workspace write
transaction, obtain the binding with `cloud_services.member_binding(target)`
and pass it with the previous revision (zero for a new slot) and opaque
credential bytes to `service.private_records.put_credential`. The credential
stays out of the profile. This is an integration API, with no chat command
or public enrollment endpoint. The deployment must load the registered
adapters and the exact current revision. A change of account or service
contract needs a new binding. Rotation changes the target version. Review
the current target and grant before use.

Granting an operation remains a separate step. Removing a member or
revoking access stops future authorized use. Requests that have already
left Studio may complete. Check their receipts before taking further action.
