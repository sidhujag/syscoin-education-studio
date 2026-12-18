# Rehearsed testnet RPC rollouts

Studio leaves rollouts off unless an operator supplies an enabled manifest and the owner grants permission. A normal plan covers one version change on one testnet RPC node with a healthy read-only standby. The optional automatic maintenance plan adds a bounded recovery policy and one registered alternate. Both exclude mainnet, signing, consensus, wallets, host administration and general command execution. Ordinary server monitoring and compute enrollment give no rollout permission.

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

## Optional standing maintenance

For two enrolled `server-` slots, the operator can add the following `maintenance` object **inside** one plan. The example values are illustrative. Both releases must have passed the same compatibility and rollback rehearsal. The standby must stay on the plan's previous digest.

```json
{
  "maintenance": {
    "operator": "operations",
    "alternate_id": "rehearsal-002",
    "alternate_digest": "dddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddddd"
  }
}
```

In Settings → Standing permissions, inspect the target labeled **Automatic testnet RPC maintenance**. Approving it allows the scheduler to start as soon as both enrolled services have fresh, healthy readings. Select the named member or their current team. Only the named member can act. An existing single-release grant cannot authorize this policy. Both registrations, operator, digests, job IDs, deadlines, ceiling and restart bound are part of the new permission. Changing any of these requires fresh approval.

The worker applies these rules without a model call or per-attempt approval.

1. With a healthy pair, try the initial release once. Only excess errors on the isolated candidate followed by verified rollback and restored traffic permit the registered alternate. Attempt it once, with a new preflight. Timing, peer and other failures do not select it.
2. A fresh failed-service reading with an open fleet incident can instead trigger one isolated restart for that incident. The mandate permits at most two restarts, including after a successful rollout. Only the last verified serving version may restart. A missing reading, unknown status or unhealthy standby cannot authorize it.
3. Reserve each release or restart separately against the same daily and lifetime limits. A rollback is part of its release claim. To cover both releases and two restarts in one day allow four claims and enough total budget for their ceilings. Stop, withdrawal, expiry, reassignment and registration changes prevent further mutations. A held or unresolved result ends automatic progress. Check the journal and reconcile any uncertain effects before proposing fresh job IDs and a new mandate.

The fixed helper must additionally recognize `redundant-testnet-restart-v1` from [the runbook](../studio/org_rpc_runbook.py). Its `preflight` must independently establish that the managed process is stopped, its listener is closed and the saved version and incident match. Return a target with slot, network, role, domain, genesis, version, incident, `stopped=true`, `serving=false` and `in_flight=0`. Include the normal live standby sample. A network timeout alone cannot establish this condition. The only new mutation, `start_previous_isolated`, must leave traffic disabled. Verify the isolated service at `reverted`, restore traffic at `recover`, then verify again at `recovered`. Support quarantine on failed final checks. Deduplicate each request by ID and reserve the pair on a lost response. An operator reconciling a restart must attest to `previous`, which names the verified version at that incident.

## Verify or reconcile

The worker reserves the ceiling once, checks the enabled API deployment, Stop, grant, member, registration and immutable plan before each step, and records confirmed charges. After a confirmed drain, the controller’s live observations of both nodes govern recovery so an expected fleet alert on the isolated node cannot block rollback. A later Stop prevents further steps. It cannot recall an operation already dispatched to the helper. For a controlled shutdown, stop Studio and check the controller journal before withdrawing the manifest.

- `verified` means the candidate was observed serving successfully. `rolled_back` means the previous version was observed serving again. `recovered` means the stopped service was restarted and verified in traffic.
- `held` means no mutation was confirmed. Inspect the reason before provisioning a new job.
- `attention` or `unknown` blocks both slots. An interrupted dispatch is held for reconciliation when its 420-second lease expires. The worker retains known costs and the remaining reservation. It never replays a lost command.

Reconciliation requires a trusted operator to verify that no command remains in flight, match the job ID and original plan in the controller journal, account for every step and charge, and independently check the version actually serving, the standby and traffic health. Recover service through the rehearsed operator process if necessary. Keep the pair held if either the disposition or final bill remains uncertain.

Retain the journal externally. An authorized operator integration can then call `org_operations.reconcile` in a workspace write transaction with the original integer `claim`, exact `reference`, confirmed `serving` value (`previous` or `candidate`), cumulative `spent_micros` and the lowercase SHA-256 `journal_digest`. The digest records the operator's attestation, which the function cannot independently verify. There is no chat or public endpoint for settlement. The original receipt remains intact alongside the resolution. The same job ID cannot run again.

## Offline qualification

### Rehearse a developer RPC change locally

From the checkout on Linux or macOS with Python 3.14, run

```sh
python -B -m scripts.ops_pilot artifacts
python -B -m scripts.ops_pilot --autonomous artifacts
python -B -m unittest tests.test_ops_pilot tests.test_ops_maintenance
```

The Python entry point is `scripts.ops_pilot.run(directory)`. Each invocation creates a fresh `operations-*` directory. Inspect `report.json` for the comparison, `controller.jsonl` for the ordered requests and replies, and `workspace.db` for the fleet incident, exact grants, claims and Studio receipts. Rerunning creates a separate workspace. Both services exit and the temporary helper is removed at the end.

Use `scripts.ops_pilot.run_autonomous(directory, objective=...)` or `--autonomous` for the standing version. One simulated owner grant precedes all four claims. The harness stops the primary once before rollout and again after the indexed release. The real scheduler policy and helper restore the baseline and then the indexed version. Inspect `grants`, `claims`, `method_change` and `recoveries` in the report. The simulated administrative actions and injected outages are listed separately. The simulated incident clock advances 26 seconds per alert. HTTP measurements use elapsed wall time.

Both pilots exercise the block lookups a developer needs after building the zkSYS sample. They start two read-only RPC processes on ephemeral loopback ports. Each holds 4,096 synthetic blocks on chain ID 57057. A separate HTTP reader checks chain identity, head, version, expected hashes, errors and latency. It sends 100 lookups per available service at each observation. The probe checks the ordinary route when serving and a local canary route while drained. A successful HTTP status alone cannot satisfy the check.

The original single-release rehearsal works as follows.

1. The primary listener exits. A refused connection raises a fleet issue. Studio's incident clock advances 26 seconds to exercise the alert threshold. The standby handles the workload while the primary is down. Only a clean read after restarting the baseline clears the incident.
2. The operations member chooses a pinned, zero-cost rollout under a one-use grant. The candidate returns the previous block's hash. Studio keeps the primary isolated, rolls back the change, verifies the old version and checks again after restoring traffic.
3. A separate plan and fresh grant authorize a corrected, indexed query. A new client checks both serving nodes after the worker reopens the workspace. The pilot refuses to report a saving if answers differ or the instruction count does not improve.

For the same 100 queries, a local run with SQLite 3.54.1 measured 1,229,700 VM instructions for the scan and 1,300 after indexing. The index added 45,056 bytes of active database pages. The progress callback counts SQLite instructions and adds overhead. Read these as work and space measurements for this fixture. They do not estimate server throughput, RSS or a production cost saving.

The pilot uses the normal manifest parser, permission ledger, worker, process bridge and rollback runbook. An isolated child points its fixed zero-argument helper at a private temporary executable instead of installing anything in `/opt`. This requires an executable `/tmp` and Unix domain sockets. The helper only forwards typed requests over a private socket. The fixture checks the grant, exact plan, step order, observation age and duplicate receipts before changing the primary. The HTTP services expose no maintenance command. The parent deployment settings are unchanged.

The account-free rehearsal scripts the operator, owner approvals and member choices. It uses no model calls. Its chain, tip, peer count and failure domains are synthetic. Both processes share a host. Before enabling real work, separately qualify the installed helper, independent standby capacity, rollback after traffic returns and recovery from an interrupted controller on authorized disposable infrastructure.

### Check the controller contract

Run `python -B -m unittest tests.test_operations tests.test_rpc_runbook tests.test_org_grants` in the isolated source tree. The fixtures use disposable SQLite workspaces, a scripted two-node controller and mocked process creation. Passing them does not qualify an installed controller or a live deployment.
