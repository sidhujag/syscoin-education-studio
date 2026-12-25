"""One authenticated socket, ordinary signed mailbox reads, no provider or network."""
import asyncio
from contextlib import contextmanager, nullcontext
from importlib.util import find_spec
import os
from threading import Event
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import AsyncMock, patch

from starlette.websockets import WebSocketDisconnect

from studio import agent_arrival as wire, client_stream as client, cloud_worker_stream as server
from studio import client_ring, cloud_operator_live, cloud_ring
from studio import org_arrival_context, org_arrival_mail, org_arrival_media, org_store as store, pg_workspace
from tests import test_worker_stream as sockets
from tests.independent_fixtures import _Pool, _Workspace


class Push(TestCase):
    def setUp(self):
        s = self.s = sockets.Stream()
        self.addCleanup(s.doCleanups)
        s.setUp()
        self.f = s.f
        self.enterContext(patch.object(server, "time", SimpleNamespace(time=lambda: self.f.now)))

    def open_work(self):
        self.f.api(dict(action="access", enabled=True, goal="Check builds", preview=self.f.api()["access"]["preview"]))

    def message(self, body, member="coordinator"):
        self.f.owner("message", member_id=member, body=body)

    @contextmanager
    def connect(self, who=None, capabilities=("inbox", "context")):
        with self.s.connect() as ws:
            agent = who or self.f.agent
            proof = client.proof(agent, self.s.origin, ws.receive_json(), capabilities=capabilities)
            ws.send_json(proof)
            self.assertEqual(ws.receive_json(), {"type": "ready"})
            queue = self.s.queue

            def hint(area="chat"):
                self.s.loop.call_soon_threadsafe(queue.put_nowait, area)
                return client.decode(ws.receive_text())

            yield proof, hint

    def read(self, proof, frame, after=0):
        return client.verify_inbox(proof, frame, after=after, now=self.f.now)

    def test_one_projection_matches_two_reads_without_writes(self):
        self.open_work()
        with self.connect() as (proof, hint):
            self.assertEqual(proof["capabilities"], ["context", "inbox"])
            self.assertEqual(hint(), {"type": "changed", "area": "chat"})
            self.message("Which of the builds passed?")
            before = self.f.path.read_bytes(), self.s.serials()
            with patch.object(org_arrival_context, "recall", wraps=org_arrival_context.recall) as recall:
                self.assertEqual(hint("work"), {"type": "changed", "area": "work"})
                result = self.read(proof, hint("all"))
            self.assertEqual(before, (self.f.path.read_bytes(), self.s.serials()))
            question, = result["poll"]["messages"]
            self.assertEqual((result["sequence"], result["serial"]), (1, before[1][1]))
            self.assertEqual(recall.call_count, 1)
            self.assertEqual(recall.call_args.args[5], [question["id"]])
            read = wire.call(self.f.agent, "poll", {}, self.s.http)["result"]
            self.assertEqual(read, result["poll"])
            request = dict(event=question["id"], source=question["source"], recall=[question["id"]])
            self.assertEqual(wire.call(self.f.agent, "poll", request, self.s.http)["result"], result["context"])
            second = self.read(proof, hint(), after=1)
            self.assertEqual((second["sequence"], second["serial"]), (2, before[1][1]+2))

    def test_only_this_socket_and_order(self):
        self.open_work()
        self.message("Check the release record.")
        with self.connect() as (proof, hint):
            first = hint()
            result = self.read(proof, first)
            self.assertEqual(result["sequence"], 1)
            with self.assertRaises(ValueError):
                self.read(proof, first, after=1)
            with self.assertRaises(ValueError):
                self.read(proof, dict(first, area="all"))
            with self.assertRaises(ValueError):
                self.read(proof, dict(first, inbox=dict(first["inbox"], serial=result["serial"]+1)))
            for offset in (-6, 61):
                with self.assertRaises(ValueError):
                    client.verify_inbox(proof, first, now=self.f.now+offset)
        with self.connect() as (replacement, fresh):
            with self.assertRaises(ValueError):
                self.read(replacement, first)
            self.assertEqual(self.read(replacement, fresh())["sequence"], 1)

    def test_even_a_signed_context_must_match_the_one_owner_question(self):
        self.open_work()
        self.message("Check the build report.")
        with self.connect() as (proof, hint):
            frame = hint()
            fields = self.read(proof, frame)
            with self.f.db() as db:
                key = server._active(db)
                for invalid in (dict(items=[], check="bad"), dict(items=[{"id": 999}], check="bad")):
                    changed = wire._signed(key, client.INBOX, dict(fields, context=invalid))
                    with self.assertRaises(ValueError):
                        self.read(proof, dict(frame, inbox=changed))

    def test_two_placed_members_see_only_their_own_mail_and_lose_it_on_retirement(self):
        staff = self.s.staff()
        self.message("Review Indigo.", "coordinator")
        self.message("Discuss Vermilion.", staff)
        with self.connect() as (first, founder_hint), self.connect(self.s.agent) as (second, staff_hint):
            one, two = founder_hint(), staff_hint()
            self.assertIn("Indigo", str(self.read(first, one)))
            self.assertIn("Vermilion", str(self.read(second, two)))
            self.assertNotIn("Vermilion", str(one))
            self.assertNotIn("Indigo", str(two))
            with self.assertRaises(ValueError):
                self.read(first, two)
            with self.f.db(True) as db:
                store.retire(db, self.f.now, store.member(db, staff), "Finished.", False, owner=True)
            with self.assertRaises(WebSocketDisconnect):
                staff_hint()
            self.assertEqual(self.read(first, founder_hint())["sequence"], 2)

    def test_old_and_inbox_only_clients(self):
        self.open_work()
        self.message("Check the private build.")
        with patch.object(org_arrival_context, "recall") as recall:
            with self.connect(capabilities=()) as (proof, hint):
                self.assertNotIn("capabilities", proof)
                self.assertEqual(hint(), {"type": "changed", "area": "chat"})
            with self.connect(capabilities=("inbox",)) as (proof, hint):
                self.assertIsNone(self.read(proof, hint())["context"])
            recall.assert_not_called()

    def test_paused_work_keeps_signed_inbox_without_resource_context(self):
        self.open_work()
        self.message("Read this while sharing is active.")
        with self.connect() as (proof, hint):
            self.assertIn("inbox", hint())
            for field in ("sponsor", "batch"):
                with self.f.db(True) as db:
                    original = db.execute(f"SELECT {field} FROM org_arrivals").fetchone()[0]
                    db.execute(f"UPDATE org_arrivals SET {field}='other'")
                self.assertEqual(hint(), {"type": "changed", "area": "chat"})
                with self.f.db(True) as db:
                    db.execute(f"UPDATE org_arrivals SET {field}=?", (original,))
            self.f.api(dict(action="access", enabled=False, goal="Check builds", preview=self.f.api()["access"]["preview"]))
            with patch.object(org_arrival_context, "recall") as recall:
                paused=self.read(proof,hint())
            self.assertTrue(paused["poll"]["enabled"])
            self.assertIsNone(paused["context"])
            self.assertTrue(paused["poll"]["messages"][0]["conversation_only"])
            recall.assert_not_called()

    def test_malformed_capabilities_and_browser_are_refused(self):
        for value in ([], ["inbox", "context"], ["context"], ["inbox", "inbox"], ["all"], "inbox"):
            with self.subTest(value=value), self.s.connect() as ws:
                link = client.snapshot(self.f.agent)
                proof = client.proof_from_snapshot(link, ws.receive_json())
                fields = wire._verify(link.public_key, client.PROOF, proof)
                fields["capabilities"] = value
                ws.send_json(wire._signed(link._key, client.PROOF, fields))
                with self.assertRaises(WebSocketDisconnect):
                    ws.receive_json()
        with self.assertRaises(WebSocketDisconnect):
            with self.s.connect(headers={"origin": self.f.service.config.origin}):
                self.fail("Browser origin should not be accepted")

    def test_read_error_and_overflow_preserve_hints_without_consuming_sequence(self):
        self.open_work()
        self.message("How is the release coming along?")
        with self.connect() as (proof, hint):
            with patch.object(org_arrival_mail, "handle", side_effect=ValueError("sensitive detail")):
                self.assertEqual(hint(), {"type":"changed", "area":"chat"})
            with patch.object(org_arrival_context, "recall", return_value={"items":["x"*wire._RESPONSE]}):
                self.assertEqual(hint(), {"type":"changed", "area":"chat"})
            self.assertEqual(self.read(proof, hint())["sequence"], 1)

    def test_query_only_postgres_image_has_no_mark_seen_or_index_writes(self):
        self.open_work()
        self.message("Check the latest compiler report.")
        pool = _Pool()
        self.addCleanup(pool.db.close)
        workspace = _Workspace(pool)
        with pool.connection() as pg:
            rev, digest, old = workspace._load(pg, True, False)
            pg_workspace._persist(pg, old, self.f.path.read_bytes(), rev + 1, prior_digest=digest)
        before = list(pool.db.iterdump())
        with patch.object(self.f.service.swarm, "db_path", workspace):
            with self.connect() as (proof, hint):
                result = self.read(proof, hint())
            self.assertIsNotNone(result["context"])
        self.assertEqual(list(pool.db.iterdump()), before)

    def test_media_reference_only_never_preview_bytes(self):
        self.open_work()
        self.message("Describe this screenshot.")
        with self.f.db(True) as db:
            event = db.execute("SELECT max(id) FROM org_events WHERE kind='message'").fetchone()[0]
            org_arrival_media.mark(db, event)
            row = db.execute("SELECT * FROM org_arrivals").fetchone()
            org_arrival_media.advertise(db, row, True)
        preview = b"\xff\xd8\xffsensitive-preview\xff\xd9"
        with patch.object(org_arrival_media, "_rows", return_value=[(event,0,"image/jpeg",4096,preview)]):
            with self.connect() as (proof, hint):
                frame = hint()
                result = self.read(proof, frame)
                media, = result["poll"]["messages"][0]["media"]
                self.assertEqual(len(media["preview"]), 64)
                self.assertIsNone(result["context"])
                self.assertNotIn("sensitive-preview", str(frame))
                self.assertEqual(wire.call(self.f.agent, "poll", {}, self.s.http)["result"], result["poll"])

    @skipUnless(find_spec("agents"), "Voice schema needs the optional SDK.")
    def test_private_voice_speech_is_never_pushed_but_deliberate_owner_mail_is(self):
        from studio import cloud_voice as voice
        from tests import test_independent_voice as live
        self.open_work()
        self.enterContext(patch("time.time", side_effect=lambda: self.f.now))
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1", STUDIO_LIVE_OPERATOR=""))
        service=self.f.service
        service.swarm.org_deployment=service.config.deployment
        service.swarm.org_index=SimpleNamespace(query=lambda q:None)
        service.pool=SimpleNamespace(connection=lambda:nullcontext(SimpleNamespace(execute=lambda *args:[])))
        self.assertTrue(wire.voice(self.f.agent,self.s.http,enabled=True,worker=True)["enabled"])
        voice.reserve(service,"coordinator",live.PRIVATE)
        voice.preflight(service,live.PRIVATE,admitted=True)
        voice.mark_live(service,live.PRIVATE,"live_private")
        self.f.now+=1
        speech="Private spoken request must not be forwarded."
        receipt=voice.process(service,live.PRIVATE,dict(lines=[live.line(speech)],
            tools=[live.tool("studio_work",request=speech)]))
        self.assertEqual(receipt["saved"],0)
        self.assertNotIn("message_id",receipt)
        self.assertFalse(wire.call(self.f.agent,"poll",{},self.s.http)["result"]["messages"])
        question="Check the Juniper build."
        queued=self.f.owner("message",member_id="coordinator",body=question)["event_id"]
        with self.connect() as (proof,hint):
            result=self.read(proof,hint())
        self.assertNotIn("private_text",result["poll"])
        item,=result["context"]["items"]
        self.assertEqual((item["id"],item["text"]),(queued,question))
        self.assertNotIn(speech,str(result))
        self.assertNotIn("speech",item)

    def ring(self):
        done, stop = Event(), Event()
        interactions = []

        async def listen(service, link, serve, *, stop_after):
            try:
                self.assertIs(service, self.f.service)
                self.assertEqual(link["member"], "coordinator")
                self.assertFalse(stop_after())
                result = await serve("ticket", {"mode":"test"}, "fake offer", worker_turn={"fixture":"relay"})
                self.assertFalse(stop_after())
                interactions.append(result)
                done.set()
                await asyncio.Event().wait()
            finally:
                stop.set()

        async def private(identity, profile, sdp, *, channel, worker_turn=None):
            # Audio-only and rendered calls both require an actor relay grant.
            self.assertEqual(worker_turn,{"fixture":"relay"})
            async with channel as (receive, send):
                greeting = await receive()
                self.assertEqual(greeting["type"], "ready")
                await send(dict(type="open", authorization=identity, packet=dict(type="private",
                                                                                session=profile, sdp=sdp, turn=worker_turn)))
                return await receive()

        self.enterContext(patch.object(cloud_ring, "listen", listen))
        self.enterContext(patch.object(cloud_operator_live, "_private", private))
        return done, stop, interactions

    def test_one_connection_carries_voice_and_mail_with_independent_limits(self):
        self.open_work()
        self.message("Which tests passed?")
        done, stop, interactions = self.ring()
        with self.s.connect() as ws:
            proof = client.proof(self.f.agent, self.s.origin, ws.receive_json(), capabilities=("voice","inbox"))
            ws.send_json(proof)
            self.assertEqual(ws.receive_json(), dict(type="ready"))
            ring = ws.receive_json()
            self.assertEqual(ring["type"], "ring")
            ws.send_json(dict(type="voice", id=ring["id"], frame=dict(type="ready", nonce="a"*64)))
            packet=ws.receive_json()["frame"]["packet"]
            self.assertEqual(packet["sdp"], "fake offer")
            self.assertEqual(packet["turn"],{"fixture":"relay"})
            self.s.loop.call_soon_threadsafe(self.s.queue.put_nowait, "chat")
            self.assertIn("Which tests passed?", str(self.read(proof, ws.receive_json())))
            request = wire._request(self.f.agent, "status", {}, "")
            ws.send_json(dict(type="request", id=1, message=request))
            self.assertEqual(ws.receive_json()["status"], 200)
            reply = dict(type="private", id="test", sdp="answer" * 6000, voice_transport="worker_relay")
            ws.send_json(dict(type="voice", id=ring["id"], frame=reply))
            self.assertTrue(done.wait(2))
            self.assertEqual(interactions, [reply])
            ws.send_text(" " * client.REQUEST_FRAME + "{}")
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        self.assertTrue(stop.wait(2))

    def test_disconnect_cancels_pending_voice_and_no_ring_without_consent(self):
        done, stop, interactions = self.ring()
        with self.connect(capabilities=("inbox",)) as (_, hint):
            self.assertEqual(hint(), {"type":"changed","area":"chat"})
        self.assertFalse(stop.is_set())
        with self.s.connect() as ws:
            ws.send_json(client.proof(self.f.agent, self.s.origin, ws.receive_json(), capabilities=("voice",)))
            self.assertEqual(ws.receive_json(), dict(type="ready"))
            self.assertEqual(ws.receive_json()["type"], "ring")
        self.assertTrue(stop.wait(2))
        self.assertFalse(done.is_set() or interactions)

    def test_listener_reconnects_with_bounded_backoff_without_opening_calls(self):
        failures = [ConnectionError()] * 7 + [None]
        async def reconnect():
            send=AsyncMock()
            async with client_ring.Router(send) as router:
                await server._voice(self.f.service, {}, router)
                self.assertFalse(router.exhausted)
                self.assertIsNone(router.current)
                self.assertFalse(router.seen)
                send.assert_not_awaited()
        with patch.object(cloud_ring, "listen", side_effect=failures) as listen, patch.object(
                cloud_operator_live, "_private") as private, patch.object(asyncio, "sleep", AsyncMock()) as pause:
            asyncio.run(reconnect())
        self.assertEqual([c.args[0] for c in pause.await_args_list], [1, 2, 4, 8, 16, 30, 30])
        self.assertEqual(listen.await_count,8)
        self.assertTrue(all(not call.kwargs["stop_after"]() for call in listen.await_args_list))
        private.assert_not_called()
