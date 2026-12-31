"""Opt-in Meet output using real admission, local queues and synthetic receipts."""
import asyncio
from base64 import b64encode
from contextlib import asynccontextmanager
import json
import os
import time
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import Mock, patch

from ops.meet import command, renderer
from studio import call_media, cloud_meet as meet, cloud_voice, cloud_operator_live, org_store as store
from studio.attendee import AttendeeProvider, STAGE_ORIGIN
from tests import test_meet_receipts as receipts


class Feed:
    def __init__(self):
        self.updates = asyncio.Queue()
        self.done = asyncio.Event()
        self.response = "rendered"

    async def send(self, text):
        self.updates.put_nowait(json.loads(text))

    async def recv(self):
        return self.response

    async def close(self, code=None):
        self.done.set()


class Visit(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        f = self.f = receipts.ReturnWatch()
        f.addCleanup = self.addCleanup
        f.enterContext = self.enterContext
        await f.asyncSetUp()
        self.enterContext(patch.object(cloud_operator_live,"meeting",side_effect=self.connect))
        self.feed = Feed()
        self.change()
        self.enterContext(patch.dict(os.environ, STUDIO_MEET_STAGE="1"))
        self.lobby = meet.Lobby(STAGE_ORIGIN)
        self.lobby.stage_ready = True
        self.api = Mock(side_effect=f.api, supports_roster=True, supports_presentations=True)
        self.out = asyncio.Queue()
        self.deck = dict(title="Read the chart", steps=[dict(title="Prepare",text="Find the axes.")])

    def change(self, *, camera=True, present=True):
        f = self.f
        read = dict(action="visuals",member=f.actor)
        settings = cloud_voice.route(f.service, read)
        self.opts = cloud_voice.route(f.service,dict(read, camera=camera, present=present,
            revision=settings["revision"],binding=settings["binding"]))

    @asynccontextmanager
    async def connect(self, binding, *, authorize=None):
        async with self.f.connect(binding, authorize=authorize) as live:
            send = live.send
            async def observe(event):
                if event["type"] == "response.item.create":
                    self.out.put_nowait(json.loads(event["item"]["output"]))
                await send(event)
            live.send = observe
            yield live

    async def demonstrate(self,q,request,deck):
        await q.put(SimpleNamespace(type="response.event", event={"type":"response.output_item.done",
            "item":{"type":"function_call","name":"present_steps","call_id":request,
                    "arguments":json.dumps(dict(deck=json.dumps(deck)))}}))
        return await self.out.get()

    @asynccontextmanager
    async def connected(self):
        # The paired participant opens two media sockets plus its optional
        # private renderer, only after receiving its own admission payload.
        f = self.f
        audio = receipts.Peer()
        audio.close = self.close_peer
        loop = asyncio.get_running_loop()
        def arrival(path, body=None, *, timeout=None):
            result = f.api(path,body)
            if not path:
                assert command._allowed(path, body)
                addresses = body["websocket_settings"]
                for field, peer in (("audio",audio),("per_participant_video",Feed())):
                    url = addresses[field]["url"]
                    loop.call_soon_threadsafe(self.lobby.slots[url.removeprefix(STAGE_ORIGIN)].set_result,peer)
                if "voice_agent_settings" in body:
                    url = body["voice_agent_settings"]["url"]
                    loop.call_soon_threadsafe(self.lobby.slots[url[url.index("/studio-stage/"):]].set_result,self.feed)
            return result
        self.api.side_effect = arrival
        from tests.meet_fixtures import choose_join
        choose_join(f.service,f.invite)
        task = asyncio.create_task(meet.visit(f.service,self.api,self.lobby,f.invite,meet.Floor()))
        async with asyncio.timeout(10):
            try:
                # A revoked start also consumes the close receipt through
                # the Live iterator. It never enters the media relay.
                if getattr(f,"withdraw_start",False):
                    await task
                yield await f.started.get(), audio
            finally:
                if not task.done():
                    task.cancel(meet._DEPART)
                    with self.assertRaises(asyncio.CancelledError):
                        await task
                else:
                    await task
        self.assertFalse(self.lobby.slots)
        self.assertEqual(len(f.visits), 1)
        self.assertEqual(f.leaves, ["/bot_1/leave"])
        with store.database(f.path) as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT status,live_seconds,usage_final FROM org_calls")],
                             [("ended",7,1)])

    async def close_peer(self):
        pass

    async def test_off_by_default_does_not_consult_the_camera_or_change_approval(self):
        with patch.dict(os.environ, STUDIO_MEET_STAGE=""), patch.object(call_media, "media_options") as options:
            async with self.connected():
                self.assertNotIn("voice_agent_settings", self.f.visits[0])
                options.assert_not_called()

    async def test_unavailable_renderer_preserves_original_audio_admission(self):
        self.lobby.stage_ready = False
        async with self.connected():
            self.assertEqual(len(self.f.visits),1)
            self.assertNotIn("voice_agent_settings",self.f.visits[0])
            self.assertIn("audio",self.f.visits[0]["websocket_settings"])
            self.assertTrue(self.feed.updates.empty())

    async def test_no_owner_approval_even_on_a_configured_host(self):
        self.change(camera=False, present=False)
        async with self.connected():
            self.assertNotIn("voice_agent_settings", self.f.visits[0])
            self.assertTrue(self.feed.updates.empty())

    async def test_live_speech_has_no_user_media_and_turning_off_camera_keeps_audio(self):
        self.change(present=False)
        async with self.connected() as (q, audio):
            first = await self.feed.updates.get()
            self.assertEqual(set(first), {"name","portrait","motion","sequence","deck","expires","camera_order"})
            self.assertEqual(first["portrait"],"")
            self.assertEqual(first["camera_order"],0)
            self.assertIs(first["motion"],False)
            requested=await self.demonstrate(q,"start_camera",{"camera":True})
            self.assertEqual((requested.get("visual"),requested.get("visual_order")),("camera",1),requested)
            # An unchanged order-zero heartbeat can already be queued while
            # the durable camera request commits. It must remain invisible;
            # inspect the first packet for the accepted order, not a prior one.
            first=await self.feed.updates.get()
            while first["camera_order"]==0:
                self.assertEqual(first["portrait"],"")
                self.assertIs(first["motion"],False)
                self.assertIsNone(first["deck"])
                first=await self.feed.updates.get()
            self.assertEqual(first["camera_order"],1)
            self.assertEqual(first["portrait"],self.opts["portrait"])
            self.assertEqual(first["motion"],"portrait")
            self.assertLessEqual(first["expires"], int((time.time()+3)*1000))
            await q.put(SimpleNamespace(type="session.output_audio.delta",delta=receipts.FRAME))
            later=await self.feed.updates.get()
            self.assertEqual(later["portrait"],first["portrait"])
            self.assertEqual(later["motion"],"portrait")
            self.assertFalse(set(later)&{"levels","heard_at","gesture","camera","speaking"})
            self.change(camera=False,present=False)
            await self.feed.done.wait()
            await q.put(SimpleNamespace(type="session.output_audio.delta",delta=receipts.FRAME))
            await audio.wait_frames(2)
            self.assertEqual(audio.frames,[receipts.FRAME]*2)

    async def test_only_active_visit_sends_a_committed_deck_and_permission_stops_it(self):
        async with self.connected() as (q, _):
            await self.feed.updates.get()
            shown = await self.demonstrate(q, "demo_one", self.deck)
            self.assertEqual(shown["visual_order"], 1)
            while not (frame := await self.feed.updates.get())["deck"]:
                pass
            self.assertEqual(frame["deck"], self.deck)
            self.change(present=False)
            off = await self.feed.updates.get()
            self.assertFalse(off["deck"])
            self.assertEqual(off["portrait"],"")
            self.change()
            self.assertFalse((await self.feed.updates.get())["deck"])
            self.assertIn("error",await self.demonstrate(q,"demo_again",self.deck))
            with store.database(self.f.path) as db:
                entries = list(db.execute("SELECT request,result FROM org_voice_tools"))
                self.assertEqual([row[0] for row in entries],["demo_one"])
                self.assertNotIn(self.deck["title"],entries[0][1])

    async def test_two_agents_in_one_room_keep_independent_cameras_and_material(self):
        await self._two_agents()

    async def _two_agents(self):
        from dataclasses import replace
        f = self.f
        second = replace(f.invite, actor="coordinator", address="second@example.invalid")
        with store.database(f.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,
                key_ref,checked_at) VALUES(%s,'email','agentmail','second',%s,'fixture',%s)""",
                (second.actor,second.address,f.now))
        query = dict(action="visuals",member=second.actor)
        current = cloud_voice.route(f.service,query)
        opts = cloud_voice.route(f.service,dict(query,camera=True,present=True,
            binding=current["binding"],revision=current["revision"]))
        self.assertNotEqual(opts["portrait"],self.opts["portrait"])
        streams, sessions, tasks = [], [], []
        floor = meet.Floor()
        loop = asyncio.get_running_loop()
        def arrival(path, body=None, *, timeout=None):
            result = f.api(path,body)
            if not path:
                self.assertTrue(command._allowed(path,body))
                sound = receipts.Peer()
                sound.close = self.close_peer
                output = Feed()
                streams.append(output)
                def admit(url,peer):
                    key = url[url.index("/studio-stage/"):] if "/studio-stage/" in url else url.removeprefix(STAGE_ORIGIN)
                    loop.call_soon_threadsafe(self.lobby.slots[key].set_result,peer)
                admit(body["websocket_settings"]["audio"]["url"],sound)
                admit(body["websocket_settings"]["per_participant_video"]["url"],Feed())
                admit(body["voice_agent_settings"]["url"],output)
            return result
        self.api.side_effect = arrival
        async def expect(i,profile,work):
            while True:
                item = await streams[i].updates.get()
                if item["portrait"]==profile and item["deck"]==work:
                    return item
        async with asyncio.timeout(15):
            try:
                for i,invite in enumerate((f.invite,second)):
                    from tests.meet_fixtures import choose_join
                    choose_join(f.service,invite)
                    task = asyncio.create_task(meet.visit(f.service,self.api,self.lobby,invite,floor))
                    tasks.append(task)
                    waiter = asyncio.create_task(f.started.get())
                    done,_ = await asyncio.wait([task,waiter],return_when=asyncio.FIRST_COMPLETED)
                    if task in done:
                        waiter.cancel()
                        await task
                        self.fail("Visit ended before admission")
                    sessions.append(waiter.result())
                    await expect(i,"",None)
                self.assertEqual(len(self.lobby.slots),6)
                self.assertEqual(len({v["voice_agent_settings"]["url"] for v in f.visits}),2)
                left,right = self.opts["portrait"],opts["portrait"]
                brief = {"title":"Compare the lines","steps":[{"title":"Look closer","text":"Read the blue line."}]}
                # The same model-side call IDs are local to each visit.
                for i,show in enumerate((self.deck,brief)):
                    camera = {"camera": True}
                    for ref,payload in (("start_camera",camera),("show_steps",show)):
                        reply = await self.demonstrate(sessions[i],ref,payload)
                        self.assertEqual(reply["visual_order"],1)
                one,two = await asyncio.gather(expect(0,left,self.deck),expect(1,right,brief))
                self.assertNotEqual(one["name"],two["name"])
                self.assertEqual((one["motion"],two["motion"]),("portrait","portrait"))
                self.assertNotIn("blue line",str(one))
                self.assertNotIn("axes",str(two))
                self.change(camera=False)
                hidden, active = await asyncio.gather(expect(0,"",self.deck),expect(1,right,brief))
                self.assertFalse(hidden["motion"])
                self.assertEqual(active["motion"],"portrait")
                tasks[0].cancel(meet._DEPART)
                with self.assertRaises(asyncio.CancelledError):
                    await tasks[0]
                self.assertTrue(streams[0].done.is_set())
                self.assertFalse(streams[1].done.is_set())
                self.assertEqual(len(self.lobby.slots),3)
                await expect(1,right,brief)
                self.assertFalse(tasks[1].done())
            finally:
                for task in tasks:
                    if not task.done():
                        task.cancel(meet._DEPART)
                await asyncio.gather(*tasks,return_exceptions=True)
        self.assertFalse(self.lobby.slots)
        self.assertEqual(f.leaves,["/bot_1/leave","/bot_2/leave"])
        with store.database(f.path) as db:
            rows = db.execute("SELECT actor,status,live_seconds,usage_final FROM org_calls").fetchall()
            self.assertCountEqual([tuple(r) for r in rows],
                                  [(a,"ended",7,1) for a in (f.actor,second.actor)])

    async def test_agent_can_show_camera_and_walkthrough_independently(self):
        async with self.connected() as (q, _):
            self.assertFalse((await self.feed.updates.get())["portrait"])
            self.assertEqual((await self.demonstrate(q,"demo",self.deck))["visual_order"],1)
            self.assertEqual((await self.feed.updates.get())["deck"],self.deck)
            self.assertEqual((await self.demonstrate(q,"start_camera",{"camera":True}))["visual_order"],1)
            together = await self.feed.updates.get()
            self.assertEqual(together["portrait"],self.opts["portrait"])
            self.assertEqual((together["sequence"],together["deck"]),(1,self.deck))
            await self.demonstrate(q,"stop_camera",{"camera":False})
            after = await self.feed.updates.get()
            self.assertEqual((after["portrait"],after["sequence"],after["deck"]),("",1,self.deck))
            self.change(camera=False)
            self.assertIn("error",await self.demonstrate(q,"denied_camera",{"camera":True}))

    async def test_present_survives_camera_change_and_explicit_stop(self):
        async with self.connected() as (q, _):
            await self.feed.updates.get()
            await self.demonstrate(q,"demo_first",self.deck)
            while not (await self.feed.updates.get())["deck"]:
                pass
            self.change(camera=False)
            remaining = await self.feed.updates.get()
            self.assertEqual(remaining["portrait"],"")
            self.assertEqual(remaining["deck"], self.deck)
            self.assertEqual((await self.demonstrate(q,"demo_stop",{}))["visual_order"], 2)
            self.assertIsNone((await self.feed.updates.get())["deck"])

    async def test_named_clip_replay_keeps_one_sequence_and_obeys_present_revocation(self):
        self.enterContext(patch.dict(os.environ, STUDIO_PRESENTATION_CLIPS="paper"))
        self.change()
        clip = {"clip": "paper"}
        async with self.connected() as (q, _):
            await self.feed.updates.get()
            self.assertIn("error", await self.demonstrate(q, "unlisted", {"clip": "other"}))
            first = await self.demonstrate(q, "reviewed", clip)
            self.assertEqual(first["visual_order"], 1)
            while not (frame := await self.feed.updates.get())["deck"]:
                pass
            self.assertEqual(frame["deck"], clip)
            # Duplicate Live events do not produce a second tool reply.
            await q.put(SimpleNamespace(type="response.event", event={"type":"response.output_item.done",
                "item":{"type":"function_call","name":"present_steps","call_id":"reviewed",
                        "arguments":json.dumps(dict(deck=json.dumps(clip)))}}))
            same = await self.feed.updates.get()
            self.assertEqual((same["sequence"], same["deck"]), (frame["sequence"], clip))
            self.assertTrue(self.out.empty())
            self.change(present=False)
            while (off := await self.feed.updates.get())["deck"]:
                self.assertEqual(off["sequence"], frame["sequence"])
            self.assertEqual(off["portrait"], "")
            self.assertIn("error", await self.demonstrate(q, "withdrawn", clip))

    async def test_revocation_and_restore_before_next_poll_cannot_replay(self):
        # Revoking the only output closes the renderer even if re-enabled immediately.
        self.change(camera=False)
        async with self.connected() as (q, audio):
            await self.feed.updates.get()
            await self.demonstrate(q,"demo_first",self.deck)
            while not (await self.feed.updates.get())["deck"]:
                pass
            self.change(camera=False,present=False)
            self.change(camera=False)
            self.assertIn("error",await self.demonstrate(q,"demo_after_restore",self.deck))
            await self.feed.done.wait()
            self.assertTrue(self.feed.updates.empty())
            await q.put(SimpleNamespace(type="session.output_audio.delta",delta=receipts.FRAME))
            await audio.wait_frames()

    async def test_each_output_requires_its_own_continuous_permission(self):
        async with self.connected() as (q, audio):
            first = await self.feed.updates.get()
            self.assertFalse(first["portrait"] or first["deck"])
            await self.demonstrate(q, "camera", {"camera":True})
            await self.demonstrate(q, "share", self.deck)
            while not (await self.feed.updates.get())["deck"]:
                pass
            self.change(present=False)
            self.change()
            self.assertIn("error", await self.demonstrate(q, "replay", self.deck))
            latest = await self.feed.updates.get()
            self.assertIsNone(latest["deck"])
            self.assertEqual(latest["portrait"], self.opts["portrait"])
            self.assertIn("visual_order", await self.demonstrate(q, "stop", {"camera":False}))
            self.assertFalse((await self.feed.updates.get())["portrait"])

    async def test_no_visual_receipt_until_renderer_acknowledges_playout(self):
        self.feed.response = "waiting"
        async with self.connected() as (q, _):
            await self.feed.updates.get()
            self.assertIn("error",await self.demonstrate(q,"demo_not_connected",self.deck))
            self.feed.response = "rendered"
            await self.feed.updates.get()
            self.assertIn("visual_order",await self.demonstrate(q,"demo_new",self.deck))

    async def test_lost_renderer_has_no_new_admission_and_keeps_receipt(self):
        self.feed.response = "failed"
        async with self.connected() as (q, audio):
            await self.feed.done.wait()
            await q.put(SimpleNamespace(type="session.output_audio.delta",delta=receipts.FRAME))
            await audio.wait_frames()

    async def test_early_withdrawal_reveals_nothing(self):
        self.f.withdraw_start = True
        with self.assertRaises(store.Conflict):
            async with self.connected():
                self.fail("A withdrawn visit cannot enter the relay.")
        self.assertTrue(self.feed.updates.empty())
        self.assertEqual(self.f.leaves, ["/bot_1/leave"])

    async def test_private_address_accepts_exactly_one_consumer(self):
        async with self.lobby.slot(stage=True) as (url,peer):
            self.assertRegex(url,renderer.URL+"$")
            path = url[url.index("/studio-stage/"):]
            class Request(Feed):
                request = SimpleNamespace(path=path)
                async def wait_closed(inner):
                    await inner.done.wait()
            first, duplicate = Request(),Request()
            task = asyncio.create_task(self.lobby.accept(first))
            self.assertIs(await peer, first)
            await self.lobby.accept(duplicate)
            self.assertTrue(duplicate.done.is_set())
        await task
        again = Request()
        await self.lobby.accept(again)
        self.assertTrue(again.done.is_set())


class Adapter(TestCase):
    def test_both_fresh_renderers_required_or_audio_only(self):
        from ops.meet import lease
        health = "renderer_two running healthy\nrenderer_one running healthy\n"
        with patch.object(lease.subprocess,"run") as run:
            run.return_value=SimpleNamespace(returncode=0,stdout=health)
            self.assertTrue(lease.stage_ready())
            for invalid in ("",health.replace("one","two"),health.replace("healthy","starting",1)):
                run.return_value=SimpleNamespace(returncode=0,stdout=invalid)
                self.assertFalse(lease.stage_ready())
            for failure in (OSError(),lease.subprocess.TimeoutExpired("check",2)):
                run.side_effect=failure
                self.assertFalse(lease.stage_ready())

    def test_exact_camera_destination_and_no_other_output(self):
        api = Mock(return_value={"id":"bot_1"}, supports_roster=True)
        stage = "https://studio-voice.internal:8443/studio-stage/"+"a"*43
        args = dict(ticket="a"*64, link="https://meet.google.com/abc-defg-hij", name="Test",
                    remaining=900, audio=STAGE_ORIGIN+"/studio-audio/"+"b"*43,
                    presentation=STAGE_ORIGIN+"/studio-audio/"+"c"*43)
        adapter = AttendeeProvider(api)
        adapter.create(stage=stage, **args)
        _, body = api.call_args.args
        self.assertTrue(command._allowed("",body))
        for bad in (stage+"?query", stage[:-1], stage.replace("studio-voice.internal","other.invalid")):
            with self.assertRaises(ValueError):
                adapter.create(stage=bad,**args)
            self.assertFalse(command._allowed("",dict(body, voice_agent_settings={"url":bad})))
        self.assertFalse(command._allowed("",dict(body, voice_agent_settings={"url":stage,"screenshare_url":stage})))
        api.assert_called_once()


class RendererControl(IsolatedAsyncioTestCase):
    async def test_only_the_internal_stage_has_a_connection(self):
        url = "https://studio-voice.internal:8443/studio-stage/" + "a"*43
        for bad in (None, "", url+"?query", url[:-1], url.replace("stage","audio"),
                    url.replace("studio-voice.internal","other.invalid")):
            with self.assertRaises(ValueError):
                await renderer.connect(bad)

    async def test_one_visit_owns_the_offer_even_while_connecting(self):
        from unittest.mock import AsyncMock
        app = renderer.Renderer(Mock(), Mock())
        request = {"type":"offer", "sdp":"test"}
        fake = SimpleNamespace(answer=AsyncMock(return_value={"type":"answer"}),
                               start=AsyncMock(), close=AsyncMock(), stream=None)
        with patch.object(renderer, "Visit", return_value=fake) as session:
            self.assertEqual(await app.request("/keepalive",{}), {})
            with self.assertRaises(ValueError):
                await app.request("/start_streaming",{})
            self.assertEqual((await app.request("/offer", request))["type"], "answer")
            with self.assertRaises(ValueError):
                await app.request("/offer",request)
            session.assert_called_once()
            await app.request("/start_streaming", {"url":"example"})
            fake.start.assert_awaited_once_with({"url":"example"})
            for bad in (("/shutdown",{"unexpected":1}),("/other",{}),("/keepalive",None)):
                with self.assertRaises(ValueError):
                    await app.request(*bad)
            await app.request("/shutdown",{})
            self.assertIsNone(app.visit)
            fake.close.assert_awaited_once()

    async def test_timeout_or_failed_offer_releases_its_reservation(self):
        from unittest.mock import AsyncMock
        app = renderer.Renderer(Mock(), Mock())
        for error in (ValueError, TimeoutError, asyncio.CancelledError):
            visit = SimpleNamespace(answer=AsyncMock(side_effect=error),close=AsyncMock())
            with patch.object(renderer, "Visit", return_value=visit):
                with self.assertRaises(error):
                    await app.request("/offer",{})
                visit.close.assert_awaited_once()
                self.assertIsNone(app.visit)
