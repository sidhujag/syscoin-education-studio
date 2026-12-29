"""Private setup across two Studio instances. No Live provider, hosts or media."""
import asyncio
from base64 import urlsafe_b64encode
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from importlib.util import find_spec
import os
from secrets import token_bytes
from threading import local
import time
from types import SimpleNamespace as Item
from unittest import IsolatedAsyncioTestCase, skipUnless
from unittest.mock import AsyncMock, patch

from studio import agent_arrival as wire, cloud_operator_live as live, cloud_ring as ring
from studio import cloud_updates, cloud_voice, org_arrivals, org_store


TICKET = "call_" + 24*"a"
OFFER = "v=0\r\nm=audio 9\r\na=private-offer"
ANSWER = "v=0\r\nm=audio 8\r\na=private-answer"
SOURCES = {"17":"b"*64}


def result():
    return Item(session=Item(id="opaque-session"),transport=Item(type="webrtc",sdp=ANSWER),
                owner_sources=SOURCES)


def placed(test, one, two):
    from studio import agent_cloud, agent_inference
    from studio.agent import Agent
    from tests.test_agent_arrival import PROFILE
    from tests.agent_fixture import operator_directory
    from tests.test_peer_placement import Placement
    from tests.test_agent_hiring import PARENT, ORIGIN
    test.enterContext(patch.object(Placement.exchange,"studio_origin",wire.https(ORIGIN).studio_origin,create=True))
    f = Placement()
    test.addCleanup(f.doCleanups)
    token = f.workspace()
    f.fleet = agent_cloud.Fleet(operator_directory(test), token_bytes(32))
    f.agent = Agent.create(f.fleet.slot(PARENT), "Aster Venn")
    reply = wire.join(f.agent, token, dict(PROFILE,name="Aster Venn"), f.exchange)
    test.assertEqual(reply["member"], "coordinator")
    f.share(True)
    with f.agent.store(write=True) as db:
        agent_inference.grant(db,f.agent.actor,route="llama:test",private=True)
        agent_inference.prefer(db,f.agent.actor,route="llama:test",now=f.now)
    f.send=f.exchange
    f.service.config.deployment="test-build"
    test.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
    test.assertTrue(wire.voice(f.agent,f.send,enabled=True,worker=True)["enabled"])
    path=f.path
    key = urlsafe_b64encode(token_bytes(32)).decode()
    def service(pool):
        return Item(swarm=Item(db_path=path,org_deployment="test-build",model_provider=None,
                            org_index=Item(query=lambda text:None)),pool=pool,
                    config=Item(encryption=key,deployment="test-build",model=""),
                    vault=Item(metadata=lambda:dict(configured=False,revision=0)))
    test.caller, test.host = service(one), service(two)
    with f.db() as db:
        row = db.execute("""SELECT id,reference,identity,member,public_key FROM org_arrivals
                        WHERE state='placed'""").fetchone()
        test.link = dict(row,workspace=wire._public(org_arrivals._signer(db)),capabilities=["voice"])
    return f


def setup(test, one, two):
    f = placed(test, one, two)
    test.profile,_ = cloud_voice.reserve(test.caller,"coordinator",TICKET)
    test.identity = cloud_voice.preflight(test.caller,TICKET,admitted=True)
    test.assertEqual(test.identity.route,"worker-stream")
    return f


class NativeHints:
    """Real native ring rows, with controlled loss of the post-commit hints."""
    def __init__(self,pool):
        self.pool=pool
        self.local=local()
        self.observers, self.hints = {}, []
        self.loop = asyncio.get_running_loop()
        self.queued = asyncio.Event()
        self.drop = False
        self.original_publish=cloud_updates.publish

    @contextmanager
    def connection(self):
        self.local.outgoing=[]
        try:
            with self.pool.connection() as pg:
                yield pg
            for address in self.local.outgoing:
                self.loop.call_soon_threadsafe(self._emit,address)
        finally:
            del self.local.outgoing

    def row(self):
        with self.pool.connection() as pg:
            return pg.execute("SELECT ticket,target,attempt,state,deadline,packet FROM studio_live_ring").fetchone()

    @asynccontextmanager
    async def listen(self,service,member):
        inbox = asyncio.Queue()
        self.observers.setdefault(member,set()).add(inbox)
        try:
            yield inbox
        finally:
            self.observers[member].remove(inbox)

    def publish(self, pg, namespace, owner, members):
        self.hints.append((namespace,owner,members))
        if hasattr(self.local,"outgoing"):
            self.local.outgoing.extend(members)
        else:
            self.original_publish(pg,namespace,owner,members)

    def _emit(self, address):
        self.queued.set()
        if not self.drop:
            for q in self.observers.get(address,()):
                q.put_nowait("all")


async def bounded_renewal(test,pool):
    """Real signed ticket claims and receipts under the current authenticated stream."""
    from studio import client_ring as codec,client_stream,cloud_worker_stream
    calls=[]
    sent=[]
    media_release=asyncio.Event()
    current_ticket=TICKET
    def committed(ticket):
        with pool.connection() as db:
            return db.execute("SELECT state FROM studio_live_ring WHERE ticket=%s",(ring._ticket(test.caller,ticket),)).fetchone()
    async def answer(read,write):
        calls.append(current_ticket)
        if current_ticket==TICKET:
            await write(dict(type="error",status="refused"))
            return
        await write(dict(type="ready",nonce="a"*64))
        initial=await read()
        test.assertEqual(initial["type"],"open")
        test.assertTrue(initial["authorization"])
        await write(dict(type="dispatch",nonce="b"*64))
        dispatch=await read()
        test.assertEqual(dispatch["type"],"dispatch")
        test.assertTrue(dispatch["authorization"])
        await write(dict(type="private",id="next-session",sdp=ANSWER,voice_transport="worker_relay"))
        await media_release.wait()

    @asynccontextmanager
    async def pair():
        async def outbound(frame):
            sent.append(frame)
            if frame.get("type")=="renew":
                state=await asyncio.to_thread(committed,current_ticket)
                test.assertIn(state[0],("answered","closed"))
            worker.message(codec.decode(codec.encode(frame)))
        async def inbound(frame):
            server.message(codec.decode(codec.encode(frame),limit=client_stream.REQUEST_FRAME))
            await asyncio.sleep(0)
        async with codec.Router(outbound) as server,codec.Router(inbound,answer) as worker:
            task=asyncio.create_task(cloud_worker_stream._voice(test.host,test.link,server))
            try:
                yield server,worker,task
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    # The true 1,024-ID bound is separately exercised with every actual
    # ring. One here exercises the durable post-claim retirement edge.
    with patch.object(codec,"_MAX_RINGS",1):
        async with pair() as (server,worker,listener):
            with test.assertRaises(live.Refused):
                await asyncio.wait_for(ring.request(test.identity,test.profile,OFFER),5)
            await asyncio.wait_for(listener,5)
            await asyncio.wait_for(worker.drained.wait(),2)
            test.assertTrue(server.exhausted)
            test.assertEqual(await asyncio.to_thread(committed,TICKET),("closed",))
            test.assertEqual([f["type"] for f in sent].count("renew"),1)
            test.assertEqual(calls,[TICKET])
        cloud_voice.end(test.caller,TICKET,failed=True)
        current_ticket="call_"+24*"b"
        profile,_=cloud_voice.reserve(test.caller,"coordinator",current_ticket)
        identity=cloud_voice.preflight(test.caller,current_ticket,admitted=True)
        from tests.test_agent_call import turn
        async with pair() as (server,worker,listener):
            reply=await asyncio.wait_for(ring.request(identity,profile,OFFER,worker_turn=turn(current_ticket)),5)
            test.assertEqual(reply.session.id,"next-session")
            await asyncio.wait_for(listener,5)
            test.assertEqual([f["type"] for f in sent].count("renew"),2)
            test.assertEqual(calls,[TICKET,current_ticket])
            test.assertFalse(worker.drained.is_set())
            media_release.set()
            await asyncio.wait_for(worker.drained.wait(),2)
            test.assertEqual(await asyncio.to_thread(committed,current_ticket),("closed",))


@skipUnless(find_spec("psycopg") and find_spec("cryptography"), "Install the cloud dependencies.")
class Handoff(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from tests.pg_fixture import pg_pool
        self.pool = pool = NativeHints(self.enterContext(pg_pool(shared=True)))
        self.enterContext(patch.object(cloud_updates,"listen",pool.listen))
        self.enterContext(patch.object(cloud_updates,"publish",pool.publish))
        self.enterContext(patch.object(ring,"_WAIT",.6))
        self.enterContext(patch.object(ring,"_CALL",2))
        self.f = setup(self,pool,pool)
        # The ordinary join and consent already committed their public owner/seat hints.
        # Inspect only subsequent private ring publication.
        pool.hints.clear()
        self.server = AsyncMock(return_value=result())
        self.tasks = []
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks,return_exceptions=True)

    def launch(self, coro):
        task = asyncio.create_task(coro)
        self.tasks.append(task)
        return task

    def listen(self, **changes):
        return self.launch(ring.listen(self.host,dict(self.link,**changes),self.server))

    def call(self):
        return self.launch(ring.request(self.identity,self.profile,OFFER))

    async def ready(self):
        task = self.call()
        await asyncio.wait_for(self.pool.queued.wait(),2)
        return task

    def retired(self):
        self.assertEqual(self.pool.row()[1:],(None,None,"closed",None,None))

    async def ambiguous(self, task):
        with self.assertRaises(RuntimeError) as caught:
            await asyncio.wait_for(task,4)
        self.assertNotIsInstance(caught.exception,live.Refused)
        self.assertEqual(str(caught.exception),ring._UNAVAILABLE)

    async def test_bounded_stream_renews_after_durable_receipt_and_actual_media(self):
        await bounded_renewal(self,self.pool)

    async def test_renewal_send_failure_ends_broken_connection_after_durable_receipt(self):
        from studio import client_ring as codec,cloud_worker_stream
        frames=asyncio.Queue()
        calls=[]
        ready=asyncio.Event()
        class Socket:
            async def send_text(socket,raw):
                frame=codec.decode(raw)
                if frame=={"type":"ready"}:
                    ready.set()
                elif frame=={"type":"renew"}:
                    raise ConnectionError("Synthetic failed renewal transport.")
                else:
                    worker.message(frame)
            async def receive(socket):
                return {"type":"websocket.receive","text":await frames.get()}
        async def inbound(frame):
            await frames.put(codec.encode(frame))
        async def answer(read,write):
            calls.append(True)
            await write(dict(type="error",status="refused"))
        with patch.object(codec,"_MAX_RINGS",1):
            async with codec.Router(inbound,answer) as worker:
                stream=self.launch(cloud_worker_stream._run(Socket(),self.host,self.link,asyncio.Queue()))
                await asyncio.wait_for(ready.wait(),2)
                with self.assertRaises(live.Refused):
                    await asyncio.wait_for(self.call(),4)
                with self.assertRaisesRegex(ConnectionError,"failed renewal transport"):
                    await asyncio.wait_for(stream,2)
                self.retired()
                self.assertEqual(calls,[True])

    async def test_exhausted_listener_with_failed_terminal_write_never_retries_ticket(self):
        from studio import client_ring as codec,cloud_worker_stream
        calls=[]
        frames=[]
        async def answer(read,write):
            calls.append(True)
            await write(dict(type="error",status="refused"))
        async def outbound(frame):
            frames.append(frame)
            worker.message(frame)
        async def inbound(frame):
            server.message(frame)
            await asyncio.sleep(0)
        with patch.object(codec,"_MAX_RINGS",1),patch.object(ring,"_CALL",.2), \
                patch.object(ring,"_finish",side_effect=OSError("Synthetic receipt commit lost.")) as finish:
            async with codec.Router(outbound) as server,codec.Router(inbound,answer) as worker:
                listener=self.launch(cloud_worker_stream._voice(self.host,self.link,server))
                await self.ambiguous(self.call())
                await asyncio.wait_for(listener,2)
                await asyncio.wait_for(worker.drained.wait(),2)
                self.assertEqual(calls,[True])
                self.assertEqual([f["type"] for f in frames].count("renew"),1)
                self.assertEqual(finish.call_count,1)
                self.retired()
                await self.ambiguous(self.call())
                self.assertEqual(calls,[True])

    async def test_signed_dispatch_after_handoff(self):
        from contextlib import nullcontext, asynccontextmanager
        from unittest.mock import Mock
        from studio import agent_call, agent_cloud, agent_inference, agent_live_sdk, client_live
        from studio import client_ring as codec, client_stream, cloud_worker_stream
        from tests import test_agent_hiring as hire, test_agent_model_pool as pool
        terms = dict(hire.PAID,provider_managed=True)
        del terms["budget_micros"]
        f = self.f
        import json
        from studio import agent_hiring
        self.enterContext(patch.dict(os.environ,dict(zip(pool.NAMES,pool.VALUES)),
                                     AGENT_MODEL_POOLS=pool.config()))
        config=f.root/"team.json"
        config.write_text(json.dumps(dict(hire.PRIVATE,voice=True,live_route=pool.MODEL,
                                          voice_socket=True,grants=[terms])))
        cfg=agent_hiring.config(config)
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,private=True,**cfg.grants[0])
        self.enterContext(patch.object(agent_cloud,"deployment",return_value=nullcontext(f.fleet)))
        self.enterContext(patch.object(agent_live_sdk,"_append_context",new_callable=AsyncMock))
        from tests.test_agent_call import Calls, turn, OFFER as relay_offer, ANSWER as relay_answer
        Calls.provider(self)
        self.sdk.create.return_value.session.id="opaque-session"
        receive = agent_call.receiver(None,pool.MODEL)
        snapshot = client_stream.snapshot(f.agent)
        async def respond(read,write):
            await receive(hire.PARENT,snapshot,read,write)
        async def outbound(frame):
            worker.message(codec.decode(codec.encode(frame)))
        async def inbound(frame):
            server.message(codec.decode(codec.encode(frame),limit=client_stream.REQUEST_FRAME))
        async with codec.Router(outbound) as server, codec.Router(inbound, respond) as worker:
            listener = self.launch(cloud_worker_stream._voice(self.host,self.link,server))
            reply = await self.launch(ring.request(self.identity,self.profile,relay_offer,worker_turn=turn(TICKET)))
            self.assertEqual(reply.transport.sdp,relay_answer)
            self.sdk.create.assert_called_once()
            cloud_voice.mark_live(self.caller,TICKET,reply.session.id)
            self.retired()
            listener.cancel()
            await asyncio.gather(listener, return_exceptions=True)

    async def test_worker_transport_only_crosses_exact_encrypted_claim(self):
        transport=dict(ticket=TICKET,relay={"ip":"8.8.8.8"},
                       ice=dict(username="opaque-worker-user",credential="opaque-worker-password"),expires=1800000200)
        task=self.launch(ring.request(self.identity,self.profile,OFFER,worker_turn=transport))
        await asyncio.wait_for(self.pool.queued.wait(),2)
        self.assertNotIn("opaque-worker-user",repr((self.pool.row(),self.pool.hints)))
        self.assertNotIn("opaque-worker-password",repr((self.pool.row(),self.pool.hints)))
        self.listen()
        result=await task
        self.server.assert_awaited_once_with(self.identity,self.profile,OFFER,worker_turn=transport)
        self.assertNotIn("opaque-worker-password",repr(result))
        self.retired()

    async def test_encrypted_pending_then_two_sockets_and_duplicate_request(self):
        task = await self.ready()
        self.assertEqual(self.pool.row()[3],"waiting")
        for secret in (TICKET,OFFER,"coordinator",self.link["public_key"],"gpt-live"):
            self.assertNotIn(secret,repr((self.pool.row(),self.pool.hints)))
        self.listen()
        self.listen()
        reply = await task
        self.assertEqual((reply.session.id,reply.transport.sdp,reply.owner_sources),
                         ("opaque-session",ANSWER,SOURCES))
        bound,profile,sdp = self.server.await_args.args
        self.assertIs(bound.service,self.host)
        self.assertEqual((bound,profile,sdp),(self.identity,self.profile,OFFER))
        self.retired()
        await self.ambiguous(self.call())
        self.server.assert_awaited_once()

    async def test_claim_exclusivity_and_no_database_connection_held_during_setup(self):
        started, release = asyncio.Event(), asyncio.Event()
        async def pause(*args):
            started.set()
            await release.wait()
            return result()
        self.server.side_effect = pause
        self.listen()
        task = self.call()
        await asyncio.wait_for(started.wait(),2)
        row = await asyncio.wait_for(asyncio.to_thread(self.pool.row),1)
        self.assertEqual(row[3::2],("claimed",None))
        self.listen()
        await self.ambiguous(self.call())
        release.set()
        self.assertEqual((await task).transport.sdp,ANSWER)
        self.server.assert_awaited_once()
        self.retired()

    async def test_offline_timeout_and_other_signers_cannot_claim(self):
        for field in ("member","workspace","public_key","reference","identity","id"):
            self.listen(**{field:42 if field=="id" else "another"})
        with self.assertRaises(live.Refused):
            await self.call()
        self.listen()
        await self.ambiguous(self.call())
        self.server.assert_not_called()
        self.retired()

    async def test_changed_deployment_cannot_claim(self):
        self.host.config.deployment = "changed"
        self.listen()
        with self.assertRaises(live.Refused):
            await self.call()
        self.server.assert_not_called()
        self.retired()

    async def test_withdrawal_after_submission_and_before_callback(self):
        task = await self.ready()
        wire.voice(self.f.agent,self.f.send,enabled=False,worker=True)
        self.listen()
        with self.assertRaises(live.Refused):
            await task
        self.server.assert_not_called()
        self.retired()

    async def test_withdrawal_after_possible_creation_is_not_a_refusal(self):
        async def close(*args):
            cloud_voice.end(self.caller,TICKET)
            return result()
        self.server.side_effect = close
        self.listen()
        await self.ambiguous(self.call())
        self.server.assert_awaited_once()
        self.retired()

    async def test_operator_refusal_is_distinct_from_a_lost_response(self):
        self.server.side_effect = live.Refused("no dispatch")
        self.listen()
        with self.assertRaises(live.Refused):
            await self.call()
        self.server.assert_awaited_once()
        self.retired()

    async def test_lost_response_remains_unknown_even_after_reconnect(self):
        self.server.side_effect = TimeoutError("private details")
        self.listen()
        await self.ambiguous(self.call())
        self.listen()
        await self.ambiguous(self.call())
        self.server.assert_awaited_once()
        self.retired()

    async def test_ciphertext_change_prevents_offer_exposure(self):
        task = await self.ready()
        with self.pool.connection() as pg:
            pg.execute("UPDATE studio_live_ring SET packet=%s", (b"invalid",))
        self.listen()
        with self.assertRaises(live.Refused):
            await task
        self.server.assert_not_called()
        self.retired()

    async def test_lost_notifications_still_read_the_single_bound_result(self):
        self.pool.drop = True
        task = await self.ready()
        self.listen()  # Initial read after subscribing, no queued hint.
        for _ in range(100):
            if self.pool.row()[3]=="answered":
                break
            await asyncio.sleep(.003)
        self.assertEqual(self.pool.row()[3],"answered")
        for secret in (ANSWER,"opaque-session",SOURCES["17"]):
            self.assertNotIn(secret,repr((self.pool.row(),self.pool.hints)))
        self.assertEqual((await task).transport.sdp,ANSWER)
        self.server.assert_awaited_once()
        self.retired()

    async def test_caller_cancel_before_claim_removes_offer(self):
        task = await self.ready()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.listen()
        await self.ambiguous(self.call())
        self.server.assert_not_called()
        self.retired()

    async def test_caller_cancel_during_dispatch_stops_waiting_peer(self):
        started, stopped = asyncio.Event(), asyncio.Event()
        async def wait(*args):
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        self.server.side_effect = wait
        self.listen()
        task = self.call()
        await asyncio.wait_for(started.wait(),2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        await asyncio.wait_for(stopped.wait(),2)
        self.server.assert_awaited_once()
        self.retired()

    async def test_lost_insert_ack_cannot_leave_an_unclaimed_packet(self):
        submit = ring._submit
        def lost(*args):
            submit(*args)
            raise TimeoutError("ambiguous commit")
        with patch.object(ring,"_submit",side_effect=lost):
            await self.ambiguous(self.call())
        self.listen()
        await self.ambiguous(self.call())
        self.server.assert_not_called()
        self.retired()

    async def test_listener_cancel_after_claim_never_reassigns_it(self):
        started = asyncio.Event()
        async def pause(*args):
            started.set()
            await asyncio.Event().wait()
        self.server.side_effect = pause
        listener = self.listen()
        task = self.call()
        await asyncio.wait_for(started.wait(),2)
        self.listen()
        listener.cancel()
        await self.ambiguous(task)
        self.server.assert_awaited_once()
        self.retired()

    async def test_claim_expiry_does_not_rearm_the_ticket(self):
        async def pause(*args):
            await asyncio.Event().wait()
        self.server.side_effect = pause
        with patch.object(ring,"_CALL",.2):
            self.listen()
            await self.ambiguous(self.call())
        self.listen()
        await self.ambiguous(self.call())
        self.server.assert_awaited_once()
        self.retired()

    async def test_invalid_reply_and_unapproved_routes(self):
        with self.assertRaises(ValueError):
            await self.listen(capabilities=[])
        for change in (dict(route="ssh"),dict(pin=(1,101)),dict(channel="Meet")):
            with self.assertRaises(live.Refused):
                await ring.request(replace(self.identity,**change),self.profile,OFFER)
        self.server.return_value.session.id = " "
        self.listen()
        await self.ambiguous(self.call())
        self.server.assert_awaited_once()
        self.retired()


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Needs the disposable PostgreSQL fixture.")
class Postgres(IsolatedAsyncioTestCase):
    async def test_bounded_stream_renews_after_durable_receipt_and_actual_media(self):
        from tests.pg_fixture import pg_pool
        from studio.pg_store import Pool
        with pg_pool(shared=True) as one:
            with one.connection() as pg:
                schema=pg.execute("SELECT current_schema()").fetchone()[0]
            two=Pool(one.fixture_dsn,schema=schema,shared=True)
            try:
                setup(self,one,two)
                await bounded_renewal(self,one)
            finally:
                two.close()

    async def test_private_ring_cross_instance_one_claim_and_wipe(self):
        from tests.pg_fixture import pg_pool
        from studio.pg_store import Pool
        with pg_pool(shared=True) as one:
            with one.connection() as pg:
                schema = pg.execute("SELECT current_schema()").fetchone()[0]
            two = Pool(one.fixture_dsn,schema=schema,shared=True)
            try:
                setup(self,one,two)
                serve = AsyncMock(return_value=result())
                workers = [asyncio.create_task(ring.listen(self.host,self.link,serve)) for _ in range(2)]
                try:
                    reply = await asyncio.wait_for(ring.request(self.identity,self.profile,OFFER),10)
                    self.assertEqual((reply.session.id,reply.transport.sdp),("opaque-session",ANSWER))
                    serve.assert_awaited_once()
                    with one.connection() as pg:
                        self.assertEqual(pg.execute("""SELECT target,attempt,deadline,packet,state
                            FROM studio_live_ring""").fetchall(),[(None,None,None,None,"closed")])
                finally:
                    for task in workers:
                        task.cancel()
                    await asyncio.gather(*workers,return_exceptions=True)
            finally:
                two.close()
