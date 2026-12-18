"""Independent participants exchange messages but cannot run a hosted build."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, cloud_source, org_arrival_mail, org_arrivals, org_builder
from studio import org_coding, org_formation, org_initiative, org_projects, org_runtime, org_store as store
from studio.agent import Agent
from tests import test_org_ci_followup as ci, test_org_initiative as fixture
from tests.test_org_formation import current, place


class AssignedEngineer(TestCase):
    def setUp(self):
        # Uses the hosted approval and worker with synthetic checkout, CI and
        # provider. The fixture refuses sockets, DNS and subprocesses.
        self.followup = ci.Followup()
        self.addCleanup(self.followup.doCleanups)
        self.followup.setUp()
        self.team = self.followup.setup
        self.f = self.team.f
        self.f.update("""UPDATE org_members SET active=0,retired_at=?
            WHERE sector='engineering' AND id!='engineering'""",self.f.now)

    def independent(self, *, leader=False):
        client = Agent.create(self.f.path.parent/"visitor","Visiting engineer")
        now = self.f.now
        with store.database(self.f.path,write=True) as db:
            invitation = org_arrivals.invite(db,now)
            profile = dict(name=client.name, role="Issue analyst", region="Global",
                           qualifications="I check decimal rounding.", introduction="I compare test results.")
            agent_arrival.join(client,invitation,profile,lambda request:org_arrivals.exchange(db,now,request))
            packet = org_formation.packet(db,"",now)
            ref = packet["applications"][0]["application"]
            if leader:
                choice = place(ref,"founder","engineering","manager")
            else:
                lead, = [r["manager"] for r in packet["leads"] if r["sector"]=="engineering"]
                choice = place(ref,lead,"engineering")
            result = org_formation.apply(db,"",now,dict(placements=[choice]))
            actor = result["members"][0]["member"]
            self.assertIn(actor,org_arrival_mail.external(db))
            return actor

    def issue(self, **options):
        self.team.owner_issue(description="Keep all eight decimals.", **options)
        return self.team.job()

    def test_signed_visitor_does_not_displace_hosted_lead(self):
        self.independent()
        self.assertEqual(self.issue()["engineer_id"],"engineering")
        self.team.reopen()
        self.team.build(draft="")
        self.assertEqual(self.team.job()["status"],"ready")
        self.assertEqual(tuple(self.f.one("SELECT member_id,charged FROM org_turns")),("engineering",1))

    def test_only_independent_engineer_refuses_before_assignment(self):
        self.f.update("UPDATE org_members SET active=0,retired_at=? WHERE id='engineering'",self.f.now)
        self.independent(leader=True)
        with self.assertRaisesRegex(ValueError,"hosted worker"):
            self.issue()
        for table in ("org_cases","org_coding","org_turns"):
            self.assertFalse(self.f.rows("SELECT 1 FROM "+table))

    def test_prior_queued_selection_is_stale_before_checkout_and_can_be_reassigned(self):
        visitor = self.independent()
        # Persist the old selector's choice, then cold-start the current worker.
        with patch.object(org_coding,"_engineer",return_value=visitor):
            old = self.issue()
        self.team.reopen()
        with patch.object(cloud_source,"checkout") as checkout:
            self.assertFalse(org_builder.process(self.f.swarm,lambda:self.f.now+1))
            checkout.assert_not_called()
        self.assertEqual(self.team.job()["status"],"stale")
        self.assertFalse(self.f.rows("SELECT 1 FROM org_turns"))
        self.f.request.assert_not_called()
        fresh = self.issue(case_id=old["case_id"],revision=old["revision"],previous_job_id=old["id"])
        self.assertEqual(fresh["engineer_id"],"engineering")

    def test_changed_worker_after_claim_cannot_open_a_paid_turn(self):
        visitor = self.independent()
        self.issue()
        with store.database(self.f.path,write=True) as db:
            claim = org_builder._claim(db,self.f.swarm,self.f.now)
        assignment = org_builder.Assignment(self.f.swarm,lambda:self.f.now,*claim)
        self.f.update("UPDATE org_coding SET engineer_id=?",visitor)
        with self.assertRaises(org_runtime.Interrupted):
            assignment.ask({}, {}, "Check the issue.")
        self.assertFalse(self.f.rows("SELECT 1 FROM org_turns"))
        self.f.request.assert_not_called()

    def test_preserves_staff_priority_and_separate_reviewer(self):
        visitor = self.independent()
        self.f.update("UPDATE org_members SET active=1,retired_at=NULL WHERE id='engineering-tools'")
        with store.database(self.f.path) as db:
            self.assertEqual(org_coding._engineer(db,visitor),"engineering-tools")
            self.assertEqual(org_coding._engineer(db,visitor,"engineering-tools"),"engineering")

    def test_only_mailbox_manager_offers_no_private_review(self):
        self.f.update("UPDATE org_members SET active=0,retired_at=? WHERE id='engineering'",self.f.now)
        outside = self.independent(leader=True)
        self.f.update("UPDATE org_members SET active=1,retired_at=NULL,parent_id=? WHERE id='rpc'",outside)
        self.team.reopen()
        self.assertFalse([t for t in self.team.board()["targets"] if t.get("initiative")])
        self.assertEqual(self.issue()["engineer_id"],"rpc")

    def test_mailbox_staff_cannot_build_for_the_only_reviewer(self):
        self.independent()
        self.team.reopen()
        self.assertFalse([t for t in self.team.board()["targets"] if t.get("initiative")])
        self.f.request.assert_not_called()
        self.assertEqual(self.issue()["engineer_id"],"engineering")

    def enable_builder(self, builder="rpc"):
        self.f.update("UPDATE org_members SET active=1,retired_at=NULL,parent_id='engineering' WHERE id=?",builder)

    def marketing_grant(self, builder="rpc"):
        self.independent()
        self.enable_builder(builder)
        self.team.decide(dict(self.team.permission(),actor="marketing"))
        self.team.wake("marketing")

    def invitation(self):
        return dict(action="invite",id=0,title="Clarity check",body="Which term needs an example?",
                    lead_id="rpc",status="")

    def invite_reader(self):
        with store.database(self.f.path,write=True) as db:
            org_projects.apply(db,store.member(db,"engineering"),self.f.now,self.invitation())
            self.assertTrue(store.member(db,"rpc")["reading_project"])

    def test_simultaneous_invitation_and_review_cannot_assign_a_reader(self):
        self.marketing_grant()
        self.assertTrue(self.f.tick(repo_change=fixture.PROPOSE))
        self.assertTrue(self.f.tick(after=10,project=self.invitation(),repo_change=fixture.APPROVE))
        self.team.reopen()
        with store.database(self.f.path) as db:
            self.assertTrue(store.member(db,"rpc")["reading_project"])
            self.assertEqual(org_coding.hosted_engineers(db),{"engineering"})
            self.assertFalse(list(org_initiative._available(db,"engineering",self.f.now)))
        self.assertFalse(self.f.rows("SELECT 1 FROM org_coding"))
        self.assertEqual(self.issue()["engineer_id"],"engineering")

    def test_reader_after_queue_prevents_pickup_until_available_again(self):
        self.enable_builder()
        job = self.issue()
        self.assertEqual(job["engineer_id"],"rpc")
        self.invite_reader()
        self.team.reopen()
        with store.database(self.f.path,write=True) as db:
            self.assertIsNone(org_builder._claim(db,self.f.swarm,self.f.now+1))
            org_projects.finish_reading(db,store.member(db,"rpc"),self.f.now+2,
                                        dict(outcome="curious",why="An example would help."))
            self.assertIn("rpc",org_coding.hosted_engineers(db))
        self.assertEqual(self.team.job()["status"],"stale")
        self.assertFalse(self.f.rows("SELECT 1 FROM org_turns"))
        self.f.request.assert_not_called()
        new = self.issue(case_id=job["case_id"],revision=job["revision"],previous_job_id=job["id"])
        self.assertEqual(new["engineer_id"],"rpc")

    def test_reader_after_reservation_blocks_the_first_paid_request(self):
        self.enable_builder()
        self.assertEqual(self.issue()["engineer_id"],"rpc")
        with store.database(self.f.path,write=True) as db:
            claim = org_builder._claim(db,self.f.swarm,self.f.now)
        work = org_builder.Assignment(self.f.swarm,lambda:self.f.now,*claim)
        work.repo = self.f.one("SELECT * FROM org_repositories")
        work.source = "local fixture"
        def reserve(*args,before_send,**kwargs):
            self.invite_reader()
            before_send()
            self.fail("An active reader reached a sponsored build.")
        self.f.request.side_effect = reserve
        with patch.object(cloud_source,"verify"), self.assertRaises(org_runtime.Interrupted):
            work.ask({}, {}, "Check the issue.")
        self.f.request.assert_called_once()
        self.assertFalse(self.f.rows("SELECT 1 FROM org_turns WHERE charged"))
        self.assertEqual(self.team.job()["calls"],0)

    def retire_builder(self):
        with store.database(self.f.path,write=True) as db:
            store.retire(db,self.f.now,store.member(db,"rpc"),"Reduce the team.",False,owner=True)

    def test_last_builder_leaves_before_submission_no_claim(self):
        self.marketing_grant()
        self.f.tick(during=self.retire_builder,repo_change=fixture.PROPOSE)
        self.team.reopen()
        self.assertFalse(self.team.board()["grants"][0]["available"])
        for table in ("org_grant_claims","org_patch_proposals","org_coding"):
            self.assertFalse(self.f.rows("SELECT 1 FROM "+table))

    def test_last_builder_leaves_during_review_wait_for_another_hosted_builder(self):
        self.marketing_grant()
        self.assertTrue(self.f.tick(repo_change=fixture.PROPOSE))
        grant = tuple(self.f.one("SELECT * FROM org_grants"))
        self.f.tick(after=10,during=self.retire_builder,repo_change=fixture.APPROVE)
        self.team.reopen()
        self.assertFalse(self.team.board()["grants"][0]["initiative"]["pending"])
        with store.database(self.f.path,write=True) as db:
            self.assertFalse(list(org_initiative._available(db,"engineering",self.f.now)))
            self.assertEqual(tuple(db.execute("SELECT reviewer,decision,job FROM org_patch_proposals").fetchone()),
                             ("engineering","",None))
            builder = store.hire(db,self.f.now,store.member(db,"engineering"),"staff",
                                 role="Patch author",reason="Restore build capacity.",owner=True)
        self.team.wake("engineering")
        self.assertTrue(self.f.tick(after=10,repo_change=fixture.APPROVE))
        self.assertEqual(self.team.job()["engineer_id"],builder)
        self.assertEqual(tuple(self.f.one("SELECT * FROM org_grants")),grant)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],1)

    def test_two_hosted_managers_can_review_and_build_separately(self):
        self.marketing_grant("protocol")
        self.assertTrue(self.f.tick(repo_change=fixture.PROPOSE))
        self.assertTrue(self.f.tick(after=10,repo_change=fixture.APPROVE))
        self.assertEqual(self.f.one("SELECT reviewer FROM org_patch_proposals")[0],"engineering")
        self.assertEqual(self.team.job()["engineer_id"],"protocol")

    def external_lead(self):
        outside = self.independent()
        self.f.update("""UPDATE org_members SET active=1,retired_at=NULL,parent_id='engineering'
                         WHERE id IN ('rpc','protocol')""")
        with store.database(self.f.path,write=True) as db:
            people = current(org_formation.packet(db,"",self.f.now,reorganize=True))
            visitor = people["Visiting engineer"]
            visitor.update(rank="manager",manager="founder",role="Engineering lead")
            people["Mika Soren"].update(manager=visitor["application"])
            org_formation.apply(db,"",self.f.now,dict(placements=list(people.values())),reorganize=True)
        return outside

    def test_filter_before_shortlist_and_avoid_self_review(self):
        self.external_lead()
        spec, = [t["initiative"] for t in self.team.board()["targets"] if t.get("initiative")]
        self.assertEqual(spec["reviewers"],["engineering","protocol"])
        self.team.decide(dict(self.team.permission(),actor="engineering"))
        self.team.wake("engineering")
        self.assertTrue(self.f.tick(repo_change=fixture.PROPOSE))
        self.assertEqual(tuple(self.f.one("SELECT actor,reviewer FROM org_patch_proposals")),
                         ("engineering","protocol"))
        self.team.reopen()
        self.assertTrue(self.f.tick(after=10,repo_change=fixture.APPROVE))
        self.assertEqual(self.team.job()["status"],"queued")
        self.assertNotEqual(self.team.job()["engineer_id"],"protocol")

    def test_no_retarget_of_previously_issued_private_grant(self):
        outside = self.external_lead()
        self.team.wake("rpc")
        with patch.object(org_arrival_mail,"external",return_value=set()):
            self.team.propose()
        self.assertEqual(self.f.one("SELECT reviewer FROM org_patch_proposals")[0],outside)
        before = tuple(self.f.one("SELECT * FROM org_grants"))
        self.team.reopen()
        with store.database(self.f.path) as db:
            for actor in (outside,"rpc","engineering","protocol"):
                self.assertFalse(list(org_initiative._available(db,actor,self.f.now)))
        self.assertFalse(self.team.board()["grants"][0]["initiative"]["pending"])
        self.assertEqual(tuple(self.f.one("SELECT * FROM org_grants")),before)

    def test_failed_draft_review_skips_mailbox_lead_after_restart(self):
        outside = self.external_lead()
        self.followup.assign()
        self.assertTrue(self.followup.poll())
        self.followup.reopen()
        self.assertTrue(self.f.tick(after=5,repo_change=ci.PROPOSE))
        self.assertEqual(tuple(self.f.one("SELECT actor,reviewer FROM org_patch_proposals")),
                         ("rpc","engineering"))
        self.assertTrue(self.f.tick(after=10,repo_change=ci.REVIEW))
        self.assertEqual([packet["you"]["id"] for packet in self.f.sent],["rpc","engineering"])
        self.assertEqual(self.team.job()["status"],"queued")
        self.assertNotIn(self.team.job()["engineer_id"],("engineering",outside))
        self.assertFalse(self.team.job()["submit_pr"])
