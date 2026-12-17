"""Explicit recovery of an interrupted study using the hosted worker and a fake provider."""
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_context, cloud_tools, org_dispatch, org_experiments as experiments
from studio import org_learning as studies, org_runtime, org_store as store, organization
from tests import test_org_experiments as agents, test_org_learning as learning


class WorkerLost(BaseException):
    pass


def lost():
    raise WorkerLost()


class ResumeStudy(TestCase):
    def setUp(self):
        self.host=h=agents.HostedStudy()
        self.addCleanup(h.doCleanups)
        h.setUp()
        with store.database(h.path,write=True) as db:
            proposal=learning.with_control(db,h.now,dict(agents.DESIGN,artifact="activity"))
            row=studies.act(db,h.now,"rpc",proposal)
            row=studies.act(db,h.now,"rpc",dict(action="start",id=row["id"],revision=row["revision"],
                                                reviewers=["operations"]))
            studies.act(db,h.now,"owner",dict(action="observe",id=row["id"],revision=row["revision"],
                        numerator=5,denominator=6,source_ref="Second report"))
            h.now=row["end"]
            studies.tick(db,h.now)
            self.card=studies.get(db,h.now,row["id"])
            db.execute("UPDATE org_minds SET next_at=?,review_at=?,last_at=?",(h.now+3*store.DAY,)*2+(h.now,))
            self.assertEqual(experiments.due(db,h.now),{"operations"})

    def step(self):
        return org_runtime.process_one(self.host.swarm,clock=lambda:self.host.now)

    def interrupted(self):
        h=self.host
        h.during=lost
        with self.assertRaises(WorkerLost):
            self.step()
        h.during=None
        h.now+=org_runtime.LEASE+1
        h.restart()
        with store.database(h.path) as db:
            held,=org_dispatch.held(db,h.now)
            self.assertEqual(held["member_id"],"operations")
            key=held["turn_id"]
            return dict(action="resume_turn",request_id=f"resume-{key}",turn_id=key,
                        version=store.settings(db)["version"],confirm_spend=True)

    def resume(self,request):
        return organization.act(self.host.swarm,request,now=self.host.now)

    def stop(self):
        with store.database(self.host.path,write=True) as db:
            studies.act(db,self.host.now,"owner",dict(action="stop_study",id=self.card["id"],
                        revision=self.card["revision"],reason="The trial ended early."))

    def test_exact_review_only_after_confirmation_and_restart(self):
        h=self.host
        request=self.interrupted()
        self.assertFalse(self.step())
        with self.assertRaises(ValueError):
            self.resume(dict(request,confirm_spend=False))
        self.assertFalse(self.step())
        receipt=self.resume(request)
        h.restart()
        self.assertEqual(receipt,self.resume(request))
        with self.assertRaises(store.Conflict):
            self.resume(dict(request,request_id="another"))
        with store.database(h.path) as db:
            self.assertEqual(org_runtime.allowance(db,h.now)["calls"],1)
            self.assertEqual(experiments.due(db,h.now),{"operations"})
            self.assertFalse(org_dispatch.held(db,h.now))
        h.pick=lambda *_:agents.GOOD
        self.assertTrue(self.step())
        first,again=h.snapshots
        self.assertEqual(first["task"],again["task"])
        self.assertEqual(again["task"]["step"],"review")
        self.assertEqual(receipt,self.resume(request))
        with store.database(h.path) as db:
            row=studies.get(db,h.now,self.card["id"])
            self.assertEqual([r["actor"] for r in row["reviewers"]],["operations"])
            self.assertEqual(experiments.due(db,h.now),{"rpc"})
            self.assertEqual([tuple(r) for r in db.execute("SELECT status,charged FROM org_turns ORDER BY id")],
                             [("expired",1),("completed",1)])

    def test_replacement_counts_towards_member_limit_until_original_expires(self):
        h=self.host
        start=h.now
        self.resume(self.interrupted())
        second=self.interrupted()
        self.resume(second)
        self.assertFalse(self.step())
        with store.database(h.path) as db:
            self.assertFalse(experiments.due(db,start+store.DAY-1))
            self.assertEqual(experiments.due(db,start+store.DAY),{"operations"})
            ordinary=agents.packet(db,h.now,"operations")[0]
            self.assertNotIn("task",ordinary.get("experiments",{}))

    def test_workspace_can_fill_during_preparation_of_a_routine_turn(self):
        h=self.host
        self.resume(self.interrupted())
        with store.database(h.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=? WHERE id='operations'",(h.now,))
        def fill():
            with store.database(h.path,write=True) as db:
                actors=db.execute("""SELECT id FROM org_members WHERE active AND id!='operations'
                    ORDER BY id LIMIT ?""",(experiments.PER_WORKSPACE-1,)).fetchall()
                for actor, in actors:
                    studies.act(db,h.now,actor,dict(agents.DESIGN,subject="Comparison for "+actor))
                    ctx=agents.packet(db,h.now,actor)[0]
                    experiments.sent(db,store.member(db,actor),h.now,ctx)
        h.before=fill
        self.assertTrue(self.step())
        with store.database(h.path) as db:
            self.assertEqual(org_runtime.allowance(db,h.now)["calls"],1)
            self.assertFalse(experiments.due(db,h.now))
            self.assertIn("operations",experiments.due(db,h.now+store.DAY))
            self.assertFalse(studies.get(db,h.now,self.card["id"])["reviewers"])

    def test_reserve_still_applies_and_resume_does_not_reset_agenda(self):
        h=self.host
        request=self.interrupted()
        with store.database(h.path,write=True) as db:
            db.execute("UPDATE org_control SET reserve=budget")
            agenda=store.member(db,"operations")["next_at"]
        self.resume(request)
        self.assertFalse(self.step())
        with store.database(h.path) as db:
            self.assertEqual(org_runtime.allowance(db,h.now)["calls"],1)
            self.assertEqual(store.member(db,"operations")["next_at"],agenda)

    def test_closed_study_before_confirmation(self):
        request=self.interrupted()
        self.stop()
        self.resume(request)
        self.assertFalse(self.step())

    def test_reassigned_review_keeps_the_new_revision_and_reviewer(self):
        h=self.host
        request=self.interrupted()
        with store.database(h.path,write=True) as db:
            row=studies.act(db,h.now,"coordinator",dict(action="resolve",id=self.card["id"],
                            revision=self.card["revision"],reviewers=["auxpow"],reason="Independent check."))
        self.resume(request)
        with store.database(h.path) as db:
            self.assertEqual(experiments.due(db,h.now),{"auxpow"})
        h.pick=lambda *_:agents.GOOD
        self.assertTrue(self.step())
        self.assertEqual(h.snapshots[-1]["task"]["revision"],row["revision"])
        self.assertEqual(h.moves,[("auxpow","review",h.now)])

    def test_unrelated_lost_reply_does_not_restore_a_deferred_review(self):
        h=self.host
        self.assertTrue(self.step()) # The member deliberately deferred the review.
        h.now+=600
        with store.database(h.path,write=True) as db:
            store.event(db,h.now,"owner","message","Question","What is your role?",
                        peer="operations",notify=True)
        request=self.interrupted()
        self.resume(request)
        with store.database(h.path) as db:
            self.assertFalse(experiments.due(db,h.now))
            self.assertFalse(studies.get(db,h.now,self.card["id"])["reviewers"])

    def test_earlier_workspace_does_not_guess_the_invitation(self):
        h=self.host
        request=self.interrupted()
        with store.database(h.path,write=True) as db:
            db.execute("DROP TABLE org_study_turns")
        self.resume(request)
        self.assertFalse(self.step())
        with store.database(h.path) as db:
            self.assertFalse(org_dispatch.held(db,h.now))
            self.assertFalse(experiments.due(db,h.now))

    def test_withdrawal_between_resume_and_send(self):
        h=self.host
        self.resume(self.interrupted())
        h.before=self.stop
        self.assertTrue(self.step())
        with store.database(h.path) as db:
            self.assertEqual(org_runtime.allowance(db,h.now)["calls"],1)
            self.assertFalse(experiments.due(db,h.now))
            self.assertFalse(studies.get(db,h.now,self.card["id"])["reviewers"])

    def test_eligibility_must_be_current_at_resume(self):
        h=self.host
        request=self.interrupted()
        with store.database(h.path,write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES('operations')")
        self.resume(request)
        with store.database(h.path,write=True) as db:
            db.execute("DELETE FROM org_reading WHERE member_id='operations'")
            self.assertFalse(experiments.due(db,h.now))

    def test_paid_search_transfers_assignment_to_held_answer(self):
        h=self.host
        h.swarm.org_cloud_engineering=True
        def search(*args,before_send,**kw):
            if "continuation" in kw:
                lost()
            before_send()
            return cloud_tools.Search("onboarding","review_query",[]),(20,10)
        h.swarm.org_api_request.side_effect=search
        with patch.object(cloud_context,"available",return_value=True):
            request=self.interrupted()
        self.assertEqual(request["turn_id"],2)
        self.resume(request)
        h.pick=lambda *_:agents.GOOD
        self.assertTrue(self.step())
        with store.database(h.path) as db:
            self.assertEqual(studies.get(db,h.now,self.card["id"])["reviewers"][0]["actor"],"operations")
            self.assertEqual([tuple(r) for r in db.execute("SELECT status,charged FROM org_turns ORDER BY id")],
                             [("completed",1),("expired",0),("completed",1)])
