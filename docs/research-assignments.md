# Research assignments and verified credit

Use **Work → Research assignments → Assign public research**. Pick the member, describe the public question, state what a complete answer would show and enter one required subject per line. For example, ask whether each client exposes a given method, require a version and a cited finding for each client, and enter Red, Blue, Green and Amber on separate lines. Only share information suitable for the researcher, the reviewer and the approved research provider.

The list is the scoring contract. Studio compares structured subject names. It cannot infer from arbitrary prose that the assigner forgot a client. Check the brief against the list before saving. Each member can have one open assignment with one to eight distinct subjects of up to 60 characters. Use a separate assignment for a larger set. Choose **Amend scope** to change the list before launch. Removing a subject requires a reason and a corresponding change to the brief or criterion. Each decision creates a new version. An older browser tab or worker must refresh after a change.

## Independent proposals

A member can propose a scored research task without waiting for the owner to create one. Studio saves the public proposal and requests review from the current manager. No managed session starts and no session funds are reserved. Ordinary worker turns still use the ordinary allowance.

The manager sees the proposed brief and criterion and independently enumerates every required subject. They can add omitted subjects, defer the decision or decline. Confirmation cannot drop a proposed subject. The owner can also review, explicitly amend or close the proposal in Work. A proposal from someone without a separate manager needs owner review. Simulated readers cannot take these assignments. The manager who confirms the scope may inspect the result, but an author cannot award themselves a verified milestone.

For proposals with [compute evidence](compute.md#independent-review), Work shows the minimum execution count and the proposed measurement. Confirmation preserves both. The owner can add a requirement in the brief. To replace a check, amend the success criterion and make sure the brief agrees with it. To require replication, use wording such as “Require two distinct executions with equal outputs.” Check the saved assignment before launch. Studio recognizes specific measurement terms and cannot interpret every paraphrase.

A confirmed assignment uses the existing managed-session grant and budget. Work explains when the team is stopped, the allowance is unavailable, a previous task is active or evidence has changed. The researcher chooses whether to launch and designs a test per subject. They may add tests within the eight-test limit. Each test asks a yes/no question and accepts a specified result or either definite answer. A documented negative is useful when the criterion allows it.

## Evidence and replay

Studio pins the member, team, assignment version, public brief, criterion, required subjects and actual test plan before dispatch. One launch consumes the assignment. A manager-authorized retry uses that same version and test plan with new instructions and a new reservation. A changed question after launch requires fresh work under a new assignment. Routine work without scoring criteria remains unscored.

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

A successful decision returns `scope_id`, the new `scope_revision` and the `decision`. Worker turns offer `research_review` to the reviewer, `research_pending` to the waiting author and `research_assignment` to an eligible researcher. An assigned task must use `kind=research` and copy the assignment IDs, brief and criterion into `task.scope_id`, `task.scope_revision`, `task.brief` and `task.verify`. Use zero IDs for an unrelated action or a retry carrying `task.followup`. The provider never gets permission to edit the assignment.

## Upgrade and verification

The next team Start or managed-session configuration installs the tables idempotently in the workspace transaction. A first assignment can also be saved before enabling sessions. Upgrading does not infer approval from a legacy answer, test list or manager vote. Prior research without an independently confirmed scope remains in the audit history and no longer supplies verified experience or a promotion. Pending scored research without a valid scope cannot start. Reassign it explicitly, complete a fresh review and use the next performance review for reassessment.

Opening an older workspace also indexes its credited findings and normalized page aliases once, preserving the original audit hashes. A prior scored review that reused a research assignment already recorded at the time of launch is held for reassessment. Its grade remains in the ledger, and the Work card shows it as unscored. Run the required subjects under an approved research version to earn new evidence.

Use the project's Python environment for these offline checks from the repository root. The migration test reopens a disposable workspace with a prior milestone, runs the installer twice, verifies reassessment and earns a fresh credit. The worker and browser tests use synthetic provider receipts.

```sh
python3 -B -m unittest tests.test_org_research_scope tests.test_org_research_routes tests.test_org_quality tests.test_org_evidence tests.test_cloud_session_outcomes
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
