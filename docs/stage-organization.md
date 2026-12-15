# Rehearse an offline Organization import

Use `--preflight` to count possible blockers in trusted workspaces. With
**closed backup copies**, use `--rehearse` to test a merge and discard it
or `--output` to retain a private candidate. Choose only one mode.
None launches Studio, an installer, workers, account checks or provider requests.

Run the synthetic rehearsal from the checkout root with
`python3 -B -m unittest -v tests.test_stage_organization`. It builds both
workspaces in temporary storage, checks a private campaign hold and saved
Standup history, then exercises one new owner question, retry and cancellation
without a worker.

## Check live workspaces without staging

```sh
python3 -B scripts/stage_organization.py --preflight \
  --studio "${STUDIO_DIR:?Set STUDIO_DIR}" \
  --organization "${ORGANIZATION_DIR:?Set ORGANIZATION_DIR}"
```

Use explicit directories. The response contains fixed category names and
integer counts only. Exit code 1 means an observed blocker or incomplete
read. For example, `private_reports_queued_unclaimed` of 5 with
`private_reports_claimed` of 0 means five reports still block staging even
though none has a current review lease. The check leaves each report untouched
and never reads its text. An enabled desk or learning schedule is listed
for context and paused only in the offline candidate.

The check opens existing databases read-only. A live WAL uses SQLite's
ordinary shared-memory reader marks. It rejects incomplete sidecars and
discards counts from a database that changed during inspection. Sidecars
block direct staging. They do not establish that a process is running.

Exit code 0 means the observed queues and controls had no explicit blockers.
Reads across databases are separate and reserve nothing. Process state and
shutdown are never verified. Integrity, schema compatibility, private hold
matching and downstream jobs inferred from completed runs still require
the offline rehearsal. A successful preflight gives no permission to switch
services or use `--output` on live data.

## Prepare closed backups for either offline mode

- Use a pre-Organization Studio backup containing `studio.sqlite`, the matching
  owner-only `studio.triage.sqlite3` and, if used, `postmill-drafts.sqlite3`.
  Keep these files together. SQLite has no workspace identifier that can
  establish that all siblings came from the same backup.
- Use the stopped standalone team's owner-only `organization.sqlite`.
  Finish or cancel Standup questions and let any in-flight usage receipts
  settle before making backups. Ordinary unread messages, reminders and
  unfinished projects can remain on a stopped team.
- Use checkpointed backups without WAL, SHM or journal files. Never remove
  sidecars to make a backup pass. The tool checks for changes and pending work,
  but cannot prove that no process has the source open.

## Test the merge without keeping a candidate

From the checkout root, point both arguments at private backup directories.
Use trusted local temporary storage outside both backups and their account
vaults. Allow room for a full copy.

```sh
python3 -B scripts/stage_organization.py --rehearse \
  --studio ./rehearsal/studio-backup \
  --organization ./rehearsal/team-backup
```

The rehearsal runs the same backup checks, import and migrations in a
private temporary directory. It compares the private reports and desk
messages with the backups and opens the integrated board read-only with
Organization stopped. It discards the copy before returning counts.

Only two kinds of waiting work can pass this rehearsal. Both still block
`--output`.

| Deployment blocker | Rows allowed during rehearsal |
| --- | --- |
| `private_reports_queued_unclaimed` | Queued private reports with no nonce and a zero lease deadline |
| `persona_messages` | Pending or deferred desk messages with no lease |

Exit code 0 means the rehearsal completed without those blockers. Exit 1
means it completed with the counts in `blockers`. For example, five queued
reports remain five unclaimed reports, including any associated holds.
The JSON records `integrated_board_checked=1`, `organization_enabled=0`
and `candidate_published=0` under `counts`. Exit 2 means invalid inputs or a
failed rehearsal. Claimed work, stale leases, pending Standup questions and
incompatible schemas still stop the merge. No exit code authorizes deployment.

## Keep a strict offline candidate

Use a fresh backup pair after resolving all pending work through the
existing workflows. The following command also requires a new output path.

```sh
python3 -B scripts/stage_organization.py \
  --studio ./rehearsal/studio-backup \
  --organization ./rehearsal/team-backup \
  --output ./rehearsal/candidate
```

Choose a new output directory outside both inputs, with no adjacent
`candidate-accounts` vault. The tool refuses an existing destination or
existing Studio organization. It checks SQLite integrity, foreign keys and
the imported rows. It preserves the private holds and delivery ledger as
separate databases, imports the team under Studio's schema and runs its
normal backfills. The organization stays stopped. The candidate's desk
and learning schedules are paused. Studio coordination begins empty.

## Review and rollback

Treat the entire candidate as private. It includes notes, inbox contents and
account metadata. Inbox `key_ref` values remain filenames only. The tool
does not open or copy account files, sign-in tokens, service credentials,
route files or rendered media. A saved account record provides no verification
of access from the candidate.

**Keep the candidate offline.** Starting the full app can activate background
services and use credentials already available on the machine. An owner Ask
can consume a model call even while the organization is stopped. This rehearsal
does not switch installations or authorize a second runner.

The original backups remain unchanged. After a crash or forced termination,
treat any unfinished candidate or hidden `.studio-stage-*` or
`.studio-rehearse-*` directory as private. Never launch it. Rollback consists
of retaining the original workspaces and discarding only the rehearsal copies.
