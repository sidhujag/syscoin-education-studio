# Revise a draft in the offline engineering rehearsal

> Historical prototype diagnostic, not an active Studio executor. Earlier automatic model-driven pathways and centrally paid actions can be reproduced from an isolated checkout of `b949c378b9b1ed57fa40874834427c67d76d21ba`. The current release uses independent signed agents and explicit resource approvals.

The [adaptive pilot](engineering-profiles.md#repair-from-research-observations) leaves its correction private by default. Use `--adaptive --revise` to include one reviewed update to the same simulated draft in the initial approval. Run from the repository root with a fresh output directory.

```sh
printf '%s\n' '[{"input":"0xdee1","expected":57057},{"input":"57057","expected":57057}]' |
  python3 -B scripts/engineering_pilot.py artifacts/revision --adaptive --revise
python3 -B -m unittest tests.test_engineering_revision tests.test_engineering_pilot tests.test_engineering_search
```

Call the same rehearsal from Python with research observations.

```python
from scripts.engineering_pilot import OBJECTIVE, run_adaptive

result = run_adaptive(
    "artifacts/revision",
    objective=OBJECTIVE,
    observations=[{"input":"0xdee1","expected":57057},{"input":"57057","expected":57057}],
    revise=True,
)
print(result["original_draft"], result["draft"], result["calls"])
```

## What the approval covers

The rehearsal starts with the same objective and private proposal allowance. Its simulated draft permission now allows the initial draft and one fast-forward. The local adapter binds that allowance to the job, engineer, team epoch, repository registration, base, branch and required check configuration before the first build. It rechecks the original failed draft, independent review, private test receipts and current authorizations. If the original draft already passes, the second action stays unused and `revision` is null.

The private repair and the first draft both start at the pinned sample. To preserve history, the adapter puts the repaired tree in a new commit whose only parent is the failed draft head. It compares the resulting patch against the verified private job and runs all five Python phases again. The disposable Git peer checks the target base and old branch tip in one ref transaction. It runs the compatibility test on the resulting commit. A fresh read checks both pages of results, the required GitHub App, the draft identity and both current refs. The original failure receipt remains in the report.

The worker stores a single claim and its expected commit in the temporary SQLite workspace before dispatch. The replay path only reads an existing claim. A lost acknowledgement or interrupted read permits a bounded readback after the worker reopens the workspace. If confirmation remains unavailable, the result is `unconfirmed` and the claim stays unresolved. Do not infer success from the private tests. A new CLI invocation starts a separate disposable rehearsal. It cannot reconnect to a discarded simulated peer.

## Inspect the evidence

For the two inputs above, `engineering.json` records the original failure on draft 25 and the corrected result on the same draft. Check these fields together.

- `original_draft` and `draft` carry the original and latest observations. A verified update requires matching draft numbers, different heads and a passing final CI result.
- `revision` includes the grant and claim IDs, request ID, branch, original and updated check runs, source and patch digests, new Git tree, five check receipts, compatibility log and exact update. `draft-revision.bundle` restores the final commit and its history. Compare its tree to the commit in `private-repair.bundle`.
- `adaptive.decision_counts` records seven parser trials including four failures, fifteen local check phases, three compatibility runs, one simulated draft creation and one local update. Two coding turns plus four scripted coordination turns use six calls. A caller can reserve nine for two builds and at most seven coordination turns. No model call is needed for the update.
- Human interventions count decisions after setup. The approval is explicit at setup. Model usage, the initial permissions, GitHub HTTP, review responses, clock and hosted Sandbox are simulated. Git history, SQLite transactions and local test executions are real. Provider cost remains unknown.

Only the disposable sample peer implements this ref update. The production GitHub client and its permissions are unchanged. No live account, public write, merge or deployment is involved.
