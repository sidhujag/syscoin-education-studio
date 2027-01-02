"""Native signed owned-action continuation budget witnesses (no live provider)."""
from unittest import TestCase
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_owned_actions import OwnedActions, ROUTE, PROFILE
from studio import agent_inference as ai, agent_iterative, agent_local
from studio.agent import Agent

class OwnedContinuationMoney(TestCase):
    def first(self, f, *, goal_budget, payer_budget=None, switch=False):
        if payer_budget is not None:
            with f.staff.store(write=True) as db:
                ai.grant(db,f.staff.actor,route=ROUTE,private=True,payer="own",calls=8,
                         key_env="FAKE_IMAGE_KEY",budget_micros=payer_budget,input_rate=1000,
                         output_rate=1000,efforts=["low"],tools=("image_edit",))
        other="openai:another-private-account"
        if switch:
            import json
            with f.staff.store(write=True) as db:
                ai.grant(db,f.staff.actor,route=other,private=True,payer="own",calls=8,
                         key_env="FAKE_IMAGE_KEY",budget_micros=300000,input_rate=1,
                         output_rate=1,efforts=["low"])
        goal=f.goal(goal_budget)
        def choose(route,prompt,**kw):
            if not switch:
                return f.choose(route,prompt,**kw)
            body=json.loads(prompt)
            if route==ROUTE:
                action=next(k for k,v in body["methods"].items() if v.get("name")=="image_edit")
                return json.dumps(dict(action=action,text="Change jacket, preserve face.",next=other+"/low")),(20,10)
            self.assertEqual(route,other)
            self.assertEqual(body["observations"][0]["state"],"private")
            return json.dumps(dict(action="answer",text="A private draft is ready.",next="keep")),(20,10)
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
