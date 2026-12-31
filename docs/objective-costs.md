# Cost per independently verified outcome

Open **Team → History → Experiments & results → Cost by objective**. Each objective shows known costs, unconfirmed prices, held amounts, attempts, failed work, measured usage and the verified result count. The average divides all unique charges on that objective by current independently verified outcomes, including valid negative findings. The average stays unknown until every charge is priced, no attempt is pending and at least one outcome is verified. Withdrawal removes the outcome and preserves the cost.

The owner's desk also shows per-category and per-member totals. A charge can cover both an operation and an experiment, so use the objective total for their combined cost. Agents retain control over their own inference and execution.

## Match a report to an invoice

Use aggregate, non-personal references. In **Add observation** or **Record final cost**, keep the report reference specific to the measurement. Expand **Shared invoice or allocation** for an invoice covering several reports.

| Situation | What to enter |
| --- | --- |
| One $1.25 bill covers two metrics | Enter $1.25 and the same invoice reference for both reports. Leave both shares blank. **Experiment findings** shows one $1.25 expense. |
| Two experiments share a bill | Enter $1.25 on both. Enter a $0.45 share on one report and $0.80 on the other. Each experiment uses its share. Any unassigned remainder stays visible and unattributed. |
| The expense already has a Studio receipt | Copy the full reference from **Recent confirmed charges**, such as `usage:voice:12`, and enter that confirmed amount. This requires a settled charge on the same objective. The original usage retains the cost. |
| A separate invoice covers each report | Use distinct invoice references. Without a separate reference Studio groups matching report references within one cohort, across metrics. |
| The price is missing | Leave it blank. Use zero only for confirmed free work. |

Invoice references are normalized for case, Unicode and spacing within the workspace. Matching explicit references can cross cohorts. An invoice cannot mix split and unsplit entries, exceed the billed total or change the confirmed amount. Sharing across different objectives requires explicit allocations. An unsplit bill for several leads is ambiguous per member. The total remains known and individual shares remain unconfirmed.

## Reconcile a delayed receipt

A fresh owner sign-in is required for each write. After an interrupted acknowledgment use **Retry same request**. Studio matches the original request ID and body. No expense entry runs work, transmits a message or grants spending authority.

- **Record a missing price** accepts a final USD amount for one recorded, terminal, unpriced usage such as a voice call. It lists up to 50 recent uses. If the list is full, an exact older reference also works. Enter the price once for the whole voice call, including associated response usage.
- **Record a late experiment invoice** takes the experiment ID and the original owner report reference. It updates the cost of every report on the bill. The experiment record keeps the cost shown at review. A late invoice cannot change a control, award a result, waive an evidence requirement or approve an action over budget.
- An experiment can link a current authorized operation only after its receipt is confirmed. Pending or unknown operations are not priced evidence. A final operation receipt is immutable; a repeated report does not create a second charge. A fixed invoice allocation remains fixed, with any unallocated balance separately visible.
- For a community experiment with a declared budget, continue to use **Record final cost** on the experiment itself. That operation resets the review against the updated evidence.
- Standing permissions use their original authorized operation receipts. Pending or unknown final charges remain unconfirmed. Holds appear separately. Never use a quote, token count or elapsed time to infer a dollar price.

## Reuse the ledger in a personal store

`studio.client_expenses` uses the Python standard library with personal SQLite; `studio.org_expenses` provides the native shared PostgreSQL ledger. The caller authenticates receipts and owns the write transaction. One USD equals 1,000,000 integer micros. An objective ID hashes the NFC-normalized, whitespace-folded standing goal. Starting again with the same goal retains the objective. A different goal starts a different total. Studio binds native uses at authorization, including links from each parent to its helper and continuation. An authorized shared operation, voice call and experiment retain their own exact source IDs. Independent agents retain their own usage ledgers; an unsent reservation adds no usage.

This local example exercises a charged failure, a distinct retry, an independent verification and an out-of-order price. It sends no requests.

```sh
python -B - <<'PY'
import sqlite3
from studio import client_expenses as costs

db = sqlite3.connect(":memory:")
goal = costs.objective_id("Check the project sample")
with db:
    costs.record(db, 1, objective=goal, kind="ordinary", usage_ref="personal:1", state="failed")
    costs.record(db, 2, objective=goal, kind="ordinary", usage_ref="personal:2", cost_micros=500)
    costs.outcome(db, 3, objective=goal, evidence_ref="fixture:verification-1")
    assert costs.summary(db, goal)["per_outcome_micros"] is None
    costs.settle(db, 4, "personal:1", 250)
    assert not costs.settle(db, 5, "personal:1", 250)
    assert costs.summary(db, goal)["per_outcome_micros"] == 750
    print(costs.summary(db, goal))
db.close()
PY
```

Reuse a usage reference only for the same execution. Distinct executions covered by one receipt may share a `charge_ref` within one objective. A trusted independent verifier alone should call `outcome`. Pass `withdrawn=True` to retire that evidence permanently. Use `summary(db, objective)` for a personal store, and `totals(db, now)` for combined hosted projections. Never import an already-accounted operation as another personal charge on the same ledger.

When RPC and Operations share a $1.25 portable receipt, Studio counts $1.25 once on the objective. Each category covered by the receipt shows it once. The desk marks the shared amount as unallocated and each member’s share as unknown, regardless of import order. Separate charges still appear in each member’s reported subtotal. A missing share keeps the member’s cost per outcome unknown. Avoid comparing members on these partial subtotals.

Portable receipts carry a total only. Import separate receipts when the provider bills members separately. Multiple attempts by one member on a single receipt count the price once. A confirmed zero total means every attempt on that receipt was free. These accounting views leave spending permissions and limits unchanged.

## Current shared ledger

A new Studio workspace installs the native PostgreSQL expense tables with the
shared schema. Records without a verified objective are **Unattributed**;
contradictory or missing amounts remain unknown. Never infer a charge or
assign an earlier request to a newer goal.

For a recovery rehearsal, use a disposable native PostgreSQL workspace.
Keep the latest compatible data and original provider receipt identities
for code rollback; never restore an outdated database over newer work.
There is no shared SQLite migration.

## Regression checks

With repository dependencies installed and `STUDIO_TEST_PG_URL` set to an isolated loopback PostgreSQL database, run the Python tests and then the offline browser checks with an installed Chromium executable and `playwright-core`.

```sh
python -B -m unittest tests.test_org_expenses tests.test_portable_expenses tests.test_org_outcome_costs tests.test_cloud_learning
CHROME_PATH=/path/to/chromium node --test --test-name-pattern='Objective costs|Learning · cost per|Learning · one cohort|community final cost' tests/cloud_portal.cjs
```

The scripted parent, helper and final parent calls total 258 input and 71 output tokens. Their three prices remain unknown until explicitly supplied. The two-metric regression reports 1,250,000 micros. The external diagnostic that asserts the historical doubled amount intentionally fails against the corrected total.
