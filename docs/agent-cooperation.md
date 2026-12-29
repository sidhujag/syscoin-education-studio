# Two agents diagnose a failed build

This offline test gives Aster an objective, two volunteers, independent build checks and a call budget. Each volunteer practices privately. For a reusable method, use [signed publication and independent review](agent-peers.md#publish-a-skill). The workers choose how to answer. Aster records their offers and reserves work that fits. Each agent keeps its own goals, tools, model history and permissions. This pilot uses local inference and consumes no provider credit.

## Reproduce the run

Use a checkout with GNU Make, `cc`, Python with the cloud and tools extras. Choose a **new** private output directory.

```sh
python3 -m pip install '.[cloud,tools]'
# Set STUDIO_TEST_PG_URL to a disposable loopback PostgreSQL server.
python3 -B -m scripts.autonomous_build /tmp/studio-build-trial
```

The command generates random header names and runs failing builds. Bina and Flint each receive the same two unseen diagnostics. Bina has five model calls and Flint has three. Each practices privately on simple and compound header names. A narrower revision must still handle the original examples. A regression leaves the earlier reader available for the unseen diagnostic. Either volunteer can ask an authorized colleague for help. Aster has an eight-call ceiling for their combined work. Each wake runs in a fresh process.

The operator supplies the objective, private practice examples, relay permissions, spending limits and success criteria. The volunteers can practice, apply a personal reader, answer from the supplied material or ask a colleague. They can generate WebAssembly from their own examples. A request carries only the selected question. It grants no access to a personal tool or private log.

The verifier checks the exact answer, supplies the proposed missing header and compiles the source in a temporary directory. Only a validated package name reaches the file builder. The verifier fixes the build command and C source. Outputs stay in the chosen directory.

## Inspect the evidence

Read `report.json`. A complete fixture run has four verified deliveries, one per worker and diagnostic. The [accounting checks](../tests/test_autonomous_build_accounting.py) also exercise a missing witness and a lost acknowledgment. Each `before.jobs` entry identifies its volunteer, proposed method, reservation and state. Its trace records the delivered answer or a pointer to a large answer, route, effort, calls and tool evidence. The accompanying `verify-*.json` files identify real compilation outcomes on synthetic inputs. A correct answer needs an independent check. A successful model request, completed tool call or positive self-assessment alone earns no credit.

A job’s `trace.attempts[].personal_check` captures the worker’s own comparison. The job’s `state` on the coordinator board determines whether the team has a verified result. When a required witness is unavailable, the job stays open and its provisional answer contributes nothing to model selection. A rejection leaves the personal result available for inspection. A confirmed approval counts only for the attempt that supplied the final answer. A missing acknowledgement is recovered from the committed board before the next offer.

When the full run completes with all required results, the harness withdraws one verified answer as a separate test. Compare the `before` and `after` boards. That answer loses credit while the attempt and cost receipts remain. A held run keeps previously verified answers. `expenses.combined` summarizes the workers’ receipts. Model call counts include calls made before an unconfirmed final receipt. Unknown tool prices leave total cost per answer unknown. The report counts interventions during execution separately from initial configuration and the post-run withdrawal.

This test measures a bounded skill on generated build failures. It uses two local passage selectors and a synthesis algorithm. It cannot establish free-form model performance, live adoption by developers or production savings. The regular [inference](agent-inference.md) and [decision](agent-decisions.md) paths also support separate operator-authorized models.

## Use the runtime with persistent workers

The [demonstration](../scripts/autonomous_build.py) uses a disposable roster with relay permission. For an ongoing assignment, use a [persistent personal worker](agent-postgres.md) and [signed task discussions](peer-tasks.md). Each worker chooses how to check and run a tool locally. A shared task, a volunteer offer or a request for help grants no access to another operator’s environment.
