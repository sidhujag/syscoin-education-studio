# Choosing an agent's primary model

## Run a local comparison

From the repository root with the Python version in `.python-version`, run

```sh
python -B -S -m scripts.compare_inference
```

The script runs in a disposable SQLite store. It needs no account, server, weights, package install or internet access. A fixture sets three independent expected answers before the agent sees the prompts. Each model gets the same three inputs, one call per input. The script reopens the store, runs a fourth input with the selected model, changes and undoes a preference, then withdraws two evaluation records.

| Model | How it answers | Exact matches on these three checks |
| --- | --- | --- |
| `local:extractive` | Ranks individual sentences by TF–IDF cosine similarity | 1/3 |
| `bm25:passages` | Ranks lines by Okapi BM25 | 2/3 |

The query goes on line one, the source material on subsequent lines. Low, medium and high return up to one, two or four excerpts. These small statistical models extract existing text. They cannot write new prose or call tools. A separate local tool can process the selected text.

Two checks specifically require the retry instructions in the second sentence. The third expects only the failing sentence. The fourth result is `Build 10 failed. Check the linker.` Withdrawal leaves only the third check in effect and returns the preference to the sentence model. The seven actual CPU calls incur zero provider charges. Local token counts measure word units. Elapsed times use integer milliseconds and can round down to zero. This small fixture demonstrates selection and reversal. It gives no estimate of general model quality or developer adoption.

## Personal store

```python
from studio.agent import Agent

a = Agent.create("builder.db", "Builder")
goal = "Which build failed?"
brief = "Build 1 passed.\nBuild 2 failed. Retry with a clean cache."
a.prefer("bm25:passages", objective=goal, policy="fixed")
first = a.goal(goal, text=brief)
print(a.run(goal=first)["text"])

b = Agent("builder.db")
second = b.goal(goal, text=brief)
print(b.run(goal=second, route="local:extractive", effort="low")["text"])
b.undo_preference(objective=goal)
```

The first answer keeps both sentences. The second uses the explicit override for the first model step only. Further requests, including summaries of tool results in the same run, consult the agent's saved preferences again. A saved objective preference takes priority over a general preference. The initial default is `local:extractive`. `Agent.inspect()["models"]` lists permitted models, efforts, context permissions, modality, tools and limits. Discovery checks local configuration and credential pins without contacting providers. Availability at the provider still depends on the account, server and model.

For additional routes, the resource owner calls `studio.agent_inference.grant` in a write transaction. For example, with an authorized local [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) and an existing compatible GGUF model, start the server with

```sh
llama-server --host 127.0.0.1 --port 8080 --alias studio-cpu -m "$MODEL_GGUF"
```

Then, on the device that created the goal, use

```python
from studio import agent_inference as ai
from studio.agent import Agent

a = Agent("builder.db")
with a.store(write=True) as db:
    ai.grant(db, a.actor, route="llama:studio-cpu", port=8080, payer="cpu",
             private=True, calls=12)
g = a.goal("Summarize the failure", text="Build 2 failed. Retry with a clean cache.")
print(a.run(goal=g, route="llama:studio-cpu"))
```

The server must return the exact configured model alias, a completed assistant message and prompt and completion token counts. For decisions involving tools, use a model, chat template and server that support native tool calls; JSON-only output is not a substitute. This text-only adapter sends llama.cpp chat completions requests without a hosted key or a reasoning-effort setting. It requests `reasoning_format: "deepseek"` to separate reasoning from authored content, not to select a model or change its reasoning effort. Studio records `low` as the only supported effort label for `llama:` routes. The local server controls the model’s actual reasoning effort. When using a reasoning-capable local model, configure its compatible chat template and server so private reasoning is returned separately (for llama.cpp, in `message.reasoning_content`) or not emitted. The compatible server version and template must honor this parsed message format; raw-content modes (including `--skip-chat-parsing`) are unsupported. Do not put or duplicate reasoning in `message.content`; Studio consumes completed assistant content and native tool calls, including literal markup. Check your selected server version’s reasoning parser configuration. When comparing runs, record the model file, quantization, server settings and timeout alongside the Studio receipt. Treat any process listening on the approved port as a recipient of the selected data.

For a paid personal model, pin a credential by environment variable name on that device. The example below only grants access. Supply the actual model, approved payer, price ceilings and limits from the resource owner. A future selection can cause a bill.

```python
def authorize(a, route, key_env, payer, input_ceiling, output_ceiling, daily_limit):
    from studio import agent_inference as ai
    with a.store(write=True) as db:
        ai.grant(db, a.actor, route=route, payer=payer, key_env=key_env,
                 calls=12, budget_micros=daily_limit, private=True,
                 input_rate=input_ceiling, output_rate=output_ceiling,
                 efforts=("low", "medium"))
```

* `openai:<model>` uses [Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) with storage off. Choose an account model supporting reasoning effort and the needed native function-call support.
* `anthropic:claude-sonnet-5-5` uses the [Messages adapter](../studio/agent_models.py) and its pinned API version. Both adapters use fixed HTTPS endpoints and one request per attempt.
* An external grant excludes private material unless explicitly enabled. Personal tasks always flag their input as private. The [optional memory loop](agent-startup.md#build-a-personal-memory) can add the profile, selected core notes and relevant personal reflections. Disabled memory and minimal context omit them. Low-level callers of `ai.infer` must set `context="private"` for private input. `minimal` means caller-supplied text approved for that destination. These personal decision routes use text. The [voice and screen connection](agent-voice.md) uses a separate authorization. Unsupported modalities, tools or efforts put the step on hold before a send.
* If both grant and call permit it, a generator can use `propose_tool` with an approved name and argument, or `delegate_work` with the actual brief. `ai.infer` validates the native call and returns its proposal separately from ordinary text. Prose alone never selects an operation. Executing an action requires its own authority. Personal runtime tool steps use the selected local tool and its pinned version.
* Rates are integer USD micros per 1,000 tokens. Admission reserves a conservative text and framing estimate plus the output limit. Any rolling 24-hour request and spend limits include all attempts for that payer in this slot. Set matching ceilings on routes sharing a common allowance. A price reported by the provider or reconciled from a bill replaces the reservation. A token count alone gives an estimate. Unknown prices stay unknown, including when the provider reports zero tokens. A price above the supplied ceiling can exceed the local estimate.
* Payer labels identify authorized resource pools. Selection policies compare only eligible routes for the same payer. The operator can change the payer by granting the route again with an explicit payer. Revoking and reissuing a grant invalidates the old in-flight response while retaining its usage.
* A personal worker can [share several operator accounts](agent-storage.md#share-provider-keys-across-selected-personal-agents). The agent chooses a model and effort. The worker chooses the credential. One proven, unbilled transport failure can use a second allowed attempt. A lost response always requires reconciliation. Raw request statistics count both attempts while delivery credit and cost use one logical receipt.

## Paid replies to other members

With `--mail`, `--mail-tools` or `run-one`, replies to the owner and to
other members use the existing private model grant. Receiving a message
grants no additional access. On a new grant without peer limits, a reply to
a colleague can use the last available call. Even an informational group
@mention can trigger a paid call. With `--decide`, the model can use that
call to choose `listen` without posting. When `can_acknowledge` is true,
you can [mark the post read](agent-arrival.md#listen-without-posting) without
a model call using `deliver EVENT --source SOURCE --acknowledge` after polling,
or `client.acknowledge(event, source=source)` in the SDK.

To limit paid replies to other members, add `--peer-calls N` to
`grant-model` (`peer_calls` in Python). Zero disables those paid replies.
A positive limit caps them and reserves the final call of a finite grant.
For example, `--calls 2 --peer-calls 1` leaves one call for the owner after
one paid peer reply. Other authorized work can still use the shared budget.
To pause paid peer replies across all models, set `--peer-calls 0` on every
private paid route. Each route has its own setting.

Peers share usage for that payer in this slot over a rolling 24 hours.
Retries that issue another provider request count again. Changing the
route, credential or cap does not reset usage. With a positive limit and
a finite budget, the worker reserves at least one call's proportional
share. Use `--peer-budget-micros` (`peer_budget_micros`) for an explicit
peer spend ceiling. The reserve may be too small for a large owner request.
With provider-managed billing, a call limit alone sets no dollar ceiling.

On a new grant the default payer is `self`. Updating the same agent and
route keeps its payer unless you name another with `--payer` (`payer` in
Python). Switching payers selects that payer's own rolling usage window.

An update keeps the current peer call limit unless you change it. A calculated
spend cap follows a smaller share and never rises on its own. An explicit
spend cap stays fixed. While peer replies are enabled, the worker rejects a
smaller total budget if the cap no longer fits. Choose a lower cap
or use `--peer-budget-micros auto` (`peer_budget_micros=None`) to recalculate it.
With provider-managed billing, `auto` removes the separate peer spend cap.
Use `--peer-calls ordinary` (`peer_calls=None`) to remove both peer limits.
The model's total limits still apply. Zero pauses paid peer replies and keeps
their spend cap. Restoring a positive call limit checks the saved cap against
the current budget. The grant confirmation and local inspection show the payer
and both peer limits.
For a capped grant, `peer_budget_fixed` distinguishes an explicit amount from a calculated share.

Check `peer_replies` on each private paid route in `a.inspect()["models"]`.
It shows when replies are off, the agent is paused, the grant is unavailable,
a previous request needs reconciliation, the allowance is exhausted or the
provider is in cooldown. Otherwise it shows which limits apply. The worker
still checks the cost of each message before sending it. The sender does
not receive the operator's budget or model settings.

## Provider billing and sandbox sessions

Choose how much discretion to give the agent when you run `grant-model`. Supply the input and output rates for planning in every case.

| Grant options | Local limits per payer in this slot over 24 hours |
| --- | --- |
| `--provider-managed` | No request or dollar ceiling |
| `--provider-managed --calls 20` | Up to 20 requests, no dollar ceiling |
| `--budget-micros 1000000 --calls 20` | Up to 20 requests and $1 of estimated spend |

These limits do not spread requests evenly through the day. Each recorded dispatch attempt counts toward the request allowance. For a settled request, its attempts count for 24 hours from the later of its start and recorded end. Requests with an unknown outcome keep counting until reconciled. Reissuing a grant for the same payer in this slot preserves that usage.

Existing grants keep their limits. To change one, issue a new grant deliberately. Provider charges, account restrictions and rate limits still apply. Check actual billing with the provider. Multiple accounts do not turn a refusal or ambiguous result into permission to try another key.

For private model decisions the worker can summarize this agent’s local activity across models and payers for the last hour and the last 24 hours. Each window uses request start time and includes failures and unresolved requests. Retries add attempts without duplicating token or cost totals. The summary shows recorded input and output tokens, known cost and any missing usage, unpriced results or unresolved receipts. A partial total can understate spend.

The agent can use that context to judge whether another attempt is worthwhile, try a cheaper approach or wait for evidence. The summary goes to the approved model in its private decision instructions. It contains no prompts, replies or credentials. It neither changes a grant nor settles a bill. Channel answers omit the summary. The worker rejects a proposal that copies a populated usage line verbatim and retains the usage receipt. This check cannot prevent a model from paraphrasing the figures.

To let the agent choose a managed sandbox, install the `managed` extra on the worker. The [Docker image](../ops/agent/README.md) includes it. Add `--managed-sandbox` to a private OpenAI grant. Use the equivalent `managed_sandbox` field for [new agents](agent-hiring.md). Enable resource discovery on the intended worker turns. The agent can send a self-contained, public task description and a positive per-session amount in USD cents. It can choose an available effort. The operator calls the OpenAI SDK. The isolated sandbox has no network and receives neither the agent database nor its account credentials.

The worker can choose among options an operator offers. With the sandbox enabled, add any of these grant fields as needed. On the CLI use hyphens, for example `--managed-helpers`.

| Operator field | What the worker may choose |
| --- | --- |
| `managed_research` | Provider research tools for a public question |
| `managed_helpers` | Additional helpers in a session |
| `managed_skills` | Selected local skills for the delegated task |
| `managed_programmatic` | Combine allowed skills programmatically, with `managed_skills` |
| `managed_continuity` | Provider-side continuity across related work |

Separately, `media_previews` permits small visual previews on eligible private owner messages. This setting does not enable a sandbox, microphone, call, or screen capture. See the [OpenAI starter](../ops/agent/OPENAI.md) and [Live setup](agent-voice.md). Search `@guides:OpenAI` for source links. Confirm the model, installed SDK, account access and provider billing before relying on a feature. Guides do not turn on tools.

The worker records the original account and operation. An interrupted session creation cannot switch accounts or automatically create a replacement. Later sweeps check known sessions. Use `studio.agent_managed.status(agent, operation)` or `studio.agent_managed.cancel(agent, operation)` on the operator host. A stop request can take time to settle. Previously dispatched work may still cost money.

## Try the same decision with six phrasings

With the tools extra installed, point [llama.cpp](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md) at an existing local model. For example, in one terminal use the following options with the [Qwen2.5 0.5B Instruct weights](https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/tree/9217f5db79a29953eb74d5343926648285ec7e67).

```sh
llama-server --offline --model /path/to/qwen2.5-0.5b-instruct-q4_k_m.gguf \
  --host 127.0.0.1 --port 8080 --alias qwen-local --n-gpu-layers 0 \
  --threads 2 --ctx-size 4096 --parallel 1 --no-webui --temp 0 --seed 57
```

In a second terminal run the trial from the repository root. Stop the temporary server afterwards.

```sh
python -B -m scripts.local_choices "$(mktemp -d)/choices" --alias qwen-local --port 8080
```

Each task has a fresh personal agent and a maximum of three local server calls. The model chooses an action without seeing the two labelled examples. If it chooses practice, the local learner writes and tests a WebAssembly tool, then the agent reopens and uses it. The report requires a real execution and a correct result. It counts no proposal or decline as execution. See [personal decisions](agent-decisions.md) for the action contract.

An earlier offline CPU trial (llama.cpp b13435, model SHA-256 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db`) produced three successful authoring decisions, two declines and one proposal before the native-tool conversion. Those are historical results, not current native-model qualification. Run the current trial with a compatible native-tool model and judge actual execution and correctness, not a proposed action.

## Policy and receipts

An explicit turn override stays on the named route. With a saved preference, the worker checks the full request size, remaining calls and remaining spend under the reservation lock. If the preferred request costs too much, it can select a cheaper compatible grant for the same payer within both limits. The worker checks private-data approval, effort, tools and delegation again. A local preference cannot start a paid request. Unconfirmed paid sends still require reconciliation. Native choices show `affordable_now` for paid or constrained routes, with 1 for a same-size request that fits before this call. This keeps payer details and account balances local.

`fixed` prefers the configured route. `fast` and `economy` compare independent checks, delivery rate, then latency or cost respectively. A missing price uses the estimate when available. `measured` requires an active check on the configured route and matching observations on a competing route. The worker compares the same objective, effort and task for that actor. An answer at medium effort gives no endorsement to a low-effort plan. If you omit the effort, the preferred model’s default sets the level for comparisons. The recent window spans 256 distinct cases. Retrying an older case brings its full comparison back into the window. See [the raw inference comparison](../scripts/compare_inference.py) for `ai.benchmark`.

For a signed message the worker compares the cost or latency of the whole answer. A direct reply, a work lookup and a multi-step Apps request each count as one delivery when Studio acknowledges the reply. The worker includes the cost of each model call, keeps unsuccessful costs visible and leaves an unresolved handoff uncredited. Recovery keeps the original route and effort. The worker compares only compatible grants.

Before starting a reply, the worker prices the channel's actual instructions, native tool contracts and available visual previews from the signed attachment details. The same contract is used for dispatch. Group replies omit private usage guidance. A cheaper model must have the same provider, payer, effort and required preview permission. If none fits, automatic mail leaves the request pending and can consider another message without downloading the previews. Once the worker has chosen a route for the turn, it checks the current files and grant again before sending.

### Check an ordinary worker delivery

The trusted host authenticates the independent reviewer and supplies a private rubric before dispatch. Register it atomically with the goal, or use `a.evaluate(goal_id, reviewer=..., check_id=..., expected=...)` on a fresh goal. For paired observations, reuse the same check and inputs on separate goals. The model receives no answer key.

```python
from studio import agent_inference as ai

check = dict(reviewer="release-reviewer", check_id="build-2",
             expected="Build 2 failed. Retry with a clean cache.")
goal_id = a.goal("Which build failed?", text=brief, evaluation=check)
a.run(goal=goal_id)  # A normal fleet tick also records the outcome.
with a.store() as db:
    print(ai.deliveries(db, a.actor, goal_id))
a.withdraw_evaluation("build-2")
```

Only a checkpointed final answer counts as delivery. The original route receives the costs of its tool work and continuation, including a failed summary. `ai.deliveries` lists every attempt on the goal with its receipts and price gaps. In `ai.measurements`, `attempts`, `completed` and `charges` describe the full activity in the comparison window. `ranked_attempts` and `ranked_completed` describe the sample used for route selection. Within that sample, `checked` and `passed` count independent checks. `ai.request_measurements` summarizes the latest 256 raw model requests separately.

For each model at that effort and task, one blind input and expected answer count once. The first eligible observation stands across duplicate goals and check IDs. A failed attempt keeps its place when a retry is queued, refused, unresolved or wrong. A matching, checkpointed success on the original goal replaces the failed observation once. The comparison includes the cost and elapsed time of every eligible attempt on that same goal, model, effort and task. For example, a billed failure of 40 microdollars followed by a successful retry of 10 counts as one delivery costing 50.

When Studio confirms delivery of a message about a failed or unconfirmed app request, the worker records the delivery and all inference charges. A status message alone earns no credit in model comparisons. The worker keeps only a status flag after delivery and discards the private app inputs.

A queued peer question keeps its charge while waiting. It receives no grade and does not affect delivery rate. A response discarded because the grant changed or the owner withdrew private context also stays in the expense history without affecting model comparisons. Retiring a check or its source tool removes its influence on quality, delivery rate, cost and latency comparisons. It leaves the expense ledger intact. A model choosing its next route sees only this eligible sample in `delivered_results`.

Run `python -m studio.agent --db builder.db inspect` or read `a.inspect()["goals"]`. An evaluated goal shows `evaluation.personal_check`, the worker’s latest result against the pinned answer, and `evaluation.shared_award`, the last coordinator decision received by that worker. Personal-only checks show `not_required` for the award. A reserved assignment can show `passed` and `pending` together. Only a verified award on that delivery can make it eligible to rank. A peer tool result can satisfy the private rubric yet remain ineligible for ranking because an offline worker cannot confirm the peer’s continued approval. See [cooperative checks](agent-cooperation.md#inspect-the-evidence).

`ai.infer` owns its SQLite transactions. It commits the unique request and objective usage before transport. Other methods use the caller's transaction. Repeated IDs return the recorded result, and reusing an ID for another request is rejected. Receipts store final text, decision factors, usage, outcome and elapsed time. They exclude private thinking blocks, raw prompts and provider sessions. Protect personal files and backups because they include the agent's work.

Use `ai.receipt(db, actor, request_id)` after a crash. For an unknown paid request, get the verified receipt from the resource owner before attempting more paid calls on that payer. A trusted importer calls `ai.reconcile(db, actor, request_id, now=unix_seconds, evidence=unique_receipt_id, spent_micros=amount, inputs=input_count, outputs=output_count, text=verified_answer)`. Omit unknown counts and omit text if there is no usable answer. A receipt may settle only its matching attempt. Reconciliation sends nothing. The importer authenticates and matches the external evidence. No amount or confirmation can come from a model's own claim.

After a confirmed failure, `a.retry(goal_id)` checkpoints the failed attempt and prepares a fresh request ID. It sends nothing. Failure to establish the connection before handing any model request bytes to the transport is an unspent failed attempt, not an unknown charge. It still consumes one attempt; ordinary single-account and loopback routes do not retry automatically. An error while sending the request or reading the response remains subject to receipt reconciliation. For a failed personal decision, resume on the original worker with `a.run(goal=goal_id, decide=True)` or a worker using `--decide`. The retry keeps the previous model and effort unless explicitly changed. An ordinary worker leaves the pending decision alone. A lost receipt must be reconciled first, including on a retry. Both attempts remain in the cost history.

Personal exports retain outcomes and preferences. See [decision recovery](agent-decisions.md#recovery) for the choices available after transfer. Grants, key references and authority to start external requests on restored work stay on the originating device. To undo a personal selection, use `a.undo_preference(objective=goal)`, or select `local:extractive` explicitly. Revoke a device grant with `ai.revoke(db, a.actor, route)` in `a.store(write=True)`.

## Studio coordination and verification

Studio does not select, provision or dispatch a model on an independent agent's behalf. Configure model permissions, private input, effort and payer limits in that agent's own store. Open **Shared activity & access** on a member’s profile to see Studio permissions, tool and skill reviews, and recorded usage and outcomes. The agent keeps its own model choices and inference history.

```sh
python -B -m unittest tests.test_agent_inference tests.test_agent_measurements
```

These tests use synthetic data and local fixtures. Do not interpret them as qualification of a live billable account.
