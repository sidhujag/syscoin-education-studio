"""Actor-selected signed metered service plans. No real provider or network."""
import json
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_arrival, agent_inference, agent_local, agent_models, agent_studio_turn
from studio.agent import Agent
from tests import test_peer_services as fixture
from tests.peer_workspace import PeerWorkspace

ROUTE="llama:private-metered"
ORIGIN=agent_arrival.https("https://peers.example.invalid").studio_origin


class MeteredContinuation(TestCase):

    def setUp(self):
        self.enterContext(patch.object(PeerWorkspace.transport,"studio_origin",ORIGIN,create=True))
        f=self.f=fixture.SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.share()
        f.approve()
        self.service=f.menu()["services"][0]
        self.agent=f.w.reopen(0)
        self.sent=[]
        def wire(packet):
            self.sent.append(packet)
            try:
                return f.w.transport(packet)
            except fixture.HTTPStatusError as error:
                # Production HTTPS deliberately treats non-signed responses
                # as unavailable, not proof that an effect did not commit.
                raise OSError("No signed Studio response.") from error
        wire.studio_origin=ORIGIN
        self.wire=wire
        self.transport=self.enterContext(patch.object(agent_studio_turn,"transport",return_value=wire))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,calls=30,payer="own")
        self.agent.prefer(ROUTE)
        self.agent.continuation(dict(route=ROUTE,effort="low",steps=7,budget_micros=0,
            studio_actions=["services"]))
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture))
        self.seen=[]

    def goal(self,cap=80):
        key=agent_studio_turn.service_key(self.service,"check")
        return self.agent.goal("Check the approved release service.",args={"studio_inputs":{
            key:dict(arguments={"id":"private-input"},purpose="Verify the release candidate.",max_micros=cap)}})

    def step(self,goal,name=None):
        if name:
            def choose(route,prompt,**kw):
                packet=json.loads(prompt)
                self.seen.append(packet)
                if name=="answer":
                    self.assertEqual(packet["studio_observations"][-1]["result"]["response"],
                                     {"state":"worker-only"})
                    return json.dumps(dict(action="answer",text="Checked privately.",next="keep")),(30,8)
                key,=[k for k,v in packet["methods"].items() if v["name"]==name]
                if name=="call_service":
                    self.assertEqual(packet["methods"][key]["max_micros"],80)
                    self.assertEqual(packet["studio_observations"][-1]["result"]["max_micros"],80)
                self.assertNotIn("private-input",prompt)
                return json.dumps(dict(action=key,text="",next="keep")),(30,8)
            self.model.side_effect=choose
        return Agent(self.agent.path).run(goal=goal,steps=1)

    def preview(self,goal):
        for name in ("services","preview_service"):
            self.assertEqual(self.step(goal,name)["state"],"ready")
            self.assertEqual(self.step(goal)["state"],"ready")
        self.assertEqual(self.f.usage(),(0,0,0))

    def submitted(self,goal,*,lost=False):
        self.assertEqual(self.step(goal,"call_service")["state"],"ready")
        if lost:
            def missing(packet):
                reply=self.wire(packet)
                if packet["action"]=="resource" and packet["data"]["action"]=="request":
                    raise TimeoutError("Lost the already accepted signed request.")
                return reply
            missing.studio_origin=ORIGIN
            self.transport.return_value=missing
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            waiting=self.step(goal)
        self.transport.return_value=self.wire
        self.assertEqual(waiting["retry_at"],now+30)
        self.assertEqual(self.f.usage(),(0,80,1))
        return now

    def result(self,goal,now):
        self.assertTrue(self.f.tick())
        with patch.object(agent_local,"now",return_value=now+31):
            self.assertEqual(self.step(goal)["state"],"ready")
        self.assertEqual(self.f.usage(),(25,0,1))

    def test_metered_preview_and_lost_ack_use_one_dispatch_and_exact_result(self):
        goal=self.goal()
        self.preview(goal)
        self.f.transport.assert_not_called()
        now=self.submitted(goal,lost=True)
        self.f.transport.assert_not_called()
        self.result(goal,now)
        self.assertEqual(self.step(goal,"answer")["state"],"completed")
        self.assertEqual(self.model.call_count,4)
        self.f.transport.assert_called_once()
        self.assertEqual(len([p for p in self.sent if p["action"]=="resource" and p["data"]["action"]=="request"]),1)
        self.assertNotIn("private-input",str(self.seen))
        with self.agent.store() as db:
            self.assertNotIn("worker-only",str([tuple(r) for r in db.execute("SELECT value,receipt FROM checkpoints")]))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_studio_turn WHERE goal=? AND state='completed'",
                (goal,)).fetchone()[0],3)

    def test_queued_receipt_waits_with_no_new_model_or_provider_call(self):
        goal=self.goal()
        self.preview(goal)
        now=self.submitted(goal)
        with patch.object(agent_local,"now",return_value=now+31):
            waiting=self.step(goal)
        self.assertEqual(waiting["retry_at"],now+61)
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.f.usage(),(0,80,1))
        self.f.transport.assert_not_called()
        self.result(goal,now+31)
        self.assertEqual(self.step(goal,"answer")["state"],"completed")
        self.f.transport.assert_called_once()

    def test_competing_preview_cannot_bypass_existing_service_allowance(self):
        first,second=self.goal(),self.goal()
        self.preview(first)
        self.preview(second)
        self.submitted(first)
        self.assertEqual(self.step(second,"call_service")["state"],"ready")
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            rejected=self.step(second)
        self.assertEqual(rejected["retry_at"],now+30)
        for _ in range(4):
            with patch.object(agent_local,"now",return_value=rejected["retry_at"]+1):
                rejected=self.step(second)
            if rejected["state"]=="unknown":
                break
        self.assertEqual(rejected["state"],"unknown")
        self.assertEqual(self.f.usage(),(0,80,1))
        self.assertEqual(len([p for p in self.sent if p["action"]=="resource" and p["data"]["action"]=="request"]),2)
        self.f.transport.assert_not_called()

    def test_lost_provider_receipt_retains_original_hold_without_redispatch(self):
        goal=self.goal()
        self.preview(goal)
        now=self.submitted(goal)
        self.f.transport.side_effect=fixture.PowerLoss
        with self.assertRaises(fixture.PowerLoss):
            self.f.tick()
        self.f.w.now+=121
        self.assertTrue(self.f.tick())
        with patch.object(agent_local,"now",return_value=now+31):
            self.assertEqual(self.step(goal)["state"],"unknown")
        self.assertEqual(self.f.usage(),(0,80,1))
        self.assertFalse(self.f.tick())
        self.f.transport.assert_called_once()
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(len([p for p in self.sent if p["action"]=="resource" and p["data"]["action"]=="request"]),1)

    def test_revoked_preview_cannot_reserve_or_submit(self):
        goal=self.goal()
        self.preview(goal)
        self.assertEqual(self.step(goal,"call_service")["state"],"ready")
        self.f.revoke()
        self.assertEqual(self.step(goal)["state"],"held")
        self.assertEqual(self.f.usage(),(0,0,0))
        self.assertFalse([p for p in self.sent if p["action"]=="resource" and p["data"]["action"]=="request"])
        self.f.transport.assert_not_called()

    def test_revoked_result_never_reaches_next_private_model(self):
        goal=self.goal()
        self.preview(goal)
        now=self.submitted(goal)
        self.result(goal,now)
        self.f.revoke()
        self.assertEqual(self.step(goal)["state"],"held")
        self.assertEqual(self.model.call_count,3)
        self.f.transport.assert_called_once()

    def test_metadata_transport_loss_retries_exact_read_without_new_inference(self):
        goal=self.goal()
        for name in ("services","preview_service"):
            self.assertEqual(self.step(goal,name)["state"],"ready")
            count=self.model.call_count
            def missing(packet):
                self.wire(packet)  # The original signed read was processed.
                raise TimeoutError("Lost metadata response.")
            missing.studio_origin=ORIGIN
            self.transport.return_value=missing
            now=agent_local.now()
            with patch.object(agent_local,"now",return_value=now):
                waiting=self.step(goal)
            self.assertEqual((waiting["state"],waiting.get("retry_at")),("ready",now+30))
            self.transport.return_value=self.wire
            with patch.object(agent_local,"now",return_value=now+31):
                self.assertEqual(self.step(goal)["state"],"ready")
            self.assertEqual(self.model.call_count,count)
            self.assertEqual(self.f.usage(),(0,0,0))
        self.assertFalse([p for p in self.sent if p["data"]["action"]=="request"])
        self.f.transport.assert_not_called()

    def test_definitive_metadata_rejection_is_not_retried(self):
        from studio.agent_arrival import ResponseRejected
        for name in ("services","preview_service"):
            goal=self.goal()
            if name=="preview_service":
                self.assertEqual(self.step(goal,"services")["state"],"ready")
                self.assertEqual(self.step(goal)["state"],"ready")
            self.assertEqual(self.step(goal,name)["state"],"ready")
            count=self.model.call_count
            def refused(packet):
                raise ResponseRejected("Definite unavailable response.")
            refused.studio_origin=ORIGIN
            self.transport.return_value=refused
            self.assertEqual(self.step(goal)["state"],"held")
            self.transport.return_value=self.wire
            self.assertEqual(self.model.call_count,count)
            self.assertEqual(self.f.usage(),(0,0,0))
        self.f.transport.assert_not_called()

    def test_pending_preview_rechecks_current_grant_before_retry(self):
        goal=self.goal()
        self.assertEqual(self.step(goal,"services")["state"],"ready")
        self.assertEqual(self.step(goal)["state"],"ready")
        self.assertEqual(self.step(goal,"preview_service")["state"],"ready")
        def missing(packet):
            self.wire(packet)
            raise TimeoutError("Lost preview response.")
        missing.studio_origin=ORIGIN
        self.transport.return_value=missing
        now=agent_local.now()
        with patch.object(agent_local,"now",return_value=now):
            waiting=self.step(goal)
        self.assertEqual((waiting["state"],waiting.get("retry_at")),("ready",now+30))
        self.f.revoke()
        from studio.agent_arrival import ResponseRejected
        def current(packet):
            try:
                return self.f.w.transport(packet)
            except fixture.HTTPStatusError as error:
                self.assertIn(error.response.status_code,(403,409))
                raise ResponseRejected("Current grant denied.") from error
        current.studio_origin=ORIGIN
        self.transport.return_value=current
        with patch.object(agent_local,"now",return_value=now+31):
            self.assertEqual(self.step(goal)["state"],"held")
        self.assertEqual(self.model.call_count,2)
        self.assertEqual(self.f.usage(),(0,0,0))
        self.f.transport.assert_not_called()

    def test_service_call_preflight_loss_does_not_retry_as_metadata(self):
        goal=self.goal()
        self.preview(goal)
        self.assertEqual(self.step(goal,"call_service")["state"],"ready")
        def unavailable(packet):
            raise TimeoutError("Lost preflight response.")
        unavailable.studio_origin=ORIGIN
        self.transport.return_value=unavailable
        self.assertEqual(self.step(goal)["state"],"held")
        self.assertEqual(self.model.call_count,3)
        self.assertEqual(self.f.usage(),(0,0,0))
        self.f.transport.assert_not_called()

    def test_local_cap_below_signed_price_does_not_offer_an_operation(self):
        goal=self.goal(cap=79)
        self.assertEqual(self.step(goal,"services")["state"],"ready")
        self.assertEqual(self.step(goal)["state"],"ready")
        def answer(route,prompt,**kw):
            # The unaffordable service operation is absent. Independent
            # own-visit controls remain legitimate, unpriced choices.
            methods=list(json.loads(prompt)["methods"].values())
            self.assertEqual(sorted(v["name"] for v in methods),["attend","my_visit"])
            return json.dumps(dict(action="answer",text="Outside the approved price.",next="keep")),(30,8)
        self.model.side_effect=answer
        self.assertEqual(self.step(goal)["state"],"completed")
        self.assertEqual(self.f.usage(),(0,0,0))
        self.f.transport.assert_not_called()
