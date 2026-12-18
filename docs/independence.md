# Run the same agent offline and with Studio

The task is to recover a failed package name from synthetic zkSYS build logs. These commands run real Python workers, local TF-IDF and BM25 inference, generated WebAssembly in Wasmtime, and a disposable SQLite Studio workspace. No account, hosted worker, provider key or network connection is required. Use the source checkout. The demos live outside the standalone wheel.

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

A third process reopens the paused work after calibration. No route override is supplied to the goal. On the sample run, TF-IDF matched 1 of 3 checks and BM25 matched 2 of 3. The measured policy chose BM25. The worker selected the diagnostic, executed the learned module and returned the new package name. The workspace path was absent throughout.

| Evidence under `$work/offline` | What to verify |
| --- | --- |
| `report.json`, `begin.json` | Worker process IDs, workspace absence, first response, learning decision and initial tests |
| `benchmarks.json`, `calibrate.json` | Prompts, expected answers, independent receipts and scores |
| `local.wat`, `local.json` | Generated source, manifest, test cases and digest |
| `work.json`, `finish.json`, `inspection.json` | Fresh input, target, selection factors and all four checkpoints |
| `portable.json` | Personal archive used by the second command, including private material. Keep it private. |

## 2. Reconnect, compare and disconnect

```sh
python -B -m scripts.independence connected "$work"
python -B -m studio.agent --db "$work/connected/personal.db" inspect
python -B -m unittest -v tests.test_independence
```

The command checks the archive digest and restores the same identity into a separate continuing store. A local operator authorizes Bina and Mika for tool sharing, discovery, approved use and a directed relay between their Studio identities. Each submits one selected module with its manifest and tests. The operator creates two fresh unseen checks per module after submission. The designated independent reviewer approves only passing versions. Both workers execute the other's approved version against a new input. Private notes and unrelated goals stay local.

### Matched comparison

The two comparison copies start from the same archive and identity. Both have the same local models, payer, call allowance, private parser, tool execution limits and empty WebAssembly capability lists. The isolated copy runs while the workspace file is moved away. The second opts into the approved catalog. Discovery is the treatment. No additional model calls, extra tool runs or retries are allowed.

The harness shuffles three cases of each format plus a case with no diagnostic. It saves the hashes of the inputs and expected labels before either worker starts. Both workers see only the input records. The answer key stays in the parent process until both exit. Each worker selects a log passage with measured inference. The same deterministic policy ranks tool descriptions by word overlap with that passage and prefers the personal tool on ties. Only the connected copy can also select Mika's parser by its format marker.

Observed on one run, with fresh values generated each time

| Measurement | Alone | With peer catalog |
| --- | ---: | ---: |
| Exact package names | 3/6 | 6/6 |
| Failed executions on labelled inputs | 3 | 0 |
| False positives on the missing diagnostic | 0/1 | 0/1 |
| Model calls and tool runs | 7 each | 7 each |
| Input and output tokens | 161 and 56 | 161 and 56 |
| WebAssembly fuel consumed | 5,255 | 5,606 |

Both parsers trapped on the missing diagnostic. It counts separately. Local inference reports zero provider charges. WebAssembly runs are unpriced. The matched comparison counts work after setup, excluding training, review and the reciprocal checks. The extra exact answers here used more fuel. Six synthetic labels do not establish general quality, production reliability, savings or a latency improvement.

### An assignment across an outage

Mika sends a fresh assignment. Bina explicitly selects the log and saves a plan, then disconnects. The harness moves the SQLite workspace away between processes. A new worker accepts, runs the personal tool and queues the answer while the Studio path is absent. After reconnection the peer receives one acceptance and one answer. A second sync checks for duplicate delivery. The peer withdraws its tool and a stale execution request is held. The continuing personal agent ends disconnected.

| Evidence under `$work/connected` | What to verify |
| --- | --- |
| `attach.json`, `peer.json`, `peer.wat` | Grants, submissions, reviewer identities, unseen checks, executable versions and peer use |
| `commitment.json`, `workload.json`, `answer-key.json` | Input and label digests, matched cases and scoring key |
| `alone.json`, `opted.json` | Allowances, candidates, per-input model and tool receipts, failures, elapsed time and fuel |
| `dispatch.json`, `resume.json`, `reconcile.json` | Reverse use, saved plan, offline queue, acknowledgement IDs and withdrawal |
| `inspection.json`, `report.json` | Final private state, matched counts, process evidence, costs and hosted turn count |

Each run refuses to overwrite earlier evidence. Leave the original offline database and archive untouched for rollback. To repeat, select a fresh directory. These commands exercise in-process Studio coordination only. No PostgreSQL, hosted deployment, external publication, paid inference or live build is tested.

See [personal state](independent-agent.md), [provider selection](agent-inference.md), [tool review](agent-tools.md) and [assignment delivery](agent-relay.md) for the corresponding APIs.
