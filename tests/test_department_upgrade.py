"""Current native department constraints and recovery, not legacy SQLite upgrades.

Former image-swap/disabled-FK cases map to actual native schema stability,
foreign-key rejection, savepoint/outer rollback and trusted sealed custody.
"""
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from psycopg import IntegrityError, errors

from studio import org_knowledge, org_private_records, org_store as store, pg_workspace
from tests.native_pg_fixture import SOURCES, native_workspace, reopen_workspace
from tests.pg_fixture import pg_pool

NOW=1_800_000_000


def schema(db):
    return (list(map(tuple,db.execute("""SELECT table_name,column_name,data_type,is_nullable
        FROM information_schema.columns WHERE table_schema=current_schema() ORDER BY table_name,ordinal_position"""))),
        list(map(tuple,db.execute("SELECT indexname,indexdef FROM pg_indexes WHERE schemaname=current_schema() ORDER BY indexname"))),
        list(map(tuple,db.execute("SELECT viewname,definition FROM pg_views WHERE schemaname=current_schema() ORDER BY viewname"))),
        list(map(tuple,db.execute("""SELECT t.tgname,pg_get_triggerdef(t.oid) FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
            WHERE c.relnamespace=current_schema()::regnamespace AND NOT t.tgisinternal ORDER BY t.tgname,c.relname"""))))


def rows(db):
    return [list(map(tuple,db.execute(query))) for query in (
        "SELECT * FROM org_members ORDER BY ordinal","SELECT * FROM org_notes ORDER BY id",
        "SELECT * FROM org_authors ORDER BY note_id","SELECT * FROM org_note_terms ORDER BY term,note_id")]


class Departments(TestCase):
    def setUp(self):
        self.path=self.enterContext(native_workspace("demo",now=NOW))

    def cold(self):
        return reopen_workspace(self,self.path)

    def assert_current(self,db):
        self.assertFalse(db.table_exists("studio_block"))
        for name in ("org_members","org_notes"):
            checks=[r[0] for r in db.execute("""SELECT pg_get_constraintdef(oid) FROM pg_constraint
                WHERE conrelid=%s::regclass AND contype='c'""",(name,))]
            self.assertTrue(any("length(sector)" in text and "60" in text for text in checks),checks)

    def test_fresh_and_extended_native_schema_needs_no_rebuild(self):
        with store.database(self.path,write=True) as db:
            self.assert_current(db)
            db.execute("ALTER TABLE org_notes ADD COLUMN future TEXT")
            before=schema(db),rows(db)
        revision=self.path.revision()
        with store.database(self.cold()) as db:
            self.assert_current(db)
            self.assertEqual((schema(db),rows(db)),before)
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
        self.assertEqual(self.path.revision(),revision)

    def test_cold_reopen_preserves_ids_indexes_triggers_and_lexical_cascades(self):
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_members SET ordinal=9001 WHERE id='auxpow'")
            db.execute("CREATE VIEW sector_view AS SELECT id,sector FROM org_members")
            db.execute("""CREATE FUNCTION inspect_member() RETURNS trigger LANGUAGE plpgsql AS $$
                BEGIN PERFORM id FROM org_members WHERE id=NEW.id; RETURN NEW; END $$""")
            db.execute("CREATE TRIGGER inspect_member AFTER UPDATE OF turns ON org_minds FOR EACH ROW EXECUTE FUNCTION inspect_member()")
            db.execute("CREATE INDEX note_size ON org_notes(length(body)) WHERE shared=0")
            who=store.member(db,"auxpow")
            first=store.remember(db,NOW,"owner","personal",who,"note","Review","Original details","Owner")
            last=org_knowledge.supersede(db,first,title="Review",body="New details",source="Owner",now=NOW+1)
            extra=store.remember(db,NOW,"owner","personal",who,"note","Travel","Redwood forest","Owner")
            before=schema(db),rows(db)
        cold=self.cold()
        with store.database(cold,write=True) as db:
            self.assert_current(db)
            self.assertEqual((schema(db),rows(db)),before)
            observed=db.execute("SELECT revision FROM org_peer_positions WHERE actor='auxpow'").fetchone()
            prior=observed[0] if observed else 0
            db.execute("UPDATE org_members SET sector=%s WHERE id='auxpow'",("雪"*60,))
            db.execute("UPDATE org_notes SET sector=%s WHERE id=%s",("雪"*60,last))
            self.assertEqual(db.execute("SELECT sector FROM sector_view WHERE id='auxpow'").fetchone()[0],"雪"*60)
            self.assertEqual(db.execute("SELECT revision FROM org_peer_positions WHERE actor='auxpow'").fetchone()[0],prior+1)
            db.execute("UPDATE org_minds SET turns=turns+1 WHERE id='auxpow'")
            for table,key in (("org_members","auxpow"),("org_notes",first)):
                for invalid in ("","a"*61):
                    with self.assertRaises(IntegrityError),db.transaction():
                        db.execute(f"UPDATE {table} SET sector=%s WHERE id=%s",(invalid,key))
            for change in ("sector='other' WHERE id='coordinator'","parent_id='absent' WHERE id='auxpow'"):
                with self.assertRaises(IntegrityError),db.transaction():
                    db.execute("UPDATE org_members SET "+change)
            org_knowledge.withdraw(db,last,now=NOW+3)
            self.assertFalse(db.execute("SELECT 1 FROM org_note_terms WHERE note_id=%s",(last,)).fetchone())
            db.execute("DELETE FROM org_authors WHERE note_id=%s",(extra,))
            self.assertTrue(db.execute("SELECT 1 FROM org_note_terms WHERE note_id=%s",(extra,)).fetchone())
            db.execute("DELETE FROM org_notes WHERE id=%s",(extra,))
            self.assertFalse(db.execute("SELECT 1 FROM org_note_terms WHERE note_id=%s",(extra,)).fetchone())

    def test_native_foreign_keys_reject_unrelated_orphans_without_changing_existing_rows(self):
        with store.database(self.path,write=True) as db:
            db.execute("CREATE TABLE unrelated(id bigint PRIMARY KEY,parent text REFERENCES org_members(id))")
            db.execute("INSERT INTO unrelated VALUES(1,'auxpow')")
            db.execute("UPDATE org_members SET sector='Packaging' WHERE id='auxpow'")
            before=rows(db)
            with self.assertRaises(IntegrityError),db.transaction():
                db.execute("INSERT INTO unrelated VALUES(2,'gone')")
            self.assertEqual(rows(db),before)
            self.assertEqual(list(map(tuple,db.execute("SELECT * FROM unrelated"))),[(1,"auxpow")])
        with store.database(self.cold()) as db:
            self.assertEqual(store.member(db,"auxpow")["sector"],"Packaging")
            self.assert_current(db)

    def test_native_projection_cannot_write_or_disable_constraints(self):
        before=self.path.revision()
        with self.assertRaises(errors.ReadOnlySqlTransaction),store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            db.execute("UPDATE org_members SET sector='Packaging' WHERE id='auxpow'")
        self.assertEqual(self.path.revision(),before)
        with store.database(self.path,write=True) as db:
            with self.assertRaises(IntegrityError),db.transaction():
                db.execute("UPDATE org_members SET parent_id='gone' WHERE id='auxpow'")

    def test_interrupted_native_ddl_and_domain_edits_roll_back_atomically(self):
        with store.database(self.path) as db:
            before=schema(db),rows(db)
        revision=self.path.revision()
        with self.assertRaises(InterruptedError),store.database(self.path,write=True) as db:
            db.execute("ALTER TABLE org_members ADD COLUMN fixture_extra TEXT")
            db.execute("ALTER TABLE org_notes ADD COLUMN fixture_extra TEXT")
            db.execute("UPDATE org_members SET sector='Packaging' WHERE id='auxpow'")
            raise InterruptedError
        with store.database(self.cold()) as db:
            self.assertEqual((schema(db),rows(db)),before)
        self.assertEqual(self.path.revision(),revision)

    def test_failed_native_reference_savepoint_preserves_caller_edit(self):
        with self.path.pool.connection():
            with store.database(self.path,write=True) as db:
                db.execute("UPDATE org_control SET goal='Earlier edit'")
                before=schema(db),rows(db)
                with self.assertRaises(IntegrityError),db.transaction():
                    db.execute("ALTER TABLE org_notes ADD COLUMN fixture_extra TEXT")
                    db.execute("UPDATE org_members SET parent_id='gone' WHERE id='auxpow'")
                self.assertEqual((schema(db),rows(db)),before)
                self.assertEqual(store.settings(db)["goal"],"Earlier edit")
            with store.database(self.path) as db:
                self.assertEqual(store.settings(db)["goal"],"Earlier edit")
        with store.database(self.cold()) as db:
            self.assertEqual(store.settings(db)["goal"],"Earlier edit")

    def test_failed_native_bootstrap_rolls_back_and_fresh_retry_works(self):
        pool=self.enterContext(pg_pool(shared=True))
        real=pg_workspace._bootstrap
        def fail(db,sources):
            real(db,sources)
            raise InterruptedError
        with patch.object(pg_workspace,"_bootstrap",side_effect=fail),self.assertRaises(InterruptedError):
            pg_workspace.Workspace(pool,SOURCES)
        with pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT to_regclass('studio_workspace'),to_regclass('org_members')").fetchone(),(None,None))
        workspace=pg_workspace.Workspace(pool,SOURCES)
        with store.database(workspace) as db:
            self.assert_current(db)
        self.assertEqual(workspace.revision(),1)

    def test_native_first_write_is_atomic_and_preserves_trusted_sealed_records(self):
        records=org_private_records.Records(AESGCM(bytes(range(32))),namespace="test")
        with store.database(self.path,write=True) as db:
            records.put_note(db,"auxpow","plan",0,"Review","Only this member")
            ciphertext=db.execute("SELECT label,value FROM org_private_records WHERE actor='auxpow'").fetchone()
            self.assertNotIn(b"Only this member",ciphertext[1])
        revision=self.path.revision()
        with self.assertRaises(InterruptedError),store.database(self.path,write=True) as db:
            self.assert_current(db)
            db.execute("UPDATE org_members SET sector='Packaging' WHERE id='auxpow'")
            records.put_note(db,"auxpow","plan",1,"Review","Uncommitted replacement")
            raise InterruptedError
        with store.database(self.cold()) as db:
            self.assertEqual(db.execute("SELECT label,value FROM org_private_records WHERE actor='auxpow'").fetchone(),ciphertext)
            self.assertEqual(records.read_note(db,"auxpow","plan",1),"Only this member")
        self.assertEqual(self.path.revision(),revision)
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_members SET sector='Packaging' WHERE id='auxpow'")
        with store.database(self.cold()) as db:
            self.assert_current(db)
            self.assertEqual(store.member(db,"auxpow")["sector"],"Packaging")
            self.assertEqual(records.read_note(db,"auxpow","plan",1),"Only this member")
        self.assertEqual(self.path.revision(),revision+1)
        with self.path.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT format FROM studio_workspace").fetchone()[0],pg_workspace.FORMAT)
