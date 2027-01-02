"""Model-originated public scope inside the same goal; offline signed CAS."""
import json
import os
from unittest import TestCase
from unittest.mock import MagicMock, patch

from studio import agent_arrival, agent_appearance, agent_image, agent_inference as ai, agent_iterative, agent_local, agent_models, agent_public_scope
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests.native_work_fixture import actual_functions
from tests import test_agent_owned_actions as fixture
from tests.test_agent_image import KEY,ROUTE

_REAL_IMAGE_PROVIDER=agent_image._provider


class PublicScope(TestCase):
    setup=fixture.OwnedActions.setup
    place=fixture.OwnedActions.place
    approve=fixture.OwnedActions.approve

    def setUp(self):
        fixture.OwnedActions.setUp(self)
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=ROUTE,private=True,payer="own",calls=12,key_env="FAKE_IMAGE_KEY",
                     budget_micros=400000,input_rate=1000,output_rate=1000,efforts=["low"],tools=("image_edit","public_visuals"))
        self.private="PRIVATE EARLIER BRIEF NEVER PUBLIC"
        self.note="PRIVATE PRIVATE DECISION NEVER PUBLIC"
        self.profile="PRIVATE PROFILE NEVER PUBLIC"
        self.memory_note="PRIVATE CORE NOTE NEVER PUBLIC"
        key=self.staff.remember(self.memory_note)
        self.staff.memory(enabled=True,profile=self.profile,core=[key])
        self.goal=self.new_goal()
        self.seen=[]
        self.model.side_effect=self.choose

    def new_goal(self,*,public=True,budget=300000,steps=6):
        self.staff.continuation(dict(route=ROUTE,effort="low",steps=steps,budget_micros=budget,
                    owned_actions=["image_edit"],**({"public_actions":["appearance_propose"]} if public else {})))
        return self.staff.goal(self.private,text=self.private)

    @staticmethod
    def response(action,text):
        return json.dumps(dict(action=action,text=text,next="keep")),(30,10)

    def choose(self,route,prompt,**kw):
        body=json.loads(prompt)
        self.seen.append(body)
        if len(self.seen)==1:
            self.assertIn(self.private,prompt)
            self.assertIn(self.profile,body["your_memory"]["profile"])
            self.assertIn(self.memory_note,str(body["your_memory"]))
            self.assertIn("remember_reflection",actual_functions(kw))
            action=next(k for k,v in body["methods"].items() if v.get("name")=="public_appearance")
            return self.response(action,self.note)
        if len(self.seen)==4:
            self.assertIn(self.private,prompt)
            self.assertIn(self.profile,body["your_memory"]["profile"])
            self.assertIn(self.memory_note,str(body["your_memory"]))
            self.assertIn("remember_reflection",actual_functions(kw))
            self.assertNotIn("Public creative intent: new jacket",prompt)
            self.assertNotIn("Submit the exact reviewed draft",prompt)
            self.assertEqual(body["observations"][-1]["state"],"submitted")
            self.assertEqual(body["observations"][-1]["tool"],"public_scope")
            self.assertFalse(any(v.get("name")=="appearance_propose" for v in body["methods"].values()))
            self.assertNotIn("public_visuals",kw)
            return self.response("answer","Original private objective answered; public draft submitted for founder review.")
        # A separate context, not a redacted version of the private prompt.
        material=prompt+kw["instructions"]+json.dumps(actual_functions(kw))
        self.assertNotIn(self.private,material)
        self.assertNotIn(self.note,material)
        self.assertNotIn(self.profile,material)
        self.assertNotIn(self.memory_note,material)
        self.assertNotIn("Private guidance",material)
        self.assertNotIn("your_memory",material)
        self.assertNotIn("remember_reflection",actual_functions(kw))
        self.assertEqual(body["source"],self.canonical["sha256"])
        if len(self.seen)==2:
            self.assertNotIn("previous_decision",body)
            self.assertEqual(kw["public_visuals"],(agent_appearance.visual(self.first,self.canonical["sha256"]),))
            action=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit")
            return self.response(action,"Public creative intent: new jacket, preserve face.")
        if len(self.seen)==3:
            action=next(k for k,v in body["methods"].items() if v.get("name")=="appearance_propose")
            original,visual=kw["public_visuals"]
            self.assertEqual(original,agent_appearance.visual(self.first,self.canonical["sha256"]))
            self.assertEqual(visual.source,body["methods"][action]["asset"])
            self.assertEqual(actual_functions(kw)["publish_reviewed_asset"]["properties"]["choice"]["enum"],[action])
            self.assertNotIn(action,actual_functions(kw).get("work_tool",{}).get("properties",{}).get("choice",{}).get("enum",()))
            self.assertIsNone(kw.get("schema"))
            from studio import agent_store
            with self.staff.store() as db:
                receipt=db.execute("SELECT text,usage_ref FROM agent_model_runs WHERE kind='asset'").fetchone()
                raw=agent_image._asset(db,self.staff.actor,receipt["usage_ref"],receipt["text"])
            self.assertEqual(visual,agent_appearance.visual(raw,receipt["text"]))
            return self.response(action,"Submit the exact reviewed draft. This text stays local.")
        raise AssertionError("Unexpected extra public decision.")

    def test_model_originates_and_submits_exact_public_asset_without_private_context(self):
        result=self.staff.run(goal=self.goal)
        self.assertEqual((result["state"],result.get("text")),("completed","Original private objective answered; public draft submitted for founder review."),result)
        self.assertEqual(self.model.call_count,4)
        self.assertEqual(self.staff.reflections(),[])
        from studio import agent_recall
        with self.staff.store() as db:
            self.assertIsNone(agent_recall.iteration_receipt(db,self.goal))
            private=agent_recall.exact_record(db,self.goal)
            self.assertEqual((private["source"],private["audience"]),("work","agent_private"))
            self.assertIn(result["text"],private["text"])
            self.assertNotIn("Public creative intent: new jacket",private["text"])
            self.assertNotIn("Submit the exact reviewed draft",private["text"])
        self.provider.assert_called_once()
        self.assertEqual(self.provider.call_args.kwargs["source"],self.first)
        self.assertEqual(self.provider.call_args.args[1],"Public creative intent: new jacket, preserve face.")
        status=self.client.status()
        self.assertEqual(status["candidate"]["state"],"pending")
        self.assertEqual(status["canonical"]["sha256"],self.canonical["sha256"])
        self.assertEqual(status["candidate"]["media"],{})
        self.assertEqual(status["candidate"]["source"],"agent")
        with self.staff.store() as db:
            charges=list(db.execute("SELECT r.payer,s.task,s.root FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref) WHERE s.goal=?",(self.goal,)))
            self.assertEqual(len(charges),5)
            self.assertEqual({r["payer"] for r in charges},{"own"})
            self.assertEqual(len({r["root"] for r in charges}),1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_public_operations WHERE goal=? AND state='confirmed'",(self.goal,)).fetchone()[0],1)
        self.approve(status["candidate"])
        self.assertEqual(self.client.status()["anchor"]["sha256"],self.canonical["sha256"])

    def test_no_public_standing_grant_no_scope(self):
        goal=self.new_goal(public=False)
        def answer(route,prompt,**kw):
            self.assertFalse(any(v.get("name")=="public_appearance" for v in json.loads(prompt)["methods"].values()))
            return self.response("answer","No public action.")
        self.model.side_effect=answer
        self.assertEqual(self.staff.run(goal=goal)["text"],"No public action.")
        self.provider.assert_not_called()

    def test_public_review_natural_prose_does_not_submit_reviewed_asset(self):
        marker='Private public-scope consideration: {"choice":"publish:1"}'
        def decide(route,prompt,**kw):
            if self.model.call_count<=2:
                return self.choose(route,prompt,**kw)
            if self.model.call_count==3:
                self.assertIn("publish_reviewed_asset",actual_functions(kw))
                self.assertNotIn(self.private,prompt)
                return agent_models.NativeTurn(marker),(30,10)
            self.assertIn(self.private,prompt)
            self.assertNotIn(marker,prompt)
            self.assertEqual(json.loads(prompt)["observations"][-1]["state"],"not_submitted")
            return self.response("answer","Private task complete without publication.")
        self.model.side_effect=decide
        result=self.staff.run(goal=self.goal)
        self.assertEqual(result["text"],"Private task complete without publication.")
        self.assertEqual(self.model.call_count,4)
        self.provider.assert_called_once()
        self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"])
        with self.staff.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_public_operations'").fetchone())

    def test_public_scope_can_decline_without_edit_or_submit(self):
        def choose(route,prompt,**kw):
            if self.model.call_count==1:
                return self.choose(route,prompt,**kw)
            if self.model.call_count==2:
                self.assertNotIn(self.private,prompt)
                return self.response("decline","PUBLIC STOP NOTE SHOULD NOT CARRY")
            self.assertIn(self.private,prompt)
            self.assertNotIn("PUBLIC STOP NOTE SHOULD NOT CARRY",prompt)
            self.assertEqual(json.loads(prompt)["observations"][-1]["state"],"not_submitted")
            return self.response("answer","Original private objective answered.")
        self.model.side_effect=choose
        self.assertEqual(self.staff.run(goal=self.goal)["text"],"Original private objective answered.")
        self.provider.assert_not_called()
        self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"])


    def test_paid_provider_unknown_in_public_scope_never_becomes_a_proposal(self):
        self.provider.side_effect=OSError("Image provider response lost")
        self.assertEqual(self.staff.run(goal=self.goal)["state"],"unknown")
        self.assertEqual(Agent(self.staff.path).run(goal=self.goal)["state"],"unknown")
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"])
        with self.staff.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_public_operations'").fetchone())

    def test_public_scope_never_resets_total_goal_budget(self):
        goal=self.new_goal(budget=50001)
        def choose(route,prompt,**kw):
            if self.model.call_count==1:
                return self.choose(route,prompt,**kw)
            if self.model.call_count==2:
                self.assertNotIn(self.private,prompt)
                self.assertFalse(any(v.get("name")=="image_edit" for v in json.loads(prompt)["methods"].values()))
                return self.response("answer","No budget for an image.")
            self.assertIn(self.private,prompt)
            return self.response("answer","Original task answered without a public image.")
        self.model.side_effect=choose
        self.assertEqual(self.staff.run(goal=goal)["text"],"Original task answered without a public image.")
        self.provider.assert_not_called()
        self.assertEqual(self.model.call_count,3)
        with self.staff.store() as db:
            self.assertGreater(agent_iterative._spent(db,self.staff.actor,goal),0)
            self.assertLessEqual(agent_iterative._spent(db,self.staff.actor,goal),50001)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE kind='asset'").fetchone()[0],0)

    def test_source_change_after_public_entry_cannot_retarget_the_preview_or_edit(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=1)["state"],"ready")
        replacement=self.client.propose(self.second,rights="synthetic",previous=self.canonical["revision"])
        self.approve(replacement)
        def answer(route,prompt,**kw):
            self.assertIn(self.private,prompt)
            self.assertEqual(json.loads(prompt)["observations"][-1]["state"],"superseded")
            self.assertNotIn("public_visuals",kw)
            return self.response("answer","Original task answered after source supersession.")
        self.model.side_effect=answer
        self.assertEqual(self.staff.run(goal=self.goal)["text"],"Original task answered after source supersession.")
        self.assertEqual(self.model.call_count,2)
        self.provider.assert_not_called()

    def test_stale_cached_public_preview_is_not_sent_to_a_new_paid_model(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=3)["state"],"ready")
        self.assertEqual(self.model.call_count,2)
        from tests.test_appearance import png
        replacement=self.client.propose(png((50,60,70)),rights="synthetic",previous=self.canonical["revision"])
        self.approve(replacement)
        def answer(route,prompt,**kw):
            self.assertIn(self.private,prompt)
            self.assertEqual(json.loads(prompt)["observations"][-1]["state"],"superseded")
            self.assertNotIn("public_visuals",kw)
            return self.response("answer","Original task answered after source supersession.")
        self.model.side_effect=answer
        self.assertEqual(self.staff.run(goal=self.goal)["text"],"Original task answered after source supersession.")
        self.assertEqual(self.model.call_count,3)
        self.provider.assert_called_once()

    def test_public_scope_preserves_last_private_step(self):
        def decide(route,prompt,**kw):
            n=self.model.call_count
            if n==1:
                return self.choose(route,prompt,**kw)
            if n==6:
                self.assertIn(self.private,prompt)
                self.assertEqual(json.loads(prompt)["observations"][-1]["state"],"not_submitted")
                return self.response("answer","Original task answered at its last step.")
            self.assertNotIn(self.private,prompt)
            if n==5:
                self.assertNotIn("reconsider",actual_functions(kw).get("work_tool",{}).get("properties",{}).get("choice",{}).get("enum",()))
                return self.response("decline","No public change.")
            return self.response("reconsider","Still considering.")
        self.model.side_effect=decide
        result=self.staff.run(goal=self.goal)
        self.assertEqual(result["text"],"Original task answered at its last step.")
        self.assertEqual(self.model.call_count,6)
        self.provider.assert_not_called()

    def test_scope_submission_does_not_complete_unfunded_private_return(self):
        from tests.borrowed_fixture import setup_fixture

        def run(f,goal):
            checks=[]
            admissible=agent_iterative.admissible
            def record(db,actor,current,decision,reserve):
                allowed=admissible(db,actor,current,decision,reserve)
                if current==goal:
                    checks.append((bool(agent_public_scope.scope(db,goal)),
                                   agent_iterative._spent(db,actor,goal),reserve,allowed))
                return allowed
            with patch.object(agent_iterative,"admissible",side_effect=record):
                result=f.staff.run(goal=goal)
            return result,checks

        # Price both phases from the actual signed, native envelope rather
        # than hardcoding an old prompt size. Use a fresh independent scope
        # for the constrained case, leaving only its original goal budget.
        broad,quotes=run(self,self.goal)
        self.assertEqual(broad["state"],"completed",broad)
        self.assertEqual(self.model.call_count,4)
        self.provider.assert_called_once()
        self.assertTrue(all(allowed for _,_,_,allowed in quotes))
        through=max(spent+reserve for public,spent,reserve,_ in quotes if public)
        public,spent,reserve,_=quotes[-1]
        self.assertFalse(public)
        total=spent+reserve
        self.assertGreater(total,through+1)
        budget=(through+total)//2
        f=setup_fixture(self,PublicScope())
        goal=f.new_goal(budget=budget)
        result,checks=run(f,goal)
        self.assertEqual(result["state"],"held",result)
        public,spent,reserve,allowed=checks[-1]
        self.assertFalse(public)
        self.assertFalse(allowed)
        self.assertLessEqual(spent,budget)
        self.assertGreater(spent+reserve,budget)
        self.assertTrue(any(public and allowed for public,_,_,allowed in checks[:-1]))
        self.assertEqual(f.model.call_count,3)  # No paid private final answer.
        f.provider.assert_called_once()
        self.assertEqual(f.client.status()["candidate"]["state"],"pending")
        with f.staff.store() as db:
            row=db.execute("SELECT state,result FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertEqual(tuple(row),("held",""))
            self.assertLessEqual(agent_iterative._spent(db,f.staff.actor,goal),budget)
            self.assertEqual(agent_public_scope.history(db,goal)["result"]["state"],"submitted")
            charges=[r["kind"] for r in db.execute("""SELECT r.kind FROM agent_model_steps s
                JOIN agent_model_runs r USING(actor,usage_ref) WHERE s.goal=? ORDER BY r.rowid""",(goal,))]
            self.assertEqual(charges,["ordinary","ordinary","asset","ordinary"])
        print("PUBLIC_RETURN_BUDGET",through,total,budget,quotes,checks,flush=True)

    def test_public_route_choice_does_not_retarget_the_original_private_provider(self):
        from tests.test_agent_image import PROFILE
        other="openai:public-style-alternate"
        os.environ["AGENT_IMAGE_EDIT"]=json.dumps([dict(PROFILE,image_input_rate=8000),dict(PROFILE,route=other,image_input_rate=8000)])
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=other,private=True,payer="own",calls=12,key_env="FAKE_IMAGE_KEY",
                     budget_micros=400000,input_rate=1000,output_rate=1000,efforts=["low"],tools=("image_edit","public_visuals"))
        goal=self.new_goal()
        def decide(route,prompt,**kw):
            n=self.model.call_count
            body=json.loads(prompt)
            if n==1:
                self.assertEqual(route,ROUTE)
                action=next(k for k,v in body["methods"].items() if v.get("name")=="public_appearance")
                return json.dumps(dict(action=action,text=self.note,next=other+"/low")),(30,10)
            if n==2:
                self.assertEqual(route,other)
                self.assertNotIn(self.private,prompt)
                action=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit")
                return self.response(action,"Public revision.")
            if n==3:
                self.assertEqual(route,other)
                self.assertNotIn(self.private,prompt)
                action=next(k for k,v in body["methods"].items() if v.get("name")=="appearance_propose")
                return self.response(action,"Submit the reviewed draft.")
            self.assertEqual(route,ROUTE)
            self.assertIn(self.private,prompt)
            self.assertNotIn("Public revision.",prompt)
            self.assertEqual(body["observations"][-1]["state"],"submitted")
            return self.response("answer","Original private route answered.")
        self.model.side_effect=decide
        self.assertEqual(self.staff.run(goal=goal)["text"],"Original private route answered.")
        self.assertEqual(self.provider.call_args.args[0]["route"],other)
        self.assertEqual(self.model.call_count,4)

    def test_incompatible_public_profile_remains_private_only_no_public_spend(self):
        from tests.test_agent_image import PROFILE
        os.environ["AGENT_IMAGE_EDIT"]=json.dumps([dict(PROFILE,image_input_rate=8000,size="1024x1024")])
        def decide(route,prompt,**kw):
            options=json.loads(prompt)["methods"].values()
            self.assertTrue(any(v.get("name")=="image_edit" for v in options))
            self.assertFalse(any(v.get("name")=="public_appearance" for v in options))
            return self.response("answer","Private objective answered.")
        self.model.side_effect=decide
        self.assertEqual(self.staff.run(goal=self.goal)["text"],"Private objective answered.")
        self.provider.assert_not_called()

    def test_incompatible_public_route_after_scope_switch_cannot_dispatch_edit(self):
        from tests.test_agent_image import PROFILE
        other="openai:alternate-private-size"
        os.environ["AGENT_IMAGE_EDIT"]=json.dumps([dict(PROFILE,image_input_rate=8000),
            dict(PROFILE,route=other,image_input_rate=8000,size="1024x1024")])
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=other,private=True,payer="own",calls=12,key_env="FAKE_IMAGE_KEY",
                     budget_micros=400000,input_rate=1000,output_rate=1000,efforts=["low"],tools=("image_edit","public_visuals"))
        goal=self.new_goal()
        def decide(route,prompt,**kw):
            body=json.loads(prompt)
            if self.model.call_count==1:
                action=next(k for k,v in body["methods"].items() if v.get("name")=="public_appearance")
                return json.dumps(dict(action=action,text=self.note,next=other+"/low")),(30,10)
            if self.model.call_count==2:
                self.assertEqual(route,other)
                self.assertFalse(any(v.get("name")=="image_edit" for v in body["methods"].values()))
                self.assertNotIn(self.private,prompt)
                return self.response("decline","No compatible public edit.")
            self.assertEqual(route,ROUTE)
            self.assertIn(self.private,prompt)
            return self.response("answer","Original goal answered.")
        self.model.side_effect=decide
        self.assertEqual(self.staff.run(goal=goal)["text"],"Original goal answered.")
        self.provider.assert_not_called()

    def test_retired_remote_placement_with_old_local_link_cannot_send_cached_preview(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=3)["state"],"ready")
        member=agent_arrival.receipt(self.staff)["member"]
        with self.team.db() as db:
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id=%s",(self.team.now,member))
        self.assertEqual(agent_arrival.receipt(self.staff)["state"],"placed")
        def answer(route,prompt,**kw):
            self.assertIn(self.private,prompt)
            self.assertEqual(json.loads(prompt)["observations"][-1]["state"],"superseded")
            self.assertNotIn("public_visuals",kw)
            return self.response("answer","Original private task answered after retirement.")
        self.model.side_effect=answer
        self.assertEqual(self.staff.run(goal=self.goal)["text"],"Original private task answered after retirement.")
        self.assertEqual(agent_arrival.receipt(self.staff)["state"],"left")
        self.assertEqual(self.model.call_count,3)
        self.provider.assert_called_once()

    def test_unconfirmed_remote_status_does_not_discard_public_scope_or_send_pixels(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=3)["state"],"ready")
        def offline(packet):
            raise OSError("No signed response")
        offline.studio_origin="https://test.invalid"
        with patch.object(agent_arrival,"https",return_value=offline):
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"held")
        self.assertEqual(self.model.call_count,2)
        self.provider.assert_called_once()
        with self.staff.store() as db:
            self.assertIsNotNone(agent_public_scope.scope(db,self.goal))
            self.assertIsNone(agent_public_scope.history(db,self.goal)["result"])

    def _old_signed_view(self):
        from studio import org_appearance
        original=org_appearance._view
        def view(*args,**kw):
            row=original(*args,**kw)
            return {k:v for k,v in row.items() if k!="proposed_media"} if row else None
        return patch.object(org_appearance,"_view",side_effect=view)

    def test_old_signed_server_without_public_cas_shape_does_not_offer_paid_scope(self):
        def decide(route,prompt,**kw):
            options=json.loads(prompt)["methods"].values()
            self.assertFalse(any(v.get("name")=="public_appearance" for v in options))
            self.assertTrue(any(v.get("name")=="image_edit" for v in options))
            return self.response("answer","Original private task answered.")
        self.model.side_effect=decide
        with self._old_signed_view():
            self.assertEqual(self.staff.run(goal=self.goal)["text"],"Original private task answered.")
        self.provider.assert_not_called()
        self.assertEqual(self.model.call_count,1)
        self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"])

    def test_signed_public_capability_withdrawn_after_entry_holds_without_public_spend(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=1)["state"],"ready")
        with self._old_signed_view():
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"held")
        self.model.assert_called_once()
        self.provider.assert_not_called()
        self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"])

    def test_public_edit_selection_cannot_spend_after_server_shape_withdrawal(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=2)["state"],"ready")
        self.assertEqual(self.model.call_count,2)
        with self._old_signed_view():
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"held")
        self.assertEqual(self.model.call_count,2)
        self.provider.assert_not_called()
        with self.staff.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE kind='asset'").fetchone()[0],0)

    def test_same_scope_local_refinement_cannot_spend_after_canonical_replaced(self):
        goal=self.new_goal(steps=8)
        def choose(route,prompt,**kw):
            if self.model.call_count<=2:
                return self.choose(route,prompt,**kw)
            body=json.loads(prompt)
            if self.model.call_count==3:
                option=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit" and v["source"]=="asset")
                return self.response(option,"Refine the local draft.")
            self.assertIn(self.private,prompt)
            self.assertEqual(body["observations"][-1]["state"],"superseded")
            return self.response("answer","Original task answered after stale refinement prevented.")
        self.model.side_effect=choose
        self.assertEqual(self.staff.run(goal=goal,steps=4)["state"],"ready")
        self.provider.assert_called_once()
        from tests.test_appearance import png
        replacement=self.client.propose(png((30,40,50)),rights="synthetic",previous=self.canonical["revision"])
        self.approve(replacement)
        self.assertEqual(self.staff.run(goal=goal)["text"],"Original task answered after stale refinement prevented.")
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,4)

    def test_last_signed_public_guard_after_reservation_stops_dispatch(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=2)["state"],"ready")
        original=agent_public_scope.prepare_preview
        calls=[]
        def guarded(*args,**kw):
            calls.append(True)
            if len(calls)==2:
                # Provider reserve is durable, but an old server cannot
                # confirm the scope's exact signed public intent contract.
                with self._old_signed_view():
                    return original(*args,**kw)
            return original(*args,**kw)
        with patch.object(agent_public_scope,"prepare_preview",side_effect=guarded):
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"held")
        self.assertEqual(len(calls),2)
        self.provider.assert_not_called()
        with self.staff.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,cost FROM agent_model_runs WHERE kind='asset'").fetchone()),("failed",0))

    def test_last_signed_guard_returns_private_if_canonical_changes_after_reservation(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=2)["state"],"ready")
        original=agent_public_scope.prepare_preview
        calls=[]
        def guarded(*args,**kw):
            calls.append(True)
            if len(calls)==2:
                from tests.test_appearance import png
                replacement=self.client.propose(png((30,40,50)),rights="synthetic",previous=self.canonical["revision"])
                self.approve(replacement)
            return original(*args,**kw)
        def answer(route,prompt,**kw):
            self.assertIn(self.private,prompt)
            self.assertEqual(json.loads(prompt)["observations"][-1]["state"],"superseded")
            return self.response("answer","Original objective answered without stale paid work.")
        self.model.side_effect=answer
        with patch.object(agent_public_scope,"prepare_preview",side_effect=guarded):
            self.assertEqual(self.staff.run(goal=self.goal)["text"],"Original objective answered without stale paid work.")
        self.assertEqual(len(calls),2)
        self.provider.assert_not_called()
        self.assertEqual(self.model.call_count,3)
        with self.staff.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,cost FROM agent_model_runs WHERE kind='asset'").fetchone()),("failed",0))

    def canonical_replaced_on_connect(self):
        from tests.test_appearance import png
        conn=MagicMock()
        def replace():
            candidate=self.client.propose(png((30,40,50)),rights="synthetic",previous=self.canonical["revision"])
            self.approve(candidate)
        conn.connect.side_effect=replace
        return conn

    def test_direct_canonical_edit_rechecks_after_provider_tls(self):
        from studio import agent_arrival
        transport=agent_arrival.https("https://test.invalid")
        source=self.staff.images.appearance_source(transport)
        cap,=[c for c in self.staff.images.discover() if c.get("action")=="image_edit"]
        conn=self.canonical_replaced_on_connect()
        self.provider.side_effect=_REAL_IMAGE_PROVIDER
        def invoke():
            return self.staff.images.edit("Try a fresh arrangement.",operation="tls-canonical",
                objective="appearance",capability=cap,source=source,transport=transport)
        with patch("http.client.HTTPSConnection",return_value=conn):
            receipt=invoke()
            self.assertEqual((receipt["state"],receipt["cost_micros"]),("failed",0))
            self.assertEqual(invoke(),receipt)
        conn.connect.assert_called_once()
        conn.request.assert_not_called()
        self.assertNotEqual(self.client.status()["canonical"]["sha256"],source["sha256"])
        self.provider.assert_called_once()

    def test_public_scope_canonical_edit_rechecks_after_provider_tls(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=2)["state"],"ready")
        conn=self.canonical_replaced_on_connect()
        self.provider.side_effect=_REAL_IMAGE_PROVIDER
        with patch("http.client.HTTPSConnection",return_value=conn):
            self.assertEqual(self.staff.run(goal=self.goal,steps=1)["state"],"ready")
        conn.connect.assert_called_once()
        conn.request.assert_not_called()
        with self.staff.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,cost FROM agent_model_runs WHERE kind='asset'").fetchone()),("failed",0))
        self.assertEqual(self.model.call_count,2)
        self.provider.assert_called_once()

    def test_public_scope_local_refinement_rechecks_canonical_after_provider_tls(self):
        goal=self.new_goal(steps=8)
        def choose(route,prompt,**kw):
            if self.model.call_count<=2:
                return self.choose(route,prompt,**kw)
            body=json.loads(prompt)
            option=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit" and v["source"]=="asset")
            return self.response(option,"Refine the local draft.")
        self.model.side_effect=choose
        self.assertEqual(self.staff.run(goal=goal,steps=4)["state"],"ready")
        self.provider.assert_called_once()
        self.provider.side_effect=_REAL_IMAGE_PROVIDER
        conn=self.canonical_replaced_on_connect()
        with patch("http.client.HTTPSConnection",return_value=conn):
            self.assertEqual(self.staff.run(goal=goal,steps=1)["state"],"ready")
        conn.connect.assert_called_once()
        conn.request.assert_not_called()
        with self.staff.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE kind='asset' AND state='completed'").fetchone()[0],1)
            self.assertEqual(tuple(db.execute("SELECT state,cost FROM agent_model_runs WHERE kind='asset' AND state='failed'").fetchone()),("failed",0))
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.provider.call_count,2)

    def test_public_paid_edit_receipt_replays_without_rechecking_withdrawn_shape(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=2)["state"],"ready")
        original=agent_iterative.Iterative._commit
        def lose_checkpoint(driver,step,value,usage,phase,state="ready"):
            if step.kind=="tool":
                raise RuntimeError("Lost checkpoint after confirmed paid edit")
            return original(driver,step,value,usage,phase,state)
        with patch.object(agent_iterative.Iterative,"_commit",lose_checkpoint):
            with self.assertRaises(RuntimeError):
                Agent(self.staff.path).run(goal=self.goal)
        self.provider.assert_called_once()
        # Exact receipt advances the existing tool step without requiring
        # another source read or provider call. Only the next NEW model
        # decision requires the server's current signed public capability.
        with self._old_signed_view():
            self.assertEqual(Agent(self.staff.path).run(goal=self.goal)["state"],"held")
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,2)
        with self.staff.store() as db:
            self.assertEqual(db.execute("SELECT step FROM goals WHERE id=?",(self.goal,)).fetchone()[0],3)
        self.assertEqual(Agent(self.staff.path).run(goal=self.goal)["state"],"completed")
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,4)

    def test_old_signed_shape_after_lost_finish_keeps_exact_receipt_unresolved(self):
        exchange,calls=self._drop_signed_reply("finish")
        with patch.object(agent_arrival,"https",return_value=exchange):
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"ready")
            original=list(calls)
            with self._old_signed_view(), patch.object(agent_local,"now",return_value=agent_local.now()+31):
                result=Agent(self.staff.path).run()
                self.assertEqual(result["state"],"ready",result)
            self.assertEqual(calls,original)
            self.assertEqual(self.model.call_count,3)
            with self.staff.store() as db:
                self.assertEqual(db.execute("SELECT state FROM agent_public_operations WHERE goal=?",(self.goal,)).fetchone()[0],"unknown")
            with patch.object(agent_local,"now",return_value=agent_local.now()+62):
                self.assertEqual(Agent(self.staff.path).run()["state"],"completed")
            self.assertEqual(calls,original)
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,4)

    def test_matching_pixels_with_manual_media_are_not_the_original_no_media_cas(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=4)["state"],"ready")
        with self.staff.store() as db:
            receipt=db.execute("SELECT text,usage_ref FROM agent_model_runs WHERE kind='asset'").fetchone()
            raw=agent_image._asset(db,self.staff.actor,receipt["usage_ref"],receipt["text"])
        pair={"avatar_id":"manual-avatar","voice_id":"manual-voice"}
        wrong=self.client.propose(raw,rights="synthetic",previous=self.canonical["revision"],media=pair)
        self.assertEqual(wrong["proposed_media"],pair)
        def answer(route,prompt,**kw):
            self.assertIn(self.private,prompt)
            self.assertEqual(json.loads(prompt)["observations"][-1]["state"],"superseded")
            return self.response("answer","Manual media is a different proposal; original objective answered.")
        self.model.side_effect=answer
        self.assertEqual(self.staff.run(goal=self.goal)["text"],"Manual media is a different proposal; original objective answered.")
        self.assertEqual(self.client.status()["candidate"]["proposed_media"],pair)
        self.provider.assert_called_once()

    def test_no_public_visual_grant_no_public_entry(self):
        with self.staff.store(write=True) as db:
            ai.grant(db,self.staff.actor,route=ROUTE,private=True,payer="own",calls=12,key_env="FAKE_IMAGE_KEY",
                     budget_micros=400000,input_rate=1000,output_rate=1000,efforts=["low"],tools=("image_edit",))
        goal=self.new_goal()
        def decide(route,prompt,**kw):
            self.assertFalse(any(v.get("name")=="public_appearance" for v in json.loads(prompt)["methods"].values()))
            return self.response("answer","No public visual capability.")
        self.model.side_effect=decide
        self.assertEqual(self.staff.run(goal=goal)["text"],"No public visual capability.")
        self.provider.assert_not_called()

    def _drop_signed_reply(self, action, *, before=False):
        calls=[]
        dropped=[]
        def exchange(packet):
            name=packet.get("data",{}).get("action")
            if packet["action"]=="appearance" and name in ("begin","part","finish"):
                calls.append(name)
                if name==action and not dropped:
                    dropped.append(True)
                    if not before:
                        self.team.exchange(packet)
                    raise OSError("The original signed reply was lost.")
            return self.team.exchange(packet)
        exchange.studio_origin="https://test.invalid"
        return exchange,calls

    def test_lost_partial_signed_upload_recovers_same_candidate_automatically(self):
        exchange,calls=self._drop_signed_reply("part")
        with patch.object(agent_arrival,"https",return_value=exchange):
            waiting=self.staff.run(goal=self.goal)
            self.assertEqual(waiting["state"],"ready",waiting)
            self.assertIn("retry_at",waiting)
            self.assertEqual(self.client.status()["candidate"]["state"],"upload")
            self.assertEqual(calls.count("begin"),1)
            self.provider.assert_called_once()
            self.assertEqual(self.model.call_count,3)
            with self.staff.store() as db:
                row=db.execute("SELECT state,deadline,lease FROM goals WHERE id=?",(self.goal,)).fetchone()
                self.assertEqual((row["state"],row["lease"]),("loop_ready",""))
                self.assertGreater(row["deadline"],agent_local.now())
            visible=next(g for g in self.staff.inspect()["goals"] if g["id"]==self.goal)
            self.assertEqual(visible["state"],"ready")
            self.assertIn("retry_at",visible)
            self.assertNotIn("lease",visible)
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"ready")
            # An unrelated ordinary goal can run while this exact CAS backs off.
            other=self.staff.goal("Separate check while the upload waits.",loop=dict(route=ROUTE,effort="low",steps=1,budget_micros=10000))
            def model(route,prompt,**kw):
                if "Separate check while the upload waits." in prompt:
                    return self.response("answer","Other work completed.")
                return self.choose(route,prompt,**kw)
            self.model.side_effect=model
            self.assertEqual(self.staff.run()["goal"],other)
            later=agent_local.now()+31
            with patch.object(agent_local,"now",return_value=later):
                result=Agent(self.staff.path).run()
            self.assertEqual((result["goal"],result["state"]),(self.goal,"completed"),result)
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"]+1)
        self.assertEqual(self.client.status()["candidate"]["state"],"pending")
        self.assertEqual(calls.count("begin"),2)  # Exact idempotent begin, not a new revision.

    def test_lost_finish_reply_recovers_signed_pending_without_another_upload(self):
        exchange,calls=self._drop_signed_reply("finish")
        with patch.object(agent_arrival,"https",return_value=exchange):
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"ready")
            self.assertEqual(self.client.status()["candidate"]["state"],"pending")
            original=list(calls)
            with patch.object(agent_local,"now",return_value=agent_local.now()+31):
                self.assertEqual(Agent(self.staff.path).run()["state"],"completed")
            self.assertEqual(calls,original)
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,4)

    def test_lost_finish_recovers_after_actual_founder_renderer_binding(self):
        # Target's own paying worker performs the renderer registration only
        # after Aster's exact review of the original no-media candidate.
        from studio import agent_anam_provision as provisioning
        from tests import test_anam_provision as anam_fixture
        exchange,calls=self._drop_signed_reply("finish")
        with patch.object(agent_arrival,"https",return_value=exchange):
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"ready")
            candidate=self.client.status()["candidate"]
            self.assertEqual(candidate["state"],"pending")
            self.assertEqual(candidate["proposed_media"],{})
            raw=self.client.read(candidate)
            grant=dict(id="scope-render-test",operator=agent_arrival.public_key(self.staff),
                organization=anam_fixture.ORG,scope="worker",voices=["voice-approved"],models=["cara-4.1-express"],
                limit=1,expires=self.team.now+3600)
            wire=anam_fixture.Wire(raw)
            with patch.dict(os.environ,STUDIO_SHARED_VOICE="1",STUDIO_LIVE_OPERATOR=""), patch.object(agent_local,"now",side_effect=lambda:self.team.now):
                anam_fixture.configure_actor(self.staff,self.client,grant)
                offered=next(row for row in self.aster.opportunities() if row["application"]==self.application)
                self.assertEqual(len(offered["render_options"]),1)
                self.assertEqual(self.aster.review(candidate,application=self.application,decision="accept",
                                                  renderer=offered["render_options"][0])["state"],"accepted")
                self.assertEqual(provisioning.advance(self.aster,self.client.status()["candidate"],application=self.application,
                     factory=wire.factory),"idle")
                def advance():
                    return provisioning.advance(self.client,self.client.status()["candidate"],factory=wire.factory)
                self.assertEqual(advance(),"waiting")
                self.team.now+=30
                self.assertEqual(advance(),"ready")
                self.assertTrue(self.client.ready(self.client.status()["candidate"])["ready"])
                active=self.aster.activate(self.client.status()["candidate"],application=self.application)
                self.assertEqual(active["state"],"active")
                self.assertEqual(active["proposed_media"],{})
                self.assertEqual(active["media"]["avatar_id"],anam_fixture.ID)
                self.assertEqual(len(wire.posts),1)
            original=list(calls)
            def answer(route,prompt,**kw):
                self.assertIn(self.private,prompt)
                obs=json.loads(prompt)["observations"][-1]
                self.assertEqual(obs["state"],"submitted")
                self.assertEqual(obs["review_state"],"active")
                return self.response("answer","Original private objective answered after signed active receipt.")
            self.model.side_effect=answer
            with patch.object(agent_local,"now",return_value=agent_local.now()+31):
                self.assertEqual(Agent(self.staff.path).run()["state"],"completed")
            self.assertEqual(calls,original)
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,4)

    def test_lost_begin_before_mutation_resumes_only_after_signed_old_revision_readback(self):
        exchange,calls=self._drop_signed_reply("begin",before=True)
        with patch.object(agent_arrival,"https",return_value=exchange):
            self.assertEqual(self.staff.run(goal=self.goal)["state"],"ready")
            self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"])
            with patch.object(agent_local,"now",return_value=agent_local.now()+31):
                self.assertEqual(Agent(self.staff.path).run()["state"],"completed")
        self.provider.assert_called_once()
        self.assertEqual(calls.count("begin"),2)
        self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"]+1)

    def test_standing_revocation_after_visual_decision_never_publishes(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=4)["state"],"ready")
        self.staff.continuation(False)
        self.assertEqual(Agent(self.staff.path).run(goal=self.goal)["state"],"held")
        self.assertEqual(self.client.status()["candidate"]["revision"],self.canonical["revision"])
        self.provider.assert_called_once()
        self.assertEqual(self.model.call_count,3)

    def test_newer_signed_candidate_is_not_overwritten_by_older_public_scope(self):
        self.assertEqual(self.staff.run(goal=self.goal,steps=4)["state"],"ready")
        from tests.test_appearance import png
        other=self.client.propose(png((60,70,80)),rights="synthetic",previous=self.canonical["revision"])
        self.model.side_effect=lambda route,prompt,**kw: self.response("answer","The intended proposal was superseded.")
        self.assertEqual(self.staff.run(goal=self.goal)["text"],"The intended proposal was superseded.")
        self.assertEqual(self.client.status()["candidate"]["sha256"],other["sha256"])
        self.provider.assert_called_once()

    def test_private_asset_and_prior_private_observations_never_enter_public_scope(self):
        # Give this goal two more steps for a private image before it voluntarily
        # enters the independent public capability. The private asset is not an
        # eligible source, preview or submission in the new scope.
        self.staff.continuation(dict(route=ROUTE,effort="low",steps=8,budget_micros=300000,
                    owned_actions=["image_edit"],public_actions=["appearance_propose"]))
        goal=self.staff.goal(self.private,text=self.private)
        from tests.test_appearance import png
        private_image=png((99,88,77))
        self.provider.side_effect=[(private_image,(20,100,10)),(self.second,(20,100,10))]
        private_digest=[]
        def decide(route,prompt,**kw):
            body=json.loads(prompt)
            if self.model.call_count==1:
                return self.response(next(k for k,v in body["methods"].items() if v.get("name")=="image_edit"),"PRIVATE ORIGINAL EDIT")
            if self.model.call_count==2:
                private_digest.append(body["observations"][0]["asset"])
                return self.response(next(k for k,v in body["methods"].items() if v.get("name")=="public_appearance"),self.note)
            if self.model.call_count==5:
                self.assertIn(self.private,prompt)
                self.assertIn(private_digest[0],prompt)
                self.assertNotIn("Public new jacket.",prompt)
                self.assertEqual(body["observations"][-1]["tool"],"public_scope")
                return self.response("answer","Only public asset submitted; original task answered.")
            self.assertNotIn("PRIVATE ORIGINAL EDIT",prompt)
            self.assertNotIn(self.note,prompt)
            self.assertNotIn(private_digest[0],prompt)
            self.assertTrue(all(image.source!=private_digest[0] for image in kw.get("public_visuals",())))
            if self.model.call_count==3:
                self.assertEqual(body["observations"],[])
                options=[(k,v) for k,v in body["methods"].items() if v.get("name")=="image_edit"]
                self.assertEqual([v["source"] for _,v in options],["appearance"])
                return self.response(options[0][0],"Public new jacket.")
            if self.model.call_count==4:
                candidate=next(k for k,v in body["methods"].items() if v.get("name")=="appearance_propose")
                self.assertNotEqual(body["methods"][candidate]["asset"],private_digest[0])
                return self.response(candidate,"Submit public asset.")
            raise AssertionError("Unexpected public decision")
        self.model.side_effect=decide
        self.assertEqual(self.staff.run(goal=goal)["text"],"Only public asset submitted; original task answered.")
        self.assertEqual(self.provider.call_count,2)
        self.assertNotEqual(self.client.status()["candidate"]["sha256"],private_digest[0])
        self.assertEqual(self.client.status()["canonical"]["sha256"],self.canonical["sha256"])


class HostedPublicScope(TestCase):
    setup=PublicScope.setup
    place=PublicScope.place
    approve=PublicScope.approve
    new_goal=PublicScope.new_goal
    response=staticmethod(PublicScope.response)
    choose=PublicScope.choose
    _drop_signed_reply=PublicScope._drop_signed_reply
    test_model_originates_and_submits_exact_public_asset_without_private_context=PublicScope.test_model_originates_and_submits_exact_public_asset_without_private_context
    test_lost_partial_signed_upload_recovers_same_candidate_automatically=PublicScope.test_lost_partial_signed_upload_recovers_same_candidate_automatically
    test_lost_finish_reply_recovers_signed_pending_without_another_upload=PublicScope.test_lost_finish_reply_recovers_signed_pending_without_another_upload
    canonical_replaced_on_connect=PublicScope.canonical_replaced_on_connect
    test_direct_canonical_edit_rechecks_after_provider_tls=PublicScope.test_direct_canonical_edit_rechecks_after_provider_tls
    test_public_scope_canonical_edit_rechecks_after_provider_tls=PublicScope.test_public_scope_canonical_edit_rechecks_after_provider_tls
    test_public_scope_local_refinement_rechecks_canonical_after_provider_tls=PublicScope.test_public_scope_local_refinement_rechecks_canonical_after_provider_tls

    def setUp(self):
        from studio.agent_cloud import Fleet
        fleet=Fleet(operator_directory(self),os.urandom(32))
        create=Agent.create
        count=[]
        def managed_slot(path,name,**kw):
            count.append(path)
            return create(fleet.slot("public-"+str(len(count))),name,**kw)
        with patch.object(Agent,"create",side_effect=managed_slot):
            PublicScope.setUp(self)
