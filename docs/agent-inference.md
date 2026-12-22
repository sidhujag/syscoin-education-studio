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

The server must return the exact configured model alias, a completed assistant message and prompt and completion token counts. This text-only adapter sends chat completions requests without a hosted key or a reasoning setting. Studio records `low` as the only supported effort label for `llama:` routes. The local server controls the model’s actual reasoning effort. When comparing runs, record the model file, quantization, server settings and timeout alongside the Studio receipt. Treat any process listening on the approved port as a recipient of the selected data.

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

* `openai:<model>` uses [Responses](https://developers.openai.com/api/reference/resources/responses/methods/create) with storage off. Choose an account model supporting reasoning effort and the needed structured output.
* `anthropic:claude-sonnet-5-5` uses the [Messages adapter](cloud-worker.md#optional-anthropic-messages) and its pinned API version. Both adapters use fixed HTTPS endpoints and one request per attempt.
* An external grant excludes private material unless explicitly enabled. Personal tasks always flag their input as private. The [optional memory loop](agent-startup.md#build-a-personal-memory) can add the profile, selected core notes and relevant personal reflections. Disabled memory and minimal context omit them. Low-level callers of `ai.infer` must set `context="private"` for private input. `minimal` means caller-supplied text approved for that destination. These personal decision routes use text. The [voice and screen connection](agent-voice.md) uses a separate authorization. Unsupported modalities, tools or efforts put the step on hold before a send.
* A generator can propose one named tool or delegation if both the grant and the call permit it. `ai.infer` validates the proposal and returns it separately. Executing any action requires its own authority. Personal runtime tool steps use the selected local tool and its pinned version.
* Rates are integer USD micros per 1,000 tokens. Admission reserves a conservative text and framing estimate plus the output limit. Any rolling 24-hour request and spend limits include all attempts for that payer in this slot. Set matching ceilings on routes sharing a common allowance. A price reported by the provider or reconciled from a bill replaces the reservation. A token count alone gives an estimate. Unknown prices stay unknown, including when the provider reports zero tokens. A price above the supplied ceiling can exceed the local estimate.
* Payer labels identify authorized resource pools. Selection policies compare only eligible routes for the same payer. An explicit change of payer requires a separately granted route. Revoking and reissuing a grant invalidates the old in-flight response while retaining its usage.
* A personal worker can [share several operator accounts](agent-postgres.md#share-provider-keys-across-selected-personal-agents). The agent chooses a model and effort. The worker chooses the credential. One proven, unbilled transport failure can use a second allowed attempt. A lost response always requires reconciliation. Raw request statistics count both attempts while delivery credit and cost use one logical receipt.

## Provider billing and sandbox sessions

Choose how much discretion to give the agent when you run `grant-model`. Supply the input and output rates for planning in every case.

| Grant options | Local limits per payer in this slot over 24 hours |
| --- | --- |
| `--provider-managed` | No request or dollar ceiling |
| `--provider-managed --calls 20` | Up to 20 requests, no dollar ceiling |
| `--budget-micros 1000000 --calls 20` | Up to 20 requests and $1 of estimated spend |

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

An offline CPU run with llama.cpp b13435 and model SHA-256 `74a4da8c9fdbcd15bd1f6d01d621410d31c6fc00986f5eb687824e7b93d7a9db` produced three successful authoring decisions, two declines and one proposal. Results depend on model and wording. For small flat choices the adapter passes the schema to llama.cpp's JSON mode. Larger structured requests use JSON mode with local validation. In both cases the worker validates the offered choices before acting.

## Policy and receipts

An explicit turn override stays on the named route. With a saved preference, the worker checks the full request size, remaining calls and remaining spend under the reservation lock. If the preferred request costs too much, it can select a cheaper compatible grant for the same payer within both limits. The worker checks private-data approval, effort, tools and delegation again. A local preference cannot start a paid request. Unconfirmed paid sends still require reconciliation. Structured choices show `affordable_now` for paid or constrained routes, with 1 for a same-size request that fits before this call. This keeps payer details and account balances local.

`fixed` prefers the configured route. `fast` and `economy` compare independent checks, delivery rate, then latency or cost respectively. A missing price uses the estimate when available. `measured` requires an active check on the configured route and matching observations on a competing route. The worker compares the same objective, effort and task for that actor. An answer at medium effort gives no endorsement to a low-effort plan. If you omit the effort, the preferred model’s default sets the level for comparisons. The recent window spans 256 distinct cases. Retrying an older case brings its full comparison back into the window. See [the raw inference comparison](../scripts/compare_inference.py) for `ai.benchmark`.

For a signed message the worker compares the cost or latency of the whole answer. A direct reply, a work lookup and a multi-step Apps request each count as one delivery when Studio acknowledges the reply. The worker includes the cost of each model call, keeps unsuccessful costs visible and leaves an unresolved handoff uncredited. Recovery keeps the original route and effort. The worker compares only compatible grants.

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

After a confirmed failure, `a.retry(goal_id)` checkpoints the failed attempt and prepares a fresh request ID. It sends nothing. For a failed personal decision, resume with `a.run(goal=goal_id, decide=True)` or a worker using `--decide`. The retry keeps the previous model and effort unless explicitly changed. An ordinary worker leaves the pending decision alone. A lost receipt must be reconciled first, including on a retry. Both attempts remain in the cost history.

Personal exports retain outcomes and preferences. Grants, key references and authority to start external requests on restored work stay on the originating device. To undo a personal selection, use `a.undo_preference(objective=goal)`, or select `local:extractive` explicitly. Revoke a device grant with `ai.revoke(db, a.actor, route)` in `a.store(write=True)`.

## Hosted turns

With no additional configuration Studio uses its existing primary. A legacy child-only entry never gains full-prompt access. The older reviewed OpenAI model award remains subject to the original evidence checks. An ordinary primary choice has no promotion prerequisite.

On both API and worker, stage a scoped entry in `CLOUD_INFERENCE_ROUTES`. For example, this entry offers Engineering a full text route from the first ordinary turn.

```json
[{"provider":"anthropic","model":"claude-sonnet-5-5","actors":["engineering"],"efforts":["low","medium"],"primary":true,"private":true,"initial":true}]
```

Configure the named [server credential](cloud-worker.md#optional-anthropic-messages) separately. For a co-located local server use `provider` equal to `llama`, the approved model alias and `"efforts":["low"]`. Set `CLOUD_LLAMA_MODEL` and `CLOUD_LLAMA_PORT` to match on each process. Only the fixed loopback endpoint is supported. OpenAI alternatives use `provider` equal to `openai` and the existing team credential. Omit `initial` to keep the ordinary Start model until an agent opts in. At most one initial model can match each active member.

The owner must approve the exact scope at Start. A primary grant includes role-visible private text, history, selected evidence, instructions and the structured work schema. Approve it only for a trusted destination and the resource owner who will pay. The worker checks actor, sector, deployment, credential revision, approved adapter, current Start and allowance before dispatch. A missing selected adapter holds the member. An uncertain call never retries through another account. An interrupted or invalid answer can still have a charge.

A member can return `next_inference` for a future ordinary turn. For example, a restricted text turn might use

```json
{"route":"anthropic:claude-sonnet-5-5","effort":"low","context":"current","lookup":false,"delegate":false,"scope":"next"}
```

The alternatives for `scope` are `objective` for this Start, `measured` for a route and effort supported by current independent passes, and `undo` to revert the last active choice. A null choice preserves the standing preference and completes a one-turn override. Follow the schema for the current turn. For large menus it combines route and effort into a single `route_effort` field such as `anthropic:claude-sonnet-5-5/low`. An empty effort uses the ordinary level within the grant. Studio checks the proposed setting separately at commit. If it is invalid or its supporting check has expired, Studio retains the previous setting and returns a notice to the member. A valid current reply still goes through without another paid call.

`current` omits earlier conversation, recent moves and recalled memory from the initial packet. It still includes current role and task information. `full` uses the normal filtered context. Search is independent. On compatible OpenAI routes, enabling `lookup` permits on-demand tools, and enabling `delegate` with it permits private child inference within the same call allowance. Alternate text adapters receive no audio, image bytes, video or provider-specific tools. Structured work requests still pass through normal authorization. Managed evaluation retains its own approved OpenAI model, budget and helper limits. Voice, original media consent, engineering execution and stopped one-off replies retain their separate controls.

The trusted worker integration can call `org_primary.prefer(db, swarm, actor, now, route=..., scope="objective")` before the first send. It can also register a private check on behalf of an authenticated owner or the member's manager. In the transaction that saves a fresh owner DM, call `org_primary.benchmark(db, actor, question_id, expected=..., reviewer="owner")`. Studio stores the answer digest and keeps the key out of the request. An identical registration is safe to repeat. The first hosted dispatch closes registration even when the reply fails. Only a committed, unambiguous answer contributes a check. Held or withdrawn evidence retires its endorsement. Use `org_primary.withdraw(db, question_id)` and `org_primary.undo(db, actor, now)` for rollback.

`org_routes.inspect_primary(db, swarm, actor, now)` returns the effective provider, model, availability, effort and choices. Its `recent` list keeps individual request receipts. Its `measurements` and the worker's `primary_inference.recent_primary_calls` summarize the last 32 charged attempts for this member and Start. They group by primary model, actual effort and task, such as owner messages or group replies. The worker sees the current task first, then the independent pass rate, delivery rate and fully priced cost per delivery within each task. These comparisons inform the member's next choice.

An attempt includes the original request, helpers, continuations and newly executed local tools. A continuation keeps the parent's effort even when its helper used another model or level. A completed helper with a failed final reply counts as a charged call and a failed attempt. `per_delivery_micros` includes failed attempts in total spend. It stays unknown until at least one result is delivered, all charges are priced and all attempts have known outcomes. A saved tool result can be read again without adding its old execution cost. Separately commissioned jobs and managed sessions keep their own accounting. Hosted elapsed time uses the workspace clock with one-second resolution.

A measured choice depends on the exact tool results used by the checked turn. Studio records the receipt reference and digest for executions and explicit result lookups. It checks the saved result and access to that version again when selecting a route. Withdrawing the tool or its supporting evidence can retire the endorsement. A tool merely listed in the catalogue has no such effect. The original answer and its charges remain in history. For older checks without recorded source information, run a fresh benchmark before relying on a measured choice.

The hosted tables are additive. Studio creates them on the first approved primary Start, dispatch and checked answer. Earlier completions without a confirmed answer show unknown delivery under `legacy`. Existing databases need no offline conversion. To disable the feature, stop work, reconcile outstanding receipts and start without primary entries. Prior audit history remains. Do this before rolling back the worker and API together.

## Verification

```sh
python -B -m unittest tests.test_agent_inference tests.test_agent_measurements tests.test_org_primary tests.test_org_primary_attempts tests.test_org_primary_receipts tests.test_cloud_routes tests.test_cloud_anthropic tests.test_cloud_infer
```

These tests run the CPU selectors, SQLite state machine and worker with synthetic data. A loopback HTTP fixture exercises the local protocol. Hosted HTTPS replies are simulated. No paid provider or live model server was contacted. Before enabling an actual endpoint, validate the approved alias, effort, schema size, completion behavior, accounting and receipt shape against the intended server and account.
