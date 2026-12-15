"""Count staging blockers or rehearse a merge of closed backups. Never start Studio."""

import argparse
from contextlib import closing
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
from tempfile import TemporaryDirectory, gettempdir
import time

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from studio import editorial, org_coordination, org_inboxes, org_standalone, org_store
from studio.swarm import SCROLL_STORY


MAIN = "studio.sqlite"
PRIVATE = "studio.triage.sqlite3"
LEDGER = "postmill-drafts.sqlite3"
TEAM = org_standalone.DATABASE
INTEGRATED = {"org_briefs_workflow", "org_brief_local_reviews", "org_brief_links", "org_held_events", "org_brief_wakes",
              "org_cases", "org_case_threads", "org_case_sources", "org_case_history",
              "org_engineering_receipts", "org_experiments", "org_experiment_readers",
              "org_repositories", "org_coding", "org_code_reviews", "org_improve_jobs", "org_improve_grant",
              "org_voice_outcomes"}
SIDECARS = ("-wal", "-shm", "-journal")

# The last pre-Organization Studio schema. Some tables are created on first use.
REQUIRED = {
    MAIN: set("""runs tasks events personas learning_schedule manager_turns manager_commissions
                 editorial_rounds editorial_votes media_jobs outreach_campaigns""".split()),
    PRIVATE: {"private_triage", "owner_attention", "owner_actions"},
    LEDGER: {"postmill_drafts"},
}
OPTIONAL = {
    MAIN: set("""audience_accounts audience_refresh audience_snapshots audience_weeks change_lookups
        community_feeds community_seen contributor_channel_cards contributor_ideas desk_memories
        desk_memory_embedding_receipts desk_memory_vectors editorial_fragments editorial_texts
        learning_notes managed_research_sources manager_admin_receipts manager_preview_jobs
        manager_preview_revisions operations_incidents operations_notification operations_poll operations_samples
        outreach_contributors outreach_pending_usage outreach_profiles outreach_style_receipts outreach_editions
        persona_decisions persona_formations persona_interests persona_messages persona_notes
        research_activity run_interjections studio_docs tool_runs""".split()),
    PRIVATE: set("""attention_changes owner_voice_examples owner_voice_guide preview_reviews
                    private_followups private_notification""".split()),
    LEDGER: {"postmill_destinations"},
}

# A stopped service can still contain work a replacement would claim, including
# a Standup question independent of Go, or an outstanding cancellation receipt.
BUSY = {
    "operations_notification": "1",
    "runs": "status IN ('queued','running')",
    "tasks": "status IN ('queued','running') OR lease IS NOT NULL OR cancelled_lease IS NOT NULL",
    "personas": "lease IS NOT NULL OR lease_until>0",
    "persona_messages": "status IN ('pending','deferred','processing') OR lease IS NOT NULL",
    "manager_turns": "status='responding' OR token IS NOT NULL",
    "manager_commissions": "status IN ('queued','launching') OR token IS NOT NULL",
    "manager_admin_receipts": "receipt IS NULL",
    "editorial_rounds": """status='pending' OR
        (decision='revise' AND revision_run_id IS NULL AND dispatch_attempts<3)""",
    "editorial_votes": "status IN ('waiting','running') OR token IS NOT NULL",
    "media_jobs": "status IN ('waiting','rendering','queued')",
    "research_activity": "lease_until>0",
    "change_lookups": "payload IS NULL",
    "community_feeds": "lease IS NOT NULL OR lease_until>0",
    "studio_docs": "lease IS NOT NULL OR lease_until>0",
    "operations_poll": "token IS NOT NULL OR lease_until>0",
    "outreach_campaigns": """status IN ('queued','drafting','checking')
        OR token IS NOT NULL OR cancelled_token IS NOT NULL""",
    # Zero marks a finished request whose token count was never reported.
    # Preserve its ledger entry. Even expired worker leases still block staging.
    "outreach_pending_usage": "deadline!=0",
    "owner_attention": """status IN ('pending','processing') OR code_state IN ('pending','processing')
        OR token IS NOT NULL OR code_token IS NOT NULL""",
    "private_triage": "status IN ('queued','reviewing') OR nonce IS NOT NULL",
    "postmill_drafts": "receipt IS NULL OR receipt=''",
    "org_turns": "status IN ('preparing','working') OR finished_at IS NULL",
    "org_questions": "status='pending'",
    "org_connections": "1",
    "org_accounts": "lease IS NOT NULL OR deadline!=0",
}

# Only the throwaway rehearsal can carry these rows. No claims, stale or
# otherwise, are forgiven. A retained candidate always uses BUSY unchanged.
WAITING = {
    "private_triage": "status='queued' AND nonce IS NULL AND lease_until=0",
    "persona_messages": "status IN ('pending','deferred') AND lease IS NULL",
}


def _roots(studio, organization):
    for root in (studio, organization):
        info = root.lstat()
        if not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("Choose owner-controlled backup directories without links.")
    studio, organization = studio.resolve(), organization.resolve()
    if studio == organization or os.path.lexists(organization / MAIN) or os.path.lexists(studio / TEAM):
        raise ValueError("Choose separate backup directories.")
    return studio, organization


def _stamp(path, name):
    info = path.lstat()
    mask = 0o077 if name in (PRIVATE, TEAM) else 0o022
    if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
            or info.st_nlink != 1 or info.st_mode & mask):
        raise ValueError(f"Check ownership, file type and permissions for {name}.")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _inputs(studio, organization):
    files = {}
    for name in (MAIN, PRIVATE, LEDGER, TEAM):
        path = (organization if name == TEAM else studio) / name
        if any(os.path.lexists(str(path) + suffix) for suffix in SIDECARS):
            raise ValueError(f"{name} has SQLite sidecars. Supply a closed, checkpointed backup.")
        if name == LEDGER and not os.path.lexists(path):
            continue
        files[path] = _stamp(path, name)
    return files


def _check(db):
    if (db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]
            or db.execute("PRAGMA foreign_key_check").fetchone()):
        raise ValueError("SQLite integrity or foreign-key check failed.")


def _tables(db):
    return {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT GLOB 'sqlite_*'")}


def _schema(db, name):
    db.execute("PRAGMA trusted_schema=OFF")
    expected = org_standalone.APPLICATION_ID if name == TEAM else 0
    if db.execute("PRAGMA application_id").fetchone()[0] != expected:
        raise ValueError(f"Unexpected application ID in {name}.")
    tables = _tables(db)
    if name != TEAM:
        if db.execute("""SELECT 1 FROM sqlite_master WHERE lower(name) GLOB 'org_*'
                OR type IN ('trigger','view') OR upper(sql) LIKE 'CREATE VIRTUAL TABLE%'""").fetchone():
            raise ValueError(f"Conflicting organization or unexpected schema in {name}.")
        if REQUIRED[name] - tables or tables - REQUIRED[name] - OPTIONAL[name]:
            raise ValueError(f"Unrecognized or incomplete {name} schema.")
    elif not {"org_control", "org_members", "org_accounts"} <= tables:
        raise ValueError("Incomplete Organization backup.")
    return tables


def _validate(db, name, *, rehearsal=False):
    tables = _schema(db, name)
    if name == TEAM:
        if (db.execute("SELECT id,enabled FROM org_control").fetchall() != [(1, 0)]
                or not db.execute("SELECT 1 FROM org_members WHERE id='coordinator' AND active=1").fetchone()):
            raise ValueError("A stopped organization with its original coordinator is required.")
        for ref, in db.execute("SELECT key_ref FROM org_accounts"):
            if not isinstance(ref, str) or not org_inboxes._KEY.fullmatch(ref):
                raise ValueError("Invalid inbox key reference.")
    _check(db)
    for table, condition in BUSY.items():
        if rehearsal and table in WAITING:
            condition = f"({condition}) AND ({WAITING[table]}) IS NOT TRUE"
        if table in tables and db.execute(f"SELECT 1 FROM {table} WHERE {condition} LIMIT 1").fetchone():
            raise ValueError(f"Active or pending work in {table}. Reconcile it before staging.")


def _uri(path):
    # Only after excluding sidecars. mode=ro alone can create shared memory.
    return path.as_uri() + "?mode=ro&immutable=1"


def _observed_files(path):
    files = {"": _stamp(path, path.name)}
    for suffix in SIDECARS:
        sidecar = Path(str(path) + suffix)
        if os.path.lexists(sidecar):
            stamp = _stamp(sidecar, path.name)
            if suffix == "-shm":
                # Reader marks are part of ordinary SQLite WAL locking.
                stamp = stamp[:3]
            elif suffix == "-wal":
                # On Linux even a read-only SQLite connection can change WAL
                # ctime. Keep device, inode, size and mtime to catch replacements and writes.
                stamp = stamp[:4]
            files[suffix] = stamp
    return files


def _count_work(db, name):
    """Use only fixed categories. Never return table contents or provider settings."""
    tables = _schema(db, name)
    counts, busy = {}, {}
    if name == TEAM:
        required = {t for t in BUSY if t.startswith("org_")}
        if (required - tables or tables & INTEGRATED
                or db.execute("SELECT count(*) FROM org_control WHERE id=1").fetchone()[0] != 1
                or db.execute("SELECT count(*) FROM org_members WHERE id='coordinator' AND active=1").fetchone()[0] != 1):
            raise ValueError("Unexpected standalone schema.")
        counts["organization_enabled"] = db.execute("SELECT count(*) FROM org_control WHERE enabled!=0").fetchone()[0]
        busy["organization_enabled"] = counts["organization_enabled"]
    elif name == MAIN:
        for table in ("personas", "learning_schedule"):
            counts[table + "_enabled"] = db.execute(f"SELECT count(*) FROM {table} WHERE enabled!=0").fetchone()[0]
    for table, condition in BUSY.items():
        if table not in tables:
            continue
        if table == "private_triage":
            # Queue entries have no lease. They still block staging even when
            # the installed provider will never claim them automatically.
            queued, claimed, total = db.execute(f"""SELECT
                count(*) FILTER (WHERE {WAITING['private_triage']}),
                count(*) FILTER (WHERE status='reviewing' AND nonce IS NOT NULL AND lease_until>:now),
                count(*) FROM private_triage WHERE {condition}""", {"now": int(time.time())}).fetchone()
            counts["private_reports_queued_unclaimed"] = queued
            counts["private_reports_claimed"] = claimed
            busy.update(private_reports_queued_unclaimed=queued, private_reports_claimed=claimed,
                        private_reports_unsettled=total - queued - claimed)
        else:
            busy[table] = db.execute(f"SELECT count(*) FROM {table} WHERE {condition}").fetchone()[0]
    return counts, {label: n for label, n in busy.items() if n}


def preflight(studio, organization):
    """Non-reserving observations only. A running process cannot be inferred from its database."""
    counts = {"databases_read": 0, "process_state_checked": 0, "offline_validation_completed": 0}
    blocked = {}
    report = {"counts": counts, "blockers": blocked}
    try:
        studio, organization = _roots(Path(studio), Path(organization))
    except (ValueError, OSError):
        blocked["workspace_unavailable"] = 1
        return report
    for name, label in ((MAIN, "studio"), (PRIVATE, "private"), (TEAM, "organization"), (LEDGER, "ledger")):
        path = (organization if name == TEAM else studio) / name
        if name == LEDGER and not any(os.path.lexists(str(path) + suffix) for suffix in ("", *SIDECARS)):
            continue
        try:
            before = _observed_files(path)
            if len(before) > 1:
                blocked[label + "_sidecars"] = len(before) - 1
                if set(before) != {"", "-wal", "-shm"} or before["-shm"][2] < 32768:
                    raise ValueError("Incomplete SQLite snapshot.")
                # A live WAL must be included, using normal SQLite reader locks.
                uri = path.as_uri() + "?mode=ro"
            else:
                # Avoid creating -shm/-wal in a quiet WAL workspace. Reject the
                # observation if a write, sidecar or replacement appears.
                uri = _uri(path)
            with closing(sqlite3.connect(uri, uri=True, timeout=0.2)) as db:
                db.execute("PRAGMA query_only=ON")
                db.execute("PRAGMA temp_store=MEMORY")
                db.execute("BEGIN")
                observations, work = _count_work(db, name)
            if before != _observed_files(path):
                blocked[label + "_changed"] = 1
                continue
            counts["databases_read"] += 1
            counts.update(observations)
            blocked.update(work)
        except (ValueError, OSError, sqlite3.Error):
            # In particular, never interpolate SQLite messages, filenames or row values.
            blocked[label + "_unavailable"] = 1
    return report


def _snapshot(source, folder, *, rehearsal=False):
    with closing(sqlite3.connect(_uri(source), uri=True)) as db:
        _validate(db, source.name, rehearsal=rehearsal)
        if source.name == TEAM:
            return  # Copy rows under the product's own schema, never replay source DDL.
        target = folder / source.name
        target.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(target)) as copy:
            db.backup(copy)
            _check(copy)


def _check_followups(target):
    """Check work Studio discovers from settled campaigns, using only staged files."""
    with closing(sqlite3.connect(target)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA query_only=ON")
        db.execute("ATTACH DATABASE ? AS inbox", (str(target.with_name(PRIVATE)),))
        if db.execute("""SELECT 1 FROM inbox.private_triage p WHERE p.origin IS NOT NULL
                AND NOT EXISTS (SELECT 1 FROM runs WHERE id=p.origin) LIMIT 1""").fetchone():
            raise ValueError("A private hold has no matching Studio run. Check the backup pair.")
        hidden = editorial.pack(editorial._held_ids(target, db))
        unseen = db.execute("""SELECT id,status,result FROM runs r WHERE r.status IN ('done','failed')
            AND r.id NOT IN (SELECT value FROM json_each(?))
            AND NOT EXISTS (SELECT 1 FROM editorial_rounds e WHERE e.run_id=r.id AND e.run_updated=r.updated_at)""",
            (hidden,))
        if any(editorial._candidate(db, row) for row in unseen):
            raise ValueError("An editorial review is waiting for discovery.")
        missing = db.execute("""SELECT r.id FROM runs r LEFT JOIN media_jobs m ON m.run_id=r.id
            WHERE r.mode='openai' AND r.status='done' AND coalesce(r.presentation_format,'')!=?
            AND m.run_id IS NULL AND EXISTS (SELECT 1 FROM editorial_rounds e WHERE e.run_id=r.id
            AND e.status='complete' AND e.decision='release')""", (SCROLL_STORY,))
        if any(editorial.can_release(target, row[0]) for row in missing):
            raise ValueError("A released episode is waiting to render.")
        if "manager_preview_jobs" in _tables(db):
            pending = db.execute("""SELECT r.id FROM manager_preview_jobs j
                JOIN manager_commissions c ON c.id=j.commission_id
                JOIN runs r ON r.id=c.run_id OR r.editorial_parent=c.run_id
                LEFT JOIN media_jobs m ON m.run_id=r.id
                WHERE j.attention_id IS NULL AND r.status='done' AND r.result IS NOT NULL
                AND (r.presentation_format=? OR m.status='ready')""", (SCROLL_STORY,))
            if any(editorial.can_release(target, row[0]) for row in pending):
                raise ValueError("A preview is waiting to enter the owner inbox.")


def _merge(target, organization):
    _check_followups(target)
    org_store.init(target)
    with closing(sqlite3.connect(target.as_uri(), uri=True)) as db, db:
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("ATTACH DATABASE ? AS original", (_uri(organization),))
        expected = {t for t in _tables(db) if t.startswith("org_")} - INTEGRATED
        original = {t for t, in db.execute("""SELECT name FROM original.sqlite_master
                    WHERE type='table' AND name NOT GLOB 'sqlite_*'""")}
        # These additive migrations backfill keys and policy on initialization.
        additive = {"org_reserved_names", "org_enrollment_policy", "org_question_requests", "org_voice_presence",
                    "org_spoken_languages", "org_counted_failures", "org_decision_policy", "org_decision_queue"}
        huddles = {t for t in expected if t.startswith("org_huddle")}
        if not original.intersection(huddles):
            additive.update(huddles)
        chats = {t for t in expected if t.startswith("org_chat_")}
        if not original.intersection(chats):
            additive.update(chats)
        if original - expected or expected - original - additive:
            raise ValueError("Unknown or incomplete standalone organization schema.")
        db.execute("BEGIN")
        db.execute("PRAGMA defer_foreign_keys=ON")
        # Remove only bootstrap records created in this candidate. Studio-only
        # coordination tables must never inherit standalone assignments.
        for table in ("org_minds", "org_reserved_names", "org_members", "org_control", "org_chat_origin"):
            db.execute(f"DELETE FROM main.{table}")
        for table in sorted(original):
            cols = db.execute(f"PRAGMA main.table_xinfo({table})").fetchall()
            original_cols = db.execute(f"PRAGMA original.table_xinfo({table})").fetchall()
            if table=="org_control" and cols[-1][1]=="reserve" and cols[:-1]==original_cols:
                # Legacy profiles used the full rolling allowance for every kind of work.
                cols = original_cols
            if cols != original_cols:
                raise ValueError(f"Unsupported columns in {table}.")
            # Roster order and some queue tie-breaks use the original rowid.
            sql, = db.execute("SELECT sql FROM main.sqlite_master WHERE name=?", (table,)).fetchone()
            rowid = "" if "WITHOUT ROWID" in sql.upper() else "rowid,"
            columns = rowid + ",".join(c[1] for c in cols)
            db.execute(f"INSERT INTO main.{table}({columns}) SELECT {columns} FROM original.{table}")
            if db.execute(f"""SELECT {columns} FROM original.{table}
                               EXCEPT SELECT {columns} FROM main.{table} LIMIT 1""").fetchone():
                raise ValueError(f"Could not verify {table}.")
        # Preserve deleted high IDs too. A later invite cannot reuse an old receipt.
        for name, seq in db.execute("SELECT name,seq FROM original.sqlite_sequence"):
            if name not in original or type(seq) is not int or seq < 0:
                raise ValueError("Invalid Organization sequence.")
            db.execute("DELETE FROM main.sqlite_sequence WHERE name=?", (name,))
            db.execute("INSERT INTO main.sqlite_sequence VALUES(?,?)", (name, seq))
        db.execute("UPDATE personas SET enabled=0 WHERE enabled!=0")
        db.execute("UPDATE learning_schedule SET enabled=0 WHERE enabled!=0")
    org_store.init(target)  # Run the normal additive backfills on the imported rows.
    with closing(sqlite3.connect(target)) as db:
        _check(db)
        if db.execute("SELECT enabled FROM org_control").fetchall() != [(0,)]:
            raise ValueError("Expected a stopped organization.")
        if not INTEGRATED <= _tables(db) or any(
                db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() for table in INTEGRATED):
            raise ValueError("The new Studio workflow must start empty.")
        return {t: db.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in expected}


def _preserved_waiting(db, schema, table):
    # These tables have unique IDs. Compare complete rows, including hold
    # origins, inside SQLite. Never export report text or message bodies.
    if table == "persona_messages":
        saved = db.execute("SELECT 1 FROM saved_main.sqlite_master WHERE type='table' AND name=?", (table,))
        if not saved.fetchone() and table not in _tables(db):
            return 0  # Optional until first use in older Studio workspaces.
    relation = f"{schema}.{table}"
    if db.execute(f"""SELECT 1 WHERE
            (SELECT count(*) FROM saved_{relation}) != (SELECT count(*) FROM {relation})
            OR EXISTS (SELECT * FROM saved_{relation} EXCEPT SELECT * FROM {relation})""").fetchone():
        raise ValueError(f"Rehearsal could not verify {table}.")
    return db.execute(f"SELECT count(*) FROM {relation} WHERE {WAITING[table]}").fetchone()[0]


def _rehearsal_report(folder, studio, imported):
    """Reopen the candidate without a worker, a writable connection or an app."""
    counts = {table: imported[table] for table in (
        "org_members", "org_projects", "org_work", "org_questions", "org_receipts")}
    with closing(sqlite3.connect(_uri(folder / MAIN), uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA trusted_schema=OFF")
        db.execute("PRAGMA temp_store=MEMORY")
        db.execute("PRAGMA query_only=ON")
        db.execute("ATTACH DATABASE ? AS inbox", (_uri(folder / PRIVATE),))
        db.execute("ATTACH DATABASE ? AS saved_inbox", (_uri(studio / PRIVATE),))
        db.execute("ATTACH DATABASE ? AS saved_main", (_uri(studio / MAIN),))
        db.execute("BEGIN")
        counts["private_reports_queued_unclaimed"] = _preserved_waiting(db, "inbox", "private_triage")
        counts["persona_messages_waiting"] = _preserved_waiting(db, "main", "persona_messages")
        origins, live_origins = db.execute("""SELECT count(DISTINCT p.origin),
            count(DISTINCT p.origin) FILTER (WHERE r.mode='openai')
            FROM inbox.private_triage p JOIN runs r ON r.id=p.origin""").fetchone()
        board = org_coordination.board(db, int(time.time()))
        enabled = db.execute("SELECT enabled FROM org_control WHERE id=1").fetchone()[0]
        holds = board["signals"].get("holds")
        if enabled != 0 or board["items"] or board["counts"] or not holds or holds["runs"] < live_origins:
            raise ValueError("Could not verify the stopped Studio board and its holds.")
        counts.update(organization_enabled=enabled, integrated_board_checked=1, candidate_published=0,
                      private_hold_origins=origins, runs=db.execute("SELECT count(*) FROM runs").fetchone()[0])
    blockers = {"private_reports_queued_unclaimed": counts["private_reports_queued_unclaimed"],
                "persona_messages": counts["persona_messages_waiting"]}
    return {"counts": counts, "blockers": {name: n for name, n in blockers.items() if n}}


def _build(studio, organization, folder, *, rehearsal=False):
    before = _inputs(studio, organization)
    for source in before:
        _snapshot(source, folder, rehearsal=rehearsal)
    counts = _merge(folder / MAIN, organization / TEAM)
    names = [PRIVATE, LEDGER, MAIN] if studio / LEDGER in before else [PRIVATE, MAIN]
    if {file.name for file in folder.iterdir()} != set(names):
        raise ValueError("The staged databases did not close cleanly.")
    if rehearsal:
        counts = _rehearsal_report(folder, studio, counts)
    if (studio, organization) != _roots(studio, organization) or before != _inputs(studio, organization):
        raise ValueError("A backup changed during staging. Supply fresh offline copies.")
    return counts, names


def _publish(folder, output, names):
    # Reserve the destination exclusively. Publish the main database last,
    # after the private holds and delivery ledger are present.
    if os.path.lexists(org_inboxes.vault(output / MAIN)):
        raise ValueError("The destination already has an account vault.")
    output.mkdir(mode=0o700)
    try:
        for name in names:
            os.link(folder / name, output / name)
    except BaseException:
        for name in names:
            file = output / name
            if file.exists() and file.samefile(folder / name):
                file.unlink()
        output.rmdir()
        raise


def _protected(studio, organization):
    return studio, organization, org_inboxes.vault(studio / MAIN), org_inboxes.vault(organization / TEAM)


def rehearse(studio, organization):
    """Merge only in private scratch. Never publish or return a candidate path."""
    studio, organization = _roots(Path(studio), Path(organization))
    scratch_root = Path(gettempdir()).resolve(strict=True)
    if any(scratch_root.is_relative_to(path) for path in _protected(studio, organization)):
        raise ValueError("Choose temporary storage outside both backups and their account vaults.")
    with TemporaryDirectory(dir=scratch_root, prefix=".studio-rehearse-") as scratch:
        report, _ = _build(studio, organization, Path(scratch), rehearsal=True)
    return report


def stage(studio, organization, output):
    """Build a new private candidate from two offline backup directories."""
    studio, organization, output = map(Path, (studio, organization, output))
    studio, organization = _roots(studio, organization)
    output = output.parent.resolve(strict=True) / output.name
    if (os.path.lexists(output) or any(output.is_relative_to(path) for path in _protected(studio, organization))
            or output.name.endswith("-accounts") or os.path.lexists(org_inboxes.vault(output / MAIN))):
        raise ValueError("Choose a new destination outside both backups with no adjacent account vault.")
    with TemporaryDirectory(dir=output.parent, prefix=".studio-stage-") as scratch:
        folder = Path(scratch)
        counts, names = _build(studio, organization, folder)
        _publish(folder, output, names)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--studio", type=Path, required=True, help="Full Studio directory")
    parser.add_argument("--organization", type=Path, required=True, help="Standalone Organization directory")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--preflight", action="store_true", help="Only count blockers, including on a live workspace")
    action.add_argument("--rehearse", action="store_true", help="Merge closed backups in disposable private storage")
    action.add_argument("--output", type=Path, help="Stage closed backups in a new, unused candidate directory")
    args = parser.parse_args()
    if args.preflight:
        report = preflight(args.studio, args.organization)
        print(json.dumps(report, sort_keys=True))
        return int(bool(report["blockers"]))
    try:
        if args.rehearse:
            report = rehearse(args.studio, args.organization)
            print(json.dumps(report, sort_keys=True))
            return int(bool(report["blockers"]))
        counts = stage(args.studio, args.organization, args.output)
    except ValueError as exc:
        parser.error(str(exc))
    except (OSError, sqlite3.Error) as exc:
        parser.error(f"Could not stage the offline backups ({type(exc).__name__}). Check inputs and destination.")
    print(f"Offline candidate only. Organization stopped. {counts['org_members']} members, "
          f"{counts['org_work']} work records, {counts['org_receipts']} saved owner "
          f"{'request' if counts['org_receipts'] == 1 else 'requests'}. No services started.")


if __name__ == "__main__":
    sys.exit(main())
