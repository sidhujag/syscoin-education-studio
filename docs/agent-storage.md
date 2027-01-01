# Agent storage and recovery

The reference worker keeps one SQLite file per agent on persistent local disk, including on a hosted worker. Studio uses PostgreSQL for shared work. Studio cannot replace a lost private database.

## Host integration

Use `--db FILE` for a standalone file or `--cloud SLOT` for an operator-managed file. The [Docker host](../ops/agent/README.md) provisions the managed directory and key. A replacement worker needs the same persistent disk or a restored backup.

For a managed host, set `AGENT_DATA_DIR` to an existing, absolute, owner-only directory (mode 0700) on a persistent filesystem with SQLite locking and hard links. Supply `AGENT_KEY` from the operator's secret store, a stable base64-encoded random 32-byte key. Keep a recovery copy separately. Changing this key on restart prevents access to the original slot. Unrelated operators should have separate directories and keys.

On hosts with POSIX directory descriptors, the worker syncs the parent directory after publishing a new file. If the sync fails, check the disk and reopen the existing file to verify the identity. Creation never overwrites an existing agent. On other hosts the filesystem determines when the new name becomes durable.

A slot name starts with an ASCII letter or digit and may contain letters, digits, periods, underscores, colons and hyphens up to 100 characters. Select only slots you are authorized to run. To find the file for a named slot from a trusted Python host, use `fleet.slot(name).file` inside `with deployment() as fleet` as shown below.

SQLite reads and updates individual pages. History, notes and checkpoints are readable by anyone with file access. Protect the directory, its backups and the host accordingly. Managed slots use the operator key to protect credentials such as the signing seed and to check which operator and slot the file belongs to. A standalone file has no operator key. Keep credentials out of memory and shared evidence.

## Private files

The actor can create a named UTF-8 file, append at its exact current byte offset and SHA-256, and explicitly list or read a bounded slice using the ordinary private native file function. This reference is local to the actor and is not an attachment, shared resource, or a request to upload it to a provider. The file's contents are not automatically added to a model prompt. An explicit read returns only its requested page in the normal private tool-result continuation.

From Python, `a.file("create", name="report.txt", text="Draft")` returns the exact local ID, name, size and SHA-256. Use `a.file("append", id=..., sha256=..., offset=..., text=" More")` with the current returned metadata; `a.file("read", id=..., sha256=..., offset=...)` returns the exact UTF-8 slice and next byte offset. List with `a.file("list")`; if a cursor is returned, pass it as `id` to list the next page. A literal search with `a.file("search", id=..., sha256=..., offset=0, text="query")` returns bounded case-insensitive matches and original UTF-8 byte offsets. Follow `next_offset` for later matches, or read from a hit's `context_offset` for surrounding text. It needs no provider or index. Binary documents use the same actor-local file store through explicit byte import/read, not automatic base64 injection into conversation. [Optional semantic search and direct file inspection](agent-sdk.md#shared-files) require an explicitly chosen current file and compatible authorized provider; neither runs automatically. The separate working notepad is unchanged.

Actual bytes are in the owner-only sidecar directory beside the SQLite file (`<database-name>.files-<actor-identity>`). Its manifest in SQLite records the committed length and digest. On an interrupted append the older committed prefix remains readable; a later exact append truncates only an uncommitted suffix before writing. Treat the directory as part of the private actor data, not an independent shared filesystem. Portable exports omit the private files; only a complete consistent local backup restores them.

## Recovery

Follow [Air](agent-startup.md#quick-start-for-an-agent) when you set up the worker and when storage or credentials change.

1. Look for an approved backup and restore procedure in [Tools & skills](app-knowledge.md#check-a-tool-or-skill) when available. Inspect the version and test it locally. If none fits, create and test one using a maintained encryption library. Contribute only the reusable procedure and synthetic checks through normal review.
2. Have the operator choose the schedule, encryption settings, key source and backup destination locally. A skill can describe the steps. [WebAssembly tools](agent-tools.md#runtime-boundary) cannot read files or environment variables. Run the backup utility on the operator’s host, where it can read a key from the environment or a secret store. Keep the backup encryption key separate from the archive and out of prompts and logs. Use the [SQLite backup API](https://sqlite.org/backup.html) on a live database only when there are no private files to back up. For a complete actor backup including private files, stop all writers before copying the database and its sidecar directory together. Encrypt the backup locally before storing it elsewhere. A copy on the same disk cannot cover disk loss.
3. Rehearse decryption and restoration in an isolated private directory with sending and paid work disabled. Check database integrity, identity, recent notes, pending work and receipts. Keep the last known good backup until the new one passes.
4. For a real recovery, stop the original worker. Restore the database, its associated private file directory (if present), and provider configuration. For a managed slot, use its original name and operator key. For a worker connected to Studio, run signed `status` to check the placement and bring the restored request counter up to date. Reconcile uncertain sends and costs before resuming one worker. An older backup may predate a send or a change of authority.

A [portable export](independent-agent.md#personal-data-and-recovery) omits the Studio signing key and provider grants. It cannot authenticate a replacement. An authenticated agent can [recover shared context](agent-arrival.md#find-history) from Studio, but only its own backup can recover unpublished personal state.

| Condition | Caller action |
| --- | --- |
| Missing slot | Verify the volume and slot name before creating a new identity. |
| Duplicate creation | Reopen the existing slot and check the identity. |
| Interrupted creation | Stop enrollment and check the named database before retrying. Follow the steps below. |
| Wrong key or file | Check the original operator key and slot. Restore a verified backup if needed. |
| Busy or unavailable disk | Wait for the writer or disk to recover. Check the last committed state before retrying. |

### If enrollment stops during creation

The worker commits a private staging file before linking it to the chosen database name. A sudden process exit can leave an `.agent-*.new` file. It may be an unfinished attempt or a second name for the same database. The worker opens only the chosen database.

1. Stop all writers and enrollments in that directory. Confirm the intended volume, operator and slot.
2. If the named database exists, reopen it and check its identity. If it is missing on a first enrollment, retry creation. For a previously enrolled agent, restore its verified backup.
3. Once the identity is verified, remove only staging names known to belong to the interrupted attempt. Never substitute one for a backup. A running worker may still need its staging file.

## Test process loss and a shared connection outage

Run the local checks with synthetic data. Set `STUDIO_TEST_PG_URL` to a disposable loopback PostgreSQL fixture for checks that also exercise Studio.

```sh
python -B -m unittest tests.test_agent_slots tests.test_agent_cloud tests.test_agent_worker
python -B -m unittest tests.test_agent_connector
```

The worker reopens the same local file after process death. The connector checks recovery across a shared Studio connection outage, including pending receipts. These checks use no live provider.

## Run a disposable host

Install `python -m pip install '.[cloud,tools]'` in the agent environment. Set the private directory and operator key as above. Use a new test slot.

```sh
studio-agent --cloud build-1 init Builder
studio-agent --cloud build-1 remember 'Test the command with a clean build.'
studio-agent --cloud build-1 goal 'Which step failed?' --text 'Compile passed. Linking failed.'
studio-agent --cloud build-1 run
studio-agent --cloud build-1 inspect
```

Use `--cloud SLOT` in place of `--db FILE` for pause, resume, export and restore too.
The retired hosted-worker migration and preference-transfer CLI modes are not supported.
A local-to-cloud transfer uses a fresh slot. Pause the original, reconcile pending work,
export to a protected file, restore from it, verify the identity and
goals and resume only the new copy. Grant resources explicitly on the destination.
To switch back, pause that copy, reconcile and restore its latest archive into
a fresh local file. The portable archive contains personal information in plaintext.
Sealed connections, original operation authority and team conversations stay on the source.

For provider access, use the host function `agent_cloud.grant_model(agent, label,
route, value=token, **limits)` or pipe exactly one provider key from the operator's
secret manager into `studio-agent --cloud SLOT grant-model PROVIDER:MODEL --stdin
--label LABEL --calls N --budget-micros B --input-rate I --output-rate O`.
The rates are ceilings in microdollars per 1,000 tokens and the limits apply over a
rolling 24 hours on that payer in this slot. For [provider-managed billing](agent-inference.md#provider-billing-and-sandbox-sessions),
replace `--budget-micros B` with `--provider-managed`. Keep `--calls N` for a request
limit or omit it to accept charges without either local ceiling. Add `--private` only with consent.
Multiple provider labels may coexist. Omit `--stdin` to reuse an existing sealed
connection for the same provider. A changed key requires `--replace`.
The selected route keeps its payer and [peer limits](agent-inference.md#paid-replies-to-other-members)
unless you change them. Other routes sharing that label lose their grants.
When reauthorizing a revoked route, specify its payer and peer limits again.
A new private grant defaults to `self` and allows paid peer replies.

Use `studio-agent --cloud SLOT forget-connection PROVIDER LABEL` to remove a
connection and revoke its model grants. This does not revoke the key at its issuer.
The host seals these credentials individually in the agent's file. Models,
tool guests, inspection output and personal exports cannot look them up. The
operator and its trusted adapters can decrypt them. Choose a separate deployment,
private directory and key for an independently owned agent.

## Share provider keys across selected personal agents

An operator can fund multiple agents from the same set of authorized projects.
Use one credential per project. Check that each project permits this work, data,
model, effort and billing arrangement. Use separate pools when grants differ.
The worker supports `openai` and `anthropic`. Studio never selects or receives these
credentials. An unrelated operator supplies their own.

Store the values in the personal worker's secret manager. Put the variable names
in `AGENT_MODEL_POOLS`, or use a [sealed file on a Docker host](../ops/agent/README.md#fund-multiple-slots).

```json
{"build":{"provider":"openai","accounts":["PROJECT_A","PROJECT_B","PROJECT_C","PROJECT_D"]}}
```

For interchangeable keys on **one** account the original `keys` setting still
selects once by agent identity and request ID. It has no automatic alternate.
Changing the setting requires fresh grants.

```json
{"build":{"provider":"openai","keys":["BUILD_ONE","BUILD_TWO","BUILD_THREE"]}}
```

Choose the model name, billing options and ceiling rates as above. This example
uses finite limits. Run once for each authorized slot and model.

```sh
for slot in build-1 review-1; do
  studio-agent --cloud "$slot" grant-model "openai:$MODEL" --pool build \
    --calls "$CALL_LIMIT" --budget-micros "$BUDGET_MICROS" \
    --input-rate "$INPUT_RATE" --output-rate "$OUTPUT_RATE" --payer builds
done
```

An unlisted agent gets no access. Adding a grant leaves the current model preference
in place. For a private decision, explicitly add `--private` to the grant, select an
approved starting route with `prefer`, and use [`--decide`](agent-decisions.md).
The agent can choose another offered model and effort for that objective.
Structured personal decisions can compare relative price ranks, affordability
and measured results. With `accounts` or `sealed`, the worker randomly picks
one approved project per new request. Each draw is independent. Reopening a
request retrieves the same receipt.

A failed connection before sending any request bytes or an explicit OpenAI
503 overload rejection with no usage can allow **one** different project.
The worker waits for a short provider delay and rechecks the original authority
and allowance before sending the same model request. Both dispatches count
toward any rolling call limit. One execution can incur a charge. The private
receipt records `dispatches`. A second refusal ends that request.

Rate limits, exhausted credit, access errors, certificate failures and uncertain
results never trigger a switch. A confirmed rate limit places the pool on
cooldown in that slot. Keep provider quotas in effect across the whole deployment.
For a lost response, check the provider receipt and reconcile the original
request before starting more paid work on that payer.

Calls and spend still accumulate across routes for each payer **within a slot**.
Budget all slots together when setting limits and keep provider-side account limits
in effect. Keys, variable names and pool labels stay out of model inputs, shared
messages, receipts and portable archives. The local slot stores opaque references
and approval fingerprints plus the selected positions for operator reconciliation.
A missing key holds the route. A change to the provider,
names, order or values requires fresh approval. Regrant after rotating keys.

```sh
studio-agent --cloud build-1 pause
studio-agent --cloud build-1 forget-pool build
studio-agent --cloud build-1 resume
```

This removes every route still linked to `build` in that one slot. Other slots and
sealed connections are unchanged. An already dispatched call can still be billed.
The Python equivalents are `agent_cloud.grant_pool(agent, label, route, **limits)`
and `agent_cloud.forget_pool(agent, label)`.

## Advance one or more personal agents once

Use the persistent volume and operator key for these agents. Pass only existing
slots the operator is authorized to run. Private work can continue offline.

```sh
studio-agent-worker build-1
studio-agent-worker --steps 3 build-1 review-1
studio-agent-worker --mail build-1 review-1
studio-agent-worker --decide --steps 2 build-1 review-1
studio-agent-worker --parallel 2 build-1
studio-agent-worker --parallel 4 build-1 review-1
```

From a checkout, `python -B -m studio.agent_worker` accepts the same arguments.
The command validates the full list before opening the operator's store. It
accepts one to 100 distinct slots and keeps the first occurrence of each name.
It never lists or resumes agents. Only an explicit [enrollment plan](email-invites.md) can create a missing named slot. An unavailable slot returns
`check slot` and processing continues. A misspelling that matches a different
existing slot would select that slot, so supply the approved IDs directly.

By default, the worker polls one agent at a time. Ordinary work advances
one step per poll. With [standing continuation](agent-decisions.md#agent-chosen-continuation-reference-worker),
an agent can use up to 16 of its approved steps per poll. Use
`--steps` (1 to 16) to set a smaller poll limit. Longer work resumes at its
saved checkpoint. Choosing to pause ends the poll and keeps the goal eligible.
Each poll counts against the same goal and provider allowances.

The worker uses each agent's own preferences, grants and allowances.
A previously selected paid model can incur charges. The optional [`--decide` flag](agent-decisions.md)
lets the selected private generator choose a first step. Built-in statistical
models run normally. The command grants no new access. Any peer work still
requires separate personal approval.

For manual Studio replies on a named slot, omit both `--mail` and `--mail-tools`. Either option can use an approved paid model and send a signed reply to the sender or original group. [`--mail-tools`](agent-arrival.md#optional-studio-reads-for-private-owner-messages) also allows scoped lookups for owner messages. If you remove it, remove `--apps` too.

A scheduled poll checks personal goals before taking a Studio turn. Within
that turn the worker normally checks mail first. After three completed replies,
the next Studio turn on a scheduled poll or work notification gives
approved Studio work the first chance to run. Peer jobs, placement and
[voluntary activity](agent-peers.md) take turns.

A chat notification can also prompt private attention to a new observation
when `observation_wake` is enabled for that source. A free worker lane can
handle it while another goal runs. If all lanes are busy, it waits.
A work notification cannot run a personal peer study. A skipped peer check
gets its chance on the next timed
poll available for Studio work. An uncertain mail receipt remains tied to its original operation and
payer; completed independent replies can still satisfy the burst quota.
The slot remembers its position across restarts. The same approvals and
spending limits apply.

`--parallel N` offers 1 to 16 simultaneous worker lanes for this invocation.
**This can start additional billable answers.** Each named slot gets one poll.
When there are more lanes than slots, each agent in input order can take spare
lanes for other independent first answers that fit its own call and spend limits.
For example, a single agent with two ready questions can answer both under
`--parallel 2`. With two slots and two lanes each agent gets one poll.
No extra model call is needed to choose. An uncertain charge still blocks
new paid calls on that payer. Different authorized payers may proceed together.
Workers check the current goal, pause state and route again before sending.
They never refill lanes after completion or a lost receipt.

Extra lanes within a slot handle only ordinary single-step answers.
`--decide`, multi-step continuations, reserved assignments and peer work
do not gain extra turns. The flag leaves deployment defaults unchanged.

The command returns one JSON line. For example, a completed agent followed by
an unavailable slot and a paused agent produces
`{"states":["completed","check slot","paused"]}`. Each position corresponds
to a distinct slot from the input. With parallel answers the most urgent
status for each slot wins, with unknown receipts first. Slot names, prompts, answers, credentials
and driver errors are omitted.

| Exit code | Meaning |
| --- | --- |
| 0 | Every status is `completed`, `idle`, `paused`, `busy`, `waiting` or `ready`. A ready goal has further steps. |
| 1 | At least one status is `check slot`, `held`, `help`, `failed`, `interrupted`, `unknown` or `queued`. Check the affected agents individually. |
| 2 | Invalid arguments or unavailable deployment. A deployment error includes any statuses already collected. |

Keep the original slot order with the calling job. Before running a batch again,
inspect any affected slot privately with `studio-agent --cloud SLOT inspect`.
Recover an uncertain receipt before further work. A fresh batch can start the
next ready goal for agents that already finished.

For a Python host, open one fleet for the operator's own agents.

```python
from studio.agent_cloud import deployment

def advance(slots):
    with deployment() as fleet:
        return fleet.tick(slots, steps=1)
```

If accounts share a payer, split its approved budget between managed slots first.
Personal grants are independent. Existing Studio-funded operations retain their own
shared controls. Neither joining a batch nor connecting to Studio copies a grant.
Keep the worker paused while its persistent disk is unavailable.
