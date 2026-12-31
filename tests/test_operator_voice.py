"""Exercise the signed voice grants, portal action, admission and relay offline.

The operator and Meet transports below carry only synthetic events. Every
application, grant and usage change goes through the real workspace code.
"""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from types import SimpleNamespace as Item
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival as wire, cloud, cloud_meet, cloud_operator_live, cloud_usage, cloud_voice as voice
from studio import org_voice_access, org_store as store
from tests import test_independent_voice as setup
from tests.test_meet_receipts import Peer
from tests.voice_relay_fixture import prepare,audio_sdp


class OperatorVoice(TestCase):
    def setUp(self):
        self.fixture=f=setup.IndependentVoice()
        self.addCleanup(f.doCleanups)
        f.setUp(paired=False)
        self.team=t=f.team
        self.service=f.service
        f.configured=False
        self.service.config.model=""
        self.service.vault.read.side_effect=AssertionError("Never use the vault route")
        self.addCleanup(self.service.vault.read.assert_not_called)
        hosted=self.enterContext(patch.object(voice.client_live,"sdk",side_effect=AssertionError("Never call hosted SDK")))
        self.addCleanup(hosted.assert_not_called)
        self.enterContext(patch.dict(os.environ,STUDIO_LIVE_OPERATOR="synthetic"))
        self.prepared={}
        self.operator=cloud_operator_live
        self.actual_route=self.operator.route
        self.enterContext(patch.object(self.operator,"route",return_value="synthetic-route"))
        self.enterContext(patch.object(self.operator,"operator",return_value=wire.public_key(t.agent,create=False)))
        self.enterContext(patch.object(self.operator,"available",wraps=self.operator.available))
        self.enterContext(patch.object(self.operator,"binding",wraps=self.operator.binding))
        self.enterContext(patch.object(self.operator,"private",side_effect=self.private))
        self.enterContext(patch.object(self.operator,"meeting",side_effect=self.meeting))

    def worker_consent(self,enabled=None,agent=None,**kwargs):
        return self.fixture.consent(enabled,agent,worker=True,meet=True,**kwargs)

    def private(self,identity,profile,sdp,*,worker_turn):
        self.assertEqual(identity,voice.preflight(self.service,identity.ticket))
        self.assertEqual(identity.channel,"Studio call")
        self.assertEqual(identity.route,self.operator.WORKER)
        self.assertEqual(profile["delegation"]["responses"]["model"],"")
        self.assertEqual(sdp,audio_sdp())
        self.assertEqual(worker_turn["ticket"],identity.ticket)
        return Item(session=Item(id="operator_live"),transport=Item(type="webrtc",sdp=audio_sdp(answer=True)))

    def start(self,actor=setup.ACTOR,*,confirm=True):
        if actor not in self.prepared:
            self.prepared[actor]=prepare(self.service,setup.PRIVATE,actor)
        data,auth,_=self.prepared[actor]
        return json.loads(cloud.Service.owner_action(self.service,"voice",dict(data,confirm=confirm),actor,**auth).body)

    def browser(self,**payload):
        return voice.route(self.service,dict(action="update",ticket=setup.PRIVATE,payload=json.dumps(payload)))

    def test_owner_start_without_hosted_credential_or_hosted_model(self):
        self.assertFalse(self.fixture.messages()["voice"])
        self.operator.available.assert_not_called()
        self.assertTrue(self.worker_consent(True)["enabled"])
        self.assertTrue(self.fixture.messages()["voice"])
        with self.assertRaises(ValueError):
            self.start(confirm=False)
        result=self.start()
        self.assertEqual(result,dict(sdp=audio_sdp(answer=True),expires=self.team.now+voice.LENGTH,
                                     private_transcript=True,portrait="",voice_transport="worker_relay"))
        with self.assertRaises(store.Conflict):
            self.start()
        self.operator.private.assert_called_once()
        self.assertNotIn("operator_live",json.dumps(result))
        with self.assertRaises(ValueError):
            self.browser(seconds=4,lines=[setup.line("Private paired speech.")])
        voice.end(self.service,setup.PRIVATE)
        with self.team.db() as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(setup.PRIVATE,)).fetchone()
            self.assertTrue(org_voice_access.private_transcript(db,call))
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken WHERE call=%s",(call["id"],)).fetchone()[0],0)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body='Private paired speech.'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body='Private paired speech.'").fetchone())
            self.assertIsNone(cloud_usage.summary(db,self.team.now+4)["voice_seconds"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
        self.worker_consent(False)
        status=wire.call(self.team.agent,"voice",{"ticket":setup.PRIVATE},self.team.exchange)
        self.assertEqual(status["result"],dict(state="ended",seconds=None,final=False))

    def test_no_shared_service_no_operator_spend(self):
        self.worker_consent(True)
        with patch.dict(os.environ,STUDIO_SHARED_VOICE="0"):
            self.assertFalse(self.fixture.messages()["voice"])
            with self.assertRaises(ValueError):
                self.start()
        self.operator.private.assert_not_called()

    def test_operator_only_child_needs_exact_second_signature(self):
        t=self.team
        one,two=t.submit("Ana"),t.submit("Ben")
        t.call(t.decision())
        first=wire.call(one,"status",{},t.exchange)["member"]
        with self.assertRaises(ValueError):
            self.worker_consent(True,one)
        with self.assertRaises(ValueError):
            self.worker_consent(True,one,approver=two)
        offered=wire.call(one,"voice",dict(worker=True,meet=True),t.exchange)["result"]
        with self.assertRaises(store.Conflict):
            wire.call(one,"voice",dict(enabled=True,scope=offered["scope"],revision=0,worker=True,meet=True),t.exchange)
        grant=self.worker_consent(True,one,approver=t.agent)
        self.assertTrue(grant["enabled"])
        payload=t.sent[-1]["data"]
        self.assertEqual(payload["approval"]["identity"],one.identity)
        self.assertEqual(payload["approval"]["member"],first)
        self.assertTrue(self.fixture.messages(first)["voice"])
        # Re-sign the outer envelope as a different valid worker. Neither
        # the earlier counter-signature nor a newly approved seat can move.
        second=wire.call(two,"voice",dict(worker=True,meet=True),t.exchange)["result"]
        with self.assertRaises(store.Conflict):
            wire.call(two,"voice",dict(payload,scope=second["scope"]),t.exchange)
        self.assertFalse(self.worker_consent(False,one)["enabled"])
        with self.assertRaises(store.Conflict):
            wire.call(one,"voice",dict(payload,revision=2),t.exchange)
        self.assertFalse(self.worker_consent(True,one,approver=t.agent,initial=True)["enabled"])
        self.assertTrue(self.worker_consent(True,one,approver=t.agent)["enabled"])
        self.start(first)
        binding=self.operator.private.call_args.args[0]
        self.assertEqual((binding.actor,binding.pin[1]),(first,3))

    def test_operator_receipt_is_exclusive_to_the_original_applicant(self):
        t=self.team
        other=t.submit("Ben")
        t.call(t.decision())
        wire.call(other,"status",{},t.exchange)
        self.worker_consent(True,other,approver=t.agent)
        self.worker_consent(True)
        self.start()
        with self.assertRaises(ValueError):
            self.browser(seconds=5)
        voice.end(self.service,setup.PRIVATE)
        data={"ticket":setup.PRIVATE}
        with self.assertRaises(ValueError):
            wire.call(other,"voice",data,t.exchange)
        self.assertEqual(wire.call(t.agent,"voice",data,t.exchange)["result"],
                         dict(state="ended",seconds=None,final=False))

    def test_prior_vault_receipt_is_never_an_operator_receipt(self):
        # Preserve a historical non-operator receipt without opening a new
        # central provider call just to construct the old fixture.
        self.worker_consent(True)
        voice.reserve(self.service,setup.ACTOR,"another_operator_ticket")
        with self.team.db() as db:
            pin=org_voice_access._grant(db,setup.ACTOR,self.service.config.deployment)
            old=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,deployment,
                remote,live_seconds,usage_final,room) VALUES(%s,%s,'Studio call','studio',%s,%s,'ended',1,%s,
                'historic_central_session',4,1,'') RETURNING id""",(setup.PRIVATE,setup.ACTOR,self.team.now-10,
                    self.team.now,self.service.config.deployment)).fetchone()[0]
            org_voice_access.bind(db,old,pin,operator=False)
        with self.assertRaises(ValueError):
            wire.call(self.team.agent,"voice",{"ticket":setup.PRIVATE},self.team.exchange)

    def test_operator_consent_cannot_revert_to_configured_vault_or_another_host(self):
        self.fixture.configured=True
        self.service.config.model="studio-paid"
        self.worker_consent(True)
        with patch.dict(os.environ,STUDIO_LIVE_OPERATOR=""):
            self.assertFalse(self.fixture.messages()["voice"])
            with self.assertRaises(ValueError):
                self.start()
        with patch.object(self.operator,"route",return_value="a-different-host"):
            self.assertEqual(self.worker_consent()["state"],"stale")
            with self.assertRaises(ValueError):
                self.start()
        with patch.object(self.operator,"route",self.actual_route):
            self.assertEqual(self.operator.route(),"unavailable")
            self.assertEqual(self.worker_consent(True)["state"],"unavailable")
            self.assertFalse(self.fixture.messages()["voice"])
            with self.assertRaises(ValueError):
                self.start()
        self.operator.private.assert_not_called()

    def test_retired_plain_vault_mode_never_creates_a_grant_or_new_call(self):
        self.fixture.configured=True
        self.service.config.model="hosted-model"
        with patch.dict(os.environ,STUDIO_LIVE_OPERATOR=""):
            self.assertEqual(self.worker_consent(True)["state"],"unavailable")
            self.assertFalse(self.fixture.messages()["voice"])
            with self.assertRaises(ValueError):
                self.start()
        self.assertFalse(self.fixture.messages()["voice"])
        self.worker_consent(True)
        self.start()
        self.operator.private.assert_called_once()

    def test_unavailable_or_wrong_operator_never_falls_back(self):
        self.fixture.configured=True
        self.service.config.model="unused"
        self.worker_consent(True)
        # The worker route never probes the paired SSH host for private audio.
        self.operator.available.return_value=False
        self.assertTrue(self.fixture.messages()["voice"])
        self.operator.binding.side_effect=None
        self.operator.binding.return_value="wrong transport"
        with self.assertRaises(RuntimeError):
            self.start()
        self.operator.private.assert_not_called()

    def test_lost_live_reply_keeps_pending_expense_and_never_resends(self):
        self.worker_consent(True)
        self.operator.private.side_effect=TimeoutError("simulated receipt loss")
        with self.assertRaises(RuntimeError):
            self.start()
        with self.assertRaises(store.Conflict):
            self.start()
        self.operator.private.assert_called_once()
        with self.team.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,remote FROM org_calls").fetchone()),
                             ("interrupted","pending"))
            self.assertEqual(cloud_usage.summary(db,self.team.now)["voice_unreported"],1)

    def test_explicit_operator_refusal_releases_only_its_pending_receipt(self):
        self.worker_consent(True)
        self.operator.private.side_effect=self.operator.Refused("definite")
        with self.assertRaises(RuntimeError):
            self.start()
        self.operator.private.assert_called_once()
        with self.team.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,remote FROM org_calls").fetchone()),
                             ("interrupted",""))
            self.assertEqual(cloud_usage.summary(db,self.team.now)["voice_unreported"],0)

    def test_dispatch_marker_is_single_use_even_after_reopen(self):
        self.worker_consent(True)
        voice.reserve(self.service,setup.ACTOR,setup.PRIVATE)
        identity=voice.credential(self.service,setup.PRIVATE)
        self.assertEqual(identity,voice.preflight(self.service,setup.PRIVATE,admitted=True))
        self.assertEqual(identity,voice.preflight(self.service,setup.PRIVATE))
        with self.assertRaises(store.Conflict):
            voice.preflight(self.service,setup.PRIVATE,admitted=True)
        self.worker_consent(False)
        with self.assertRaises(store.Conflict):
            voice.preflight(self.service,setup.PRIVATE)

    @asynccontextmanager
    async def meeting(self,binding,*,authorize=None):
        self.assertEqual(binding.address,self.invite.address)
        self.assertEqual(binding.channel,"Meet")
        self.assertEqual(binding.ticket,self.invite.ticket)
        self.assertEqual(binding,voice.preflight(self.service,binding.ticket,address=binding.address))
        if self.withdraw:
            self.fixture.consent(False)
        sent=self.sent
        refusal=self.refusal
        class Live:
            handoffs=displays=False
            async def send(self,event):
                if refusal=="before":
                    raise cloud_operator_live.Refused("not dispatched")
                sent.append(event)
            async def recv(self):
                if refusal=="after":
                    return Item(type="error",status="refused")
                return Item(type="session.started",session=Item(id="synthetic"))
            async def __aiter__(self):
                yield Item(type="session.usage.updated",usage=Item(seconds=3))
                yield Item(type="session.closed",reason="remote_hangup",usage=Item(seconds=7))
        yield Live()

    async def attend(self,withdraw=False,refusal=""):
        self.fixture.consent(True)
        self.withdraw=withdraw
        self.refusal=refusal
        self.invite=self.fixture.account()
        self.sent=[]
        leaves=[]
        @asynccontextmanager
        async def slot():
            ready=asyncio.get_running_loop().create_future()
            ready.set_result(Peer())
            yield "wss://fixture.invalid/",ready
        def api(path,body=None):
            if not path:
                return dict(id="bot_synthetic")
            if path.endswith("/leave"):
                leaves.append(path)
                return dict(state="ended")
            return dict(state="joined_not_recording")
        with patch.object(cloud_meet.client_live,"meeting_sdk",
                          side_effect=AssertionError("Studio must not open the provider")) as direct:
            try:
                async with asyncio.timeout(5):
                    from tests.meet_fixtures import choose_join
                    choose_join(self.service,self.invite)
                    await cloud_meet.visit(self.service,api,Item(slot=slot),self.invite,cloud_meet.Floor())
            finally:
                direct.assert_not_called()
                self.assertEqual(leaves,["/bot_synthetic/leave"])

    def test_invited_operator_meet_reaches_real_relay_and_settles_usage(self):
        asyncio.run(self.attend())
        starts=[s for s in self.sent if s["type"]=="session.start"]
        self.assertEqual(len(starts),1)
        self.assertEqual(starts[0]["session"]["delegation"]["responses"]["model"],"")
        with self.team.db() as db:
            call=db.execute("SELECT status,live_seconds,usage_final FROM org_calls").fetchone()
            self.assertEqual(tuple(call),("ended",7,1))
            self.assertEqual(cloud_usage.summary(db,self.team.now+7)["voice_unreported"],0)

    def test_withdrawal_during_connector_admission_stops_before_session_start(self):
        with self.assertRaises(store.Conflict):
            asyncio.run(self.attend(withdraw=True))
        self.assertFalse(self.sent)
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_calls WHERE remote!=''").fetchone())

    def assert_refused(self,stage):
        with self.assertRaises(cloud_operator_live.Refused):
            asyncio.run(self.attend(refusal=stage))
        with self.team.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,remote FROM org_calls").fetchone()),
                             ("interrupted",""))
            self.assertEqual(cloud_usage.summary(db,self.team.now)["voice_unreported"],0)

    def test_meet_before_dispatch_refusal(self):
        self.assert_refused("before")
        self.assertFalse(self.sent)

    def test_meet_refusal_after_operator_response(self):
        self.assert_refused("after")
        self.assertEqual([s["type"] for s in self.sent],["session.start"])
