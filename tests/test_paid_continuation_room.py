"""Native signed owned-action continuation budget witnesses (no live provider)."""
from unittest import TestCase
from unittest.mock import patch
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_owned_actions import OwnedActions, ROUTE, PROFILE
from studio import agent_inference as ai, agent_iterative, agent_local, agent_store
from studio.agent import Agent

OTHER="openai:another-private-account"

def ledger(f,goal):
    with f.staff.store() as db:
        return [dict(r) for r in db.execute("""SELECT r.kind,r.route,r.reserve,r.cost,r.state,s.task
           FROM agent_model_runs r JOIN agent_model_steps s USING(actor,usage_ref)
           WHERE s.goal=? ORDER BY r.rowid""",(goal,))]

class OwnedContinuationMoney(TestCase):
    def first(self, f, *, goal_budget, payer_budget=None, switch=False,next_rate=1,calls=8,
              steps=3,input_rate=1000,output_rate=1000):
        if payer_budget is not None or calls!=8 or (input_rate,output_rate)!=(1000,1000):
            with f.staff.store(write=True) as db:
                ai.grant(db,f.staff.actor,route=ROUTE,private=True,payer="own",calls=calls,
                         key_env="FAKE_IMAGE_KEY",budget_micros=300000 if payer_budget is None else payer_budget,input_rate=input_rate,
                         output_rate=output_rate,efforts=["low"],tools=("image_edit",))
        other=OTHER
        if switch:
            import json
            with f.staff.store(write=True) as db:
                ai.grant(db,f.staff.actor,route=other,private=True,payer="own",calls=calls,
                         key_env="FAKE_IMAGE_KEY",budget_micros=300000,input_rate=next_rate,
                         output_rate=next_rate,efforts=["low"])
        goal=f.goal(goal_budget,steps=steps)
        def choose(route,prompt,**kw):
            if not switch:
                return f.choose(route,prompt,**kw)
            body=json.loads(prompt)
            if route==ROUTE:
                action=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit")
                return json.dumps(dict(action=action,text="Change jacket, preserve face.",next=other+"/low")),(20,10)
            self.assertEqual(route,other)
            self.assertNotIn("Change jacket, preserve face.",prompt)
            success=body["observations"][0]["ok"]
            if success:
                self.assertEqual(body["observations"][0]["state"],"private")
            return json.dumps(dict(action="answer",text="A private draft is ready." if success else
                                   "The action did not complete.",next="keep")),(20,10)
        f.model.side_effect=choose
        self.assertEqual(f.staff.run(goal=goal,steps=1)["state"],"ready")
        f.provider.assert_not_called()
        with f.staff.store() as db:
            run,=db.execute("""SELECT r.kind,r.reserve FROM agent_model_runs r
                JOIN agent_model_steps s USING(actor,usage_ref) WHERE s.goal=?""",(goal,))
            self.assertEqual(run["kind"],"ordinary")
            self.assertGreater(run["reserve"],100)
            return goal,run["reserve"]

    def check(self, *, goal_cap):
        broad=setup_fixture(self,OwnedActions())
        _,quoted=self.first(broad,goal_budget=90000)
        cap=quoted+PROFILE["reserve_micros"]+100
        f=setup_fixture(self,OwnedActions())
        goal,actual=self.first(f,goal_budget=cap if goal_cap else 200000,
                              payer_budget=None if goal_cap else cap)
        with f.staff.store() as db:
            remaining=(agent_iterative.remaining(db,f.staff.actor,goal) if goal_cap else
                       ai.own_allowance(db,f.staff.actor,agent_local.now(),route=ROUTE)[ROUTE]["remaining_micros"])
            self.assertGreaterEqual(remaining,PROFILE["reserve_micros"])
            self.assertLess(remaining-PROFILE["reserve_micros"],actual)
        states=[Agent(f.staff.path).run(goal=goal,steps=1) for _ in range(2)]
        with f.staff.store() as db:
            ledger=[tuple(r) for r in db.execute("""SELECT r.kind,r.state,r.reserve,r.cost,s.task
                FROM agent_model_runs r JOIN agent_model_steps s USING(actor,usage_ref)
                WHERE s.goal=? ORDER BY r.rowid""",(goal,))]
        print("OWNED_CONTINUATION_MONEY",goal_cap,cap,quoted,actual,remaining,
              [s["state"] for s in states],f.provider.call_count,ledger,flush=True)
        self.assertEqual(f.provider.call_count,0,"Selected paid action consumed quoted continuation room.")
        self.assertEqual(states[-1]["state"],"completed")
        self.assertEqual(states[-1]["text"],"The action did not complete.")
        self.assertEqual(f.model.call_count,2)
        self.assertEqual([r[0] for r in ledger],["ordinary","ordinary"])
        self.assertEqual(f.client.status()["canonical"]["sha256"],f.canonical["sha256"])

    def test_goal_cap(self):self.check(goal_cap=True)
    def test_payer_cap(self):self.check(goal_cap=False)

    def test_explicit_cheaper_next_model_preserves_selected_paid_action(self):
        broad=setup_fixture(self,OwnedActions())
        _,quoted=self.first(broad,goal_budget=90000,switch=True)
        cap=quoted+PROFILE["reserve_micros"]+100
        f=setup_fixture(self,OwnedActions())
        goal,actual=self.first(f,goal_budget=cap,switch=True)
        with f.staff.store() as db:
            remaining=agent_iterative.remaining(db,f.staff.actor,goal)
            self.assertGreaterEqual(remaining,PROFILE["reserve_micros"])
            self.assertLess(remaining-PROFILE["reserve_micros"],actual)
        states=[Agent(f.staff.path).run(goal=goal,steps=1) for _ in range(2)]
        self.assertEqual(f.provider.call_count,1)
        self.assertEqual((states[-1]["state"],states[-1]["text"]),("completed","A private draft is ready."))
        self.assertEqual(f.model.call_count,2)
        with f.staff.store() as db:
            ledger=[tuple(r) for r in db.execute("""SELECT r.kind,r.route,r.reserve
                FROM agent_model_runs r JOIN agent_model_steps s USING(actor,usage_ref)
                WHERE s.goal=? ORDER BY r.rowid""",(goal,))]
            self.assertEqual([r[0] for r in ledger],["ordinary","asset","ordinary"])
            self.assertLess(ledger[-1][2],actual)
        print("OWNED_CONTINUATION_SWITCH",cap,quoted,actual,remaining,ledger,flush=True)

    def finish(self,f,goal):
        return [Agent(f.staff.path).run(goal=goal,steps=1) for _ in range(2)]
    def test_expensive_switch_spends_goal_review_balance(self):
        broad=setup_fixture(self,OwnedActions())
        goal,quote=self.first(broad,goal_budget=200000,switch=True,next_rate=1000)
        self.assertEqual(self.finish(broad,goal)[-1]["state"],"completed")
        review=ledger(broad,goal)[-1]["reserve"]
        self.assertGreater(review,100)
        self.assertEqual(broad.provider.call_count,1)
        fresh=setup_fixture(self,OwnedActions())
        goal,actual=self.first(fresh,goal_budget=quote+PROFILE["reserve_micros"]+100,switch=True,next_rate=1000)
        with fresh.staff.store() as db:
            left=agent_iterative.remaining(db,fresh.staff.actor,goal)-PROFILE["reserve_micros"]
        self.assertGreaterEqual(left,0)
        self.assertLess(left,review)
        states=self.finish(fresh,goal)
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now+86401):
            tomorrow=Agent(fresh.staff.path).run(goal=goal,steps=1)
        rows=ledger(fresh,goal)
        print("R6_SWITCH_WITNESS",quote,actual,review,left,[s["state"] for s in states],tomorrow["state"],rows,flush=True)
        self.assertEqual(fresh.provider.call_count,0)
        self.assertEqual([r["kind"] for r in rows],["ordinary","ordinary"])
        self.assertEqual(states[-1]["state"],"completed")
        self.assertEqual(states[-1]["text"],"The action did not complete.")
        self.assertEqual(tomorrow["state"],"completed")
        self.assertEqual(fresh.client.status()["canonical"]["sha256"],fresh.canonical["sha256"])
    def test_intervening_call_consumes_remaining_review_slot(self):
        f=setup_fixture(self,OwnedActions())
        goal,_=self.first(f,goal_budget=200000,switch=True,next_rate=1000,calls=3)
        model=f.model.side_effect
        f.model.side_effect=lambda route,prompt,**kw:("Another authorized result.",(20,10))
        with agent_store.database(f.staff.path,detached=True) as db:
            other=ai.infer(db,f.staff.actor,"Another existing ordinary request.",
                objective="independent",request_id="competition",context="minimal",route=ROUTE,
                effort="low",now=agent_local.now())
        self.assertEqual(other["state"],"completed",other)
        f.model.side_effect=model
        with f.staff.store() as db:
            left=ai.own_allowance(db,f.staff.actor,agent_local.now(),route=OTHER)[OTHER]["remaining_calls"]
        self.assertEqual(left,1)
        states=self.finish(f,goal)
        rows=ledger(f,goal)
        print("R6_CALL_WITNESS",left,[s["state"] for s in states],rows,flush=True)
        self.assertEqual(f.provider.call_count,0)
        self.assertEqual([r["kind"] for r in rows],["ordinary","ordinary"])
        self.assertEqual(states[-1]["state"],"completed")
        self.assertEqual(states[-1]["text"],"The action did not complete.")
        self.assertEqual(f.client.status()["canonical"]["sha256"],f.canonical["sha256"])
    def test_actual_quote_sweep_and_cheap_switch(self):
        broad=setup_fixture(self,OwnedActions())
        goal,quote=self.first(broad,goal_budget=200000,switch=True,next_rate=1000)
        self.assertEqual(self.finish(broad,goal)[-1]["state"],"completed")
        review=ledger(broad,goal)[-1]["reserve"]
        self.assertGreater(review,0)
        # Include Pro's actual five failing balances and the exact
        # actual independently calibrated fit. No product threshold.
        for left in (*(max(0,review-delta) for delta in (1862,1062,662,262,62,1)),review):
            with self.subTest(left=left):
                f=setup_fixture(self,OwnedActions())
                goal,actual=self.first(f,goal_budget=quote+PROFILE["reserve_micros"]+left,switch=True,next_rate=1000)
                result=self.finish(f,goal)[-1]
                print("R6_SWEEP",left,actual,review,result["state"],f.provider.call_count,ledger(f,goal),flush=True)
                self.assertEqual(result["state"],"completed")
                self.assertEqual(f.provider.call_count,int(left>=review-1))
                if f.provider.call_count:
                    self.assertLessEqual(ledger(f,goal)[-1]["reserve"],left)
                    self.assertGreaterEqual(f.model.call_args.kwargs["limit"],16)
                self.assertEqual(f.client.status()["canonical"]["sha256"],f.canonical["sha256"])
        cheap=setup_fixture(self,OwnedActions())
        goal,cheap_quote=self.first(cheap,goal_budget=200000,switch=True)
        self.assertEqual(self.finish(cheap,goal)[-1]["state"],"completed")
        exact=ledger(cheap,goal)[-1]["reserve"]
        self.assertGreater(exact,0)
        f=setup_fixture(self,OwnedActions())
        goal,actual=self.first(f,goal_budget=cheap_quote+PROFILE["reserve_micros"]+exact,switch=True)
        result=self.finish(f,goal)[-1]
        print("R6_CHEAP",exact,cheap_quote,actual,result["state"],f.provider.call_count,ledger(f,goal),flush=True)
        self.assertEqual(result["state"],"completed")
        self.assertEqual(f.provider.call_count,1)
    def test_capacity_admission_vs_completed_receipt(self):
        from studio import agent_model_pool
        for stage in ("before","after","own","revoked"):
            with self.subTest(stage=stage):
                f=setup_fixture(self,OwnedActions())
                goal,_=self.first(f,goal_budget=200000,switch=True,next_rate=1000)
                model=f.model.side_effect
                f.model.side_effect=lambda route,prompt,**kw:("An independent result.",(20,10))
                with agent_store.database(f.staff.path,detached=True) as db:
                    other=ai.infer(db,f.staff.actor,"Another existing ordinary request.",
                        objective="independent",request_id="competition",context="minimal",route=ROUTE,
                        effort="low",now=agent_local.now())
                self.assertEqual(other["state"],"completed",other)
                f.model.side_effect=model
                def capacity():
                    with f.staff.store(write=True) as db:
                        ai.reconcile(db,f.staff.actor,"competition",now=agent_local.now(),
                            evidence="synthetic-bill",spent_micros=295000)
                sent=[]
                def provider(cap,prompt,key,**kw):
                    if stage=="before":
                        capacity()
                    if not kw["before_send"]():
                        raise agent_model_pool.Refused("Unavailable before dispatch.")
                    sent.append(True)
                    if stage=="after":
                        capacity()
                    if stage=="own":
                        with f.staff.store(write=True) as db:
                            parent=db.execute("""SELECT r.request_id FROM agent_model_steps s JOIN agent_model_runs r USING(actor,usage_ref)
                                WHERE s.goal=? AND s.task=\'iteration\' ORDER BY r.rowid LIMIT 1""",(goal,)).fetchone()[0]
                            ai.reconcile(db,f.staff.actor,parent,now=agent_local.now(),evidence="own-synthetic-bill",spent_micros=195000)
                    if stage=="revoked":
                        with f.staff.store(write=True) as db:
                            ai.revoke(db,f.staff.actor,ROUTE)
                    return f.second,(20,100,10)
                f.provider.side_effect=provider
                result=Agent(f.staff.path).run(goal=goal,steps=1)
                rows=ledger(f,goal)
                print("R6_CUSTODY",stage,result["state"],len(sent),rows,flush=True)
                if stage=="before":
                    self.assertEqual(sent,[])
                    self.assertEqual((rows[-1]["state"],rows[-1]["cost"]),("failed",0))
                elif stage in ("after","own"):
                    self.assertEqual(sent,[True])
                    self.assertEqual(rows[-1]["state"],"completed")
                    with f.staff.store() as db:
                        receipt=db.execute("SELECT usage_ref,text FROM agent_model_runs WHERE kind='asset'").fetchone()
                        self.assertTrue(db.execute("SELECT 1 FROM agent_image_assets WHERE usage_ref=? AND sha256=?",
                            (receipt["usage_ref"],receipt["text"])).fetchone())
                    self.assertIn(Agent(f.staff.path).run(goal=goal,steps=1)["state"],("held","ready"))
                    self.assertEqual(f.provider.call_count,1)
                else:
                    self.assertEqual(sent,[True])
                    self.assertEqual(rows[-1]["state"],"failed")
                    with f.staff.store() as db:
                        self.assertEqual(db.execute("SELECT count(*) FROM agent_image_assets").fetchone()[0],0)
                self.assertEqual(f.client.status()["canonical"]["sha256"],f.canonical["sha256"])

    def quoted_review(self,f,goal):
        quotes=[]
        original=ai.decision_bound
        def quote(*args,**kwargs):
            amount=original(*args,**kwargs)
            quotes.append((amount,tuple(args[4].methods)))
            return amount
        with patch.object(ai,"decision_bound",side_effect=quote):
            result=self.finish(f,goal)[-1]
        self.assertEqual(len(quotes),1)
        return result,quotes[0]

    def test_review_includes_eligible_private_memory(self):
        for switch in (True,False):
            with self.subTest(switch=switch):
                def setup():
                    f=setup_fixture(self,OwnedActions())
                    f.staff.memory(enabled=True)
                    return f
                broad=setup()
                goal,first=self.first(broad,goal_budget=200000,switch=switch,next_rate=1000)
                result,(quote,_)=self.quoted_review(broad,goal)
                self.assertEqual(result["state"],"completed")
                self.assertEqual(broad.provider.call_count,1)
                review=ledger(broad,goal)[-1]["reserve"]
                self.assertIn("your_memory",broad.model.call_args.args[1])
                self.assertIn("remember_reflection",{t["name"] for t in broad.model.call_args.kwargs["functions"]})
                # Even the real input without its default output won't fit.
                insufficient=review-1024-1
                self.assertGreater(insufficient,0)
                low=setup()
                goal,_=self.first(low,goal_budget=first+PROFILE["reserve_micros"]+insufficient,
                                  switch=switch,next_rate=1000)
                result,_=self.quoted_review(low,goal)
                self.assertEqual(low.provider.call_count,0)
                self.assertEqual(result["state"],"completed")
                self.assertEqual(result["text"],"The action did not complete.")
                tight=setup()
                goal,_=self.first(tight,goal_budget=first+PROFILE["reserve_micros"]+quote,
                                  switch=switch,next_rate=1000)
                result,_=self.quoted_review(tight,goal)
                self.assertEqual((result["state"],tight.provider.call_count),("completed",1))
                self.assertLessEqual(ledger(tight,goal)[-1]["reserve"],quote)

    def test_review_prices_the_next_owned_method_shapes(self):
        terms=dict(payer_budget=2000000,steps=5,input_rate=30000,output_rate=1)
        broad=setup_fixture(self,OwnedActions())
        goal,first=self.first(broad,goal_budget=1000000,**terms)
        result,(quote,methods)=self.quoted_review(broad,goal)
        self.assertEqual((result["state"],broad.provider.call_count),("completed",1))
        import json
        packet=json.loads(broad.model.call_args.args[1])
        actual=[k for k,v in packet["methods"].items() if v.get("name")=="image_edit"]
        self.assertEqual(len(actual),2)
        self.assertTrue(set(actual)<=set(methods))
        self.assertNotIn("0"*64,broad.model.call_args.args[1])  # no quote-only result crosses the model boundary
        review=ledger(broad,goal)[-1]["reserve"]
        insufficient=review-review//20
        self.assertGreater(insufficient,PROFILE["reserve_micros"])
        low=setup_fixture(self,OwnedActions())
        goal,_=self.first(low,goal_budget=first+PROFILE["reserve_micros"]+insufficient,**terms)
        result,_=self.quoted_review(low,goal)
        self.assertEqual((result["state"],low.provider.call_count),("completed",0))
        tight=setup_fixture(self,OwnedActions())
        goal,_=self.first(tight,goal_budget=first+PROFILE["reserve_micros"]+quote,**terms)
        result,_=self.quoted_review(tight,goal)
        self.assertEqual((result["state"],tight.provider.call_count),("completed",1))
        self.assertLessEqual(ledger(tight,goal)[-1]["reserve"],quote)
