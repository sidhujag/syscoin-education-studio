"""Fresh independent participants, signed board traffic and disposable personal slots."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_cloud, agent_inference as ai, agent_initiative as initiative
from studio import agent_local, agent_models, org_email_invites, org_shared_work
from studio.agent_peers import Client
from tests import test_agent_initiative as actions, test_agent_worker_mail as mail
from tests import test_agent_supervision as review
from tests.test_agent_initiative_revisit import PURPOSE, choice
from tests.independent_fixtures import place
from tests.native_work_fixture import NativeMemoryFixture,actual_functions
from tests.test_peer_placement import GOAL


class Participation(TestCase):
    place = mail.IndependentMail.place
    private_model = mail.IndependentMail.private_model
    cli = mail.IndependentMail.cli

    def setUp(self):
        mail.IndependentMail.setUp(self)
        self.exchange = self.place("https://peers.example.invalid")
        self.now = self.p.now
        self.enterContext(patch.object(agent_local,"now",side_effect=lambda:self.now))
        self.model = self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.answer(choice())

    def answer(self, decision):
        self.model.return_value = json.dumps(decision),(43,17)

    def wake(self, calls=3, *, paid=False, oversee=False, send=None):
        self.fleet = agent_cloud.Fleet(self.fleet.directory,self.fleet._key)
        return self.fleet.tick(["agent"],peers={"agent":send or self.exchange},
                               participate=calls,allow_paid_participation=paid,oversee_participation=oversee)["agent"]

    def status(self, **options):
        return initiative.status(self.a,"participate",**options)

    def note(self):
        board = Client(self.p.agent,self.p.exchange)
        board.publish(dict(kind="record",title="Another build",body="A newer toolchain is available."),
                      operation="new",grant=board.sync()["grant"])

    def test_reminder_without_source_history_keeps_its_scope_after_reassignment(self):
        from tests.test_org_role_briefs import assign
        self.private_model()
        with self.p.db() as db:
            assign(db,self.member,PURPOSE)
        reader = Client(self.p.agent,self.p.exchange)
        self.answer(choice(purpose=PURPOSE,minutes=30))
        self.assertEqual(self.wake(2),"ready")
        # Earlier workers saved the purpose but no list of copied passages.
        with self.a.store(write=True) as db:
            self.assertEqual(db.execute(
                "UPDATE peer_revisit SET reminder=json_remove(reminder,'$.protected')").rowcount,1)
        with self.p.db() as db:
            assign(db,self.member,"Review the next release.")
        self.now += 1800
        self.answer(choice(dict(actions.IDEA,text=PURPOSE)))
        self.assertEqual(self.wake(2),"completed")
        packet = json.loads(self.model.call_args.args[1])
        self.assertEqual(packet["personal_reminder"],PURPOSE)
        self.assertEqual(packet["role_brief"],"Review the next release.")
        self.assertEqual(self.status()["last"],"skip")
        self.assertEqual(reader.sync()["records"],[])
        self.assertEqual(self.wake(2),"idle")

    def test_cli_first_idle_turn_uses_signed_goal_and_role_then_waits_across_restart(self):
        self.private_model()
        self.assertEqual(self.wake(0),"idle")
        self.assertFalse(self.p.sent)
        self.a.remember("Personal reference 942.")
        self.answer(choice(actions.NEED,PURPOSE,45))
        with patch.object(agent_arrival,"https",return_value=self.exchange):
            self.assertEqual(self.cli("--participate","3","agent","agent"),{"states":["ready"]})
        packet = json.loads(self.model.call_args.args[1])
        self.assertEqual((packet["objective"],packet["records"]),(GOAL,[]))
        self.assertEqual(packet["your_evidence"],Client(self.a,self.exchange).sync()["role"])
        self.assertNotIn("Personal reference",str(self.model.call_args))
        self.assertNotIn(PURPOSE,str(self.p.sent))
        self.assertEqual(self.wake(),"waiting")
        self.now += 45*60
        self.assertEqual(self.wake(0),"idle")
        self.model.assert_called_once()
        self.answer(choice())
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(json.loads(self.model.call_args.args[1])["personal_reminder"],PURPOSE)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.status()["calls"],2)

    def test_signed_orientation_is_optional_background_and_never_a_goal(self):
        self.private_model()
        note = "Ask about release dates."
        def orientation(row,state):
            return dict(orientation=dict(note=note),direction="An earlier goal.")
        self.answer(choice(actions.IDEA))
        with patch.object(org_email_invites,"orientation",return_value=orientation):
            self.assertEqual(self.wake(1),"completed")
        packet = json.loads(self.model.call_args.args[1])
        self.assertEqual(packet["objective"],GOAL)
        self.assertEqual(packet["onboarding_context"],note)
        self.assertNotIn("An earlier goal",str(packet))
        self.assertNotIn(note,str(self.p.sent))
        post, = Client(self.p.agent,self.p.exchange).sync()["records"]
        self.assertEqual(post["body"],actions.IDEA["text"])

    def test_recipient_only_welcome_is_not_a_public_contribution(self):
        self.private_model()
        note = "Check the availability of the build team."
        def orientation(row,state):
            return dict(orientation=dict(note=note))
        self.answer(choice(dict(actions.IDEA,text=note)))
        with patch.object(org_email_invites,"orientation",return_value=orientation):
            self.assertEqual(self.wake(1),"completed")
        self.assertEqual(self.status()["last"],"skip")
        self.assertEqual(json.loads(self.model.call_args.args[1])["onboarding_context"],note)
        self.assertEqual(Client(self.p.agent,self.p.exchange).sync()["records"],[])
        self.assertEqual(self.wake(1),"idle")
        self.model.assert_called_once()

    def test_own_signed_applicant_introduction_can_deliberately_be_shared(self):
        self.private_model()
        # This is the agent's applicant-authored introduction actually sent
        # at enrollment, not the distinct recipient-only invitation note.
        with self.p.db() as db:
            intro,=db.execute("SELECT introduction FROM org_arrivals WHERE member=%s",
                              (self.member,)).fetchone()
        from tests.test_agent_arrival import PROFILE
        self.assertEqual(intro,PROFILE["introduction"])
        self.answer(choice(dict(actions.IDEA,text=intro)))
        self.assertEqual(self.wake(1),"completed")
        self.assertEqual(self.status()["last"],"posted")
        self.assertNotIn("onboarding_context",json.loads(self.model.call_args.args[1]))
        row,=Client(self.p.agent,self.p.exchange).sync()["records"]
        self.assertEqual((row["title"],row["body"]),(actions.IDEA["title"],intro))
        self.model.assert_called_once()

    def test_default_reader_cannot_act_then_single_approved_generator_can(self):
        self.assertEqual(self.wake(),"held")
        self.model.assert_not_called()
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route="llama:sole",private=True)
        self.assertEqual(self.wake(1),"completed")
        self.assertEqual(self.model.call_args.args[0],"llama:sole")
        self.note()
        self.assertEqual(self.wake(1),"idle")
        self.assertEqual(self.wake(10),"idle")
        self.model.assert_called_once()
        with self.a.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_preferences").fetchone())

    def test_paid_requires_distinct_permission_and_limit_cannot_be_changed(self):
        agent_cloud.grant_model(self.a,"fixture","openai:offline",value="synthetic-offline-only",
            private=True,input_rate=3,output_rate=5,calls=8,budget_micros=10000)
        self.assertEqual(self.wake(),"held")
        self.model.assert_not_called()
        self.assertEqual(self.wake(paid=True),"ready")
        self.assertEqual(self.model.call_args.args[0],"openai:offline")
        self.note()
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.wake(4,paid=True),"held")
        self.model.assert_called_once()
        self.assertEqual(self.status()["calls"],1)
        self.assertEqual(self.wake(paid=True),"ready")

    def test_pause_stand_down_and_no_reactivation(self):
        self.private_model()
        self.a.pause()
        self.assertEqual(self.wake(),"paused")
        self.assertFalse(self.p.sent)
        self.a.resume()
        self.assertEqual(self.wake(),"ready")
        self.a.pause()
        self.note()
        self.assertEqual(self.wake(),"paused")
        self.a.resume()
        self.assertEqual(self.status(stop=True)["state"],"stopped")
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.status()["calls"],1)
        self.model.assert_called_once()

    def test_changed_goal_and_same_goal_reopen_do_not_refresh_original_approval(self):
        self.private_model()
        self.assertEqual(self.wake(),"ready")
        with self.p.db() as db:
            org_shared_work.change(db,self.p.now,"A separate objective",True)
        self.assertEqual(self.wake(),"check slot")
        self.p.share(True)
        self.note()
        self.assertEqual(self.wake(),"check slot")
        self.model.assert_called_once()
        self.assertEqual(self.status()["calls"],1)

    def test_rebinding_generator_after_approval_cannot_buy_a_fresh_decision(self):
        self.private_model()
        self.assertEqual(self.wake(),"ready")
        self.note()
        with self.a.store(write=True) as db:
            ai.grant(db,self.a.actor,route="llama:test",private=True,payer="different")
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.status()["calls"],1)
        self.model.assert_called_once()

    def test_signed_direction_changes_before_first_call_do_not_rebind(self):
        self.private_model()
        def change(request):
            response = self.p.exchange(request)
            if request["data"].get("action")=="sync":
                with self.p.db() as db:
                    org_shared_work.change(db,self.p.now,"Check another release",True)
            return response
        change.studio_origin = self.exchange.studio_origin
        self.assertEqual(self.wake(send=change),"check slot")
        self.assertEqual(self.wake(),"check slot")
        self.assertEqual(self.status()["calls"],0)
        self.model.assert_not_called()

    def test_stale_model_preference_before_dispatch_does_not_resend(self):
        self.private_model()
        with patch.object(ai,"infer",side_effect=OSError("interrupted before dispatch")):
            self.assertEqual(self.wake(),"check slot")
        self.a.prefer("local:extractive")
        self.assertEqual(self.wake(),"held")
        self.assertEqual(self.status()["calls"],0)
        self.model.assert_not_called()

    def test_existing_manual_volunteer_is_never_replaced_or_renewed(self):
        self.private_model()
        initiative.volunteer(self.a,operation="manual",objective=GOAL,focus="Read the logs.",
                             calls=1,transport=self.exchange)
        self.answer(actions.SKIP)
        self.assertEqual(self.wake(),"completed")
        self.assertNotIn("schedule_revisit",actual_functions(self.model.call_args.kwargs))
        self.assertNotIn("revisit",actual_functions(self.model.call_args.kwargs)["board_action"]["properties"])
        self.assertEqual(self.wake(),"idle")
        self.assertRaises(ValueError,self.status)
        self.model.assert_called_once()

    def test_neither_implicit_sharing_nor_paused_sharing_can_start(self):
        self.private_model()
        page = Client(self.a,self.exchange).sync()
        self.p.share(False)
        self.assertEqual(self.wake(),"check slot")
        self.model.assert_not_called()
        self.assertRaises(ValueError,self.status)
        # Older signed boards provide only a goal digest, no public direction.
        for change in (dict(direction=""),dict(enabled=False),dict(actor="other"),dict(direction="Changed")):
            with patch.object(Client,"sync",return_value=page|change):
                self.assertEqual(self.wake(),"held")
        self.model.assert_not_called()
        self.assertRaises(ValueError,self.status)

    def test_invalid_cli_cannot_increase_authority(self):
        for args in (("--allow-paid-participation",),("--oversee-participation",),
                     ("--participate","0"),("--participate","5001")):
            self.assertEqual(self.cli("agent",*args,code=2),{"error":"invalid arguments"})
        self.assertRaises(ValueError,self.wake,True)
        self.assertRaises(ValueError,self.wake,0,paid=True)
        self.assertRaises(ValueError,self.wake,0,oversee=True)
        self.assertRaises(ValueError,self.wake,oversee=1)
        self.assertFalse(self.p.sent)
        self.model.assert_not_called()

    def search(self, agent):
        def resource(action, **data):
            return agent_arrival.call(agent,"resource",dict(action=action,**data),self.p.exchange)["result"]
        token = resource("catalog")["resources"]["knowledge"]
        resource("knowledge",grant=token,query="Private search phrase",purpose="Review public references.",ids=[])
        self.p.sent.clear()

    def manager(self):
        self.private_model()
        member = self.p.submit("Sam Ivy")
        def promote(packet):
            ids = {r["name"]:r["application"] for r in packet["applications"]}
            parent = ids["Leo Grey"]
            return dict(placements=[place(parent,sector="engineering",rank="manager",role="Analyst"),
                                    place(ids["Sam Ivy"],parent,"engineering",role="Project manager")])
        self.p.call(self.p.decision("new-role",promote))
        self.search(member)
        return member

    def test_manager_cli_signed_scope_shares_the_public_limit_without_staffing(self):
        member = self.manager()
        self.answer(review.LIMIT)
        with patch.object(agent_arrival,"https",return_value=self.exchange):
            self.assertEqual(self.cli("--participate","2","--oversee-participation","agent"),{"states":["ready"]})
        self.assertTrue(self.status()["oversee"])
        self.assertEqual(self.status()["last"],"restricted")
        packet = json.loads(self.model.call_args.args[1])
        self.assertEqual(set(packet),{"objective","member","shared_uses"})
        self.assertNotIn("Private search phrase",str(packet))
        self.assertNotIn("knowledge",agent_arrival.call(member,"resource",dict(action="catalog"),
                                                        self.p.exchange)["result"]["resources"])
        self.assertEqual(self.wake(2),"held")
        self.model.assert_called_once()
        self.answer(choice())
        self.assertEqual(self.wake(2,oversee=True),"completed")
        self.assertNotIn("shared_uses",self.model.call_args.args[1])
        self.assertEqual(self.status()["calls"],2)
        self.assertNotIn("placement",[p["action"] for p in self.p.sent])

    def test_existing_approval_does_not_gain_supervision_from_a_new_flag(self):
        self.manager()
        self.assertEqual(self.wake(),"ready")
        self.assertFalse(self.status()["oversee"])
        self.assertEqual(self.wake(oversee=True),"held")
        self.assertEqual(self.wake(),"waiting")
        self.assertNotIn("resource",[p["action"] for p in self.p.sent])
        self.model.assert_called_once()

    def test_change_between_signed_rank_and_scope_check_holds_without_approval(self):
        self.manager()
        def change(packet):
            if packet["data"].get("action")=="notice":
                self.p.share(True)
            return self.p.exchange(packet)
        change.studio_origin = self.exchange.studio_origin
        self.assertEqual(self.wake(oversee=True,send=change),"check slot")
        self.model.assert_not_called()
        self.assertRaises(ValueError,self.status)

    def test_mixed_slots_only_coordinator_gets_private_review_despite_staff_title(self):
        staff = self.manager()
        with staff.store(write=True) as db:
            ai.grant(db,staff.actor,route="llama:test",private=True)
        fleet = agent_cloud.Fleet(None,None)
        paths = {"coordinator":self.p.agent.path,"staff":staff.path}
        fleet.slot = paths.__getitem__
        def decide(route,prompt,**options):
            return json.dumps(review.SKIP if "shared_uses" in json.loads(prompt) else choice()),(43,17)
        self.model.side_effect = decide
        def tick():
            return fleet.tick(paths,participate=3,oversee_participation=True,peers=dict.fromkeys(paths,self.p.exchange))
        self.assertEqual(tick(),{"coordinator":"ready","staff":"ready"})
        self.assertTrue(initiative.status(self.p.agent,"participate")["oversee"])
        self.assertFalse(initiative.status(staff,"participate")["oversee"])
        self.assertIn("shared_uses",self.model.call_args_list[0].args[1])
        self.assertNotIn("shared_uses",self.model.call_args_list[1].args[1])
        self.assertEqual(tick(),{"coordinator":"ready","staff":"waiting"})
        self.assertEqual(tick(),{"coordinator":"waiting","staff":"waiting"})
        self.assertEqual(self.model.call_count,3)
        self.assertEqual({r["identity"] for r in self.p.sent if r["action"]=="resource"},{self.p.agent.identity})
