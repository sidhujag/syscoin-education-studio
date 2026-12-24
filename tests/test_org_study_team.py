"""Voluntary study participants, using only synthetic people, provider and evidence."""
from unittest import TestCase

from studio import model, org_chat, org_experiments as experiments, org_learning as studies, org_store as store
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

    def test_recheck_the_offered_people_before_recording_a_study(self):
        f=self.f
        earlier=f.offer("rpc")[0]
        self.assertEqual(earlier["experiments"]["teammates"],["engineering-team"])
        room=self.room()
        ctx=f.offer("rpc")[0]
        choice=dict(agents.DESIGN,**METHOD,lead_id="engineering-team",collaborators=["operations"])
        self.assertIsInstance(f.send("rpc",choice,ctx=earlier),store.Held)
        for changes in (dict(lead_id="marketing"),dict(collaborators=["coordinator"]),
                        dict(collaborators=["rpc"]),dict(collaborators=["engineering-team"]),
                        dict(tools=["Repeat","repeat"]),dict(cases=["Test"]*9)):
            self.assertIsInstance(f.send("rpc",dict(choice,**changes),ctx=ctx),store.Held)
        org_chat.change(self.db,f.now,dict(action="remove_group",group_id=room,revision=1,members=["operations"]))
        self.assertIsInstance(f.send("rpc",choice,ctx=ctx),store.Held)
        self.db.execute("INSERT INTO org_reading(member_id) VALUES('engineering-tools')")
        self.assertIsInstance(f.send("rpc",dict(choice,collaborators=["engineering-tools"]),ctx=ctx),store.Held)
        self.db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id='engineering-team'",(f.now,))
        self.assertIsInstance(f.send("rpc",dict(choice,collaborators=[]),ctx=ctx),store.Held)
        later=f.offer("rpc",messages=[{"body":"Can you propose an experiment?"}])[0]
        self.assertEqual(later["experiments"]["teammates"],[])
        self.assertEqual(studies.view(self.db,f.now),[])

    def test_large_room_rotates_without_hiding_permanent_contacts_or_expanding_mail(self):
        f=self.f
        org_chat.change(self.db,f.now,dict(action="create_group",title="Method exchange",teams=["coordinator"]))
        people=set()
        for _ in range(42):
            teammates=f.offer("rpc")[0]["experiments"]["teammates"]
            self.assertIn("engineering-team",teammates)
            self.assertLessEqual(len(teammates),9)
            self.assertNotIn("rpc",teammates)
            people.update(teammates)
            self.db.execute("UPDATE org_minds SET turns=turns+1 WHERE id='rpc'")
        self.assertEqual(len(people),41)

    def test_collaborator_can_challenge_but_cannot_start_or_verify(self):
        f=self.f
        self.room()
        choice=dict(agents.DESIGN,**METHOD,lead_id="operations",collaborators=["engineering-tools"])
        self.assertIn("recorded",f.send("rpc",choice))
        self.assertEqual(experiments.due(self.db,f.now),{"operations"})
        ctx,schema,_=f.offer("engineering-tools")
        team=ctx["experiments"]["collaboration"]
        self.assertEqual((team["proposer_id"],team["lead_id"]),("rpc","operations"))
        self.assertEqual(team["cases"],METHOD["cases"])
        self.assertTrue({"baseline_ref","conflicts","observed","baseline"}.isdisjoint(team))
        self.assertNotIn("collaboration",f.offer("community")[0]["experiments"])
        for decision in (agents.GOOD,dict(action="start",reviewers=["community"])):
            self.assertFalse(model._matches(dict(study=decision),schema))
            self.assertIsInstance(f.send("engineering-tools",decision,ctx=ctx),store.Held)
        challenge=dict(action="challenge",id=team["id"],reason="The two groups use different profiles.")
        self.assertIn("recorded",f.send("engineering-tools",challenge,ctx=ctx))
        self.assertEqual(experiments.due(self.db,f.now),{"coordinator"})
        self.assertFalse(experiments.current(self.db,f.now,ctx))
        self.assertNotIn("collaboration",f.offer("engineering-tools")[0].get("experiments",{}))
        self.assertNotIn("engineering-tools",f.offer("coordinator")[0]["experiments"]["task"]["candidates"])
        self.assertFalse(self.db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_solo_and_prior_replies_default_to_the_proposer(self):
        f=self.f
        for actor,options in (("rpc",{}),("operations",dict(lead_id="",collaborators=[],**METHOD))):
            choice=dict(agents.DESIGN,subject=actor,**options)
            self.assertIn("recorded",f.send(actor,choice))
            running=f.action(actor,"start")
            self.assertEqual((running["lead_id"],running["collaborators"]),(actor,[]))
            self.assertEqual(running["tools"],options.get("tools",[]))
            self.assertNotIn("collaboration",f.offer(actor)[0].get("experiments",{}))

    def test_explicit_study_stop_by_collaborator_closes_only_that_offer(self):
        f=self.f
        self.room()
        for member in ("rpc","operations"):
            self.assertIn("recorded",f.send(member,dict(agents.DESIGN,subject=member,
                          collaborators=["engineering-tools"],**METHOD)))
        selected=f.offer("engineering-tools",messages=[{"body":"Please stop study #2."}])[0]
        self.assertEqual(selected["experiments"]["requested"]["subject"],"operations")
        self.assertIn("recorded",f.send("engineering-tools",dict(action="stop_study",
                      reason="The comparison is incomplete."),ctx=selected))
        self.assertFalse(experiments.current(self.db,f.now,selected))
        self.assertEqual(studies.get(self.db,f.now,2)["status"],"stopped")
        self.assertEqual(studies.get(self.db,f.now,1)["status"],"proposed")
        self.assertEqual(f.offer("engineering-tools")[0]["experiments"]["collaboration"]["id"],1)

    def test_no_implicit_authority_or_credit(self):
        f=self.f
        self.room()
        team=fixtures.with_control(self.db,f.now,dict(agents.DESIGN,lead_id="operations",
                                   collaborators=["engineering-tools"],artifact="activity",**METHOD))
        self.assertIn("recorded",f.send("rpc",team))
        ctx=f.offer("operations")[0]
        for actor in ("rpc","operations","engineering-tools"):
            self.assertNotIn(actor,ctx["experiments"]["task"]["candidates"])
            self.assertIsInstance(f.send("operations",dict(action="start",reviewers=[actor]),ctx=ctx),store.Held)
        f.now+=store.DAY  # An invalid assignment consumes the original opportunity.
        running=f.action("operations","start")
        revealed=f.offer("engineering-tools",messages=[{"body":f"Show study #{running['id']}."}])[0]
        self.assertEqual(revealed["experiments"]["requested"]["method"],running["method"])
        row=f.close_window(running)
        experiments.tick(self.db,f.now)
        for actor in ("rpc","operations","engineering-tools"):
            with self.assertRaises(PermissionError):
                studies.act(self.db,f.now,actor,dict(action="review",id=row["id"],receipt=row["receipt"],
                    revision=row["revision"],decision="verify",reason="I tried this.",evidence_ref="claim"))
        self.assertFalse(studies.get(self.db,f.now,row["id"])["verified"])


class TeamJourney(TestCase):
    def test_repeat_chooses_new_people_without_rewriting_the_method(self):
        previous=test_org_study_evidence.Succession()
        self.addCleanup(previous.doCleanups)
        previous.setUp()
        f,actor=previous.f,previous.successor
        project=f.invite(f.b,baseline=previous.control)
        with store.database(f.path,write=True) as db:
            who=store.member(db,actor)
            ctx,schema,_=agents.packet(db,f.now,actor)
            design=dict(action="reuse",prior_id=previous.original["id"],subject=project,budget_micros=None,
                        lead_id="spanish-examples",collaborators=["spanish-glossary"])
            self.assertTrue(model._matches(dict(study=design),schema))
            for changed in (dict(tools=["Unapproved tool"]),dict(cases=["New inputs"]),dict(lead_id="rpc")):
                notice=experiments.apply(db,who,f.now,ctx,dict(study=dict(design,**changed)))
                self.assertIsInstance(notice,store.Held)
            self.assertIn("proposed",experiments.apply(db,who,f.now,ctx,dict(study=design)))
            item=studies.view(db,f.now)[0]
            self.assertEqual(item["method_digest"],previous.original["method_digest"])
            self.assertEqual(item["lead_id"],"spanish-examples")
            self.assertEqual(item["collaborators"],["spanish-glossary"])
            self.assertFalse(item["verified"] or item["reviewers"] or item["assigned_reviewers"])

    def test_historical_study_lead_and_teammate_across_cold_reads(self):
        from tests import seeded_roster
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
        seeded_roster.init(owner.path,owner.now)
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
