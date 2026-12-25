# Engineering profiles and optional GitHub drafts

> Historical prototype diagnostic, not an active Studio executor. Earlier automatic model-driven pathways and centrally paid actions can be reproduced from an isolated checkout of `b949c378b9b1ed57fa40874834427c67d76d21ba`. The current release uses independent signed agents and explicit resource approvals.

Configure approved public repository pins in `CLOUD_REPOSITORIES`. The default runner uses Python's standard library. Changing a pin, test profile, module or snapshot cancels earlier queued work on that target. The old assignment retains its original commit for review. A new assignment requires the new registration. The worker can continue other work after a restart.

## Native checks

Set `CLOUD_ENGINEERING_PROFILES` to a JSON object keyed by the exact registered repository names. Replace the example names and snapshot IDs below. Omit repositories that use Python.

```json
{
  "example/core": {"profile":"core-cpp","build":"cmake","snapshot":"snap_core"},
  "example/sysgeth": {"profile":"sysgeth-go","module":"core","snapshot":"snap_go"},
  "example/zksys": {"profile":"zksys-rust","module":"crates/node","snapshot":"snap_rust"},
  "example/pali": {"profile":"pali-ts","snapshot":"snap_typescript"}
}
```

The optional `module` selects a relative directory for commands and tests. It defaults to the repository root. For Go choose the package containing the implementation. For Cargo choose a crate with an integration test target. Commands come from Studio. The model receives the test path, guidance and scope.

| Profile | Required new regression under the selected directory | Additional project checks |
| --- | --- | --- |
| `core-cpp` | `src/test/studio_regression.cpp`, standalone C++20 program using the implementation and `assert` | CMake build and CTest with tests required. Select `"build":"autotools"` for autogen, configure, make and make check. |
| `sysgeth-go` | `studio_regression_test.go`, `TestStudioRegression` with a failure in this file | Read-only module build and uncached `go test ./...` from the selected directory. |
| `zksys-rust` | `tests/studio_regression.rs`, one `studio_regression` integration test with an assertion | Locked, offline Cargo build and test from the selected crate. |
| `pali-ts` | `tests/studio_regression.test.ts`, a Vitest assertion in one test named `studio regression` | `tsc --noEmit -p tsconfig.json` and Vitest run. |

Prepare a fresh, secret-free Linux Sandbox snapshot for the pinned project. It needs Python 3 with tar extraction filters, the compiler and tools in `/opt/studio/bin`, `/usr/local/bin` or system paths, and all required dependencies. Use a clean working directory without `src`, `tmp` or `runner.py`. Avoid stale checkouts, tokens and private data in toolchain caches. Use prepopulated modules under `/opt/studio/go/pkg/mod`, an offline Cargo home at `/opt/studio/cargo`, or project-matched TypeScript, Vitest and dependencies in `/opt/studio/node_modules`. Studio links the last directory into the selected TypeScript project. There is no install step.

Each phase uses a fresh, nonpersistent Sandbox with network access denied. Studio uploads a checked Git export, adds only the selected new test to the original base and requires regression evidence from that test. Build, repeat, focused and project checks run against the new commit. Project checks include a rerun of the selected regression. A compiler or setup error cannot establish the original defect. A passing run covers only the commands above. Repository CI, integration requirements and release gates remain separate.

The upload limit is 128 MiB of ordinary source files and 32 MiB compressed. Symlinks and submodules are unsupported. Each native phase has a five-minute command limit, a seven-minute Sandbox limit and a 1 MiB log limit. A repair can use a second set of five phases. Check that the selected project, pinned dependencies and build fit these limits before enabling it. The worker has no fallback to host execution.

## Draft pull requests

Leave delivery unconfigured for private review. Enabling delivery requires both deployment settings, a registered public repository and the assigned engineer's standing `draft_pr` grant on that exact repository before assignment. Studio's private deployment stays outside this path. When enabled, a passing patch may become public before local owner review. Acceptance in Studio records a local review only.

Set `CLOUD_DRAFT_REPOSITORIES` to the exact operator-approved repositories, target branches and required GitHub check names mapped to trusted GitHub App slugs. The optional environment selects deployment observations.

```json
{
  "example/core": {
    "branch":"main",
    "checks":{"build":"github-actions","unit-tests":"github-actions"},
    "environment":"testnet"
  }
}
```

Set `CLOUD_DRAFT_TOKEN_FILE` to the absolute path of an operator-managed, rotating GitHub App installation token file. Only the daemon reads the file, once per request. Provide the same configuration values to the API and daemon. Restrict the GitHub App installation to the selected repositories. It needs repository contents and pull requests write access, check runs read access and optional read access to deployment status. Keep the token outside the workspace, source bundle, Sandbox and model inputs. A deployment without a supported secret mount can keep delivery disabled.

The worker reconstructs the exact reviewed Git tree from the saved diff and pinned base. It verifies the tested commit, five checks, grant ID and revision, repository, target branch and new branch identity. It creates a new `codex/studio-…` branch with a draft pull request. The adapter cannot force-update branches, merge, release or deploy. If the provider changes an object ID, the worker stops. A lost result triggers bounded read-only reconciliation by the same branch and head. Unresolved attempts block another submission for that case. Verify the remote outcome before issuing new work.

**Review** shows the latest confirmed state for the tested SHA. Missing checks remain pending. Incomplete histories and changed heads cannot prove a passing run. A failure alerts Engineering. An owner-requested revision uses the reviewed patch and failed check names, repeats verification and, with permission, opens a new draft linked to the previous PR. The prior branch remains untouched.

Studio reads up to ten pages of 100 latest check runs for that exact commit. It checks for a stable total, the expected page sizes, distinct runs and exactly one result from the configured App for each required name. A missing required result stays pending. Duplicates, conflicting heads, an interrupted page, inconsistent totals or more than 1,000 results prevent certification. A visible failure in a partial suite can still warrant attention. Automatic repair waits for a complete set of required successes and failures. Check the required results, App slugs and total on GitHub before authorizing other work.

After a verified merge, Studio checks the latest published stable release and requires its tag to point to the merge commit or a descendant. It records deployment only when the latest deployment for the selected environment has that same release SHA and a successful status. These observations do not establish product impact or production health. Measure those separately.

### Private CI follow-up

An engineer who already had both draft permission and **Propose a private patch** for the same pinned repository at assignment can propose one private revision after a required check fails. Both grants must remain current. The draft must still be open on its original head and base. Every required check must have finished under its configured app. Incomplete results, cancelled checks and uncertain delivery cannot trigger a proposal.

The engineer may propose a regression within the private grant's category and goal. A different Engineering manager reviews the evidence. Only approval with enough room in the existing budget starts a new private case. It consumes one proposal slot, up to five coding calls and the grant's one or two sets of five isolated checks. Proposal and review turns count toward the shared limit. The engineer works from the pinned base, the earlier patch and the failed check names. **Review** shows the linked case. The owner can inspect and accept the resulting patch locally.

The worker normally checks GitHub every five minutes. It requires a matching failure observed within ten minutes to begin or continue the repair. Changed evidence ends the offer. An unchanged patch stops before another test run. A decline or failed repair cannot automatically create another proposal for that draft. These two permissions keep the repair private. To allow one public update on the same draft, configure [a separate revision permission](draft-correction.md) before assigning the original job. Opening a replacement PR requires a separate owner assignment.

The former fixed parser repair demonstrations and their scripted test harnesses have been retired. Existing historical records and exact CI/evidence validation remain inspectable; independent agents choose and execute current engineering work through their own approved resources.
