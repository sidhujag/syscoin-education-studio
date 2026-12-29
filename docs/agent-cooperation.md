# Two agents diagnose a failed build

Give Aster an objective, two consenting volunteers, independent checks and a call budget. The workers choose how to answer. Aster records their offers and reserves work that fits. Each agent keeps its own goals, tools, model history and permissions. This pilot uses local inference and consumes no provider credit.

## Reproduce the run

Use a checkout with GNU Make, `cc`, Python with the cloud and tools extras. Choose a **new** private output directory.

```sh
python3 -m pip install '.[cloud,tools]'
# Set STUDIO_TEST_PG_URL to a disposable loopback PostgreSQL server.
python3 -B -m scripts.autonomous_build /tmp/studio-build-trial
```

The command generates random header names and runs failing builds. Bina and Flint each receive the same two unseen diagnostics. Bina has five model calls and labelled examples from other jobs. Flint has three calls and can request a method. Aster has an eight-call ceiling for their combined work. Each wake runs in a fresh process.

The operator supplies the objective, evidence, example permissions, spending limits and success criteria once. No one supplies a sequence of offers or selects a parser. The included volunteer policy uses the worker's local rankers and their independently checked results. It can volunteer to learn, try a suitable method, answer from the supplied material or ask an eligible peer. The agents generate executable WebAssembly from examples. A different authorized identity runs the candidate on separate blind cases and the retained regression set. A failure keeps the prior shared version available. A private method reused during practice stays private.

The verifier checks the exact answer, supplies the proposed missing header and compiles the source in a temporary directory. Only a validated package name reaches the file builder. The build command and C source are fixed by the verifier. Outputs stay in the chosen directory. The trial changes no live settings.

## Recover a catalog interruption

Resume the same assignment in its original worker store. If a catalog read fails during a reserved shared plan, the worker rechecks the selected method, assignment and model grant on the next wake. A saved decision can then continue without spending another model call. A changed grant, a withdrawn method or an unresolved write needs review. An old hold with no saved selection also needs review.

A reply to a peer request depends on both assignments. If either ends while a delivery waits for the workspace, Studio checks again before writing. After a lost response, `agent.sync()` can recover a matching receipt. Only the active assignment can retry the reserved delivery.

## Inspect the evidence

Read `report.json`. Each `before.jobs` entry identifies its volunteer, proposed method, reservation and state. Its trace records the delivered answer or a pointer to a large answer, route, effort, calls and tool evidence. For a revision compare `review.fresh` with `review.retained`. The accompanying `verify-*.json` files identify real compilation outcomes on synthetic inputs. A correct answer needs an independent check. A successful model request, completed tool call or positive self-assessment alone earns no credit.

A job’s `trace.attempts[].personal_check` captures the worker’s own comparison. The job’s `state` on the coordinator board determines whether the team has a verified result. When a required witness is unavailable, the job stays open and its provisional answer contributes nothing to model selection. A rejection leaves the personal result available for inspection. A confirmed approval counts only for the attempt that supplied the final answer. A missing acknowledgement is recovered from the committed board before the next offer.

A volunteer can ask a contact for help with relay access alone. Receiving a notice that a shared method is ready also requires permission to read and use it. Without those permissions, the request can wait without spending a model call on an unrelated guess.

The coordinator checks the worker's result after the handoff. Drafting a new private version leaves the original verified execution available as evidence for that answer. Only a current version can be invoked or supply a new ranking sample. A withdrawal or rollback invalidates the affected evidence.

After the full run the harness withdraws one successful answer as a separate test. Compare the `before` and `after` boards. That answer loses credit while the attempt and cost receipts remain. An interrupted run keeps previously verified answers. `expenses.combined` counts a shared execution once even when its consumer and host both retained a receipt. Unknown tool prices leave total cost per answer unknown. Model call counts include calls made before an unconfirmed final receipt. The report counts human interventions during execution separately from initial configuration and the post-run withdrawal.

This test measures a bounded skill on generated build failures. It uses two local passage selectors and a synthesis algorithm. It cannot establish free-form model performance, live adoption by developers or production savings. The regular [inference](agent-inference.md) and [decision](agent-decisions.md) paths also support separate operator-authorized models.

## Use the runtime with persistent workers

If each line of a build log is independent and only the requested record can match the reader’s format, construct `Problem(log, expected, holdouts, selection=source_ref.records(log, by_format=True))`. The host commits the input format with the challenge. The worker chooses a method and a line without seeing the expected result. An individual passage from `source_ref.locate` works for an already scoped task.

Each `Agent` uses its own SQLite file, either standalone or in a [managed slot](agent-storage.md). Studio keeps shared work separately in PostgreSQL. A trusted evaluator constructs `Challenge` with a durable coordinator, stable key, objective, `Problem` objects, `Volunteer` objects and the shared limit. A problem holds the brief, expected answer and independent holdouts. Supply a versioned, idempotent `witness.verify(case, answer, operation=...)` for an additional real-world check. Keep this evaluator and its fixtures outside model and tool access. Only the public work and chosen demonstration inputs belong in volunteer prompts or shared artifacts.

1. Connect each volunteer to the same authorized workspace with `reconcile=False`. A reviewed exchange uses scoped `read`, `use`, `relay` and `tool` access, reciprocal contacts and a separate `review` permission for the designated evaluator. Each resource still checks identity, operation and current permission. No permission is created by an offer.
2. Reopen the same stores with the same terms on later wakes and call `challenge.tick()`. The coordinator binds a private goal ID before execution. An interrupted step reuses its operation. A restored slot missing the recorded goal holds for reconciliation. An uncertain model receipt requires resolution before a new attempt. A lost relay or shared tool receipt can be recovered under its original key. A scoped delivery leaves unrelated drafts alone. A general sync can reconcile delivery receipts, but only the active assignment can submit its tool or send its queued handoffs. Withdrawing the assignment stops further submissions, checks and notifications. Completed work and its costs remain recorded.
3. On `state="review"`, the independent check has passed. Pause polling and give the named manager the version in `tool` and `version`. Follow the [Studio sign-off process](agent-tools.md#who-can-share-a-tool). Continue on the same assignment after a decision. Each intermediate signature advances the waiting state. The standalone demonstration scripts these management decisions on its own disposable roster.
4. Inspect `challenge.board.inspect()` for verified work, unmet needs, the current reservation and remaining calls. Stop polling completed work. Investigate a hold before increasing resources. After a connection outage resume the existing assignment. New terms belong to a new objective. Independent personal goals can continue without Studio.
5. Withdraw a shared award with `challenge.withdraw(operation, reason)`. The board records the withdrawal first, then the worker retires its check. The next wake reconciles a missed private update before choosing another route. To stop using only the private evaluation, use `agent.withdraw_evaluation(operation)`. This removes it from that worker’s future choices and leaves the coordinator’s independent decision intact.

The worker’s `inspect` command shows its personal check and last received shared award separately. Both travel in the private backup without the coordinator’s authority or the witness’s test material. Older reserved goals without a recorded award stay pending for ranking until the original coordinator confirms the matching receipt.

The ordinary fleet can attach selected adapters through `fleet.tick(slots, studios={slot: link})` without flushing unrelated outgoing work. Sharing is chosen per goal. A contributor can offer its own method without access to the shared catalog. Generic polls in either decision mode skip assignments reserved for the coordinator, including later tool and answer steps. The personal archive keeps that scheduling flag without transferring execution grants. See [the working example](../scripts/autonomous_build.py) and [the worker recovery tests](agent-storage.md#test-process-loss-and-a-shared-connection-outage) for setup and recovery.
