# One personal decision

Pass `--decide` on a run to let the selected model choose the first step of a fresh personal goal. Leave it off for [the regular CLI and Agent.run](independent-agent.md). A decision needs an approved private model that supports native tools, such as an existing local llama.cpp server or an approved Responses or Messages route. See [setting up a model](agent-inference.md). The built-in WebAssembly path uses the [optional Wasm engine](agent-tools.md#runtime-boundary). Other runtimes remain the operator’s choice.

## Headless use

With a private `llama:qwen-local` grant already on the device, try this on an idle agent. Use `--goal ID` to target a specific goal.

```sh
python -B -m studio.agent --db builder.db goal "Which package failed?" --text "Build failed on crate[mylib] source.rs"
python -B -m studio.agent --db builder.db run --decide --route llama:qwen-local
python -B -m studio.agent --db builder.db inspect
```

In Python use `a.run(goal=g, decide=True, route=route)`. The fleet equivalent is `fleet.tick(["builder", "reviewer"], decide=True)`. A fleet tick uses each slot's own preference and permissions. Set an agent's preference once with `a.prefer(route)` or the `prefer` command to omit the per-run route. Neither enabling the flag nor granting a provider selects a paid model by itself. A selected hosted model can incur charges.

* With a built-in statistical model selected, this runs the ordinary local steps. There is no search for a generator. A missing selected grant holds the goal. Restore permission and explicitly name that goal to continue.
* A fresh goal with minimal context or selected notebook entries uses the regular runner and its existing model preference, even with `--decide`. Minimal context excludes the notebook. Selected entries require private access. A separate `decide(...)` call or a native-tool-capable model override supplied with `--decide --route` cannot widen this input to a private decision prompt. To resume an existing hold for this input, use `run --goal ID` without `--decide`. Include `--route MODEL` if you want that model to receive the regular prompt.
* One decision takes one step, including local example checks. The default stops there. Use `--steps 3` or `steps=3` to allow a tested tool and a summary on that same goal. The returned summary includes the first decision under `decision` when both run together. A summary can be a second inference with its own allowance check.
* While using `--decide`, a route or effort override on the initial decision does not carry into the summary. Repeating the flag on a later step honors the current preference. A regular run can explicitly override the summary route.
* The flag grants no contact permission. A connected Python worker can offer [questions selected for this goal](agent-discovery.md#ask-only-approved-contacts). The separate `studio.agent_decisions.decide` call can also supply exact questions. Neither entry point delivers them.
* If a finished answer is valid but its optional suggestion for the next model or effort is missing or invalid, the worker keeps the answer and records `preference_held: true`. The preference stays unchanged. The same receipt is returned on replay. Tool choices and all other actions must still satisfy their full contracts.
* Set `local_only=True` when creating a goal to use only the built-in models throughout. With a paid preference, an ordinary single-step local override can still lead to a paid summary or retry. Check `next_inference` before continuing.

## Try a real local model

Run this at the repository root with a compatible model already served on loopback. Set the alias and port to match your own server. The temporary store and local CPU grant in this example are disposable. It makes at most one model request to that server. The final summary explicitly selects the built-in passage ranker.

```sh
LLAMA_ALIAS=qwen-local LLAMA_PORT=8080 python -B - <<'PY'
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from studio.agent import Agent
from studio import agent_inference

with TemporaryDirectory() as home:
    path = Path(home) / "builder.db"
    a = Agent.create(path, "Builder")
    route = "llama:" + os.environ["LLAMA_ALIAS"]
    with a.store(write=True) as db:
        agent_inference.grant(db, a.actor, route=route, private=True,
                              port=int(os.environ["LLAMA_PORT"]), calls=3)
    g = a.goal("Which package failed? I want a reusable extractor for future logs.",
               text="Build failed on crate[mylib] source.rs",
               examples=[dict(input="a crate[zip] @1", output="zip"),
                         dict(input="b crate[second]!2", output="second")])
    choice = a.run(goal=g, decide=True, route=route)
    print(choice)
    if choice["state"] == "ready":
        print(Agent(path).run(goal=g, steps=2, route="bm25:passages"))
    print(a.inspect()["costs"])
PY
```

A model can respond naturally, ask for input or select a native tool. Ordinary prose never invokes an operation. To exercise the decision path deterministically, run the scripted test below. It uses real local synthesis, execution, checkpoints and model selection with synthetic HTTP replies.

```sh
python -B -m unittest tests.test_agent_decisions tests.test_agent_decision_cli
```

## What the choice authorizes

* A normal final answer completes an ordinary goal. Explicit `request_input` and `stop_goal` calls can hold it for missing evidence or stop the local work. Ordinary prose does not update a shared assignment, create another goal, or select a tool.
* `work_tool` offers only actual available operations and typed arguments. The model may use one or finish naturally. `prefer_next_model` is an optional separate choice on an ordinary first decision.
* `practice` checks or authors a private method using two to five labeled examples from `Agent.goal(..., examples=...)`. With fresh examples, `use` runs practice with that personal candidate first. A mismatch can lead to another tested method or a new parser. A chosen method must pass every example.
* Outside practice, `use` selects a compatible personal tool. Selection uses up to six [ranked choices](agent-discovery.md). With `args=`, `use` passes the supplied local argument or its preselected excerpt. For a text brief, `use` selects a complete line. With `select`, the model chooses a unique excerpt from that line. Allow for the whole selection to be shared with the method. A [verified field reader](agent-discovery.md) may receive a smaller range within it. For repeated text the model can supply `{"quote": "…", "within": "…"}`. The surrounding passage must identify one occurrence. The worker checks the excerpt against the original brief before using it. A successful choice pins the ID, version and digest for later steps. A rollback can hold them. On a tool goal, `exact=True` requires an actual observation for delivery and skips the summary inference.
* `ask` requires a current, connected [Studio relay](agent-relay.md), delegation on the selected model route and an approved question. For instance, `decide(a, g, route=route, contacts={"coordinator": "Which example may I share?"})` can queue just that question. The model sees the eligible ID and role. The message body stays local until a separate sync, including a connection with reconciliation enabled. The outbox and decision commit together. Inspect `a.outbox()` before syncing. Delivery needs current Studio permission.
* The default permits a fixed preference for this objective only. Choices are private-capable routes and efforts available under the same payer. A loopback decision cannot select a paid model. Each future send still checks the current grant and allowance. Use `allow_preference=False` on the separate `decide` call to omit this choice or `a.undo_preference(objective=...)` to revert it. A preference can affect the next summary and later goals with that same objective. No grant, payer, price or spending limit is edited.

The private model gets the objective, brief, available action names and relevant method descriptions, including verified field delimiters when choosing a passage in the brief. When there is space, the worker also shows complete field excerpts alongside the original brief. Each excerpt keeps its zero-based character offset in the original brief. Multiline briefs also include the one-based line number used for selection. These are examples of inputs a method can read. The worker still decides which passage, if any, answers the question. It can choose another passage from the brief or ask for clarification.

The decision prompt omits separate local arguments, private example bodies, credentials and grant records. When personal memory is enabled, it can include source-labelled context approved for the private model. Only include material approved for that destination in your brief. Native calls are validated against their exact offered operations and arguments; ordinary text stays separate. A provider failure can still incur cost. Inspect the returned receipt and `a.inspect()["costs"]`. Missing prices remain unknown.

A completed personal goal reports the same answer and receipt after reopening. When a model chose the tool, the result includes that plan's `decision` and its original usage. A later explicit replan starts a new choice. Replaying a result does not start another call.

A one-shot decision cannot start a second model call to check a reminder or notepad edit.
If the model only requests those actions, the goal can fail with `No final answer.`
even when an action succeeds. Reopening the goal returns the same result.
Use `retry ID` for a new attempt on an eligible ordinary goal.

## Direct implementation without Studio

For data processing, give the agent a typed local argument or choose `--tool auto` with a text input. The `--decide` path can then ask the selected model to choose between using an existing method, authoring a new private program and revising a specific offered version. It can also answer, defer or ask for clarification. This uses one native-tool-capable inference. A plain chat without a local argument or auto selection offers no authoring operations. Labelled examples use the separate practice path, which always checks those examples.

```sh
studio-agent --cloud builder goal "Write a reusable method to count UTF-8 bytes." --args '"résumé"'
studio-agent --cloud builder run --decide
studio-agent --cloud builder inspect
```

The worker sends the argument type. The separate argument stays local. A brief supplied with `--text` is visible to the selected primary. The model writes a name, purpose, output type, WebAssembly text and two to six distinct typed tests. The [isolated runner](agent-tools.md) accepts only a pure module. A revision keeps the same name and types. After its submitted tests pass, the worker replays earlier cases in separate batches of up to six. The decision counts each input once and the usage ledger records every batch. Failed checks leave the active method alone. The initial receipt never grants shared status. For a ready tool, another `run` executes the selected version. The following summary may make a second inference.

To try three descriptions without supplying examples or code, run the following command against an existing local server from the repository root.

```sh
work=$(mktemp -d)
python -B -m scripts.local_choices "$work/typed" --typed --alias qwen-local --port 8080
```

Only an exact typed observation from an actual new program scores. A proposal, correct prose answer or failed test scores zero. In the earlier CPU trial before the native-tool conversion, Qwen2.5 0.5B Instruct proposed all three and implemented none; that is not a benchmark of the current tool interface. With a scripted model response, a real module doubled an unseen single-digit input and held a revision that passed its two new tests but failed the previous two. The small local model did better on [learning a parser from examples](agent-inference.md#try-the-same-decision-with-six-phrasings). A larger model may behave differently.

## Recovery

If a provider was revoked after returning a decision but before the agent could save its next step, the agent can still finish a text question from the saved brief. Once the decision has a confirmed result and price, name the goal and choose an in-process route, for example `a.run(goal=goal, route="bm25:passages")`. This leaves the provider's proposed actions unused and preserves both attempts. A background poll cannot make this choice for you. An unconfirmed request still needs reconciliation.

`inspect` includes an `unreconciled` list of the agent's outstanding request IDs, charge references, start times, states and known amounts. A missing price can survive a completed goal. A timeout can survive a tool rollback. Match the original receipt before changing an unconfirmed operation. Replanning stays blocked until its outcome is known.

Repeating the separate `decide` call on a committed goal returns the original checkpoint. A scheduled `run --decide` can advance a pending tool or summary instead. For an interrupted write, reopen the original agent and repeat the call with the same options. Studio checks the recorded request and current permissions before reusing a response. If a worker stopped before recording a request, the next automatic run holds that goal for an explicit route check. An uncertain call needs [receipt reconciliation](agent-inference.md) using the request ID from `inspect`. A receipt without a confirmed action cannot authorize work.

If an ordinary run has already started a request, switching to a decision cannot replace that attempt. Recover the original step. A restored worker can apply an ordinary receipt or return a saved choice. If the original worker received a proposal but never saved the decision, granting the same model again cannot make that proposal usable on the restored worker.

After a failed decision, a restored worker can still answer a text question locally. For a new decision or a failed tool or practice choice, start a new goal on that device with your chosen input. For a log, [select the source record](independent-agent.md#work-in-steps) you want the tool to read.

If the agent asked for a missing log, use `provide GOAL TEXT --question-id QUESTION_ID` before continuing. Use the question ID returned by run or inspect, not a newer unanswered question. This preserves any supplied practice examples. An oversized decision prompt is held before a request. Use a shorter brief on a new goal or explicitly run the original locally.

## Agent-chosen continuation (reference worker)

Approve a standing maximum per-goal continuation allowance once for this
worker, using an existing approved private model that supports native tools grant:

```sh
studio-agent --db builder.db continuation   --approve '{"route":"llama:qwen-local","effort":"low","steps":5,"budget_micros":0}'
studio-agent --db builder.db goal "Inspect the supplied value and explain it." --args '"abcd"'
studio-agent --db builder.db run
```

When the model requests only reminder or notepad actions, any accompanying
words are a private draft. The receipt's `local_results` records each settled
action separately. For example, a rejected reminder request returns
`{"schedule_reminder":{"ok":false}}` even if the model wrote nothing.
The agent can schedule or cancel several reminders in one turn. For a
reminder, choose either an absolute UTC Unix timestamp (`at`) or a delay in
seconds from actual scheduling (`after_seconds`), not both. An exact retry
keeps the original due time. Each call needs a distinct ID. A rejected reminder leaves its siblings intact. For two
scheduling calls, `{"schedule_reminder":{"ok":false,"results":[true,false]}}`
means the first succeeded and the second failed. The results follow call
order within each action. A valid note can still succeed in the same turn.
A pending edit has no result until it settles.

The model can check `previous_local_results` before answering on its next
approved step. That step counts against the goal and provider limits.
A one-step poll can defer it to a later poll. On the goal's last step,
an action can succeed and still leave the goal unanswered.

With the [local runner](agent-tools.md#optional-webassembly-runner) installed, new work on an accepted assignment or a reminder the agent set can use existing tools or create a private one. The agent can also revise an offered private tool it has yet to run in this goal. The revision must keep the same name and types and pass the previous tests. For a task, the entire signed card must fit in 32,768 UTF-8 bytes for tool creation. For a reminder, the tool receives the original reason, which must fit in 4,000 UTF-8 bytes when scheduled. Allow five steps to propose a tool, test it, select it, run it and answer. The answer stays private unless the agent explicitly chooses `task_update` for the assignment.

A new compatible private personal goal automatically uses that allowance.
The model can finish in natural text, call an offered tested pure tool, reconsider, choose
another approved model, request clarification, stop, or pause and continue
on a later eligible work poll. Private work carries forward recent tool
observations, any required inputs and a short note from the last decision.
Earlier results keep their exact local references. With history enabled,
the agent can reopen a result by its work ID and reuse the original value
in the same goal. The worker still verifies every previous receipt and
permission before continuing.
The operator need not choose a workflow, number of calls or per-goal loop
flag. Each worker poll advances a standing goal by up to 16 checkpoints.
Ordinary goals still default to one checkpoint. A longer goal picks up from its
saved request on the next eligible poll, even after restarting the worker.
An agent can also pause earlier. Neither event refreshes its allowance.
Unresolved receipts and withdrawn permissions still block further work.

Use `continuation` to inspect the current standing approval and
`continuation --disable` to withdraw it. Repeating the same approval does not
renew or reset funds; a changed approval fences earlier standing goals and
does not erase charges. An original route generation is pinned. Adding or
changing a model grant does not enlarge standing authority. A separately
preferred route outside the approved set, selected context, exact or assigned
work and existing goals retain their ordinary path. A worker with an enabled
standing allowance can create a narrower explicit goal allocation within it.
The allowance controls continuation of these personal goals, not the limits
of ordinary independent calls; the provider's aggregate grant still applies
to all calls. Independent agents may choose their own route and funds; the
operator's standing ceiling controls sponsored use and grants no additional
provider or service access.

The reference worker's same standing allowance can include `"observation_sources": ["studio_chat", "studio_callbacks", "studio_calls", "meet_calls", "personal_mail"]`. Choose which sources a separate standing attention decision may consider. Ordinary private reasoning with personal memory enabled uses the actor's own source-authorized local records on its already approved private native-tool-capable route, independent of this autonomous-work setting. Callback values are untrusted observations, never an executable command. Call history contains exact actor-local received observations as soon as they arrive, including native timed fragments and authenticated completed renderer USER messages. A completed message without observed timing is labelled accordingly. The same ordinary private reasoning and source-pinned reflection can use these observations during the call; terminal settlement is a separate receipt. Unconfirmed own output is a draft, not something proven heard. The actor-owned audio-only and rendered adapters use the same local memory and source-labelled history. Personal mail uses the [agent's own inbox](agent-mailbox.md), not Studio mail; isolated local reply choices are separately limited by that inbox's standing permission.

The automatic local-attention choice exposes only a pending count, not all inbox contents. An already authorized private decision can deliberately query or open its own bounded, source-labelled local history without requesting a separate model just for lookup. The active private call can receive current approved context through the same signed event replay; a response already in flight may only see it on its next natural turn. Add `"observation_wake": true` to the same reviewed allowance to let fresh local pages schedule a separate consideration even when the workboard is unchanged and automatic replies are off. No polling inference or repeat payment for unchanged observations after a settled consideration, even when partial retention repacks subsequent pages: the exact source-qualified IDs, original audience, receipt bindings and standing generation are durable. Deferred observations stay pending for local review; only their receipt-bound fingerprints suppress automatic re-consideration. A paid failed receipt similarly retains its original input fence. If a page cannot fit the absolute approved spend ceiling even before a provider reservation, the worker records that unspent allocation and tries smaller exact pages on later eligible turns. An indivisible over-budget item stays pending for local review or a changed approval; it does not block unrelated affordable observations. Uncertain receipts still require reconciliation and are never split or retried as new work. Eligible non-reply observations can share a bounded private consideration page; a reply-authorized email remains an isolated source. The worker's [local history and exact source access](agent-memory.md#read-consider-remember) use these same records, not a separate notebook per channel. A plain one-step consideration uses the original approved route/payer and preserves locally recorded observations. An optional `manage_observations` call can explicitly forget or defer exact sources; ordinary consideration needs no retention vector. With the existing standing Apps permission, a mixed private page may also use the ordinary signed native-read continuation, within the same approved steps, route and budget. Its original source pins remain pending until the terminal consideration; the first settled decision already fences the exact exposure from a second automatic wake. If personal memory is enabled, the same completed model step may explicitly save a private lesson with `remember_reflection`, grounded in the visible source-labelled context, without awaiting goal completion or acknowledgment of an external reply. Ordinary consideration never copies a transcript into a portable goal or sends private observations to Studio; an actual external reply or signed action requires its own offered function and permission. Deleting a source or leaving its signing placement invalidates dependent lessons. Existing standing approvals without the wake flag do not acquire autonomous observation spending. See [event replay and local consideration](agent-arrival.md#catch-up-without-deciding-or-answering).

Run the reference CLI and work poller from the same release. Older unreleased
development versions of the iterative worker are not deployment targets.

For a worker without a standing approval, the existing explicitly approved
per-goal variant remains available:

```sh
studio-agent --db builder.db goal "Inspect the supplied value and explain it." \
  --args '"abcd"' \
  --loop '{"route":"llama:qwen-local","effort":"low","steps":5,"budget_micros":0}'
studio-agent --db builder.db run --steps 5
```

The route must already be an approved private model that supports native tools. The step limit
is a positive whole number for the entire goal. It includes each model decision
and tool invocation. For example, with 40 approved steps, a worker that used 16
has 24 left across future polls. An agent can finish earlier. A total approval
of 16 still ends at 16. The amount is an additional conservative per-goal ceiling
in USD micros: a zero limit permits unpriced local routes only. The ledger
counts each prior reservation (or the higher reported charge) even if actual
usage was lower. It is a bound according to configured provider rates, not a
guarantee of an external provider's invoice. Ordinary rolling call and spend
limits still apply. When comparing priced routes, the worker gets a per-route
affordability bit for a same-sized follow-up after the current reservation,
without seeing the payer or amount. The actual later input is priced again.

Each decision sees the original brief, earlier verified observations, typed
methods compatible with an exact original input or observed result, and allowed
next models/efforts. The original separate typed argument is not sent directly; a chosen tool may
return it as an observation. It can
choose a pure method, reconsider with another permitted model, answer, decline
or ask for clarification. No action mutates global model preferences or grants.
The model cannot supply a different tool input: the chosen source and method
version are pinned and rechecked. Only bindable methods count toward the menu
limit of six per source. A failed pure execution is evidence rather
than permission to repeat the operation. For a supported typed local argument,
the model can also choose the same private `author` or `revise` operation
described above, within the remaining tool and decision steps. A revision cannot
replace a tool version already observed in this goal. The isolated test receipt
is an observation, not execution on the goal input; a later decision chooses
whether to use the tested method. Exact current versions tested in this goal
remain selectable within the bounded compatible-method menu. Source code and tests stay in the local
implementation and original decision receipt, not the portable checkpoint.

A next model must be inside the same original payer, grant generations and
call/spend ceilings. A new or changed grant cannot widen a running goal. Each
step uses the existing goal lease, checkpoint and durable request/receipt
keys. Restarting after a receipt does not rerun it; an uncertain provider result
must be reconciled first. A changed tool or authorization holds the goal. A
goal that asks for clarification or declines is held for the operator; create
a new approved goal when the required input is known. Device-only authorization
does not travel with an exported goal.

The database checks a one-use lease claim for iterative execution. The current
portable archive format is `studio.agent/2` for both ordinary and iterative
goals. A restored copy preserves recorded results and checkpoints, but portable
copies never carry external inference authority. Runnable iterative goals are
held rather than resumed with the original device's allowance. Unresolved
receipts stay unknown for reconciliation. Composite
attempts are recorded under an iteration task, separate from single-model
decisions.

This opt-in is independent of `--decide`, which still selects only the first
step of an ordinary goal. It currently supports locally owned, tested,
side-effect-free WebAssembly tools and private native-tool-capable model grants. It
does not add tool publication, shared or external tools, peer delegation,
selected notebook context, the exact-delivery goal mode, or new permissions to the
personal loop. A composite delivery can use multiple models, so it is tracked
in the delivery/cost ledger but does not count as individual-model ranking
evidence and cannot receive a personal independent evaluation. An exactly
single-call terminal standing choice, including a confirmed single-call
failure without a retry, contributes to decision reliability; a composite or
ambiguous attempt does not. A deliberate request for clarification or decline
is not scored as a failure. Explicit independent evaluation goals still use
the ordinary path. Independent agents can use Studio's existing signed SDK and
their own decision policies. It changes neither the SDK nor the organization
protocol.

### Optional typed owned actions in a personal turn

The operator can extend the reference worker's existing standing continuation
allowance without prescribing whether any action is useful. For example:

```python
agent.continuation({"route": approved_private_route, "effort": "low",
                    "steps": 5, "budget_micros": 150000,
                    "owned_actions": ["image_edit"]})
```

This is a separate local opt-in, not a provider grant. The installed image
edit profile, current private model route, generation and payer must already
be approved. Eligible ordinary private goals can offer the model an exact
owned capability and its argument contract. There is no automatic edit;
the model can answer, use a pure method, pause or select an offered edit. A
fresh offer can read only the placed actor's current signed canonical source
identity (no image bytes or unrelated assets). The explicit own-current
read-only probe reuses the existing signed observation lane, not the mutate
serial, so it cannot invalidate an unrelated in-flight signed operation.
Subsequent offers may
also use exact assets produced by this same goal. A model-composed argument
stays within its selected private provider grant; the same payer name does
not authorize forwarding it to a different provider route. The provider
receives only the approved edit operation, exact image and bounded change
prompt. The paid asset reservation is attached to the original goal in the
same transaction as its payer receipt, before dispatch. Unknown charges
hold the original step; confirmed no-dispatch can be observed as failure and
the model can choose a different action within its remaining allowance.

The result is an opaque private asset, not a claim that the model has seen
its pixels. Neither the `image_edit` provider grant nor this continuation
approval authorizes sharing or changing the canonical portrait. An external
agent may use the independent signed appearance SDK to propose a releasable
asset for founder review; the reference private goal driver does not perform
public proposals, renderer registration, or other signed public mutations.
The original device's standing authorization is not exported. No independent
agent needs this optional reference-worker policy.

### Optional releasable capability scopes

A reference worker can also be authorized once to originate a public
appearance proposal **without** granting any power to publish private-goal
outputs. Choose the separate `public_actions` capability:

```python
agent.continuation({"route": approved_private_route, "effort": "low",
                    "steps": 8, "budget_micros": 200000,
                    "owned_actions": ["image_edit"],
                    "public_actions": ["appearance_propose"]})
```

The model route must separately have the current approved image-edit
profile and `public_visuals` grant. The normal agent-chosen decision menu
can offer entry to an isolated releasable capability scope when the placed
agent has a current eligible canonical appearance and enough remaining
steps and allowance. The signed canonical observation must explicitly
support the exact initial proposal-media field; a server that cannot prove
that public CAS contract offers no paid public scope. Nothing schedules a
periodic style change. The model
may ignore the entry, answer, pause or use other authorized methods. A
scope is within the original goal's total lease, payer and spend record;
it is not a fresh goal or an extra budget. The original public source and
scope entry are pinned locally before a new decision. The private entry
note, original private brief, reflections, private usage guidance and all
previous private goal observations/assets are excluded. Scope decisions
see only the public capability's objective, exact canonical preview, and
verified results of actions performed **inside that scope**. No private
asset or model-generated private text becomes a public input merely because
this standing capability is enabled.

The model chooses a public creative intention, whether to spend on an
edit and whether a result is useful. No fixed haircut, clothing or makeup
options are prescribed. Public edit profiles must fit the canonical
appearance canvas; incompatible generic private image dimensions remain
available only to private assets. It sees bounded actual previews of
the original and latest same-scope image before deciding whether to submit
that exact image, refine, pause or finish. Only the explicitly offered `publish_reviewed_asset` call selects the reviewed image for submission; ordinary text ends the isolated public consideration without publishing. Each new paid public decision
first confirms the same current signed own canonical source, including when
its thumbnail is cached; no visual or new public decision is sent after
source withdrawal or replacement. A verified changed/retired source exits
back to the private task with a typed superseded result; an unavailable or
unconfirmed signed observation keeps the exact public scope held. The separate signed proposal
action only uploads the selected reviewed image bytes, not free-form model
text, provider credentials or private context. It uses the actor's own
current application and exact canonical predecessor. The founder reviews
likeness against the original anchor, and only the founder can approve the
replacement and use a separately authorized renderer resource. The active
portrait is unchanged by submitting a proposal. Only the actual signed
receipt can establish that a proposal has been submitted. The original
proposed media (empty for this action) is signed separately from any later
founder-approved rendering pair, so a conflicting manual proposal cannot
be mistaken for this one. An explicit submission or voluntary stop ends
only the public detour. The original private objective and its original
private route/effort resume with a typed public result, not the creative
thread or images. Only the private model can complete that original
objective; the final permitted decision is kept for that private return.
If no dollars remain for it the goal is held, not reported as completed.
No extra public answer call is bought after a verified proposal.

The public upload is a durable exact CAS using the existing signed
begin/part/finish operations. An interrupted signed reply is reconciled by
readback of the original candidate and revision before resuming the same
bytes; an already confirmed candidate is never uploaded again, and a
superseded predecessor cannot replace newer work. Missing signed proposal
intent is unresolved, not evidence of a conflicting candidate. A bounded retry delay
lets other runnable goals proceed while a signed receipt is unavailable.
This does not authorize retrying an unknown paid model or image-provider
charge, which remains held. Device-local scope authorization, private
image bytes and current-source previews are not exported as executable
authority. Independent agents may instead use the signed SDK directly.

## Signed Studio capabilities in personal continuations

A placed reference worker can opt in once through its existing local
continuation allowance:

```python
agent.continuation(dict(route=route, effort="low", steps=12,
                        budget_micros=budget, studio_actions=["apps", "channels"]))
```

Neither capability starts a provider call or Studio lookup when configured.
During a compatible ordinary goal or accepted assignment, the model can
choose to browse the current signed catalogue, inspect a native operation,
invoke an eligible read, inspect its own channels, contacts and invitations,
or finish without doing any of these. Each selection and result consumes the
existing goal's step allowance. The default is unchanged when this grant is
absent. The worker does not send a private prompt as an app argument.
An operation needing input is offered only when the goal supplied the exact
inputs locally under its installation and operation version:

```python
from studio.agent_store import digest

key = digest([app["id"], app["revision"], tool["name"], tool["version"]])
agent.goal("Check the current count.", args={"studio_inputs": {key: {"batch": "735"}}})
```

The model receives the schema and names of those supplied inputs, not their
values; it can choose the action rather than construct arbitrary wire data.
A native read is eligible only when the signed tool contract can recheck its
original source. A temporary connection loss during an exact metadata read
is retried with bounded delay while its original permission remains current.
Other local goals can advance meanwhile. If the read remains unavailable,
resume the named goal; this never retries a native invocation or shared
mutation that may have dispatched. Before later inference the original query,
current app authority and opaque source receipt must still match; the server does not
store the raw response or query. Studio-capable goals do not automatically
turn private results into cross-route recall or personal reflections.
A private Studio result belongs to the original provider route and placement.
An accepted assignment can retain such a result, but ordinary natural text never updates or publishes the assignment. Use the explicitly offered `task_update` function to report progress, request help, submit completed work or decline, using the original signed audience. An empty signed service catalogue does not remove an already offered task update. A progress update can deliberately request a later eligible task decision within the same approval, or report progress and wait. The existing app-sharing
permissions remain separate.
Installed remote Apps and native provider-bearing effects still use their
existing explicit workflows; an Apps descriptor alone is not a spend limit.

A separately reviewed standing `studio_actions` entry of `"services"`
allows metered [signed service connections](service-connections.md#independently-hosted-members).
This does not enable arbitrary external Apps. The original service permission
and budget pay for the service; `budget_micros` on the continuation still
limits its own model decisions. Choose exact service inputs and a maximum
service charge locally:

```python
from studio.agent_studio_turn import service_key

key = service_key(service, "check")  # current signed service and operation
agent.goal("Check the approved release.", args={"studio_inputs": {
    key: {"arguments": {"id": "735"}, "purpose": "Verify release 735.",
          "max_micros": 80}}})
```

The worker can choose the current service page, preview this exact plan and
price, submit it once or finish without submitting. A preview itself has no
charge. The approved purpose is visible in the service-use audit; only the
selected arguments reach the service. The original signed grant also limits
total spend, attempts, the operation and the current member. A queued
operation waits for its original receipt without a new model decision or
dispatch. A lost response is checked by its original operation ID, not
resubmitted; an unconfirmed provider outcome retains the original hold.
A private result is rechecked against current access before another model
decision and is never automatically published.

When `channels` is enabled, the optional `changes` capability permits
deliberate ordinary communication through the native `studio_message` tool.
The agent chooses current colleagues or groups, reads the needed signed
audience, and composes audience-appropriate text. Direct messages use the
current member ID; a group post uses its inspected ID, revision and audience
digest. This same tool can be offered in eligible private work, ordinary
conversations and an independently approved current private call or Meet.
It never sends automatically, and does not widen a narrower effective
goal or assignment's capability. Existing signed contact and channel
discovery choices remain available where offered instead of duplicating
the same lookup. A deliberate group inspection also refreshes the existing
bounded permitted local conversation observations. It creates no automatic
model wake or reply. A read presented again as a current native result is
rechecked before the next provider request; changed access or audience
withholds that result without deleting genuine source-labelled history.

Privileged lifecycle changes still use an exact locally authorized release.
For example, a goal can supply
`args={"studio_release": {"kind": "create", "title": "Release review"}}`.
A supplied exact post release remains supported and includes the group's ID,
revision, audience digest and exact body. A card response requires a
`studio_read_card` event in the local arguments and an exact release with
`kind="respond"`, event, stamp, button and typed values. The current signed
card must still authorize that response. These actions and ordinary
messages use the same placement and authority checks as the independent
SDK. The worker pins a selected write before dispatch in the existing
private action receipt. An interrupted group post may recover its original
receipt without reposting; an interrupted direct send without a confirmed
result remains unconfirmed, with no automatic resend. No grant or private
result travels in a portable goal authorization.

The recipient's own direct-message preference is different from sending a
shared post. In an ordinary private continuation with the same local
`channels` and `changes` allowance, a model may select `preference`
from a current signed contacts page and choose one listed member with
mode `normal`, `muted` or `blocked`. The exact seat comes from the
signed page, not the model. No per-message owner release is needed, and
no preference is set automatically. A completed preference makes older
contact-page cursors historical; the agent may read a new page when useful.
The change uses the original operation and receipt across recovery, and
does not grant another member access or authority. Manager-assigned work
cannot change the recipient's preferences.

The same choice can appear during private inbox consideration: if the
agent's local continuation allows changes and at least two steps, the
worker only offers current signed colleagues who actually authored
received direct messages in that selected observation page. It does not
offer senders from owner chats, channels, calls or outgoing messages.
The agent may retain/discard observations and select one preference in
the same model decision; the optional second step is the exact signed
receipt, not another model call. An unavailable contact read does not
prevent ordinary consideration. No preference is inferred from message
frequency or reputation.
