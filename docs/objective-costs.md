# Cost per independently verified outcome

Open **Team → Work → Experiments & results → Cost by objective**. Each objective shows known costs, unconfirmed prices, held amounts, attempts, failed work, measured usage and the verified result count. The average divides all unique charges on that objective by current independently verified outcomes, including valid negative findings. The average stays unknown until every charge is priced, no attempt is pending and at least one outcome is verified. Withdrawal removes the outcome and preserves the cost.

Aster sees up to eight objective summaries, with the current one first, during routine oversight or when the owner asks privately about costs or outcomes. Shared meetings, group questions and other members do not receive this projection. The summaries omit member breakdowns, receipt IDs, prompts and invoice references. The owner's desk also shows per-category and per-member totals. A charge can describe a session and a study, so use the objective total for a combined cost.

When you ask Aster privately about prices, Studio rechecks earlier usage in the requested categories before sending the request and before saving the answer. If a receipt changes, the question stays open for a fresh answer. A request already sent still counts toward usage. The cost of generating the answer and routine oversight do not trigger this check.

## Match a report to an invoice

Use aggregate, non-personal references. In **Add observation** or **Record final cost**, keep the report reference specific to the measurement. Expand **Shared invoice or allocation** for an invoice covering several reports.

| Situation | What to enter |
| --- | --- |
| One $1.25 bill covers two metrics | Enter $1.25 and the same invoice reference for both reports. Leave both shares blank. The study category shows one $1.25 expense. |
| The two studies should carry separate shares | Enter $1.25 on both. Enter a $0.45 share on one report and $0.80 on the other. Each study uses its share. Any unassigned remainder stays visible and unattributed. |
| The expense already has a Studio receipt | Copy the full reference from **Recent confirmed charges**, such as `usage:turn:12`, and enter that confirmed amount. This requires a settled charge on the same objective. The original usage retains the cost. |
| A separate invoice covers each report | Use distinct invoice references. Without a separate reference Studio groups matching report references within one cohort, across metrics. |
| The price is missing | Leave it blank. Use zero only for confirmed free work. |

Invoice references are normalized for case, Unicode and spacing within the workspace. Matching explicit references can cross cohorts. An invoice cannot mix split and unsplit entries, exceed the billed total or change the confirmed amount. Sharing across different objectives requires explicit allocations. An unsplit bill for several leads is ambiguous per member. The total remains known and individual shares remain unconfirmed.

## Reconcile a delayed receipt

A fresh owner sign-in is required for each write. After an interrupted acknowledgment use **Retry same request**. Studio matches the original request ID and body. No expense entry runs work, transmits a message or grants spending authority.

- **Record a missing price** accepts a final USD amount for one dispatched, terminal, unpriced call, tool, voice session, compute execution or lease. It lists up to 50 recent uses. If the list is full, an exact older reference also works. Enter the price once for the whole voice call, including associated response usage.
- **Record a late study invoice** uses the study ID and original owner report reference. It updates accounting for every report on that bill and retains the original cost at review on the immutable study record. It cannot change a control, award a result, clear a study's evidence requirement or approve an over-budget action.
- A study linked to a managed session or an operation uses the latest receipt for that charge. If a session ends at $0.07 and a later report shows $0.12, Studio counts $0.12 once on the objective. The final cost stays unconfirmed while the two reports disagree. A budgeted study cannot rely on the earlier figure for adoption. Prior votes and observations remain in its history. A study with no budget keeps its verified finding while the cost per result stays unconfirmed. A fixed allocation stays fixed and any additional balance appears separately.
- For a community study with a declared budget, continue to use **Record final cost** on the study itself. That operation resets the review against the updated evidence.
- Managed sessions and standing permissions use their existing provider receipts. The highest cumulative amount remains counted once. A missing or lower final report keeps a session unconfirmed. Holds appear separately. Never use a quote, token count or elapsed time to infer a dollar price.

## Reuse the ledger in a personal store

`studio.org_expenses` uses the Python standard library with SQLite. The caller authenticates receipts and owns the write transaction. One USD equals 1,000,000 integer micros. An objective ID hashes the NFC-normalized, whitespace-folded standing goal. Starting again with the same goal retains the objective. A different goal starts a different total. Studio binds native uses at authorization, including links from each parent to its helper and continuation. The grant claim, actual compute execution, voice call and managed session retain their own source IDs. A cached alias or an unsent reservation adds no usage.

This local example exercises a charged failure, a distinct retry, an independent verification and an out-of-order price. It sends no requests.

```sh
python -B - <<'PY'
import sqlite3
from studio import org_expenses as costs

db = sqlite3.connect(":memory:")
goal = costs.objective_id("Check the zkSYS sample")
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

Reuse a usage reference only for the same execution. Distinct executions covered by one receipt may share a `charge_ref` within one objective. A trusted independent verifier alone should call `outcome`. Pass `withdrawn=True` to retire that evidence permanently. Use `summary(db, objective)` for a personal store, and `totals(db, now)` for combined hosted projections. Never import an already-accounted hosted operation as another personal charge on the same ledger.

When RPC and Operations share a $1.25 portable receipt, Studio counts $1.25 once on the objective. Each category covered by the receipt shows it once. The desk marks the shared amount as unallocated and each member’s share as unknown, regardless of import order. Separate charges still appear in each member’s reported subtotal. A missing share keeps the member’s cost per outcome unknown. Avoid comparing members on these partial subtotals.

Portable receipts carry a total only. Import separate receipts when the provider bills members separately. Multiple attempts by one member on a single receipt count the price once. A confirmed zero total means every attempt on that receipt was free. These accounting views leave spending permissions and limits unchanged.

## Migration and rollback

The migration adds `org_cost_usage`, `org_cost_receipts`, `org_cost_outcomes` and, for workspaces with studies, `org_study_expenses`. It leaves source IDs, signed observations and historical prices intact. Older rows lacking objective links appear as **Unattributed**. Contradictory historical amounts stay unknown. A read of an old workspace computes the invoice grouping without writing. Hosted workspaces install the tables inside their normal serialized write transactions. Local workspace initialization also fills in missing links after an older writer. Repeating the migration is safe.

For a workspace that predates objective tracking, **Record a missing price** lists the original IDs of completed or interrupted charged requests, connected voice calls, executed jobs, rental attempts and tool runs. A held reservation or a cache hit creates no bill. An authenticated late model response can fill in the price for the same charged turn if the token counts match the saved counts. An explicit zero means free. A missing price stays unknown. Never assign these historical charges to a newer goal. Only an existing routing record can identify an older helper call.

To rehearse on a local SQLite copy, set `SOURCE` to an existing disposable workspace, stop writers and run the following from the repository root. The source file remains untouched.

```sh
test -f "$SOURCE" || exit 1
export TARGET="$(mktemp -d)/upgraded.sqlite"
python -B - <<'PY'
import os, pathlib, sqlite3, time
from contextlib import closing
from studio import org_expenses, org_store
old = pathlib.Path(os.environ["SOURCE"]).resolve().as_uri() + "?mode=ro"
new = os.environ["TARGET"]
with closing(sqlite3.connect(old, uri=True)) as db, closing(sqlite3.connect(new)) as target:
    db.backup(target)
for _ in range(2):
    org_store.init(new)
    with org_store.database(new) as db:
        print(org_expenses.totals(db, int(time.time())))
PY
```

To roll back the rehearsal, run `export TARGET="$SOURCE"` and use the prior build with that untouched database. For a hosted rollback retain the additive tables and the latest committed workspace. An older build cannot show the new accounting. Reconcile outstanding provider effects before restoring an older snapshot to avoid repeating an external operation.

## Regression checks

With repository dependencies installed, run the Python tests and then the offline browser checks with an installed Chromium executable and `playwright-core`.

```sh
python -B -m unittest tests.test_org_expenses tests.test_portable_expenses tests.test_org_outcome_costs tests.test_cloud_learning
CHROME_PATH=/path/to/chromium node --test --test-name-pattern='Objective costs|Learning · cost per|Learning · one cohort|community final cost' tests/cloud_portal.cjs
```

The scripted parent, helper and final parent calls total 258 input and 71 output tokens. Their three prices remain unknown until explicitly supplied. The two-metric regression reports 1,250,000 micros. The external diagnostic that asserts the historical doubled amount intentionally fails against the corrected total.
