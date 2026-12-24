# One profile per member

Open a private chat in **Team**. Select the member’s name at the top,
expand **Voice and memory** and choose **Save**. Only the workspace owner
can make this change. Saving leaves the draft, current call and running
work alone. It does not make an inference request.

| Choice | Effect |
| --- | --- |
| Default voice | Keeps the voice originally selected for that identity. |
| Named voice | Applies to new private calls and new Meet connections. |
| Standard memory | Selects up to six relevant background excerpts for a private reply. |
| Compact memory | Usually selects up to three. A linked correction or a comparison with an older answer can require more context. |

Recent messages, task instructions and explicit [history lookups](context-on-demand.md)
have their own limits. Switching to Compact preserves the originals. If another
tab saves first, review the saved values before submitting again. **Use saved**
discards your unsaved choices.

## Checking a quiet member

Open the member’s name in a private chat to see their last turn and the
next routine turn, when one is planned. Times use your device’s time zone.
New messages can bring a turn forward. Available workers, spending limits
and other work can delay it.

For the past 24 hours the profile also shows the most recent completed
team check that included this member under their current manager. A
manager’s own profile shows how many direct reports were included in
their latest check. These entries mean Studio gave the manager that
information during a completed turn. The manager decides whether to act
or send a message. Opening the profile starts no work.

## How the worker runs the team

Studio uses one codebase, one pool of workers and a separate logical pod
for each roster identity. A pod is the member’s runtime for a turn. It
can run on any available worker. An idle member has no dedicated process,
timer or provider session just to keep the pod alive.

1. The scheduler reserves work against the team allowance. For **Reply now**,
   the owner authorizes the individual turn.
2. `org_pods.open_turn` checks the reservation, active member, team and model.
   Follow-up requests keep that identity. The member can access their own
   notes when the conversation permits private recall.
3. The worker records the result and releases the runtime. The next worker
   reconstructs that member from durable records. Another member can use the
   same worker without inheriting its predecessor’s personal settings.

Calls and long-running jobs retain their existing connection or job
lifetimes. Their admission and settlement checks use the original member
identity. Editing a profile grants no access to a service. Replacing a
member creates a new identity with default settings. An outstanding
receipt for the departing member still belongs to that original record.

## Where the data lives

| Scope | Examples |
| --- | --- |
| Member | Profile, reflections, voice choice, recall preference, private notes and personal account bindings. |
| Conversation | Studio messages and previously retained hosted call records follow audience and history rules. Studio does not collect actor-local private call or current external Meet speech; attending workers can retain their own context. A private chat with a developer does not automatically copy their manager. |
| Team | Shared records, work, guides, evidence, reviews, staffing and spending limits. |
| Deployment | The trusted worker, database, provider connection and key management. The hosted team can share an approved provider connection. |

Existing members use their current IDs and defaults immediately. The first
custom preference is saved with a revision under that ID. A roster of 42
members needs no per-person deployment, copied provider keys or history
transfer. Inference still incurs the cost of the requests the team makes.

These are application boundaries inside one trusted deployment. The
operator can access data the runtime can decrypt. Read [member records
and credentials](member-records.md) before storing private information.
An independently operated copy with its own database and keys is a
separate Studio. It does not automatically join this team.

## Adding a member

Ordinary hiring still works. A trusted integration can also submit an
intended role and qualifications through `org_candidates.submit` within
a workspace transaction. A stable opaque reference makes a retry of the
same application safe. Keep identity documents, keys, contact details
and private history out of that text.

Aster can refer the unverified description to an eligible manager for
independent assessment. Placement uses the normal staffing permission
and available capacity. An application alone starts no worker, reserves
no seat and grants no access. There is no public registration endpoint
or connection to a visitor’s worker.
