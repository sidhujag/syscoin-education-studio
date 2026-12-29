"""One socket, one enrolled agent, one signed Studio WebRTC request. No network."""
import asyncio
from contextlib import nullcontext, asynccontextmanager, ExitStack
from dataclasses import replace
import os
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival as wire, agent_call, agent_cloud, agent_hiring, agent_live_command, agent_live_sdk
from studio import client_live, client_stream, cloud_voice, org_arrivals, org_store, agent_camera
from tests.borrowed_fixture import setup_fixture
from tests.test_live_connection import audio_sdp
from tests.test_client_turn import DATA as TURN_RELAY
import json, time
from secrets import token_hex
from studio.agent_store import digest
from tests import test_agent_hiring as hire, test_agent_live as live, test_agent_operator_accounts as accounts


REFUSED = dict(type="error", status="refused")
OFFER = audio_sdp()
ANSWER = audio_sdp(answer=True)

def turn(ticket):
    expires=int(time.time())+120
    return dict(ticket=ticket,relay=TURN_RELAY,expires=expires,ice=dict(urls=TURN_RELAY["urls"],username=f"{expires}:studio:"+"a"*32,credential="a"*27+"="))


class Calls(TestCase):
    def setUp(self):
        self.worker = worker = setup_fixture(self,live.Live())
        self.f = worker.f
        self.deploy = self.enterContext(patch.object(agent_cloud, "deployment",
            side_effect=lambda:nullcontext(self.f.fleet)))
        self.provider()
        self.enterContext(patch.object(wire,"https",return_value=self.f.send))
        self.link = client_stream.snapshot(self.f.agent)
        self.name = hire.PARENT
        self.receiver = agent_call.receiver(None, live.ROUTE)
        self.change = lambda kind: None

    def provider(self):
        self.enterContext(patch.dict(os.environ, ANAM_TURN=json.dumps(TURN_RELAY)))
        self.sdk = sdk = Mock()
        sdk.create.return_value = SimpleNamespace(session=SimpleNamespace(id="session_7",model=client_live.MODEL))
        @asynccontextmanager
        async def connection(key):
            queue=asyncio.Queue()
            class Socket:
                async def recv(self):
                    return await queue.get()
                async def send(self,packet):
                    if packet["type"]=="session.start":
                        result=await asyncio.to_thread(sdk.create,session=packet["session"])
                        await queue.put(SimpleNamespace(type="session.started",session=result.session))
                    elif packet["type"]=="session.thinking.append":
                        await queue.put(SimpleNamespace(type="session.thinking.appended",client_event_id=packet["event_id"]))
                    elif packet["type"]=="session.close":
                        await queue.put(SimpleNamespace(type="session.closed",session=sdk.create.return_value.session,
                                            reason="remote_hangup",usage=SimpleNamespace(seconds=2)))
                def __aiter__(self): return self
                async def __anext__(self): return await self.recv()
            yield Socket()
        self.api = self.enterContext(patch.object(client_live,"meeting_sdk",side_effect=connection))
        self.enterContext(patch.object(client_live,"sdk",side_effect=AssertionError("No direct provider")))
        @asynccontextmanager
        async def peer(offer,*,transport,camera=False):
            self.assertFalse(camera)
            self.assertIsNotNone(transport)
            class Peer:
                async def send(self,packet): pass
                async def run(self,live,relay):
                    await live.send(dict(type="session.close"))
                    await relay.pump(lambda:asyncio.sleep(3600))
            yield Peer(),ANSWER
        self.enterContext(patch.object(agent_camera,"answer",peer))

    def ring(self, *, target=None, channel="Studio call", ticket=None):
        target = target or self.f.agent
        member = wire.receipt(target)["member"]
        with self.f.db() as db:
            signer = org_arrivals._signer(db)
            profile = cloud_voice.setup(db, org_store.member(db, member), self.worker.now,
                                        "ignored-provider", shared=channel=="Meet")
        packet = dict(type="session.start", session=profile) if channel=="Meet" else dict(
            type="private", session=profile, sdp=OFFER)
        frames = self.frames = []
        responses = []

        async def receive():
            return responses.pop()

        async def send(frame):
            frames.append(frame)
            kind = frame["type"]
            if kind == "ready":
                ticket_id=ticket or token_hex(18)
                if channel!="Meet": packet["turn"]=turn(ticket_id)
                self.record = self.worker.record(target, channel=channel, nonce=frame["nonce"],
                    content=digest(packet), ticket=ticket_id)
                responses.append(dict(type="open",packet=packet,
                    authorization=wire._signed(signer, client_live.LABEL, self.record)))
            elif kind in ("dispatch","background"):
                label = client_live.DISPATCH if kind=="dispatch" else client_live.BACKGROUND
                proof = dict(binding=digest(self.record), nonce=frame["nonce"])
                responses.append(dict(type=kind, authorization=wire._signed(signer, label, proof)))
            self.change(kind)

        asyncio.run(self.receiver(self.name, self.link, receive, send))
        for value in [*accounts.KEYS, *accounts.NAMES]:
            self.assertNotIn(value, repr(frames))
        return frames[-1]

    def runs(self, agent=None):
        with (agent or self.f.agent).store() as db:
            return list(map(tuple,db.execute("SELECT state,dispatches FROM agent_model_runs WHERE kind='live'")))

    def test_unconfigured_or_paired_only_worker_does_not_offer_socket_calls(self):
        self.assertIsNone(agent_call.receiver(None, ""))
        self.assertIsNone(agent_call.receiver(self.worker.cfg, ""))
        for host, route in ((self.worker.cfg, live.ROUTE), (None, "llama:local"), (None, "openai:")):
            with self.assertRaises(ValueError):
                agent_call.receiver(host, route)
        self.deploy.assert_not_called()

    def test_single_credential_without_operator_or_team(self):
        os.environ["AGENT_MODEL_POOLS"] = accounts.config(accounts=accounts.NAMES[:1])
        self.worker.grant()
        wire.call(self.f.agent, "status", {}, self.f.send)
        self.assertEqual(client_stream.snapshot(self.f.agent).serial, self.link.serial)
        # A routine signed mail exchange changes the serial, not the placement.
        wire.call(self.f.agent, "poll", {}, self.f.send)
        self.assertNotEqual(client_stream.snapshot(self.f.agent).serial, self.link.serial)
        with patch.object(agent_hiring, "config", side_effect=AssertionError("No team file")):
            self.assertEqual(self.ring(), dict(type="private", id="session_7", sdp=ANSWER,voice_transport="worker_relay"))
        self.assertEqual(self.api.call_args.args[0], accounts.KEYS[0])
        self.assertEqual(self.sdk.create.call_args.kwargs["session"]["audio"]["format"],dict(type="audio/pcm",rate=24000))
        self.assertEqual(self.runs(), [("completed",1)])
        self.assertEqual(self.ring(ticket=self.record["ticket"]), REFUSED)
        self.sdk.create.assert_called_once()

    def test_admitted_worker_call_uses_optional_private_cache_and_releases_it(self):
        stores=[]
        original=agent_live_sdk.run
        async def run(grant,*args):
            store=grant._agent.path
            stores.append(store)
            self.assertEqual(store._cache_limit,64*1024*1024)
            with store.transaction() as db:
                self.assertEqual(db.execute("SELECT ticket FROM agent_live_calls LIMIT 1").fetchone()[0],grant.ticket)
            self.assertIsNotNone(store._cache)
            return await original(grant,*args)
        with patch.dict(os.environ,AGENT_LIVE_SNAPSHOT_CACHE_MIB="64"),patch.object(agent_live_sdk,"run",run):
            self.assertEqual(self.ring()["type"],"private")
        self.assertEqual(len(stores),1)
        self.assertEqual(stores[0]._cache_limit,0)
        self.assertIsNone(stores[0]._cache)
        self.assertEqual(self.runs(),[("completed",1)])
        self.assertEqual(self.f.agent.path._cache_limit,0)

    def test_live_cache_cap_leaves_extra_calls_cold_and_releases_failed_scope(self):
        stores=[self.f.fleet.slot("capacity-%d"%i) for i in range(6)]
        with patch.dict(os.environ,AGENT_LIVE_SNAPSHOT_CACHE_MIB="1"):
            with ExitStack() as stack:
                for store in stores:
                    stack.enter_context(agent_live_command._warm_call(SimpleNamespace(_agent=SimpleNamespace(path=store))))
                self.assertEqual([s._cache_limit for s in stores],[1024*1024]*5+[0])
            self.assertEqual([s._cache_limit for s in stores],[0]*6)
            for _ in range(6):
                with self.assertRaises(RuntimeError),agent_live_command._warm_call(SimpleNamespace(_agent=SimpleNamespace(path=stores[0]))):
                    self.assertEqual(stores[0]._cache_limit,1024*1024)
                    raise RuntimeError("simulated cancellation")
        for value in ("","0","65","-1","1.0","999999","６４"):
            with patch.dict(os.environ,AGENT_LIVE_SNAPSHOT_CACHE_MIB=value):
                self.assertEqual(agent_live_command._cache_bytes(),0)

    def test_live_cache_reserves_aggregate_bytes_without_admission_block(self):
        stores=[self.f.fleet.slot("weighted-capacity-%d"%i) for i in range(6)]
        def warm(store,mib):
            with patch.dict(os.environ,AGENT_LIVE_SNAPSHOT_CACHE_MIB=str(mib)):
                return stack.enter_context(agent_live_command._warm_call(SimpleNamespace(_agent=SimpleNamespace(path=store))))
        with ExitStack() as stack:
            for store in stores:
                warm(store,16)
            self.assertEqual([s._cache_limit for s in stores],[16*1024*1024]*5+[0])
        self.assertEqual([s._cache_limit for s in stores],[0]*6)
        with ExitStack() as stack:
            warm(stores[0],64)
            warm(stores[1],64)  # still admitted with a cold store
            warm(stores[2],16)
            warm(stores[3],1)
            self.assertEqual([s._cache_limit for s in stores],[64*1024*1024,0,16*1024*1024,0,0,0])
        self.assertEqual([s._cache_limit for s in stores],[0]*6)
        with patch.dict(os.environ,AGENT_LIVE_SNAPSHOT_CACHE_MIB="64"):
            for _ in range(3):
                with self.assertRaises(asyncio.CancelledError),agent_live_command._warm_call(SimpleNamespace(_agent=SimpleNamespace(path=stores[0]))):
                    self.assertEqual(stores[0]._cache_limit,64*1024*1024)
                    raise asyncio.CancelledError()
        self.assertEqual((agent_live_command._cache_slots,agent_live_command._cache_reserved),(0,0))
        # Simultaneous admissions must reserve no more than the same bound.
        from threading import Barrier
        from concurrent.futures import ThreadPoolExecutor
        barrier=Barrier(2,timeout=5)
        def parallel(store):
            with agent_live_command._warm_call(SimpleNamespace(_agent=SimpleNamespace(path=store))):
                barrier.wait()
                return store._cache_limit
        with patch.dict(os.environ,AGENT_LIVE_SNAPSHOT_CACHE_MIB="64"),ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(parallel,stores[:2])),[0,64*1024*1024])
        self.assertEqual((agent_live_command._cache_slots,agent_live_command._cache_reserved),(0,0))

    def test_private_call_cannot_start_a_meet_on_same_approved_account(self):
        self.assertEqual(self.ring(channel="Meet"), REFUSED)
        self.api.assert_not_called()
        self.assertFalse(self.runs())

    def test_original_snapshot_rechecked_before_reserving(self):
        link = self.link
        for change in [dict(id=link.id+1),dict(workspace="a"*64),dict(member="other"),
                       dict(reference="b"*32),dict(origin="https://another.invalid:443"),
                       dict(public_key="f"*64),dict(identity="e"*32)]:
            self.link = replace(link, **change)
            with self.subTest(field=next(iter(change))):
                self.assertEqual(self.ring(), REFUSED)
        self.link = link
        self.f.agent.pause()
        self.f.agent.resume()
        self.assertEqual(self.ring(), REFUSED)
        self.api.assert_not_called()
        self.assertFalse(self.runs())
        self.link = client_stream.snapshot(self.f.agent)
        self.assertEqual(self.ring()["type"], "private")

    def test_pause_during_dispatch_handshake_consumes_no_call(self):
        def revoke(kind):
            if kind == "dispatch":
                self.f.agent.pause()
                self.f.agent.resume()
        self.change = revoke
        self.assertEqual(self.ring(), REFUSED)
        self.sdk.create.assert_not_called()
        self.assertFalse(self.runs())

    def test_missing_account_or_unapproved_model_is_declined_locally(self):
        self.receiver = agent_call.receiver(None, accounts.OTHER)
        self.assertEqual(self.ring(), REFUSED)
        self.receiver = agent_call.receiver(None, live.ROUTE)
        del os.environ[accounts.NAMES[0]]
        self.assertEqual(self.ring(), REFUSED)
        self.api.assert_not_called()
        self.assertFalse(self.runs())

    def test_lost_answer_remains_unknown_and_is_not_retried(self):
        self.sdk.create.side_effect = TimeoutError("offline")
        self.assertEqual(self.ring(), dict(type="error",status="unknown"))
        self.assertEqual(self.ring(), REFUSED)
        self.sdk.create.assert_called_once()
        self.assertEqual(self.runs(), [("unknown",1)])

    def test_native_private_start_rate_limit_records_exact_pool_cooldown(self):
        from studio import agent_model_pool
        commands=[]
        @asynccontextmanager
        async def connection(key):
            class Socket:
                async def send(self,packet):
                    commands.append(packet["type"])
                async def recv(self):
                    return SimpleNamespace(type="error",error=SimpleNamespace(code="rate_limit_exceeded"))
            yield Socket()
        self.api.side_effect=connection
        self.assertEqual(self.ring(),dict(type="error",status="unknown"))
        self.assertEqual(commands,["session.start"])
        self.assertEqual(self.runs(),[("unknown",1)])
        self.assertEqual(self.ring(),REFUSED)
        self.assertEqual(commands,["session.start"])
        with self.f.agent.store() as db:
            row=db.execute("SELECT actor,pool,until FROM agent_account_sends").fetchone()
            self.assertEqual(row["actor"],self.f.agent.actor)
            self.assertEqual(row["until"],self.worker.now+61)
            self.assertEqual(agent_model_pool.cooling(db,row["actor"],row["pool"],self.worker.now),row["until"])

    def hangup(self, obj, method, *, shutdown=False):
        entered, release = Event(), Event()
        original, receive = getattr(obj,method), self.receiver

        def delayed(*args, **kwargs):
            result = original(*args, **kwargs)
            entered.set()
            if not release.wait(5):
                raise TimeoutError()
            return result

        async def interrupt(*args):
            task = asyncio.create_task(receive(*args))
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait, 4))
                task.cancel()
                if shutdown:
                    await asyncio.sleep(0)
                    task.cancel()
                release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            finally:
                release.set()

        with patch.object(obj, method, delayed), patch.object(self, "receiver", interrupt):
            self.ring()

    def test_hangup_during_reservation_releases_only_unstarted_call(self):
        self.hangup(agent_live_command, "_authorize")
        self.api.assert_not_called()
        self.assertFalse(self.runs())
        self.assertEqual([r["state"] for r in self.worker.rows()], ["refused"])
        self.assertEqual(self.ring()["type"], "private")

    def test_stream_shutdown_during_hangup_keeps_the_same_recovery(self):
        self.hangup(agent_live_command, "_authorize", shutdown=True)
        self.api.assert_not_called()
        self.assertFalse(self.runs())
        self.assertEqual(self.ring()["type"], "private")

    def test_hangup_after_provider_start_never_releases_ambiguous_call(self):
        self.hangup(self.sdk, "create")
        self.assertEqual(self.frames[-1]["type"], "dispatch")
        self.assertEqual(self.runs(), [("unknown",1)])
        self.assertEqual(self.ring(), REFUSED)
        self.sdk.create.assert_called_once()

    def test_database_setup_failure_declines_before_start(self):
        self.deploy.side_effect = ValueError("No database")
        self.assertEqual(self.ring(), REFUSED)
        self.assertEqual(self.frames, [REFUSED])
        self.api.assert_not_called()

    def test_pair_only_child_stays_pair_only_when_host_enables_socket_later(self):
        child = self.f.invite(self.worker.cfg)
        self.f.place()
        self.f.sweep(self.worker.cfg)
        slot, = agent_hiring.summary(self.f.agent, self.worker.cfg)["slots"]
        self.name, self.link = slot["slot"], client_stream.snapshot(child)
        self.receiver = agent_call.receiver(replace(self.worker.cfg,voice_socket=True), "")
        self.assertEqual(self.ring(target=child), REFUSED)
        self.api.assert_not_called()
        self.assertTrue(self.worker.reserve("Meet", agent=child).current())

    def test_two_hosted_slots_cannot_answer_each_others_signed_calls(self):
        cfg = replace(self.worker.cfg, voice_socket=True)
        first = self.f.invite(cfg)
        second = self.f.invite(cfg, "second", hire.OTHER)
        self.f.place()
        self.f.sweep(cfg)
        one, two = agent_hiring.summary(self.f.agent, cfg)["slots"]
        self.name, self.link = one["slot"], client_stream.snapshot(first)
        self.receiver = agent_call.receiver(cfg, "")
        self.assertEqual(self.ring(target=second), REFUSED)
        self.assertEqual(self.ring(target=self.f.agent), REFUSED)
        self.name = two["slot"]
        self.assertEqual(self.ring(target=first), REFUSED)
        self.api.assert_not_called()
        stores=[]
        original=agent_live_sdk.run
        async def run(grant,*args):
            stores.append(grant._agent.path)
            self.assertEqual(grant._agent.path._cache_limit,1024*1024)
            self.assertEqual(grant._parent.path._cache_limit,0)
            self.assertNotEqual(grant._agent.path._slot,grant._parent.path._slot)
            return await original(grant,*args)
        with patch.dict(os.environ,AGENT_LIVE_SNAPSHOT_CACHE_MIB="1"),patch.object(agent_live_sdk,"run",run):
            self.name = one["slot"]
            self.assertEqual(self.ring(target=first)["type"], "private")
            self.assertEqual(self.runs(first), [("completed",1)])
            self.assertFalse(self.runs(second))
            self.name, self.link = two["slot"], client_stream.snapshot(second)
            self.sdk.create.return_value.session.id = "session_8"
            self.assertEqual(self.ring(target=second)["id"], "session_8")
            self.assertEqual(self.runs(second), [("completed",1)])
        self.assertEqual(len(stores),2)
        self.assertNotEqual(stores[0]._slot,stores[1]._slot)
        self.assertTrue(all(s._cache_limit==0 and s._cache is None for s in stores))
        self.assertEqual(self.sdk.create.call_count, 2)
        self.assertFalse(self.runs())


class WorkerSocket(TestCase):
    def setUp(self):
        from tests import test_agent_cross_provider as workers
        from studio import cloud_ring
        self.peer = p = workers.CrossProvider()
        self.interrupt_before_terminal = False
        self.addCleanup(p.doCleanups)
        p.setUp()
        self.enterContext(patch.dict(os.environ, STUDIO_LIVE_OPERATOR=""))
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda:nullcontext(p.f.fleet)))
        self.enterContext(patch.object(cloud_ring, "request", self.channel))
        consent = wire.voice(p.f.agent, p.f.send, enabled=True, worker=True)
        self.assertTrue(consent["enabled"] and consent["worker"])
        self.assertFalse(consent["meet"])
        self.link = client_stream.snapshot(p.f.agent)
        self.receiver = agent_call.receiver(None, live.ROUTE)

    async def channel(self, identity, profile, sdp, *, worker_turn):
        # Replace only the cross-process broker. The gateway and worker still
        # use their ordinary frame limits, signatures and challenge exchanges.
        from studio import client_ring as ring, cloud_operator_live as gateway
        self.assertEqual(identity.route, gateway.WORKER)
        self.assertIsNotNone(worker_turn)  # Audio is now actor-owned and relay-only.
        p = self.peer

        async def forward(frame):
            if "frame" in frame:
                p.call.wire.append(frame["frame"])
                p.call.change(frame["frame"])
            worker.message(ring.decode(ring.encode(frame)))

        async def back(frame):
            if "frame" in frame:
                p.call.wire.append(frame["frame"])
            server.message(ring.decode(ring.encode(frame), limit=client_stream.REQUEST_FRAME))

        async def respond(receive, send):
            await self.receiver(hire.PARENT, self.link, receive, send)

        boundary = asyncio.Event()
        recv = p.recv

        async def interrupt_delivery(relay):
            # The worker publishes this notice only after settling the genuine
            # provider receipt. Disconnect the recipient before confirmation.
            send = relay.send
            async def deliver(event):
                if event["type"] == "session.closed":
                    self.assertEqual((event["reason"], event["usage"]["seconds"]), ("remote_hangup", 2))
                    boundary.set()
                    raise ConnectionError("Synthetic peer disconnected")
                return await send(event)
            relay.send = deliver

        async def interrupt_receive(**kw):
            data = await recv(**kw)
            event = json.loads(data)
            if event["type"] == "session.closed":
                self.assertEqual((event["session"]["id"],event["reason"],event["usage"]["seconds"]),
                                 ("session_7","remote_hangup",2))
                # The actual provider response is lost before SDK delivery.
                boundary.set()
                await asyncio.Future()
            return data

        interrupt = (patch.object(p, "recv", interrupt_receive) if self.interrupt_before_terminal else
                     patch.object(p.call, "on_peer_run", interrupt_delivery))
        with interrupt:
            async with ring.Router(forward) as server, ring.Router(back, respond) as worker:
                answer = await gateway._private(identity, profile, sdp, channel=server.open(),worker_turn=worker_turn)
                await asyncio.wait_for(boundary.wait(), 8)
                return answer

    def browser_end(self):
        from tests import test_agent_cross_provider as workers
        p = self.peer
        p.call.clock += 2
        result=workers.cloud_voice.process(p.call.service,workers.live.TICKET,
            dict(lines=[workers.calls.line(workers.SPOKEN),dict(workers.calls.line(workers.SPOKEN_REPLY,500),role="assistant")],seconds=2))
        self.assertEqual(result["saved"],0)
        with p.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
        workers.cloud_voice.end(p.call.service,workers.live.TICKET)
        p.call.clock += 30
        with patch.object(workers.hire,"NOW",p.call.clock):
            return workers.agent_live.reconcile(p.f.agent,p.f.send)

    def test_signed_chat_to_worker_call_and_back_without_paired_host(self):
        from tests import test_agent_cross_provider as workers
        p = self.peer
        p.teach()
        p.call.start()
        self.assertEqual(p.call.status(), ("live", "session_7"))
        profile, = p.posts
        self.assertEqual(profile["model"],"gpt-live-1.2")
        # A private actor-owned call never imports the old Studio conversation
        # into its provider opening or asks Studio to replay the old lesson.
        for private in (workers.QUESTION,workers.ANSWER,workers.PROFILE,workers.SPOKEN,workers.SPOKEN_REPLY):
            self.assertNotIn(private,str(profile))
        self.assertFalse(any(f["type"]=="recall" for f in p.call.wire))
        self.assertEqual(p.live_keys,[p.live_keys[0]])
        self.assertIn(p.live_keys[0],["Bearer "+key for key in workers.pool.VALUES])
        self.assertEqual(len(p.urls),1)
        # The actor may provide its own selected local instructions directly
        # to its own provider; no raw private context crosses Studio.
        context="".join(c["content"] for c in p.commands if c["type"]=="session.thinking.append")
        self.assertIn(workers.PROFILE,context)
        self.assertIn(p.call.secret,context)
        self.assertNotIn(workers.recall.LESSON,context)
        p.separate()
        self.browser_end()
        with p.f.agent.store() as db:
            # Native provider terminal independently settles usage, but this
            # broker teardown leaves the separate observation unqualified.
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls").fetchone()),(2,1))
            self.assertEqual(db.execute("SELECT state FROM agent_direct_observers").fetchone()[0],"unknown")
        p.ask("What did we agree to for the compiler?")
        packet=p.reply("Check the Juniper build.")
        # A confirmed usage receipt cannot expose unqualified/browser-supplied
        # captions. Explicit shared DM and private local reflections remain.
        for private in (workers.SPOKEN,workers.SPOKEN_REPLY):
            self.assertNotIn(private,str(packet))
        self.assertIn(workers.PROFILE,str(packet))
        self.assertIn(workers.recall.LESSON,str(packet))
        self.assertIn(p.call.secret,str(packet))
        with p.f.agent.store() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT route,payer,state FROM agent_model_runs ORDER BY rowid")],
                [(workers.CLAUDE,"claude","completed"),(workers.pool.MODEL,"self","completed"),(workers.CLAUDE,"claude","completed")])
        p.separate()

    def test_worker_socket_lost_terminal_never_prices_browser_usage(self):
        from tests import test_agent_cross_provider as workers
        p = self.peer
        self.interrupt_before_terminal = True
        observed = []
        terminal = agent_live_sdk._Relay.terminal

        async def observe(relay,event):
            observed.append(event.type)
            return await terminal(relay,event)

        with patch.object(agent_live_sdk._Relay,"terminal",observe):
            p.call.start()
        self.assertEqual(observed,[])
        self.assertEqual(p.call.status(),("live","session_7"))
        session = workers.agent_live._opaque("session_7")
        with p.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,session,seconds,final,polls FROM agent_live_calls").fetchone()),
                             ("open",session,None,0,0))
            self.assertEqual(db.execute("SELECT state FROM agent_direct_observers").fetchone()[0],"unknown")
        self.assertEqual(self.browser_end(),1)
        with p.f.agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,session,seconds,final,polls FROM agent_live_calls").fetchone()),
                             ("ended",session,None,0,1))
            self.assertEqual(db.execute("SELECT state FROM agent_direct_observers").fetchone()[0],"unknown")
        with p.f.db() as db:
            self.assertEqual(tuple(db.execute("SELECT status,live_seconds,usage_final FROM org_calls WHERE ticket=%s",
                                              (workers.live.TICKET,)).fetchone()),("ended",2,None))
        p.separate()

    def test_revocation_after_open_envelope_stops_creation(self):
        p = self.peer
        def withdraw(frame):
            if frame["type"] == "open":
                wire.voice(p.f.agent, p.f.send, enabled=False)
        p.call.change = withdraw
        with self.assertRaises(RuntimeError):
            p.call.start()
        self.assertTrue(any(f["type"] == "dispatch" for f in p.call.wire))
        self.assertFalse(p.posts)
        self.assertEqual(p.call.status()[1], "")
