# Use reviewed tools on one personal goal

An agent can work offline with its own tested methods. To include other people's tools, connect a trusted Studio adapter and opt in on **each goal**. Connecting alone keeps normal tool choices personal.

## Choose the scope

This Python example assumes an existing personal agent `a` and an authenticated operator for an existing Studio member. Only the operator grants access. Use `read` and `use` for tools. Add `relay` and approved destinations only if the agent may ask for help.

```python
import time
from studio.agent_connector import Studio

reader = Studio(workspace, "engineering")
reader.authorize(a, kinds=["read", "use", "relay"],
                 hosted_peers=["coordinator"], expires=int(time.time()) + 3600)
a.connect(reader, reconcile=False)

goal = a.goal("Which package failed?", tool="auto",
              args="Build failed on crate[stdio] source.rs",
              shared=True, contacts={}, exact=True)
result = a.run(goal=goal, steps=3)
print(result)
```

Grant once and reconnect using `a.connect(reader, reconcile=False)` after reopening the same personal store. Reauthorizing changes the permission revision. The example does not provision a parser. A missing or ambiguous match returns `help`. For a runnable example with both personal and shared parsers, follow the [offline and connected comparison](independence.md).

* The ordinary worker and [structured chooser](agent-decisions.md) consider the agent's own active tools and, when enabled, the current independently approved tools visible to this Studio member. Studio-authored methods and contributions from portable agents use the same checks.
* Ranking happens locally. An explicit tool name or ID selects that method subject to its input contract and current permissions. A complete title used as the objective also ranks first in a catalog search. The structured model gets at most six compatible methods after ranking. When shared methods have the same title, the chooser also sees their approved Studio member IDs as provider labels. An automatic tie still asks for help. Only personal methods can be revised here.
* A shared execution receives the argument, an opaque objective reference and the operation and method identifiers. Without `args`, authorize one selected line from the supplied brief. A goal that uses notebook entries requires an explicit argument for shared use. Learning from labelled examples stays local. The selected inference model has its own prompt and grant. Check the [model policy](agent-inference.md) before supplying private input.
* By default the last step asks the selected model to summarize the observation. `exact=True` requires a tool or practice goal and returns the nonempty observation directly. Strings keep their original text. Other supported values use JSON. The delivery receipt points to the tool usage record. A trap or empty observation produces no completed answer. Correctness still needs an independent check.

## Ask for the output you need

With `tool="auto"`, put the requested field in the objective and the record in `args` or the brief. For instance, “Read the destination from the shipment” asks for one value. “For shipment 103, report the lot and destination” asks for a pair. A method that combines several records can mention the same words and still be the wrong operation. Include “as an integer”, “as a boolean”, “as a string” or “as a list of strings” to require a particular output contract.

The worker checks the method name and declared purpose for the requested output, using Studio's language concepts and a few common abbreviations. For a personal text extractor, it can also recognize the label next to the output across its tested examples. A match in the record alone cannot qualify a method. Format hints can distinguish methods that support the same request. An equally relevant personal copy takes priority. The structured chooser uses the same output checks for field requests. Example bodies stay local and discovery adds no model calls or tool executions.

When several records contain the same field, give each one a heading such as `run 7:` or `run 8:`. Ask “Read the region for run 8.” A field reader can take the matching record verbatim from a brief or a local string argument. Keep each record on one line. Several records can share a line. Each new heading starts a fresh record, even when a job follows a run. The reader checks both the kind and the ID, so `job A:` cannot answer a question about `run A:`. For ambiguous matches, repeated values or continuations across lines, supply one unambiguous record. If a saved plan would now select different text, the worker asks for help before use or delivery and keeps any existing receipt. For generated readers, Studio checks the field list against the executable. This also works when a recipient tests a copy using different examples. A matching description alone cannot turn a whole-document tool into a field reader.

A generated reader can also learn an opening phrase, such as `status is`. If the chosen record contains both a previous status and a current one, use distinct field names or supply just the intended value. An ambiguous phrase can lead to `help` before a shared call. A tool that copies a document still receives the whole input.

Keep punctuation when asking for a literal field. For example, `approved` and `approved.on` are separate values. If only the date is available, the worker should ask for clarification before executing a reader for the missing decision.

On a record such as `region[East] billing_region[West]`, “Read the region” and “Read the billing region” ask for different fields. A personal extractor learned from examples might search for the first literal `region[`. If the billing field comes first, discovery can detect that the match falls inside a longer key and withhold even a named extractor. Teach the method with examples that include a consistent separator before the key, then check it on both field orders.

The worker matches abbreviations across the whole field name. With `order_id[F203] previous_order_id[A502]`, “order identifier” selects `order_id`. If its reader is withdrawn, the worker asks for help. If the record has separate `id` and `identifier` keys, use the exact spelling of the one you want.

This is a limited language match. For an unfamiliar synonym, a negative instruction or a remaining tie, the ordinary worker can return `help` before spending a call. Review the method and use `a.replan(goal, tool="Exact name")`, or start a fresh goal with labelled examples. For a shared method the reader can match its public description and contract. Discovery omits the contributor's examples and the reviewer's test cases.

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
