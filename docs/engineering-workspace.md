# Assign an issue to Engineering

In the full [Studio desk](http://127.0.0.1:8765/organization/?view=studio), open **Aster → Daily work → Assign issue**. Select the repository and describe the observed behavior and the expected result. You can also open an existing case and choose **Code this issue** to include the saved case plan. Paste the actual report if the plan only contains a link. Studio does not fetch GitHub issues from a URL.

The organization must be running with Codex. The owner chooses one of two outcomes.

* **Local patch** keeps the tested commit, patch and logs in Studio. This is the default. If GitHub is enabled for the repository, **Open pull request** can submit this exact commit later without another model call.
* **Push the branch and open a pull request** asks Studio to submit the tested change for review. The branch is new, the PR is open for review and merging remains a human decision. This can trigger normal GitHub checks on the repository.

The assignment sends the issue, selected tracked source, and limited diagnostics to the configured Codex provider. Use repositories approved for that purpose. Screening for common credentials is best effort. Never put secrets in issue text, tracked files, test plans, or build images. Each job uses up to five calls, including lookups and one possible repair. The organization allowance and voice reserve apply. No API-key fallback is used.

## Register a trusted checkout

Run from the updated Studio source. Set the database explicitly when using a separate service installation. This example uses the default macOS service path.

```sh
DB="$HOME/Library/Application Support/Syscoin Education Studio/.studio/studio.sqlite"
python3 -m studio.org_coding --db "$DB" register \
  --repo /absolute/path/to/checkout --name owner/repository
python3 -m studio.org_coding --db "$DB" list
```

This selects the current **committed HEAD**. Refresh the desk after registration. Rerun registration after updating the source branch or changing the runner. Registration itself never starts work. To revoke a checkout, use `python3 -m studio.org_coding --db "$DB" remove --name owner/repository`. Studio discards outdated assignments. A push already in flight can still reach GitHub.

Add `--allow-pr --target main` to registration for a repository that should accept pull requests. Substitute the actual target branch. The trusted checkout's fetch and push origin must both match that GitHub repository. The service user needs Git and GitHub CLI signed in with permission to push a new branch and open a PR. The local base must match the remote target at submission. No force push, automatic merge, deployment, messaging, or social publishing is part of this workflow.

To submit a tested local patch later, enable `--allow-pr` on the same checkout with the same target, base and test plan. Studio keeps the existing verification. Review the exact commit in Daily work and authorize its submission. Changing the checkout, base, target or test plan requires fresh verification.

## Decide who needs the change

Keep routine fixes with Engineering. For a post-quantum change, ask Engineering or DevOps to check whether operators need updated steps, examples or website guidance. Keep confidential fixes private until the upgrade and coordinated disclosure.

For a public design discussion, adoption story or release, you can opt in when authorizing a PR or choose **Send to Marketing** later. Studio checks the GitHub receipt against the tested commit and shares the link, commit, engineering summary and scope of local checks. The issue, private review, patch and logs stay with Engineering.

Marketing chooses the angle and channels and can recommend skipping an announcement. Aster reviews drafts privately. Drafting uses normal organization turns and waits while stopped. Retrying **Send to Marketing** reuses an existing brief. Only the owner can approve publication.

## Let Aster improve Studio

Register the Studio checkout on `main` with `--target main`. In **Daily work → Studio fixes**, check the registered Studio commit and choose local testing or PR submission. The permission applies to this checkout and commit only. Switching it off prevents future assignments. Cancel an existing job separately on its case.

Aster can propose a small change when the same kind of failure recurs or a reviewed weekly result misses its target. She writes a design and a testable criterion. Engineering receives the aggregate evidence and a request to reproduce the problem with synthetic data. Each assignment uses the regular organization allowance, up to five calls.

**Studio fixes** defaults to one new assignment per rolling 24 hours. To let Aster keep going, choose **Change settings**, allow continuous assignments and confirm the checkout and destination. Once Engineering has a tested patch or a confirmed PR, Aster can assign an independent issue on the registered base. Each open review keeps its original branch, tests and issue. More reports of that same problem stay grouped while its review is pending. You can review the patches in any order.

Enabling continuous assignments or finishing a patch gives Aster a chance to consider the next eligible issue at the next available work slot. Normal scheduling, call reserves and spending limits still apply. If she declines, she returns to her regular schedule.

An active build or uncertain submission still holds the queue. Clarify and retry a failed or cancelled job, or close it without a fix. After a checkout change, you can dismiss an outdated Studio review by its exact head. Dismissing leaves the PR on GitHub untouched and records no approval. Earlier acceptances stay attached to the reviewed commit.

Review the tests, diff and PR before accepting the tested head in Studio. Merging is a separate decision in GitHub. After merging, stop the organization and finish calls and queued work. From the clean registered checkout, verify the proposed reload with the real case number and full tested commit.

```sh
python3 -B -m scripts.promote_studio --case 1 --head "$TESTED_HEAD"
```

Add `--apply` to reload. The helper checks the owner acceptance, remote merge, matching Git tree and idle service before installing. If activation fails, the installer restores the previous service. The checkout can remain at the verified merge. Re-register the new version and review its permission before the next assignment. In Weekly review, compare a new result with the original measure to decide whether the change helped.

## What the engineer does

1. Studio exports the pinned commit into a separate Git repository. It ignores uncommitted edits. The engineer searches relevant source, requests more context when necessary, and returns literal edits plus new regression tests. Studio applies them to the isolated checkout and creates a single commit.
2. The worker runs those new tests on the original base. An expected failure must be observed. The same tests must pass with the fix. It also checks the build, focused tests and the configured suite. A failed test can send the engineer back for one repair against the original source. Inspect the tests and the logs to judge coverage.
3. The case shows the original issue, diff, evidence, usage and any requested local drafts. The proposed branch appears on GitHub only during PR submission. The artifacts directory contains the detached `checkout`, `change.patch`, `plan.json` and stage logs. Failed attempts may have partial evidence. Keep this directory private.
4. For a local issue, **Request changes** records feedback. Assign the revision to start another attempt. On the same case revision and registered checkout, Engineering receives the reviewed commit ID, patch, drafts and feedback. Each attempt starts from the original base and repeats the checks. Expand **Previous review** to see the last tested change while a revision is pending or needs clarification.
5. **Accept work** records review of that head and completes the private case. Open the PR first if desired. The lead receives the latest decision. A case linked to a public discussion still needs separate verification of the actual reply. Local acceptance never counts as a GitHub approval, merge or release.

Cancel queued or active work on the case. Stop interrupts the organization. For an unconfirmed GitHub handoff, check the named branch and use **Check and retry PR**. Studio reconciles the existing branch and PR before any new write. A conflicting ref, closed PR or changed base requires review. An expired or interrupted worker never silently repeats a paid request.

### Choose a test environment

**Default Python checks** use the macOS sandbox and standard-library unittest. They allow imports from the tracked tree, read-only source, a temporary scratch directory and no network or process launches. A missing sandbox stops execution. Reproduction requires an assertion failure and matching test identities on the candidate. The full stage uses unittest discovery. This mode is suitable for offline standard-library projects.

**Native builds** use an owner-provided plan with `--native /absolute/path/to/plan.json`. The local Docker engine must expose its Unix socket and have the image already installed. Use an immutable image ID, available with `docker image inspect --format '{{.Id}}' IMAGE`. The image must include its dependencies, /bin/sleep, /bin/tar and /usr/bin/sha256sum, and declare no volumes. The worker starts disposable non-root containers without networking or host mounts. Each revision has a fresh 2 GiB work area. Each Docker call has a 120-second limit and the whole native check has an eight-minute limit. Use targeted, repeatable builds that fit these limits.

For a small C++ project with an existing check and one new executable regression, replace the placeholder with the local toolchain ID and adapt these paths to the project.

```json
{
  "image": "sha256:REPLACE_WITH_64_HEX_DIGITS",
  "test_pattern": "tests/test_*.cpp",
  "guidance": "Create tests/test_answer.cpp against src/answer.cpp. On an incorrect result print answer mismatch and return 1.",
  "build": [
    ["g++","-std=c++17","src/answer.cpp","tests/test_answer.cpp","-o","regression"],
    ["g++","-std=c++17","src/answer.cpp","tests/existing.cpp","-o","existing"]
  ],
  "targeted": ["./regression"],
  "full": [["./regression"],["./existing"]],
  "expected_failure": 1,
  "failure_marker": "answer mismatch"
}
```

Only test guidance and the path pattern enter the model prompt. The owner selects the commands. The base build must succeed before the targeted check fails with both the specified exit and marker. The head must build and pass the targeted and full commands. “Full” covers the registered commands. CI and release status remain separate.

Both modes export the Git tree so version placeholders marked `export-subst` retain their checked-in bytes. Studio checks every file against its Git blob. It refuses symlinks, submodules, missing files and byte changes. Limits include 50,000 files, a 512 MiB Git archive, up to 16 new tests and a 200,000-byte review patch. The model receives ranked excerpts, so large issues can need narrower assignments.

## Manually verify a pre-existing change

The separate owner CLI below is useful when a human already prepared a commit. Its commands run with the owner's privileges.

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
