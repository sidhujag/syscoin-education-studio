"""Disposable sessions and real manager outcomes. No provider or new work scheduled."""
from copy import deepcopy
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_agents, cloud_sessions, cloud_turn, organization
from studio import org_lineage, org_method_cases, org_quality, org_sessions, org_store as store
from tests import test_org_guide_methods as guides, test_org_quality as q


BASE="guide:1/v:1"
TRIAL="guide:1/v:2"


class Methods(TestCase):
    def setUp(self):
        self.g=g=guides.GuideMethods()
        self.addCleanup(g.doCleanups)
        g.setUp()
        self.db=db=g.db
        g.adopt(1)
        self.enterContext(patch.object(q,"NOW",g.t.now))
        self.f=q.Quality()
        self.f.boss=store.member(db,q.AUTHOR)["parent_id"]
        db.execute("UPDATE org_control SET enabled=0")
        organization._configure(db,store.settings(db),"start",dict(budget=96,reserve=0,
            concurrency=4,_deployment="local",_ceiling=4),None,q.NOW,hosted_model=q.ASTRA)
        self.f.configure(db,q.ASTRA)

    def offer(self,actor=q.AUTHOR):
        return self.f.offer(self.db,actor)

    def choices(self):
        return {r["method"]:r for r in self.offer()[0].get("method_choices",())}

    def task(self,method=BASE,subject="Amber",**changes):
        targets=deepcopy(q.TARGETS)
        targets[-1].update(subject=subject,accept="yes")
        return {**q.TASK,"title":"Word counts method support","method":method,"targets":targets,
                "verify":q.CRITERION.replace("Amber",subject),**changes}

    def send(self,method=BASE,subject="Amber",**changes):
        # In production these assignments are separate decisions. Keep failed
        # synthetic launches from occupying the next case's assignment slot.
        self.db.execute("SAVEPOINT method_fixture")
        try:
            return self.f.launch(self.db,choice=self.task(method,subject,**changes),
                assignment=dict(required=["Red","Blue","Green",subject],criterion=q.CRITERION.replace("Amber",subject)))
        except ValueError:
            self.db.execute("ROLLBACK TO method_fixture")
            raise
        finally:
            self.db.execute("RELEASE method_fixture")

    def answer(self,job,label="success",subject="Amber",*,revise=False):
        text=q.REPORT.replace("Amber",subject)
        evidence=deepcopy(q.EVIDENCE)
        evidence[-1]["quote"]=evidence[-1]["quote"].replace("Amber",subject)
        if label!="negative":
            proof=f"{subject} v10 returned a documented word count."
            text=text.replace("[4 no] "+subject+" v9 reports this operation unsupported.","[4 yes] "+proof)
            evidence[-1].update(disposition="yes",quote=proof)
        self.f.finish(self.db,job,answer=text,evaluated=label!="unknown")
        if label=="unknown":
            self.assertEqual(self.f.review(self.db,q.vote(job,evidence=evidence)),"pending")
        verdict="revise" if revise else "met" if label=="success" else "uncertain"
        vote=q.vote(job,outcome=verdict,route="helpers" if revise else "",cents=15 if revise else 0,
                    evidence=evidence if label!="unknown" else [],complete=label=="success")
        self.assertEqual(self.f.review(self.db,vote),verdict)
        self.assertEqual(org_method_cases._case(self.db,job)["outcome"],label)
        q.NOW+=5

    def revise(self):
        previous=self.send()
        self.answer(previous,"negative",revise=True)
        self.g.t.now=q.NOW
        self.g.card("trial_revision",1,summary="Cross-check the client version.")
        self.assertEqual(self.choices()[TRIAL],dict(method=TRIAL,prior=BASE,phase="replay",followup=previous))
        return previous

    def replay(self):
        return self.send(TRIAL,followup=self.revise(),cents=15,brief="Check the version table.")

    def controls(self,subjects):
        for subject in subjects:
            self.answer(self.send(BASE,subject),subject=subject)

    def test_durable_held_out_case_replay_original_test_and_receipt_without_new_tools(self):
        job=self.replay()
        db=self.db
        db.commit()
        swarm=SimpleNamespace(db_path=self.g.t.path,org_api_request=lambda:None,model_provider="api",
                              org_api_model=q.ASTRA,org_deployment="local",org_parallelism=4,org_shutdown=Event())
        # True cold claim through a separate connection on the same offline store.
        entry=cloud_sessions._claim(swarm,lambda:q.NOW)
        self.assertEqual(entry["id"],job)
        self.assertTrue(cloud_sessions._begin(SimpleNamespace(swarm=swarm),entry,lambda:q.NOW))
        plan=cloud_agents.plan(entry)
        self.assertIn(q.BRIEF,plan["input"])
        self.assertIn("Cross-check",plan["input"])
        self.assertNotIn("client.example",plan["input"])
        self.assertNotIn("Cross-check",entry["outcome"]["input"])
        self.assertEqual(entry["outcome"]["max_iterations"],1)
        self.assertEqual(plan["spend_control"],{"limit":15})
        self.assertEqual(plan["agent"]["tools"],cloud_agents.plan(dict(entry,brief=q.BRIEF))["agent"]["tools"])
        proof="Amber v10 returned a documented word count."
        text=q.REPORT.replace("[4 no] "+q.EVIDENCE[-1]["quote"],"[4 yes] "+proof)
        receipt=q.observed(text,session_id="sample",targets=entry["targets"])
        cloud_sessions._record(swarm,entry,replace(receipt,assessment=q.passed("sample")),lambda:q.NOW+1)
        decision=q.vote(job)
        decision["evidence"][-1].update(disposition="yes",quote=proof)
        self.assertEqual(self.f.review(db,decision),"met")
        jobs=org_sessions.cards(db,q.NOW+5)
        new,old=[j["method_case"] for j in jobs]
        self.assertEqual((new["phase"],new["previous"],new["prior"],new["artifact"]),("replay",old["job"],BASE,TRIAL))
        self.assertEqual((old["outcome"],new["outcome"],jobs[0]["spent"]),("negative","success",7))
        self.assertEqual(new["fingerprint"],old["fingerprint"])
        self.assertEqual(db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],2)

    def test_sample_after_distinct_controls_stops_at_verified_regression(self):
        replay=self.replay()
        self.answer(replay)
        self.controls(["Pearl","Topaz","Topaz"])
        self.assertNotIn(TRIAL,self.choices())
        self.controls(["Jade"])
        self.assertEqual(self.choices()[TRIAL]["replay"],replay)
        with self.assertRaises(store.Conflict):
            self.send(TRIAL,"Topaz",verify="The same subject, rephrased.")
        with self.assertRaises(store.Conflict):
            self.send(TRIAL,"Ruby",kind="review")
        job=self.send(TRIAL,"Ruby")
        self.answer(job,"negative","Ruby")
        self.controls(["Opal","Quartz","Talc"])
        self.assertEqual(list(self.choices()),[BASE])
        self.assertEqual(self.g.lookup()[0]["revision"],1)

    def test_two_trial_limit_deferral_and_expiry(self):
        self.answer(self.replay())
        self.controls(["Pearl","Topaz","Jade"])
        self.assertIn(TRIAL,self.choices())
        with patch.object(q,"NOW",q.NOW+14*store.DAY):
            self.assertNotIn(TRIAL,self.choices())
        self.answer(self.send(TRIAL,"Ambergris"),subject="Ambergris")
        self.assertNotIn(TRIAL,self.choices())
        self.controls(["Opal","Quartz","Talc"])
        self.answer(self.send(TRIAL,"Rubellite"),subject="Rubellite")
        self.controls(["Moonstone","Chalcedony","Chrysoprase"])
        self.assertNotIn(TRIAL,self.choices())

    def test_unknown_cannot_open_trial_or_grant_a_second_attempt(self):
        self.answer(self.replay(),"unknown")
        self.controls(["Pearl","Topaz","Jade"])
        self.assertEqual(list(self.choices()),[BASE])
        self.assertEqual(self.g.lookup()[0]["revision"],1)

    def test_deferred_plain_and_unrelated_requests_no_author_or_cross_team_selection(self):
        for member in ("auxpow","marketing","coordinator"):
            self.assertNotIn("method_choices",self.offer(member)[0])
        with self.assertRaises(store.Conflict):
            self.send(BASE,title="Unrelated question")
        plain=self.send("")
        self.assertIsNone(org_method_cases._case(self.db,plain))
        self.f.finish(self.db,plain)

    def test_method_requires_prior_scored_miss_and_unchanged_mandate(self):
        self.answer(self.send(),"unknown",revise=True)
        self.g.t.now=q.NOW
        self.g.card("trial_revision",1)
        self.assertNotIn(TRIAL,self.choices())
        previous=self.send()
        self.answer(previous,"negative",revise=True)
        self.assertNotIn(TRIAL,self.choices())  # The revised guide predates this failure.
        self.g.t.now=q.NOW
        self.g.card("trial_revision",2)
        for changes in (dict(cents=16),dict(followup=0),dict(verify="An easier test")):
            with self.assertRaises(store.Conflict):
                self.send("guide:1/v:3",**dict(dict(cents=15,followup=previous),**changes))

    def test_same_second_replay_uses_guide_revision_at_review_commit(self):
        job=self.send()
        self.f.finish(self.db,job,answer=q.REPORT)
        context=self.offer(self.f.boss)[0]
        self.g.t.now=q.NOW+3
        self.g.card("trial_revision",1)
        self.db.commit()
        vote=q.vote(job,outcome="revise",route="helpers",cents=15,complete=False)
        self.assertEqual(org_quality.review(self.db,store.member(self.db,self.f.boss),
                                           self.g.t.now,context,vote),"revise")
        self.db.commit()
        q.NOW+=5
        with store.database(self.g.t.path) as cold:
            offer=self.f.offer(cold,q.AUTHOR)[0]
            self.assertEqual([item["method"] for item in offer["method_choices"]],[BASE])
        task=self.task(TRIAL,followup=job,cents=15)
        held=cloud_turn.stage(self.db,store.member(self.db,q.AUTHOR),99,q.NOW,offer,dict(task=task))
        self.assertIn("No task started",held.detail)
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],1)
        # Version 3 was published after the vote, still in that same second.
        self.g.card("trial_revision",2)
        self.db.commit()
        replay=self.send("guide:1/v:3",followup=job,cents=15)
        self.assertEqual(org_method_cases._case(self.db,replay)["phase"],"replay")

    def test_existing_unscored_case_records_revision_when_scored(self):
        job=self.send()
        self.db.execute("ALTER TABLE org_method_cases DROP COLUMN review_revision")
        self.answer(job,"negative",revise=True)
        self.db.commit()
        self.g.t.now=self.db.execute("SELECT reviewed FROM org_quality WHERE job=?",(job,)).fetchone()[0]
        self.g.card("trial_revision",1)
        self.db.commit()
        self.assertEqual(self.choices()[TRIAL]["followup"],job)

    def test_legacy_miss_requires_unambiguous_order(self):
        job=self.send()
        self.answer(job,"negative",revise=True)
        self.db.execute("ALTER TABLE org_method_cases DROP COLUMN review_revision")
        self.g.t.now=self.db.execute("SELECT reviewed FROM org_quality WHERE job=?",(job,)).fetchone()[0]
        self.g.card("trial_revision",1)
        self.db.commit()
        self.assertNotIn(TRIAL,self.choices())
        self.g.t.now+=1
        self.g.card("trial_revision",2)
        self.assertEqual(self.choices()["guide:1/v:3"]["followup"],job)

    def test_withdrawal_after_offer_and_before_send_hold_without_retargeting(self):
        previous=self.revise()
        ctx,_=self.offer()
        self.g.card("trial_revision",2)
        who=store.member(self.db,q.AUTHOR)
        task=self.task(TRIAL,followup=previous,cents=15)
        held=cloud_turn.stage(self.db,who,99,q.NOW,ctx,dict(task=task))
        self.assertIn("No task started",held.detail)
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],1)
        job=self.send("guide:1/v:3",followup=previous,cents=15)
        row=dict(self.db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone())
        self.g.card("withdraw",3)
        self.assertFalse(org_sessions.sources_current(self.db,row,q.NOW,org_lineage.Inputs()))
        org_method_cases.attach(self.db,row,q.NOW)
        self.assertTrue(row["cancel"])
        self.assertNotIn("Optional untrusted",row["brief"])

    def test_sample_loses_eligibility_if_any_pinned_control_is_withdrawn(self):
        from studio import org_knowledge
        self.answer(self.replay())
        self.controls(["Pearl","Topaz","Jade"])
        control=self.choices()[TRIAL]["controls"][0]
        sample=self.send(TRIAL,"Ruby")
        row=self.db.execute("SELECT * FROM org_sessions WHERE id=?",(sample,)).fetchone()
        note=self.db.execute("SELECT note FROM org_sessions WHERE id=?",(control,)).fetchone()[0]
        self.assertIn(note,org_sessions.references(self.db,row))
        self.assertTrue(org_sessions.sources_current(self.db,row,q.NOW,org_lineage.Inputs()))
        org_knowledge.withdraw(self.db,note,now=q.NOW+1)
        self.assertFalse(org_sessions.sources_current(self.db,row,q.NOW+1,org_lineage.Inputs()))

    def test_author_cannot_certify_replay_after_role_change(self):
        previous=self.revise()
        who=store.member(self.db,q.AUTHOR)
        context,_=self.offer()
        self.db.execute("UPDATE org_members SET parent_id='auxpow' WHERE id=?",(q.AUTHOR,))
        held=cloud_turn.stage(self.db,who,99,q.NOW,context,dict(task=self.task(TRIAL,followup=previous,cents=15)))
        self.assertEqual(held.state,"held")
        self.assertFalse(self.choices())

    def test_unknown_or_cancelled_trial_has_no_substitute_and_keeps_previous_version(self):
        self.answer(self.replay())
        self.controls(["Pearl","Topaz","Jade"])
        sample=self.send(TRIAL,"Ruby")
        self.db.execute("UPDATE org_sessions SET cancel=1,state='cancelled' WHERE id=?",(sample,))
        self.controls(["Opal","Quartz","Talc"])
        self.assertEqual(list(self.choices()),[BASE])
        item=next(c for c in org_sessions.cards(self.db,q.NOW) if c["id"]==sample)
        self.assertEqual(item["method_case"]["outcome"],"unknown")
        self.assertIsNone(item["spent"])
