"""Cold private wakes against a synthetic founder and the in-process signed route."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from fastapi.testclient import TestClient

from studio import agent_arrival, agent_inference as ai, agent_initiative as initiative, agent_models, cloud
from studio.agent import Agent
from tests import test_peer_compute as cpu, test_peer_placement as placement


FOCUS = "Public build guidelines."
SKIP = dict(action="skip",reason="")
LIMIT = dict(action="event:1",reason="Excessive use")
REVOKE = dict(action="grant:1",reason="Outside the shared objective")
BOARD = dict(action="skip",title="",text="")


class Supervision(TestCase):
    def setUp(self):
        self.p = p = placement.Placement()
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.peer = p.submit("Tala")
        p.call(p.decision())
        p.service.config.origin,p.service.config.alias = "https://sample.invalid",""
        self.http = self.enterContext(TestClient(cloud.routes(p.service),base_url=p.service.config.origin))
        self.model = self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.sent = []

    def send(self,packet):
        self.sent.append(packet["data"])
        response = self.http.post("/api/studio?op=arrival",json=packet)
        if response.status_code in (403,409):
            raise ValueError("Review unavailable.")
        self.assertEqual(response.status_code,200)
        return response.json()

    def query(self,action,channel="resource",**data):
        return agent_arrival.call(self.peer,channel,dict(action=action,**data),self.send)["result"]

    def search(self,purpose="Review public references."):
        token = self.query("catalog")["resources"]["knowledge"]
        return self.query("knowledge",grant=token,query="Private search phrase",purpose=purpose,ids=[])

    def job(self,operation="trial"):
        if operation=="trial":
            actor = agent_arrival.call(self.peer,"status",{},self.send)["member"]
            with self.p.db() as db:
                cpu.sample(db,self.p.now)
                cpu.authorize(db,self.p.now,actor=actor,deployment="offline")
        token = self.query("status","compute")["grants"][0]["grant"]
        return self.query("submit","compute",operation=operation,grant=token,program=cpu.PROGRAM,
                          purpose="Compare the public sample.")

    def approve(self,agent=None,**terms):
        spec = dict(operation="review",objective=placement.GOAL,focus=FOCUS,calls=1,oversee=True)
        return initiative.volunteer(agent or self.p.agent,transport=self.send,**(spec | terms))

    def wake(self,answer=SKIP,*,during=None,transport=None):
        def complete(route,prompt,**options):
            if during:
                during()
            return json.dumps(answer),(24,11)
        self.model.side_effect = complete
        return initiative.idle(Agent(self.p.agent.path),transport or self.send)

    def status(self,operation="review",**fields):
        return initiative.status(Agent(self.p.agent.path),operation,**fields)

    def test_oversight_requires_separate_permission_and_a_manager(self):
        self.search()
        self.assertRaises(ValueError,self.approve,self.peer)
        self.assertRaises(ValueError,self.approve,oversee=1)
        self.assertRaises(ValueError,self.approve,objective="Another direction")
        self.approve(oversee=False)
        self.assertRaises(ValueError,self.approve)
        self.sent.clear()
        self.assertEqual(self.wake(BOARD),"completed")
        self.assertFalse(self.status()["oversee"])
        self.assertEqual([r["action"] for r in self.sent],["sync"])
        self.assertNotIn("shared_uses",self.model.call_args.args[1])

    def test_two_private_choices_and_public_initiative_share_one_limit(self):
        self.p.agent.remember("Owner's private note.")
        self.search()
        self.job()
        self.approve(calls=4)
        self.sent.clear()
        self.assertEqual(self.wake(LIMIT),"ready")
        self.assertEqual([r["action"] for r in self.sent],["notice","supervise"])
        self.assertEqual(self.status()["last"],"restricted")
        self.assertNotIn("knowledge",self.query("catalog")["resources"])
        self.assertEqual(self.query("status","compute")["jobs"][0]["state"],"queued")
        prompt = json.loads(self.model.call_args.args[1])
        self.assertEqual(set(prompt["shared_uses"]),{"grant:1","event:1"})
        self.assertEqual(set(prompt),{"member","objective","shared_uses"})
        choices = actual_functions(self.model.call_args.kwargs)["restrict_resource"]["properties"]["target"]["enum"]
        self.assertEqual(set(choices),{"event:1","grant:1"})
        for hidden in (FOCUS,"Owner's private note.","Private search phrase",cpu.PROGRAM,"signature","proof"):
            self.assertNotIn(hidden,str(prompt))
        # Only the chosen restriction settled. Explicitly pass on the other grant.
        self.assertEqual(self.wake(),"ready")
        self.assertEqual(set(json.loads(self.model.call_args.args[1])["shared_uses"]),{"grant:1"})
        self.assertEqual(self.status()["last"],"skip")
        self.assertEqual(self.wake(BOARD),"ready")
        public = json.loads(self.model.call_args.args[1])
        self.assertIn("records",public)
        self.assertNotIn("shared_uses",public)
        self.assertNotIn("Review public references.",str(public))
        self.assertEqual(self.wake(),"waiting")
        self.job("another")
        self.assertEqual(self.wake(REVOKE),"completed")
        self.assertEqual(self.status()["last"],"revoked")
        self.assertFalse(self.query("status","compute")["grants"])
        self.assertEqual(self.wake(),"idle")
        self.assertEqual(self.model.call_count,self.status()["calls"])
        with self.p.db() as db:
            self.assertFalse(db.table_exists("org_turns"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0],1)

    def test_fresh_incident_once_without_paying_on_every_heartbeat(self):
        self.approve(calls=5)
        self.assertEqual(self.wake(BOARD),"ready")
        self.job()
        self.assertEqual(self.wake(),"ready")
        def sample(delta,load,ram):
            self.p.now+=delta
            with self.p.db() as db:
                cpu.sample(db,self.p.now,load100=load,ram_available_mib=ram)
        sample(1,180,2000)
        self.assertEqual(self.wake(),"waiting")
        sample(1,200,500)
        self.assertEqual(self.wake(),"waiting")
        sample(25,230,640)
        self.assertEqual(self.wake(),"ready")
        self.assertIn("Low available memory",self.model.call_args.args[1])
        sample(5,250,710)
        self.assertEqual(self.wake(),"waiting")
        sample(10,120,4100)
        self.assertEqual(self.wake(),"waiting")
        self.assertEqual(self.model.call_count,3)

    def test_job_changes_after_dispatch_before_commit_hold_the_exact_choice(self):
        self.job()
        self.approve()
        def change(packet):
            if packet["data"]["action"]=="supervise":
                self.job("updated")
            return self.send(packet)
        self.assertEqual(self.wake(REVOKE,transport=change),"completed")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual(len(self.query("status","compute")["jobs"]),2)
        self.model.assert_called_once()

    def test_changed_direction_even_when_restored_needs_new_authority(self):
        self.search()
        self.approve()
        def switch():
            self.p.share(False)
            self.p.share(True)
        self.assertEqual(self.wake(LIMIT,during=switch),"completed")
        self.assertEqual(self.status()["last"],"stale")
        self.assertIn("knowledge",self.query("catalog")["resources"])
        self.model.assert_called_once()

    def test_replaced_local_model_permission_cannot_send_the_old_selection(self):
        self.search()
        self.approve()
        def replace():
            with self.p.agent.store(write=True) as db:
                ai.grant(db,self.p.agent.actor,route="llama:test",private=True)
        self.assertEqual(self.wake(LIMIT,during=replace),"completed")
        self.assertEqual(self.status()["last"],"failed")
        self.assertFalse(any(r["action"]=="supervise" for r in self.sent))
        self.assertIn("knowledge",self.query("catalog")["resources"])

    def test_replaced_permission_after_inference_only_reads_a_receipt(self):
        self.lose(commit=False)
        with self.p.agent.store(write=True) as db:
            ai.grant(db,self.p.agent.actor,route="llama:test",private=True)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual(self.status()["last"],"stale")
        self.assertEqual([r["action"] for r in self.sent],["receipt"])
        self.assertIn("knowledge",self.query("catalog")["resources"])
        self.model.assert_called_once()

    def test_late_worker_cannot_spend_a_superseded_reservation(self):
        self.search()
        self.approve()
        infer = ai.infer
        def overlap(*args,**kw):
            self.search("Another public reference.")
            self.assertEqual(initiative.idle(Agent(self.p.agent.path),self.send),"ready")
            return infer(*args,**kw)
        with patch.object(ai,"infer",side_effect=overlap):
            self.assertEqual(self.wake(LIMIT),"held")
        self.model.assert_not_called()
        self.assertEqual(self.status()["calls"],0)
        self.assertEqual(self.wake(),"completed")
        self.model.assert_called_once()
        self.assertIn("event:2",self.model.call_args.args[1])

    def test_review_receipt_is_bound_to_the_member_and_exact_fields(self):
        self.search()
        self.approve()
        self.assertEqual(self.wake(LIMIT),"completed")
        action, = [r for r in self.sent if r["action"]=="supervise"]
        def send(agent,**edits):
            return agent_arrival.call(agent,"resource",dict(action,**edits),self.send)["result"]
        self.assertEqual(send(self.p.agent)["state"],"restricted")
        self.assertRaises(ValueError,send,self.p.agent,reason="Capacity pressure")
        self.assertRaises(ValueError,send,self.peer)
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0],1)

    def test_unoffered_restriction_cannot_grant_or_revoke(self):
        self.search()
        self.approve()
        self.assertEqual(self.wake(REVOKE),"completed")
        self.assertEqual(self.status()["last"],"failed")
        self.assertFalse(any(r["action"]=="supervise" for r in self.sent))
        self.assertIn("knowledge",self.query("catalog")["resources"])

    def lose(self,*,commit):
        self.search()
        self.approve()
        def drop(packet):
            if packet["data"]["action"]=="supervise":
                if commit:
                    self.send(packet)
                raise TimeoutError
            return self.send(packet)
        self.assertRaises(TimeoutError,self.wake,LIMIT,transport=drop)
        self.assertEqual(self.status()["calls"],1)
        self.sent.clear()

    def test_lost_reply_recovers_historical_receipt_after_sharing_paused(self):
        self.lose(commit=True)
        self.p.share(False)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual([r["action"] for r in self.sent],["receipt"])
        self.assertEqual(self.status()["last"],"restricted")
        self.model.assert_called_once()

    def test_lost_before_commit_reuses_decision_once(self):
        self.lose(commit=False)
        self.assertEqual(self.wake(),"completed")
        self.assertEqual([r["action"] for r in self.sent],["receipt","supervise"])
        self.assertEqual(self.status()["last"],"restricted")
        self.model.assert_called_once()

    def test_personal_pause_retires_an_unsubmitted_restriction(self):
        self.lose(commit=False)
        self.p.agent.pause()
        self.assertEqual(self.wake(),"paused")
        self.p.agent.resume()
        self.assertEqual(self.wake(),"completed")
        self.assertEqual([r["action"] for r in self.sent],["receipt"])
        self.assertEqual(self.status()["last"],"stale")
        self.assertIn("knowledge",self.query("catalog")["resources"])
        self.model.assert_called_once()

    def test_stop_during_inference_keeps_cost_and_cannot_publish(self):
        self.search()
        self.approve()
        self.assertEqual(self.wake(LIMIT,during=lambda:self.status(stop=True)),"held")
        self.assertEqual(self.status()["calls"],1)
        self.assertEqual(self.wake(),"idle")
        self.assertIn("knowledge",self.query("catalog")["resources"])
        self.assertFalse(any(r["action"]=="supervise" for r in self.sent))

    def test_lost_model_reply_never_repeats_inference(self):
        self.search()
        self.approve()
        self.model.side_effect = TimeoutError
        for _ in range(2):
            self.assertEqual(initiative.idle(Agent(self.p.agent.path),self.send),"unknown")
        self.model.assert_called_once()
        self.assertEqual(self.status()["calls"],1)
        self.assertIn("knowledge",self.query("catalog")["resources"])

    def test_remote_model_needs_explicit_paid_choice_and_existing_personal_allowance(self):
        self.search()
        agent = self.p.agent
        route = "openai:example-fixture"
        with patch.dict("os.environ",{"FAKE_MODEL":"synthetic-local-fixture"}):
            with agent.store(write=True) as db:
                ai.grant(db,agent.actor,route=route,private=True,calls=1,key_env="FAKE_MODEL",
                         budget_micros=100000,input_rate=1000,output_rate=1000)
                ai.prefer(db,agent.actor,route=route,now=self.p.now)
            self.approve()
            self.assertEqual(self.wake(),"held")
            self.assertEqual(self.status(stop=True)["calls"],0)
            self.model.assert_not_called()
            self.approve(operation="paid",calls=3,allow_paid=True)
            self.assertEqual(self.wake(),"ready")
            self.search("Follow up on public references.")
            self.assertEqual(self.wake(),"held")
            self.assertEqual(self.status(operation="paid")["calls"],1)
            self.model.assert_called_once()
