"""Exercise the workspace on disposable loopback Postgres. No provider requests."""

import base64
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
import os
from pathlib import Path
import sqlite3
from threading import Barrier
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
import zlib

from studio import org_founder, org_store, pg_workspace
from tests import seeded_roster


SOURCES = Path(__file__).resolve().parents[1] / "sources"


@contextmanager
def queries():
    """Count workspace rows transferred using the real driver."""
    import psycopg
    execute = psycopg.Connection.execute
    recorded = []

    def observe(db, query, *args, **kwargs):
        result = execute(db, query, *args, **kwargs)
        if isinstance(query, str) and "studio_" in query:
            recorded.append((" ".join(query.split()), result.rowcount))
        return result

    with patch.object(psycopg.Connection, "execute", observe):
        yield recorded


def state(workspace):
    with org_store.database(workspace) as db:
        turns = db.execute("SELECT turns FROM org_minds WHERE id='coordinator'").fetchone()[0]
        return org_store.settings(db)["budget"], turns


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Set STUDIO_TEST_PG_URL to a disposable Postgres database")
class PostgresWorkspaceTest(TestCase):
    def setUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = self.enterContext(pg_pool())

    def workspace(self, *, separate=False):
        pool = self.pool
        if separate:
            from studio.pg_store import Pool
            with pool.connection() as db:
                schema = db.execute("SELECT current_schema()").fetchone()[0]
            pool = Pool(pool.fixture_dsn, schema=schema)
            self.addCleanup(pool.close)
        return pg_workspace.Workspace(pool, SOURCES)

    def snapshot(self):
        with self.pool.connection() as pg:
            head = pg.execute("SELECT revision,nblocks,digest FROM studio_workspace WHERE id=1").fetchone()
            blocks = pg.execute("SELECT ordinal,revision,payload FROM studio_block ORDER BY ordinal").fetchall()
            return head, blocks

    def test_form_captions_on_an_existing_workspace_upgrade_only_on_commit(self):
        from studio import org_app_forms, org_peer_access
        first = self.workspace()
        with first.org_database(write=True) as db:
            db.execute("DROP TABLE org_app_form_key")
        prior = self.snapshot()
        def installed(db):
            return org_peer_access.installed(db, "org_app_form_key")
        with self.workspace(separate=True).org_database() as db:
            self.assertFalse(installed(db))
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with first.org_database(write=True) as db:
                self.assertTrue(installed(db))
                raise RuntimeError("abort")
        self.assertEqual(prior, self.snapshot())
        access = SimpleNamespace(permits=lambda _: True)
        with first.org_database(write=True) as db:
            key = org_app_forms.signer(db, access)
            self.assertTrue(key)
        upgraded = self.snapshot()
        self.assertEqual(upgraded[0][0], prior[0][0]+1)
        for write in (False, True):
            with self.workspace(separate=True).org_database(write=write) as db:
                self.assertTrue(org_app_forms.signer(db, access) == key)
        self.assertEqual(upgraded, self.snapshot())

    def test_mail_and_voice_upgrade_keeps_the_team_and_runs_once(self):
        from studio import org_spoken
        first=self.workspace()
        with first.org_database(write=True) as db:
            org_spoken.install(db)
            db.execute("ALTER TABLE org_spoken DROP COLUMN after_event")
            for table in ("org_mail_pool","org_mail_requests"):
                db.execute("DROP TABLE "+table)
            db.execute("UPDATE org_members SET name='Kept name' WHERE id='coordinator'")
        with self.pool.connection() as pg:
            pg.execute("UPDATE studio_workspace SET format=1")
        with self.workspace().org_database() as db:
            self.assertEqual(db.execute("SELECT name FROM org_members WHERE id='coordinator'").fetchone()[0],"Kept name")
            for table in ("org_mail_pool","org_mail_requests"):
                self.assertIsNone(db.execute("SELECT 1 FROM "+table).fetchone())
            self.assertIsNone(db.execute("SELECT after_event FROM org_spoken").fetchone())
        prior=self.snapshot()
        self.workspace()
        self.assertEqual(prior,self.snapshot())

    @seeded_roster.workspace()
    def test_existing_member_starts_regular_work_without_relabelling_history(self):
        from studio import org_store
        actor="africa-workshops"
        with self.workspace().org_database(write=True) as db:
            for trigger in ("mark_simulated_event","mark_simulated_work"):
                db.execute("DROP TRIGGER "+trigger)
            for table in ("org_simulated_events","org_simulated_work","org_reading"):
                db.execute("DROP TABLE "+table)
            old=org_store.event(db,123,actor,"handoff","Prior reading","Keep this old sample.")
        with self.pool.connection() as pg:
            pg.execute("UPDATE studio_workspace SET format=2")
        with self.workspace(separate=True).org_database(write=True) as db:
            self.assertIsNone(org_store.member(db,actor)["reading_project"])
            new=org_store.event(db,456,actor,"handoff","New work","Return to the community.")
        prior=self.snapshot()
        with self.workspace(separate=True).org_database() as db:
            items=[tuple(r) for r in db.execute("""SELECT id,body,id IN (SELECT id FROM org_simulated_events)
                    FROM org_events WHERE member_id=? ORDER BY id""",(actor,))]
            self.assertEqual(items,[(old,"Keep this old sample.",1),(new,"Return to the community.",0)])
        self.assertEqual(prior,self.snapshot())

    def test_simultaneous_start_seeds_one_complete_pending_workspace(self):
        ready = Barrier(4)

        def start(_):
            ready.wait(10)
            return self.workspace()

        with patch.object(pg_workspace, "_bootstrap", wraps=pg_workspace._bootstrap) as seed, \
                ThreadPoolExecutor(max_workers=4) as workers:
            workspaces = list(workers.map(start, range(4)))
        seed.assert_called_once()
        (revision, count, digest), blocks = self.snapshot()
        self.assertEqual(revision, 1)
        self.assertGreater(count, 1)
        self.assertEqual([(i, v) for i, v, _ in blocks], [(i, 1) for i in range(count)])
        image = b"".join(zlib.decompress(payload) for _, _, payload in blocks)
        self.assertEqual(sha256(image).digest(), digest)
        for workspace in workspaces:
            with org_store.database(workspace) as db:
                self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
                self.assertEqual(db.execute("SELECT count(*) FROM org_members").fetchone()[0], 1)
                self.assertTrue(org_founder.pending(db))
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
                self.assertFalse(org_store.settings(db)["enabled"])
                self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
                with self.assertRaises(sqlite3.OperationalError):
                    db.execute("UPDATE org_control SET enabled=1")

    def test_incremental_writes_and_skipped_revisions_reach_a_stale_reader(self):
        reader, writer = self.workspace(), self.workspace(separate=True)
        self.assertEqual(state(reader), (0, 0))
        (_, count, _), initial = self.snapshot()
        with org_store.database(writer, write=True) as db:
            db.execute("UPDATE org_control SET budget=15")
        (revision, _, _), edited = self.snapshot()
        self.assertEqual(revision, 2)
        changed = [i for i, v, _ in edited if v == revision]
        self.assertGreater(len(changed), 0)
        self.assertLess(len(changed), count)
        self.assertEqual(changed, [i for i, _, payload in edited if initial[i][2] != payload])
        with org_store.database(writer, write=True) as db:
            db.execute("UPDATE org_minds SET turns=7 WHERE id='coordinator'")
        (_, count, _), latest = self.snapshot()
        needed = sum(v > 1 for _, v, _ in latest)
        self.assertLess(needed, count)
        with queries() as calls:
            self.assertEqual(state(reader), (15, 7))
        self.assertEqual([n for sql, n in calls if "FROM studio_block" in sql], [needed])
        with patch.object(pg_workspace, "_bootstrap", side_effect=AssertionError("Unexpected new seed")):
            self.assertEqual(state(self.workspace(separate=True)), (15, 7))

    def test_new_blocks_are_loaded_after_growth_and_restart(self):
        reader, writer = self.workspace(), self.workspace()
        state(reader)
        (_, before, _), _ = self.snapshot()
        data = b"synthetic" * pg_workspace.BLOCK
        with org_store.database(writer, write=True) as db:
            db.execute("CREATE TABLE sample(payload BLOB)")
            db.execute("INSERT INTO sample VALUES(?)", (data,))
        (_, after, _), _ = self.snapshot()
        self.assertGreater(after, before)
        for workspace in (reader, self.workspace(separate=True)):
            with org_store.database(workspace) as db:
                self.assertEqual(db.execute("SELECT payload FROM sample").fetchone()[0], data)

    def test_disjoint_writes_from_separate_pools_survive_restart(self):
        first, second = self.workspace(), self.workspace(separate=True)
        with org_store.database(first) as db:
            members = [r[0] for r in db.execute("SELECT id FROM org_minds ORDER BY id LIMIT 6")]
        state(second)
        ready = Barrier(len(members))

        def edit(index):
            ready.wait(10)
            with org_store.database((first, second)[index % 2], write=True) as db:
                db.execute("UPDATE org_minds SET focus=? WHERE id=?", ("task-" + str(index), members[index]))

        with ThreadPoolExecutor(max_workers=len(members)) as workers:
            list(workers.map(edit, range(len(members))))
        self.assertEqual(self.snapshot()[0][0], 1 + len(members))
        with org_store.database(self.workspace(separate=True)) as db:
            saved = dict(db.execute("SELECT id,focus FROM org_minds"))
            self.assertEqual([saved[m] for m in members], [f"task-{i}" for i in range(len(members))])

    def test_local_failure_and_noop_do_not_publish_any_blocks(self):
        workspace = self.workspace()
        before = self.snapshot()
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with org_store.database(workspace, write=True) as db:
                db.execute("UPDATE org_control SET budget=42")
                raise RuntimeError("cancel")
        with org_store.database(workspace, write=True) as db:
            self.assertEqual(org_store.settings(db)["budget"], 0)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(state(self.workspace()), (0, 0))

    def test_reuse_written_bytes_only_after_checking_the_locked_header(self):
        workspace = self.workspace()
        self.assertEqual(state(workspace), (0, 0))
        with queries() as calls:
            with self.pool.connection():
                with org_store.database(workspace, write=True) as db:
                    db.execute("UPDATE org_control SET budget=21")
                self.assertEqual(state(workspace), (21, 0))
            self.assertEqual(state(workspace), (21, 0))
            with org_store.database(workspace, write=True) as db:
                self.assertEqual(org_store.settings(db)["budget"], 21)
        self.assertEqual(len([1 for sql, _ in calls if "FROM studio_workspace" in sql]), 4)
        self.assertFalse(any("FROM studio_block" in sql for sql, _ in calls))
        self.assertEqual(state(self.workspace(separate=True)), (21, 0))

    def test_rolled_back_savepoint_reuses_revision_but_never_wrong_image(self):
        first, other = self.workspace(), self.workspace(separate=True)
        with self.pool.connection() as pg:
            with self.assertRaisesRegex(ValueError, "cancel"):
                with pg.transaction():
                    with org_store.database(first, write=True) as db:
                        db.execute("UPDATE org_control SET budget=28")
                    self.assertEqual(state(first), (28, 0))
                    raise ValueError("cancel")
        with org_store.database(other, write=True) as db:
            db.execute("UPDATE org_control SET budget=59")
        self.assertEqual(state(first), (59, 0))

    def test_outer_rollback_cannot_poison_the_cache_after_two_later_commits(self):
        first, other = self.workspace(), self.workspace(separate=True)
        self.assertEqual(state(first), (0, 0))
        before = self.snapshot()
        with self.assertRaisesRegex(RuntimeError, "cancel"):
            with self.pool.connection():
                with org_store.database(first, write=True) as db:
                    db.execute("UPDATE org_control SET budget=42")
                self.assertEqual(state(first), (42, 0))
                raise RuntimeError("cancel")
        self.assertEqual(self.snapshot(), before)
        # The rejected budget block must not survive as a cached base when
        # the next committed revisions both touch different data.
        for turns in (1, 2):
            with org_store.database(other, write=True) as db:
                db.execute("UPDATE org_minds SET turns=? WHERE id='coordinator'", (turns,))
        self.assertEqual(state(first), (0, 2))
        self.assertEqual(state(self.workspace()), (0, 2))

    def test_overlapping_nested_writers_cannot_commit_an_inconsistent_image(self):
        workspace = self.workspace()
        before = self.snapshot()
        with self.assertRaisesRegex(RuntimeError, "Overlapping"):
            with org_store.database(workspace, write=True) as outer:
                outer.execute("UPDATE org_control SET budget=42")
                with org_store.database(workspace, write=True) as inner:
                    inner.execute("UPDATE org_minds SET turns=18 WHERE id='coordinator'")
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(state(self.workspace()), (0, 0))

    def test_missing_block_stops_cold_load(self):
        state(self.workspace())
        with self.pool.connection() as pg:
            pg.execute("DELETE FROM studio_block WHERE ordinal=1")
        damaged = self.snapshot()
        with self.assertRaisesRegex(RuntimeError, "Missing workspace block"):
            state(self.workspace(separate=True))
        self.assertEqual(self.snapshot(), damaged)

    def test_changed_block_with_valid_compression_stops_cold_load(self):
        state(self.workspace())
        _, blocks = self.snapshot()
        raw = bytearray(zlib.decompress(blocks[1][2]))
        raw[0] ^= 1
        with self.pool.connection() as pg:
            pg.execute("UPDATE studio_block SET payload=%s WHERE ordinal=1", (zlib.compress(raw),))
        damaged = self.snapshot()
        with self.assertRaisesRegex(RuntimeError, "integrity"):
            state(self.workspace(separate=True))
        self.assertEqual(self.snapshot(), damaged)

    def test_repeated_owner_settings_reads_reuse_the_loaded_workspace(self):
        from studio.cloud import Config, Service
        config = Config("https://portal.example.invalid", "test.apps.googleusercontent.com",
                        "owner@example.invalid", (), base64.urlsafe_b64encode(bytes(range(32))).decode(),
                        "",deployment="fixture")
        service = Service(config, self.pool)
        service.swarm.org_api_request = Mock(side_effect=AssertionError("Unexpected provider call"))
        before = self.snapshot()
        with queries() as calls:
            for _ in range(3):
                reply = service.owner_action("settings", {}, None)
                self.assertEqual(reply.status_code, 200)
        self.assertEqual([n for sql, n in calls if "FROM studio_workspace" in sql], [1, 1, 1])
        # Service construction validates the independent founder against the exact image.
        # Subsequent settings reads need only the revision header.
        self.assertEqual([n for sql, n in calls if "FROM studio_block" in sql], [])
        service.swarm.org_api_request.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_concurrent_cold_and_stale_readers_share_only_the_immutable_image(self):
        shared, other = self.workspace(), self.workspace(separate=True)
        with org_store.database(other, write=True) as db:
            db.execute("PRAGMA user_version=0")
        count = self.snapshot()[0][1]

        def concurrent(expected, blocks):
            ready, reading = Barrier(4), Barrier(4)

            def read(_):
                ready.wait(10)
                with org_store.database(shared) as db:
                    reading.wait(10)  # No cache lock during the caller's work.
                    return db, db.execute("PRAGMA user_version").fetchone()[0]

            with queries() as calls, ThreadPoolExecutor(max_workers=4) as pool:
                results = list(pool.map(read, range(4)))
            self.assertEqual([version for _, version in results], [expected]*4)
            self.assertEqual(len({db for db, _ in results}), 4)
            self.assertEqual([n for sql, n in calls if "FROM studio_workspace" in sql], [1]*4)
            self.assertEqual([n for sql, n in calls if "FROM studio_block" in sql], blocks)
            revision, digest, image = shared._cache
            self.assertIsInstance(image, bytes)
            self.assertEqual(digest, sha256(image).digest())
            self.assertEqual(revision, other.revision())

        concurrent(0, [count])
        with org_store.database(other, write=True) as db:
            db.execute("PRAGMA user_version=19")
        concurrent(19, [1])
        concurrent(19, [])

    def test_old_literal_indexes_only_rebuild_for_lexical_search_or_writer(self):
        from studio import org_knowledge as knowledge
        workspace = self.workspace()
        with org_store.database(workspace, write=True) as db:
            def note(title, **options):
                return knowledge.remember(db, sector="engineering", kind="note", title=title,
                    body="Court hearing.", source="Public log", now=1, shared=True, **options)
            literal = note("DA hearing")
            wrong = note("Data availability")
            db.executemany("""INSERT INTO org_notes(sector,kind,title,body,source,shared,
                fingerprint,created_at) VALUES('engineering','note',?,'Archive note','Public log',1,?,1)""",
                ((f"Older reference {i}",f"older-{i}") for i in range(12000)))
            newest = db.execute("SELECT max(id) FROM org_notes").fetchone()[0]
            db.execute("PRAGMA user_version=0")
            db.execute("DELETE FROM org_note_terms WHERE term='da'")
            db.execute("INSERT INTO org_note_terms VALUES('da',?,12)",(wrong,))
        original = self.snapshot()
        with patch.object(knowledge,"_index",wraps=knowledge._index) as rebuild:
            for _ in range(3):
                with org_store.database(workspace) as db:
                    self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],0)
                    self.assertEqual(knowledge.search(db,"",limit=1)[0]["id"],newest)
            rebuild.assert_not_called()
            # Only the actual lexical lookup can rebuild a private clone.
            with org_store.database(workspace) as db:
                self.assertEqual([r["id"] for r in knowledge.search(db,"DA",rank_titles=True)],[literal])
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],0)
            self.assertEqual(rebuild.call_count,12002)
            self.assertEqual(self.snapshot(),original)
            with self.assertRaisesRegex(RuntimeError,"abort"):
                with org_store.database(workspace,write=True) as db:
                    self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
                    raise RuntimeError("abort")
            self.assertEqual(self.snapshot(),original)
            with org_store.database(workspace,write=True) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
            self.assertEqual(self.snapshot()[0][0],original[0][0]+1)
            rebuilt = rebuild.call_count
            with org_store.database(workspace) as db:
                self.assertEqual([r["id"] for r in knowledge.search(db,"DA")],[literal])
            self.assertEqual(rebuild.call_count,rebuilt)

    def test_failed_incremental_load_can_retry_from_the_last_good_image(self):
        shared, other = self.workspace(), self.workspace(separate=True)
        self.assertEqual(state(shared), (0, 0))
        old = shared._cache
        with org_store.database(other, write=True) as db:
            db.execute("UPDATE org_control SET budget=19")
        with patch.object(pg_workspace.zlib, "decompress", side_effect=zlib.error):
            with self.assertRaises(zlib.error):
                state(shared)
        self.assertIs(shared._cache, old)
        self.assertEqual(state(shared), (19, 0))

    def test_partial_last_block_keeps_its_exact_length_on_growth_and_shrink(self):
        # Exercise the block store in a disposable schema. These byte
        # fixtures never go through SQLite.
        workspace = self.workspace()
        size = pg_workspace.BLOCK
        data = b"A" * (size*4)
        with self.pool.connection() as pg:
            version, _, previous = workspace._load(pg, True, False)
            for length in (3*size+7, 3*size+3, size*2, size+1, size+7, size*4, 2):
                current = data[:length]
                pg_workspace._persist(pg, previous, current, version+1)
                actual, digest, saved = workspace._load(pg, True, False)
                self.assertEqual((actual, digest), (version+1, sha256(current).digest()))
                self.assertEqual(saved, current)
                version, previous = actual, current

    def test_revision_poll_reads_one_header_without_blocks_or_writes(self):
        workspace = self.workspace()
        before = self.snapshot()
        expected=workspace.revision()
        with queries() as calls:
            for _ in range(5):
                self.assertEqual(workspace.revision(),expected)
        self.assertEqual(len(calls),5)
        for sql,count in calls:
            self.assertTrue(sql.startswith("SELECT ") and "FROM studio_workspace" in sql)
            self.assertEqual(count,1)
        self.assertEqual(self.snapshot(),before)
