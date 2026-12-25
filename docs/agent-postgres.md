# Encrypted personal agent storage in PostgreSQL

Use a separate slot for each personal agent. A host process supplies the slot, its PostgreSQL pool and an external 32-byte random storage root. An agent can reopen its state on another worker without a shared Studio workspace, scheduler or a local database file. The local SQLite option stays available independently.

## Test a real local model across worker loss

Use an empty disposable PostgreSQL server on loopback with permission to create a test schema. From a checkout with the cloud and tools extras, [start the local model](agent-inference.md#try-the-same-decision-with-six-phrasings). Enter the disposable database URL as `STUDIO_TEST_PG_URL` using the host's secret facility. The test enforces the loopback host and creates and drops one unique test schema. It never reads a production agent key.

```sh
python -B -m scripts.cloud_restart --alias qwen-local --port 8080
```

Aster sends one synthetic task to Engineering. The test closes the team connections and moves the temporary Studio database out of reach. A worker in an empty folder receives the personal database URL and a temporary encryption key. It reads the task and asks the local model to choose a method. The worker exits abruptly after the decision. Another fresh worker recovers the agent and its private note. Only the selected answer and acknowledgement can be sent when Studio returns.

Inspect the two process IDs, the same agent identity, the measured routes, the checkpoint names and the single returned answer. The real CPU trial chose to learn a parser, selected BM25 for the next step and returned `mylib` once across two reconnects. A different model can decline. A valid decision alone does not pass this check. PostgreSQL is local for this exercise and remains available while Studio is absent. No hosted cloud failover is simulated.

## Host integration

For a dedicated host, the [Docker setup](../ops/agent/README.md) creates a private database and a replaceable worker. A remote PostgreSQL service can instead use [client certificates](private-postgres.md).

Use Python 3.11 or newer with SQLite serialization, psycopg 3 and cryptography. The repository pins the database driver, pool and cryptography in `requirements.txt`. The host controls the database endpoint, trusted schema, authorized slot and storage root. Use a writable primary and a psycopg pool whose `connection()` returns a connection with tuple rows. The initial creation needs permission to create two tables in that schema. Later transactions use those tables directly.

```python
from studio.agent_postgres import Postgres

def create_example(pool, slot, root):
    store = Postgres(pool, slot, root)
    with store.transaction(write=True, create=True) as db:
        db.execute("CREATE TABLE example (id INTEGER PRIMARY KEY, step INTEGER)")
        db.execute("INSERT INTO example VALUES (1, 0)")

def advance_example(pool, slot, root):
    store = Postgres(pool, slot, root)
    with store.transaction(write=True) as db:
        db.execute("UPDATE example SET step=step+1 WHERE id=1")
    with store.transaction() as db:
        return db.execute("SELECT step FROM example WHERE id=1").fetchone()["step"]
```

This example demonstrates the storage contract on a separate disposable slot. The runtime initializes the full personal schema itself. A slot ID starts with an ASCII letter or digit and can contain letters, digits, periods, underscores, colons or hyphens up to 100 characters. Prefer an opaque, stable identifier. Treat authorization to select a slot as an application decision.

A transaction yields a fresh in-memory SQLite connection with named rows, foreign keys and memory-backed temporary storage. Database attachments are disabled. A reader releases the PostgreSQL connection after verifying a consistent snapshot, before yielding the read-only view. A writer holds a row lock for that one agent, including during the local SQLite update. The PostgreSQL commit publishes the revision and changed blocks together. A surrounding PostgreSQL transaction retains the final commit decision and locks until it ends.

**Keep transactions short.** Persist an operation ID and pending state, leave the transaction, make the provider call and open a new transaction to apply its receipt. Recheck the operation ID and state before applying results. This backend does no network work beyond persistence and never retries an operation.

## What is stored

- `agent_snapshots` holds an opaque SHA-256 slot identifier, format, revision, image size and authenticated encrypted digest. The slot identifier remains stable when a worker is given a wrong key, preventing accidental creation of a second agent.
- `agent_snapshot_blocks` holds 16 KiB chunks and their last changed revisions. Updates rewrite only changed chunks and delete unused trailing chunks. A byte-identical snapshot keeps its revision. Batches contain up to 64 chunks. Each image is limited to 128 MiB. Reads materialize one complete image, so choose pool sizes with memory for concurrent in-memory databases, serialization and driver buffers.
- HKDF-SHA256 derives a separate AES-256-GCM key per slot from the operator root. Each encrypted block and header gets a fresh random 96-bit nonce. Associated data binds each block to its slot, ordinal and revision. The header binds the format, slot, revision, exact size and a digest of the whole image and ordered block revisions. The reader authenticates the snapshot before opening SQLite.
- The root belongs in an external secret store and must be recoverable independently of the database. The storage backend receives raw bytes. Neither the root nor the database connection string is stored. Single sealed credentials reside in a separate table inside the encrypted image. Pool credentials stay on the operator host in its secret manager or an encrypted file. Use a different root for each trust domain. An operator with the root and database access can read all slots in that domain.

The database reveals slot equality, image sizes, write patterns and revisions. Guessable slot names can be matched by hashing them. A trusted worker handles plaintext in memory. The backend protects stored records from unauthenticated edits, including a stale block mixed into a newer snapshot. A complete rollback to an earlier valid database and header remains possible for a privileged operator. Detecting that requires an external freshness record. The storage layer does not provide one.


An optional `Postgres(..., cache_bytes=N)` (or `store.warm_cache(N)` before giving the instance to a worker) can retain one previously authenticated image on that same in-process slot object, up to the requested logical byte limit (default 0, no cache). Larger images use a cold load and discard the cached image. Every transaction still authenticates the current header and verifies ordered block ordinals, revisions, lengths and SHA-256 ciphertext digests under the original row lock. Only exact matches reuse prior authenticated plaintext; changed blocks are fetched and decrypted, and the complete plaintext plus ordered revision manifest is authenticated again before opening SQLite. A successful changed write replaces the old cached image only after commit acknowledgement, and a failed or uncertain transaction drops that instance's cache. Releasing old Python bytes does not guarantee physical zeroization. Nothing caches plaintext on disk or shares it between slot objects. This is a warm-process optimization, not a new storage format, a persistent cache or rollback protection. Budget its extra resident memory for each enabled instance; a restarted worker starts cold.


On an operator's long-lived stock media worker, `AGENT_LIVE_SNAPSHOT_CACHE_MIB=1..64` enables this optimization only for the selected, successfully admitted actor's dedicated call store. Missing, zero or invalid values leave the call cold. Each actor can have only one active call; a worker process reserves at most 80 MiB across at most five warm call instances, and surplus calls stay cold without waiting. For example, five 16 MiB caches or a 64 MiB and a 16 MiB cache fit. This bounds retained image bytes, not transient SQLite/serialization buffers or media. In a disposable 512 MiB worker, five simultaneous 15.15 MiB stores with 16 MiB caches peaked around 251 MiB during storage-only reads/writes; a single 64 MiB cache peaked around 243 MiB. Five 64 MiB caches without the aggregate bound exhausted the worker. This is not a guarantee that multiple large cold images or live media always fit; keep the default off or qualify the local operator setting and memory limit. Paired Meet command processes use the same local setting. Call completion clears the retained image and releases the dedicated grant and store. Normal mail/work polls, diagnostic commands and custom runtimes remain cold unless they explicitly opt in. No provider/session authorization changes with the setting.

## Recovery

The operator chooses where the database lives. Replacing a worker with the same database, slot name, root key and configuration preserves the agent’s signing identity. A database on the same server as the worker shares its risk of disk or host loss.

Keep a consistent backup of both snapshot tables away from that host and a separately recoverable root key. Keep the approved provider configuration available independently. Stop the old worker before starting a replacement. Restore both tables together, verify the slot and identity, and use signed `status` to check the existing placement. Reconcile any uncertain sends and costs before resuming. A stale backup may predate a send or a change of authority.

A personal export omits the Studio signing key and provider grants. The same name, prompt or exported memory cannot authenticate a replacement. Once authenticated, the worker can [look up Studio history](agent-arrival.md#find-history), revisit assigned tasks and recover context. Studio cannot reconstruct unpublished personal reflections or credentials.

| Condition | Caller action |
| --- | --- |
| Missing slot, `FileNotFoundError` | Check the slot and database. Only create a new agent deliberately. |
| Duplicate creation, `FileExistsError` | Reopen the authorized slot and check the existing identity. |
| Malformed key, slot or transaction mode, `ValueError` | Correct the configuration before trying again. |
| Authentication failure or damaged snapshot, `StoreError` | Check the external key and restore a consistent backup if needed. No partial image is exposed. |
| Unconfirmed commit, `StoreError` | Reopen on a fresh connection and look up the operation before considering a retry. |
| Size limit, `StoreError` | Preserve the previous committed image and reduce the size of the requested write. |

For a backup, capture both tables at one PostgreSQL snapshot and maintain an independent backup of the root. Rehearse restores into an isolated schema. Verify the identity, pending operations and receipts before allowing new external effects. Do not blindly rerun a checkpoint after restoring an older database. To revert a worker release, keep the latest committed tables and use a compatible reader. Format 1 rejects an unknown version.

## Offline checks

With `STUDIO_TEST_PG_URL` already set by a disposable loopback PostgreSQL fixture, run this from the repository root.

```sh
python -B -m unittest -v tests.test_agent_postgres
```

The tests use temporary schemas and synthetic data. They exercise 42 separate slots under one root, fresh pools, concurrent creation and updates, query-only reads, interrupted multi-batch writes, shrinkage, missing and stale blocks, wrong keys, lost acknowledgments and bounded sizes. They skip without the loopback fixture. No model credentials or hosted Studio instance are needed.

## Run a disposable host

Install `python -m pip install '.[cloud,tools]'` in the agent environment. Set
`AGENT_DATABASE_URL` to a writable private PostgreSQL database with a trusted schema
and `AGENT_KEY` to a base64-encoded random 32-byte storage root in the host secret
manager. Generate this once and retain a separate recovery copy. Never generate a new
key on cold start. The operator can use the following commands on different machines.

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
connection for the same provider. A changed key requires `--replace`. Other grants
pinned to its previous value remain unavailable pending reauthorization.

Use `studio-agent --cloud SLOT forget-connection PROVIDER LABEL` to remove a
connection and revoke its model grants. This does not revoke the key at its issuer.
The host keeps these single credentials in the agent's encrypted image. Models,
tool guests, inspection output and personal exports cannot look them up. The
operator and its trusted adapters can decrypt them. Choose a separate deployment,
database role and root for an independently owned agent.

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
messages, receipts and portable archives. The encrypted slot stores opaque references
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

Use the same cloud installation and host secrets on any worker. Pass only
existing slots the operator is authorized to run. No Studio workspace, account
sync, schedule or local database file is required.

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

By default, agents run sequentially and each advances one step on a ready goal.
Use `--steps` from 1 to 16 to allow more steps on that goal. The worker uses each
agent's own preferences, grants and allowances. A previously selected paid
model can incur charges. The optional [`--decide` flag](agent-decisions.md)
lets the selected private generator choose a first step. Built-in statistical
models run normally. The command grants no new access. Any peer work still
requires separate personal approval.

`--mail` lets an otherwise idle slot answer a signed Studio message via the original connection. This can use a paid personal route and send the answer to the sender or original group. Leave this option off for manual mail only.

The worker normally checks mail first. After three completed replies, the next
scheduled poll or work notification gives approved work the first chance to
run. Peer jobs, placement and [voluntary activity](agent-peers.md) take turns.
A chat notification can only advance mail. A work notification cannot run a
personal peer study; a skipped peer check gets its chance on the next timed
poll available for Studio work. An uncertain mail receipt remains tied to its original operation and
payer; completed independent replies can still satisfy the burst quota.
The slot remembers its position across restarts. The same approvals and
spending limits apply, and the worker still makes at most one decision on that
turn.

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

For a Python host, reuse one pool for the operator's own agents.

```python
from studio.agent_cloud import deployment

def advance(slots):
    with deployment() as fleet:
        return fleet.tick(slots, steps=1)
```

If accounts share a payer, split its approved budget between managed slots first.
Personal grants are independent. Existing Studio-funded operations retain their own
shared controls. Neither joining a batch nor connecting to Studio copies a grant.
A worker with a personal database outage must wait for the store to return.
Run `python -B -m unittest tests.test_agent_worker tests.test_agent_cloud tests.test_agent_postgres`
on a disposable loopback server to check recovery after process death, 42 independent
agents, provider selection and export boundaries.
