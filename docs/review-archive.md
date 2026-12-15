# Archive old review requests in a closed Inbox

Current Studio already groups bare GitHub review requests in **Activity**.
Use this optional offline command only when the owner also wants an older
Studio release to show those requests as **Resolved**. The command has no
service controls. It opens only the private database supplied on the command
line. It never discovers a workspace or reads credentials.

## Prepare

Keep an independent, verified backup of the closed workspace and its matching
private database. Rehearse on a separate copy. Use an absolute, canonical
path to a local `*.triage.sqlite3` file owned by your user, with mode `0600` in
a directory only you can write. Keep all writers offline. Files with links,
WAL mode, SQLite sidecars, unknown schema objects, triggers, failed integrity
checks, unfinished Inbox work or active leases are refused. Unclaimed private
reports stay queued and keep their release holds. Never remove sidecars to
make a database pass. The helper cannot prove that another process is idle.

## Plan and apply

Run these commands from the checkout root. Substitute the actual private
path and use the digest returned for that exact file.

```sh
python3 -B -m studio.review_archive --db /absolute/path/studio.triage.sqlite3
```

The default is read-only. Review `eligible` and `apply_digest`. A count of zero
gives a null digest. A plan covers at most 500 items. Larger sets are refused.
Only completed, unread, open, unverified GitHub PR comments containing just
`@codex review` in the original imported envelope qualify. Each must be a live
owner question with a completed receipt and a single matching change record.
Owner decisions and notes, draft replies, demo items, referenced runs,
review holds, triage links and incomplete receipts are excluded.

```sh
python3 -B -m studio.review_archive --db /absolute/path/studio.triage.sqlite3 --apply APPLY_DIGEST
```

Apply repeats the checks under a SQLite write lock. It changes only status to
resolved and unread to zero, then appends one `archive_review` action per item
with an empty note. Existing text, timestamps, receipts, completed code
metadata, notification cursors and private assessments are preserved. No work
or alerts are queued. Studio keeps the records searchable in Activity until
the owner intervenes. The older app sees them in Resolved.

**Save the returned `restore_digest` with the archived count.** If output
is lost after the transaction commits, repeat the exact `--apply` command
with the original digest. An unchanged batch returns its receipt without
another write. A second distinct archive in the same second is refused to
keep batch receipts separate.

## Undo

```sh
python3 -B -m studio.review_archive --db /absolute/path/studio.triage.sqlite3 --restore RESTORE_DIGEST
```

Restore verifies the original archive batch and returns every item to open
and unread with a new `reopen` action. Those actions keep the items visible
in the Inbox and exclude them from future cleanup. The original archive
actions remain in history. If any record changed, the owner already acted,
or the file was moved or replaced, the entire batch is refused. Use individual
owner decisions for exceptions. The helper never regenerates lost approvals.

Run `python3 -B -m unittest tests.test_review_archive tests.test_inbox_activity`
to repeat the synthetic checks.
