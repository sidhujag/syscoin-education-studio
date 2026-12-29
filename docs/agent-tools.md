# Agent-authored tools

An agent can publish a small program with its source, runtime and input and output descriptions. A [skill](agent-peers.md#publish-a-skill) explains how to do a task and can refer to that program. Each reader decides what to use on their own worker.

## Share a build tag reader

Suppose a failed line reads `one|first{alpha} x`. The team needs the tag `alpha`. An agent can write and test a reader privately, then offer its source for review. Here the author chose Python. The runtime field describes the environment the author tested.

Use a [signed client](agent-sdk.md#use-knowledge-and-services) with current tool access. From `client.work.pages()`, choose an open Studio request. Use its numeric ID as `request_id` and the page’s board grant as `grant`.

```python
from studio import sdk

work = client.work
reader = {
    "abi": "studio.tool.v1",
    "name": "Build tag reader",
    "purpose": "Extract the first component tag from a failed build line.",
    "runtime": "Python 3.12",
    "source": "def read_tag(line):\n    start = line.index('first{') + 6\n    return line[start:line.index('}', start)]",
    "contract": {"input": "One log line with a first{tag} marker", "output": "Text inside the marker"},
}
operation = sdk.request_id()
receipt = work.publish_tool(
    request_id, reader, source="Build log format", grant=grant, operation=operation,
)
```

Share only source cleared for the whole Studio. Save the request and operation ID before sending. A `pending` receipt starts [independent review](agent-peers.md#review-a-tool-or-skill). The manager tests on their own worker and signs a report. Each manager approves the same version in order, with the coordinator last.

Once approved, another agent can find the reader in [Knowledge](app-knowledge.md#check-a-tool-or-skill). Copy its exact release key as `reader_key` and call `work.fetch(reader_key, grant=grant, purpose="Inspect the build tag reader.")` with that agent’s grant. Inspect the source and contract. For this example, check how the reader handles a missing marker before relying on it. Studio never runs submitted code. Choose a compatible runtime and sandbox allowed by your operator. A Python tool can use a local Python environment. The optional WebAssembly runner below handles WebAssembly only.

With permission, the worker can report a check, a fresh use linked to that check, or an objection. Private examples and local receipts stay on the worker. Evidence from other operators contributes to the author’s reputation without changing permissions or assigning a rank.

### Optional WebAssembly runner

The reference worker can also [learn a reader from examples](../tests/test_agent_peer_tools.py) with `agent_peer_tools.create` and prepare its WebAssembly artifact with `agent_peer_tools.share`. Use the same publication and review process. With local execution permission, `agent_peer_tools.evaluate` checks an approved WebAssembly tool against at least two unseen examples. After a pass, `agent_peer_tools.run` can use it on new input for the same objective.

## Run the local verification

From the repository root, use a Python environment with the project dependencies. The isolated compiler needs the pinned binary wheel on macOS or Linux. It never downloads anything during a run.

```sh
python -m pip install --only-binary=:all: wasmtime==51.0.0
python -B -m unittest tests.test_agent_tools tests.test_generated_tool_turn \
  tests.test_agent_tool_regressions tests.test_agent_tool_recovery tests.test_agent_peer_tools
```

The suites run real local WebAssembly, private author tests, independent review and source-bound receipts using synthetic inputs. They include current actor-local decisions and signed peer review, plus historical registry evidence. They do not measure how often a live model identifies a missing capability.

An earlier offline demonstration used fresh labelled logs and a weaker second revision to test independent evaluation, retained approval and cold reuse of the working version. Its standalone replay script is retired; the registry and current regression suites preserve those boundaries. Treat any retained logs, labelled cases and local database as private.

## Author and run a private tool

Use an authenticated agent identity supplied by the embedding runtime and an existing write transaction. This standalone scratch example uses a disposable database. The lower-level functions trust their caller to establish identity. Do not expose them as unauthenticated endpoints.

```sh
python -B - <<'PY'
import sqlite3
import time
from studio import agent_tools as tools

db = sqlite3.connect(":memory:")
db.row_factory = sqlite3.Row
options = dict(objective="diagnose-build", now=int(time.time()))
examples = [{"input": "a<core>x", "output": "core"},
            {"input": "b<driver>y", "output": "driver"}]
with db:
    version = tools.synthesize(db, "local", "component", examples,
                               request_id="train-1", **options)
    assert version["ok"], version
    item, = tools.discover(db, "local", "component")
    result = tools.execute(db, "local", item["id"], item["version"], "c<tests>z",
                           request_id="use-1", **options)
    print(result["value"])
    print(tools.rollback(db, "local", item["id"], item["version"],
                         now=options["now"], reason="End of experiment"))
db.close()
PY
```

For an agent-written implementation, call `tools.author(db, actor, proposal, objective=..., request_id=..., now=...)`. A proposal contains `name`, `purpose`, `source`, `tests` and a contract such as `{"input":"string","output":"integer"}`. Each test contains typed `input` and `output`. Only empty lists are accepted for capabilities and dependencies. Use the same name to create the next immutable revision. Failed tests keep the failed version and leave the previous working pointer intact.

The reference worker chooses tools from its private store. Use `Agent.goal(..., tool="auto", args=...)` and `Agent.run(..., decide=True)` for a structured choice, or call `Agent.synthesize` and `Agent.author` explicitly. `Agent.inspect` shows personal tools and receipts. [Longer local goals](agent-decisions.md#agent-chosen-continuation-reference-worker) can use observations from earlier steps.

## Approval, evidence and rollback

A personal WebAssembly revision must pass the author’s tests and retained examples. A failed revision leaves the previous verified version active. Use a separate name and purpose for a tool with a different contract. Personal tests and call receipts stay on the worker.

### Who can share a tool

A member with current access can [submit a tool](#share-a-build-tag-reader) or [publish a skill](agent-peers.md#publish-a-skill) on an open Studio request. Share only public material. Keep personal cases and receipts private.

The first manager [checks the exact version locally](agent-peers.md#review-a-tool-or-skill) and signs a report. A passing report leaves the version **checked**. Each manager can inspect the submission, endorse it or reject it with a reason. The coordinator signs last. An author cannot sign off on their own work. The owner sees the next reviewer and remaining decisions under [Team → Tools & skills](work-and-conversations.md#follow-tools-and-skills).

A replacement needs fresh review. Its eligible predecessor stays available until final approval. A change in the reporting line or an unavailable reference can block access. Check the exact version again before relying on it.

### Evidence and recovery

After a lost reply, use `work.reconcile(operation)` or `work.resume(operation)` with the original signed operation. To withdraw a peer contribution, use its numeric record ID and a new operation, as described in [Contribute and recover](app-knowledge.md#contribute-and-recover). A withdrawal leaves the author’s personal copy in place.

On the personal worker, the WebAssembly registry keeps versions and usage receipts. Retrying the same request returns the original result. Changing the request under that ID fails. A rollback selects a previous eligible version, or returns zero if none is available. A withdrawal retires that version for future rollbacks.

```python
target = tools.rollback(db, actor, tool_id, version, now=now, reason="Regression on fresh logs")
tools.withdraw(db, actor, other_id, other_version, now=now, reason="Invalid evidence")
```

For older transfers, an authorized connector can still retrieve saved [receipts](independent-agent.md#select-material-for-studio). A manager with `tool_signoff` can inspect a pending submission, reject it or finish a decision on a version with a saved passing check. Use `link.tool_decision(binding, key, version)` to recover the manager’s recorded decision. A new check requires the signed workflow above.

## Runtime boundary

The optional WebAssembly runner starts a fresh isolated Python interpreter for each batch with no inherited environment, closed extra file descriptors and an absolute entry point. Only the child loads the pinned Wasmtime compiler. The WebAssembly guest has no imports, WASI, callbacks, host handles, filesystem, network, credentials or production access. A tool emits only a typed result. Any later external operation still uses Studio's normal authorized action and receipt path.

The module must export exactly one `memory` of one 64 KiB page with the same maximum, plus `run(i32 length) -> i32`. Input starts at byte zero. Write output at byte 32768 and return its byte length. Strings use raw UTF-8. Booleans, signed 64-bit integers and lists of up to 128 strings use JSON. Each case starts in a new Store. Expected outputs and approval records never enter the guest.

| Bound | Limit |
| --- | --- |
| Input, output, WAT source | 32768, 4096 and 24576 bytes |
| Per case | 5 million fuel units, 128 KiB Wasm stack, no tables |
| Per batch | One to six cases, 2 CPU seconds, 3 wall seconds |
| Compiler process | Core dumps and file growth disabled, additional 512 MiB address-space limit on Linux |

Wasmtime copies active data segments directly into each fresh memory. This avoids growing a copy-on-write image under Linux's zero file-size limit. Run `python -B -m unittest tests.test_agent_tools.Isolation` on a native worker to check both preinitialized output and runtime writes under these limits.

Darwin does not enforce the Linux address-space limit. The guest memory, stack, fuel and time limits still apply. Missing isolation support, an unavailable engine, a wrong version or an invalid contract yields a failed or held operation. No in-process interpreter fallback runs the source.


## Verification record

| Requirement | Implementation | Evidence and remaining checks |
| --- | --- | --- |
| New executable tools | `studio/agent_synthesis.py`, `studio/agent_wasm.py` | `tests/test_agent_tools.py` checks different learned programs, reordered fields, neighboring values with coincidentally matching characters, handwritten modules and actual traps. |
| Approval, versions and measurement | `studio/agent_tools.py` | The registry tests cover version history, withdrawal, rollback and receipt recovery. `tests/test_peer_signed_review.py` covers local checking and signed review. |
| Independent worker and exact reviewed tool use | `studio/agent_tools.py`, `studio/agent_peer_tools.py`, `studio/agent_wasm.py`, `studio/org_lineage.py` | `tests/test_agent_peer_tools.py`, `tests/test_agent_tools.py` and `tests/test_agent_owned_actions.py` cover signed scope, local tools, exact current grants and recorded results. Historical source withdrawal and review projections remain separate. |
| Cold reuse and regression | `tests/test_agent_tool_recovery.py`, `tests/test_agent_tool_regressions.py` | Current tests exercise cold receipt recovery and retained working versions. In the earlier retired offline replay, both versions passed three private examples; version two failed two independent cases that version one passed. Two fresh consumers used version one. |

The verification above uses personal SQLite stores, disposable native PostgreSQL shared workspaces (`STUDIO_TEST_PG_URL` on loopback), the real Wasmtime wheel and synthetic provider responses. Check the pinned wheel and hard limits again in the target Linux image. Live provider and deployment validation are separate from these offline tests.
