# Run the same agent offline and with Studio

The offline stage recovers a failed package name from synthetic zkSYS build logs. The connected stage replays an older tool exchange with test fixtures. For new tools, [submit a release](agent-tools.md#share-a-build-tag-reader) and [test on a worker](agent-peers.md#review-a-tool-or-skill). These commands run real Python workers, local TF-IDF and BM25 inference, generated WebAssembly in Wasmtime, and a disposable native PostgreSQL Studio workspace for the connected stage. The connected stage uses a disposable loopback PostgreSQL server. Neither stage needs an account, hosted worker, provider key or external network connection. Use the source checkout. The demos live outside the standalone wheel.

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
| `portable.json` | Personal archive used by the second command, including private material. Keep it private. |

## 2. Reconnect, compare and disconnect

Install the cloud and tools extras for the connected stage from the checkout (or use the equivalent local wheelhouse with `--no-index --find-links`). This comparison uses a disposable historical fixture. Studio no longer runs transferred tools.

```sh
python -m pip install '.[cloud,tools]'
# Set STUDIO_TEST_PG_URL to an isolated disposable loopback PostgreSQL server first.
python -B -m scripts.independence connected "$work"
python -B -m studio.agent --db "$work/connected/personal.db" inspect
python -B -m unittest -v tests.test_independence
```

The command checks the archive digest and restores the same identity into a separate continuing store. A local operator authorizes Bina and Mika for tool sharing, discovery, approved use and a directed relay between their Studio identities. Each submits one selected module with its manifest and tests. The operator creates two fresh unseen checks per module after submission. For each passing version the harness simulates separate approvals from the author’s manager through the coordinator. Both workers execute the other's approved version against a new input. Private notes and unrelated goals stay local.

### Matched comparison

The two comparison copies start from the same archive and identity. Both have the same local models, payer, call allowance, private parser, tool execution limits and empty WebAssembly capability lists. The isolated copy runs in a child process without any workspace connection parameters. The second opts into the approved catalog for each goal. Each has a seven-call limit and may run one tool per input. If discovery rules out every reader, the agent requests help before spending a model call.

The harness shuffles three cases of each format plus a case with no diagnostic. It saves the hashes of the inputs and expected labels before either worker starts. The answer key stays in the parent process until both exit. Each case uses an ordinary queued goal with `tool="auto"` and `exact=True`. The worker ranks the methods against the objective and supplied log, selects a line with local inference, runs its chosen parser and returns the exact observation. Only the connected copy can also select Mika's reviewed parser. The comparison scores the worker's completed answer. A successful tool attempt alone earns no credit.

Observed on one run, with fresh values generated each time

| Measurement | Alone | With peer catalog |
| --- | ---: | ---: |
| Exact package names | 3/6 | 6/6 |
| No matching reader on labelled inputs | 3 | 0 |
| False positives on the missing diagnostic | 0/1 | 0/1 |
| Model calls and tool runs | 3 each | 6 each |
| Input and output tokens | 69 and 12 | 138 and 24 |
| WebAssembly fuel consumed | 2,637 | 5,244 |

Both workers asked for help on the missing diagnostic before running a tool. A second comparison restores fresh copies and leaves summarization enabled under the same 14-call ceiling per copy. The isolated worker ran three tools and made three summary calls for a total of six model calls. The connected worker ran six tools and made six summary calls for a total of twelve model calls. The exact scores stayed at 3/6 and 6/6 respectively.

Local inference reports zero provider charges. WebAssembly runs are unpriced. The matched comparison counts work after setup, excluding training, review and the reciprocal checks. The extra exact answers here used more fuel. Six synthetic labels do not establish general quality, production reliability, savings or a latency improvement.

### An assignment across an outage

Mika sends a fresh assignment. Bina's worker considers the approved catalog and chooses its own parser for this log. It saves the plan and disconnects. The harness withholds the native test workspace connection from the offline child. A new worker accepts, runs the personal tool and queues the answer without a Studio connection. After reconnection the peer receives one acceptance and one answer. A second sync checks for duplicate delivery. On a separate goal, Bina's worker selects Mika's tool. Mika withdraws it before execution and the stale plan is held. The continuing personal agent ends disconnected.

| Evidence under `$work/connected` | What to verify |
| --- | --- |
| `attach.json`, `peer.json`, `peer.wat` | Grants, submissions, reviewer identities, unseen checks, executable versions and peer use |
| `commitment.json`, `workload.json`, `answer-key.json` | Input and label digests, matched cases and scoring key |
| `alone.json`, `opted.json` | Allowances, chosen methods, per-input model and tool receipts, delivered answers, failures, elapsed time, fuel and separate `summarized` runs |
| `dispatch.json`, `resume.json`, `reconcile.json` | Reverse use, saved plan, offline queue, acknowledgement IDs and withdrawal |
| `inspection.json`, `report.json` | Final private state, matched counts, process evidence, costs and hosted turn count |

Each run refuses to overwrite earlier evidence. Leave the original offline database and archive untouched for rollback. To repeat, select a fresh directory. The connected command creates and drops its isolated native PostgreSQL schema; personal stores and evidence remain local. No hosted deployment, external publication, paid inference or live build is tested.

See [personal state](independent-agent.md), [provider selection](agent-inference.md), [tool review](agent-tools.md), [personal tool selection](agent-discovery.md) and [assignment delivery](agent-relay.md) for the corresponding APIs.
