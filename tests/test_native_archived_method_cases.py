"""Current native read paths of immutable archived method case receipts."""
from unittest import TestCase

from studio import org_activity, org_guides, org_knowledge, org_lineage
from studio import org_method_cases, org_sessions, org_store as store
from tests import historical_session_fixture as archive, test_org_guide_methods as fixture
from tests.native_pg_fixture import reopen_workspace


class ArchivedMethodCases(TestCase):
    def setUp(self):
        self.g=fixture.GuideMethods()
        self.addCleanup(self.g.doCleanups)
        self.g.setUp()
        self.t=self.g.t
        self.g.adopt(1)
        self.g.card("trial_revision",1,summary="Candidate exact guide revision")
        self.base="guide:1/v:1"
        self.candidate="guide:1/v:2"
        db=self.g.db
        self.actor="rpc"
        self.author="auxpow"
        self.independent,self.independent_note=archive.seed_completed(
            db,self.t.now,self.actor,"Independent retained result",title="Independent")
        self.baseline,self.baseline_note=archive.seed_completed(
            db,self.t.now,self.actor,"Prior measured result",title="Earlier baseline")
        self.replay,self.replay_note=archive.seed_completed(
            db,self.t.now,self.actor,"Candidate measured result",title="Candidate replay")
        for artifact in (self.base,self.candidate):
            pin,author=org_guides.trial_pin(db,self.t.now,self.actor,artifact)
            self.assertEqual(author,self.author)
            self.assertNotEqual(author,store.member(db,self.actor)["parent_id"])
            self.assertTrue(pin)
        # Test-only immutable archive schema; no old stage/quality/admission.
        # Precisely the receipt columns consumed by the retained readers.
        db.execute("""CREATE TABLE org_method_cases(
            job BIGINT PRIMARY KEY REFERENCES org_sessions(id), artifact TEXT NOT NULL, pin TEXT NOT NULL,
            author TEXT NOT NULL, phase TEXT NOT NULL, prior TEXT NOT NULL, previous BIGINT REFERENCES org_sessions(id),
            family TEXT NOT NULL, fingerprint TEXT NOT NULL, outcome TEXT NOT NULL,
            review_revision BIGINT)""")
        self.labels={}
        for key,artifact,phase,previous,outcome in (
                (self.baseline,self.base,"baseline",None,"negative"),
                (self.replay,self.candidate,"replay",self.baseline,"success")):
            pin,author=org_guides.trial_pin(db,self.t.now,self.actor,artifact)
            db.execute("""INSERT INTO org_method_cases(job,artifact,pin,author,phase,prior,previous,
                family,fingerprint,outcome,review_revision) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (key,artifact,pin,author,phase,self.base,previous,"exact-test-family","exact-fingerprint",outcome,1))
            self.labels[key]=dict(job=key,artifact=artifact,phase=phase,prior=self.base,previous=previous,
                                  fingerprint="exact-fingerprint",outcome=outcome)
        self.t.finish_write()
        self.workspace=self.t.path

    def cold(self):
        previous=self.workspace
        self.workspace=reopen_workspace(self,previous)
        previous.pool.close()

    def current(self,db,key):
        row=db.execute("SELECT * FROM org_sessions WHERE id=%s",(key,)).fetchone()
        return org_sessions.sources_current(db,row,self.t.now,org_lineage.Inputs())

    def snapshot(self,db):
        return (
            tuple(tuple(r) for r in db.execute("SELECT * FROM org_method_cases ORDER BY job")),
            tuple(tuple(r) for r in db.execute("SELECT id,state,answer,note,event_id FROM org_sessions ORDER BY id")),
            tuple(tuple(r) for r in db.execute("SELECT relname,relkind FROM pg_class WHERE relnamespace=current_schema()::regnamespace ORDER BY relname")),
            db.execute("SELECT revision FROM studio_workspace").fetchone()[0])

    def read_labels(self,db):
        cards=org_sessions.cards(db,self.t.now)
        self.assertEqual([c["id"] for c in cards],[self.replay,self.baseline,self.independent])
        self.assertEqual({c["id"]:c["method_case"] for c in cards if "method_case" in c},self.labels)
        self.assertNotIn("method_case",cards[-1])
        # Duplicate exact caller IDs still label both supplied cards, unrelated
        # and missing IDs cannot acquire a label.
        selected=[dict(id=self.replay),dict(id=self.replay),dict(id=self.independent),dict(id=999999)]
        org_method_cases.details(db,selected)
        self.assertEqual(selected[:2],[dict(id=self.replay,method_case=self.labels[self.replay])]*2)
        self.assertTrue(all("method_case" not in c for c in selected[2:]))
        self.assertEqual(org_method_cases._case(db,self.replay)["previous"],self.baseline)
        self.assertIsNone(org_method_cases._case(db,self.independent))
        return cards

    def test_exact_labels_and_current_guide_prior_receipt_cold_then_withdrawn(self):
        with store.database(self.workspace) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            snapshot=self.snapshot(db)
            cards=self.read_labels(db)
            self.assertTrue(self.current(db,self.baseline))
            self.assertTrue(self.current(db,self.replay))
            self.assertTrue(self.current(db,self.independent))
            self.assertEqual(self.snapshot(db),snapshot)
        self.cold()
        with store.database(self.workspace) as db:
            self.assertEqual(self.read_labels(db),cards)
            self.assertTrue(self.current(db,self.replay))
            self.assertEqual(self.snapshot(db),snapshot)
        with store.database(self.workspace,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,self.baseline_note,now=self.t.now+1))
        self.t.now+=2
        self.cold()
        with store.database(self.workspace) as db:
            self.assertFalse(self.current(db,self.replay))
            self.assertTrue(self.current(db,self.independent))
            with self.assertRaises(store.Conflict):
                org_activity.detail(db,self.t.now,f"session:{self.replay}")
            self.assertEqual(self.snapshot(db)[:2],snapshot[:2])
            self.assertFalse(db.table_exists("org_quality"))

    def test_current_guide_withdrawal_holds_exact_archive_not_unrelated(self):
        with store.database(self.workspace) as db:
            self.assertTrue(self.current(db,self.replay))
            snapshot=self.snapshot(db)
        with store.database(self.workspace,write=True) as db:
            self.g.db=db
            self.g.card("withdraw",2)
        self.cold()
        with store.database(self.workspace) as db:
            self.assertFalse(self.current(db,self.replay))
            self.assertFalse(self.current(db,self.baseline))
            self.assertTrue(self.current(db,self.independent))
            self.assertEqual(self.snapshot(db)[:2],snapshot[:2])
            self.assertFalse(db.table_exists("org_quality"))

    def test_guide_author_and_current_supervisor_never_validate_own_pin(self):
        with store.database(self.workspace) as db:
            job=db.execute("SELECT * FROM org_sessions WHERE id=%s",(self.replay,)).fetchone()
            self.assertTrue(org_method_cases.current(db,job,self.t.now,org_lineage.Inputs()))
            forged=dict(job,actor=self.author)
            self.assertFalse(org_method_cases.current(db,forged,self.t.now,org_lineage.Inputs()))
        with store.database(self.workspace,write=True) as db:
            db.execute("UPDATE org_members SET parent_id=%s WHERE id=%s",(self.author,self.actor))
        self.cold()
        with store.database(self.workspace) as db:
            self.assertFalse(self.current(db,self.replay))
            self.assertTrue(self.current(db,self.independent))
