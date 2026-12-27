"""Retained immutable method receipts through current signed-guide source readers."""
from unittest import TestCase

from studio import org_guides, org_knowledge, org_method_cases, org_sessions, org_store as store
from studio.agent_store import digest
from tests import historical_session_fixture as archive, test_native_archived_method_cases as fixture


class Methods(TestCase):
    def setUp(self):
        self.f = fixture.ArchivedMethodCases()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()

    def test_durable_held_out_case_preserves_original_test_and_receipt(self):
        f=self.f
        with store.database(f.workspace) as db:
            cards=f.read_labels(db)
            snapshot=f.snapshot(db)
            briefs=tuple(db.execute("SELECT id,brief,verify FROM org_sessions ORDER BY id"))
            self.assertTrue(f.current(db,f.replay))
            self.assertEqual(cards[0]["method_case"]["prior"],f.base)
            self.assertEqual(cards[0]["method_case"]["fingerprint"],cards[1]["method_case"]["fingerprint"])
        f.cold()
        with store.database(f.workspace) as db:
            self.assertEqual(f.read_labels(db),cards)
            self.assertEqual(f.snapshot(db),snapshot)
            self.assertEqual(tuple(db.execute("SELECT id,brief,verify FROM org_sessions ORDER BY id")),briefs)
            self.assertFalse(db.table_exists("org_quality"))

    def test_withdrawal_after_offer_and_before_send_hold_without_retargeting(self):
        f=self.f
        with store.database(f.workspace,write=True) as db:
            self.assertTrue(f.current(db,f.replay))
            archived=dict(org_method_cases._case(db,f.replay))
            self.assertEqual(archived["artifact"],f.candidate)
            f.g.db=db
            f.g.card("trial_revision",2,summary="New candidate exact guide revision")
            new_pin,_=org_guides.trial_pin(db,f.t.now,f.actor,"guide:1/v:3")
            self.assertNotEqual(new_pin,archived["pin"])
            self.assertFalse(f.current(db,f.replay))
            self.assertTrue(f.current(db,f.baseline))
            self.assertEqual(dict(org_method_cases._case(db,f.replay)),archived)
            f.g.card("withdraw",3)
        f.cold()
        with store.database(f.workspace) as db:
            self.assertFalse(f.current(db,f.replay))
            self.assertTrue(f.current(db,f.independent))
            self.assertEqual(dict(org_method_cases._case(db,f.replay)),archived)
            self.assertEqual(db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],3)

    def test_sample_loses_eligibility_if_any_pinned_control_is_withdrawn(self):
        f=self.f
        with store.database(f.workspace,write=True) as db:
            controls=[archive.seed_completed(db,f.t.now,f.actor,"Exact measured control "+s,title=s)
                      for s in ("Pearl","Topaz","Jade")]
            ids=[note for _,note in controls]
            db.execute("""INSERT INTO org_session_lookups(job,call_id,digest,note_ids)
                VALUES(%s,%s,%s,%s)""",(f.replay,"archived-control-reading",digest(ids),store.compact(ids)))
            row=db.execute("SELECT * FROM org_sessions WHERE id=%s",(f.replay,)).fetchone()
            self.assertEqual(set(org_sessions.references(db,row)),set(ids))
            self.assertTrue(f.current(db,f.replay))
            pinned=dict(org_method_cases._case(db,f.replay))
            self.assertTrue(org_knowledge.withdraw(db,ids[0],now=f.t.now+1))
        f.t.now+=2
        f.cold()
        with store.database(f.workspace) as db:
            self.assertFalse(f.current(db,f.replay))
            self.assertTrue(f.current(db,f.independent))
            self.assertTrue(all(f.current(db,key) for key,_ in controls[1:]))
            self.assertEqual(dict(org_method_cases._case(db,f.replay)),pinned)
            row=db.execute("SELECT * FROM org_sessions WHERE id=%s",(f.replay,)).fetchone()
            self.assertEqual(set(org_sessions.references(db,row)),set(ids))

    def test_unknown_or_cancelled_trial_has_no_substitute_and_keeps_previous_version(self):
        f=self.f
        with store.database(f.workspace,write=True) as db:
            sample,_=archive.seed_completed(db,f.t.now,f.actor,"Archived unconfirmed sample",title="Sample")
            db.execute("UPDATE org_sessions SET cancel=1,state='cancelled',answer='',note=NULL WHERE id=%s",(sample,))
            pin,author=org_guides.trial_pin(db,f.t.now,f.actor,f.candidate)
            db.execute("""INSERT INTO org_method_cases(job,artifact,pin,author,phase,prior,previous,
                family,fingerprint,outcome,review_revision) VALUES(%s,%s,%s,%s,'sample',%s,%s,%s,%s,'unknown',1)""",
                (sample,f.candidate,pin,author,f.base,f.replay,"exact-test-family","exact-fingerprint"))
            old=dict(org_method_cases._case(db,sample))
        f.cold()
        with store.database(f.workspace) as db:
            cards={item["id"]:item for item in org_sessions.cards(db,f.t.now)}
            item=cards[sample]
            self.assertEqual(item["method_case"]["outcome"],"unknown")
            self.assertEqual(item["method_case"]["previous"],f.replay)
            self.assertEqual(item["method_case"]["prior"],f.base)
            self.assertIsNone(item["spent"])
            self.assertFalse(org_method_cases._live(db,sample,f.t.now))
            self.assertTrue(f.current(db,f.baseline))
            self.assertEqual(dict(org_method_cases._case(db,sample)),old)
            self.assertEqual(db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],4)
