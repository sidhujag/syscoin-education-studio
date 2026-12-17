"""Synthetic observations, private worker packets and cold, query-only workspaces."""
from unittest import TestCase

from studio import model, org_experiments as experiments, org_learning as studies, org_runtime, org_store as store
from tests import test_org_experiments as agents, test_org_learning as fixtures, test_org_study_evidence as prior


class OwnerSubjects(TestCase):
    def setUp(self):
        self.f=f=fixtures.Learning()
        self.addCleanup(f.doCleanups)
        f.setUp()
        experiments.install(f.db)
        f.db.execute("UPDATE org_control SET enabled=1,budget=96")

    def learn(self,subject,count=8,share=True):
        f=self.f
        f.now+=store.DAY
        row=f.verify(f.due(subject=subject,sample=dict(numerator=count)))
        return f.call(row,"decide",decision="adopt" if row["meets_threshold"] else "reject",
                      reason="Checked both windows.",lesson=subject+" result.",share=share)

    def cold(self,actor="engineering",**fields):
        f=self.f
        f.db.commit()
        store.init(f.path,f.now)
        with store.database(f.path) as db:
            db.execute("PRAGMA query_only=ON")
            context,schema,_=agents.packet(db,f.now,actor,**fields)
            self.assertTrue(experiments.current(db,f.now+60,context))
            return context,schema

    def test_named_negative_outranks_newer_reports_without_requiring_a_trial(self):
        f=self.f
        loss=self.learn("Account recovery",1)
        for subject in ("Prompts","Badges","Recovery alerts","Billing"):
            self.learn(subject)
        prompt=[dict(body="What did the study on ACCOUNT RECOVERY show?")]
        ctx,schema=self.cold(messages=prompt,shared_outcome=dict(priority="Test one quickstart"))
        info=ctx["experiments"]
        item,=info["lessons"]
        self.assertEqual((item["id"],item["decision"],item["verified"]),(loss["id"],"reject",True))
        self.assertEqual((item["stop_rule"],item["minimum"]),(loss["stop_rule"],10))
        self.assertEqual(item["observed"],dict(numerator=1,denominator=10,missing=0))
        self.assertEqual(info["owner_controls"][0]["baseline_ref"],f"study:{loss['id']}")
        self.assertIn("Account recovery",ctx["shared_outcome"]["priority"])
        self.assertIn("4/10 → 1/10",info["measure"])
        self.assertNotIn(fixtures.SAMPLE["source_ref"],str(ctx))
        self.assertTrue(model._matches(dict(study="none"),schema))
        self.assertIsNone(experiments.apply(f.db,store.member(f.db,"engineering"),f.now,ctx,dict(study="none")))
        self.assertEqual(experiments.due(f.db,f.now),set())
        targeted=self.cold(messages=[dict(body=f"Show study #{loss['id']}.")])[0]["experiments"]
        self.assertEqual(targeted["requested"]["stop_rule"],loss["stop_rule"])
        self.assertNotIn("can_propose",targeted)
        f.call(loss,"stop_study","owner",reason="Recheck observations.")
        self.assertFalse(experiments.current(f.db,f.now,ctx))
        reloaded=self.cold(messages=prompt)[0]
        self.assertNotIn(loss["lesson"],str(reloaded))
        self.assertNotIn("4/10 → 1/10",str(reloaded))

    def test_same_subject_repeated_by_a_second_member_requires_a_new_result(self):
        f=self.f
        first=self.learn("Settings labels",6)
        focus=dict(id="operations",focus="Check the Settings labels again.")
        measured=dict(priority="Review the experiment",measure="Existing observation")
        ctx,_=self.cold("operations",you=focus,shared_outcome=dict(measured))
        self.assertEqual(ctx["shared_outcome"],measured)
        self.assertIn("Settings labels",ctx["experiments"]["objective"])
        control=ctx["experiments"]["owner_controls"][0]
        design=dict(agents.DESIGN,subject=first["subject"],method=first["method"],artifact=first["artifact"],
                    minimum=first["minimum"],tools=first["tools"],cases=first["cases"],
                    baseline=control["baseline"],baseline_ref=control["baseline_ref"],prior_id=first["id"],
                    stop_rule=first["stop_rule"],threshold=first["threshold"])
        worker=store.member(f.db,"operations")
        self.assertIn("recorded",experiments.apply(f.db,worker,f.now,ctx,dict(study=design)))
        row=studies.view(f.db,f.now)[0]
        self.assertEqual((row["reused_from"],row["verified"]),(first["id"],False))
        running=f.call(row,"start","operations")
        f.observe(running,numerator=2,source_ref="Second sample")
        f.now=running["end"]
        result=f.call(f.verify(f.read(running)),"decide","operations",decision="reject",share=True,
                      reason="The repeat fell below baseline.",lesson="Try another approach.")
        self.assertFalse(experiments.current(f.db,f.now,ctx))
        earlier,_=self.cold("rpc")
        self.assertEqual(earlier["experiments"]["lessons"][0]["id"],result["id"])
        self.learn("Another project")
        fresh,_=self.cold("operations",you=focus)
        item,=fresh["experiments"]["lessons"]
        self.assertEqual((item["id"],item["decision"]),(result["id"],"reject"))
        self.assertIn("6/10 → 2/10",fresh["experiments"]["measure"])
        self.assertNotEqual(item["receipt"],first["receipt"])

    def test_cold_hosted_turns_choose_different_evidence_without_starting_work(self):
        first=self.learn("Analytics exports",1)
        second=self.learn("Exports",7)
        self.learn("Separate screen")
        self.f.db.commit()
        h=agents.HostedStudy()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.path,h.now=self.f.path,self.f.now
        for member,study in (("engineering",first),("operations",second),("rpc",first)):
            h.restart()
            with store.database(h.path,write=True) as db:
                store.event(db,h.now,"owner","message","Question",f"What did the study on {study['subject']} show?",
                            peer=member,notify=True)
            self.assertTrue(org_runtime.process_one(h.swarm,clock=lambda:h.now))
            self.assertEqual(h.snapshots[-1]["lessons"][0]["receipt"],study["receipt"])
            h.now+=400
        with store.database(h.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns WHERE status='completed'").fetchone()[0],3)
            self.assertEqual(db.execute("SELECT count(*) FROM org_studies").fetchone()[0],6)
            self.assertFalse(experiments.due(db,h.now))

    def test_private_and_unrelated_findings_cannot_set_another_members_objective(self):
        hidden=self.learn("Private naming",share=False)
        other=self.learn("Independent project")
        ctx,_=self.cold(messages=[dict(body="Check the Private naming study.")])
        self.assertNotIn(hidden["subject"],str(ctx["experiments"]))
        self.assertNotIn(other["subject"],ctx["experiments"]["objective"])
        self.assertNotIn(other["subject"],ctx["experiments"]["measure"])

    def test_private_repeat_supersedes_named_recommendation_but_preserves_study_history(self):
        f=self.f
        first=self.learn("Settings labels",6)
        messages=[dict(body="What did the study on Settings labels show?")]
        prior=self.cold("engineering",messages=messages)[0]
        self.assertEqual(prior["experiments"]["lessons"][0]["id"],first["id"])
        numbered=[dict(body=f"Show study #{first['id']}.")]
        by_number=self.cold("engineering",messages=numbered)[0]
        self.assertIn("method kept",by_number["experiments"]["objective"])
        control=prior["experiments"]["owner_controls"][0]
        row=f.propose("operations",subject=first["subject"],prior_id=first["id"],
                      baseline_ref=control["baseline_ref"],baseline=control["baseline"])
        running=f.call(row,"start","operations")
        f.observe(running,numerator=2,source_ref="Second sample")
        f.now=running["end"]
        result=f.call(f.verify(f.read(running)),"decide","operations",decision="revise",share=False,
                      reason="Private check failed.",lesson="Private revision.")
        self.assertEqual(result["reused_from"],first["id"])
        self.assertFalse(experiments.current(f.db,f.now,prior))
        self.assertFalse(experiments.current(f.db,f.now,by_number))
        ctx=self.cold("engineering",messages=messages,shared_outcome=dict(priority="Test one quickstart"))[0]
        self.assertNotIn("lessons",ctx["experiments"])
        self.assertNotIn("method kept",ctx["shared_outcome"]["priority"])
        self.assertNotIn(result["lesson"],str(ctx))
        self.assertNotIn(result["reason"],str(ctx))
        history=self.cold("engineering",messages=numbered,shared_outcome=dict(priority="Test one quickstart"))[0]
        self.assertEqual(history["experiments"]["requested"]["lesson"],first["lesson"])
        self.assertTrue(history["experiments"]["requested"]["historical"])
        self.assertNotIn("method kept",history["shared_outcome"]["priority"])
        self.assertNotIn(result["lesson"],str(history))
        f.call(result,"stop_study","owner",reason="Withdraw the repeat.")
        self.assertFalse(experiments.current(f.db,f.now,history))
        fresh=self.cold("engineering",messages=messages)[0]
        self.assertEqual(fresh["experiments"]["lessons"][0]["id"],first["id"])

    def test_temporary_reader_role_loses_the_offered_finding(self):
        self.learn("Invoice totals")
        ctx,_=self.cold("rpc")
        self.assertIn("Invoice totals",ctx["experiments"]["objective"])
        self.f.db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
        self.assertFalse(experiments.current(self.f.db,self.f.now,ctx))
        self.assertNotIn("experiments",agents.packet(self.f.db,self.f.now,"rpc")[0])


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
        store.init(f.path,f.now)
        query=lambda key: [dict(body=f"Which study of onboarding_completion applies to {key}?")]
        with store.database(f.path,write=True) as db:
            ctx,schema,_=agents.packet(db,f.now,old.successor,messages=query(sibling))
            other=agents.packet(db,f.now,old.successor,messages=query(separate))[0]["experiments"]
            self.assertNotIn("methods",other)
            self.assertNotIn("lessons",other)
            info=ctx["experiments"]
            basis=info["lessons"][0]
            self.assertEqual((basis["id"],basis["subjects"]),(old.original["id"],[sibling]))
            self.assertEqual((basis["observed"]["numerator"],basis["observed"]["denominator"]),(5,6))
            self.assertIn("2/6 → 5/6",info["measure"])
            self.assertNotIn("Private name",str(info))
            self.assertTrue(all(m["subjects"]==[sibling] for m in info["methods"]))
            who=store.member(db,old.successor)
            repeat=dict(action="reuse",prior_id=basis["id"],subject=sibling,budget_micros=None)
            self.assertTrue(model._matches(dict(study=repeat),schema))
            self.assertIsInstance(experiments.apply(db,who,f.now,ctx,
                dict(study=dict(repeat,subject=separate))),store.Held)
            original=old.original
            copy={k:original[k] for k in ("method","minimum","threshold","stop_rule","tools","cases",
                "title","hypothesis","source","artifact","consequential","metric")}
            with self.assertRaises(store.Conflict):
                studies.act(db,f.now,old.successor,dict(copy,action="propose",prior_id=basis["id"],subject=separate))
            self.assertIn("proposed",experiments.apply(db,who,f.now,ctx,dict(study=repeat)))
            self.assertEqual(studies.view(db,f.now)[0]["reused_from"],basis["id"])
