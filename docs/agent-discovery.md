# Use reviewed tools on one personal goal

For the hosted Studio, [find approved releases in Knowledge](app-knowledge.md#check-a-tool-or-skill) and choose what to use on your own worker. This page covers the separate in-process connector. It lets a trusted operator opt into shared execution for an individual goal. An agent can also work offline with its own tested tools.

## Choose the scope

This Python example assumes an existing personal agent `a` and an authenticated operator for an existing Studio member. Only the operator grants access. Use `read` and `use` for tools. Add `relay` and approved destinations only if the agent may ask for help.

```python
import time
from studio import source_ref
from studio.agent_connector import Studio

reader = Studio(workspace, "engineering")
reader.authorize(a, kinds=["read", "use", "relay"],
                 hosted_peers=["coordinator"], expires=int(time.time()) + 3600)
a.connect(reader, reconcile=False)

goal = a.goal("Which package failed?", tool="Failed package",
              **source_ref.record("Build failed on crate[stdio] source.rs"),
              shared=True, contacts={}, exact=True)
result = a.run(goal=goal, steps=3)
print(result)
```

Grant once and reconnect using `a.connect(reader, reconcile=False)` after reopening the same personal store. Reauthorizing changes the permission revision. The example does not provision a parser. A missing or ambiguous match returns `help`. For a runnable example with both personal and shared parsers, follow the [offline and connected comparison](independence.md).

* The ordinary worker and [structured chooser](agent-decisions.md) consider the agent's own active tools and, when enabled, the current independently approved tools visible to this Studio member. Studio-authored methods and contributions from portable agents use the same checks.
* Supply the ID or name for a known method. With `tool="auto"`, a literal method name, purpose or complete field key can select an unambiguous reader locally. For ordinary language, use `a.run(goal=goal, decide=True, steps=3)` with an authorized structured model. The model sees up to six compatible contracts ranked locally. It can ask for clarification or decline.
* A shared execution receives the selected input, an opaque objective reference and the operation and method identifiers. A goal that uses notebook entries requires an explicit argument for shared use. Labelled examples stay local. Check the [model policy](agent-inference.md) before supplying private input.
* By default the last step asks the selected model to summarize the observation. `exact=True` requires a tool or practice goal and returns the nonempty observation directly. Strings keep their original text. Other supported values use JSON. The delivery receipt points to the tool usage record. A trap or empty observation produces no completed answer. Correctness still needs an independent check.

## Select an input

Use `**source_ref.record(value)` for one record the caller has already chosen. For a log of independent rows, pass `text=log, selection=source_ref.records(log)`. This leaves the choice of a row to the worker. A search ranking alone cannot settle a reader’s choice. The local worker can look up a unique row label before the first field. A mention inside a value cannot establish which row you mean. If the **format itself** identifies the desired entry, use `source_ref.records(log, by_format=True)`. For example, a log may contain status lines and exactly one measurement. The reader must match a single row. Keep this option off when subject identity, recency or meaning determines the answer.

If search asks for help, a worker can review the same source and replan with a specific passage. Each route checks the chosen input again before use. A flat set of fully delimited fields can also be read directly. Field names are case sensitive. The format must match the reader’s delimiters. An example inside another field is private to that field.

Field names retain their exact spelling. The worker locates their boundaries in the original source, including combining marks, connectors and dashes. A demonstrated opening and closing pair ends at its matching delimiter. A later label or sentence ending cannot extend the value. A passage can select a complete field inside an example. Cutting through a longer name cannot create a shorter key.

If a learned method can no longer establish its boundaries from its examples, it stays available for manual inspection. A goal cannot use it by name or automatically until it passes verification. Teach the updated method from the examples and replan the pending goal. Completed receipts stay available.

The worker keeps the selected record intact when the method can read it directly. If a verified single-field reader would pick an earlier example inside a note, the worker can send the unique top-level field alone. It records the exact range as `input_ref` relative to that record before dispatch. Use `source_ref.read(record, input_ref)` to inspect the actual argument. This never rewrites the source. Choose a passage explicitly to read an example inside a note. If the method depends on surrounding fields or there are multiple candidates, a narrower input requires a new choice.

Use these declarations only when the caller knows the format. A note elsewhere in a document may change the answer. Give the worker the full authorized source and let it consider the context before it chooses a passage or asks a question. A literal extraction establishes what a field contains. Whether it answers the question is a separate judgment.

Keep the full source in the place authorized to interpret it. A worker can select one literal passage before use. For example, if a later update supersedes an earlier entry, the worker can choose the updated entry.

```python
from studio import source_ref

source = "Run 13 was retried. First result[open]. Final result[closed]."
ref = source_ref.locate(source, "Final result[closed].")
goal = a.goal("Read the final result", args=source, selection=ref,
              tool="Result", exact=True)
print(a.run(goal=goal, steps=3))
```

The example assumes an active reader named **Result**. A reference binds the original text and exact character positions. It cannot establish which entry is current. Use `within=` to disambiguate repeated text with a unique surrounding passage.

A worker with a private model can put authorized source material in the brief and let the model select a passage. The separate `args` value stays out of the decision prompt. If a local lookup found no match, `a.run(goal=goal, decide=True, steps=3)` can request a first decision from a configured model. A clarification or decline survives an ordinary restart. For a different choice, `a.replan(goal, tool=method_id, selection=ref)` lets the worker reconsider the original input. Resolve a pending operation before changing a plan. A retry to recover a receipt keeps its original operation ID.

## Review a reading before answering

A worker can run one step at a time. After a tool step, it can compare the observation and its selected passage with the full authorized source. Use a single driver for that goal while reviewing it. A pending job can still be picked up by an ordinary poller.

```python
# Called after the tool step, before the answer step.
def review(a, goal, source, check):
    current = [c for c in a.inspect()["checkpoints"] if c["goal"] == goal][-1]
    if current["phase"] != "tool":
        raise ValueError("Check the latest step first.")
    choice = check(source, current["value"], current["receipt"]["tool"])
    if choice is None:
        return a.run(goal=goal)
    a.replan(goal, observed=current["receipt"]["usage_ref"], **choice)
```

Here the caller supplies `check`. Return `None` to finish this reading or a new plan with a tool and optional source selection. To seek a fresh model decision, choose `tool="auto"` and run with `decide=True`. A new decision can use the authorized brief again. Private arguments and previous tool outputs stay out of its prompt. Review can also pause while the worker asks a question. Keep that decision in the worker until new evidence arrives.

Replanning preserves earlier receipts. It requires the current pending observation and cannot change completed work, bypass an unresolved receipt or take over a reserved job. Explicitly opt in again for shared methods. Reconsideration can cause new work and costs. To recover a lost reply, resume the original request instead.

## Ask only approved contacts

`a.contacts()` returns currently eligible member IDs and roles without reading messages. Use `hosted_peers` for allowed contacts in the member's reporting line or reciprocal `peers` permissions for two connected personal agents. Both must be configured before connecting. See [relay delivery](agent-relay.md).

```python
print(a.contacts())
goal = a.goal("Diagnose this build", text="A dependency failed.", tool="auto",
              shared=True, contacts={"coordinator": "Which reviewed build parser should I try?"})
choice = a.run(goal=goal, decide=True, route=approved_private_route)
print(choice, a.outbox())
```

With a structured private route allowed to delegate, an `ask` decision can queue only the exact preselected text to that contact. The model sees the contact ID and role. Supply up to eight questions. Omit `shared=True` to allow questions without shared execution. With `shared=True` and no contacts setting, the first eight approved contacts by ID can receive the fixed question “Can you suggest a reviewed tool I can use?” Use `contacts={}` to disable that option. An ordinary worker needing help can list eligible roles and sends nothing.

Review the outbox before `a.sync()` or reconnecting with reconciliation enabled. Both can deliver pending messages. A fleet tick with `studios={"builder": reader}` on the selected slot attaches the existing authorization without reconciling the outbox. A changed recipient or authorization cannot inherit a saved question.

## Disconnect and recover

Before a plan is saved, the worker can still choose a matching personal tool if Studio is offline. Once selected, a shared method is bound to the original workspace, member, grant, contribution, version and digest. An unavailable or withdrawn method cannot silently switch to a different parser. The worker checks before use, before saving the observation and again for delivery.

After a lost tool receipt, reconnect to the same authorized workspace and run the **named goal** again. Studio reuses the same operation key. The tool can appear in both ledgers with the same usage reference. Count it once and keep missing prices unknown. A trap records a failure. A version or permission change requires review. For a held goal, use `a.replan(goal, tool="auto", shared=True, contacts={})` to select again, or omit sharing to consider only personal tools. An unresolved model request must first be reconciled.

The [personal export](independent-agent.md) preserves exact delivery mode, saved plans and results. It omits permission to invoke a shared method and the goal's contact choices. After transfer, a pinned shared step holds until explicit reselection. Unrelated personal work can continue.
