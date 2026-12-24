"""Run Studio and the separate worker over a framed pipe with a fake provider."""
import asyncio
from contextlib import asynccontextmanager, nullcontext
import json
import os
from types import SimpleNamespace as Item
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

from studio import client_live
from studio import agent_arrival as wire, agent_inference, agent_live, agent_live_command as command
from studio import agent_live_sdk, client_stream, cloud_operator_live as gateway, cloud_ring, cloud_voice, org_store
from tests import test_agent_hiring as hire, test_agent_model_pool as pool


TICKET = "webrtc_over_operator_channel"


class Frames(TestCase):
    def test_operator_pipe_stays_up_for_the_authorized_session(self):
        async def check():
            loop = asyncio.get_running_loop()
            read_clock = loop.time
            pipe = Mock()

            async def connected(*args):
                # Advance only the scheduler clock while the call is still active.
                with patch.object(loop, "time", lambda: read_clock() + client_live.LENGTH / 2):
                    await asyncio.sleep(.01)

            with (
                patch.object(loop, "connect_read_pipe", return_value=(pipe, None)),
                patch.object(command.agent_hiring, "config"),
                patch.object(command.agent_cloud, "deployment", return_value=nullcontext()),
                patch.object(command, "session", connected),
            ):
                await command._command()
            pipe.close.assert_called_once_with()

        asyncio.run(check())

    def test_operator_and_studio_share_the_exact_utf8_byte_limit(self):
        body = dict(type="recall", topic="révision")
        body["topic"] += "x" * (gateway.MAX_FRAME - len(command._encode(body)))
        for pack, unpack in ((gateway._encode, command._decode), (command._encode, gateway._decode)):
            packet = pack(body)
            self.assertEqual(len(packet), command.MAX_FRAME)
            self.assertEqual(unpack(packet), body)
            with self.assertRaises(ValueError):
                pack(dict(body, topic=body["topic"] + "x"))
            for malformed in (packet[:-1], b" " + packet, b'{"type":2}\n'):
                with self.assertRaises(RuntimeError):
                    unpack(malformed)


class Connection(TestCase):
    def setUp(self):
        self.f = f = hire.Hiring()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.clock = hire.NOW
        self.enterContext(patch("time.time",side_effect=lambda:self.clock))
        self.settings = self.settings_for(f.agent)
        self.enterContext(patch.dict(os.environ,STUDIO_SHARED_VOICE="1",
                                     STUDIO_LIVE_OPERATOR=json.dumps(self.settings)))
        grant = dict(hire.PAID,provider_managed=True)
        del grant["budget_micros"]
        self.cfg = f.load(voice=True,voice_socket=True,live_route=pool.MODEL,grants=[grant],memory=True)
        self.secret = "A private editing preference for weekend reviews."
        note = f.agent.remember(self.secret)
        f.agent.memory(enabled=True,core=[note])
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,private=True,**self.cfg.grants[0])
        self.service = Item(swarm=Item(db_path=f.path,org_deployment="test-build",
                                      model_provider=None,org_index=Item(query=lambda text:None)),
                            config=Item(deployment="test-build",model=""),
                            vault=Item(metadata=lambda:dict(configured=False,revision=0),
                                       for_sector=Mock(side_effect=AssertionError("No workspace key"))))
        self.assertTrue(wire.voice(f.agent,f.send,enabled=True,worker=True,meet=True)["enabled"])
        self.addCleanup(self.service.vault.for_sector.assert_not_called)
        self.ctx = self.enterContext(patch.object(agent_live_sdk,"_append_context",new_callable=AsyncMock))
        @asynccontextmanager
        async def sideband(grant,session):
            class Socket:
                async def send(self, packet):
                    self.hint=packet.get("event_id")
                async def recv(self):
                    return Item(type="session.thinking.appended", client_event_id=self.hint)
                async def __aiter__(self):
                    yield Item(type="session.closed",session=Item(id=session),reason="remote_hangup",usage=Item(seconds=12))
            yield Socket()
        self.enterContext(patch.object(agent_live_sdk,"_sideband",sideband))
        self.sdk = Mock()
        self.sdk.create.return_value=Item(transport=Item(type="webrtc",sdp="v=0\r\nm=audio 8"),
                                          session=Item(model=cloud_voice.MODEL,id="session_7"))
        self.api = self.enterContext(patch.object(client_live,"sdk",return_value=nullcontext(self.sdk)))
        self.wire = []
        self.change = self.on_answer = lambda d: None
        self.enterContext(patch.object(gateway,"_channel",self.channel))
        async def request(identity,profile,sdp,**kw):
            return await gateway._private(identity,profile,sdp,channel=self.channel(identity),**kw)
        self.enterContext(patch.object(cloud_ring,"request",request))

    def settings_for(self,agent):
        import asyncssh
        pin,key = [asyncssh.generate_private_key("ssh-ed25519") for _ in range(2)]
        return dict(host="8.8.8.8",username="member",host_key=pin.export_public_key().decode(),
                    private=key.export_private_key().decode(),operator=wire.public_key(agent,create=False))

    @asynccontextmanager
    async def channel(self,identity):
        incoming = asyncio.Queue()
        outgoing = asyncio.Queue()
        async def send(data):
            data = command._decode(gateway._encode(data))
            self.change(data)
            self.wire.append(data)
            await incoming.put(data)
        async def from_operator(data):
            self.wire.append(data)
            await outgoing.put(gateway._decode(command._encode(data)))
            if data["type"]=="private":
                self.on_answer(data)
        slot, actor=self.cfg.parent,self.f.agent
        if identity.actor!="coordinator":
            from studio.agent import Agent
            from studio import agent_hiring
            child, = agent_hiring.summary(self.f.agent,self.cfg)["slots"]
            slot=child["slot"]
            actor=Agent(self.f.fleet.slot(slot))
        binding=(slot,client_stream.snapshot(actor)) if identity.channel=="Studio call" else None
        runner = asyncio.create_task(command.session(self.f.fleet,self.cfg,incoming.get,from_operator,binding=binding))
        async def recv():
            data = await asyncio.wait_for(outgoing.get(),4)
            if data["type"]=="ready":
                self.change(data)
            return data
        try:
            yield recv,send
        finally:
            if identity.channel=="Studio call":
                # Synthetic provider closes its exact local observer before teardown.
                try:
                    await asyncio.wait_for(asyncio.shield(runner),2)
                except TimeoutError:
                    pass
            if not runner.done():
                runner.cancel()
            await asyncio.gather(runner,return_exceptions=True)

    def start(self):
        return cloud_voice.start(self.service,dict(action="start",ticket=TICKET,member="coordinator",
                                                  sdp="v=0\r\nm=audio 9",confirm=True))

    def status(self):
        with self.f.db() as db:
            return tuple(db.execute("SELECT status,remote FROM org_calls WHERE ticket=?",(TICKET,)).fetchone())

    def test_encrypted_slot_creates_live_without_sending_studio_any_model_key(self):
        self.assertEqual(self.start()["sdp"],"v=0\r\nm=audio 8")
        self.assertEqual(self.status(),("live","session_7"))
        self.assertEqual(self.sdk.create.call_count,1)
        self.assertIn(self.api.call_args.args[0],pool.VALUES)
        session=self.sdk.create.call_args.kwargs["session"]
        self.assertEqual(session["delegation"]["responses"]["model"],pool.MODEL.partition(":")[2])
        self.assertIn(self.secret,self.ctx.await_args.args[0].instructions)
        for value in (*pool.VALUES,self.secret):
            self.assertNotIn(value,repr(self.wire))
            self.assertNotIn(value,repr(session))
        cloud_voice.process(self.service,TICKET,dict(seconds=12))
        cloud_voice.end(self.service,TICKET)
        result=wire.call(self.f.agent,"voice",dict(ticket=TICKET),self.f.send)["result"]
        self.assertEqual(result,dict(state="ended",seconds=12,final=True))
        agent_live.reconcile(self.f.agent,self.f.send)
        with self.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls").fetchone()),(12,1))
        with self.assertRaises(org_store.Conflict):
            self.start()
        self.assertEqual(self.sdk.create.call_count,1)

    def test_large_screen_offer_crosses_current_worker_frame(self):
        from tests.test_live_video import AUDIO, DATA, VIDEO
        sdp=AUDIO+VIDEO+DATA+("a=x-fixture:"+"x"*160+"\r\n")*500
        self.assertGreater(len(sdp.encode()),65536)
        self.sdk.create.return_value.transport.sdp=sdp.replace("sendonly","recvonly")
        result=cloud_voice.start(self.service,dict(action="start",ticket=TICKET,member="coordinator",
                                                  sdp=sdp,confirm=True,screen=True))
        self.assertEqual(result["sdp"],sdp.replace("sendonly","recvonly"))
        self.assertEqual(self.sdk.create.call_count,1)

    def test_hang_up_during_handshake_prevents_session(self):
        def edit(data):
            if data["type"]=="ready":
                cloud_voice.end(self.service,TICKET,failed=True)
        self.change = edit
        with self.assertRaises(RuntimeError):
            self.start()
        self.assertEqual(self.status(),("interrupted",""))
        self.api.assert_not_called()

    def test_role_withdrawn_before_first_audio(self):
        def edit(data):
            if data["type"]=="ready":
                wire.voice(self.f.agent,self.f.send,enabled=False)
        self.change = edit
        with self.assertRaises(RuntimeError):
            self.start()
        self.api.assert_not_called()

    def test_mismatched_offer_cannot_be_used(self):
        def edit(data):
            if data["type"]=="open":
                data["packet"]["sdp"] += "0"
        self.change=edit
        with self.assertRaises(RuntimeError):
            self.start()
        self.api.assert_not_called()
        self.assertEqual(self.status(),("interrupted",""))

    def test_reopening_requires_new_live_authorization(self):
        self.start()
        old=next(item for item in self.wire if item["type"]=="open")
        with self.assertRaises(ValueError):
            command._authorize(self.f.fleet,self.cfg,old,old["authorization"]["nonce"])
        with self.assertRaises(ValueError):
            command._authorize(self.f.fleet,self.cfg,old,"0"*64)
        self.assertEqual(self.sdk.create.call_count,1)

    def test_changing_the_host_requires_fresh_consent(self):
        settings = self.settings_for(self.f.agent)
        with patch.dict(os.environ,STUDIO_LIVE_OPERATOR=json.dumps(settings)):
            self.assertFalse(wire.voice(self.f.agent,self.f.send)["enabled"])
            with self.assertRaises(ValueError):
                self.start()
        self.api.assert_not_called()

    def test_unacknowledged_creation_preserves_unknown_cost(self):
        self.sdk.create.side_effect=TimeoutError
        with self.assertRaises(RuntimeError):
            self.start()
        self.assertEqual(self.status(),("interrupted","pending"))
        with self.assertRaises(org_store.Conflict):
            self.start()
        self.assertEqual(self.sdk.create.call_count,1)

    def test_declining_implicit_route(self):
        with patch.dict(os.environ,STUDIO_LIVE_OPERATOR='{}'):
            self.assertEqual(gateway.route(),"unavailable")
            with self.assertRaises(ValueError):
                self.start()
        self.api.assert_not_called()
