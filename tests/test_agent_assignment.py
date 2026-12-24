"""The reference worker chooses and performs an accepted task on its own host."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_iterative, agent_models, agent_local
from tests import test_peer_participation as peers, test_agent_initiative as base
from tests.test_agent_tools import module
from tests.test_agent_authoring import DOUBLE, CASES


class Assigned(TestCase):
    setUp=peers.Personal.setUp
    grant=peers.Personal.grant
    approve=peers.Personal.approve
    wake=peers.Personal.wake
    status=peers.Personal.status
    need=peers.Personal.need
    offer=peers.Personal.offer
    invite=peers.Personal.invite
    history=peers.Personal.history
    manage=peers.Personal.manage

    def prepare(self,*,calls=7,continuation=True,private=True,model_calls=5):
        self.invite(private=private)
        self.agent=self.w.reopen(0)
        with self.agent.store(write=True) as db:
            ai.grant(db,self.agent.actor,route=base.LOCAL,private=True,calls=model_calls)
        self.agent.prefer(base.LOCAL)
        self.approve(calls=calls)
        if continuation:
            self.agent.continuation(dict(route=base.LOCAL,effort="low",steps=5,budget_micros=0))
        self.model=self.enterContext(patch.object(agent_models,"complete"))
        self.agent.remember("An unrelated private note must not follow this team assignment.")
        self.seen=[]
        def respond(route,prompt,**kw):
            packet=json.loads(prompt)
            actions=kw["schema"]["properties"]["action"]["enum"]
            self.seen.append((packet,actions))
            self.assertNotIn("unrelated private note",prompt)
            if len(self.seen)==1:
                if private:
                    self.assertEqual(set(actions),{"accept_1","decline_1","skip"})
                else:
                    self.assertIn("accept_1",actions)
                    self.assertNotIn("work_1",actions)
                value=peers.decision("accept","I can check the exact input.")
            elif len(self.seen)==2:
                value=dict(action="work_1",title="",text="Compute on the supplied input.") if continuation and calls>2 else base.SKIP
                if value["action"]=="work_1":
                    self.assertIn("work_1",actions)
                else:
                    self.assertNotIn("work_1",actions)
            else:
                self.assertIn("delivery",kw["schema"]["properties"])
                observations=packet["observations"]
                if not observations:
                    chosen=next(k for k,v in packet["methods"].items() if v["name"]=="prefix")
                    value=dict(action=chosen,text="Check input.",next="keep",delivery="retain")
                elif len(observations)==1 and any(v["name"]=="double" for v in packet["methods"].values()):
                    self.assertEqual(observations[0]["value"],1)
                    chosen=next(k for k,v in packet["methods"].items() if v["name"]=="double")
                    value=dict(action=chosen,text="Double observed result.",next="keep",delivery="retain")
                else:
                    self.assertTrue(observations and observations[-1]["value"] in (1,2))
                    value=dict(action="answer",text=f"Verified the local result: {observations[-1]['value']}.",
                               next="keep",delivery="submit")
            return json.dumps(value),(93,17)
        self.model.side_effect=respond

    def tools(self):
        prefix=self.agent.author(dict(name="prefix",purpose="Check that source starts with an opening brace.",
             contract=dict(input="string",output="integer"),
             source=module("(i32.store8 (i32.const 32768) (i32.add (i32.const 48) (i32.eq (i32.load8_u (i32.const 0)) (i32.const 123)))) (i32.const 1)"),
             tests=[dict(input="{x}",output=1),dict(input="other",output=0)]),objective="Inspect input")
        double=self.agent.author(dict(name="double",purpose="Double one digit.",contract=dict(input="integer",output="integer"),
                                     source=DOUBLE,tests=CASES),objective="Double")
        self.assertTrue(prefix["ok"],prefix);self.assertTrue(double["ok"],double)

    def start(self):
        self.assertEqual(self.wake(),"ready")    # signed acceptance
        self.assertEqual(self.wake(),"ready")    # chose work, no additional inference yet
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.history()["task"]["state"],"working")
        goals=self.agent.inspect()["goals"]
        self.assertEqual(len(goals),1)
        return goals[0]["id"]

    def test_work_choice_executes_two_pure_tools_and_explicitly_submits(self):
        self.prepare();self.tools();goal=self.start()
        # Generic local scheduling cannot accidentally run the reserved task.
        self.assertEqual(self.w.reopen(0).run()["state"],"idle")
        for _ in range(4):
            self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.status()["calls"],5)
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertIn("Verified the local result: 2.",str(self.history()))
        self.assertNotIn("Indigo",str(self.history()["task"]["last"]["body"]))
        self.assertEqual(self.wake(),"waiting")
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM goals").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM reserved_goals WHERE goal=?",(goal,)).fetchone()[0],1)
        self.assertEqual(self.model.call_count,5)

    def test_accepted_task_and_pending_local_observations_are_separate_choices(self):
        from studio import agent_messages, organization, org_store
        self.prepare(calls=7,model_calls=6)
        self.agent.continuation(dict(route=base.LOCAL,effort="low",steps=5,budget_micros=0,
                                    observation_sources=["studio_chat"]))
        marker="Unrelated private observation of a lavender ledger."
        self.w.now+=1
        with self.w.db() as db:
            version=org_store.settings(db)["version"]
        event=organization.act(self.w.service.swarm,dict(action="message",version=version,
            request_id="assignment-observation-isolation",member_id=self.w.members[0],body=marker),
            now=self.w.now)["event_id"]
        agent_messages.catch_up(self.agent,self.w.transport)
        self.assertIn(event,[item["id"] for item in self.agent.observations()["items"]])
        self.model.assert_not_called()
        seen=[]
        def decide(route,prompt,**kw):
            self.assertNotIn(marker,prompt)
            body=json.loads(prompt);fields=kw["schema"]["properties"]
            self.assertNotIn("local_observations",body)
            self.assertNotIn("consider",fields)
            actions=fields["action"]["enum"]
            seen.append(actions)
            if len(seen)==1:
                return json.dumps(peers.decision("accept","I can check the assigned input.")),(90,10)
            if len(seen)==2:
                self.assertIn("work_1",actions)
                return json.dumps(dict(action="work_1",title="",text="Consider the exact assignment.")),(90,10)
            self.assertIn("delivery",fields)
            self.assertNotIn("local_attention",actions)
            return json.dumps(dict(action="answer",text="Keep the assigned consideration private.",
                                   next="keep",delivery="retain")),(90,10)
        self.model.side_effect=decide
        goal=self.start()
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.status()["last"],"work-retained")
        self.assertIn(event,[item["id"] for item in self.agent.observations()["items"]])
        with self.agent.store() as db:
            cfg=json.loads(db.execute("SELECT config FROM agent_goal_loops WHERE goal=?",(goal,)).fetchone()[0])
            self.assertTrue(cfg["assignment"])
            self.assertFalse(cfg.get("local_attention"))
            self.assertFalse(cfg.get("observation_sources"))
            self.assertEqual(db.execute("SELECT count(*) FROM goals").fetchone()[0],1)

    def test_public_acceptance_isolates_exact_own_work_and_revision(self):
        self.prepare(private=False,calls=12,model_calls=12);self.tools()
        goal=self.start()
        self.assertTrue(self.seen[1][0]["team_only"])  # one exact assignment, not the mixed board
        for _ in range(5):
            self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.manage(1,"changes",self.w.members[0])
        own=next(i for i in self.history()["task"]["commitments"] if i["member"]==self.w.members[0])
        other=next(i for i in self.b.task_history(1,grant=self.b.sync()["grant"])["task"]["commitments"]
                   if i["member"]==self.w.members[0])
        self.assertIn("previous_submission",own)
        for field in ("accepted_id","assignment_note","previous_submission"):
            self.assertNotIn(field,other)
        def revise(route,prompt,**kw):
            packet=json.loads(prompt)
            if "delivery" not in kw["schema"]["properties"]:
                self.assertTrue(packet["team_only"])
                self.assertIn("work_1",kw["schema"]["properties"]["action"]["enum"])
                return json.dumps(dict(action="work_1",title="",text="Consider revised request.")),(90,10)
            self.assertIn("previous_submission",packet["brief"])
            return json.dumps(dict(action="answer",text="Keep the revised work private for now.",
                                   next="keep",delivery="retain")),(90,10)
        self.model.side_effect=revise
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.status()["last"],"work-retained")
        self.assertEqual(self.history()["task"]["state"],"changes")
        self.assertEqual(len([e for e in self.history()["events"] if e["step"]=="submit"]),1)
        goals=self.agent.inspect()["goals"]
        self.assertEqual(len(goals),2)
        self.assertEqual(goals[0]["id"],goal)
        self.assertEqual(self.status()["calls"],7)
        # The ordinary public board still gets its own existing novelty
        # decision after an isolated task. It cannot recreate this work.
        def quiet(route,prompt,**kw):
            self.assertNotIn("previous_submission",prompt)
            self.assertNotIn("work_1",kw["schema"]["properties"]["action"]["enum"])
            return json.dumps(base.SKIP),(90,10)
        self.model.side_effect=quiet
        self.assertIn(self.wake(),("ready","waiting"))
        self.assertEqual(len(self.agent.inspect()["goals"]),2)
        self.assertEqual(self.wake(),"waiting")

    def test_declined_or_missing_allowance_never_creates_work(self):
        self.prepare(calls=3,continuation=False)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"ready")
        self.assertFalse(self.agent.inspect()["goals"])
        self.assertEqual(self.model.call_count,2)

    def test_finite_approval_cannot_offer_work_after_last_choice(self):
        self.prepare(calls=2)
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.wake(),"completed")
        self.assertFalse(self.agent.inspect()["goals"])
        self.assertEqual(self.status()["calls"],2)

    def test_withdrawal_stops_original_work_before_next_provider_call(self):
        self.prepare();self.tools();self.start()
        self.assertEqual(self.wake(),"ready")  # choose pure tool
        self.manage(1,"duplicate")
        self.assertEqual(self.wake(),"ready")  # retire changed task; no execution
        self.assertEqual(self.model.call_count,3)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],0)
        self.assertNotIn("Verified the local result",str(self.history()))

    def test_lost_checkpoint_and_lost_submission_do_not_repeat_provider(self):
        self.prepare();self.tools();self.start()
        with patch.object(agent_iterative.Iterative,"_commit",side_effect=RuntimeError("cold crash")):
            with self.assertRaises(RuntimeError):
                self.wake()
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.wake(),"ready")  # same completed receipt
        self.assertEqual(self.model.call_count,3)
        for _ in range(3):
            self.assertEqual(self.wake(),"ready")
        def lost(packet):
            reply=self.w.transport(packet)
            if packet["data"].get("action")=="task" and packet["data"].get("step")=="submit":
                raise TimeoutError("lost receipt")
            return reply
        self.assertEqual(self.wake(transport=lost),"check slot")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.history()["task"]["state"],"submitted")
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(self.model.call_count,5)
        self.assertEqual(self.status()["calls"],5)
        self.assertEqual(len([e for e in self.history()["events"] if e["step"]=="submit"]),1)

    def test_unknown_model_receipt_never_dispatches_another_step(self):
        self.prepare();self.tools();self.start()
        self.model.side_effect=OSError("lost provider reply")
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.wake(),"unknown")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.status()["calls"],3)
        self.assertEqual(self.history()["task"]["state"],"working")
