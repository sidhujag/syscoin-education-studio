"""One-use worker inboxes over a simulated link and real Studio and operator stores."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from itertools import count
from queue import Queue
from threading import Event
import time
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_stream as stream, client_ring, client_stream as protocol
from studio import agent_cloud, agent_inference, agent_models, agent_online, agent_store, agent_worker
from studio import cloud_worker_stream as server, org_chat, org_store, organization
from tests import test_agent_stream as links
from tests.test_agent_hiring import NOW, PARENT
from tests.native_work_fixture import NativeMemoryFixture


class VoicePeer(links.Peer):
    def __init__(self, service, origin):
        super().__init__(service, origin)
        self.answers = Queue()

    async def send(self, raw):
        frame = client_ring.decode(raw)
        if frame["type"] == "voice":
            self.answers.put(frame)
        else:
            await super().send(raw)

    def offer(self, key, size):
        data = dict(type="open", authorization="synthetic",
                    packet=dict(type="private", session={}, sdp="x" * size, turn={}))
        raw = client_ring.encode(dict(type="voice", id=key, frame=data))
        self.loop.call_soon_threadsafe(self.frames.put_nowait, raw)


class Push(TestCase):
    def setUp(self):
        run = self.run_links = links.Connections()
        self.addCleanup(run.doCleanups)
        run.setUp()
        self.manager, self.agent, self.f = run.manager, run.agent, run.f
        self.service = run.service
        self.service.swarm.model_provider = "local"
        self.now = NOW
        self.ids = count()
        clock = SimpleNamespace(time=lambda: self.now, monotonic=time.monotonic)
        for module in (server, stream, protocol):
            self.enterContext(patch.object(module, "time", clock))

    def sync(self, *caps):
        self.manager.sync(self.f.fleet, [PARENT], capabilities={PARENT: caps})

    def connect(self, *caps):
        self.sync(*caps)
        return self.run_links.ready()

    def ask(self, body="Which build passed?"):
        with self.f.db() as db:
            version = org_store.settings(db)["version"]
        data = dict(action="message", member_id="coordinator", body=body,
                    version=version, request_id=f"dm-{next(self.ids)}")
        return organization.act(self.service.swarm, data, now=self.now)["event_id"]

    def frame(self, peer, seq):
        frame = server._changed(self.service, peer.proof, "chat", seq)
        self.assertIn("inbox", frame)
        return frame

    def push(self, peer, frame):
        peer.push(frame)
        self.assertEqual(self.run_links.events.get(timeout=3), (PARENT, frame["area"]))

    def take(self):
        return self.manager.take_mail(PARENT, self.agent)

    def voice(self, handler):
        def dial(origin):
            peer = VoicePeer(self.service, origin)
            self.run_links.peers.append(peer)
            return peer

        self.enterContext(patch.object(stream, "_connect", dial))
        self.manager = self.enterContext(stream.Connections(self.manager.wake, voice=handler))

    def test_signed_bundle_matches_the_poll_and_personal_context_without_advancing_serial(self):
        peer = self.connect("inbox", "context")
        event = self.ask()
        poll = wire.call(self.agent, "poll", {}, self.f.send)["result"]
        query = dict(event=event, source=poll["messages"][0]["source"], recall=[event])
        context = wire.call(self.agent, "poll", query, self.f.send)["result"]
        before = protocol.snapshot(self.agent)
        self.push(peer, self.frame(peer, 1))
        self.sync("context", "inbox")
        bundle = self.take()
        self.assertIsInstance(bundle, stream.Mail)
        self.assertEqual((bundle.inbox, bundle.context), (poll, context))
        self.assertEqual(bundle.serial, before.serial)
        with self.agent.store(write=True) as db:
            self.assertTrue(bundle.current(db))
            self.assertNotIn(b"Which build passed?", db.serialize())
        self.assertTrue(bundle.current())
        self.assertIsNone(self.take())
        self.assertEqual(protocol.snapshot(self.agent).serial, before.serial)
        self.assertEqual(self.run_links.peers, [peer])
        self.assertTrue(peer.requests.empty())
        self.run_links.http.assert_not_called()

    def test_only_one_thread_can_claim_the_inbox(self):
        peer = self.connect("inbox")
        self.ask()
        self.push(peer, self.frame(peer, 1))
        with ThreadPoolExecutor(8) as pool:
            results = list(pool.map(lambda _: self.take(), range(16)))
        bundle, = [item for item in results if item]
        self.assertIsNone(bundle.context)
        self.assertNotIn("Which build", repr(bundle))
        peer.push({"type": "ping"})
        self.assertTrue(peer.pong.wait(3))
        self.assertTrue(bundle.current())

    def test_any_new_change_invalidates_taken_or_unread_mail(self):
        peer = self.connect("inbox")
        self.ask()
        self.push(peer, self.frame(peer, 1))
        first = self.take()
        self.push(peer, self.frame(peer, 2))
        self.assertFalse(first.current())
        follow = self.ask("What changed in the next build?")
        self.push(peer, self.frame(peer, 3))
        last = self.take()
        self.assertIn(follow, [m["id"] for m in last.inbox["messages"]])
        self.push(peer, dict(type="changed", area="work"))
        self.assertFalse(last.current())
        self.push(peer, self.frame(peer, 4))
        self.push(peer, dict(type="changed", area="all"))
        self.assertIsNone(self.take())

    def test_older_serial_and_wrong_worker_never_receive_a_capsule(self):
        cfg = self.f.load()
        child = self.f.invite(cfg)
        self.f.place()
        wire.call(child, "status", {}, self.f.send)
        peer = self.connect("inbox")
        self.ask()
        self.push(peer, self.frame(peer, 1))
        self.assertIsNone(self.manager.take_mail(PARENT, child))
        self.push(peer, self.frame(peer, 2))
        old = self.take()
        wire.call(self.agent, "status", {}, self.f.send)
        with self.agent.store() as db:
            self.assertTrue(old.current(db))
        # A signed poll lost before dispatch advances only the local serial.
        wire._request(self.agent, "poll", {}, "")
        with self.agent.store() as db:
            self.assertFalse(old.current(db))
        self.sync("inbox")
        self.assertFalse(old.current())
        self.push(peer, self.frame(peer, 3))
        self.assertIsNone(self.take())
        wire.call(self.agent, "poll", {}, self.f.send)
        self.push(peer, self.frame(peer, 4))
        self.assertTrue(self.take().current())

    def test_epoch_and_pause_are_checked_without_waiting_for_the_scheduled_sync(self):
        peer = self.connect("inbox")
        self.ask()
        self.push(peer, self.frame(peer, 1))
        first = self.take()
        self.agent.pause()
        with self.agent.store() as db:
            self.assertFalse(first.current(db))
        self.push(peer, self.frame(peer, 2))
        self.assertIsNone(self.take())
        self.agent.resume()
        self.push(peer, self.frame(peer, 3))
        self.assertIsNone(self.take())
        replacement = self.connect("inbox")
        self.assertTrue(peer.closed.wait(3))
        self.push(replacement, self.frame(replacement, 1))
        self.assertTrue(self.take().current())

    def test_overlapping_read_only_status_clears_both_new_and_previous_views(self):
        peer = self.connect("inbox")
        self.ask()
        self.push(peer, self.frame(peer, 1))
        first = self.take()
        peer.mode = "hold"
        with ThreadPoolExecutor(1) as pool:
            read = pool.submit(wire._exchange, self.run_links.observe(), self.run_links.send)
            frame = peer.requests.get(timeout=3)
            self.assertFalse(first.current())
            self.push(peer, self.frame(peer, 2))
            self.assertIsNone(self.take())
            peer.push(peer.response(frame))
            self.assertEqual(read.result(3)["state"], "placed")
        self.assertIsNone(self.take())
        self.push(peer, self.frame(peer, 3))
        self.assertTrue(self.take().current())

    def test_late_delivery_and_auto_expiry_do_not_wait_for_next_poll(self):
        peer = self.connect("inbox")
        self.ask()
        old = self.frame(peer, 1)
        self.now += 4
        self.push(peer, old)
        self.assertIsNone(self.take())
        with patch.object(stream, "_MAIL_AGE", .25):
            self.push(peer, self.frame(peer, 2))
            taken = self.take()
            self.assertTrue(taken.current())
            expired = Event()
            peer.loop.call_soon_threadsafe(peer.loop.call_later, .3, expired.set)
            self.assertTrue(expired.wait(3))
            self.assertFalse(taken.current())
            self.push(peer, self.frame(peer, 3))
            expired.clear()
            peer.loop.call_soon_threadsafe(peer.loop.call_later, .3, expired.set)
            self.assertTrue(expired.wait(3))
            self.assertIsNone(self.manager._sessions[PARENT].mail)
            self.assertIsNone(self.take())

    def test_old_connection_proof_and_repeated_sequence_cannot_reappear(self):
        peer = self.connect("inbox")
        self.ask()
        frame = self.frame(peer, 1)
        self.push(peer, frame)
        first = self.take()
        peer.push(frame)
        replacement = self.run_links.ready()
        self.assertTrue(peer.closed.wait(3))
        self.assertFalse(first.current())
        replacement.push(frame)
        current = self.run_links.ready()
        self.assertTrue(replacement.closed.wait(3))
        self.assertIsNone(self.take())
        self.push(current, self.frame(current, 1))
        self.assertTrue(self.take().current())

    def test_changed_capabilities_reconnect_and_default_proof_stays_unchanged(self):
        peer = self.connect("inbox", "context")
        self.assertEqual(peer.proof["capabilities"], ["context", "inbox"])
        self.ask()
        self.push(peer, self.frame(peer, 1))
        bundle = self.take()
        default = self.connect()
        self.assertFalse(bundle.current())
        self.assertNotIn("capabilities", default.proof)
        self.assertEqual(server._changed(self.service, default.proof, "chat", 1),
                         dict(type="changed", area="chat"))
        replacement = self.connect("inbox")
        self.assertEqual(replacement.proof["capabilities"], ["inbox"])
        self.sync("context")  # Context without inbox is invalid.
        self.assertTrue(replacement.closed.wait(3))
        self.assertIsNone(self.take())

    def test_modified_message_is_never_consumed(self):
        peer = self.connect("inbox")
        self.ask()
        frame = self.frame(peer, 1)
        frame["inbox"]["poll"]["messages"][0]["body"] = "Changed"
        peer.push(frame)
        self.run_links.ready()
        self.assertTrue(peer.closed.wait(3))
        self.assertIsNone(self.take())

    def test_consumed_mail_still_matches_the_original_signed_message_and_context(self):
        peer = self.connect("inbox", "context")
        self.ask()
        self.push(peer, self.frame(peer, 1))
        first = self.take()
        first.inbox["messages"][0]["body"] = "Changed"
        self.assertFalse(first.current())
        self.push(peer, self.frame(peer, 2))
        second = self.take()
        second.context["items"].append({"body": "Changed"})
        with self.agent.store(write=True) as db:
            self.assertFalse(second.current(db))

    def _answer(self, *, lost=False):
        self.now = int(time.time())
        argv = [PARENT, "--mail"]
        inbox = agent_online.Inbox()
        inbox.links, self.manager.wake = self.manager, inbox.wake
        args, names, _, host = agent_worker.configuration(argv)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route="llama:demo", private=True, calls=4)
        self.agent.prefer("llama:demo")
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(self.f.fleet)))
        # Coarse owner-only presence has its own independent signed transport.
        # This fixture still forbids every ordinary inbox HTTP fallback.
        self.enterContext(patch.object(wire, "report_activity"))
        model = self.enterContext(patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                                               return_value=("Build seven.", (9, 4))))
        inbox.sync(self.f.fleet, args, names, host)
        self.assertTrue(inbox.event.wait(3))
        self.assertEqual(inbox.respond(argv, inbox.take()), ["idle"])
        peer, = self.run_links.peers
        self.assertEqual(peer.proof["capabilities"], ["inbox"])
        self.assertEqual(peer.requests.get_nowait()["message"]["action"], "events")
        self.assertEqual(peer.requests.get_nowait()["message"]["action"], "poll")
        self.assertTrue(peer.requests.empty())
        model.assert_not_called()

        event = self.ask()
        if lost:
            peer.mode = "lose_delivery"
        peer.push(self.frame(peer, 1))
        self.assertTrue(inbox.event.wait(3))
        self.assertEqual(inbox.respond(argv, inbox.take()), ["check slot" if lost else "completed"])
        delivered = peer.requests.get_nowait()["message"]
        self.assertEqual(delivered["action"], "deliver")
        self.assertTrue(peer.requests.empty())  # No extra poll to reconstruct the signed view.
        if lost:
            self.assertTrue(inbox.event.wait(3))
            self.assertEqual(inbox.respond(argv, inbox.take()), ["idle"])
            first, replacement = self.run_links.peers
            self.assertIs(first, peer)
            self.assertTrue(first.closed.is_set())
            requests = [replacement.requests.get_nowait()["message"]
                        for _ in range(replacement.requests.qsize())]
            self.assertEqual([r["action"] for r in requests], ["events", "poll", "poll"])
            self.assertEqual(requests[1]["data"], dict(delivered=event, checksum=agent_store.digest(delivered["data"])))
            self.assertEqual(requests[2]["data"], {})
        self.assertFalse(inbox.event.is_set())
        model.assert_called_once()
        with self.f.db() as db:
            question, answer = org_chat.history(db, self.now + 2, "dm:coordinator")["items"]
            self.assertEqual((question["body"], answer["reply_to"], answer["body"]),
                             ("Which build passed?", event, "Build seven."))
            self.assertFalse(db.table_exists("org_turns"))
        self.run_links.http.assert_not_called()

    def test_owner_message_uses_one_model_call_and_only_a_signed_delivery(self):
        self._answer()

    def test_committed_delivery_without_ack_reconciles_without_resubmission(self):
        self._answer(lost=True)

    def test_opted_in_private_setup_shares_the_stream_with_signed_mail(self):
        calls = Queue()
        size = protocol.MAX_FRAME + 100

        async def answer(name, link, receive, send):
            calls.put((name, link))
            await send(dict(type="ready", nonce="sample"))
            request = await receive()
            await send(dict(type="private", id="private-session", sdp=request["packet"]["sdp"],voice_transport="worker_relay"))

        # Stream routing is not media authorization, but it must refuse the
        # retired browser-direct wire and a private offer without its TURN grant.
        for stale in ({}, {"voice_transport":"browser_direct"}):
            with self.assertRaises(ValueError):
                client_ring._check(dict(type="private",id="private-session",sdp="offer",**stale),True)
        with self.assertRaises(ValueError):
            client_ring._check(dict(type="open",authorization="synthetic",
                packet=dict(type="private",session={},sdp="offer")),False)
        self.voice(answer)
        peer = self.connect("voice", "inbox")
        self.assertEqual(peer.proof["capabilities"], ["inbox", "voice"])
        ring = dict(type="ring", id="1" * 32)
        peer.push(ring)
        self.assertEqual(calls.get(timeout=3), (PARENT, protocol.snapshot(self.agent)))
        ready = peer.answers.get(timeout=3)
        self.assertEqual((ready["id"], ready["frame"]["type"]), (ring["id"], "ready"))
        self.ask()
        self.push(peer, self.frame(peer, 1))
        self.assertTrue(self.take().current())
        self.assertEqual(self.run_links.status()["state"], "placed")
        peer.offer(ring["id"], size)
        self.assertEqual(len(peer.answers.get(timeout=3)["frame"]["sdp"]), size)
        peer.push(ring)
        peer.push(dict(type="ping"))
        self.assertTrue(peer.pong.wait(3))
        self.assertTrue(calls.empty())
        # The larger voice limit is not available for ordinary envelopes.
        raw = '{"type":"ping"}' + " " * size
        peer.loop.call_soon_threadsafe(peer.frames.put_nowait, raw)
        self.assertTrue(peer.closed.wait(3))
        self.run_links.http.assert_not_called()

    def test_no_call_when_capability_or_local_handler_is_absent(self):
        default = self.connect("voice")
        self.assertNotIn("capabilities", default.proof)
        self.manager.sync(self.f.fleet, [])
        self.assertTrue(default.closed.wait(3))
        started = Event()

        async def handler(*args):
            started.set()

        self.voice(handler)
        peer = self.connect("inbox")
        peer.push(dict(type="ring", id="2" * 32))
        self.assertTrue(peer.closed.wait(3))
        self.assertFalse(started.is_set())

    def test_detaching_slot_stops_negotiation_and_does_not_retry(self):
        done = Event()

        async def handler(name, link, receive, send):
            try:
                await send(dict(type="ready", nonce="sample"))
                await receive()
            finally:
                done.set()

        self.voice(handler)
        peer = self.connect("voice")
        peer.push(dict(type="ring", id="3" * 32))
        self.assertEqual(peer.answers.get(timeout=3)["frame"]["type"], "ready")
        self.manager.sync(self.f.fleet, [])
        self.assertTrue(done.wait(3))
        self.assertTrue(peer.closed.wait(3))
        self.assertEqual(self.run_links.peers, [peer])
        self.assertTrue(peer.answers.empty())
