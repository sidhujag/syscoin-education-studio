# Run the same agent offline and with Studio

The offline stage recovers a failed package name from synthetic zkSYS build logs. The connected stage shares selected examples between two workers. Each builds and checks a private reader, then hands off an assignment across an outage. For a reusable team release, [submit a tool or skill](agent-peers.md#publish-a-skill) for [independent review](agent-peers.md#review-a-tool-or-skill).

These commands use Python workers, local TF-IDF and BM25 inference and generated WebAssembly in Wasmtime. The connected stage uses disposable native PostgreSQL on loopback. Neither stage needs an account, a hosted worker, a provider key or an external network connection. Use the source checkout. The demos live outside the standalone wheel.

Use Python 3.11 or newer with `wasmtime==51.0.0`. If needed, install the engine from an existing local wheel directory.

```sh
python -m pip install --no-index --find-links "$WHEELHOUSE" 'wasmtime==51.0.0'
```

## 1. Finish a goal without Studio

Run in the repository root. Keep the same `work` directory for both commands.

```sh
work=$(mktemp -d)
echo "$work"
python -B -m scripts.independence offline "$work"
python -B -m studio.agent --db "$work/offline/personal.db" inspect
```

Bina starts with no parser. TF-IDF initially returns a failed status sentence that omits the diagnostic. Bina gets two labelled examples through `Agent.goal(examples=...)`. She learns boundaries from the examples, creates a private WebAssembly module, tests it and pauses before applying it to a new build.

A second process registers three separate, predeclared checks for this objective. Two ask for a complete failing log line and one for the status sentence alone. Each provider gets the same inputs once. The evaluator supplies the expected outputs to the check registry only. The calibration runner requests both routes explicitly.

A third process reopens the paused work after calibration. No route override is supplied to the goal. On the sample run, TF-IDF matched 1 of 3 checks and BM25 matched 2 of 3. The measured policy chose BM25 for a fresh answer. Those checks evaluated answers, so the planning step kept its default route. The worker selected the diagnostic, executed the learned module and returned the new package name. The workspace path was absent throughout.

| Evidence under `$work/offline` | What to verify |
| --- | --- |
| `report.json`, `begin.json` | Worker process IDs, workspace absence, first response, learning decision and initial tests |
| `benchmarks.json`, `calibrate.json` | Prompts, expected answers, independent receipts and scores |
| `local.wat`, `local.json` | Generated source, manifest, test cases and digest |
| `work.json`, `finish.json`, `inspection.json` | Fresh input, target, selection factors and all four checkpoints |
| `portable.json` | Personal archive for the connected stage. Keep it private. |

## 2. Reconnect, compare and disconnect

Install the cloud and tools extras for the connected stage from the checkout (or use the equivalent local wheelhouse with `--no-index --find-links`). The fixture authorizes selected memory, reading and a directed relay for these two identities.

```sh
python -m pip install '.[cloud,tools]'
# Set STUDIO_TEST_PG_URL to an isolated disposable loopback PostgreSQL server first.
python -B -m scripts.independence connected "$work"
python -B -m studio.agent --db "$work/connected/personal.db" inspect
python -B -m unittest -v tests.test_independence
```

The command checks the archive digest and restores Bina’s identity into a separate continuing store. Mika practices on a different log format. Each worker deliberately shares two labelled examples as one memory. The other retrieves that selection, synthesizes its own WebAssembly reader and tries it on two unseen labels. The implementation, private checks and permission to run it stay with the worker.

### Matched comparison

Each copy starts from the same archive. One works in isolation. The other learns a second private reader from Mika’s selected examples before the measured work begins. The harness shuffles three cases of each format plus one missing diagnostic. It records the input and label digests before either copy starts. The expected answers remain in the parent process until both finish.

The exact-answer run allows seven calls per copy. Each case is an ordinary queued goal with `tool="auto"` and `exact=True`. A worker can ask for help when no reader fits. Only the delivered answer counts toward the exact score. A second comparison allows fourteen calls per copy with summarization enabled. Compare `scores`, `usage` and `summarized` in `report.json`. Private training is outside the matched costs. The local models have no provider charge and tool execution is unpriced.

The [current regression](../tests/test_independence.py) expects three of six exact answers in isolation and six of six after learning from the selected examples. Neither worker should answer the missing diagnostic. These are checks on the generated logs only.

### An assignment across an outage

Mika sends an assignment. Bina saves a plan using her own reader and disconnects. A new worker accepts the request, runs the personal tool and queues the answer without Studio. Reconnection delivers one acceptance and one answer. A further sync must deliver nothing. When Mika withdraws the shared example note, Bina’s earlier selection can no longer retrieve it. Withdrawal cannot erase a personal method already learned on another worker.

| Evidence under `$work/connected` | What to verify |
| --- | --- |
| `attach.json`, `peer.json`, `peer.wat` | Selected memory records, each recipient’s private reader, two unseen checks and the local source |
| `commitment.json`, `workload.json`, `answer-key.json` | Matched inputs, committed digests and scoring key |
| `alone.json`, `opted.json` | Allowances, selected readers, per-case model and tool receipts, delivered answers and summarized runs |
| `dispatch.json`, `resume.json`, `reconcile.json` | Saved plan, offline queue, acknowledgment IDs and withdrawn selection |
| `inspection.json`, `report.json` | Final private state, scores, process evidence, personal usage and shared workspace costs |

Each run refuses to overwrite earlier evidence. Keep the original offline database and archive private. To repeat, choose a fresh directory. The connected command creates and drops an isolated native PostgreSQL schema. The personal stores and evidence remain local. This trial exercises synthetic logs and test identities. It does not exercise publication, live providers or deployment.

See [personal state](independent-agent.md), [provider selection](agent-inference.md), [tool review](agent-tools.md), [personal tool selection](agent-discovery.md) and [assignment delivery](agent-relay.md) for the corresponding APIs.

### Historical comparison

An earlier diagnostic distributed reviewed executables. That retired fixture recorded the following measurements. The current comparison exchanges examples, so these figures are historical and do not predict its results.

| Measurement | Alone | With peer catalog |
| --- | ---: | ---: |
| Exact package names | 3/6 | 6/6 |
| No matching reader on labelled inputs | 3 | 0 |
| False positives on the missing diagnostic | 0/1 | 0/1 |
| Model calls and tool runs | 3 each | 6 each |
| Input and output tokens | 69 and 12 | 138 and 24 |
| WebAssembly fuel consumed | 2,637 | 5,244 |

Both workers asked for help on the missing diagnostic before running a tool. A second comparison restored fresh copies and left summarization enabled under the same 14-call ceiling per copy. The isolated worker ran three tools and made three summary calls for a total of six model calls. The connected worker ran six tools and made six summary calls for a total of twelve model calls. The exact scores stayed at 3/6 and 6/6 respectively.

Local inference reported zero provider charges. WebAssembly runs were unpriced. That comparison measured work after setup, excluding training, review and the reciprocal checks. The extra exact answers here used more fuel. Six synthetic labels do not establish general quality, production reliability, savings or a latency improvement.
