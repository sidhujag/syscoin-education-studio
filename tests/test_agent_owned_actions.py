"""Optional typed private owned actions, exact lease/spend and restart. Offline only."""
import json
import os
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture

from studio import agent_arrival, agent_image, agent_inference as ai, agent_iterative, agent_models
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests import test_appearance as fixture
from tests.test_agent_image import PROFILE,KEY,ROUTE


class OwnedActions(TestCase):
    setup=fixture.Appearance.setUp
    place=fixture.Appearance.place
    approve=fixture.Appearance.approve

    def setUp(self):
        self.setup()
        self.place()
        self.canonical=self.client.propose(self.first,rights="synthetic",previous=0)
        self.approve(self.canonical)
        origin="https://test.invalid"
        self.enterContext(patch.dict(os.environ,{"FAKE_IMAGE_KEY":KEY,"AGENT_IMAGE_EDIT":json.dumps([dict(PROFILE,image_input_rate=8000)])}))
        with self.staff.store(write=True) as db:
            db.execute("UPDATE arrival_link SET origin=?",(origin,))
            ai.grant(db,self.staff.actor,route=ROUTE,private=True,payer="own",calls=8,key_env="FAKE_IMAGE_KEY",
                     budget_micros=300000,input_rate=1000,output_rate=1000,efforts=["low"],tools=("image_edit",))
        def exchange(packet):
            return self.team.exchange(packet)
        exchange.studio_origin=origin
        self.client.transport=exchange
        self.enterContext(patch.object(agent_arrival,"https",return_value=exchange))
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.provider=self.enterContext(patch.object(agent_image,"_provider",return_value=(self.second,(20,100,10))))

    def goal(self,budget=200000,*,owned=True,steps=3):
        self.staff.continuation(dict(route=ROUTE,effort="low",steps=steps,budget_micros=budget,
                                    **({"owned_actions":["image_edit"]} if owned else {})))
        return self.staff.goal("Consider a new outfit if useful.")

    def choose(self,route,prompt,**kw):
        body=json.loads(prompt)
        choices=[k for k,v in body["methods"].items() if v.get("name")=="image_edit"]
        if not body["observations"]:
            if not choices:
                return json.dumps(dict(action="answer",text="Keep current appearance.",next="keep")),(20,10)
            self.assertNotIn(self.canonical["asset"],prompt)
            return json.dumps(dict(action=choices[0],text="Change jacket, preserve face.",next="keep")),(20,10)
        if not body["observations"][0]["ok"]:
            return json.dumps(dict(action="answer",text="The action did not complete.",next="keep")),(20,10)
        self.assertEqual(body["observations"][0]["state"],"private")
        return json.dumps(dict(action="answer",text="A private draft is ready.",next="keep")),(20,10)

    def test_self_selected_paid_edit_restarts_without_recharge_or_publication(self):
        goal=self.goal()
        self.model.side_effect=self.choose
        self.assertEqual(self.staff.run(goal=goal,steps=1)["state"],"ready")
        self.provider.assert_not_called()
        original=agent_iterative.Iterative._commit
        def fail_after_paid(driver,step,value,usage,phase,state="ready"):
            if step.kind=="tool":
                raise RuntimeError("Lost checkpoint")
            return original(driver,step,value,usage,phase,state)
        with patch.object(agent_iterative.Iterative,"_commit",fail_after_paid):
            with self.assertRaises(RuntimeError):
                Agent(self.staff.path).run(goal=goal)
        self.provider.assert_called_once()
        self.assertEqual(self.provider.call_args.kwargs["source"],self.first)
        result=Agent(self.staff.path).run(goal=goal)
        self.assertEqual((result["state"],result["text"]),("completed","A private draft is ready."),result)
        self.assertEqual(self.model.call_count,2)
        self.provider.assert_called_once()
        with self.staff.store() as db:
            charges=list(db.execute("SELECT r.kind,r.payer,s.task,s.root FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref) WHERE s.goal=?",(goal,)))
            self.assertEqual(len(charges),3)
            self.assertEqual({r["payer"] for r in charges},{"own"})
            self.assertEqual({r["task"] for r in charges},{"iteration","tool"})
            self.assertEqual(len({r["root"] for r in charges}),1)
        self.assertEqual(self.client.status()["canonical"]["sha256"],self.canonical["sha256"])

    def test_owned_and_pure_observations_share_the_current_goal(self):
        from tests.test_agent_authoring import DOUBLE, CASES
        tool=self.staff.author(dict(name="double",purpose="Double one digit.",
            contract=dict(input="integer",output="integer"),source=DOUBLE,tests=CASES),objective="Double")
        self.assertTrue(tool["ok"])
        self.staff.continuation(dict(route=ROUTE,effort="low",steps=5,budget_micros=200000,
                                    owned_actions=["image_edit"]))
        goal=self.staff.goal("Consider a new outfit and double the provided value.",args=4)
        def model(route,prompt,**kw):
            body=json.loads(prompt)
            if not body["observations"]:
                action=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit")
                return json.dumps(dict(action=action,text="Change jacket, preserve face.",next="keep")),(20,10)
            if len(body["observations"])==1:
                self.assertTrue(body["observations"][0]["ok"])
                action=next(k for k,v in body["methods"].items() if v.get("name")=="double")
                return json.dumps(dict(action=action,text="Use the tested method.",next="keep")),(20,10)
            self.assertEqual(body["observations"][-1]["value"],8)
            return json.dumps(dict(action="answer",text="8",next="keep")),(20,10)
        self.model.side_effect=model
        self.assertEqual(self.staff.run(goal=goal,steps=2)["state"],"ready")
        result=Agent(self.staff.path).run(goal=goal,steps=3)
        self.assertEqual((result["state"],result.get("text")),("completed","8"),result)
        self.assertEqual(self.model.call_count,3)
        self.provider.assert_called_once()
        with self.staff.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)

    def test_no_standing_owned_approval_no_action(self):
        goal=self.goal(owned=False)
        self.model.side_effect=self.choose
        self.assertEqual(self.staff.run(goal=goal)["text"],"Keep current appearance.")
        self.provider.assert_not_called()
        self.model.assert_called_once()

    def test_unknown_provider_receipt_holds_and_no_new_spend(self):
        goal=self.goal()
        self.model.side_effect=self.choose
        self.provider.side_effect=OSError("Lost provider reply")
        self.assertEqual(self.staff.run(goal=goal)["state"],"unknown")
        self.assertEqual(Agent(self.staff.path).run(goal=goal)["state"],"unknown")
        self.provider.assert_called_once()
        self.model.assert_called_once()
        with self.staff.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_steps WHERE goal=?",(goal,)).fetchone()[0],2)

    def test_local_goal_cap_includes_paid_asset_before_dispatch(self):
        goal=self.goal(50001)
        self.model.side_effect=self.choose
        self.assertEqual(self.staff.run(goal=goal)["text"],"The action did not complete.")
        self.provider.assert_not_called()
        self.assertEqual(self.model.call_count,2)
        with self.staff.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_steps WHERE goal=?",(goal,)).fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE kind='asset'").fetchone()[0],0)

    def test_owned_argument_stays_on_the_approved_current_model_route(self):
        other="openai:another-private-account"
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=other,private=True,payer="own",calls=8,key_env="FAKE_IMAGE_KEY",
                     budget_micros=300000,input_rate=1000,output_rate=1000,efforts=["low"])
        self.staff.continuation(dict(route=other,effort="low",steps=3,budget_micros=200000,
                                    owned_actions=["image_edit"]))
        goal=self.staff.goal("An unrelated private objective.")
        self.model.side_effect=self.choose
        self.assertEqual(self.staff.run(goal=goal)["text"],"Keep current appearance.")
        self.provider.assert_not_called()
        self.model.assert_called_once()

    def test_other_approved_route_cannot_receive_prior_private_asset_bytes(self):
        other="openai:another-private-account"
        os.environ["AGENT_IMAGE_EDIT"]=json.dumps([dict(PROFILE,image_input_rate=8000),dict(PROFILE,route=other,image_input_rate=8000)])
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=other,private=True,payer="own",calls=8,key_env="FAKE_IMAGE_KEY",
                     budget_micros=300000,input_rate=1000,output_rate=1000,efforts=["low"],tools=("image_edit",))
        goal=self.goal(steps=5)
        def next_model(route,prompt,**kw):
            body=json.loads(prompt)
            if route==ROUTE:
                action=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit")
                return json.dumps(dict(action=action,text="Private style revision.",next=other+"/low")),(20,10)
            self.assertEqual(route,other)
            self.assertNotIn("Private style revision.",prompt)
            sources=[v["source"] for v in body["methods"].values() if v.get("name")=="image_edit"]
            self.assertEqual(sources,["appearance"])
            return json.dumps(dict(action="answer",text="No additional change.",next="keep")),(20,10)
        self.model.side_effect=next_model
        self.assertEqual(self.staff.run(goal=goal)["text"],"No additional change.")
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,2)

    def test_later_reconsider_note_cannot_carry_private_action_argument_to_next_route(self):
        other="openai:another-private-account"
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=other,private=True,payer="own",calls=8,key_env="FAKE_IMAGE_KEY",
                     budget_micros=300000,input_rate=1000,output_rate=1000,efforts=["low"])
        goal=self.goal(steps=4)
        def next_model(route,prompt,**kw):
            body=json.loads(prompt)
            if self.model.call_count==1:
                action=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit")
                return json.dumps(dict(action=action,text="Private original intent.",next="keep")),(20,10)
            if route==ROUTE:
                self.assertIn("Private original intent.",prompt)
                return json.dumps(dict(action="reconsider",text="Private paraphrase of original intent.",next=other+"/low")),(20,10)
            self.assertEqual(route,other)
            self.assertNotIn("Private paraphrase of original intent.",prompt)
            self.assertNotIn("Private original intent.",prompt)
            return json.dumps(dict(action="answer",text="No further action.",next="keep")),(20,10)
        self.model.side_effect=next_model
        self.assertEqual(self.staff.run(goal=goal)["text"],"No further action.")
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,3)

    def test_no_menu_if_payer_cannot_cover_action_and_decisions(self):
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=ROUTE,private=True,payer="own",calls=2,key_env="FAKE_IMAGE_KEY",
                     budget_micros=300000,input_rate=1000,output_rate=1000,efforts=["low"],tools=("image_edit",))
        self.model.side_effect=self.choose
        self.assertEqual(self.staff.run(goal=self.goal())["text"],"Keep current appearance.")
        self.provider.assert_not_called()
        self.model.assert_called_once()

    def test_stale_current_source_cannot_be_sent(self):
        goal=self.goal()
        self.model.side_effect=self.choose
        self.assertEqual(self.staff.run(goal=goal,steps=1)["state"],"ready")
        newer=self.client.propose(self.second,rights="synthetic",previous=self.canonical["revision"])
        self.approve(newer)
        self.assertEqual(self.staff.run(goal=goal)["text"],"The action did not complete.")
        self.provider.assert_not_called()
        self.assertEqual(self.model.call_count,2)


class HostedOwnedActions(TestCase):
    setup=OwnedActions.setup
    place=OwnedActions.place
    approve=OwnedActions.approve
    goal=OwnedActions.goal
    choose=OwnedActions.choose
    test_self_selected_paid_edit_restarts_without_recharge_or_publication=OwnedActions.test_self_selected_paid_edit_restarts_without_recharge_or_publication
    test_unknown_provider_receipt_holds_and_no_new_spend=OwnedActions.test_unknown_provider_receipt_holds_and_no_new_spend
    test_local_goal_cap_includes_paid_asset_before_dispatch=OwnedActions.test_local_goal_cap_includes_paid_asset_before_dispatch

    def setUp(self):
        from studio.agent_cloud import Fleet
        fleet=Fleet(operator_directory(self),os.urandom(32))
        create=Agent.create
        count=[]
        # Each signed actor has its own SQLite file.
        def managed_slot(path,name,**kw):
            count.append(path)
            return create(fleet.slot("owned-"+str(len(count))),name,**kw)
        with patch.object(Agent,"create",side_effect=managed_slot):
            OwnedActions.setUp(self)
