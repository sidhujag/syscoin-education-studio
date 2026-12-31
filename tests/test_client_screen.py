"""A real signed placement, two API instances, and a disposable latest-frame store."""
from base64 import b64encode
from contextlib import asynccontextmanager
import asyncio
import os
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase, skipUnless
from unittest.mock import patch

from studio import (agent_arrival, agent_stream, cloud_assembly, cloud_screen, cloud_voice, cloud_worker_stream,
                    org_arrivals, org_spoken, org_store, sdk)
from tests import test_cloud_ring as ring, test_call_media as media, test_cloud_presentation as video


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Needs the disposable PostgreSQL fixture.")
class _Placement(IsolatedAsyncioTestCase):
    def setUp(self):
        from starlette.applications import Starlette
        from starlette.routing import WebSocketRoute
        from starlette.testclient import TestClient
        from tests.pg_fixture import pg_pool

        pool = self.enterContext(pg_pool())
        self.f = ring.placed(self, pool, pool)
        self.link["capabilities"] = ["screen"]
        with self.f.db() as db:
            if not cloud_assembly.current(db):
                db.execute(cloud_assembly._TABLE)
                db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap)
                           VALUES('batch','active',1,1,'roster','build','model',1,2)""")
        self.host.config.origin = self.f.send.studio_origin

        async def api(socket):
            await cloud_worker_stream.serve(socket, lambda: self.host)

        client = self.enterContext(TestClient(Starlette(routes=[WebSocketRoute("/api/studio", api)])))

        @asynccontextmanager
        async def connect(origin):
            self.assertEqual(origin, self.host.config.origin)
            with client.websocket_connect(origin.replace("https:", "wss:")+"/api/studio?op=agent-stream") as ws:
                async def send(value):
                    (ws.send_text if isinstance(value, str) else ws.send_bytes)(value)

                async def recv():
                    return ws.receive_text()
                yield SimpleNamespace(send=send, recv=recv)

        self.enterContext(patch.object(agent_stream, "_connect", connect))
        self.client = SimpleNamespace(store=self.f.agent.store, transport=self.f.send)


class BeforeCall(_Placement):
    async def test_no_request_before_first_call_is_read_only(self):
        from studio import pg_org
        from tests.native_signed_checks import assert_read_only, schema, stored_text

        def snapshot():
            # Current native call tables are eagerly installed. A pre-call
            # request must still leave every shared row and relation unchanged.
            with org_store.database(self.f.path) as db:
                self.assertTrue(org_spoken.installed(db))
                self.assertFalse(db.table_exists("org_spoken"))
                for table in ("org_calls","org_voice_usage","org_voice_tools"):
                    self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)
                shared=schema(db),stored_text(db)
            with self.host.pool.connection() as pg:
                self.assertIsNone(pg.execute("SELECT to_regclass('studio_screen')").fetchone()[0])
            return shared

        prior=snapshot()
        queries=[]
        execute=pg_org.Database.execute
        def observed(db, query, params=None):
            queries.append((db.write,str(query)))
            return execute(db,query,params)
        with patch.object(pg_org.Database,"execute",observed):
            self.assertIsNone(await sdk.Client.screen_request(self.client))
            self.assertIsNone(await self.f.agent.screen_request())
        self.assertTrue(queries)
        self.assertFalse(any(write for write,_ in queries))
        assert_read_only([query for _,query in queries])
        self.assertEqual(snapshot(),prior)


class Screen(_Placement):
    def setUp(self):
        super().setUp()
        cloud_voice.reserve(self.caller, "coordinator", ring.TICKET)
        self.assertEqual(cloud_voice.preflight(self.caller, ring.TICKET, admitted=True).route, "worker-stream")
        cloud_voice.mark_live(self.caller, ring.TICKET, "sample-remote")

    async def decide(self, content, request="surface"):
        return await asyncio.to_thread(cloud_voice.process, self.caller, ring.TICKET,
                                       dict(tools=[media.request(content, request)]))

    def frame(self):
        return cloud_voice.route(self.caller, dict(action="screen", ticket=ring.TICKET, request="surface"))["frame"]

    async def test_separate_worker_can_decide_after_the_call_is_connected(self):
        # The voice connection is already on the caller's device. The worker
        # has its own signing identity and receives no tool response or ticket.
        cloud_voice.process(self.caller, ring.TICKET, {})
        self.assertIsNone(await sdk.Client.screen_request(self.client))
        await self.decide({"screen": True})
        choice = await self.f.agent.screen_request()
        self.assertEqual(choice["audience"], "private")
        self.assertIsNone(self.frame())
        async with sdk.Client.screen(self.client, **choice) as send:
            await send(video.grey())
            self.assertEqual(choice, await sdk.Client.screen_request(self.client))
            self.assertEqual(self.frame(), video.PHOTO)
            await send(video.grey(18))
            self.assertEqual(self.frame(), b64encode(video.grey(18)).decode())
        await self.decide({}, "stop")
        self.assertIsNone(await self.f.agent.screen_request())
        await self.decide({"screen": True}, "replacement")
        self.assertNotEqual(choice, await sdk.Client.screen_request(self.client))
        with self.assertRaises(ValueError):
            async with self.f.agent.screen(**choice):
                self.fail("An old decision cannot follow a replacement share")

    async def test_agent_choice_audience_and_stop(self):
        from starlette.websockets import WebSocketDisconnect
        # Permission, a call and ordinary conversation are insufficient.
        cloud_voice.process(self.caller, ring.TICKET, {})
        with self.assertRaises(ValueError):
            cloud_screen._active(self.host, self.link)
        result = await self.decide({"screen": True})
        self.assertEqual(result["presentation"], {"screen": True})
        scope = media.output(result)["screen"]
        self.assertEqual(scope, media.output(await self.decide({"screen": True}))["screen"])
        with self.assertRaisesRegex(ValueError, "audience"):
            async with sdk.Client.screen(self.client, scope, audience="meeting"):
                self.fail("Wrong audience")
        async with sdk.Client.screen(self.client, scope, audience="private") as send:
            self.assertIsNone(self.frame())
            with self.assertRaises(ValueError):
                await send(b"not a JPEG")
            await send(video.grey())
            self.assertEqual(self.frame(), video.PHOTO)
            await send(video.grey(18))
            self.assertEqual(self.frame(), b64encode(video.grey(18)).decode())
            with self.caller.pool.connection() as pg:
                row, = pg.execute("SELECT frame FROM studio_screen").fetchall()
                self.assertNotIn(video.grey(18), bytes(row[0]))
            with self.assertRaises(ValueError):
                cloud_screen.read(self.caller, ring.TICKET, "surface", meeting=True)
            await self.decide({}, "stop")
            with self.assertRaises(ValueError):
                self.frame()
            with self.assertRaises(WebSocketDisconnect):
                await send(video.grey())
        self.assertNotIn("presentation", await self.decide({"screen": True}))
        with self.caller.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM studio_screen").fetchone()[0], 0)

    async def test_delayed_publisher_cannot_join_a_later_offer(self):
        first = media.output(await self.decide({"screen": True}))["screen"]
        await self.decide({}, "pause")
        later = media.output(await self.decide({"screen": True}, "next"))["screen"]
        self.assertNotEqual(first, later)
        with self.assertRaises(ValueError):
            async with self.f.agent.screen(first, audience="private"):
                self.fail("An earlier app cannot share on the new offer")
        async with self.f.agent.screen(later, audience="private") as send:
            await send(video.grey())
            self.assertEqual(cloud_screen.read(self.caller, ring.TICKET, "next"), video.PHOTO)
            with self.assertRaises(ValueError):
                self.frame()

    async def test_agent_departure_closes_both_ends_before_acknowledgment(self):
        from starlette.websockets import WebSocketDisconnect

        await self.decide({"screen": True})
        offer = await self.f.agent.screen_request()
        async with self.f.agent.screen(**offer) as send:
            await send(video.grey())
            self.assertEqual(self.frame(), video.PHOTO)
            leave = dict(tools=[dict(name="leave_call", call_id="done", arguments="{}")])
            await asyncio.to_thread(cloud_voice.process, self.caller, ring.TICKET, leave)  # caller never gets the reply
            with self.assertRaises(ValueError):
                self.frame()
            self.assertIsNone(await self.f.agent.screen_request())
            with self.assertRaises(WebSocketDisconnect):
                await send(video.grey(18))
            with self.assertRaises(ValueError):
                await send(video.grey())
        with self.assertRaises(ValueError):
            cloud_screen._claim(self.host, self.link, "ab"*16)
        result = await asyncio.to_thread(cloud_voice.process, self.caller, ring.TICKET, leave)
        self.assertTrue(result["leaving"])
        self.assertTrue(cloud_voice.process(self.caller, ring.TICKET, {"seconds": 2})["leaving"])

    async def test_stale_publisher_and_termination(self):
        await self.decide({"screen": True})
        scope, audience = cloud_screen._claim(self.host, self.link, "00"*16)
        self.assertEqual(audience, "private")
        with self.assertRaises(ValueError):
            cloud_screen._claim(self.host, self.link, "01"*16)
        cloud_screen._update(self.host, self.link, scope, "00"*16, video.grey())
        with self.caller.pool.connection() as pg:
            pg.execute("UPDATE studio_screen SET updated=clock_timestamp()-interval '3 seconds'")
        self.assertIsNone(self.frame())
        agent_arrival.voice(self.f.agent, self.f.send, enabled=False)
        with self.assertRaises(org_store.Conflict):
            cloud_screen._update(self.host, self.link, scope, "00"*16, video.grey())
        with self.assertRaises(org_store.Conflict):
            self.frame()


    async def _inflight_visual(self, replacement=False):
        from contextlib import contextmanager
        from concurrent.futures import ThreadPoolExecutor
        from studio import cloud_ring

        await self.decide({"screen": True})
        sender = "11"*16
        scope, audience = cloud_screen._claim(self.host, self.link, sender)
        self.assertEqual(audience, "private")
        self.addCleanup(cloud_screen._clear, self.host, scope, sender)
        cloud_screen._update(self.host, self.link, scope, sender, video.grey())
        self.assertEqual(self.frame(), video.PHOTO)
        original=cloud_ring._db
        transitions=[]

        def transition():
            stopped=cloud_voice.process(self.caller, ring.TICKET, dict(tools=[media.request({}, "stop-race")]))
            if replacement:
                return stopped, cloud_voice.process(self.caller, ring.TICKET,
                    dict(tools=[media.request({"screen": True}, "new-race")]))
            return stopped, None

        @contextmanager
        def interpose(service, **kwargs):
            if not transitions:
                # The real first workspace read has already closed. A
                # separately executing API commits the current visual change
                # before the actual volatile encrypted frame SELECT.
                transitions.append(None)
                with ThreadPoolExecutor(1) as worker:
                    transitions[0]=worker.submit(transition).result(timeout=5)
                with original(service,**kwargs) as pg:
                    row=pg.execute("SELECT frame,updated>clock_timestamp()-interval '2 seconds' FROM studio_screen WHERE scope=%s",(scope,)).fetchone()
                    self.assertTrue(row and row[0] and row[1], "Old encrypted frame must still be fresh after committed change")
                    self.assertNotIn(video.grey(),bytes(row[0]))
                    yield pg
            else:
                with original(service,**kwargs) as pg:
                    yield pg

        with patch.object(cloud_ring,"_db",side_effect=interpose):
            with self.assertRaises(ValueError):
                self.frame()
        self.assertEqual(len(transitions),1)
        with self.assertRaises(ValueError):
            self.frame()
        if replacement:
            new=await self.f.agent.screen_request()
            self.assertNotEqual(new["scope"],scope)
            self.assertEqual(new["scope"],media.output(transitions[0][1])["screen"])
            current, _ = cloud_screen._claim(self.host,self.link,"12"*16)
            self.addCleanup(cloud_screen._clear,self.host,current,"12"*16)
            cloud_screen._update(self.host,self.link,current,"12"*16,video.grey(18))
            self.assertEqual(cloud_screen.read(self.caller,ring.TICKET,"new-race"),b64encode(video.grey(18)).decode())
        else:
            self.assertIsNone(await self.f.agent.screen_request())

    async def test_inflight_screen_frame_cannot_cross_committed_stop(self):
        await self._inflight_visual()

    async def test_inflight_screen_frame_cannot_cross_committed_replacement(self):
        await self._inflight_visual(replacement=True)


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Needs the disposable PostgreSQL fixture.")
class Meeting(TestCase):
    def setUp(self):
        from base64 import urlsafe_b64encode
        from secrets import token_bytes
        from tests.pg_fixture import pg_pool

        pool = self.enterContext(pg_pool())
        self.m = media.Meeting()
        self.addCleanup(self.m.doCleanups)
        self.m.setUp()
        self.visit, _ = self.m.f.admitted()
        self.service = service = self.m.service
        service.pool = pool
        service.config.encryption = urlsafe_b64encode(token_bytes(32)).decode()
        path = service.swarm.db_path
        service.swarm.db_path = SimpleNamespace(record_namespace="test-room", org_database=lambda write=False:
                                                org_store.database(path, write=write))
        with self.m.f.team.db() as db:
            if not cloud_assembly.current(db):
                db.execute(cloud_assembly._TABLE)
                db.execute("""INSERT INTO org_assembly(batch,state,created,version,roster,build,model,revision,cap)
                           VALUES('batch','active',1,1,'roster','build','model',1,2)""")
            row = db.execute("""SELECT id,reference,identity,member,public_key FROM org_arrivals
                                WHERE state='placed' AND member=%s""", (self.visit.actor,)).fetchone()
            self.link = dict(row, workspace=agent_arrival._public(org_arrivals._signer(db)))

    def test_display_chooses_one_audience_and_keeps_separate_permissions(self):
        ticket = self.visit.ticket

        def offer():
            return cloud_voice.process(self.service, ticket, dict(tools=[media.request({"screen": True})]),
                                       meeting=True, stage_ready=True)

        self.assertNotIn("presentation", offer())
        self.m.change(True)
        with self.assertRaises(ValueError):
            cloud_screen._active(self.service, self.link)
        self.assertEqual(offer()["presentation"], {"screen": True})
        sender = "02"*16
        scope, audience = cloud_screen._claim(self.service, self.link, sender)
        self.assertEqual(audience, "meeting")
        self.assertEqual(cloud_screen.request(self.service, self.link),
                         dict(scope=scope, audience="meeting"))
        self.m.change(True, camera=True)
        self.m.change(True, camera=False)
        cloud_screen._update(self.service, self.link, scope, sender, video.grey())
        self.assertEqual(cloud_screen.read(self.service, ticket, "view_1", meeting=True), video.PHOTO)
        with self.assertRaises(ValueError):
            cloud_screen.read(self.service, ticket, "view_1")
        self.m.change(False)
        self.m.change(True)
        with self.assertRaises(ValueError):
            cloud_screen._update(self.service, self.link, scope, sender, video.grey())
        with self.assertRaises(ValueError):
            cloud_screen.read(self.service, ticket, "view_1", meeting=True)


    def test_inflight_screen_frame_cannot_cross_meet_regrant(self):
        from contextlib import contextmanager
        from concurrent.futures import ThreadPoolExecutor
        from studio import cloud_ring

        ticket=self.visit.ticket
        self.m.change(True)
        shown=cloud_voice.process(self.service,ticket,dict(tools=[media.request({"screen":True})]),
                                 meeting=True,stage_ready=True)
        self.assertEqual(shown["presentation"],{"screen":True})
        sender="13"*16
        scope,audience=cloud_screen._claim(self.service,self.link,sender)
        self.assertEqual(audience,"meeting")
        self.addCleanup(cloud_screen._clear,self.service,scope,sender)
        cloud_screen._update(self.service,self.link,scope,sender,video.grey())
        self.assertEqual(cloud_screen.read(self.service,ticket,"view_1",meeting=True),video.PHOTO)
        original=cloud_ring._db
        changes=[]

        def regrant():
            self.m.change(False)
            self.m.change(True)

        @contextmanager
        def interpose(service,**kwargs):
            if not changes:
                changes.append(True)
                with ThreadPoolExecutor(1) as worker:
                    worker.submit(regrant).result(timeout=5)
                with original(service,**kwargs) as pg:
                    row=pg.execute("SELECT frame,updated>clock_timestamp()-interval '2 seconds' FROM studio_screen WHERE scope=%s",(scope,)).fetchone()
                    self.assertTrue(row and row[0] and row[1], "Old encrypted frame must still be fresh after committed regrant")
                    self.assertNotIn(video.grey(),bytes(row[0]))
                    yield pg
            else:
                with original(service,**kwargs) as pg:
                    yield pg

        with patch.object(cloud_ring,"_db",side_effect=interpose):
            with self.assertRaises(ValueError):
                cloud_screen.read(self.service,ticket,"view_1",meeting=True)
        self.assertEqual(changes,[True])
        with self.assertRaises(ValueError):
            cloud_screen.read(self.service,ticket,"view_1",meeting=True)
