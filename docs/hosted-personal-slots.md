# Prepare personal profiles for a stopped team

This option is for a **single trusted operator**. Studio keeps the existing roster, chats, work and settings. Each current full member gets a separate encrypted PostgreSQL slot with a fresh personal identity, the original member ID, display name, voice and recall preferences. The initial profile is paused with the two offline rankers. It has no goals, imported notes, conversations, credentials, provider budget or Studio access grant. Preparation never calls a model, starts a runner or changes the team's Stop state.

The personal tables share the hosted PostgreSQL server. A database outage affects both. An operator with database access and the vault root can read these slots. Use the [separate personal host](agent-postgres.md#host-integration) when a different operator must control their own storage.

## Prepare once

1. Verify a recoverable PostgreSQL backup and independent recovery of the existing vault key. Keep the team stopped and let outstanding calls finish.
2. Open the personal profile check in owner Settings. Review the current member, paused, missing and blocked counts. Retired members and simulated readers are excluded. Checking or deploying creates no personal slots.
3. Confirm the missing profiles with a recent owner sign-in. The server rechecks the team, current roster, preferences, existing slots and owner session under the workspace lock. The profile images and workspace receipts commit together.
4. Check again. For a new team of 42 full members, expect 42 paused and zero missing or blocked. No worker should be launched to verify this.

A new hire needs a fresh preview. Replacements get their own identity. Later changes to a hosted profile do not overwrite the personal copy. Starting the hosted team does not resume a personal worker. Personal work and any return to Studio require separate operator decisions. See [the relay](agent-relay.md).

## Recover or inspect

- **Interrupted or no reply** — refresh the check first. A rolled-back batch remains missing. If it committed, the new paused count includes those members. Request a fresh preview only for remaining missing profiles.
- **Blocked** — leave the original data in place. This can indicate an earlier connection, an unfamiliar slot, an activated or edited personal profile, a missing receipt, or a storage problem. A later pause cannot turn a used profile back into an untouched original. Preparation refuses the entire batch until the operator reviews the discrepancy.
- **Storage recovery** — preserve the original workspace namespace and vault key. A consistent backup includes `studio_record_namespace`, `studio_workspace`, `studio_block`, `agent_snapshots` and `agent_snapshot_blocks`. The workspace contains the enrollment receipts. Restore into a separate environment with workers stopped and reconcile any later changes before recovery. Do not recreate an identity or replace the key to resolve an unreadable slot.

Inside the trusted host, an authorized operator can use the existing `service` object and an approved full member ID to check a single encrypted image. This example prints no personal identifiers, messages, keys or slot contents.

```python
from studio import cloud_personal_slots as profiles

def check_personal(service, actor):
    with profiles.slot(service, actor).transaction() as db:
        person = db.execute("SELECT actor,paused FROM person").fetchone()
        return {"matches": person["actor"] == actor, "paused": bool(person["paused"])}
```

The trusted adapter derives a workspace-specific root with HKDF-SHA256 from the original `CLOUD_VAULT_KEY` and stable record namespace. Storage, receipt and preview keys use distinct domains. The [personal storage adapter](agent-postgres.md#what-is-stored) derives an additional per-slot key. Never supply the Studio vault key to an independent installation. A full rollback of both workspace and personal records to a previously valid snapshot requires independent backup history to detect.

For regression tests use a disposable loopback PostgreSQL instance and the test environment's `STUDIO_TEST_PG_URL`. Run `python -B -m unittest -v tests.test_cloud_personal_slots` from the repository root.
