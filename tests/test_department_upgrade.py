"""Local files and format-3 workspace blocks with the two shipped sector checks."""
from tests import seeded_roster
from contextlib import closing
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from studio import org_coordination, org_departments, org_knowledge, org_peer_access
from studio import org_private_records, org_roster, org_store as store, pg_workspace
from tests.independent_fixtures import _Pool, _Workspace


NOW = 1_800_000_000
CURRENT = "CHECK(length(sector) BETWEEN 1 AND 60)"
MEMBERS = "CHECK(sector IN ('studio','engineering','marketing','community','developers'))"
NOTES = "CHECK (sector IN ('studio','engineering','developers','marketing','community'))"


def tables(db):
    return dict(db.execute("""SELECT name,sql FROM sqlite_master
        WHERE type='table' AND name IN ('org_members','org_notes')"""))


def objects(db):
    return dict(db.execute("""SELECT name,sql FROM sqlite_master
        WHERE type IN ('view','trigger','index') AND sql IS NOT NULL"""))


class Departments(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "office.sqlite"

    def old(self, *, members=MEMBERS, notes=NOTES):
        with patch.object(org_roster, "SCHEMA", org_roster.SCHEMA.replace(CURRENT, members)), \
             patch.object(org_knowledge, "SCHEMA", org_knowledge.SCHEMA.replace(CURRENT, notes)), \
             patch.object(org_departments, "upgrade"):
            seeded_roster.init(self.path, NOW)
        with store.database(self.path) as db:
            self.assertIn(members, tables(db)["org_members"])
            self.assertIn(notes, tables(db)["org_notes"])

    def assert_current(self, db):
        for sql in tables(db).values():
            self.assertIn(CURRENT, sql)
        self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_fresh_and_extended_schemas_need_no_rebuild_or_reference_scan(self):
        seeded_roster.init(self.path, NOW)
        with store.database(self.path, write=True) as db:
            self.assert_current(db)
            db.execute("ALTER TABLE org_notes ADD COLUMN future TEXT")
            before = db.serialize()
            trace = []
            db.set_trace_callback(trace.append)
            org_departments.upgrade(db)
            db.set_trace_callback(None)
            self.assertTrue(all(query.startswith("SELECT") for query in trace))
            self.assertEqual(db.serialize(), before)

    def test_reopen_preserves_ids_indexes_triggers_and_cascades(self):
        self.old()
        with store.database(self.path, write=True) as db:
            db.execute("UPDATE org_members SET rowid=9001 WHERE id='auxpow'")
            org_peer_access.install(db)
            db.execute("CREATE VIEW sector_view AS SELECT id,sector FROM org_members")
            db.execute("""CREATE TRIGGER inspect_member AFTER UPDATE OF turns ON org_minds
                BEGIN SELECT id FROM org_members WHERE id=NEW.id; END""")
            db.execute("CREATE INDEX note_size ON org_notes(length(body)) WHERE shared=0")
            first = store.remember(db, NOW, "owner", "personal", store.member(db, "auxpow"),
                                   "note", "Review", "Original details", "Owner")
            org_knowledge.supersede(db, first, title="Review", body="New details", source="Owner", now=NOW+1)
            last = db.execute("SELECT superseded_by FROM org_notes WHERE id=?", (first,)).fetchone()[0]
            extra = store.remember(db, NOW, "owner", "personal", store.member(db, "auxpow"),
                                   "note", "Travel", "Redwood forest", "Owner")
            db.execute("INSERT INTO org_latest_recall VALUES('auxpow',1,'note',?,'','','')", (last,))
            schema = objects(db)
            queries = ["SELECT rowid,* FROM org_members ORDER BY rowid", "SELECT * FROM org_notes ORDER BY id",
                       "SELECT * FROM org_authors ORDER BY note_id", "SELECT * FROM org_note_terms ORDER BY term,note_id"]
            rows = [db.execute(query).fetchall() for query in queries]
        seeded_roster.init(self.path, NOW+2)
        with store.database(self.path, write=True) as db:
            self.assert_current(db)
            self.assertEqual(schema, objects(db))
            self.assertEqual(rows, [db.execute(query).fetchall() for query in queries])
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            self.assertFalse(db.execute("SELECT * FROM org_peer_positions").fetchall())
            db.execute("UPDATE org_members SET sector=? WHERE id='auxpow'", ("雪"*60,))
            db.execute("UPDATE org_notes SET sector=? WHERE id=?", ("雪"*60, last))
            self.assertEqual(db.execute("SELECT sector FROM sector_view WHERE id='auxpow'").fetchone()[0], "雪"*60)
            self.assertEqual(db.execute("SELECT revision FROM org_peer_positions WHERE actor='auxpow'").fetchone()[0], 1)
            for table, key in (("org_members", "auxpow"), ("org_notes", first)):
                for invalid in ("", "a"*61):
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(f"UPDATE {table} SET sector=? WHERE id=?", (invalid, key))
            for update in ("sector='engineering' WHERE id='marketing'", "sector='other' WHERE id='coordinator'",
                           "parent_id='absent' WHERE id='auxpow'"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute("UPDATE org_members SET "+update)
            db.execute("UPDATE org_notes SET withdrawn_at=? WHERE id=?", (NOW+3, last))
            self.assertFalse(db.execute("SELECT * FROM org_latest_recall").fetchall())
            db.execute("DELETE FROM org_authors WHERE note_id=?", (extra,))
            self.assertTrue(db.execute("SELECT 1 FROM org_note_terms WHERE note_id=?", (extra,)).fetchone())
            db.execute("DELETE FROM org_notes WHERE id=?", (extra,))
            self.assertFalse(db.execute("SELECT 1 FROM org_note_terms WHERE note_id=?", (extra,)).fetchone())

    def test_only_remaining_check_is_upgraded_and_existing_orphans_survive(self):
        self.old(members=CURRENT)
        with closing(store.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("PRAGMA legacy_alter_table=ON")
            db.execute("""CREATE TABLE unrelated(id PRIMARY KEY, parent REFERENCES org_members(id))
                          WITHOUT ROWID""")
            db.execute("INSERT INTO unrelated VALUES(1,'gone'),(2,'gone')")
            db.execute("UPDATE org_members SET sector='Packaging' WHERE id='auxpow'")
            before = db.execute("PRAGMA foreign_key_check").fetchall()
            self.assertEqual(len(before), 2)
            with patch.object(org_departments, "_rebuild", wraps=org_departments._rebuild) as rebuild:
                org_departments.upgrade(db)
                self.assertEqual([call.args[1] for call in rebuild.call_args_list], ["org_notes"])
            self.assertEqual(db.execute("PRAGMA legacy_alter_table").fetchone()[0], 1)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), before)
            self.assertEqual(store.member(db, "auxpow")["sector"], "Packaging")
            self.assert_current(db)

    def test_foreign_keys_must_be_off_before_entering_transaction(self):
        self.old()
        with store.database(self.path, write=True) as db:
            before = db.serialize()
            with self.assertRaises(RuntimeError):
                org_departments.upgrade(db)
            self.assertEqual(db.serialize(), before)

    def test_failure_during_second_swap_restores_original_image(self):
        self.old()
        dropped = []

        def interrupt(action, table, *unused):
            if action == sqlite3.SQLITE_DROP_TABLE:
                dropped.append(table)
                if len(dropped) == 2:
                    return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        with closing(store.connect(self.path)) as db:
            db.execute("PRAGMA foreign_keys=OFF")
            before = db.serialize()
            db.set_authorizer(interrupt)
            with self.assertRaises(sqlite3.DatabaseError):
                org_departments.upgrade(db)
            db.set_authorizer(None)
            self.assertCountEqual(dropped, ["org_members", "org_notes"])
            self.assertFalse(db.in_transaction)
            self.assertEqual(db.serialize(), before)
            org_departments.upgrade(db)
            self.assert_current(db)

    def test_new_orphan_aborts_both_rebuilds_without_rolling_back_caller(self):
        self.old()
        rebuild = org_departments._rebuild

        def damaged(db, table, sql):
            rebuild(db, table, sql)
            if table == "org_members":
                db.execute("UPDATE org_members SET parent_id='gone' WHERE id='auxpow'")

        with closing(store.connect(self.path)) as db, db:
            db.execute("PRAGMA foreign_keys=OFF")
            db.execute("PRAGMA legacy_alter_table=OFF")
            db.execute("UPDATE org_control SET goal='Earlier edit'")
            before = tables(db), objects(db)
            with patch.object(org_departments, "_rebuild", damaged), self.assertRaisesRegex(RuntimeError, "references"):
                org_departments.upgrade(db)
            self.assertTrue(db.in_transaction)
            self.assertEqual(db.execute("PRAGMA legacy_alter_table").fetchone()[0], 0)
            self.assertEqual((tables(db), objects(db)), before)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            self.assertEqual(store.settings(db)["goal"], "Earlier edit")
            org_departments.upgrade(db)
            self.assert_current(db)

    def test_later_local_failure_rolls_back_entire_upgrade(self):
        self.old()
        before = self.path.read_bytes()
        with patch.object(org_coordination, "upgrade", side_effect=InterruptedError), self.assertRaises(InterruptedError):
            seeded_roster.init(self.path, NOW+1)
        self.assertEqual(self.path.read_bytes(), before)
        seeded_roster.init(self.path, NOW+2)
        with store.database(self.path) as db:
            self.assert_current(db)

    def test_format_three_first_write_is_atomic_and_preserves_sealed_records(self):
        self.old()
        records = org_private_records.Records(AESGCM(bytes(range(32))), namespace="test")
        with store.database(self.path, write=True) as db:
            records.put_note(db, "auxpow", "plan", 0, "Review", "Only this member")
        image = self.path.read_bytes()
        self.assertNotIn(b"Only this member", image)
        pool = _Pool(workspace_image=image)
        self.addCleanup(pool.db.close)
        work = _Workspace(pool)
        with store.database(work) as db:
            self.assertEqual(db.serialize(), image)
        with self.assertRaises(InterruptedError), store.database(work, write=True) as db:
            self.assert_current(db)
            db.execute("UPDATE org_members SET sector='Packaging' WHERE id='auxpow'")
            raise InterruptedError
        with store.database(_Workspace(pool)) as db:
            self.assertEqual(db.serialize(), image)
        self.assertEqual(work.revision(), 1)
        with store.database(work, write=True) as db:
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            db.execute("UPDATE org_members SET sector='Packaging' WHERE id='auxpow'")
        self.assertEqual(work.revision(), 2)
        with store.database(_Workspace(pool), write=True) as db:
            self.assert_current(db)
            self.assertEqual(store.member(db, "auxpow")["sector"], "Packaging")
            self.assertEqual(records.read_note(db, "auxpow", "plan", 1), "Only this member")
        self.assertEqual(work.revision(), 2)
        self.assertEqual(pool.db.execute("SELECT format FROM studio_workspace").fetchone()[0], 3)
