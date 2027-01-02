"""Real sealed slots and signed Studio exchanges over an in-memory WebSocket."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from queue import Queue
from threading import Event
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
import weakref

from studio import agent_arrival as wire, agent_cloud, agent_hiring, agent_stream as stream
from studio import agent_online, agent_worker, agent_inference, agent_models, organization, org_chat
from studio import client_stream as protocol, cloud_worker_stream as server, org_formation
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_hiring as hiring


class Peer:
    """Only the network is replaced. Authenticate and route the same signed payloads."""
    def __init__(self, service, origin):
        self.service = service
        self.challenge = server._challenge(service, origin)
        self.loop = asyncio.get_running_loop()
        self.frames, self.requests = asyncio.Queue(), Queue()
        self.frames.put_nowait(protocol.encode(self.challenge))
        self.closed, self.pong = Event(), Event()
        self.mode = "normal"
        self.proof = None

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.close()

    async def close(self):
        self.frames.put_nowait(None)
        self.closed.set()

    def push(self, data):
        self.loop.call_soon_threadsafe(self.frames.put_nowait,
                                       None if data is None else protocol.encode(data))

    async def recv(self):
        packet = await self.frames.get()
        if packet is None:
            raise OSError("Lost link")
        return packet

    def response(self, frame):
        status, data = server._exchange(self.service, self.proof, frame["message"])
        return dict(type="reply", id=frame["id"], status=status, data=data)

    async def send(self, raw):
        frame = protocol.decode(raw, limit=protocol.REQUEST_FRAME)
        if self.proof is None:
            self.proof = server._authenticate(self.service, self.challenge, frame)
            self.push({"type": "ready"})
        elif frame == {"type": "pong"}:
            self.pong.set()
        else:
            self.requests.put(frame)
            if self.mode == "hold":
                return
            if self.mode == "refuse":
                self.push(dict(type="reply", id=frame["id"], status=409, data={"error": "Busy"}))
                return
            result = self.response(frame)
            if self.mode == "lose_reply" or (self.mode == "lose_delivery" and
                                              frame["message"]["action"] == "deliver"):
                await self.close()
            else:
                self.push(result)


class Connections(TestCase):
    def setUp(self):
        self.f = setup_fixture(self,hiring.Hiring())
        self.origin = self.f.send.studio_origin
        self.service = SimpleNamespace(swarm=SimpleNamespace(db_path=self.f.path),
                                       config=SimpleNamespace(deployment="test-build", encryption=None))
        self.events, self.peers = Queue(), []
        self.http = self.enterContext(patch("http.client.HTTPSConnection",
                                            side_effect=AssertionError("Unexpected HTTP fallback")))
        self.send = wire.https(hiring.ORIGIN)
        self.enterContext(patch.object(stream, "_RETRY", .02))
        self.enterContext(patch.object(stream, "_connect", self.dial))
        self.manager = self.enterContext(stream.Connections(lambda *event: self.events.put(event)))
        self.agent = self.f.agent

    def dial(self, origin):
        peer = Peer(self.service, origin)
        self.peers.append(peer)
        return peer

    def ready(self, slot=hiring.PARENT):
        self.assertEqual(self.events.get(timeout=3), (slot, "all"))
        return self.peers[-1]

    def start(self):
        self.manager.sync(self.f.fleet, [hiring.PARENT])
        return self.ready()

    def status(self):
        return wire.call(self.agent, "status", {}, self.send)

    def observe(self):
        return wire._request(self.agent, "status", {}, "", self.origin, observe=True)

    def test_sealed_signer_survives_a_sweep_without_retaining_fleet_or_changing_serial(self):
        serial = self.observe()["serial"]
        fleet = agent_cloud.Fleet(self.f.personal, self.f.key)
        original = weakref.ref(fleet)
        self.manager.sync(fleet, [hiring.PARENT, hiring.PARENT])
        del fleet
        peer = self.ready()
        self.assertIsNone(original())
        self.assertEqual(self.observe()["serial"], serial)
        self.assertEqual(peer.proof["origin"], self.origin)
        self.assertEqual(peer.proof["identity"], self.agent.identity)
        self.assertEqual(self.status()["state"], "placed")
        self.manager.sync(self.f.fleet, [hiring.PARENT])
        self.assertEqual(wire.call(self.agent, "poll", {}, self.send)["state"], "placed")
        self.assertEqual([peer.requests.get_nowait()["id"] for _ in range(2)], [1, 2])
        for area in ("chat", "work", "all"):
            peer.push(dict(type="changed", area=area))
            self.assertEqual(self.events.get(timeout=3), (hiring.PARENT, area))
        peer.push(dict(type="ping"))
        self.assertTrue(peer.pong.wait(3))
        self.assertEqual(len(self.peers), 1)
        self.assertTrue(self.events.empty())
        self.http.assert_not_called()

    def test_unrelated_origins_signers_and_enrollment_have_no_stream_route(self):
        peer, message = self.start(), self.observe()
        self.assertIsNone(stream.request("https://else.example.invalid:443", message))
        other = wire.https("https://else.example.invalid")
        other.studio_origin = self.origin
        with self.assertRaises(AssertionError):
            other(message)  # Caller metadata cannot redirect a pinned transport.
        self.http.assert_called_once_with("else.example.invalid", 443, timeout=20)
        self.http.reset_mock()
        for key in ("reference", "identity", "workspace", "public_key", "invitation"):
            self.assertIsNone(stream.request(self.origin, dict(message, **{key: "other"})))
        for action in ("join", "email_challenge", "welcome", "other"):
            self.assertIsNone(stream.request(self.origin, dict(message, action=action)))
        self.assertTrue(peer.requests.empty())
        self.manager.sync(self.f.fleet, [])
        self.assertIsNone(stream.request(self.origin, message))
        with self.assertRaises(AssertionError):
            self.status()
        self.http.assert_called_once()

    def test_out_of_order_confirmations_are_checked_against_the_original_request(self):
        peer = self.start()
        peer.mode = "hold"
        with ThreadPoolExecutor(2) as executor:
            first = executor.submit(wire._exchange, self.observe(), self.send)
            a = peer.requests.get(timeout=3)
            second = executor.submit(wire._exchange, self.observe(), self.send)
            b = peer.requests.get(timeout=3)
            self.assertEqual((a["id"], b["id"]), (1, 2))
            peer.push(peer.response(b))
            self.assertEqual(second.result(3)["state"], "placed")
            self.assertFalse(first.done())
            peer.push(peer.response(a))
            self.assertEqual(first.result(3)["state"], "placed")
            third = executor.submit(wire._exchange, self.observe(), self.send)
            c = peer.requests.get(timeout=3)
            peer.push(dict(peer.response(b), id=c["id"]))
            with self.assertRaises(ValueError):
                third.result(3)
        self.http.assert_not_called()

    def test_after_studio_accepts_and_disconnects_no_retry_on_either_transport(self):
        peer = self.start()
        peer.mode = "lose_reply"
        with self.assertRaises(OSError):
            wire.call(self.agent, "poll", {}, self.send)
        sent = peer.requests.get_nowait()["message"]
        with self.f.db() as db:
            saved = db.execute("SELECT serial FROM org_arrivals WHERE reference=%s",
                               (sent["reference"],)).fetchone()[0]
        self.assertEqual(saved, sent["serial"])
        replacement = self.ready()
        self.assertNotEqual(peer.proof["nonce"], replacement.proof["nonce"])
        self.assertTrue(replacement.requests.empty())
        self.assertEqual(self.status()["state"], "placed")
        self.assertEqual(replacement.requests.get_nowait()["message"]["action"], "status")
        self.assertTrue(peer.requests.empty())
        self.http.assert_not_called()

    def test_rejection_and_unknown_response_do_not_retry(self):
        peer = self.start()
        peer.mode = "refuse"
        with self.assertRaises(OSError):
            self.status()
        self.assertEqual(peer.requests.qsize(), 1)
        peer.mode = "hold"
        with patch.object(stream, "_TIMEOUT", .08), self.assertRaises(OSError):
            self.status()
        self.assertEqual(peer.requests.qsize(), 2)
        self.assertTrue(self.ready().requests.empty())
        self.http.assert_not_called()

    def test_verified_stale_sequence_recovers_over_stream_only_for_read(self):
        from studio.agent_studio_turn import read_current
        peer = self.start()
        stale = wire._request(self.agent,"poll",{},"",self.origin)
        wire.call(self.agent,"poll",{},self.send)
        with self.assertRaises(wire.ResponseRejected) as rejected:
            self.send(stale)  # A normal call does not resubmit automatically.
        self.assertIs(type(rejected.exception),wire.SequenceRejected)
        self.assertEqual(peer.requests.qsize(),2)
        reads = []
        def read():
            reads.append(True)
            return self.send(stale) if len(reads)==1 else wire.call(self.agent,"poll",{},self.send)
        self.assertEqual(read_current(read,lambda:True)["state"],"placed")
        self.assertEqual((len(reads),peer.requests.qsize()),(2,4))
        with self.assertRaises(wire.ResponseRejected) as denied:
            read_current(lambda:self.send(dict(stale,signature="0"*128)),lambda:True)
        self.assertIs(type(denied.exception),wire.ResponseRejected)
        peer.mode = "refuse"
        with self.assertRaises(wire.ResponseRejected) as denied:
            read_current(lambda:wire.call(self.agent,"poll",{},self.send),lambda:True)
        self.assertIs(type(denied.exception),wire.ResponseRejected)
        self.assertEqual(peer.requests.qsize(),6)
        self.assertFalse(peer.closed.is_set())
        self.http.assert_not_called()

    def test_verified_stale_sequence_recovers_over_https_only_for_read(self):
        import json
        from email.message import Message
        from starlette.requests import Request
        from studio import cloud_assembly
        from studio.agent_studio_turn import read_current

        self.service.config.origin = hiring.ORIGIN
        self.service.config.alias = ""
        self.http.side_effect = None
        connection = self.http.return_value
        statuses=[]
        forced=[]
        def exchange(method,path,*,body,headers):
            self.assertEqual((method,path),("POST","/api/studio?op=arrival"))
            async def receive():
                return dict(type="http.request",body=body,more_body=False)
            request = Request(dict(type="http",method="POST",query_string=b"op=arrival",
                headers=[(b"host",hiring.ORIGIN.removeprefix("https://").encode()),
                         (b"content-type",b"application/json")]),receive)
            response = asyncio.run(cloud_assembly.endpoint(request,lambda:self.service))
            result=connection.getresponse.return_value
            result.status=response.status_code
            payload=response.body
            if forced:
                result.status,payload=forced.pop()
            result.headers=Message()
            result.headers["Content-Type"]="application/json"
            result.read.return_value=payload
            statuses.append((result.status,json.loads(payload) if payload.startswith(b"{") else None))
        connection.request.side_effect=exchange
        stale = wire._request(self.agent,"poll",{},"",self.origin)
        self.assertEqual(wire.call(self.agent,"poll",{},self.send)["state"],"placed")
        with self.assertRaises(wire.ResponseRejected) as rejected:
            self.send(stale)
        self.assertIs(type(rejected.exception),wire.SequenceRejected)
        self.assertEqual(statuses[-1][0],409)
        self.assertEqual(statuses[-1][1]["code"],wire.STALE_SEQUENCE)
        reads=[]
        def read():
            reads.append(True)
            return self.send(stale) if len(reads)==1 else wire.call(self.agent,"poll",{},self.send)
        self.assertEqual(read_current(read,lambda:True)["state"],"placed")
        self.assertEqual((len(reads),connection.request.call_count),(2,4))
        with self.assertRaises(wire.ResponseRejected) as denied:
            read_current(lambda:self.send(dict(stale,signature="0"*128)),lambda:True)
        self.assertIs(type(denied.exception),wire.ResponseRejected)
        self.assertEqual(statuses[-1][0],403)
        self.assertNotIn("code",statuses[-1][1])
        for status,data in ((409,{"error":"Busy"}),(409,{"code":"other"}),
                            (403,{"code":wire.STALE_SEQUENCE})):
            forced.append((status,json.dumps(data).encode()))
            before=connection.request.call_count
            with self.assertRaises(wire.ResponseRejected) as denied:
                read_current(lambda:self.send(stale),lambda:True)
            self.assertIs(type(denied.exception),wire.ResponseRejected)
            self.assertEqual(connection.request.call_count,before+1)
        self.assertEqual(connection.request.call_count,8)
        forced.append((409,b'{"error":"Busy"}'))
        with patch.object(connection.getresponse.return_value,"read",side_effect=OSError("Lost error body")):
            with self.assertRaises(wire.ResponseRejected) as denied:
                read_current(lambda:self.send(stale),lambda:True)
            self.assertIs(type(denied.exception),wire.ResponseRejected)
        self.assertEqual(connection.request.call_count,9)

    def test_complete_stream_status_keeps_definitive_rejection_distinct_from_transport_loss(self):
        peer=self.start()
        peer.mode="hold"
        with ThreadPoolExecutor(1) as executor:
            for status,expected in ((400,wire.ResponseRejected),(403,wire.ResponseRejected),
                                    (409,wire.ResponseRejected),(408,OSError),(429,OSError),(503,OSError)):
                future=executor.submit(self.status)
                sent=peer.requests.get(timeout=3)
                peer.push(dict(type="reply",id=sent["id"],status=status,data={"error":"Synthetic reply"}))
                with self.assertRaises(OSError) as failure:
                    future.result(3)
                self.assertIs(type(failure.exception),expected)
                self.assertFalse(peer.closed.is_set())
            # An invalid signed packet in a valid correlated frame is still
            # a validation error, not a connection retry.
            future=executor.submit(self.status)
            sent=peer.requests.get(timeout=3)
            peer.push(dict(type="reply",id=sent["id"],status=200,data={}))
            with self.assertRaises(ValueError):
                future.result(3)
            # A complete malformed frame tied to our ID rejects this exact
            # read, while the reader still closes the malformed stream.
            future=executor.submit(self.status)
            sent=peer.requests.get(timeout=3)
            peer.push(dict(type="reply",id=sent["id"],status=200,data=[]))
            with self.assertRaises(wire.ResponseRejected):
                future.result(3)
        self.assertTrue(peer.closed.wait(3))
        replacement=self.ready()
        self.assertTrue(replacement.requests.empty())
        self.assertEqual(self.status()["state"],"placed")
        self.http.assert_not_called()


    def test_stale_unknown_id_drops_link_and_all_waiters(self):
        peer = self.start()
        peer.mode = "hold"
        with ThreadPoolExecutor(2) as executor:
            futures = [executor.submit(wire._exchange, self.observe(), self.send) for _ in range(2)]
            self.assertEqual([peer.requests.get(timeout=3)["id"] for _ in range(2)], [1, 2])
            peer.push(dict(type="reply", id=3, status=200, data={}))
            for future in futures:
                with self.assertRaises(OSError):
                    future.result(3)
        self.assertTrue(self.ready().requests.empty())
        self.http.assert_not_called()

    def test_authenticated_renewal_waits_for_actual_media_and_selected_signed_request(self):
        from studio import client_ring
        media_started,media_done=Event(),Event()
        released=asyncio.Event()
        async def voice(slot,link,read,write):
            self.assertEqual(slot,hiring.PARENT)
            await write(dict(type="private",id="synthetic-session",sdp="v=0",voice_transport="worker_relay"))
            media_started.set()
            await released.wait()
            media_done.set()
        self.manager.voice=voice
        self.manager.sync(self.f.fleet,[hiring.PARENT],capabilities={hiring.PARENT:["voice"]})
        peer=self.ready()
        original_send=peer.send
        async def send(raw):
            data=client_ring.decode(raw)
            if data.get("type")=="voice":
                peer.requests.put(data)
            else:
                await original_send(raw)
        peer.send=send
        peer.push(dict(type="ring",id="a"*32))
        self.assertTrue(media_started.wait(3))
        self.assertEqual(peer.requests.get(timeout=3)["frame"]["type"],"private")
        peer.mode="hold"
        with ThreadPoolExecutor(1) as executor:
            wait=executor.submit(self.status)
            requested=peer.requests.get(timeout=3)
            peer.push(dict(type="renew"))
            peer.push(dict(type="changed",area="chat"))
            self.assertEqual(self.events.get(timeout=3),(hiring.PARENT,"chat"))
            session=self.manager._sessions[hiring.PARENT]
            self.assertFalse(session.retiring)
            self.assertFalse(peer.closed.is_set())
            self.assertFalse(wait.done())
            peer.loop.call_soon_threadsafe(released.set)
            self.assertTrue(media_done.wait(3))
            deadline=time.monotonic()+3
            while not session.retiring and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertTrue(session.retiring)
            self.assertFalse(peer.closed.is_set())
            self.assertIsNone(stream.request(self.origin,self.observe()))
            self.assertFalse(wait.done())
            peer.push(peer.response(requested))
            self.assertEqual(wait.result(3)["state"],"placed")
        self.assertTrue(peer.closed.wait(3))
        replacement=self.ready()
        self.assertIsNot(replacement,peer)
        self.assertNotEqual(replacement.proof["nonce"],peer.proof["nonce"])
        self.assertEqual(self.status()["state"],"placed")
        self.assertEqual(replacement.requests.get(timeout=3)["id"],1)
        self.http.assert_not_called()

    def test_loss_of_slot_stops_queued_sends_and_never_revives_old_session(self):
        peer = self.start()
        peer.mode = "hold"
        with ThreadPoolExecutor(1) as executor:
            wait = executor.submit(self.status)
            peer.requests.get(timeout=3)
            self.agent.pause()
            self.manager.sync(self.f.fleet, [hiring.PARENT])
            with self.assertRaises(OSError):
                wait.result(3)
        self.assertTrue(peer.closed.wait(3))
        self.assertIsNone(stream.request(self.origin, self.observe()))
        self.agent.resume()
        later = self.start()
        self.agent.pause()
        self.agent.resume()
        self.assertIsNot(self.start(), later)
        self.assertTrue(later.closed.wait(3))
        self.assertEqual(self.status()["state"], "placed")
        self.http.assert_not_called()

    def test_unreadable_sibling_does_not_close_current_independent_socket(self):
        inbox=agent_online.Inbox()
        inbox.links=self.manager
        args,slots,_,host=agent_worker.configuration([hiring.PARENT,"--mail-tools"])
        inbox.sync(self.f.fleet,args,slots,host)
        healthy=self.ready()
        healthy.mode="hold"
        self.f.load(data=dict(hiring.PRIVATE,parent="uninitialized"))
        connection_args=[hiring.PARENT,"uninitialized","--mail-tools"]
        for extra in ([],["--serve-resources",str(self.f.root/"team.json")]):
            with self.subTest(host=bool(extra)),ThreadPoolExecutor(1) as pool:
                pending=pool.submit(self.status)
                request=healthy.requests.get(timeout=3)
                # An uninitialized explicit actor, or even a failed hosted
                # parent, cannot cancel an independent signed request/ring.
                args,slots,_,host=agent_worker.configuration(connection_args+extra)
                inbox.sync(self.f.fleet,args,slots,host)
                self.assertFalse(healthy.closed.is_set())
                self.assertFalse(pending.done())
                healthy.push(healthy.response(request))
                self.assertEqual(pending.result(3)["state"],"placed")
        self.assertEqual(self.peers,[healthy])
        self.assertEqual(set(self.manager._slots),{hiring.PARENT})
        healthy.mode="normal"
        self.assertEqual(self.status()["state"],"placed")
        self.http.assert_not_called()

    def test_two_slots_one_loop_only_while_placed(self):
        cfg = self.f.load()
        child = self.f.invite(cfg)
        name = agent_hiring.summary(self.agent, cfg)["slots"][0]["slot"]
        slots = [name, hiring.PARENT, "uninitialized"]
        self.manager.sync(self.f.fleet, slots)
        parent = self.ready()
        self.assertIsNone(stream.request(self.origin, wire._request(child, "status", {}, "")))
        self.f.place()
        self.assertEqual(wire.call(child, "status", {}, self.f.send)["state"], "placed")
        self.manager.sync(self.f.fleet, slots)
        other = self.ready(name)
        self.assertIs(other.loop, parent.loop)
        self.assertEqual(self.status()["state"], "placed")
        self.assertEqual(wire.call(child, "leave", {}, self.send)["state"], "left")
        for peer, agent in ((parent, self.agent), (other, child)):
            self.assertEqual(peer.requests.get_nowait()["message"]["identity"], agent.identity)
        self.manager.sync(self.f.fleet, slots)
        self.assertTrue(other.closed.wait(3))
        self.assertFalse(parent.closed.is_set())
        self.assertEqual(self.peers, [parent, other])
        self.http.assert_not_called()

    def _owner_dm(self, mode, *, failed_host=False):
        argv = [hiring.PARENT, "--mail"]
        if failed_host:
            self.f.load(data=dict(hiring.PRIVATE,parent="uninitialized"))
            argv += ["uninitialized","--serve-resources",str(self.f.root/"team.json")]
        inbox = agent_online.Inbox()
        inbox.links = self.manager
        self.manager.wake = inbox.wake
        args, names, _, host = agent_worker.configuration(argv)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route="llama:demo", private=True, calls=4)
        self.agent.prefer("llama:demo")
        self.service.swarm.model_provider = "local"
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(self.f.fleet)))
        model = self.enterContext(patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Build seven passed."), (9, 4))))
        inbox.sync(self.f.fleet, args, names, host)
        self.assertTrue(inbox.event.wait(3))
        self.assertEqual(inbox.respond(argv, inbox.take()), ["idle"])
        model.assert_not_called()
        peer, = self.peers
        peer.mode = mode
        now = int(time.time())
        with self.f.db() as db:
            version = hiring.store.settings(db)["version"]
        result = organization.act(self.service.swarm, dict(action="message", version=version,
                                  member_id="coordinator", body="Which build passed?", request_id="incoming"), now=now)
        peer.push(dict(type="changed", area="chat"))
        self.assertTrue(inbox.event.wait(3))
        self.assertEqual(inbox.respond(argv, inbox.take()), ["completed" if mode == "normal" else "check slot"])
        self.assertTrue(inbox.event.wait(3))
        self.assertEqual(inbox.respond(argv, inbox.take()), ["idle"])
        model.assert_called_once()
        self.assertEqual(len(self.peers), 1 if mode == "normal" else 2)
        sent = [p.requests.get_nowait()["message"]["action"] for p in self.peers for _ in range(p.requests.qsize())]
        self.assertEqual(sent.count("deliver"), 1)
        self.assertEqual(set(sent), {"events", "poll", "deliver"})
        self.assertGreaterEqual(sent.count("events"),1)
        with self.f.db() as db:
            question, answer = org_chat.history(db, now + 2, "dm:coordinator")["items"]
            self.assertEqual(question["body"], "Which build passed?")
            self.assertEqual((answer["reply_to"], answer["body"]), (result["event_id"], "Build seven passed."))
            self.assertFalse(db.table_exists("org_turns"))
        # Presence deliberately uses a short independent HTTPS lane. All
        # mail still used the stream; no fallback or duplicate delivery.
        self.assertTrue(all(c.kwargs=={"timeout":2} for c in self.http.call_args_list))

    def test_owner_dm_wakes_an_idle_worker_and_delivers_one_reply(self):
        self._owner_dm("normal")

    def test_owner_reply_committed_before_disconnect_reconciles_without_repeating(self):
        self._owner_dm("lose_delivery")

    def test_owner_dm_wake_works_even_when_a_separate_host_cannot_open(self):
        self._owner_dm("normal",failed_host=True)

    def test_forty_two_distinct_encrypted_slots_share_one_loop_and_close_together(self):
        cfg = self.f.load(max_agents=41)
        children = [self.f.invite(cfg, f"hire{i}", dict(hiring.PROFILE, name=f"Person {i}"))
                    for i in range(41)]
        with self.f.db() as db:
            apps = org_formation.packet(db, self.f.batch, hiring.NOW)["applications"]
            chart = [hiring.place(row["application"], rank="manager") if i < 4 else
                     hiring.place(row["application"], manager=apps[i % 4]["application"])
                     for i, row in enumerate(apps)]
            org_formation.apply(db, self.f.batch, hiring.NOW, dict(placements=chart))
        for child in children:
            self.assertEqual(wire.call(child, "status", {}, self.f.send)["state"], "placed")
        slots = [hiring.PARENT, *(r["slot"] for r in agent_hiring.summary(self.agent, cfg)["slots"])]
        with stream.Connections(lambda *event: self.events.put(event)) as manager:
            manager.sync(self.f.fleet, slots)
            self.assertCountEqual([self.events.get(timeout=5) for _ in slots], [(s, "all") for s in slots])
            self.assertEqual(len({p.proof["public_key"] for p in self.peers}), 42)
            self.assertEqual(len({p.loop for p in self.peers}), 1)
            with ThreadPoolExecutor(8) as executor:
                def status(agent):
                    return wire.call(agent, "status", {}, self.send)["state"]
                self.assertEqual(list(executor.map(status, [self.agent, *children])), ["placed"] * 42)
            for peer in self.peers:
                self.assertEqual(peer.requests.get_nowait()["message"]["identity"], peer.proof["identity"])
            manager.sync(self.f.fleet, slots)
            self.assertEqual(len(self.peers), 42)
        self.assertTrue(all(p.closed.is_set() for p in self.peers))
        self.assertFalse(manager._thread.is_alive())
        self.assertFalse(manager._slots or manager._sessions or manager._tasks)
        self.assertIsNone(stream.request(self.origin, self.observe()))
        self.http.assert_not_called()

    def test_wrong_origin_gets_no_proof(self):
        def wrong(origin):
            peer = self.dial("https://other.example.invalid:443")
            self.new.put(peer)
            return peer

        self.new = Queue()
        with patch.object(stream, "_connect", wrong):
            self.manager.sync(self.f.fleet, [hiring.PARENT])
            peer = self.new.get(timeout=3)
            self.assertTrue(peer.closed.wait(3))
            self.assertIsNone(peer.proof)
            self.assertTrue(self.events.empty())
            self.manager.sync(self.f.fleet, [])

    def test_canceled_handshake_cannot_sign_late_challenge(self):
        pending = Event()

        class Late(Peer):
            async def recv(self):
                if self.proof is None:
                    pending.set()
                    try:
                        await asyncio.Event().wait()
                    except asyncio.CancelledError:
                        pass  # Simulate a final buffered frame racing transport cancellation.
                return await super().recv()

        def delayed(origin):
            self.late = Late(self.service, origin)
            return self.late

        with patch.object(stream, "_connect", delayed):
            self.manager.sync(self.f.fleet, [hiring.PARENT])
            self.assertTrue(pending.wait(3))
            self.manager.sync(self.f.fleet, [])
            self.assertTrue(self.late.closed.wait(3))
            self.assertIsNone(self.late.proof)
            self.assertTrue(self.events.empty())

    def test_slot_replaced_while_preparing_request_never_changes_destination(self):
        peer, message = self.start(), self.observe()
        preparing, release = Event(), Event()
        packet = wire._packet

        def paused(value, *args):
            if value is message:
                preparing.set()
                release.wait(3)
            return packet(value, *args)

        with patch.object(wire, "_packet", paused), ThreadPoolExecutor(1) as executor:
            request = executor.submit(self.send, message)
            self.assertTrue(preparing.wait(3))
            self.manager.sync(self.f.fleet, [])
            other = self.start()
            release.set()
            with self.assertRaises(OSError):
                request.result(3)
        self.assertTrue(peer.requests.empty() and other.requests.empty())
        self.http.assert_not_called()


class Transport(TestCase):
    def test_fixed_tls_path_without_redirects_or_proxy(self):
        # Construct the real connector without awaiting it or opening any socket.
        conn = stream._connect("https://studio.example.invalid:443")
        self.assertEqual(conn.uri, "wss://studio.example.invalid:443/api/studio?op=agent-stream")
        self.assertIsNone(conn.proxy)
        exc = ValueError()
        self.assertIs(conn.process_redirect(exc), exc)
