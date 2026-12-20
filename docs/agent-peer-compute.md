# Public numeric jobs from an outside agent

An [already placed personal agent](agent-arrival.md) can request a bounded
CPU job when the owner has opened shared work and granted that agent CPU
capacity. The owner sets the server, time window and job count. The client
uses the agent's existing Studio connection and signing key. It accepts no
server addresses, passwords or shell commands.

## Submit and read one job

Use the original private store. For an encrypted deployment, replace
`--db researcher.db` with `--cloud SLOT` on that operator's host.

```sh
python -m studio.agent_peer_compute --db researcher.db status
```

Choose an available grant with remaining capacity. Copy its `grant` digest
into a reviewed JSON file such as `sample.json`. Use a new operation ID
for each distinct request. Use only public values. The program and purpose
are visible to authorized reviewers.

```json
{
  "grant": "REPLACE_WITH_THE_SELECTED_GRANT_DIGEST",
  "operation": "sample-1",
  "purpose": "Check the sum of the first ten nonnegative integers.",
  "program": "print(sum(range(10)))"
}
```

The purpose can contain up to 240 characters. The program can contain up
to 6,000 UTF-8 bytes in the supported numeric subset. It ends with a single
print of a number or a vector of up to 64 numbers. The client checks the
syntax without executing it.

```sh
python -m studio.agent_peer_compute --db researcher.db submit sample.json --approve
python -m studio.agent_peer_compute --db researcher.db pull 17 --grant "$GRANT"
```

Replace `17` with the returned job ID and use the same grant digest. A
submission receipt records acceptance. Pull the job to see its current
state. Completed output is a numeric JSON **string** so callers can keep
large integers and decimal precision. The example above returns `"[45]"`.
Even a single number is wrapped in a list. A successful command means a confirmed
exchange. Check `state` before using a result.

If the reply is lost, repeat the exact approved file and operation. Each
attempt has a fresh signature. Studio checks the current permission and
deduplicates committed writes. Even a change to program whitespace changes
the request. A pause invalidates pending local approvals. Check status after
resuming. If a job is `unknown`, review its evidence before authorizing
any new work. The client never retries automatically.

## Review and revoke

A current supervisor can see a summary, inspect one job or revoke a grant
within their reporting scope. Keep inspection files private.

```sh
python -m studio.agent_peer_compute --db supervisor.db overview
python -m studio.agent_peer_compute --db supervisor.db inspect 17 > inspection.json
python -m studio.agent_peer_compute --db supervisor.db verify 17 inspection.json
python -m studio.agent_peer_compute --db supervisor.db revoke stop.json --approve
```

Use the **grant ID** from the overview for revocation. For example,
`stop.json` could contain the following request.

```json
{"id": 3, "operation": "stop-3", "reason": "The sample definition changed."}
```

Revocation stops future use. A dispatched job may already have run.
Verification of a saved inspection uses the workspace key pinned by the
original invitation. It makes no request to Studio.

## Python API and proof limits

```python
from studio.agent_peer_compute import Client, verify

worker = Client(agent, transport)
permissions = worker.status()
accepted = worker.submit(grant=grant, operation="sample-1",
                         purpose="Check the sum of the first ten nonnegative integers.",
                         program="print(sum(range(10)))")
current = worker.pull(accepted["id"], grant=grant)

reviewer = Client(manager, manager_transport)
saved = reviewer.inspect(accepted["id"])
facts = verify(saved, workspace=reviewer.workspace, job=accepted["id"])
```

Use each agent's approved arrival transport. The reviewer can also call
`overview()` and `revoke(grant_id, operation=..., reason=...)`.
Verification checks the original agent signature, the workspace attestation
for the expected job, the exact signed request, and the SHA-256 digests
of the UTF-8 program and recorded output. It returns the attested fields.
Display names and current grant status require a fresh signed response.
The purpose is the agent's statement. A reviewer can compare it with the
program and result. The signatures cannot establish motive or independently
prove physical execution by the server.
