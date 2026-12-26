"""Voluntary study participants, using only synthetic people, provider and evidence."""
from unittest import TestCase

from studio import org_chat, org_learning as studies, org_store as store
from tests import test_org_experiments as agents, test_org_learning as fixtures, test_org_study_evidence

METHOD=dict(tools=["Setup checklist"],cases=["Fresh profile","Return after a restart"])


class Team(TestCase):
    def setUp(self):
        self.f=f=agents.AgentStudies()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.db=f.db

    def room(self):
        return org_chat.change(self.db,self.f.now,dict(action="create_group",title="Study planning",
                               members=["rpc","operations","engineering-tools"]))["group_id"]

    def test_study_proposal_validates_exact_people_and_method(self):
        f=self.f
        choice=dict(agents.DESIGN,**METHOD,lead_id="engineering-team",collaborators=["operations"])
        for changes in (dict(lead_id="owner"),dict(collaborators=["engineering-team"]),
                        dict(tools=["Repeat","repeat"]),dict(cases=["Test"]*9)):
            with self.assertRaises((ValueError,PermissionError)):
                studies.act(self.db,f.now,"rpc",dict(choice,**changes))
        self.db.execute("INSERT INTO org_reading(member_id) VALUES('engineering-tools')")
        with self.assertRaises(PermissionError):
            studies.act(self.db,f.now,"rpc",dict(choice,collaborators=["engineering-tools"]))
        self.db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='engineering-team'",(f.now,))
        with self.assertRaises((ValueError,PermissionError)):
            studies.act(self.db,f.now,"rpc",choice)
        self.assertFalse(studies.view(self.db,f.now))

    def test_collaborator_can_challenge_but_cannot_start_or_verify(self):
        f=self.f
        row=f.propose(lead_id="operations",collaborators=["engineering-tools"],**METHOD)
        team=studies.get(self.db,f.now,row["id"],"engineering-tools")
        self.assertEqual((team["proposer_id"],team["lead_id"]),("rpc","operations"))
        self.assertEqual(team["cases"],METHOD["cases"])
        with self.assertRaises(PermissionError):
            f.action(row,"engineering-tools","start",reviewers=["community"])
        contested=f.action(row,"engineering-tools","challenge",reason="The two groups use different profiles.")
        self.assertTrue(contested["contested"])
        with self.assertRaises(store.Conflict):
            f.action(row,"operations","start",reviewers=["community"])
        with self.assertRaises(ValueError):
            f.action(contested,"coordinator","resolve",reviewers=["engineering-tools"],reason="Ineligible reviewer.")
        self.assertFalse(self.db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_solo_and_prior_replies_default_to_the_proposer(self):
        f=self.f
        for actor,options in (("rpc",{}),("operations",dict(lead_id="",collaborators=[],**METHOD))):
            row=f.propose(actor,subject=actor,**options)
            running=f.action(row,actor,"start")
            self.assertEqual((running["lead_id"],running["collaborators"]),(actor,[]))
            self.assertEqual(running["tools"],options.get("tools",[]))

    def test_explicit_study_stop_by_collaborator_closes_only_that_study(self):
        f=self.f
        rows=[f.propose(member,subject=member,collaborators=["engineering-tools"],**METHOD) for member in ("rpc","operations")]
        f.action(rows[1],"engineering-tools","stop_study",reason="The comparison is incomplete.")
        with self.assertRaises(store.Conflict):
            f.action(rows[1],"engineering-tools","stop_study",reason="Stale revision.")
        self.assertEqual(studies.get(self.db,f.now,rows[1]["id"])["status"],"stopped")
        self.assertEqual(studies.get(self.db,f.now,rows[0]["id"])["status"],"proposed")

    def test_no_implicit_authority_or_credit(self):
        f=self.f
        team=fixtures.with_control(self.db,f.now,dict(agents.DESIGN,lead_id="operations",
                                   collaborators=["engineering-tools"],artifact="activity",**METHOD))
        row=f.propose(**team)
        for actor in ("rpc","operations","engineering-tools"):
            with self.assertRaises(ValueError):
                f.action(row,"operations","start",reviewers=[actor])
        running=f.action(row,"operations","start",reviewers=["community"])
        revealed=studies.get(self.db,f.now,running["id"],"engineering-tools")
        self.assertEqual(revealed["method"],running["method"])
        row=f.close_window(running)
        studies.tick(self.db,f.now)
        for actor in ("rpc","operations","engineering-tools"):
            with self.assertRaises(PermissionError):
                f.review(row,actor)
        self.assertFalse(studies.get(self.db,f.now,row["id"])["verified"])


class TeamJourney(TestCase):
    def test_repeat_chooses_new_people_without_rewriting_the_method(self):
        previous=test_org_study_evidence.Succession()
        self.addCleanup(previous.doCleanups)
        previous.setUp()
        f,actor=previous.f,previous.successor
        project=f.invite(f.b,baseline=previous.control)
        with store.database(f.path,write=True) as db:
            origin=previous.original
            design={key:origin[key] for key in ("title","hypothesis","method","metric","source","minimum","threshold",
                    "stop_rule","stop_loss","artifact","consequential","tools","cases")}
            design.update(action="propose",prior_id=origin["id"],subject=project,budget_micros=None,
                          lead_id="spanish-examples",collaborators=["spanish-glossary"])
            # An explicitly different method version is not an exact repeat.
            for changed in (dict(tools=["Unapproved tool"]),dict(cases=["New inputs"])):
                db.execute("SAVEPOINT changed_method")
                revision=studies.act(db,f.now,actor,dict(design,**changed))
                self.assertNotEqual(revision["method_digest"],origin["method_digest"])
                self.assertGreater(revision["method_version"],origin["method_version"])
                self.assertFalse(revision["reused_from"])
                db.execute("ROLLBACK TO changed_method")
                db.execute("RELEASE changed_method")
            studies.act(db,f.now,actor,design)
            item=studies.view(db,f.now)[0]
            self.assertEqual(item["method_digest"],previous.original["method_digest"])
            self.assertEqual(item["lead_id"],"spanish-examples")
            self.assertEqual(item["collaborators"],["spanish-glossary"])
            self.assertFalse(item["verified"] or item["reviewers"] or item["assigned_reviewers"])

    def test_historical_study_lead_and_teammate_across_cold_reads(self):
        from tests.native_pg_fixture import reopen_workspace
        f=fixtures.Onboarding()
        self.addCleanup(f.doCleanups)
        f.setUp()
        owner=f.f
        author,lead,helper="spanish-examples","community-spanish","spanish-glossary"
        with store.database(owner.path,write=True) as db:
            org_chat.change(db,owner.now,dict(action="create_group",title="Guide review",members=[author,helper]))
        control,people=owner.viewers[:6],owner.viewers[6:]
        previous=owner.invite(control[0])
        f.period(control,previous,completions=2,resolved=3,returns=1)
        owner.now+=7*store.DAY
        subject=owner.invite(people[0],baseline=previous)
        design=dict(agents.DESIGN,source="community",subject=subject,budget_micros=None,
                    lead_id=lead,collaborators=[helper],consequential=False,**METHOD)
        for field in ("action","baseline","baseline_ref","direction"):
            design.pop(field,None)
        proposed=f.action(author,"propose",**design)
        self.assertEqual((proposed["lead_id"],proposed["collaborators"]),(lead,[helper]))
        self.assertEqual(proposed["tools"],METHOD["tools"])
        reviewer="protocol-research"
        for actor in (author,helper):
            with self.assertRaises(PermissionError):
                f.action(actor,"start",proposed,reviewers=[reviewer])
        running=f.action(lead,"start",proposed,reviewers=[reviewer])
        self.assertNotIn(reviewer,(author,lead,helper))
        f.period(people,subject,completions=5,resolved=5,returns=4)
        owner.now=running["end"]
        owner.path=owner.s.swarm.db_path=reopen_workspace(self,owner.path)
        with store.database(owner.path) as db:
            row=studies.get(db,owner.now,running["id"])
            self.assertEqual(row["status"],"review")
            self.assertEqual(row["method_digest"],proposed["method_digest"])
        reviewed=f.action(reviewer,"review",row,decision="verify",receipt=row["receipt"],
                          evidence_ref="historical-independent-review",reason="Checked matching reports.")
        kept=f.action(lead,"decide",reviewed,**fixtures.LEARN)
        self.assertTrue(kept["verified"] and kept["shared"])
        self.assertEqual(kept["status"],"kept")
        self.assertIsNone(kept["spend_micros"])
        with store.database(owner.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_milestones").fetchone())
