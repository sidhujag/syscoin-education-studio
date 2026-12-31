"""Two ends of one authenticated stream, without sockets, audio or provider calls."""
import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import client_live, client_ring as ring, client_stream as mail, cloud_operator_live as live


READY = dict(type="ready", nonce="a"*64)
DECLINE = dict(type="error", status="refused")
OFFER = dict(type="private", session={}, sdp="v=0",turn={"ticket":"fixture"})
ANSWER = dict(type="private", id="test", sdp="v=0", voice_transport="worker_relay")


class Signalling(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only")))
        await self.enterAsyncContext(asyncio.timeout(4))

    async def pair(self, handler):
        self.sent = []
        async def outbound(frame):
            self.sent.append(frame)
            worker.message(ring.decode(ring.encode(frame)))
        async def inbound(frame):
            server.message(ring.decode(ring.encode(frame), limit=mail.REQUEST_FRAME))
            await asyncio.sleep(0)  # Reader can run before the sender drains.
        server = await self.enterAsyncContext(ring.Router(outbound))
        worker = await self.enterAsyncContext(ring.Router(inbound, handler))
        return server, worker

    async def test_private_stream_and_simultaneous_mail(self):
        observed = []
        async def worker(read, write):
            await write(READY)
            observed.append(await read())
            for frame in (dict(type="dispatch", nonce="b"*64),
                          dict(type="background", nonce="c"*64)):
                await write(frame)
                observed.append(await read())
            await write(ANSWER)
        server, client = await self.pair(worker)
        with patch.object(live, "_signed", return_value={"signed":True}):
            async with server.open() as (read, write):
                self.assertEqual(await read(), READY)
                self.assertFalse(client.message(dict(type="changed", area="chat")))
                self.assertFalse(server.message(dict(type="request", id=1, message={})))
                stream = live._Stream(None, read, write, READY["nonce"], None)
                await stream.send(OFFER)
                await stream.confirm(OFFER, await read())
                self.assertEqual(await read(), ANSWER)
        self.assertEqual([v["type"] for v in observed], ["open", "dispatch", "background"])
        self.assertEqual(observed[0]["packet"], OFFER)
        self.assertEqual(sum(v["type"] == "ring" for v in self.sent), 1)

    async def test_optional_visuals_are_negotiated_before_one_signed_offer(self):
        received = []
        async def answer(read, write):
            await write(READY if not received else dict(READY, displays=True))
            received.append((await read())["packet"]["session"])
            await write(dict(type="dispatch",nonce="c"*64))
            await read()
            await write(ANSWER)
        server, _ = await self.pair(answer)
        identity = SimpleNamespace(route=live.WORKER)
        with patch.object(live, "_signed", return_value={"signed":True}):
            for _ in range(2):
                responses = dict(tools=[],instructions="normal")
                profile = dict(instructions="normal",delegation=dict(responses=responses),
                               _display=dict(camera=True))
                result = await live._private(identity, profile, "v=0", channel=server.open(),worker_turn=OFFER["turn"])
                self.assertEqual(result.session.id, "test")
        self.assertEqual(len(received),2)
        for session in received:
            self.assertNotIn("_display",session)
        self.assertEqual(received[0]["instructions"], "normal")
        self.assertEqual(received[0]["delegation"]["responses"]["tools"], [])
        self.assertEqual([t["name"] for t in received[1]["delegation"]["responses"]["tools"]],
                         ["present_steps"])
        self.assertIn("present_steps",received[1]["instructions"])
        for bad in (False,1,{},None):
            with self.assertRaises(ValueError):
                ring._check(dict(READY,displays=bad), True)

    async def test_refusal_is_terminal_and_old_ids_never_dispatch_again(self):
        calls = []
        async def decline(read, write):
            calls.append(True)
            await write(DECLINE)
        server, client = await self.pair(decline)
        async with server.open() as (read, write):
            old = self.sent[0]
            self.assertTrue(client.message(old))
            self.assertEqual(await read(), DECLINE)
            with self.assertRaises(ConnectionError):
                await read()
        self.assertTrue(client.message(old))
        self.assertFalse(server.message({"type":"pong"}))
        async with server.open() as (read, write):
            self.assertNotEqual(self.sent[-1]["id"], old["id"])
            self.assertTrue(server.message(dict(type="voice", id=old["id"], frame=ANSWER)))
            self.assertEqual(await read(), DECLINE)
        self.assertEqual(len(calls), 2)

    async def test_lifetime_ceiling_never_evicts_seen_ids_and_renewal_waits_for_media(self):
        calls=[]
        media_release=asyncio.Event()
        async def handle(read,write):
            calls.append(True)
            if len(calls)==1024:
                await write(ANSWER)
                await media_release.wait()
            else:
                await write(DECLINE)
        server,worker=await self.pair(handle)
        for _ in range(1023):
            async with server.open() as (read,write):
                self.assertEqual(await read(),DECLINE)
            await asyncio.sleep(0)
        async with server.open() as (read,write):
            self.assertEqual(await read(),ANSWER)
        self.assertTrue(server.exhausted)
        self.assertTrue(worker.exhausted)
        old=self.sent[0]
        with self.assertRaises(ConnectionError):
            async with server.open(): self.fail("No new dispatch on exhausted stream.")
        self.assertTrue(worker.message(old))  # Old ring has never re-dispatched.
        self.assertEqual(len(calls),1024)
        self.assertFalse(worker.drained.is_set())
        with self.assertRaises(ValueError):
            worker.message(dict(type="renew",id=old["id"]))
        with self.assertRaises(ValueError):
            server.message(dict(type="renew"))
        self.assertTrue(worker.message(dict(type="renew")))
        self.assertFalse(worker.drained.is_set())
        self.assertFalse(worker.message(dict(type="changed",area="chat")))
        self.assertEqual(len(worker.tasks),1)
        media_release.set()
        await asyncio.wait_for(worker.drained.wait(),1)
        self.assertEqual(len(worker.seen),1024)
        self.assertFalse(worker.tasks)
        self.assertIsNone(worker.current)

    async def test_gateway_distinguishes_decline_from_lost_result(self):
        calls = []
        async def respond(read, write):
            if not calls:
                calls.append("refused")
                await write(DECLINE)
                return
            await write(READY)
            calls.append((await read())["type"])
            await write(dict(type="dispatch",nonce="c"*64))
            calls.append((await read())["type"])
            # Stop without sending a result. No second attempt is authorized.
        server, _ = await self.pair(respond)
        identity = SimpleNamespace(route=live.WORKER)
        with patch.object(live, "_signed", return_value={"signed":True}):
            with self.assertRaises(live.Refused):
                await live._private(identity, {}, "v=0", channel=server.open(),worker_turn=OFFER["turn"])
            with self.assertRaises(RuntimeError) as error:
                await live._private(identity, {}, "v=0", channel=server.open(),worker_turn=OFFER["turn"])
            self.assertNotIsInstance(error.exception, live.Refused)
        self.assertEqual(calls, ["refused", "open", "dispatch"])

    async def test_busy_and_caller_cancellation_release_the_handler(self):
        stopped = asyncio.Event()
        async def wait(read, write):
            try:
                await write(READY)
                await read()
            finally:
                stopped.set()
        server, client = await self.pair(wait)
        with self.assertRaises(asyncio.CancelledError):
            async with server.open() as (read, write):
                self.assertEqual(await read(), READY)
                with self.assertRaises(ConnectionError):
                    async with server.open():
                        self.fail("A second call must not dispatch")
                raise asyncio.CancelledError
        await stopped.wait()
        self.assertEqual([f["type"] for f in self.sent], ["ring", "voice"])
        self.assertIsNone(client.current)
        with self.assertRaises(ConnectionError):
            await write(dict(type="open", authorization={}, packet=OFFER))

    async def test_worker_error_after_open_is_not_a_known_refusal(self):
        async def fail(read, write):
            await write(READY)
            await read()
            raise RuntimeError("private detail")
        server, _ = await self.pair(fail)
        async with server.open() as (read, write):
            await read()
            await write(dict(type="open", authorization={}, packet=OFFER))
            with self.assertRaises(ConnectionError) as error:
                await read()
            self.assertNotIn("private detail", str(error.exception))

    async def test_router_exit_wakes_reader_and_joins_child(self):
        async def blocked(read, write):
            await write(READY)
            await asyncio.Event().wait()
        server, client = await self.pair(blocked)
        async with server.open() as (read, write):
            await read()
            waiter = asyncio.create_task(read())
            await asyncio.sleep(0)
            await client.__aexit__(None,None,None)
            with self.assertRaises(ConnectionError):
                await waiter
            self.assertFalse(client.tasks)

    async def test_timeout_closes_only_the_negotiation(self):
        async def blocked(read, write):
            await asyncio.Event().wait()
        server, client = await self.pair(blocked)
        with patch.object(ring, "_TIMEOUT", .02), self.assertRaises((TimeoutError, ConnectionError)):
            async with server.open() as (read, _):
                await read()
        self.assertIsNone(server.current)
        self.assertIsNone(client.current)
        self.assertFalse(client.message(dict(type="ping")))

    async def test_reject_wrong_direction_shape_unsupported_media_and_unbounded_queues(self):
        async def blocked(read, write):
            await asyncio.Event().wait()
        server, client = await self.pair(blocked)
        with self.assertRaises(ValueError):
            ring._check({k:v for k,v in ANSWER.items() if k!="voice_transport"},True)
        for packet,worker in ((dict(type="recall",ids=[4]),True),
                              (dict(type="recall",authorization=None),False),
                              (dict(ANSWER,sources=[4]),True)):
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                ring._check(packet,worker)
        for bad in (dict(type="ring", id="A"*32), dict(type="ring", id="d"*32, extra=True),
                    dict(type="voice", id=2, frame=READY)):
            with self.assertRaises(ValueError):
                client.message(bad)
        async with server.open() as (read, write):
            for bad in (READY, dict(type="open", authorization={}, packet={"type":"session.start"}),
                        dict(type="open",authorization={},packet={k:v for k,v in OFFER.items() if k!="turn"}),
                        dict(type="session.input_audio.append", audio="data")):
                with self.assertRaises(ValueError):
                    await write(bad)
            frame = dict(type="voice", id=self.sent[0]["id"], frame=READY)
            with self.assertRaises(ValueError):
                client.message(frame)
            server.message(frame)
            server.message(frame)
            with self.assertRaises(ValueError):
                server.message(frame)

    async def test_voice_size_allowance_never_applies_to_ordinary_messages(self):
        self.assertLessEqual(ring.LIMIT, client_live.MAX_FRAME)
        data = "界"*100000
        large = dict(type="voice", id="f"*32, frame=dict(ANSWER, sdp="v=0"+data))
        self.assertEqual(ring.decode(ring.encode(large),limit=mail.REQUEST_FRAME), large)
        with self.assertRaises(ValueError):
            ring.encode(dict(type="reply", body=data))
        with self.assertRaises(ValueError):
            ring.decode(mail.encode(dict(type="request", body="x"*mail.REQUEST_FRAME)),limit=mail.REQUEST_FRAME)
        with self.assertRaises(ValueError):
            ring.encode(dict(large, frame=dict(ANSWER,sdp=data*8)))
        with self.assertRaises(ValueError):
            ring.decode('{"type":"voice","type":"reply"}')
