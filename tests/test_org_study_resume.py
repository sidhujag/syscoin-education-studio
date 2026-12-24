"""Historical study receipts and current assignment, no hosted resume action."""
from unittest import TestCase

from studio import org_experiments as experiments, org_learning as studies, org_store as store, organization
from tests import historical_workspace_fixture as historical, test_org_experiments as agents, test_org_learning as learning


class ResumeStudy(TestCase):
    def setUp(self):
        self.host=h=historical.History()
        self.addCleanup(h.doCleanups)
        h.setUp()
        with store.database(h.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1,budget=96")  # archived state
            experiments.install(db)
            proposal=learning.with_control(db,h.now,dict(agents.DESIGN,artifact="activity"))
            row=studies.act(db,h.now,"rpc",proposal)
            row=studies.act(db,h.now,"rpc",dict(action="start",id=row["id"],revision=row["revision"],
                                                reviewers=["operations"]))
            studies.act(db,h.now,"owner",dict(action="observe",id=row["id"],revision=row["revision"],
                        numerator=5,denominator=6,source_ref="Second report"))
            h.now=row["end"]
            studies.tick(db,h.now)
            self.card=studies.get(db,h.now,row["id"])
            self.assertEqual(experiments.due(db,h.now),{"operations"})

    def snapshot(self,actor="operations"):
        with store.database(self.host.path) as db:
            return agents.packet(db,self.host.now,actor)[0]

    def test_old_resume_route_cannot_initiate_new_central_work(self):
        h=self.host
        before=h.rows("SELECT * FROM org_turns")
        version=h.one("SELECT version FROM org_control")[0]
        request=dict(action="resume_turn",request_id="old-resume",turn_id=1,version=version,confirm_spend=True)
        with self.assertRaises(ValueError):
            organization.act(h.swarm,request,now=h.now)
        self.assertEqual(h.rows("SELECT * FROM org_turns"),before)
        self.assertFalse(h.rows("SELECT 1 FROM org_receipts WHERE request_id='old-resume'"))

    def test_exact_historical_review_is_current_after_restart_and_settles_once(self):
        h=self.host
        earlier=self.snapshot()
        h.restart()
        again=self.snapshot()
        self.assertEqual(earlier["experiments"]["task"],again["experiments"]["task"])
        with store.database(h.path,write=True) as db:
            self.assertTrue(experiments.current(db,h.now,earlier))
            result=experiments.apply(db,store.member(db,"operations"),h.now,earlier,dict(study=agents.GOOD))
            self.assertIn("recorded",result)
            self.assertFalse(experiments.current(db,h.now,earlier))
            row=studies.get(db,h.now,self.card["id"])
            self.assertEqual([r["actor"] for r in row["reviewers"]],["operations"])
            self.assertEqual(experiments.due(db,h.now),{"rpc"})
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_closed_study_never_revives_old_offer(self):
        h=self.host
        before=self.snapshot()
        with store.database(h.path,write=True) as db:
            studies.act(db,h.now,"owner",dict(action="stop_study",id=self.card["id"],
                        revision=self.card["revision"],reason="Trial ended."))
            self.assertFalse(experiments.current(db,h.now,before))

    def test_reassigned_review_keeps_exact_new_revision_and_reviewer(self):
        h=self.host
        old=self.snapshot()
        with store.database(h.path,write=True) as db:
            row=studies.act(db,h.now,"coordinator",dict(action="resolve",id=self.card["id"],
                            revision=self.card["revision"],reviewers=["auxpow"],reason="Independent check."))
            self.assertFalse(experiments.current(db,h.now,old))
            self.assertEqual(experiments.due(db,h.now),{"auxpow"})
        h.restart()
        self.assertEqual(self.snapshot("auxpow")["experiments"]["task"]["revision"],row["revision"])

    def test_reader_eligibility_invalidates_exact_offered_review(self):
        h=self.host
        old=self.snapshot()
        with store.database(h.path,write=True) as db:
            db.execute("INSERT INTO org_reading(member_id) VALUES('operations')")
            self.assertFalse(experiments.current(db,h.now,old))
            self.assertNotIn("task",agents.packet(db,h.now,"operations")[0].get("experiments",{}))
