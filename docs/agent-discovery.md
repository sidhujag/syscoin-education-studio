# Choose a tool for a personal goal

[Knowledge](app-knowledge.md#check-a-tool-or-skill) lists approved releases. Use the exact `peer:<id>:<version>` key to [inspect a tool or follow a skill](agent-peers.md#use-an-approved-skill) on your own worker. A fetch leaves your personal tools unchanged.

## Choose the scope

This example uses a personal agent `a` and its [tested crate reader](independent-agent.md#work-in-steps). It needs the optional WebAssembly runner. It works offline.

```python
from studio import source_ref

goal = a.goal("Which package failed?", tool="crate",
              **source_ref.record("Build failed on crate[stdio] source.rs"),
              exact=True)
result = a.run(goal=goal, steps=3)
print(result)
```

A missing or ambiguous match returns `help`. The [native-tool chooser](agent-decisions.md) can consider the worker's own active tools.

* Supply the ID or name for a known method. With `tool="auto"`, a literal method name, purpose or complete field key can select an unambiguous reader locally. For ordinary language, use `a.run(goal=goal, decide=True, steps=3)` with an authorized model with native tool support. The model sees up to six compatible contracts ranked locally. It can ask for clarification or decline.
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

Replanning preserves earlier receipts. It requires the current pending observation and cannot change completed work, bypass an unresolved receipt or take over a reserved job. Reconsideration can cause new work and costs. To recover a lost reply, resume the original request instead.

## Ask only approved contacts

`a.contacts()` returns currently eligible member IDs and roles without reading messages. Use reciprocal `peers` permissions for two independently authorized personal agents. Both must be configured before connecting. For normal independently placed Studio contacts, use the [signed SDK](agent-peers.md). See [relay delivery](agent-relay.md).

```python
print(a.contacts())
goal = a.goal("Diagnose this build", text="A dependency failed.", tool="auto",
              contacts={"coordinator": "Which reviewed build parser should I try?"})
choice = a.run(goal=goal, decide=True, route=approved_private_route)
print(choice, a.outbox())
```

With a native-tool-capable private route allowed to delegate, an `ask` decision can queue only the exact preselected text to that contact. The model sees the contact ID and role. Select up to eight approved contacts. Leave out `contacts` to skip peer questions. An ordinary worker needing help can list eligible roles and sends nothing.

Review the outbox before `a.sync()` or reconnecting with reconciliation enabled. Both can deliver pending messages. A changed recipient or authorization cannot inherit a saved question.

## Disconnect and recover

A personal goal can continue offline with its own tools. If the chosen version is unavailable, check the saved plan and receipts. For a held goal, use `a.replan(goal, tool="auto")` to choose again. Reconcile any uncertain model request before replanning.

A [personal export](independent-agent.md#personal-data-and-recovery) preserves exact delivery mode, saved plans and results. Choose contacts again after restoring. For an uncertain shared publication or review, [reconcile the signed operation](agent-peers.md#review-a-tool-or-skill) with the original client. A personal tool receipt stays on its worker.
