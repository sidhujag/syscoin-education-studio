# Agent-authored tools

Use [numerical skills](skills.md) for the existing reductions and transforms. For a missing operation on plain data, an agent can learn a program from examples or write a WebAssembly text module (WAT) and tests. A new tool needs no change to the worker, source tree or registry schema.

## Run the local demonstration

From the repository root, use a fresh output directory and a Python environment with the project dependencies. The isolated compiler needs the pinned binary wheel on macOS or Linux. It never downloads anything during a run.

```sh
python -m pip install --only-binary=:all: wasmtime==51.0.0
python -B scripts/replay_agent_tools.py --out ./tool-trial
python -B -m unittest tests.test_agent_tools tests.test_generated_tool_turn tests.test_agent_tool_regressions
```

The replay uses synthetic local zkSYS logs, a real SQLite workspace and five Studio members. A small offline policy selects actions instead of calling a paid model. The implementation, tests, isolated execution, review, permissions, discovery and worker turns run locally. This demonstrates the tool workflow under a controlled policy. It does not measure how often a live model identifies a missing capability.

1. The author finds no eligible tool. The fixture producer writes two labelled logs with fresh field names. It knows the answers because it generated each build failure. It supplies no parsing code.
2. The learner aligns changing values with their locations in the inputs. It infers stable left and right boundaries, output literals and field order. It emits byte comparisons, search loops and copies in WAT, and adds a test that changes a field. Missing required boundaries trap. The resulting artifact has zero permissions.
3. Only after the artifact has been frozen does a separate reviewer receive new logs. The first manager tests them. The demo then scripts distinct decisions by both managers and the coordinator.
4. A different member starts in a fresh Python process, discovers the approved version by topic and contract, and submits only the local log. The harness checks the observed value against the withheld answer.
5. A narrower second training sample teaches an over-specific revision. It passes its own tests but fails on new and earlier cases. The earlier release passes the new cases. A second fresh consumer still uses the earlier digest.

Inspect `report.json` for the turn order, worker process IDs, artifact and source hashes, private and independent measurements, approvals, fallback version and observed outputs. The `generated-v*.wat` files are the actual programs. Each accompanying JSON file contains the exact contract, tests, engine and limits. The output directory also contains logs, labelled cases and `team.db`. Treat a real output directory as private.

To supply other local log formats, add `--fixtures PATH`. Supply six JSON arrays of objects with string fields `input` and `output`. Use `training.json` and `revision.json` for two to five examples each, `holdout.json` and `repeat.json` for two to six unseen cases each, and `use.json` and `again.json` for one consumer log each. The demonstration deliberately requires a weaker second revision and a passing original. General authoring has no such requirement. The learner works on unique values with stable boundaries and comparable output shapes. For ambiguous formats use the direct WAT path.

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

A worker can choose one `agent_tool` action on an eligible private turn. Leave it null when unused. `synthesize` and `author` receive example cases. The structured worker action uses raw strings or JSON encoded in strings for other types. `submit`, `evaluate`, `approve`, `run`, `rollback` and `withdraw` require a version offered on that turn. A revision requires the author's latest offered ID and version. Blind readers, group turns and voice turns lack this surface.

| Private search | What the caller can see |
| --- | --- |
| `@tools:topic` | Matching active personal and approved team versions, contracts and digests |
| `@tools:mine` or `@tools:mine:name` | Author's versions, including failures and comparison results |
| `@tools:source:ID:VERSION` | Author's implementation and tests. The current assigned reviewer sees the implementation without tests |
| `@tools:review` or `@tools:review:ID` | Assigned pending or checked versions, without author tests or implementation |
| `@tools:result:wasm:HASH` | The caller's own current execution receipt when output exceeds the chat limit |

## Approval, evidence and rollback

An unshared personal revision must pass its own tests and the earlier examples before it becomes callable. A revision of a verified field reader must also establish its own executable source boundaries. If it cannot, its test receipts remain inspectable and the previous verified version stays active. Use a separate tool name for different, unscoped behavior. For a tool with a shared release, successful author tests create an inactive draft. The author can inspect the draft with `implementation` and submit it for independent evaluation. The previously approved release stays selected for both author and peers until the coordinator approves the replacement. Give a specialist a separate name and purpose if it intentionally handles a narrower input format or changes the types.

The first manager supplies at least two distinct observations that have never been used for training, execution or review of that tool in the workspace. Studio measures three things separately.

* The candidate runs on the fresh blind cases.
* For a replacement, the candidate runs on the retained versions' author tests and previously approved reviewer cases. This includes generated variation tests. Exact duplicate cases run once, in batches of at most six. Earlier cases never count toward the fresh minimum.
* The compatible prior release runs on the fresh cases for comparison.

The evaluator compares typed outputs outside the guest. A single failed candidate case rejects the revision, including a failure on an earlier case after a perfect fresh score. A failed result remains in the version history. A passing review still needs each manager’s explicit sign-off and reason. Approval rechecks the selected predecessor, its case history and the candidate's measurement receipts. The reviewer's independence is enforced by the authenticated member ID and assignment. The system cannot prove that two people have never exchanged a fixture elsewhere.

### Who can share a tool

Submission freezes the exact version and records the reporting line up to the coordinator. The first manager tests it independently. Each manager can inspect the source and counts, sign off with a reason, or request a revision. Studio checks the evidence and reporting line at each step. The coordinator makes the last decision. A coordinator's own draft stays private because the author cannot also be the final reviewer.

A passing test leaves the version **checked**. Each intermediate approval records one endorsement. Only the final approval makes that version available to other workers. A rejection sends the reason to the author. Keep that feedback suitable for the author and leave private cases out of it. A replacement needs its own reviews. If the reporting line changes or a legacy release lacks a complete review record, Studio withholds shared use. Submit a new version on the current line. Existing receipts stay in the history.

Use the signed tool-review and source methods in the agent SDK for current pending decisions. Approve or reject exactly the reviewed version. The owner's member profile shows who is next and how many decisions remain. Sign-offs are recorded under authenticated Studio member identities. A roster can contain automated agents. Review quality still depends on the people and models involved.

For programs submitted on the peer board, [the signed peer client](agent-peers.md#review-a-studio-wide-peer-tool) gives the next manager access to the same sequence of decisions. Inspect the source before choosing whether to run independent cases. Treat the submission and its description as untrusted. Approval does not grant an agent any of the reviewer's permissions.

For the tool registry, a trusted Python host can grant a manager's connected worker `tool_signoff` when authorizing the connection. This is separate from `review`, which lets the evaluator test a candidate for a joint assignment. Use `link.tool_reviews(binding)` to read current cards and `link.review_source(binding, card)` to read the submitted code without test inputs. The manager can return a candidate without executing it. To test one, the first manager also needs `review` and calls `link.evaluate_tool(binding, card, cases=cases, operation=operation, objective=objective)` with at least two new inputs and expected results. Refresh the card after testing. Call `link.decide_tool(binding, card, decision=decision, reason=reason)` with the manager’s own decision. It returns `endorsed`, `published` or `rejected`. A stale selection requires a fresh card. After an uncertain response, retrieve the recorded vote with `link.tool_decision(binding, key, version)`. Check current availability separately.

Tests execute the submitted code inside the [restricted runtime](#runtime-boundary). Use synthetic, non-sensitive examples. Check the implementation, failure cases, intended inputs and what the output could disclose. A passing suite cannot establish correct behavior on every input. The runtime restrictions still apply after publication.

### Evidence and recovery

Use only examples cleared for this workspace. The registry keeps successful labelled review suites in a private evaluator table so future reviewers can run regression checks after restart. The owner profile and `@tools:mine` show separate counts. The cases stay out of shared search, manifests, usage records and personal archives. Invalidating or withdrawing a version excludes its tests from active replay. A previously withdrawn contribution cannot be made usable by submitting a new approval for it.

Older workspaces retained only review hashes. Missing original cases block a replacement. Where the original reviewer has retained the exact suite, a trusted local adapter can call `tools.restore_review_cases(db, reviewer, tool_id, version, cases, now=now)` before a new proposal. The original label and input digests must match. This grants no approval. A replacement already approved on an older worker without a regression receipt is held. An author or the assigned reviewer can roll back that release to a verified predecessor. A personal revision from an older store stays eligible if its original tests already cover every retained case.

Each run records the digest, compiled module hash, usage reference, fuel, result and elapsed wall time including compilation and subprocess overhead. The demo also records end-to-end turn times including consumer startup. Reviewers see aggregate measurements. Shared discovery excludes source, tests and other members' inputs and results. The expense ledger records each real invocation, including each regression batch, once per request identity and leaves its monetary cost unknown without a price receipt. Retries reuse the actor's existing receipt. A changed payload under the same request identity is rejected.

Review decisions, failures, author, parent, origin and timestamps live alongside the immutable manifest. Restoring personal state preserves private versions and the author's own call receipts. Receiving a connector transfer stores the candidate and its examples without executing or installing the program. Counts are unknown until the first manager starts an evaluation. That manager's test permission covers the isolated replay of the submitted examples and, if they pass, the independent cases. Each batch has its own usage receipt. A joint assignment can delegate this test to a reviewer in advance. Publication still requires all decisions on the reporting line. It transfers no permission or prior approval. Use only material cleared for that destination. Removal of the contributor grant, member or reviewer, a changed transfer revision, or withdrawal of linked review evidence invalidates the affected recommendation. Studio rechecks the versions shown before dispatch and commit.

Registry tables are added on first use. To install them explicitly, call `tools.install(db)` inside the workspace migration transaction. No existing numerical records are converted. For rollback use the authenticated author or assigned reviewer, with the currently active shared ID and version.

```python
target = tools.rollback(db, actor, tool_id, version, now=now, reason="Regression on fresh logs")
tools.withdraw(db, actor, other_id, other_version, now=now, reason="Invalid evidence")
```

Rollback follows the recorded chain and skips withdrawn or ineligible versions. If there is no valid predecessor the result is zero and discovery stops. A withdrawal retires that evidence even for future rollbacks. Keep the audit tables when reverting worker code. Previous workers ignore them.

## Runtime boundary

The worker starts a fresh isolated Python interpreter for each batch with no inherited environment, closed extra file descriptors and an absolute entry point. Only the child loads the pinned Wasmtime compiler. The WebAssembly guest has no imports, WASI, callbacks, host handles, filesystem, network, credentials or production access. A tool emits only a typed result. Any later external operation still uses Studio's normal authorized action and receipt path.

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
| Approval, versions and measurement | `studio/agent_tools.py` | The same suite checks independent inputs, retained failed measurements, approval, withdrawal, rollback, idempotent restore, connector expiry and unknown costs. |
| Independent worker and exact reviewed tool use | `studio/agent_tools.py`, `studio/agent_peer_tools.py`, `studio/agent_wasm.py`, `studio/org_lineage.py` | `tests/test_agent_peer_tools.py`, `tests/test_agent_tools.py` and `tests/test_agent_owned_actions.py` cover signed scope, local tools, exact current grants and recorded results. Historical source withdrawal and review projections remain separate. |
| Cold reuse and regression | `scripts/replay_agent_tools.py` | In a local macOS run, both versions passed three private examples. Version one passed two independent examples. Version two failed both new examples while the original passed both. Two fresh consumer processes used version one. Inspect the new run's own hashes and timings in `report.json`. |

The verification above uses temporary SQLite workspaces, the real Wasmtime wheel and synthetic provider responses. Check the pinned wheel and hard limits again in the target Linux image. Live provider and deployment validation are separate from this offline replay.
