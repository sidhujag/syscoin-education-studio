# Engineering evidence for a Daily work case

Use this owner-only command from the full Studio directory. In **Organization → Daily work**, open a case and confirm the lead and acceptance criteria. The command saves a dated receipt on that case. Looking at the case never starts Git or runs a test.

The example below assumes a Python project whose quickstart exits with code 3 before a fix. Adapt the plan to the actual failure. Use a trusted checkout and trusted, offline commands. A disposable checkout isolates ordinary build output. Programs still run with your operating system permissions and can access the network or other files. Use a separate restricted environment for code you have not reviewed. Never put credentials in a plan or pass model output to the CLI.

## 1. Pin the change

Use an existing, approved local repository and full commit hashes. The fix must already be committed at the repository's local HEAD. The base must be an ancestor. Local edits and untracked files stay out of the exports. This workflow never fetches a remote, edits the original checkout, submits a PR or deploys code.

Save this example as `owner-plan.json` outside the repository.

```json
{
  "reproduce": ["python3", "examples/quickstart.py"],
  "expected_failure": 3,
  "build": ["python3", "-m", "compileall", "-q", "."],
  "focused": ["python3", "-m", "unittest", "tests.test_quickstart"],
  "full": ["python3", "-m", "unittest", "discover", "-s", "tests"]
}
```

Each entry is an argument array. Supported executables are `python3` using Studio's interpreter, `make`, `cmake` and `ctest` on the system default path. Each invocation has a five-minute limit, a temporary home and a minimal environment. Supply a failure code from 1 through 125. Keep both the plan and the new private evidence directory outside the repository.

```sh
DB="/absolute/path/to/studio.sqlite"
CASE=17
REPO="/absolute/path/to/approved-checkout"
BASE="replace-with-the-full-base-commit"
HEAD_SHA="replace-with-the-full-local-head"
EVIDENCE="/absolute/path/to/private/case-17-first-check"

python3 -m studio.org_engineering --db "$DB" --case "$CASE" prepare \
  --repo "$REPO" --base "$BASE" --head "$HEAD_SHA" \
  --plan owner-plan.json --artifacts "$EVIDENCE"
```

The parent directory must exist. Preparation creates a new directory and writes `change.patch` and `plan.json`. Inspect **both files**, including the exit code, test scope and the code the build will execute. Compare their SHA-256 hashes with the returned `patch_sha256` and `plan_sha256`. Preparation alone gives no test result or review approval.

## 2. Approve the patch and run the checks

Use the receipt `id` and both digests from that specific preparation.

```sh
python3 -m studio.org_engineering --db "$DB" --case "$CASE" check \
  --repo "$REPO" --artifacts "$EVIDENCE" --receipt 41 \
  --patch-sha256 "$REVIEWED_PATCH_SHA256" --plan-sha256 "$REVIEWED_PLAN_SHA256"
```

The command exports the base and head separately with `git archive`. It checks each file against the pinned Git blob. It refuses symlinks, submodules, omitted files and transformed exports. Each archive is limited to 512 MiB and 50,000 files. The patch limit is 8 MiB. The plan limit is 32 KiB.

1. **Reproduction** passes when the base exits with the expected failure code. For a direct Python script, both pinned commits must contain the tracked script at the same relative path. A test added only on the new branch cannot serve as the base reproduction. Choose a quickstart available in both commits.
2. **Build** runs on the exact head. A failed build leaves later checks unknown.
3. **Repeat** runs the same quickstart on that head and requires exit zero.
4. **Focused** and **Full** run the specified local suites. Look at each log for skipped tests and actual coverage. Remote CI stays unknown until separately recorded.

For `python3 -m unittest`, Studio requires the standard report of one or more tests run. A missing test module, a missing method selector reported by the loader, or an empty suite makes that step fail even when the exit code matches. The command preserves the original log and its digest. A real assertion failure on the base can still reproduce the issue.

An exit code alone cannot identify the cause of a failure. Inspect `reproduction.log` before relying on a result. A missing dependency inside a running test or a build tool error can return the same code as the bug. The script check applies only to direct Python files. Studio cannot verify the intent of inline Python, custom runners or build targets. Check the logs for skips and confirm the intended assertion ran.

The command returns 0 for a successful local plan, 1 for a completed plan with a failed, timed-out or missing step, and 2 for an invalid or interrupted operation. The temporary source trees are discarded. Keep the evidence directory private. Its logs can contain arbitrary program output. Only commit IDs, digests, outcomes, exit codes and case metadata enter the receipt.

## 3. Recheck before using a result

```sh
python3 -m studio.org_engineering --db "$DB" --case "$CASE" status
python3 -m studio.org_engineering --db "$DB" --case "$CASE" inspect --receipt 43
python3 -m studio.org_engineering --db "$DB" --case "$CASE" refresh \
  --repo "$REPO" --receipt 43
```

**Status** and **inspect** are database reads. The displayed head is the last observed local head. **Refresh** checks Git and the case again. Supply the latest receipt ID for each transition. A changed head invalidates the review, test claims and external facts. Prepare a fresh patch in a new directory. A new lead also needs a fresh preparation. If the same lead's case revision changed, review the new assignment before refreshing. An answered case is read-only.

**Refresh** and **record** recheck an included release against its local tag. A missing, unreadable or retargeted tag changes release inclusion to unknown. Historical receipts retain the original observation. Review fresh evidence and record a new observation before claiming inclusion again. Other facts keep their own timestamps in `observed_at`. The receipt's `at` records the local update time. A refresh makes no request to a CI service or release host.

If the terminal loses its reply, use **status** first. A checking receipt cannot be spent a second time. After a hard interruption, confirm the earlier process has stopped before preparing a new plan. **Inspect** preserves historical checks under `recorded_evidence`, including log digests. A historical receipt cannot authorize another transition.

## 4. Record external facts independently

Review the original provider evidence for the exact head. Keep the proof file locally and calculate its SHA-256. Write one small JSON observation per fact. Use Unix seconds for `at`. This example records the owner's observation of a complete CI run.

```json
{
  "head": "replace-with-the-exact-reviewed-head",
  "kind": "ci",
  "status": "passed",
  "at": 1797300037,
  "evidence_sha256": "replace-with-the-proof-file-sha256"
}
```

```sh
python3 -m studio.org_engineering --db "$DB" --case "$CASE" record \
  --repo "$REPO" --receipt 44 --fact observation.json --proof ci-report.json
```

| Kind | Accepted status | Additional fields |
| --- | --- | --- |
| `draft_pr` | `draft`, `open`, `closed` | None |
| `ci` | `pending`, `passed`, `failed` | None |
| `review` | `approved`, `changes_requested`, `dismissed` | None |
| `merge` | `merged`, `reverted` | `commit` |
| `release` | `included`, `withdrawn` | `commit` and, for inclusion, `tag` |
| `deployment` | `deployed`, `rolled_back` | `commit` |

For CI, the proof must be a JSON report containing the exact `head_sha`. A pass requires `status` set to `completed` and `conclusion` set to `success`. A failure requires `completed` and `failure`. Pending uses `queued` or `in_progress` with a null conclusion. The owner checks that the report covers the complete required suite. The proof limit is 16 MiB.

The CLI verifies the proof digest, pinned head and timestamp order. Each fact must be strictly newer than all observations of that kind for the same case, local repository and head, even after a fresh test plan. This prevents a delayed pass from replacing a newer CI failure.

Merged, included and deployed observations require exact local commit ancestry. A release tag must resolve locally to its claimed commit. Squash and cherry-pick equivalence cannot be established by this check. The owner verifies the provider, test coverage, actual release and deployment target independently. Studio does not authenticate the proof file or contact the host. A recorded merge never changes release or deployment status. No engineering receipt closes a support thread.
