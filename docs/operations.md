# Rehearsed testnet RPC rollouts

Studio leaves rollouts off unless an operator supplies an enabled manifest and the owner grants permission. The integration covers one version change on one testnet RPC node with a healthy read-only standby. It excludes mainnet, signing, consensus, wallets, host administration and general command execution. Ordinary server monitoring and compute enrollment give no rollout permission.

## Prepare the controller

1. Assign a primary and a standby in independent failure domains. Pin their identities, testnet genesis and the exact old and proposed binary digests. Verify the packages. Confirm that the previous binary can read the state left by the candidate and that the standby can handle the full load.
2. Rehearse on disposable nodes with representative traffic. Check the initial pair, drain all in-flight work, stage the candidate, verify it while isolated, restore traffic and verify again. Exercise rollback after failure both before and after traffic returns. Practice loss of contact during a change. An operator must be able to recover a drained node independently if Studio stops or loses permission.
3. Only after rehearsal, provision the fixed helper at `/opt/studio/bin/testnet-rpc-runner` on the worker image. Studio does not install it. Protect the helper, its parent directories and the node mapping from worker and job writes. Keep credentials and host details outside the manifest, model and workspace. The helper has no command arguments and an empty environment.
4. Implement the exact request and receipt protocol in [the runbook](../studio/org_rpc_runbook.py) and [the local bridge](../studio/cloud_rpc_runner.py). The helper must independently authenticate the operation, check the exact plan, timing, latest observation sequence, available spend and continued authority before mutations, and keep a durable journal. Reject stale or contradictory requests. One job ID binds one plan. Returning a saved receipt for a repeated step must never repeat a change or charge.

Only the primary may change. The peer must remain healthy and able to serve displaced traffic. The runbook compares genesis, version, independent failure domains, readiness, request volume, tip freshness and distance, peer count, errors and latency. Any command must follow a verified observation no more than 15 seconds old. The helper must enforce isolation, reject changes that can no longer complete safely, and report an explicit zero for free steps.

## Provision approved plans

Set `STUDIO_RPC_ROLLOUTS` in the trusted deployment configuration shared by the API and worker. Never accept this setting from a message, attachment or RPC response. Its value is one JSON object with `enabled` and `plans`. This illustrative example is disabled and contains synthetic digests.

```json
{
  "enabled": false,
  "plans": [
    {
      "job_id": "rehearsal-001",
      "target": "testnet-rpc-a",
      "peer": "testnet-rpc-b",
      "revision": 3,
      "genesis": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
      "previous": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "candidate": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
      "expires_at": 1800000300,
      "max_cost_micros": 100,
      "rollback_tested": true,
      "data_compatible": true
    }
  ]
}
```

Use at most 16 nonoverlapping pairs and a unique job ID for every new attempt. Each slot is an existing operator alias of the form `testnet-rpc-` followed by 1–24 lowercase letters or digits, or an enrolled `server-` ID with 16 lowercase hexadecimal characters. Never assign multiple aliases to one node. Both enrolled slots must stay registered. Each must have a healthy report less than 90 seconds old when the owner grants permission, when the member queues the change and before traffic drains. Increment the group revision if the physical mapping changes. Include the full cost of verification and recovery in the ceiling, in millionths of a US dollar. Times are Unix seconds.

A valid deployment with `enabled` set to true makes the configured targets available in Settings → Standing permissions. The owner selects one member or their current team, the exact rollout plan, spending and daily limits, expiry, evidence and recovery policy. The operator must enforce any extra evidence and remedy requirements at the controller. A replacement member receives no inherited access. With Studio enabled, any authorized member may choose an offered plan or decline. Member choices contain only an opaque reference. The grant binds both registrations and every field in the operator plan, including job ID, old and candidate digests, expiry and cost ceiling. A new registration or any edited plan needs a fresh grant, even under the same group revision. Older pair-only grants cannot authorize a rollout.

## Verify or reconcile

The worker reserves the ceiling once, checks the enabled API deployment, Stop, grant, member, registration and immutable plan before each step, and records confirmed charges. After a confirmed drain, the controller’s live observations of both nodes govern recovery so an expected fleet alert on the isolated node cannot block rollback. A later Stop prevents further steps. It cannot recall an operation already dispatched to the helper. For a controlled shutdown, stop Studio and check the controller journal before withdrawing the manifest.

- `verified` means the candidate was observed serving successfully. `rolled_back` means the previous version was observed serving again.
- `held` means no mutation was confirmed. Inspect the reason before provisioning a new job.
- `attention` or `unknown` blocks both slots. An interrupted dispatch is held for reconciliation when its 420-second lease expires. The worker retains known costs and the remaining reservation. It never replays a lost command.

Reconciliation requires a trusted operator to verify that no command remains in flight, match the job ID and original plan in the controller journal, account for every step and charge, and independently check the version actually serving, the standby and traffic health. Recover service through the rehearsed operator process if necessary. Keep the pair held if either the disposition or final bill remains uncertain.

Retain the journal externally. An authorized operator integration can then call `org_operations.reconcile` in a workspace write transaction with the original integer `claim`, exact `reference`, confirmed `serving` value (`previous` or `candidate`), cumulative `spent_micros` and the lowercase SHA-256 `journal_digest`. The digest records the operator's attestation, which the function cannot independently verify. There is no chat or public endpoint for settlement. The original receipt remains intact alongside the resolution. The same job ID cannot run again.

## Offline qualification

Run `python -B -m unittest tests.test_operations tests.test_rpc_runbook tests.test_org_grants` in the isolated source tree. The fixtures use disposable SQLite workspaces, a scripted two-node controller and mocked process creation. Passing them does not qualify an installed controller or a live deployment.
