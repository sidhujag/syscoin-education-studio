"""The real ASGI endpoint, placed slot and signed mail. Only LISTEN is simulated."""
import asyncio
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from itertools import count
from unittest import TestCase
from unittest.mock import patch

from starlette.websockets import WebSocketDisconnect

from studio import agent_arrival as wire, agent_arrival_mail as mail, client_stream as client
from studio import cloud_assembly, cloud_updates, cloud_worker_stream as server, org_store as store
from studio.agent import Agent
from tests import test_independent_founder as founder
from tests.test_agent_arrival import PROFILE
from tests.independent_fixtures import place


class Stream(TestCase):
    def setUp(self):
        f = self.f = founder.Independent()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.agent = f.agent
        self.origin = wire.https(f.service.config.origin).studio_origin
        self.url = self.origin.replace("https:", "wss:") + "/api/studio?op=agent-stream"

        def send(packet):
            return f.send(packet)
        send.studio_origin = self.origin
        self.http = send
        wire.join(self.agent, f.invite(), PROFILE, self.http)
        self.members = []
        self.enterContext(patch.object(cloud_updates, "listen", self.listen))

    @asynccontextmanager
    async def listen(self, service, member):
        self.assertIs(service, self.f.service)
        self.members.append(member)
        self.queue = asyncio.Queue()
        self.loop = asyncio.get_running_loop()
        try:
            yield self.queue
        finally:
            self.members.remove(member)

    def connect(self, **kwargs):
        # The shared fixture now has a real authenticated owner cookie.
        # Workers must use the separate cookie-free signed ASGI client.
        return self.f.agent_http.websocket_connect(kwargs.pop("url", self.url), **kwargs)

    @contextmanager
    def ready(self):
        with self.connect() as ws:
            proof = client.proof(self.agent, self.origin, ws.receive_json())
            ws.send_text(client.encode(proof))
            self.assertEqual(client.decode(ws.receive_text()), {"type": "ready"})
            self.assertEqual(self.members, [proof["member"]])
            yield ws

    def serials(self):
        with self.agent.store() as db, self.f.db() as shared:
            link=wire._link(db)
            serial=shared.execute("SELECT serial FROM org_arrivals WHERE reference=%s",
                                  (link["reference"],)).fetchone()[0]
            return link["serial"],serial

    def test_bidirectional_signed_mail_and_hints(self):
        f = self.f
        before = self.serials()
        f.api(dict(action="access", enabled=True, goal="Check builds", preview=f.api()["access"]["preview"]))
        with self.ready() as ws:
            self.assertEqual(self.serials(), before)
            ids = count(1)

            def send(message):
                number = next(ids)
                ws.send_text(client.encode(dict(type="request", id=number, message=message)))
                reply = client.decode(ws.receive_text())
                data = reply.pop("data")
                self.assertEqual(reply, dict(type="reply", id=number, status=200))
                return data
            send.studio_origin = self.origin
            f.owner("message", member_id="coordinator", body="Which builds passed?")
            for area in ("chat", "work", "all"):
                self.loop.call_soon_threadsafe(self.queue.put_nowait, area)
                self.assertEqual(ws.receive_json(), dict(type="changed", area=area))
            self.assertEqual(before, self.serials())
            message, = mail.poll(self.agent, send)["result"]["messages"]
            self.assertEqual(message["body"], "Which builds passed?")
            mail.deliver(self.agent, message["id"], "Build one passed.", send)
            self.assertEqual(mail.poll(self.agent, self.http)["result"]["messages"], [])
            self.assertEqual(wire.call(self.agent, "status", {}, send)["state"], "placed")
            # Status signs a new local request without advancing the server serial.
            self.assertEqual(self.serials(), (before[0] + 4, before[1] + 3))
            ws.send_json({"type": "ping"})
            self.assertEqual(ws.receive_json(), {"type": "pong"})
        self.assertFalse(self.members)
        f.service.swarm.org_api_request.assert_not_called()

    def test_read_only_snapshot_matches_slot_and_pause_epoch(self):
        link = client.snapshot(self.agent)
        with self.agent.store() as db:
            self.assertEqual(client.snapshot_from_db(db, self.origin.removesuffix(":443")), link)
        with self.assertRaises(ValueError):
            client.snapshot(self.agent, "https://other.invalid")
        self.agent.pause()
        with self.assertRaises(ValueError):
            client.snapshot(self.agent)
        self.agent.resume()
        self.assertNotEqual(link, client.snapshot(self.agent))
        other = Agent.create(self.f.root / "other", "Una")
        with self.assertRaises(ValueError):
            client.snapshot(other)

    def test_challenge_is_signed_and_proof_cannot_be_replayed(self):
        before = self.serials()
        link = client.snapshot(self.agent)
        with self.connect() as ws:
            challenge = ws.receive_json()
            for key, value in (("nonce", "a"*32), ("workspace", "b"*64), ("origin", "https://other.invalid:443")):
                with self.assertRaises(ValueError):
                    client.proof_from_snapshot(link, dict(challenge, **{key: value}))
            proof = client.proof_from_snapshot(link, challenge)
            ws.send_json(proof)
            self.assertEqual(ws.receive_json(), {"type": "ready"})
        with self.connect() as ws:
            self.assertNotEqual(ws.receive_json()["nonce"], challenge["nonce"])
            ws.send_json(proof)
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()
        self.assertEqual(before, self.serials())

    def test_proof_requires_current_placement_and_original_key(self):
        link = client.snapshot(self.agent)
        key = wire.Ed25519PrivateKey.generate()
        for change in (dict(id=link.id + 1), dict(reference="f"*32), dict(member="other"),
                       dict(identity="e"*32), dict(_key=key, public_key=wire._public(key))):
            with self.subTest(field=next(iter(change))), self.connect() as ws:
                ws.send_json(client.proof_from_snapshot(replace(link, **change), ws.receive_json()))
                with self.assertRaises(WebSocketDisconnect):
                    ws.receive_json()
        self.assertFalse(self.members)

    def test_origin_and_cookie_boundaries(self):
        # The real authenticated owner portal client is not a worker socket.
        with self.assertRaises(WebSocketDisconnect) as closed:
            with self.f.http.websocket_connect(self.url):
                self.fail("owner session cookie crossed the worker boundary")
        self.assertEqual(closed.exception.code,1008)
        for options in (dict(headers={"origin": self.origin}), dict(headers={"cookie": "session=unused"}),
                        dict(headers={"authorization": "none"}), dict(headers={"host": "other.invalid"}),
                        dict(url=self.url + "&code=unused"), dict(url=self.url.replace("wss:", "ws:"))):
            with self.subTest(options=options), self.assertRaises(WebSocketDisconnect):
                with self.connect(**options):
                    self.fail("unexpected connection")
        self.f.service.config.alias = "https://alias.invalid"
        with self.connect(url="wss://alias.invalid/api/studio?op=agent-stream") as ws:
            with self.assertRaises(ValueError):
                client.proof(self.agent, self.origin, ws.receive_json())

    def staff(self):
        f = self.f
        team = f.api()
        f.api(dict(action="access", enabled=True, goal="Review builds", preview=team["access"]["preview"]))
        code = f.api(dict(action="invite", batch=team["batch"]))["invitation"]
        self.agent = Agent.create(f.root / "staff", "Una")
        wire.join(self.agent, code, dict(PROFILE, name="Una"), self.http)
        with self.assertRaises(ValueError):
            client.snapshot(self.agent)
        offer = wire.call(f.agent, "placement", dict(action="preview"), self.http)["result"]
        applicant, = offer["packet"]["applications"]
        action = dict(action="apply", operation="placement", stamp=offer["stamp"], grant=offer["grant"],
                      plan=dict(placements=[place(applicant["application"])]))
        wire.call(f.agent, "placement", action, self.http)
        return wire.call(self.agent, "status", {}, self.http)["member"]

    def test_retirement_blocks_next_hint(self):
        member = self.staff()
        with self.ready() as ws:
            with self.f.db(True) as db:
                store.retire(db, self.f.now, store.member(db, member), "Finished.", False, owner=True)
            self.loop.call_soon_threadsafe(self.queue.put_nowait, "chat")
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()

    def test_departure_on_another_connection_blocks_next_request(self):
        self.staff()
        with self.ready() as ws:
            prior = wire._request(self.agent, "status", {}, "")
            wire.call(self.agent, "leave", {}, self.http)
            ws.send_json(dict(type="request", id=1, message=prior))
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()

    def test_request_is_not_authorized_by_socket(self):
        with self.ready() as ws:
            request = wire._request(self.agent, "poll", {}, "")
            before = self.serials()
            other = Agent.create(self.f.root / "other", "Una")
            code = self.f.api(dict(action="invite", batch=self.f.api()["batch"]))["invitation"]
            welcome = wire._request(other, "join", dict(PROFILE, name="Una"), code, self.origin)
            def unrelated():
                with self.f.db() as db:
                    return tuple(db.execute("SELECT * FROM org_arrivals WHERE reference=%s",
                                            (welcome["reference"],)).fetchone())
            invited=unrelated()
            with self.f.db() as db:
                state,serial,identity=db.execute("SELECT state,serial,identity FROM org_arrivals WHERE reference=%s",
                                                 (welcome["reference"],)).fetchone()
                self.assertEqual((state,serial,identity),("invited",0,""))
            with patch.object(cloud_assembly, "exchange") as dispatch:
                for n, invalid in enumerate((welcome, dict(request, action="welcome"),
                                             dict(request, identity="3"*32)), 1):
                    ws.send_json(dict(type="request", id=n, message=invalid))
                    reply = ws.receive_json()
                    self.assertEqual(reply["status"],403)
                    self.assertNotIn("code",reply["data"])
                dispatch.assert_not_called()
            for n, msg in enumerate((dict(request, nonce="0"*32), request, request), 4):
                ws.send_json(dict(type="request", id=n, message=msg))
                reply = ws.receive_json()
                self.assertEqual(reply["status"],{4:403,5:200,6:409}[n])
                if n==6:
                    self.assertEqual(reply["data"]["code"],wire.STALE_SEQUENCE)
                elif n==4:
                    self.assertNotIn("code",reply["data"])
            self.assertEqual(self.serials(), (before[0], before[0]))
            self.assertEqual(unrelated(),invited)
            ws.send_json(dict(type="request", id=6, message=request))
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()

    def test_invalid_frames_and_safe_integer_ids_close_without_dispatch(self):
        invalid = ['{"type":"ping","type":"ping"}', '{"type":"ping","n":NaN}', "null",
                   " " * client.REQUEST_FRAME + "{}"]
        invalid += [client.encode(dict(type="request", id=value, message={}))
                    for value in (0, -1, True, 1.5, 2**53)]
        for raw in invalid:
            with self.subTest(raw=raw[:64]), self.ready() as ws, patch.object(cloud_assembly, "exchange") as dispatch:
                ws.send_text(raw)
                with self.assertRaises(WebSocketDisconnect):
                    ws.receive_json()
                dispatch.assert_not_called()

    def test_listener_loss_is_not_a_ready_or_data_event(self):
        @asynccontextmanager
        async def broken(service, member):
            if opening:
                raise ConnectionError
            yield self

        async def get():
            raise ConnectionError

        self.get = get
        for opening in (True, False):
            with patch.object(cloud_updates, "listen", broken), self.connect() as ws:
                ws.send_json(client.proof(self.agent, self.origin, ws.receive_json()))
                if not opening:
                    self.assertEqual(ws.receive_json(), {"type": "ready"})
                with self.assertRaises(WebSocketDisconnect) as closed:
                    ws.receive_json()
                self.assertEqual(closed.exception.code, 1013)

    def test_leave_while_subscribing_never_readies_an_old_seat(self):
        self.staff()

        @asynccontextmanager
        async def departed(service, member):
            signed = wire._request(self.agent, "leave", {}, "")
            result = cloud_assembly.exchange(service, signed)
            self.assertEqual(result["state"], "left")
            yield asyncio.Queue()

        with patch.object(cloud_updates, "listen", departed), self.connect() as ws:
            ws.send_json(client.proof(self.agent, self.origin, ws.receive_json()))
            with self.assertRaises(WebSocketDisconnect) as closed:
                ws.receive_json()
            self.assertEqual(closed.exception.code, 1008)

    def test_signed_departure_gets_terminal_reply_then_disconnect(self):
        self.staff()
        with self.ready() as ws:
            request = wire._request(self.agent, "leave", {}, "")
            ws.send_json(dict(type="request", id=1, message=request))
            reply = ws.receive_json()
            self.assertEqual(reply["status"], 200)
            self.assertEqual(wire._exchange(request, lambda _: reply["data"])["state"], "left")
            with self.assertRaises(WebSocketDisconnect):
                ws.receive_json()

    def test_heartbeat_requires_pong(self):
        with patch.object(server, "_PING_INTERVAL", .02), patch.object(server, "_PONG_TIMEOUT", .02):
            with self.ready() as ws:
                self.assertEqual(ws.receive_json(), {"type": "ping"})
                with self.assertRaises(WebSocketDisconnect):
                    ws.receive_json()
