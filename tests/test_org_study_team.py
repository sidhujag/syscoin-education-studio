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

    def test_staff_chooses_a_lead_and_teammate_across_cold_workers(self):
        h=agents.HostedStudy()
        self.addCleanup(h.doCleanups)
        h.setUp()
        owner=h.f
        author,lead,helper="spanish-examples","community-spanish","spanish-glossary"
        with store.database(h.path,write=True) as db:
            org_chat.change(db,h.now,dict(action="create_group",title="Guide review",members=[author,helper]))
        prior,trial=owner.viewers[:6],owner.viewers[6:]
        control=owner.invite(prior[0])
        h.outcomes(prior,control,2)
        owner.now=h.start_day=agents.NOW+14*store.DAY
        h.project=owner.invite(trial[0],baseline=control)
        saw=[]
        def choose(actor,info):
            if actor==helper and (plan:=info.get("collaboration")):
                self.assertEqual(plan["cases"],METHOD["cases"])
                self.assertEqual(plan["lead_id"],lead)
                saw.append(plan["status"])
            if task:=info.get("task"):
                self.assertEqual(task["collaborators"],[helper])
                self.assertEqual(task["tools"],METHOD["tools"])
                if task["step"]=="start":
                    self.assertFalse({author,lead,helper}.intersection(task["candidates"]))
                return h.choose(actor,info)
            if actor==author and info.get("cohorts") and not h.moves:
                self.assertTrue({lead,helper}.issubset(info["teammates"]))
                return dict(h.choose(actor,info),consequential=False,lead_id=lead,collaborators=[helper],**METHOD)
            return "none"
        h.pick=choose
        h.run_turns(0,50)
        with store.database(h.path) as db:
            row,=studies.view(db,h.now)
            reviewer,=row["assigned_reviewers"]
            self.assertNotIn(reviewer,(author,lead,helper))
            self.assertEqual(row["status"],"running")
            self.assertFalse(experiments.due(db,h.now))
        owner.now=h.now+1
        h.outcomes(trial,h.project,5)
        for day in (7,14):
            owner.now=h.now=h.start_day+day*store.DAY
            h.restart()
            h.run_turns(day,60)
        h.restart()
        with store.database(h.path) as db:
            kept,=studies.view(db,h.now)
            self.assertTrue(kept["verified"] and kept["shared"])
            self.assertEqual(kept["status"],"kept")
            self.assertIsNone(kept["spend_micros"])
            self.assertIn("running",saw)
            self.assertEqual([(a,b) for a,b,t in h.moves],[(author,"propose"),(lead,"start"),
                             (reviewer,"review"),(lead,"decide")])
            self.assertFalse(db.execute("SELECT 1 FROM org_milestones").fetchone())
            self.assertNotIn("Private credit",str(h.snapshots))
