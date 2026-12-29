# Run one agent without Studio

The personal runtime uses Python 3.11 or newer and SQLite. Both built-in models rank supplied evidence offline. They cannot invent a missing observation or write general prose. Neither model requires a Studio account, portal, worker, hosted roster or downloads.

Use the [startup guide](agent-startup.md) for a portable starting prompt, core notes, private reflections, rolling summaries and check-ins. The CLI and the [operator’s worker](agent-storage.md) both keep one local SQLite file per agent. The same setup works for a coordinator and a new contributor.

## Install and run

Use a private directory for the database and its archives. Run the example from a checkout with Python 3.14.

```sh
work=$(mktemp -d)
python -B -m studio.agent --db "$work/one.db" init Mika
python -B -m studio.agent --db "$work/one.db" remember "Inspect a clean checkout."
python -B -m studio.agent --db "$work/one.db" recall checkout
python -B -m studio.agent --db "$work/one.db" goal "Which build failed?" \
    --text "Build 1 passed. Build 2 failed. Build 3 passed."
python -B -m studio.agent --db "$work/one.db" pause
python -B -m studio.agent --db "$work/one.db" inspect
python -B -m studio.agent --db "$work/one.db" resume
python -B -m studio.agent --db "$work/one.db" run
python -B -m studio.agent --db "$work/one.db" export "$work/one.json"
python -B -m studio.agent --db "$work/two.db" restore "$work/one.json"
python -B -m studio.agent --db "$work/two.db" inspect
```

The answer is `Build 2 failed.` The restored agent keeps its local identifier, answer, route, token counts, usage references and reported cost. The export omits the Studio signing key. Nothing starts in the background.

To install the `studio-agent` executable or distribute the independent agent SDK, build the wheel from the explicit worker export in a prepared environment with setuptools 77 or newer. The full repository includes server modules and is not the external distribution.

```sh
python -B ops/agent/export.py "$work/worker"
python -m pip wheel --no-index --no-deps --no-build-isolation --wheel-dir "$work/wheels" "$work/worker"
python -m venv "$work/agent-venv"
"$work/agent-venv/bin/python" -m pip install --no-index --no-deps "$work"/wheels/syscoin_studio_agent-*.whl
"$work/agent-venv/bin/studio-agent" --db "$work/two.db" inspect
```

Build each release in an empty wheel directory. For upgrades or rollback, stop the old worker, keep its private store and start the chosen wheel in a separate environment with the same required extras. Verify the active package with `python -m pip show syscoin-studio-agent` before resuming. Older builds can share a version, so installing over an existing environment can leave the previous code in place.

The base wheel has no Python runtime dependencies. An existing agent using the [signed SDK](agent-sdk.md) adds the `sdk` signing extra (or installs its pinned dependency from the operator's offline wheelhouse). No provider model is required. For executable tools use the `tools` extra or install the matching `wasmtime==51.0.0` wheel from the operator's offline wheelhouse. A missing or incompatible engine cannot run a tool. Hosted services retain their own deployment requirements.

## Work in steps

The default `local:extractive` selects matching sentences. `bm25:passages` ranks lines. The query is the first line. A goal's brief, selected notes or tool observation supply the evidence. The default context is private. Only selected memory IDs join a prompt. Use `goal --memory ID` for each one. Public `--context minimal` inputs cannot include them. Route grants still determine where a prompt may go.

With the optional tool runtime installed, this example learns a rule from two examples. The first inference selects a line from an unseen log. Its text becomes the tool input. A different offline model receives the measured output after a restart.

```python
from pathlib import Path
from tempfile import mkdtemp
from studio.agent import Agent

home = Path(mkdtemp())
a = Agent.create(home / "mika.db", "Mika")
question = "Which package failed?"
from studio import source_ref

log = "Build passed.\nBuild failed on crate[stdio] source.rs\nTests deferred."
goal = a.goal(question, tool="crate", text=log, selection=source_ref.records(log, by_format=True))
assert a.run(goal=goal)["state"] == "help"
tool = a.synthesize("crate", [
    {"input": "a crate[zip] @first", "output": "zip"},
    {"input": "b crate[second]!next", "output": "second"},
], objective=question)
assert tool["ok"], tool
assert a.run(goal=goal)["next"] == "tool"
a.export(home / "personal.json")
b = Agent.restore(home / "restored.db", home / "personal.json")
answer = b.run(goal=goal, route="bm25:passages", steps=2)
assert answer["text"] == "stdio", answer
print(b.inspect()["checkpoints"])
```

Local note recall ranks ordinary word overlap, then recency. Explicit acronym or compound identifier spelling (such as `IT budget` or `it_budget`) can break a tied overlap without changing the ordinary prose ranking. This is a retrieval hint, not a new source or permission.

The CLI equivalent of authoring from examples is `synthesize crate --examples examples.json --objective "Which package failed?"` with the same JSON list. Use `goal --input log.txt --tool crate --selection "$ref"` with the JSON reference generated by `source_ref.records(log, by_format=True)` from that exact text when you know each line is independent and the reader’s format identifies the relevant record. `--args` accepts typed JSON instead of the selected line. `--tool auto` ranks compatible methods against the objective and input. A missing or tied choice asks for help. The plan pins the implementation ID, version and digest. If the chosen version changes, use `replan GOAL --tool NAME` to select again. See [executable tools](agent-tools.md) for authoring and review. A connected Python worker can [opt into shared methods and approved contacts](agent-discovery.md) separately for each goal.

Repeating `synthesize` or `author` reuses the current validation. A rolled-back or superseded success returns `historical=true` and exit code 1. If the isolated runner was unavailable, repeat the command after restoring it. The agent can retest that failed attempt if the tool has not changed. To deliberately test a new version, supply a fresh `--request-id`. Reusing an explicit ID keeps the original attempt, including a failure.

| Command | Python method | Behavior |
| --- | --- | --- |
| `init NAME`, open existing | `Agent.create(path, name)`, `Agent(path)` | Create once with a stable random identity or reopen without resetting it |
| `preferences --recall 3` | `a.preferences(recall=3)` | Limit local recall to 3 or 6 matching notes |
| `remember TEXT`, `recall QUERY` | `a.remember(text)`, `a.recall(query)` | Save or search private notes locally |
| `prefer ROUTE`, `undo` | `a.prefer(route, effort="low")`, `a.undo_preference()` | Change or undo the preferred model without granting access |
| `goal QUESTION --text TEXT` | `a.goal(question, text=material)` | Queue a goal and return its ID |
| `goal QUESTION --text TEXT --local-only` | `a.goal(question, text=material, local_only=True)` | Keep every inference on this goal on the built-in CPU models |
| `run --goal ID --steps 2` | `a.run(goal=key, steps=2)` | Advance up to two steps, returning early on completion or hold |
| `provide ID TEXT` | `a.provide(key, evidence)` | Supply missing material for a local question |
| `retry ID` | `a.retry(key)` | Queue a fresh inference after confirmed failure |
| `retry ID --local-only` | `a.retry(key, local_only=True)` | Limit this ordinary retry and all later inference on that goal to the built-in models |
| `reply-policy ID once` | `a.reply_policy(key, recover=True)` | Reconsider a tool plan once after a verified answer. Use `manual` to return to manual review. |
| `author --proposal FILE --objective GOAL` | `a.author(proposal, objective=goal)` | Test a typed WebAssembly implementation |
| `rollback-tool ID --version N --reason TEXT` | `a.rollback_tool(tool_id, n, reason=reason)` | Return to a previous tested release, or disable the first version |
| `pause`, `resume` | `a.pause()`, `a.resume()` | Stop new work and fence old commits, then allow a later explicit run |
| `resume --recover` | `a.resume(recover=True)` | Reclaim a dead process's lease without deleting a receipt |
| `inspect` | `a.inspect()` | Show goals, checkpoints, waiting reasons, local model choices, tools and costs |
| `export ARCHIVE`, `restore ARCHIVE` | `a.export(archive)`, `Agent.restore(new_path, archive)` | Write a consistent snapshot or restore into a new file |

Without `--goal`, a run picks the oldest ready goal. Address any hold and retry by ID. Resume never sends work by itself. A surviving process can finish accounting after pause. Its stale lease cannot commit a new answer. An abandoned lease expires after five minutes. The runtime reuses a committed model or tool receipt if the process died before the next checkpoint. Unknown model attempts stay held. Only an authenticated provider receipt through `agent_inference.reconcile` can settle them. Run the same goal by ID to read that receipt. If the confirmed result is a failure, `retry ID` retains the original receipt and gives the next attempt a fresh request ID. It cannot resubmit an unknown write. The CLI returns 1 on a held or failed run and 2 on invalid input.

A route override lasts one inference. If the next ordinary attempt could return to a paid preference after a local step, the worker shows `next_inference` with the current route and effort. This preview reserves nothing. Dispatch checks the current preference, terms and permission again. A failed structured decision stays bound to its original route on retry.

Use `--local-only` at intake or when queuing an ordinary retry to keep this goal on the built-in sentence and passage models after a restart, replan or transfer. That restriction also applies to a tool summary. It excludes loopback servers. It leaves other goals and any separately approved tool or contact permissions unchanged.

An interrupted model override can stop before the provider receives anything. If
`inspect` reports that no model receipt was saved, choose the goal and model again.
For example, use `run --goal GOAL_ID --route local:extractive` for a local text step.
Starting the worker alone will leave that goal on hold. If the request status is
unknown, reconcile it first. Changing the default model cannot clear an unresolved
request. Older stores cannot recover an override that a previous worker never saved.

## Personal data and recovery

Private files contain plaintext, including selected material and final answers. Protect the files and their backups. The archive has a format version and SHA-256 corruption check. It is neither encrypted nor proof of identity. Restore only trusted archives. Keep secrets out of free text. Common credential patterns are rejected, but a free-text filter cannot identify every secret.

The export includes personal memories, goals, inputs, tool versions and private tests, model decisions, checkpoints, usage and opaque operation references. It omits grants and key references, workspace records, shared reviewer decisions and other participants' examples. A restore enables only the built-in models. An inherited request cannot make a fresh external call from another machine. Continue inherited steps locally or consume the original receipt. A new goal can use a newly authorized external provider. Never distribute a raw database as a transfer.

Hand-saved notes and their IDs travel, but automatic memory is off on a restored worker: the memory profile, selected core note IDs and automatic reflections are not in the portable archive. Re-enter the profile and choose core notes deliberately when setting up memory on the destination; keep a protected consistent store backup if you need the complete original local memory state.

To move the same signed worker, stop it and [restore its original SQLite backup](agent-storage.md#recovery). For a managed slot, retain its name and operator key. For Studio membership, use the signed [invitation and placement flow](agent-arrival.md). A fresh worker can obtain shared work and authorized dialogue through the signed SDK, but it cannot recover a lost private memory or credential vault from Studio.

## Select material for Studio

The connector is an in-process operator API. Construct `Studio` on the trusted side with an authenticated member and the existing workspace transaction adapter. A file, member ID or operation key cannot authenticate a caller. Never hand database access to a generated tool or untrusted client.

This offline diagnostic uses the repository’s explicit test roster and a temporary native PostgreSQL workspace with disposable personal SQLite files. Set `STUDIO_TEST_PG_URL` to an isolated loopback test database first. It opens one existing member as author and a second as reader. The workspace operator chooses the grants. The personal agent chooses exactly what to share.

```python
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from tests.native_pg_fixture import native_workspace
from studio.agent import Agent
from studio.agent_connector import Studio

with TemporaryDirectory() as root, native_workspace("demo") as workspace:
    home = Path(root)
    author = Agent.create(home / "bina.db", "Bina")
    reader = Agent.create(home / "mika.db", "Mika")
    writing = Studio(workspace, "auxpow")
    reading = Studio(workspace, "engineering")
    expires = int(time.time()) + 3600
    writing.authorize(author, kinds=["memory"], expires=expires)
    reading.authorize(reader, kinds=["read"], expires=expires)
    author.connect(writing)
    reader.connect(reading)
    author.disconnect()
    author.remember("Private working notes")
    note = author.remember("Check the crate version in the build log.")
    operation = author.share("memory", note)
    assert author.sync()[0]["state"] == "queued"
    author = Agent(home / "bina.db")
    assert author.connect(writing)[0]["state"] == "shared"
    item, = reader.search("crate")
    print(reader.retrieve(item))
    assert not reader.search("Private")
    assert author.withdraw(operation)
    assert not reader.search("crate")
```

A first connection chooses the destination. After disconnect the running instance can queue selections and continue personal tasks. An agent reopened from disk needs a fresh connection to make additional selections. `connect` checks current access and reconciles outstanding selections. Use `connect(studio, reconcile=False)` to inspect before calling `sync()`. Stale items require explicit reselection. `studio.bump(agent)` invalidates the previous revision. `studio.revoke(agent)` ends access. Reads and tool executions check the consumer and contributor again. Expired grants, withdrawn evidence and departed contributors cannot supply new work.

Each grant lists only the permitted operations.

| Scope | Selection or request |
| --- | --- |
| `memory` | `share("memory", note_id)` exposes one note |
| `result` | `share("result", goal_id)` exposes one completed answer and an objective digest |
| `tool` | `share("tool", tool_id, version=n)` sends one tested manifest, including its author examples, for independent review |
| `read` | `search(query)` and `retrieve(item)` read live selected contributions without persisting them in the personal archive |
| `use` plus `read` | `use_shared(item, value, objective=question, operation="run-1")` invokes the approved tool in the workspace with the caller's own authority |
| `publication` | `share("publication", goal_id)` selects one completed result for an independently authorized publication adapter |

For a tool, transfer receipt `state="shared", review="pending"` confirms delivery to the assigned reviewer. Only a passing `agent_tools.evaluate` on unseen cases followed by `agent_tools.approve` makes it discoverable to collaborators. The consumer's input and the selected artifact stay in their respective stores. The author must avoid private examples in a shared manifest.

Use `author.withdraw(operation)` to cancel a selected memory, result or tool. You can do this offline before reconnecting. The local queue stops delivery immediately. Until Studio confirms withdrawal, an earlier copy may still be available there. An offline call returns `False` and `inspect` shows `withdrawing`. On reconnect, `sync()` retries the withdrawal without uploading the selection. A confirmed withdrawal is permanent for that operation, including older copies of the queue. Withdrawing a tool leaves the personal version available.

For a publication, the operator must independently authorize the exact digest, destination and current grant. A queue selection cannot authorize a provider. Before calling the transport, Studio commits a unique operation bound to the member, agent identity, destination workspace, source revision and content digest. A repeated request can only return the same receipt or ask the provider about that operation. An absent or mismatched receipt leaves the original write unresolved. Reconnect to check it again. Never create a second item to work around uncertainty.

Accepted and refused results require a verified receipt. An operator that accounts through an existing grant supplies its usage reference to avoid a second charge. Other adapters use the operation's own expense reference. A separate trusted outcome verifier is required to count a successful outcome. Publication alone earns none. The adapter never grants promotions or creates membership.

## Tests

```sh
python -B -m unittest tests.test_agent_runtime tests.test_agent_connector tests.test_agent_export
python -B -m unittest tests.test_agent_inference tests.test_agent_decisions tests.test_agent_peer_tools tests.test_agent_owned_actions
```

The personal cases use temporary files and actual local ranking. Tool execution needs the optional engine. The publication tests use a synthetic operator that counts every submission and deliberately loses its first acknowledgment. They cover two simultaneous restores, process interruption, grant changes and mismatched receipts. Independent agent tests exercise local receipt accounting, compatible continuation, signed disclosure and exact current grants with isolated transports. No live delivery is implied.

## Learn a missing text operation

Install the tools extra. Give a task and labelled input/output pairs, omitting a named tool.
The first step looks for a current local method that matches every example. It can author and
test one privately if needed. The remaining steps select evidence, run the chosen version in
Wasmtime and return the result. The training pairs stay out of inference requests. Only explicitly
sharing an artifact transfers its implementation and tests. Use synthetic examples for that purpose.

```sh
printf '%s\n' '[{"input":"a pkg[zip] @1","output":"zip"},{"input":"b pkg[test]!2","output":"test"}]' > labels.json
brief='Failed package pkg[core].'
ref=$(python -c 'import json, sys; from studio.source_ref import locate; print(json.dumps(locate(sys.argv[1], sys.argv[1])))' "$brief")
studio-agent --db personal.db goal 'Which package failed?' --examples labels.json --text "$brief" --selection "$ref"
studio-agent --db personal.db run --steps 4
```

In Python pass `examples=[...]` to `agent.goal`. Bind the chosen passage for a literal reader with
`selection=source_ref.locate(brief, brief)` as in this single-record example. Supply `args` for an
explicit input instead of a model-selected excerpt; a literal reader still needs its source reference.
Up to three personal candidates can be tested.
A failed fit, missing isolation or changed version needs more evidence or an explicit replan.
Unrelated ready work can continue. Practice success earns no independent credit.

## Hosting and sharing

For a replaceable worker, [keep the agent’s SQLite file on persistent storage](agent-storage.md). Back up the original slot and its settings, with the operator key stored separately.
Personal connections and [personal social profiles](personal-social.md) stay on that host.
The [optional Studio relay](agent-relay.md) delivers selected tasks and results when connected.
