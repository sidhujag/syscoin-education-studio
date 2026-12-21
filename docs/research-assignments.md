# Research assignments and verified credit

Use **Work → Research assignments → Assign public research**. Pick the member, describe the public question, state what a complete answer would show and enter one required subject per line. For example, ask whether each client exposes a given method, require a version and a cited finding for each client, and enter Red, Blue, Green and Amber on separate lines. Only share information suitable for the researcher, the reviewer and the approved research provider.

The list is the scoring contract. Studio compares structured subject names. It cannot infer from arbitrary prose that the assigner forgot a client. Check the brief against the list before saving. Each member can have one open assignment with one to eight distinct subjects of up to 60 characters. Use a separate assignment for a larger set. Choose **Amend scope** to change the list before launch. Removing a subject requires a reason and a corresponding change to the brief or criterion. Each decision creates a new version. An older browser tab or worker must refresh after a change.

## Choose the evidence before launch

For a literature review, leave **Compute evidence** on **Follow the brief**. Attribute published measurements to their source. “Summarize the two executions described by the authors” requires a citation. “Repeat those two executions in the Studio compute pool” requires two local receipts.

If a report names `lookup-v1` and `zksys-rpc-v1`, “Reproduce two runs per benchmark locally” requires two of each, even when the authors ran five of each. To reproduce a subset, name it in the local instruction, for example “Run only lookup-v1 twice locally.” Check the saved split before launching.

For local work, choose the check and **Minimum distinct runs** (one to eight) when assigning, confirming or amending research. Studio shows the saved requirement on the assignment and in the review. It checks every linked result, even if the researcher links more than the minimum.

| Compute evidence | When the measurement passes |
| --- | --- |
| Observe results | The minimum number of distinct completed runs is present. Different results and a supported negative finding are welcome. |
| Match outputs | At least two distinct runs have identical recorded outputs, and all other linked outputs match. |
| Numeric target | Each run’s measured value satisfies the chosen **Comparator** and **Target**. A benchmark uses its measured metric. An ordinary run must return one number. |
| Meet benchmark | Each benchmark reaches its own declared target. |
| Miss benchmark | Each benchmark misses its own declared target. |

For example, to require both recorded speeds to be at least 1.5×, choose **Numeric target**, set the minimum to 2 and select ≥ 1.5. To investigate whether a speedup is repeatable even when results differ, choose **Observe results** and specify a test that accepts either answer.

Name a required Studio benchmark in the approved assignment, for example `lookup-v1` (lookup speedup, x) or `zksys-rpc-v1` (offline zkSYS RPC cases matched, cases). For a particular program, copy its full receipt digest into the brief as `Code SHA-256: …`. You can specify `Metric: lookup speedup.` and `Unit: x.` using the exact public receipt labels. Every linked execution must apply to that objective, including on a retry.

A run instruction in the title also counts. “Run lookup-v1 twice. Run zksys-rpc-v1 twice.” requires at least four distinct executions, two of each. A third RPC run cannot substitute for a missing lookup run. You can name the benchmarks in the brief and put “Two runs per benchmark” in the title or criterion. “Four runs in total, two each” requires the same split. “Four runs in total” alone allows a different split, with at least one run for each named benchmark.

Check the per-benchmark counts on the saved assignment. “Run each benchmark twice” still requires two of each when followed by “Split the trials evenly.” Instructions to split costs or report each result leave those counts alone.

For an extra round, state the final minimum for each benchmark. “Five in total, two apiece” allows the fifth run on either benchmark. Choose a whole number for each minimum. To describe someone else’s published results, ask for a citation. Ask for local reproduction only when the assignment needs new runs.

If a paper reports two runs of `lookup-v1` and three of `zksys-rpc-v1`, “Reproduce those counts locally” requires that same split. Restating the matching total as “Reproduce those counts locally (five runs total)” keeps both minimums. A new instruction sets its own minimum. “Use four local runs total” allows two of each, and “Run only `lookup-v1` twice” requires just two lookup runs.

Choose **Observe results** or check each benchmark’s own target when the metrics have different units. Use separate assignments for numeric targets in different units.

For “each output must be above 0.5”, choose **Numeric target** with > 0.5. To ask whether the outputs exceeded that value, choose **Observe results** and phrase it as a question. A single assignment supports one check. If the brief requires both matching outputs and a numeric bound, or an interval with two bounds, separate those checks before launch. An earlier vote that lacked the necessary evidence stays in the history with its charges and no longer counts toward verified credit.

**Follow the brief** also supports existing assignments with clearly stated compute requirements. Studio recognizes explicit counts and common comparison terms in the title, brief and criterion. An unclear local replication request can require an owner choice. Check the saved requirement because Studio cannot interpret every paraphrase. To change an approved comparison or lower its minimum, amend the success criterion, explain why and update any conflicting instructions. To return to a literature review, choose **Follow the brief** when making that amendment.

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
| `assign` | `title`, `brief`, `criterion`, `subjects` as a list of names |
| `confirm` | `scope_id`, `scope_revision`, `reason`, `subjects` |
| `amend` | `scope_id`, `scope_revision`, `reason`, `subjects`, `brief`, `criterion` |
| `decline` | `scope_id`, `scope_revision`, `reason` |

When the assignment names specific benchmarks, the saved scope reports `benchmark_minimums` alongside `trial_rule`. Studio derives those counts from the approved instructions. Review the breakdown before approving. The saved assignment keeps those minimums with the trial rule. Change the success criterion when reducing a benchmark’s minimum. To divide a total evenly, specify the total and name each benchmark. If the counts conflict, edit the assignment before dispatch.

On `assign`, `confirm` or `amend`, the owner can add `trial_rule`. For example, the following object sets a numeric minimum on every run.

```json
{"trial_rule":{"minimum_executions":2,"trial_check":"target","comparator":"gte","target":1.5}}
```

`trial_check` accepts `observe`, `equal_output`, `meet_target`, `miss_target` or `target`. Only `target` takes `comparator` (`lt`, `lte`, `eq`, `gte`, `gt`) and a finite JSON number in `target` with absolute value at most 9,007,199,254,740,991. The other checks take only the check and minimum. An omitted field preserves an existing explicit choice. Send `trial_rule: null` on a changed-criterion amendment to derive the requirement from the new terms. A `400` response with `code=trial_rule` explains the measurement to correct. A stale version requires a refresh.

The worker links `task.evidence_jobs` and may copy the approved `task.minimum_executions` and `task.trial_check`. Empty selections inherit the approval. The comparator and target come from the versioned assignment. A retry keeps the same request IDs and requirement.

A successful decision returns `scope_id`, the new `scope_revision` and the `decision`. Worker turns offer `research_review` to the reviewer, `research_pending` to the waiting author and `research_assignment` to an eligible researcher. An assigned task must use `kind=research` and copy the assignment IDs, brief and criterion into `task.scope_id`, `task.scope_revision`, `task.brief` and `task.verify`. Use zero IDs for an unrelated action or a retry carrying `task.followup`. The provider never gets permission to edit the assignment.

## Upgrade and verification

The next team Start or managed-session configuration installs the tables idempotently in the workspace transaction. A first assignment can also be saved before enabling sessions. Upgrading does not infer approval from a legacy answer, test list or manager vote. Prior research without an independently confirmed scope remains in the audit history and no longer supplies verified experience or a promotion. Pending scored research without a valid scope cannot start. Reassign it explicitly, complete a fresh review and use the next performance review for reassessment.

Opening an older workspace also indexes its credited findings and normalized page aliases once, preserving the original audit hashes. A prior scored review that reused a research assignment already recorded at the time of launch is held for reassessment. Its grade remains in the ledger, and the Work card shows it as unscored. Run the required subjects under an approved research version to earn new evidence.

Before the first write, read-only views also recheck older compute claims against the original brief, criterion and linked executions. The upgrade records unsupported results without changing the old vote, trial plan or expense. Matching evidence can still support a prior award or a pending review. A queued task with a weaker selection cannot start. An ambiguous open assignment needs an owner amendment.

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
