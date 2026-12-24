# One developer objective, separate agents

The local exercise asks Aster to increase the number of people who successfully build and return to a zkSYS sample. It exercises the decision that matters when a method fails. The coordinator must find another volunteer, preserve what failed and stay inside the original allowance.

The rehearsal uses programmed offers, scoring and independent checks. The actions include real local builds and a tested Git revision. The participants, model responses in hosted worker turns, owner approvals, GitHub service and chain data are fixtures. The exercise cannot show how often a live model will independently identify a problem, how real developers respond or whether a live production deployment will work.

## Run and resume

Use a checkout with the [Python dependencies](../requirements.txt), Git, Node and the [offline media prerequisites](project-distribution.md#run-the-offline-renderer). The RPC rehearsal needs temporary loopback sockets. Set `NODE_PATH` and `CHROME_PATH` as in the media guide. Run these commands at the repository root.

```sh
work=$(mktemp -d)
python -B -m scripts.team_pilot "$work/team" --budget 96 --steps 2
python -B -m scripts.team_pilot "$work/team" --resume
python -B -m scripts.team_pilot "$work/limited" --budget 32
python -B -m unittest tests.test_agent_mission tests.test_team_pilot
```

Omit `--steps` to run continuously. The two-step stop preserves the first failed parser trial. A fresh coordinator can use the saved failure to select another offer. Each activity starts in a new interpreter. A subsequent `--resume` on a completed run returns the same report without launching any work.

## Rehearse one operator's 42 PostgreSQL slots

Use the same local tools and the [PostgreSQL dependencies](agent-postgres.md). Set `STUDIO_TEST_PG_URL` on the trusted host to an empty disposable loopback server with permission to create a schema. The test fixture creates a unique schema and drops it on exit. Use a new output directory for each run.

```sh
work=$(mktemp -d)
python -B -m scripts.team_postgres "$work/team"
python -B -m unittest -v tests.test_team_postgres
```

The host migrates all 42 synthetic members to encrypted personal slots under one temporary key. Only the participants needed for this mission get relay permission. The coordinator's mission board lives in its slot. Studio keeps the shared roster, permissions and handoffs in `team.sqlite`. Results and checks remain in `jobs/`. This mode creates no `people/` files. Each activity receives its own job, selected inputs and budget through the ordinary pilot. It receives no database connection, storage key or host credential settings.

The host opens and closes a separate worker pool for each phase. It stops after the failed decimal parser trial, finishes the mission from that saved rejection, then resumes again. Check for 42 matching identities, seven jobs, 42 relay receipts and zero new jobs on the final resume. The last resume also checks the encrypted snapshot revisions and the report. The test keeps the host process and PostgreSQL server running throughout. It exercises worker pool replacement on synthetic data. The host discards its key when the run ends, so only the shared fixture, report and job evidence remain for inspection.

## Inspect the evidence

- `report.json` shows the goal, selected offers, who checked them, explicit declines, all measured attempts, and the next action. `verified` means all rehearsal checks ran successfully. Check `active_advice` and `decision` separately before drawing conclusions about a guide.
- `people/` contains the participants' separate personal stores. In this disposable test they use files. [The PostgreSQL adapter](agent-postgres.md) supports the same personal transactions for replaceable workers. The mission board belongs to the coordinator's store. It is excluded from a personal export.
- `team.sqlite` contains the synthetic 42-member workspace and selected handoffs through the [Studio relay](agent-relay.md). Only needed members get a relay association in this exercise. The coordinator sends work, the volunteer accepts and returns an evidence reference, then a different reviewer returns a measurement. Reviewers are separate records with programmed evaluation logic on the same test machine.
- `jobs/OPERATION/assignment.json` pins the method, allowance and exact inputs. `result.json` supplies the measured result. Each committed receipt binds the canonical result digest. The worker keeps its own files in `evidence/`. The comparison saves its fresh cohort under the control run, using the path in `record.output`.
- The [control and replication](replication-pilot.md) retain the signed first attempts and a blinded parser comparison. The [draft revision](engineering-revision.md) retains both heads, CI receipts, the patch and restorable Git bundles. The [service rehearsal](operations.md) keeps per-operation receipts and a controller journal. The [media rehearsal](project-distribution.md) keeps the captioned WebM, captions, answer, correction and verification results.

## What changed

The control produced five successful builds and two later returns among six synthetic participants. Decimal-only parsing missed three of six inputs. A different volunteer compared alternatives and independently verified the selected interpretation on 16 more cases. The interpretation informed the engineering tests, bilingual lesson and revised guidance. A second method repaired the original draft after CI failed. Separately, the service recovered twice and rejected the first update because it returned wrong data. The verified retry reduced SQLite work on that fixture at the cost of an extra index.

The [follow-up trial](developer-pilot-adaptive.md) measures the guide. It does not attribute change to the draft, service maintenance or publication. Both trial groups produced six builds and five returns each. The follow-up used the earlier recommendation. A withdrawal then retired both recommendations. The correct next action is to get new evidence. The three cohorts use an accelerated observation clock. In no case does a guide view or a reply count as a successful build.

On the 96-call run, the combined bound was 54 calls per rolling day. This sums each activity's peak even when they might occur at different times. Engineering used six simulated calls, Marketing used one local model call, and the studies used up to 47 simulated calls per day. Their 135 calls across observation windows made 142 overall. With 32, the study's share was 22. Registration could not finish in the allowed day. The report stayed incomplete with a specific reason. Provider charges were zero. Local compute and labor were unpriced. The report counts adapter time once, including the original probe. Simulated consents and cost confirmations are recorded alongside the evidence. No human operated the exercise between steps.

## Use the coordinator in another trusted worker

`studio.agent_mission.Mission(agent, key)` records one objective. The operator calls `start` once with scope, dependencies, participants, permitted reviewers and a rolling call allowance. Reopening the same terms is safe. A worker uses `inspect` and passes its revision to `select` along with current `Offer` objects. Offers can decline, request specific prior results or name another method. Prior checked successes and failures of a member's method on the same need affect its rank. Ties favor the lower reservation. The board retains the reasons for declined and unaffordable offers.

Call `begin` before dispatch. Only its winning caller may start work. Resource owners must still authorize every action on the underlying adapter. A trusted reviewer integration validates actual evidence before calling `finish`. The in-process API trusts this integration to authenticate the reviewer and verify the measurement. Keep it inside the operator worker. The board enforces a different registered reviewer and exact replays. It cannot itself verify a remote claim. Use `withdraw` on unsupported evidence to retire dependent work while retaining its costs.

The pilot checks both relay approvals and the coordinator's acknowledgment of the exact acceptance before starting a worker or a review. A paused volunteer, an earlier final answer or an unconfirmed acceptance prevents a new dispatch. Resume the participant or reconcile that original handoff before continuing. A separate personal goal can still run offline.

If a worker stops after writing its result, resume reuses the recorded operation. Without a confirmed result, the reservation stays held. Check the original dispatch receipt before proceeding. Recover the exact missing result from durable storage or have the trusted integration reconcile the actual usage and record an inconclusive result. Never replay an uncertain external write to get a missing receipt. For a purely disposable exercise, a new folder starts a separate mission.

The report verifies the digest of every settled result, including rejected work. An overrun stays visible even when the remaining allowance has reached zero. A concurrent writer checks the board revision before publishing. If another controller advanced the board, the slower writer recomputes the report.
