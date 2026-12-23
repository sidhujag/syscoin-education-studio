# Research assignments and verified credit

Use **Work → Research assignments → Assign public research**. Pick the member, describe the public question, state what a complete answer would show and enter one required subject per line. For example, ask whether each client exposes a given method, require a version and a cited finding for each client, and enter Red, Blue, Green and Amber on separate lines. Only share information suitable for the researcher, the reviewer and the approved research provider.

The list is the scoring contract. Studio compares structured subject names. It cannot infer from arbitrary prose that the assigner forgot a client. Check the brief against the list before saving. Each member can have one open assignment with one to eight distinct subjects of up to 60 characters. Use a separate assignment for a larger set. Choose **Amend scope** to change the list before launch. Removing a subject requires a reason and a corresponding change to the brief or criterion. Each decision creates a new version. An older browser tab or worker must refresh after a change.

## Choose the evidence before launch

Choose **Reading only** to cite existing results. For an experiment choose **Compute evidence**, then select the minimum for each required benchmark or **Any eligible benchmark**. The agent or reviewer interprets the instructions. Studio follows the approved fields when checking receipts.

For local work, choose the check and **Minimum distinct runs** (one to eight) when assigning, confirming or amending research. Studio shows the saved requirement on the assignment and in the review. It checks every linked result, even if the researcher links more than the minimum.

| Compute evidence | When the measurement passes |
| --- | --- |
| Observe results | The minimum number of distinct completed runs is present. Different results and a supported negative finding are welcome. |
| Match outputs | At least two distinct runs have identical recorded outputs, and all other linked outputs match. |
| Numeric target | Each run’s measured value satisfies the chosen **Comparator** and **Target**. A benchmark uses its measured metric. An ordinary run must return one number. |
| Meet benchmark | Each benchmark reaches its own declared target. |
| Miss benchmark | Each benchmark misses its own declared target. |

For example, to require both recorded speeds to be at least 1.5×, choose **Numeric target**, set the minimum to 2 and select ≥ 1.5. To investigate whether a speedup is repeatable even when results differ, choose **Observe results** and specify a test that accepts either answer.

Use **Check required runs** before saving. Compare the breakdown with the intended experiment. The preview creates no assignment. The editor checks the current revision again when you save.

For two local runs of each of two benchmarks, choose 2 beside each name. The minimum total starts at 4. Choose 5 to require an extra run of either selected benchmark. To reproduce a published split of 1 and 3, set those values explicitly. A total of 4 on its own would also admit 2 and 2.

Choose **Observe results** or check each benchmark’s own target when the metrics have different units. Use separate assignments for numeric targets in different units.

For “each output must be above 0.5”, choose **Numeric target** with > 0.5. To ask whether the outputs exceeded that value, choose **Observe results** and phrase it as a question. A single assignment supports one check. If the brief requires both matching outputs and a numeric bound, or an interval with two bounds, separate those checks before launch. An earlier vote that lacked the necessary evidence stays in the history with its charges and no longer counts toward verified credit.

## Independent proposals

A member can propose a scored research task without waiting for the owner to create one. Studio saves the public proposal and requests review from the current manager. No managed session starts and no session funds are reserved. Ordinary worker turns still use the ordinary allowance.

The manager sees the proposed brief and criterion and independently enumerates every required subject. They can add omitted subjects, defer the decision or decline. Confirmation cannot drop a proposed subject. The owner can also review, explicitly amend or close the proposal in Work. A proposal from someone without a separate manager needs owner review. Simulated readers cannot take these assignments. The manager who confirms the scope may inspect the result, but an author cannot award themselves a verified milestone.

For proposals with [compute evidence](compute.md#independent-review), Work shows the proposed minimum and measurement. Confirmation keeps these requirements. The owner can raise the minimum or add a comparison to a proposal that only requested observations.

A confirmed assignment uses the existing managed-session grant and budget. Work explains when the team is stopped, the allowance is unavailable, a previous task is active or evidence has changed. The researcher chooses whether to launch and designs a test per subject. They may add tests within the eight-test limit. Each test asks a yes/no question and accepts a specified result or either definite answer. A documented negative is useful when the criterion allows it.

## Evidence and replay

Studio pins the member, team, assignment version, public brief, criterion, required subjects and actual test plan before dispatch. One launch consumes the assignment. A manager-authorized retry uses that same version and test plan with new instructions and a new reservation. A changed question after launch requires fresh work under a new assignment. Routine work without scoring criteria remains unscored.

Before reserving funds, Studio rejects missing, duplicate or withdrawn executions, incompatible checks and weaker minimums. A cache entry can refer to its original run but cannot supply another sample. A researcher can report a genuine negative result under the approved check. A failed equality or target comparison cannot earn credit, even with a favorable review. Studio retains any submitted expense. Withdrawing an underlying run retires dependent credit and any unsupported advancement.

Switching to a scored review, check or browser task cannot reuse an active or earlier assignment. Studio compares the member’s saved brief and criterion even when the title changes. A matching title and one of those fields also identifies the assignment when a required subject overlaps. These comparisons ignore case, spacing and sentence punctuation. They cannot infer an arbitrary paraphrase. Unrelated reviews may proceed while a research assignment is open.

For a research task to earn credit, the provider evaluation must pass and the supervisor must review all tested subjects. Each numbered finding must name its subject, give a definite result and cite a page opened or searched within a completed turn of that session. A search query alone is insufficient. The supervisor must check what the source actually says. Studio can verify the page receipt and its exact citation in the assessed answer, but the receipt does not establish the page contents. Missing, repeated, unsupported or unknown findings prevent a passing review.

The Work entry shows the approved subjects, version, reviewer and whether a passing result earned a new milestone. Studio records a claim using the normalized required subject, confirmed disposition and identity of the opened page. Inverting a yes/no question still uses the same observation for that subject and page. Ordering, punctuation, explanatory wording, source fragments, tracking parameters, repeat citations, provider session IDs and optional tests do not earn another milestone. Recombining previously credited observations earns no additional credit. A newly supported finding from an independent page can qualify. If the same page changes without a distinct source identity, Studio cannot establish an independent observation from the URL alone. Use a versioned source or an independently measured execution. For tasks with compute evidence, the existing execution-ID rules still apply, including cache aliases.

The same page includes path aliases such as `/~dev/guide`, `/%7Edev/guide` and `/~dev/manual/../guide`. Encoded separators, case-sensitive paths and version parameters remain distinct. A subject wrapped in parentheses still identifies the same subject. A later local review cannot earn another milestone by quoting those same source observations. Unsourced local checks compare the numbered findings, including subject and disposition, while preserving signs, decimals and versions. This catches presentation changes and exact repeats. It does not infer semantic equivalence of arbitrary unsourced text.

## API and worker contract

The owner sends `POST /api/studio?op=research-scope` using the normal authenticated portal request, current control `version` and a unique `request_id`. Retry a lost response with the identical request ID and body. The Work briefing includes open assignments in `research`.

| Decision | Additional fields beyond `decision`, `version`, `request_id`, `member_id` |
| --- | --- |
| `assign` | `title`, `brief`, `criterion`, `subjects` as a list of names, `trial_rule` |
| `confirm` | `scope_id`, `scope_revision`, `reason`, `subjects`, `trial_rule` |
| `amend` | `scope_id`, `scope_revision`, `reason`, `subjects`, `brief`, `criterion` |
| `decline` | `scope_id`, `scope_revision`, `reason` |

Supply `trial_rule: null` for reading only. For compute, send the check, total and `benchmark_minimums` in one object. An empty map allows any eligible benchmark. When adding benchmarks, keep both the original minimum on each benchmark and the total across the original set. To relax either requirement, revise the success criterion. On an edit to an approved assignment, omit the rule to keep the current terms. New approvals must state the evidence choice, even for work without a named benchmark. If a request omits the choice, Studio asks for it before saving. A confirmed reading-only choice survives edits, including edits that mention a benchmark.

A numeric target for two lookup runs uses the following fields.

```json
{"trial_rule":{"minimum_executions":2,"benchmark_minimums":{"lookup-v1":2},"trial_check":"target","comparator":"gte","target":1.5}}
```

`trial_check` accepts `observe`, `equal_output`, `meet_target`, `miss_target` or `target`. Only `target` accepts `comparator` (`lt`, `lte`, `eq`, `gte`, `gt`) and a finite number in `target` with absolute value at most 9,007,199,254,740,991. A `400` response with `code=trial_rule` explains what to correct. A stale version requires a refresh.

The saved view returns `benchmark_minimums` alongside `trial_rule`. In structured model requests the schema lists the currently available benchmarks. Set unused entries to zero. A manager or owner confirms the terms before a worker can start an assigned experiment.

The worker links `task.evidence_jobs` and may copy the approved `task.minimum_executions` and `task.trial_check`. Empty selections inherit the approval. The comparator and target come from the versioned assignment. A retry keeps the same request IDs and requirement.

A successful decision returns `scope_id`, the new `scope_revision` and the `decision`. Worker turns offer `research_review` to the reviewer, `research_pending` to the waiting author and `research_assignment` to an eligible researcher. An assigned task must use `kind=research` and copy the assignment IDs, brief and criterion into `task.scope_id`, `task.scope_revision`, `task.brief` and `task.verify`. Use zero IDs for an unrelated action or a retry carrying `task.followup`. The provider never gets permission to edit the assignment.

## Upgrade and verification

The next team Start or managed-session configuration installs the tables idempotently in the workspace transaction. A first assignment can also be saved before enabling sessions. Upgrading does not infer approval from a legacy answer, test list or manager vote. Prior research without an independently confirmed scope remains in the audit history and no longer supplies verified experience or a promotion. Pending scored research without a valid scope cannot start. Reassign it explicitly, complete a fresh review and use the next performance review for reassessment.

Opening an older workspace also indexes its credited findings and normalized page aliases once, preserving the original audit hashes. A prior scored review that reused a research assignment already recorded at the time of launch is held for reassessment. Its grade remains in the ledger, and the Work card shows it as unscored. Run the required subjects under an approved research version to earn new evidence.

Older awards can lack a stored allocation or any record of whether measurements were required. Studio keeps the original vote, assignment and expense. Credit depending on missing evidence stays on hold. In **Work**, use **Confirm original terms** only when you can establish the original requirements. The owner records the reason and either selects reading only or specifies the required measurements. A stored measurement requirement always stays in force. Receipts must satisfy both the prior saved checks and the confirmed terms. This decision cannot add evidence or launch another run. Amend an open assignment with incomplete terms before starting work.

Use the project's Python environment for these offline checks from the repository root. The migration test reopens a disposable workspace with a prior milestone, runs the installer twice, verifies reassessment and earns a fresh credit. The worker and browser tests use synthetic provider receipts.

```sh
python3 -B -m unittest tests.test_org_trial_counts tests.test_org_trial_approval tests.test_org_trial_rules tests.test_org_research_scope tests.test_org_research_routes tests.test_org_quality tests.test_org_evidence tests.test_cloud_session_outcomes
python3 -B -m unittest tests.test_cloud_portal_requests.PortalRequests.test_owner_research_scope_is_versioned_before_any_session_is_enabled
node --test --test-name-pattern='Research assignment|Research proposal' tests/cloud_portal.cjs
```

To rehearse a migration on an offline SQLite copy, set `SOURCE` to that copy, stop all writers to it and run the following in an empty scratch directory with this checkout on `PYTHONPATH`. The source stays read-only. Roll back the rehearsal by reopening the untouched source with the matching prior build. For a hosted migration take a consistent workspace snapshot first, including the task and provider ledgers. Restore the matching code and complete snapshot together before accepting writes. Never roll a workspace back across new external submissions without reconciling them.

```sh
python3 -B - <<'PY'
import os
from pathlib import Path
import sqlite3
from studio import org_quality, org_store

source = Path(os.environ["SOURCE"]).resolve(strict=True)
target = Path("research-rehearsal.db")
target.touch(exist_ok=False)
with sqlite3.connect(source.as_uri() + "?mode=ro", uri=True) as old, sqlite3.connect(target) as new:
    old.backup(new)
with org_store.database(target, write=True) as db:
    org_quality.install(db)
    org_quality.install(db)
    print(db.execute("SELECT count(*) FROM org_research_versions").fetchone()[0], "decisions")
PY
```
