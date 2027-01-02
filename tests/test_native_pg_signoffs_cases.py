"""Actual native project signoff, approved public case metadata and voice counts."""
from unittest import TestCase
from unittest.mock import patch

from studio import (org_store, org_roster, org_work, org_projects, org_signoffs,
                    org_cases,
                    org_improve, org_voice_outcomes, pg_workspace)
from tests import historical_work_receipts
from tests.native_pg_fixture import native_workspace



class SignoffsCases(TestCase):
    def setUp(self):
        self.workspace=self.enterContext(native_workspace("founder",now=100))

    def test_current_exact_signoff_held_on_withdrawal_not_recreated_from_description(self):
        with self.workspace.org_database(write=True) as db:
            staff=org_roster.add(db,"coordinator","staff","Nia","Scientist","Global",101)
            who=org_store.member(db,staff)
            manager=org_store.member(db,"coordinator")
            spec=org_work.prepare(dict(kind="brief",title="Orchid",body="Timetable",revision_of=0,code="",fixture=""),None)
            work=org_work.save(db,102,who,spec,[])
            project=historical_work_receipts.seed_project_update(db,manager,103,dict(action="create",id=0,title="Orchid",body="Check timetable",status="active",lead_id=staff))
            historical_work_receipts.seed_project_update(db,who,104,dict(action="update",id=project,title="",body="Measured",status="active",lead_id=""),work)
            historical_work_receipts.seed_project_update(db,manager,105,dict(action="update",id=project,title="",body="Accepted evidence",status="done",lead_id=""))
            historical_work_receipts.seed_project_signoff(db,manager,105,project)
            audit=org_signoffs.report(db)
            self.assertEqual(audit["counts"],{"supported":2,"held":0})
            self.assertEqual({r["receipt"]["work"] for r in audit["milestones"]},{work})
            historical_work_receipts.seed_project_signoff(db,manager,105,project)
            self.assertEqual(org_signoffs.report(db)["counts"]["supported"],2)
            db.execute("DELETE FROM org_attachment_pins WHERE work_id=%s",(work,))
            self.assertEqual(org_signoffs.report(db)["counts"],{"supported":0,"held":2})
            # No marker may be manufactured by a prose description or stale
            # decision. Only a new deliberate pinned submission is eligible.
            historical_work_receipts.seed_project_signoff(db,manager,105,project)
            self.assertEqual(org_signoffs.report(db)["counts"],{"supported":0,"held":2})
        with self.workspace.org_database() as db:
            self.assertEqual(org_signoffs.report(db)["counts"],{"supported":0,"held":2})

    def test_actual_public_case_exact_source_revision(self):
        with self.workspace.org_database(write=True) as db:
            args=dict(action="case_create",approved=True,url="https://github.com/example/repo/issues/3",
                title="Question",lead_id="coordinator",due_at=200,call_budget=2,
                criteria="Check public source",next_action="Read the issue",request_id="local-fixture")
            result=org_cases.act(db,104,args)
            self.assertEqual(result["revision"],1)
            self.assertEqual(org_cases.act(db,104,args),result)
            card=org_cases.board(db,105)["cases"][0]
            self.assertEqual(card["threads"][0]["sources"][0]["url"],args["url"])
            change=dict(action="case_update",case_id=result["case_id"],revision=1,operation="draft",
                       evidence="https://github.com/example/repo",draft="The check is ready.")
            update=org_cases.act(db,106,change)
            self.assertEqual(update["revision"],2)
            with self.assertRaises(org_store.Conflict):
                org_cases.act(db,107,change)
            self.assertEqual(org_cases.board(db,107)["cases"][0]["status"],"drafted")
            # No public platform call or actual send; only exact owner metadata.
        with self.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_case_sources").fetchone()[0],1)

    def test_anonymous_voice_count_replay_and_no_content(self):
        with self.workspace.org_database(write=True) as db:
            org_voice_outcomes.record(db,3600,"queued",12,feedback="delay")
            org_voice_outcomes.record(db,3601,"queued",12,feedback="delay")
            org_voice_outcomes.record(db,3602,"unknown",None,feedback="raw participant words")
            rows=db.execute("SELECT outcome,elapsed,feedback,samples,pending FROM org_voice_outcomes").fetchall()
            self.assertEqual([tuple(r) for r in rows],[("queued","under_15s","delay",2,2)])
            tag=org_voice_outcomes._signal("queued","under_15s","delay")
            org_voice_outcomes.assigned(db,3603,tag)
            self.assertEqual(db.execute("SELECT samples,pending FROM org_voice_outcomes").fetchone()[:],(2,0))
        with self.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT samples,pending FROM org_voice_outcomes").fetchone()[:],(2,0))
