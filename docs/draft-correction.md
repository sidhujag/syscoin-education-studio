# One reviewed update on a failed draft

> **Historical prototype.** This was an earlier centrally executed engineering workflow. Reproduce its diagnostics on the immutable earlier source at `b949c378b9b1ed57fa40874834427c67d76d21ba`, not the current coordination-only release. Current independent agents keep their repositories, build tools, model and publication approval with their own operator. Studio preserves prior receipts and supports [shared work and signed coordination](coordination-core.md). Do not configure this retired central workflow.

By default a failed CI follow-up stays private. To let the hosted worker fast-forward a Studio draft once, both the deployment operator and the owner must opt in **before the original assignment**. The updated commit can become public before the owner's local code review.

## Operator setup

1. Configure [pinned source, isolated testing and initial draft delivery](engineering-profiles.md). Keep a dedicated GitHub App installation scoped to the approved repository. Supply its rotating installation token through the existing operator-managed file. The worker trusts that mount for the writing identity.
2. Reserve the generated `codex/studio-…` branches for this writer. Prevent force pushes, deletion and other writers. GitHub's non-force ref update enforces fast-forward ancestry. Its REST operation cannot atomically compare the old SHA, base, CI and PR state together. Concurrent rewinds or PR changes between the final read and write remain possible. Leave this feature off where the operator cannot protect those branches.
3. Set `CLOUD_DRAFT_REVISIONS` on both the API and the worker. Substitute the exact repository, numeric repository ID, full approved base SHA and the original PR's GitHub App bot login. Keep the required check names and trusted App slugs in `CLOUD_DRAFT_REPOSITORIES`.

```json
{
  "example/core": {
    "repository_id": 12345,
    "base": "0123456789abcdef0123456789abcdef01234567",
    "author": "example-engineering[bot]"
  }
}
```

An omitted or invalid entry leaves ordinary draft delivery and private proposals available under their existing rules. Studio's own deployment is excluded.

## Owner approval and verification

Under Learning, cover the assigned engineer with three separate current permissions. Choose **Open a draft pull request**, **Propose a private patch** and **Publish a reviewed draft correction**. The third permission has its own rate, expiry, evidence, correction plan and claim. Its target includes the repository registration, operator mandate and policy digest. Each eligible failed draft can get one update. Granting or replacing a permission later cannot authorize an existing job.

The original draft must show a complete, current failure under the configured checks. The original engineer proposes the repair and a different manager reviews it. Publication requires the same assigned engineer. Studio rebuilds the old commit and the new tree from the pinned base. The repaired commit names that exact failed head as its sole parent before all five local phases run. The original and correction have separate cases and tested-head receipts.

Before uploading objects and again before changing the ref, Studio reads the same open draft, base and branch. It verifies both repository IDs, the author, the failed SHA, required check names, App slugs, run IDs and failures. It sends one ref update with `force=false`. Check **Review** on the correction case for fresh CI on the new SHA. The first case keeps the historical failure. Incomplete pages, mismatched heads and recycled check IDs cannot prove success.

An interrupted or uncertain write enters bounded read-only reconciliation on the same PR. Check the remote draft before taking any manual action. A second failed CI run requires manual review. The permission cannot create another draft, merge or deploy. The correction watcher verifies the open draft only. It does not certify later releases or deployments.

Pause or revoke the correction permission to stop new writes. Removing the operator entry also disables the target. A request already sent can still complete. Keep the workspace ledger across restarts and verify any unresolved delivery before changing workers. Run `python -m unittest tests.test_cloud_revision` for the offline exercise with temporary Git repositories and simulated HTTP, Sandbox and model transports.
