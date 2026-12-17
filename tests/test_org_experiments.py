"""Agent study contracts. All people, cohorts, clocks and model replies are synthetic."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import model, org_brain as brain, org_experiments as experiments, org_learning as studies
from studio import org_runtime, org_store as store
from tests.hosted_fixture import authorize, hosted
from tests import test_org_learning

NOW=test_org_learning.NOW
DESIGN=dict(action="propose",source="owner",title="Label the network",
    hypothesis="The new network label reduces setup failures.",subject="Spanish zkSYS manual trial",
    method="Compare confirmed completions using the same network and a changed label.",
    metric="onboarding_completion",direction="up",minimum=5,threshold=10,stop_rule="Stop on an outage.",
    stop_loss=None,artifact="guide-v2",consequential=False,prior_id=0,budget_micros=None,
    baseline=dict(numerator=2,denominator=6),baseline_ref="onboarding record 1")
GOOD=dict(action="review",finding="met",change_bp=5000,reason="2/6 to 5/6. Same eligibility and window.")
ADOPT=dict(action="decide",decision="adopt",share=True,reason="The within-cohort gain cleared the threshold.",
           lesson="Keep the explicit network label in this guide. Check other audiences separately.")


def packet(db,now,actor,**data):
    who=store.member(db,actor)
    context=dict({"you":dict(id=actor),"messages":[]},**data)
    schema=brain._object()
    guide=experiments.offer(db,who,now,context,schema)
    return context,schema,guide


class AgentStudies(TestCase):
    def setUp(self):
        self.path=Path(self.enterContext(TemporaryDirectory()))/"db"
        store.init(self.path,NOW)
        self.now=NOW
        self.db=self.enterContext(store.database(self.path,write=True))
        self.db.execute("UPDATE org_control SET enabled=1,budget=96")
        experiments.install(self.db)
        experiments.install(self.db)

    def offer(self,actor,**fields):
        return packet(self.db,self.now,actor,**fields)

    def send(self,actor,choice,*,ctx=None,valid=True):
        if ctx is None:
            ctx,schema,_=self.offer(actor)
            if valid:
                self.assertTrue(model._matches({"study":choice},schema),str(choice))
        return experiments.apply(self.db,store.member(self.db,actor),self.now,ctx,{"study":choice})

    def action(self,actor,choice,**fields):
        ctx,schema,_=self.offer(actor)
        task=ctx["experiments"]["task"]
        self.assertEqual(task["step"],choice)
        if choice in ("resolve","start"):
            fields.setdefault("reviewers",task["candidates"][:task["required_reviews"]])
        decision=dict(fields,action=choice)
        self.assertTrue(model._matches({"study":decision},schema))
        receipt=self.send(actor,decision,ctx=ctx)
        self.assertIn("recorded",receipt)
        return studies.get(self.db,self.now,task["id"])

    def start(self,author="rpc",**extra):
        self.assertIn("recorded",self.send(author,dict(DESIGN,**extra)))
        return self.action("coordinator" if extra.get("consequential") else author,"start")

    def paired(self,**extra):
        design=test_org_learning.with_control(self.db,self.now,dict(DESIGN,artifact="activity",**extra))
        return self.start(**design)

    def close_window(self,row,numerator=5):
        studies.act(self.db,self.now,"owner",dict(action="observe",id=row["id"],revision=row["revision"],
                      numerator=numerator,denominator=6,source_ref="owner-report"))
        self.now=row["end"]
        return studies.get(self.db,self.now,row["id"])

    def test_all_42_roles_get_distinct_choices_without_soliciting_participation(self):
        objectives=set()
        members=self.db.execute("SELECT id FROM org_members WHERE active").fetchall()
        self.assertEqual(len(members),42)
        for index,(actor,) in enumerate(members):
            context,schema,_=brain.prepare(self.db,store.member(self.db,actor),{},self.now)
            experiments.offer(self.db,store.member(self.db,actor),self.now,context,schema)
            self.assertNotIn("Test one quickstart",str(context))
            objectives.add(context["experiments"]["objective"])
            idea=dict(DESIGN,subject="Distinct case "+str(index))
            self.assertTrue(model._matches(idea,schema["properties"]["study"]))
            self.assertIn("recorded",self.send(actor,idea,ctx=context))
        self.assertEqual(len(objectives),42)
        self.assertEqual(len(studies.view(self.db,self.now)),42)
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_events").fetchone()[0],0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def test_quiet_turns_stop_reader_and_unrelated_mail_do_not_schedule(self):
        self.assertEqual(experiments.due(self.db,self.now),set())
        measured=dict(priority="Check reply delays",measure="Existing evidence")
        ctx,_,_=self.offer("rpc",shared_outcome=measured,messages=[dict(body="Which build is current?")])
        self.assertNotIn("experiments",ctx)
        self.assertEqual(measured["measure"],"Existing evidence")
        self.assertIsNone(self.send("rpc","none"))
        self.assertNotIn("study",self.offer("rpc")[1]["properties"])
        self.now+=store.DAY*30
        self.assertNotIn("study",self.offer("rpc")[1]["properties"])
        self.assertIn("study",self.offer("rpc",messages=[dict(body="Could we compare the two studies?")])[1]["properties"])
        self.db.execute("INSERT INTO org_reading(member_id) VALUES('rpc')")
        self.assertNotIn("study",self.offer("rpc",messages=[dict(body="Study?")])[1]["properties"])
        ctx=self.offer("community")[0]
        self.db.execute("UPDATE org_control SET enabled=0")
        self.assertNotIn("study",self.offer("community")[1]["properties"])
        self.assertEqual(experiments.due(self.db,self.now),set())
        self.assertIn("held",self.send("community",DESIGN,ctx=ctx))
        self.assertFalse(studies.view(self.db,self.now))

    def test_early_wake_consumed_once_even_on_dropped_answer_and_defer_is_not_a_vote(self):
        self.send("rpc",DESIGN)
        self.assertEqual(experiments.due(self.db,self.now),{"rpc"})
        who=store.member(self.db,"rpc")
        ctx=self.offer("rpc")[0]
        for _ in range(3):
            experiments.sent(self.db,who,self.now,ctx)
        self.assertEqual(experiments.due(self.db,self.now),set())
        self.now+=store.DAY
        self.assertEqual(experiments.due(self.db,self.now),set())
        self.assertIsNone(self.send("rpc","none"))
        self.assertEqual(studies.view(self.db,self.now)[0]["status"],"proposed")
        self.assertEqual(experiments.due(self.db,self.now),set())
        self.assertFalse(self.db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_overlaps_require_aster_and_serial_authority(self):
        self.send("engineering",DESIGN)
        ctx=self.offer("engineering")[0]
        self.send("rpc",DESIGN)
        self.assertFalse(experiments.current(self.db,self.now,ctx))
        self.assertIn("held",self.send("engineering",dict(action="start",reviewers=["marketing"]),ctx=ctx))
        self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        self.action("coordinator","start")
        self.action("coordinator","stop_study",reason="A comparison already covers this audience.")
        self.assertEqual(experiments.due(self.db,self.now),set())
        self.assertEqual({r["status"] for r in studies.view(self.db,self.now)},{"running","stopped"})

    def test_wrong_basis_points_hold_without_free_credit_and_valid_negative_can_be_shared(self):
        row=self.close_window(self.paired(),1)
        reviewer,=row["assigned_reviewers"]
        self.assertEqual(experiments.due(self.db,self.now),{reviewer})
        self.assertEqual(experiments.tick(self.db,self.now),1)
        ctx=self.offer(reviewer)[0]
        self.assertNotIn("meets_threshold",ctx["experiments"]["task"])
        self.assertIn("held",self.send("rpc",GOOD,ctx=ctx))
        self.assertIn("held",self.send(reviewer,dict(GOOD,finding="missed",change_bp=-100),ctx=ctx))
        self.assertFalse(studies.get(self.db,self.now,row["id"])["verified"])
        self.assertIn("held",self.send(reviewer,dict(GOOD,change_bp=-1667),ctx=ctx))
        self.assertIn("recorded",self.send(reviewer,dict(GOOD,change_bp=-1667,finding="missed",
                                  reason="One of six versus two of six. Negative change."),ctx=ctx))
        decision=self.offer("rpc")[0]
        self.assertIn("held",self.send("rpc",ADOPT,ctx=decision))
        self.assertIn("recorded",self.send("rpc",dict(ADOPT,decision="reject",lesson="The label confused readers.",
            reason="The trial fell short."),ctx=decision))
        self.assertEqual(studies.summary(self.db,self.now)["verified"],1)
        self.assertIsNone(studies.summary(self.db,self.now)["spend_micros"])
        other=self.offer("engineering")[0]
        self.assertEqual(other["experiments"]["lessons"][0]["decision"],"reject")
        self.assertIn("recorded",self.send("engineering",dict(action="challenge",id=row["id"],
                                                            reason="The two revisions used different wording."),ctx=other))
        self.assertFalse(experiments.current(self.db,self.now,other))
        self.assertEqual(studies.lessons(self.db,self.now),[])
        self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        self.action("coordinator","resolve",reason="Recheck the source against the revised label.")
        self.assertFalse(studies.get(self.db,self.now,row["id"])["verified"])
        self.assertFalse(self.db.execute("SELECT 1 FROM org_milestones").fetchone())

    def test_voluntary_review_decline_and_replacement(self):
        row=self.close_window(self.paired(consequential=True))
        reviewer,second=row["assigned_reviewers"]
        self.assertEqual(experiments.due(self.db,self.now),{reviewer})
        self.assertIn("declined",self.send(reviewer,dict(action="decline")))
        self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        card=self.offer("coordinator")[0]["experiments"]["task"]
        self.assertNotIn(reviewer,card["candidates"])
        self.assertNotIn("rpc",card["candidates"])
        self.assertNotIn("reviewers",card)
        row=self.action("coordinator","resolve",reason="The first reviewer declined.")
        a,b=row["assigned_reviewers"]
        self.assertNotEqual(a,reviewer)
        first=self.offer(a)[0]
        self.assertIn("recorded",self.send(a,GOOD,ctx=first))
        self.assertFalse(experiments.current(self.db,self.now,first))
        self.assertEqual(experiments.due(self.db,self.now),{b})
        self.assertIn("recorded",self.send(b,GOOD))
        self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        self.assertIn("recorded",self.send("coordinator",ADOPT))
        self.assertEqual(len(studies.lessons(self.db,self.now)),1)

    def test_stale_reviewer_and_withdrawn_offer(self):
        row=self.close_window(self.paired())
        reviewer,=row["assigned_reviewers"]
        ctx=self.offer(reviewer)[0]
        self.db.execute("UPDATE org_members SET active=0,retired_at=? WHERE id=?",(self.now,reviewer))
        self.assertFalse(experiments.current(self.db,self.now,ctx))
        self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        row=self.action("coordinator","resolve",reason="Select a current reviewer.")
        new,=row["assigned_reviewers"]
        card=self.offer(new)[0]
        studies.act(self.db,self.now,"owner",dict(action="stop_study",id=row["id"],
                    revision=row["revision"],reason="Observation source unavailable."))
        self.assertIn("held",self.send(new,GOOD,ctx=card))
        self.assertFalse(studies.get(self.db,self.now,row["id"])["verified"])
        self.assertFalse(experiments.due(self.db,self.now))

    def test_submitted_data_cannot_grant_powers_observe_for_owner_or_bypass_simulation(self):
        ctx=self.offer("rpc")[0]
        for change in (dict(actor="owner"),dict(lead_id="engineering"),dict(source="simulation"),
                       dict(action="observe"),dict(action="review"),dict(source="community")):
            self.assertIn("held",self.send("rpc",dict(DESIGN,**change),ctx=ctx))
        self.assertIn("recorded",self.send("rpc",DESIGN,ctx=ctx))
        row=self.action("rpc","start")
        self.assertIn("held",self.send("rpc",dict(action="observe",id=row["id"],revision=row["revision"],
            numerator=100,denominator=100,source_ref="self"),valid=False))
        self.now=row["end"]
        self.assertEqual(experiments.tick(self.db,self.now),1)
        self.assertEqual(studies.view(self.db,self.now)[0]["status"],"inconclusive")
        self.assertFalse(experiments.due(self.db,self.now))
        self.assertEqual(self.offer("rpc")[0]["experiments"]["last_attempt"]["status"],"inconclusive")
        self.assertFalse(studies.lessons(self.db,self.now))

    def test_unknown_cost_blocks_budgeted_adoption_even_after_valid_review(self):
        row=self.close_window(self.paired(budget_micros=100_000))
        reviewer,=row["assigned_reviewers"]
        self.assertIn("recorded",self.send(reviewer,GOOD))
        ctx=self.offer("rpc")[0]
        self.assertIsNone(ctx["experiments"]["task"]["spend_micros"])
        self.assertIn("held",self.send("rpc",ADOPT,ctx=ctx))
        self.assertIn("recorded",self.send("rpc",dict(ADOPT,decision="revise",
            reason="Recheck with cost receipts.",lesson="Costs need a recorded source."),ctx=ctx))

    def test_explicit_number_never_stops_an_unrelated_study(self):
        active=self.start()
        self.send("engineering",dict(DESIGN,subject="Separate exercise"))
        owner=self.offer("coordinator",messages=[dict(body="Stop study #1. The endpoint is offline.")])[0]
        other=self.offer("marketing",messages=[dict(body="Review study #1.")])[0]
        self.assertNotIn("can_propose",owner["experiments"])
        self.assertTrue(owner["experiments"]["can_stop"])
        self.assertFalse(other["experiments"]["can_stop"])
        stop=dict(action="stop_study",reason="The endpoint is offline.")
        self.assertIn("held",self.send("marketing",stop,ctx=other))
        unavailable=self.offer("coordinator",messages=[dict(body="Did you stop experiment #999?")])[0]
        self.assertEqual(unavailable["experiments"]["unavailable"],999)
        self.assertIn("held",self.send("coordinator",stop,ctx=unavailable))
        self.assertIn("recorded",self.send("coordinator",stop,ctx=owner))
        self.assertFalse(experiments.current(self.db,self.now,other))
        self.assertEqual(studies.get(self.db,self.now,active["id"])["status"],"stopped")
        self.assertEqual(studies.get(self.db,self.now,2)["status"],"proposed")

    def test_mixed_numbers_require_a_scoped_id_and_keep_the_pending_assignment(self):
        studies.act(self.db,self.now,"rpc",dict(DESIGN,subject="CLI",consequential=True))
        self.start("protocol",subject="SDK")
        stop=dict(action="stop_study",reason="Wrong SDK fixture.")
        messages=[dict(body="Check study #1. Stop study #2.")]
        ctx,schema,_=self.offer("coordinator",messages=messages)
        self.assertNotIn("task",ctx["experiments"])
        self.assertTrue(model._matches({"study":"none"},schema))
        for invalid in (stop,dict(stop,id=3),dict(stop,id=True),dict(action="start",reviewers=["marketing"])):
            self.assertFalse(model._matches({"study":invalid},schema))
            self.assertIn("held",self.send("coordinator",invalid,ctx=ctx))
        self.assertIn("Study #2",self.send("coordinator",dict(stop,id=2),ctx=ctx))
        self.assertEqual(studies.get(self.db,self.now,2)["status"],"stopped")
        self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        self.assertEqual(self.offer("coordinator")[0]["experiments"]["task"]["id"],1)

    def test_mixed_actions_follow_each_members_permissions_and_current_revision(self):
        first=self.start("rpc",subject="CLI")
        self.start("protocol",subject="SDK")
        ctx,schema,_=self.offer("rpc",messages=[dict(body="¿Cómo va el estudio #2?")],
                               voice_request=dict(source="Studio call",request="Detén el experimento 1. ¿Y el estudio 999?"))
        stop=dict(action="stop_study",reason="No more test devices.")
        self.assertTrue(model._matches({"study":dict(stop,id=1)},schema))
        for choice in (stop,dict(stop,id=2),dict(stop,id=999)):
            self.assertIn("held",self.send("rpc",choice,ctx=ctx))
        studies.act(self.db,self.now,"owner",dict(action="observe",id=1,revision=first["revision"],
                    numerator=1,denominator=6,source_ref="Updated count"))
        self.assertFalse(experiments.current(self.db,self.now,ctx))
        self.assertIn("held",self.send("rpc",dict(stop,id=1),ctx=ctx))
        self.assertEqual([r["status"] for r in studies.view(self.db,self.now)],["running","running"])

    def test_mixed_stop_share_and_challenge_use_separate_id_lists_on_the_wire(self):
        from studio import cloud_provider
        row=self.close_window(self.paired())
        self.send(row["assigned_reviewers"][0],GOOD)
        self.send("rpc",dict(ADOPT,share=False))
        other=self.start("protocol",subject="SDK")
        messages=[dict(body=f"Compare study #{row['id']} and experiment #{other['id']}.")]
        ctx,schema,_=self.offer("coordinator",messages=messages)
        cloud_provider._strict(schema["properties"]["study"])
        share=dict(action="share",id=row["id"])
        self.assertFalse(model._matches({"study":dict(share,id=other["id"])},schema))
        self.assertFalse(model._matches({"study":dict(action="stop_study",id=row["id"],reason="Old.")},schema))
        self.assertIn("recorded",self.send("coordinator",share,ctx=ctx))
        self.assertEqual(studies.lessons(self.db,self.now)[0]["id"],row["id"])
        ctx=self.offer("coordinator",messages=messages)[0]
        challenge=dict(action="challenge",id=other["id"],reason="Check the baseline.")
        self.assertIn("recorded",self.send("coordinator",challenge,ctx=ctx))
        self.assertTrue(studies.get(self.db,self.now,other["id"])["contested"])

    def test_repeated_number_keeps_single_choice_and_oversized_request_never_truncates(self):
        self.start()
        stop=dict(action="stop_study",reason="No device.")
        many=" ".join(f"Study #{n}." for n in range(1,experiments._MAX_REQUESTS+2))
        ctx,schema,_=self.offer("coordinator",messages=[dict(body=many)])
        self.assertNotIn("study",schema["properties"])
        self.assertIn("held",self.send("coordinator",stop,ctx=ctx))
        ctx=self.offer("coordinator",messages=[dict(body="Study #1?"),dict(body="Stop experiment 1.")])[0]
        self.assertEqual(ctx["experiments"]["requested"]["id"],1)
        self.assertIn("recorded",self.send("coordinator",stop,ctx=ctx))

    def test_partial_references_do_not_default_to_the_first_study(self):
        self.start("rpc",subject="CLI")
        self.start("protocol",subject="SDK")
        stop=dict(action="stop_study",reason="Wrong SDK fixture.")
        for lines in (["Keep study #1 running. Stop #2."],["Keep study #1 running.","Stop #2."],
                      ["Keep study 1 running. Stop 2 instead, the SDK used the wrong fixture."],
                      ["Mantén el estudio 1.","Detén el 2, por favor."],
                      ["Keep study #1 running. Stop the second study."],["Compare studies #1 and #2."]):
            with self.subTest(lines=lines):
                ctx,schema,guide=self.offer("coordinator",messages=[dict(body=s) for s in lines])
                self.assertNotIn("study",schema["properties"])
                self.assertIn("Ask",guide)
                self.assertIn("held",self.send("coordinator",stop,ctx=ctx))
        self.assertEqual([r["status"] for r in studies.view(self.db,self.now)],["running","running"])
        text="Keep project #1, work #1 and task #1. Stop study #2 due to issue #36 in PR #8."
        ctx=self.offer("coordinator",messages=[dict(body=text)])[0]
        self.assertIn("Study #2",self.send("coordinator",stop,ctx=ctx))
        self.assertEqual(studies.get(self.db,self.now,1)["status"],"running")

    def test_full_labels_resolve_before_a_scheduled_turn_and_allow_measurements(self):
        self.start("rpc",subject="CLI")
        self.start("protocol",subject="SDK")
        studies.act(self.db,self.now,"engineering",dict(DESIGN,subject="Release",consequential=True))
        for label in ("study No. 2","study number 2","experiment ID: 2","estudio número 2","experimento n.º 2"):
            with self.subTest(label=label):
                text=f"Check {label}. 2/6 in 14 days, 12.5% below target. $7.25 for 3 of 5 runs. See issue #601 and release 3.1.9."
                ctx=self.offer("coordinator",messages=[dict(body=text)])[0]
                self.assertEqual(ctx["experiments"]["requested"]["id"],2)
                self.assertIsNone(self.send("coordinator","none",ctx=ctx))
                self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        ctx=self.offer("coordinator",messages=[dict(body="Detén el estudio número 2, por favor.")])[0]
        stop=dict(action="stop_study",reason="Study No. 2 used the wrong fixture in build #8.")
        self.assertIn("Study #2",self.send("coordinator",stop,ctx=ctx))
        self.assertEqual(self.action("coordinator","start")["id"],3)

    def test_a_second_message_does_not_supply_a_unit_for_the_first_study_number(self):
        self.start("rpc",subject="CLI")
        ctx=self.offer("coordinator",messages=[dict(body="Check study 1"),dict(body="Hours are in UTC.")])[0]
        self.assertEqual(ctx["experiments"]["requested"]["id"],1)

    def test_a_second_message_cannot_supply_the_study_number(self):
        studies.act(self.db,self.now,"engineering",dict(DESIGN,consequential=True))
        for first in ("Check the study", "Revisa el estudio", "Check study #", "Mira el experimento n.º"):
            with self.subTest(first=first):
                ctx,schema,_=self.offer("coordinator",messages=[dict(body=first),dict(body="1 is the sample size.")])
                self.assertNotIn("task",ctx.get("experiments",{}))
                self.assertNotIn("stop_study",str(schema))
                self.assertIsNone(self.send("coordinator","none",ctx=ctx))
                self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})

    def test_unnumbered_conversation_does_not_inherit_the_next_assignment(self):
        studies.act(self.db,self.now,"engineering",dict(DESIGN,consequential=True))
        for text in ("Stop the second study.","Stop study No. unknown.","How did the experiment go?","Stop study #2.5."):
            with self.subTest(text=text):
                ctx,schema,_=self.offer("coordinator",messages=[dict(body=text)])
                self.assertNotIn("task",ctx.get("experiments",{}))
                self.assertNotIn("stop_study",str(schema))
                self.assertIsNone(self.send("coordinator","none",ctx=ctx))
                self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        design=self.offer("coordinator",messages=[dict(body="Can you propose a study?")])[0]
        self.assertTrue(design["experiments"]["can_propose"])
        self.assertEqual(self.action("coordinator","start")["id"],1)

    def test_study_measurement_is_not_a_scheduled_assignment(self):
        studies.act(self.db,self.now,"engineering",dict(DESIGN,consequential=True))
        for unit in ("1 day","1 %","1 percent","1\u00a0%","1 / 5","1 of 6","1 día","1 por ciento",
                     "1 segundo","1 minuto","1 hora","1 hr","1 seg","1 mes","1 año",
                     "1 month","1 year","1 USD","1 SYS","1 euro","1 dólar","1 €"):
            with self.subTest(unit=unit):
                ctx,schema,_=self.offer("coordinator",messages=[dict(body=f"Study {unit} of the results.")])
                self.assertNotIn("task",ctx.get("experiments",{}))
                self.assertNotIn("stop_study",str(schema))
                self.assertTrue(ctx["experiments"]["can_propose"])
                self.assertIsNone(self.send("coordinator","none",ctx=ctx))
                self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        ctx=self.offer("coordinator",messages=[dict(body="Stop study #1 after release #7.")])[0]
        self.assertEqual(ctx["experiments"]["task"]["id"],1)
        for sentence in ("Revisa el experimento 1 hora después del lanzamiento.",
                         "Check study 1 hour after launch."):
            ctx=self.offer("coordinator",voice_request=dict(source="Studio call",request=sentence))[0]
            self.assertNotIn("task",ctx.get("experiments",{}))
        # A marked ID is unambiguous even when a time unit follows it.
        ctx=self.offer("coordinator",messages=[dict(body="Revisa el estudio #1 horas después.")])[0]
        self.assertEqual(ctx["experiments"]["task"]["id"],1)

    def test_time_and_cost_questions_leave_the_numbered_proposal_due(self):
        self.start("rpc",subject="CLI")
        self.start("protocol",subject="SDK")
        studies.act(self.db,self.now,"engineering",dict(DESIGN,subject="Release",consequential=True))
        questions=[f"¿Puedes revisar el experimento 3 {unit} después del lanzamiento?"
                   for unit in ("segundos","minutos","horas","semanas","meses","años")]
        questions.extend(("Can we review the study 3 hours after launch?", "Check the study 3 seconds later.",
                          "Did we allocate the study 3 SYS per participant?", "Did we charge the study 3 cents?",
                          "¿Asignamos al estudio 3 euros por informe?", "¿Costó el estudio 3 dólares?",
                          "Can we review the experiment 3 business days after launch?",
                          "Did we charge the study 3 US dollars or 3 pounds per report?",
                          "¿Costó el experimento 3 libras esterlinas por informe?",
                          "Can we measure the experiment 3 release cycles later?",
                          "¿Podemos repetir el experimento 3 ciclos más tarde?",
                          "Did we charge the study 3 or 4 USD for compute?",
                          "How much did we allocate to the study: 3 SYS or 4 SYS?",
                          "¿Puedes revisar el experimento 3 o 4 horas después del lanzamiento?",
                          "Did the experiment 3, 4 and 5 days later show a difference?"))
        for question in questions:
            with self.subTest(question=question):
                ctx,schema,_=self.offer("coordinator",messages=[dict(body=question)])
                self.assertNotIn("task",ctx.get("experiments",{}))
                self.assertNotIn("stop_study",str(schema))
                self.assertIsNone(self.send("coordinator","none",ctx=ctx))
                self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        self.assertEqual(self.action("coordinator","start")["id"],3)

    def test_bare_status_lookup_cannot_consume_a_matching_scheduled_offer(self):
        studies.act(self.db,self.now,"engineering",dict(DESIGN,consequential=True))
        ctx=self.offer("coordinator",messages=[dict(body="How is study 1?")])[0]
        self.assertEqual(ctx["experiments"]["requested"]["id"],1)
        self.assertNotIn("task",ctx["experiments"])
        self.assertIsNone(self.send("coordinator","none",ctx=ctx))
        self.assertEqual(experiments.due(self.db,self.now),{"coordinator"})
        self.assertEqual(self.action("coordinator","start")["id"],1)

    def test_conflicting_reason_holds_scheduled_single_and_mixed_stops(self):
        self.start("rpc",subject="CLI")
        self.start("protocol",subject="SDK")
        studies.act(self.db,self.now,"engineering",dict(DESIGN,subject="Release",consequential=True))
        for text,fields,reason in (
                ("Study #1?",{},"Study #2 only."),
                ("Study #1?",{},"Stop #2 only."),
                ("Study 1 and study 2.",dict(id=1),"El estudio número 2 usó otros datos."),
                ("",{},"Stop experiment No. 2.")):
            with self.subTest(text=text):
                ctx=self.offer("coordinator",messages=[dict(body=text)] if text else [])[0]
                stop=dict(action="stop_study",reason=reason,**fields)
                self.assertIn("different study",self.send("coordinator",stop,ctx=ctx))
        self.assertEqual([studies.get(self.db,self.now,i)["status"] for i in (1,2,3)],
                         ["running","running","proposed"])
        owner=studies.get(self.db,self.now,2)
        direct=studies.act(self.db,self.now,"owner",dict(action="stop_study",id=2,revision=owner["revision"],
                           reason="Duplicate of study #1."))
        self.assertEqual(direct["status"],"stopped")

    def test_delayed_share_uses_real_authority_and_existing_review(self):
        row=self.close_window(self.paired())
        self.send(row["assigned_reviewers"][0],GOOD)
        self.send("rpc",dict(ADOPT,share=False))
        self.assertFalse(studies.lessons(self.db,self.now))
        for actor,can_share in (("marketing",False),("rpc",True)):
            ctx=self.offer(actor,messages=[dict(body=f"Publish internally the result of study #{row['id']}")])[0]
            self.assertEqual(ctx["experiments"].get("can_share",False),can_share)
            if not can_share:
                self.assertNotIn(ADOPT["lesson"],str(ctx))
            outcome=self.send(actor,dict(action="share"),ctx=ctx)
            self.assertIn("recorded" if can_share else "held",outcome)
        self.assertEqual(studies.lessons(self.db,self.now)[0]["lesson"],ADOPT["lesson"])

    def test_backlog_rotates_and_both_limits_hold_until_rolling_expiry(self):
        for i in range(3):
            studies.act(self.db,self.now,"rpc",dict(DESIGN,subject="Manual study "+str(i)))
        for ident in (1,2):
            self.assertEqual(experiments.due(self.db,self.now),{"rpc"})
            ctx=self.offer("rpc")[0]
            self.assertEqual(ctx["experiments"]["task"]["id"],ident)
            self.assertIsNone(self.send("rpc","none",ctx=ctx))
        self.assertFalse(experiments.due(self.db,self.now))
        self.assertEqual(self.offer("rpc")[0]["experiments"]["task"]["id"],3)
        actors=[r[0] for r in self.db.execute("SELECT id FROM org_members WHERE id!='rpc' LIMIT 11")]
        for actor in actors:
            studies.act(self.db,self.now,actor,dict(DESIGN,subject=actor))
        for actor in actors[:-1]:
            self.assertIn(actor,experiments.due(self.db,self.now))
            self.send(actor,"none")
        self.now+=store.DAY-1
        self.assertFalse(experiments.due(self.db,self.now))
        self.now+=1
        self.assertEqual(experiments.due(self.db,self.now),{"rpc",actors[-1]})
        self.assertEqual(self.offer("rpc")[0]["experiments"]["task"]["id"],3)
        self.send("rpc","none")
        self.assertEqual(self.offer("rpc")[0]["experiments"]["task"]["id"],1)
        self.send("rpc","none")
        self.assertEqual(self.offer("rpc")[0]["experiments"]["task"]["id"],2)

    def test_a_rejection_blocks_adoption_until_new_independent_counts(self):
        row=self.close_window(self.paired())
        invited,=row["assigned_reviewers"]
        self.assertIn("recorded",self.send(invited,dict(GOOD,finding="reject",change_bp=0,
            reason="The control reference is ambiguous.")))
        ctx=self.offer("coordinator")[0]
        self.assertIn("ambiguous",str(ctx["experiments"]["task"]["dissent"]))
        self.assertIn("held",self.send("coordinator",ADOPT,ctx=ctx))
        self.now+=store.DAY  # Deferred actions are available on a later routine turn only.
        row=self.action("coordinator","resolve",reason="Reviewed the owner reference. Recheck the denominator.")
        self.assertFalse(row["verified"])
        self.assertIn("recorded",self.send(row["assigned_reviewers"][0],GOOD))
        self.assertIn("recorded",self.send("rpc",ADOPT))
        final=studies.get(self.db,self.now,row["id"])
        self.assertEqual([r["decision"] for r in final["reviewers"]],["reject","resolve","verify"])
        self.assertNotEqual(final["reviewers"][0]["evidence_ref"],final["reviewers"][-1]["evidence_ref"])
        self.assertFalse(final["reviewers"][0]["current"])


class HostedStudy(TestCase):
    """No actor selection, no manager grants, no owner messages or paid work."""
    def setUp(self):
        self.enterContext(patch.dict("os.environ",{"STUDIO_MODEL_PROVIDER":"api"},clear=True))
        self.trial=test_org_learning.Onboarding()
        self.addCleanup(self.trial.doCleanups)
        self.trial.setUp()
        self.f=self.trial.f
        self.path=self.f.path
        self.snapshots=[]
        self.moves=[]
        self.before=self.during=None
        self.pick=None
        self.now=NOW
        with store.database(self.path,write=True) as db:
            experiments.install(db)
            db.execute("UPDATE org_control SET enabled=1,budget=96")
        self.restart()

    def restart(self):
        self.swarm=hosted(self.path,Path(__file__).resolve().parents[1]/"sources")
        store.init(self.path,self.now)
        authorize(self.swarm,self.now,self.provider)

    def provider(self,name,model_name,ctx,schema,prompt,*,before_send,**options):
        self.assertEqual(name,"organization_turn")
        self.assertNotIn("Test one quickstart",str(ctx))
        actor=ctx["you"]["id"]
        answer=dict(title="Scope checked",report="No step to take.",signal="waiting",
            focus="Wait for evidence.",memory="",outlook="",revisit_minutes=10080,messages=[],
            read="",reference="",project=dict(action="",id=0,title="",body="",status="",lead_id=""),
            deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0))
        if "management" in schema["properties"]:
            answer.update(team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""))
        if "assessments" in schema["properties"]:
            answer["assessments"]=[dict(member_id=p["id"],receipt=p["receipt"],outcome="waiting",
                reason="Waiting on the observation window. Check at the next routine review.")
                for p in ctx["review_cycle"]["reports"]]
        if "study" in schema["properties"]:
            info=ctx["experiments"]
            answer["study"]=move=self.pick(actor,info) if self.pick else "none"
            if move!="none":
                answer.update(memory="not a finding",report="I already changed this.")
                self.moves.append((actor,move["action"],self.now))
            self.snapshots.append(info)
        self.assertTrue(model._matches(answer,schema),str((actor,answer,schema.get("required"))))
        if self.before:
            self.before()
        before_send()
        if self.during:
            self.during()
        return answer,(30,20)

    def run_turns(self,day,count):
        for i in range(count):
            self.now=self.start_day+day*store.DAY+600*i
            if not org_runtime.process_one(self.swarm,clock=lambda:self.now):
                break
        with store.database(self.path) as db:
            failures=db.execute("SELECT result,member_id,status,charged FROM org_turns WHERE status!='completed'").fetchall()
            self.assertFalse(failures,([tuple(r) for r in failures],self.moves))

    def choose(self,actor,info):
        task=info.get("task")
        if not task:
            if not info.get("cohorts"):
                return "none"
            metric={"spanish-examples":"onboarding_completion","zksys-lab":"return_7d"}.get(actor)
            if not metric or any(m[0]==actor and m[1]=="propose" for m in self.moves):
                return "none"
            self.assertIn(metric,info["cohorts"][0]["metrics"])
            data=dict(DESIGN,source="community",subject=self.project,metric=metric,
                      consequential=metric=="onboarding_completion",artifact="activity",
                      hypothesis="The new label improves "+metric,
                      method="Compare the two opt-in guides. The only change is the network label.")
            for key in ("baseline","baseline_ref","direction"):
                del data[key]
            return data
        op=task["step"]
        if op=="start":
            return dict(action=op,reviewers=task["candidates"][:task["required_reviews"]])
        good=task["metric"]=="onboarding_completion"
        if op=="review":
            self.assertNotIn("change_pp",task)
            self.assertNotIn("meets_threshold",task)
            return GOOD if good else dict(GOOD,change_bp=-5000,finding="missed",
                            reason="Returns fell from 5/6 to 2/6 under the same follow-up window.")
        self.assertEqual(op,"decide")
        self.assertIsNone(task["spend_micros"])
        return ADOPT if good else dict(ADOPT,decision="reject",reason="Fewer deliberate returns.",
            lesson="A clearer setup label alone did not improve follow-up visits in this comparison.")

    def outcomes(self,people,project,count):
        f=self.f
        for i,user in enumerate(people):
            if i:
                f.invite(user,project)
            f.submit(user,"join",consent=True,credit="Private credit")
            f.submit(user,"attempt")
            f.submit(user,"outcome",step="completed" if i<count else "network")

    def test_fourteen_days_across_restarts_organic_choices_and_withdrawal(self):
        f=self.f
        control,trial=f.viewers[:6],f.viewers[6:]
        prior=f.invite(control[0])
        self.outcomes(control,prior,2)
        f.now=NOW+7*store.DAY
        for user in control[:5]:
            f.submit(user,"return",confirmed=True)
        f.now=self.start_day=NOW+14*store.DAY
        self.project=f.invite(trial[0],baseline=prior)
        self.pick=self.choose
        self.run_turns(0,50)
        with store.database(self.path) as db:
            rows=studies.view(db,self.now)
            self.assertEqual([(r["status"],r["predeclared"]) for r in rows],[("running",True)]*2,self.moves)
            self.assertFalse(experiments.due(db,self.now))
        f.now=self.now+1
        self.outcomes(trial,self.project,5)
        for day in range(1,15):
            f.now=self.now=self.start_day+day*store.DAY
            if day in (3,7,14):
                self.restart()
            if day==7:
                for user in trial[:2]:
                    f.submit(user,"return",confirmed=True)
            if day<14:
                with store.database(self.path) as db:
                    self.assertFalse(experiments.due(db,self.now))
                    self.assertFalse(studies.lessons(db,self.now))
            self.run_turns(day,60 if day in (7,14) else 4)
        self.restart()
        with store.database(self.path) as db:
            rows={r["metric"]:r for r in studies.view(db,self.now)}
            self.assertEqual([rows[k]["status"] for k in ("onboarding_completion","return_7d")],
                             ["kept","stopped"],self.moves)
            self.assertEqual(studies.summary(db,self.now)["verified"],2)
            self.assertIsNone(studies.summary(db,self.now)["spend_micros"])
            self.assertEqual(len(studies.lessons(db,self.now)),2)
            self.assertEqual(len(self.moves),9)
            self.assertFalse(experiments.due(db,self.now))
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE member_id='owner'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body='not a finding'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_milestones").fetchone())
            self.assertNotIn("Private credit",str(self.snapshots))
            self.assertNotIn("example.invalid",str(self.snapshots))
            earlier=packet(db,self.now,"rpc")[0]
            self.assertEqual({v["decision"] for v in earlier["experiments"]["lessons"]},{"adopt","reject"})
        f.now=self.now=self.now+1
        f.submit(control[0],"withdraw")
        self.restart()
        with store.database(self.path,write=True) as db:
            self.assertFalse(experiments.current(db,self.now,earlier))
            self.assertFalse(studies.lessons(db,self.now))
            self.assertEqual(experiments.tick(db,self.now),2)
            self.assertEqual(studies.summary(db,self.now)["counts"],{"withdrawn":2})
            self.assertFalse(experiments.due(db,self.now))

    def test_owner_stop_before_send_prevents_proposal_and_charge(self):
        self.pick=lambda *_: DESIGN
        def stop():
            with store.database(self.path,write=True) as db:
                db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
                store.interrupt(db,self.now)
        self.before=stop
        self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:self.now))
        self.restart()
        self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:self.now+3600))
        with store.database(self.path) as db:
            self.assertFalse(studies.view(db,self.now))
            self.assertEqual(org_runtime.allowance(db,self.now)["calls"],0)
            self.assertFalse(experiments.due(db,self.now))

    def test_two_owner_messages_stop_only_the_second_study_after_restart(self):
        from studio import org_chat, organization
        with store.database(self.path,write=True) as db:
            for actor,subject in (("rpc","CLI"),("protocol","SDK")):
                row=studies.act(db,self.now,actor,dict(DESIGN,subject=subject))
                studies.act(db,self.now,actor,dict(action="start",id=row["id"],revision=row["revision"],
                            reviewers=["operations"]))
        for i,line in enumerate(("Keep study #1 running.","Stop study #2. Wrong SDK fixture.")):
            with store.database(self.path) as db:
                version=store.settings(db)["version"]
            organization.act(self.swarm,dict(action="message",member_id="coordinator",body=line,
                             version=version,request_id=f"study-{i}"),now=self.now)
        self.pick=lambda *_:dict(action="stop_study",id=2,reason="Wrong SDK fixture.")
        self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:self.now))
        self.restart()
        with store.database(self.path) as db:
            self.assertEqual(studies.get(db,self.now,1)["status"],"running")
            self.assertEqual(studies.get(db,self.now,2)["status"],"stopped")
            replies=[m["body"] for m in org_chat.history(db,self.now,"dm:coordinator")["items"] if m.get("answers")]
            self.assertEqual(len(replies),1)
            self.assertIn("Study #2",replies[0])

    def test_deferred_numbered_question_leaves_unrelated_wake_due_after_restart(self):
        with store.database(self.path,write=True) as db:
            for actor,subject in (("rpc","CLI"),("protocol","SDK")):
                row=studies.act(db,self.now,actor,dict(DESIGN,subject=subject))
                studies.act(db,self.now,actor,dict(action="start",id=row["id"],revision=row["revision"]))
            studies.act(db,self.now,"engineering",dict(DESIGN,subject="Release",consequential=True))
            store.event(db,self.now,"owner","message","Question","Has study No. 2 reached its target?",
                        peer="coordinator",notify=True)
        self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:self.now))
        self.assertEqual(self.snapshots[0]["requested"]["id"],2)
        self.now+=120
        self.restart()
        with store.database(self.path) as db:
            self.assertEqual(experiments.due(db,self.now),{"coordinator"})
            self.assertEqual(studies.get(db,self.now,3)["status"],"proposed")
            self.assertEqual(studies.get(db,self.now,2)["status"],"running")

    def test_pending_member_does_not_bypass_owner_reserve(self):
        with store.database(self.path,write=True) as db:
            studies.act(db,self.now,"rpc",DESIGN)
            db.execute("UPDATE org_control SET reserve=budget")
        self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:self.now))
        with store.database(self.path) as db:
            self.assertEqual(org_runtime.allowance(db,self.now)["calls"],0)
            self.assertEqual(studies.view(db,self.now)[0]["status"],"proposed")

    def test_changed_task_before_send_and_during_response_preserve_actual_usage(self):
        for index in range(2):
            self.now+=120
            with store.database(self.path,write=True) as db:
                row=studies.act(db,self.now,"rpc",dict(DESIGN,subject="task-"+str(index)))
                db.execute("UPDATE org_minds SET next_at=?,review_at=?",(self.now+store.DAY,)*2)
            def cancel():
                with store.database(self.path,write=True) as db:
                    studies.act(db,self.now,"owner",dict(action="stop_study",id=row["id"],revision=1,
                                reason="Owner withdrew this request."))
            self.before=cancel if not index else None
            self.during=cancel if index else None
            self.pick=lambda a,info:dict(action="start",reviewers=info["task"]["candidates"][:1])
            self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:self.now))
            self.restart()
            with store.database(self.path) as db:
                turn=db.execute("SELECT * FROM org_turns ORDER BY id DESC LIMIT 1").fetchone()
                self.assertEqual((turn["member_id"],turn["status"],turn["charged"]),("rpc","interrupted",index))
                self.assertEqual(studies.get(db,self.now,row["id"])["status"],"stopped")
                self.assertFalse(experiments.due(db,self.now))
                self.assertFalse(db.execute("SELECT 1 FROM org_notes").fetchone())

    def test_recovered_wake_does_not_reset_member_agenda_or_spin(self):
        with store.database(self.path,write=True) as db:
            studies.act(db,self.now,"rpc",DESIGN)
            db.execute("UPDATE org_minds SET next_at=?,review_at=?",(self.now+store.DAY,)*2)
        self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:self.now))
        self.restart()
        self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:self.now+120))
        with store.database(self.path) as db:
            self.assertEqual(store.member(db,"rpc")["next_at"],self.now+store.DAY)
            self.assertEqual(org_runtime.allowance(db,self.now)["calls"],1)
            self.assertFalse(experiments.due(db,self.now))

    def test_pending_observation_after_proposal_blocks_registration(self):
        f=self.f
        control,trial=f.viewers[:6],f.viewers[6:]
        prior=f.invite(control[0])
        self.outcomes(control,prior,2)
        f.now=self.now=NOW+14*store.DAY
        self.project=f.invite(trial[0],baseline=prior)
        actor="spanish-examples"
        with store.database(self.path,write=True) as db:
            ctx,schema,_=packet(db,self.now,actor)
            idea=self.choose(actor,ctx["experiments"])
            self.assertTrue(model._matches(dict(study=idea),schema))
            self.assertIn("recorded",experiments.apply(db,store.member(db,actor),self.now,ctx,dict(study=idea)))
            ctx=packet(db,self.now,"coordinator")[0]
            step=dict(action="start",reviewers=ctx["experiments"]["task"]["candidates"][:2])
        f.submit(trial[0],"join",consent=True)
        f.submit(trial[0],"attempt")
        with store.database(self.path,write=True) as db:
            self.assertIn("held",experiments.apply(db,store.member(db,"coordinator"),self.now,
                                                    ctx,dict(study=step)))
            self.assertEqual(studies.get(db,self.now,1)["status"],"proposed")
            self.assertEqual(db.execute("SELECT count(*) FROM org_community_members WHERE project=?",
                                       (self.project,)).fetchone()[0],1)
            self.assertFalse(studies.lessons(db,self.now))
