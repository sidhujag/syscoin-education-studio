"""Disposable sessions and real manager outcomes. No provider or new work scheduled."""
from tests import historical_session_fixture as historical_sessions
from copy import deepcopy
import json
from dataclasses import replace
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import org_capacity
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
        org_capacity.start(db,4,q.NOW,deployment="local",ceiling=4)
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

    def test_durable_held_out_case_preserves_original_test_and_receipt(self):
        job=self.replay()
        row=dict(self.db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone())
        org_method_cases.attach(self.db,row,q.NOW)
        stored=self.db.execute("SELECT plan FROM org_task_outcomes WHERE job=?",(job,)).fetchone()[0]
        self.assertEqual(json.loads(stored)["max_iterations"],1)
        self.assertIn("Cross-check",row["brief"])
        self.assertNotIn("Cross-check",stored)
        self.answer(job)
        jobs=org_sessions.cards(self.db,q.NOW+5)
        new,old=[j["method_case"] for j in jobs]
        self.assertEqual((new["phase"],new["previous"],new["prior"],new["artifact"]),
                         ("replay",old["job"],BASE,TRIAL))
        self.assertEqual((old["outcome"],new["outcome"]),("negative","success"))
        self.assertEqual(new["fingerprint"],old["fingerprint"])
        self.db.commit()
        with store.database(self.g.t.path) as cold:
            self.assertEqual(org_sessions.cards(cold,q.NOW+5),jobs)

    def test_withdrawal_after_offer_and_before_send_hold_without_retargeting(self):
        previous=self.revise()
        ctx,_=self.offer()
        self.g.card("trial_revision",2)
        who=store.member(self.db,q.AUTHOR)
        task=self.task(TRIAL,followup=previous,cents=15)
        with self.assertRaises(store.Conflict):
            historical_sessions.stage(self.db,who,99,q.NOW,ctx,task)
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
