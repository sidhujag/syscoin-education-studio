"""Run Studio and the separate worker over a framed pipe with a fake provider."""
import asyncio
from contextlib import asynccontextmanager, nullcontext
from functools import partial
import json
import os
from types import SimpleNamespace as Item
from unittest import TestCase
from unittest.mock import AsyncMock, Mock, patch

from studio import client_live,client_turn,cloud_ice,agent_camera
from studio import agent_arrival as wire, agent_inference, agent_live, agent_live_command as command
from studio import agent_live_sdk, client_stream, cloud_operator_live as gateway, cloud_ring, cloud_voice, org_store
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_hiring as hire, test_agent_model_pool as pool
from tests.test_client_turn import RAW as TURN_SDP, DATA as TURN_RELAY


TICKET = "webrtc_over_operator_channel"

def audio_sdp(*,screen=False,answer=False):
    start=TURN_SDP.index("m=video ")
    end=TURN_SDP.index("m=application ")
    raw=(TURN_SDP if screen else (TURN_SDP[:start]+TURN_SDP[end:]).replace("BUNDLE 0 1 2","BUNDLE 0 2"))
    if screen:
        raw=raw.replace("a=recvonly","a=recvonly" if answer else "a=sendonly")
    if answer:
        raw=raw.replace("50000","50001")
    return client_turn.sanitize(raw,client_turn.Relay.read(TURN_RELAY))[0]


def prepared(service,ticket,member,now,*,sdp=None,screen=False):
    auth=dict(session_end=now+3600,session_scope="b"*64)
    result=cloud_ice.prepare(service,dict(action="prepare",ticket=ticket,member=member),**auth)
    data=dict(action="start",ticket=ticket,member=member,confirm=True,relay=result["proof"],
              sdp=sdp or audio_sdp(screen=screen))
    if screen:
        data["screen"]=True
    return data,auth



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

    def test_paired_meet_cancel_during_admission_releases_only_unstarted_call(self):
        from threading import Event
        from studio import org_arrivals
        from studio.agent_store import digest
        from tests.test_agent_live import Live
        f=setup_fixture(self,Live())
        entered,release=Event(),Event()
        authorize=command._authorize
        def delayed(*args,**kwargs):
            grant=authorize(*args,**kwargs)
            entered.set()
            if not release.wait(5):
                raise TimeoutError()
            return grant

        async def scenario():
            packet={}
            async def send(data):
                if data["type"]=="ready":
                    body={"type":"session.start","session":{"model":client_live.MODEL}}
                    record=f.record(channel="Meet",nonce=data["nonce"],content=digest(body))
                    with f.f.db() as db:
                        proof=wire._signed(org_arrivals._signer(db),command.LABEL,record)
                    packet.update(type="open",authorization=proof,packet=body)
            async def receive():
                return packet
            with patch.object(command,"_authorize",side_effect=delayed), \
                    patch.object(agent_live_sdk,"run",new_callable=AsyncMock) as provider:
                task=asyncio.create_task(command.session(f.f.fleet,f.cfg,receive,send))
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait,3))
                    task.cancel()
                    await asyncio.sleep(0)
                    task.cancel()  # The transport shutdown can cancel again.
                    release.set()
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                finally:
                    release.set()
                provider.assert_not_awaited()
            self.assertEqual([(r["channel"],r["state"]) for r in f.rows()],[("Meet","refused")])
            self.assertFalse(f.rows("agent_model_runs"))
            packet.clear()
            with patch.object(agent_live_sdk,"run",new_callable=AsyncMock) as next_call:
                await command.session(f.f.fleet,f.cfg,receive,send)
                next_call.assert_awaited_once()
                grant=next_call.await_args.args[0]
                self.assertTrue(grant.current())
                grant.unstarted()
            self.assertFalse(f.rows("agent_model_runs"))
        asyncio.run(scenario())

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


async def finish_opening_context(relay):
    # Keep the synthetic peer open until the optional startup append
    # finishes. Admission need not wait for the final fragment in a call.
    async with asyncio.timeout(1.8):
        await asyncio.shield(relay._opening_context)


class Connection(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self,hire.Hiring())
        self.clock = hire.NOW
        self.enterContext(patch("time.time",side_effect=lambda:self.clock))
        self.settings = self.settings_for(f.agent)
        self.enterContext(patch.dict(os.environ,STUDIO_SHARED_VOICE="1",
                                     STUDIO_LIVE_OPERATOR=json.dumps(self.settings),
                                     STUDIO_TURN=json.dumps(dict(TURN_RELAY,secret="a"*64)),ANAM_TURN=json.dumps(TURN_RELAY)))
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
        # The former direct HTTP create and hidden attach are no longer a
        # production path. Keep the mock name only for dependent historical
        # fixtures: it records the primary worker WebSocket session.start.
        self.sdk = Mock()
        self.sdk.create.return_value=Item(session=Item(model=cloud_voice.MODEL,id="session_7"))
        self.provider_events=[]
        self.provider_commands=[]
        self.native_events=[]
        self.on_peer_run=None
        self.on_provider_send=self.on_provider_ack=lambda event:None
        @asynccontextmanager
        async def connection(key):
            queue=asyncio.Queue()
            self.provider_queue=queue
            class Socket:
                async def send(sock,packet):
                    self.provider_commands.append(packet)
                    self.on_provider_send(packet)
                    if packet["type"]=="session.start":
                        result=await asyncio.to_thread(self.sdk.create,session=packet["session"])
                        await queue.put(Item(type="session.started",session=result.session))
                    elif packet["type"]=="session.thinking.append":
                        await queue.put(Item(type="session.thinking.appended",client_event_id=packet["event_id"]))
                    elif packet["type"]=="session.close":
                        await queue.put(Item(type="session.closed",session=Item(id="session_7"),reason="remote_hangup",usage=Item(seconds=12)))
                async def recv(sock):
                    event=await queue.get()
                    self.on_provider_ack(event)
                    return event
                def __aiter__(sock): return sock
                async def __anext__(sock): return await sock.recv()
            yield Socket()
        self.connection=connection
        self.api=self.enterContext(patch.object(client_live,"meeting_sdk",side_effect=connection))
        self.enterContext(patch.object(client_live,"sdk",side_effect=AssertionError("No direct provider startup")))

        @asynccontextmanager
        async def peer(offer,*,transport,camera=False):
            self.assertIsNotNone(transport)
            self.assertFalse(camera)
            class Peer:
                async def send(peer,data): self.provider_events.append(data)
                async def output_pcm(peer,pcm,*,start_ms=None): pass
                async def run(peer,live,relay):
                    # No actual RTC media in the signed pipe fixture. The
                    # actual loopback PCM tests independently exercise it.
                    if self.on_peer_run is not None:
                        await self.on_peer_run(relay)
                    for event in self.native_events:
                        self.provider_queue.put_nowait(event)
                    await live.send(dict(type="session.close"))
                    await relay.pump(lambda: asyncio.sleep(3600))
            yield Peer(),audio_sdp(screen="m=video " in offer,answer=True)
        self.enterContext(patch.object(agent_camera,"answer",peer))
        # Worker-local natural memory now reuses the ordinary signed Studio
        # event/observer exchange even without autonomous continuation.
        # Preserve actual signed receipt checks; do not dial a network fixture.
        from studio import org_arrivals,org_arrival_mail
        def signed_exchange(packet):
            f.sent.append(packet)
            with f.db() as db:
                return org_arrivals.exchange(db,self.clock,packet,
                    handler=partial(org_arrival_mail.handle,service=self.service),deployment="test-build")
        signed_exchange.studio_origin=f.send.studio_origin
        real_https=wire.https
        def local_https(origin):
            transport=real_https(origin)
            return signed_exchange if transport.studio_origin==signed_exchange.studio_origin else transport
        self.enterContext(patch.object(wire,"https",side_effect=local_https))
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
        return self.start_ticket(TICKET)

    def start_ticket(self,ticket,member="coordinator",*,sdp=None,screen=False):
        data,auth=prepared(self.service,ticket,member,self.clock,sdp=sdp,screen=screen)
        return cloud_voice.start(self.service,data,**auth)

    def status(self):
        with self.f.db() as db:
            return tuple(db.execute("SELECT status,remote FROM org_calls WHERE ticket=%s",(TICKET,)).fetchone())

    def test_encrypted_slot_creates_live_without_sending_studio_any_model_key(self):
        self.assertEqual(self.start()["sdp"],audio_sdp(answer=True))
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

    def test_large_screen_offer_rejected_before_worker_provider_start(self):
        sdp=audio_sdp(screen=True)+("a=x-fixture:"+"x"*160+"\r\n")*500
        self.assertGreater(len(sdp.encode()),65536)
        with self.assertRaises(ValueError):
            self.start_ticket(TICKET,sdp=sdp,screen=True)
        self.sdk.create.assert_not_called()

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
