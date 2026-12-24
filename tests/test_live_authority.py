"""Signed operator openings with an in-process channel and synthetic SDK."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import AsyncMock, patch

from studio import agent_arrival as wire, agent_live_sdk, client_live, cloud_meet
from studio import cloud_operator_live as gateway, cloud_voice, org_arrivals, org_attendance
from studio.agent_store import digest
from tests import test_live_connection as fixture, meet_fixtures


class Authority(TestCase):
    def setUp(self):
        self.personalize = agent_live_sdk._append_context
        self.sideband = agent_live_sdk._sideband
        self.call = c = fixture.Connection()
        self.addCleanup(c.doCleanups)
        c.setUp()
        self.f = c.f
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("No network")))
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("No DNS")))

    def runs(self):
        with self.f.agent.store() as db:
            return list(map(tuple,db.execute("SELECT state,cost,dispatches FROM agent_model_runs WHERE kind='live'")))

    def consent(self, enabled):
        self.assertIs(wire.voice(self.f.agent,self.f.send,enabled=enabled,worker=True,meet=True)["enabled"],enabled)

    def refused(self):
        with self.assertRaises(RuntimeError):
            self.call.start()
        self.call.sdk.create.assert_not_called()
        self.call.ctx.assert_not_awaited()
        self.assertEqual(self.runs(),[])
        self.assertEqual(self.call.status()[1],"")
        with self.f.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM agent_live_calls").fetchone()[0],"refused")

    def test_signature_binds_fresh_challenge_and_original_opening(self):
        self.call.start()
        _, opening, request, response, background, accepted, answer = self.call.wire
        record = wire._verify(opening["authorization"]["workspace"],client_live.LABEL,opening["authorization"])
        with self.assertRaises(ValueError):
            wire._verify(record["workspace"],b"operator-live-start",opening["authorization"])
        self.assertEqual(len({record["nonce"],request["nonce"],background["nonce"]}),3)
        for prompt,reply,purpose in ((request,response,client_live.DISPATCH),
                                     (background,accepted,client_live.BACKGROUND)):
            self.assertEqual(wire._verify(record["workspace"],purpose,reply["authorization"]),
                             dict(binding=digest(record),nonce=prompt["nonce"]))
        self.assertEqual(answer["type"],"private")
        self.assertEqual(self.runs(),[("completed",None,1)])

    def test_prepared_request_cannot_survive_withdrawal_in_transit(self):
        self.call.change = lambda item: self.consent(False) if item["type"]=="open" else None
        self.refused()
        self.call.api.assert_called_once()

    def test_owner_ends_while_opening_sdk(self):
        def stop(*args,**kw):
            cloud_voice.end(self.call.service,fixture.TICKET)
            return nullcontext(self.call.sdk)
        self.call.api.side_effect = stop
        self.refused()
        self.assertEqual(self.call.status(),("ended",""))

    def test_signed_regrant_in_sdk_needs_a_fresh_call(self):
        def renew(*args,**kw):
            self.consent(False)
            self.consent(True)
            return nullcontext(self.call.sdk)
        self.call.api.side_effect = renew
        self.refused()
        self.call.api.side_effect = None
        cloud_voice.start(self.call.service,dict(action="start",ticket=fixture.TICKET+"_new",
                            member="coordinator",sdp="v=0\r\nm=audio 9",confirm=True))
        self.assertEqual(self.runs(),[("completed",None,1)])

    def test_proof_for_another_challenge_is_rejected(self):
        def substitute(item):
            if item["type"]=="dispatch":
                proof = item["authorization"].copy()
                proof.pop("signature")
                proof["nonce"] = "0"*64
                with self.f.db() as db:
                    item["authorization"] = wire._signed(org_arrivals._signer(db),client_live.DISPATCH,proof)
        self.call.change = substitute
        self.refused()

    def in_flight(self, withdraw, lost=False):
        sent, release = Event(), Event()
        def wait(**kwargs):
            sent.set()
            if not release.wait(5) or lost:
                raise TimeoutError()
            return self.call.sdk.create.return_value
        self.call.sdk.create.side_effect = wait
        with ThreadPoolExecutor(1) as pool:
            answer = pool.submit(self.call.start)
            try:
                self.assertTrue(sent.wait(5))
                self.assertEqual(self.runs(),[("unknown",None,1)])
                withdraw()
            finally:
                release.set()
            with self.assertRaises(RuntimeError):
                answer.result(timeout=5)
        self.call.sdk.create.assert_called_once()
        self.call.ctx.assert_not_awaited()
        self.assertEqual(self.runs(),[("unknown" if lost else "completed",None,1)])
        self.assertEqual(self.call.status()[1],"pending")
        self.assertNotIn(self.call.secret,repr(self.call.wire))

    def test_hangup_before_provider_ack_preserves_charge_and_skips_sideband(self):
        self.in_flight(lambda:cloud_voice.end(self.call.service,fixture.TICKET))

    def test_withdrawal_before_provider_ack_skips_personal_notes(self):
        self.in_flight(lambda:self.consent(False))

    def test_withdrawal_and_lost_provider_ack_stay_unknown(self):
        self.in_flight(lambda:self.consent(False),lost=True)

    def test_hangup_during_sideband_connection_sends_no_private_content(self):
        side = AsyncMock()
        def attach(**kwargs):
            cloud_voice.end(self.call.service,fixture.TICKET)
            return nullcontext(side)
        client = SimpleNamespace(live=SimpleNamespace(sideband=SimpleNamespace(connect=attach)))
        self.call.ctx.side_effect = self.personalize
        self.enterContext(patch.object(agent_live_sdk,"_sideband",self.sideband))
        with (patch("openai.AsyncOpenAI",return_value=nullcontext(client)),
              patch("openai.DefaultAsyncHttpxClient",return_value=None),self.assertRaises(RuntimeError)):
            self.call.start()
        self.call.ctx.assert_not_awaited()
        self.assertFalse([c for c in side.send.await_args_list if c.args[0]["type"]!="session.close"])
        self.assertEqual(self.runs(),[("completed",None,1)])

    def test_withdrawal_during_first_private_fragment_blocks_remaining_content(self):
        self.f.agent.memory(profile="Check compiler first. "*30+"Later reminder")
        side = AsyncMock()
        async def withdraw(packet):
            self.consent(False)
        side.send.side_effect = withdraw
        client = SimpleNamespace(live=SimpleNamespace(sideband=SimpleNamespace(connect=lambda **kw:nullcontext(side))))
        self.call.ctx.side_effect = self.personalize
        self.enterContext(patch.object(agent_live_sdk,"_sideband",self.sideband))
        with (patch("openai.AsyncOpenAI",return_value=nullcontext(client)),
              patch("openai.DefaultAsyncHttpxClient",return_value=None),self.assertRaises(RuntimeError)):
            self.call.start()
        hints=[c for c in side.send.await_args_list if c.args[0]["type"]=="session.thinking.append"]
        self.assertEqual(len(hints),1)
        self.assertNotIn("Later reminder",repr(hints))
        self.assertNotIn("Later reminder",repr(self.call.wire))
        self.assertEqual(self.runs(),[("completed",None,1)])

    def blocked_meeting(self, change):
        c = self.call
        invite = meet_fixtures.event("coordinator",c.clock)
        with self.f.db() as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES(?,'email','agentmail',?,?,'fixture',?)""",(invite.actor,invite.actor,invite.address,c.clock))
        cloud_voice.reserve(c.service,invite.actor,invite.ticket,room=invite.room,expiry=invite.end,invitation=invite)
        cloud_meet._name(c.service,invite)
        cloud_meet._bot(c.service,invite.ticket,"bot_synthetic")
        identity = cloud_voice.credential(c.service,invite.ticket,address=invite.address)
        provider = AsyncMock()
        def connect(key):
            if change=="leave":
                with self.f.db() as db:
                    org_attendance.leaving(db,invite.ticket,c.clock)
            elif change=="revoke":
                self.consent(False)
            return nullcontext(provider)
        def authorize():
            if change=="host":
                raise ValueError("Disconnected")
        async def start():
            async with gateway.meeting(identity,authorize=authorize) as stream:
                profile = cloud_voice.preflight(c.service,invite.ticket,address=invite.address,
                                                 admitted=True,expected=identity)
                await stream.send(dict(type="session.start",session=profile))
                result = await stream.recv()
                self.assertEqual((result.type,result.status),("error","refused"))
        with patch.object(client_live,"meeting_sdk",side_effect=connect) as opened:
            asyncio.run(start())
        opened.assert_called_once()
        provider.send.assert_not_awaited()
        self.assertEqual(self.runs(),[])

    def test_meet_leave_before_session_start(self):
        self.blocked_meeting("leave")

    def test_meet_revoked_before_session_start(self):
        self.blocked_meeting("revoke")

    def test_meet_connector_lease_lost_before_session_start(self):
        self.blocked_meeting("host")
