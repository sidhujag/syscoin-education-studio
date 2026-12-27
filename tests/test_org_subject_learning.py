"""Explicit study evidence, current recommendations and cold query-only workspaces."""
from unittest import TestCase

from studio import org_experiments as experiments, org_learning as studies, org_store as store
from studio import org_study_evidence as pins
from tests import test_org_learning as fixtures, test_org_study_evidence as prior
from tests.native_pg_fixture import reopen_workspace, restart_community


class OwnerSubjects(TestCase):
    def setUp(self):
        self.f=f=fixtures.Learning()
        self.addCleanup(f.doCleanups)
        f.setUp()
        studies.install(f.db)

    def learn(self,subject,count=8,share=True):
        f=self.f
        f.now+=store.DAY
        row=f.verify(f.due(subject=subject,sample=dict(numerator=count)))
        return f.call(row,"decide",decision="adopt" if row["meets_threshold"] else "reject",
                      reason="Checked both windows.",lesson=subject+" result.",share=share)

    def cold(self,read):
        f=self.f
        f.finish_write()
        previous=f.path
        f.path=reopen_workspace(self,previous)
        previous.pool.close()
        try:
            with store.database(f.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                return read(db)
        finally:
            f.start_write()

    def test_exact_older_negative_remains_readable_without_starting_a_trial(self):
        f=self.f
        loss=self.learn("Account recovery",1)
        for subject in ("Prompts","Badges","Recovery alerts","Billing"):
            self.learn(subject)
        def read(db):
            report=studies.get(db,f.now,loss["id"],"engineering")
            self.assertEqual((report["id"],report["decision"],report["verified"]),(loss["id"],"reject",True))
            self.assertEqual((report["stop_rule"],report["minimum"]),(loss["stop_rule"],10))
            self.assertEqual((report["baseline"]["numerator"],report["observed"]["numerator"],
                              report["observed"]["denominator"]),(4,1,10))
            lessons=studies.lessons(db,f.now,actor="engineering",limit=20)
            item=next(r for r in lessons if r["id"]==loss["id"])
            self.assertNotIn(fixtures.SAMPLE["source_ref"],str(lessons))
            self.assertEqual(item["receipt"],loss["receipt"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_studies").fetchone()[0],10)
        self.cold(read)
        f.call(loss,"stop_study","owner",reason="Recheck observations.")
        self.assertNotIn(loss["id"],[r["id"] for r in studies.lessons(f.db,f.now,actor="engineering",limit=20)])
        self.assertTrue(studies.get(f.db,f.now,loss["id"],"engineering")["withdrawn"])

    def test_same_subject_repeated_by_a_second_member_requires_a_new_result(self):
        f=self.f
        first=self.learn("Settings labels",6)
        control=next(c for c in pins.controls(f.db,f.now,"operations") if c["baseline_ref"]==f"study:{first['id']}")
        design=dict(fixtures.DESIGN,action="propose",subject=first["subject"],method=first["method"],
                    artifact=first["artifact"],minimum=first["minimum"],tools=first["tools"],cases=first["cases"],
                    baseline=control["baseline"],baseline_ref=control["baseline_ref"],prior_id=first["id"],
                    stop_rule=first["stop_rule"],threshold=first["threshold"])
        row=studies.act(f.db,f.now,"operations",design)
        self.assertEqual((row["reused_from"],row["verified"]),(first["id"],False))
        running=f.call(row,"start","operations")
        f.observe(running,numerator=2,source_ref="Second sample")
        f.now=running["end"]
        result=f.call(f.verify(f.read(running)),"decide","operations",decision="reject",share=True,
                      reason="The repeat fell below baseline.",lesson="Try another approach.")
        self.assertTrue(experiments._retired(f.db,f.now,first))
        self.assertEqual(studies.lessons(f.db,f.now,actor="rpc")[0]["id"],result["id"])
        self.learn("Another project")
        fresh=self.cold(lambda db:studies.get(db,f.now,result["id"],"operations"))
        self.assertEqual((fresh["id"],fresh["decision"]),(result["id"],"reject"))
        self.assertEqual((fresh["baseline"]["numerator"],fresh["observed"]["numerator"]),(6,2))
        self.assertNotEqual(fresh["receipt"],first["receipt"])

    def test_cold_readers_choose_distinct_exact_evidence_without_starting_work(self):
        first=self.learn("Analytics exports",1)
        second=self.learn("Exports",7)
        self.learn("Separate screen")
        def read(db):
            for member,study in (("engineering",first),("operations",second),("rpc",first)):
                self.assertEqual(studies.get(db,self.f.now,study["id"],member)["receipt"],study["receipt"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_studies").fetchone()[0],6)
        self.cold(read)

    def test_private_findings_do_not_enter_shared_lessons(self):
        hidden=self.learn("Private naming",share=False)
        other=self.learn("Independent project")
        lessons=self.cold(lambda db:studies.lessons(db,self.f.now,actor="engineering",limit=20))
        self.assertNotIn(hidden["subject"],str(lessons))
        self.assertIn(other["subject"],str(lessons))
        self.assertNotIn(hidden["lesson"],str(lessons))

    def test_private_repeat_retires_recommendation_but_preserves_study_history(self):
        f=self.f
        first=self.learn("Settings labels",6)
        current=lambda db:studies.lessons(db,f.now,actor="engineering",limit=20)
        self.assertIn(first["id"],[r["id"] for r in self.cold(current)])
        control=next(c for c in pins.controls(f.db,f.now,"operations") if c["baseline_ref"]==f"study:{first['id']}")
        row=f.propose("operations",subject=first["subject"],prior_id=first["id"],
                      baseline_ref=control["baseline_ref"],baseline=control["baseline"])
        running=f.call(row,"start","operations")
        f.observe(running,numerator=2,source_ref="Second sample")
        f.now=running["end"]
        result=f.call(f.verify(f.read(running)),"decide","operations",decision="revise",share=False,
                      reason="Private check failed.",lesson="Private revision.")
        self.assertEqual(result["reused_from"],first["id"])
        self.assertTrue(experiments._retired(f.db,f.now,first))
        self.assertNotIn(first["id"],[r["id"] for r in self.cold(current)])
        self.assertNotIn(result["lesson"],str(self.cold(current)))
        self.assertNotIn(result["reason"],str(self.cold(current)))
        history=self.cold(lambda db:studies.get(db,f.now,first["id"],"engineering"))
        self.assertEqual(history["receipt"],first["receipt"])
        self.assertEqual(history["lesson"],first["lesson"])
        f.call(result,"stop_study","owner",reason="Withdraw the repeat.")
        self.assertIn(first["id"],[r["id"] for r in self.cold(current)])

    def test_temporary_reader_role_cannot_read_or_act_on_exact_study(self):
        result=self.learn("Invoice totals")
        self.assertEqual(self.cold(lambda db:studies.get(db,self.f.now,result["id"],"rpc"))["receipt"],result["receipt"])
        self.f.db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
        with self.assertRaises(PermissionError):
            studies.get(self.f.db,self.f.now,result["id"],"rpc")
        with self.assertRaises(PermissionError):
            studies.act(self.f.db,self.f.now,"rpc",dict(action="challenge",id=result["id"],
                        revision=result["revision"],reason="Check the evidence."))


class CommunitySubjects(TestCase):
    def test_independent_controls_with_the_same_kind_and_metric(self):
        old=prior.Succession()
        self.addCleanup(old.doCleanups)
        old.setUp()
        f=old.f
        unrelated=f.invite(f.b)
        old.trial.period(f.viewers[:6],unrelated,completions=4,resolved=4,returns=3)
        f.now+=7*store.DAY
        sibling=f.invite(f.b,baseline=old.control)
        for viewer in f.viewers[1:8]:
            f.now+=1
            separate=f.invite(viewer,baseline=unrelated)
        restart_community(self,f)
        with store.database(f.path,write=True) as db:
            origin=studies.get(db,f.now,old.original["id"],old.successor)
            self.assertEqual((origin["observed"]["numerator"],origin["observed"]["denominator"]),(5,6))
            self.assertEqual((origin["baseline"]["numerator"],origin["baseline"]["denominator"]),(2,6))
            self.assertNotIn("Private name",str(studies.lessons(db,f.now,actor=old.successor,limit=20)))
            with self.assertRaises(store.Conflict):
                studies.act(db,f.now,old.successor,prior.repeat_design(origin,separate))
            repeated=studies.act(db,f.now,old.successor,prior.repeat_design(origin,sibling))
            self.assertEqual(repeated["reused_from"],origin["id"])
            self.assertEqual(repeated["baseline_subject"],old.control)
            self.assertFalse(repeated["verified"])
