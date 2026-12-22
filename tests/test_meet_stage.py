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
from studio import call_media, cloud_meet as meet, cloud_voice, org_store as store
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
        f.enterContext = self.enterContext
        await f.asyncSetUp()
        self.enterContext(patch.dict(os.environ,STUDIO_MOTION_PORTRAITS="p01,p02,p03,p04"))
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
    async def connect(self, key):
        async with self.f.connect(key) as live:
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
        task = asyncio.create_task(meet.visit(f.service,self.api,self.lobby,f.invite,meet.Floor(),
                                            connect=self.connect))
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
            self.assertEqual(set(first), {"name","portrait","motion","speaking","sequence","deck","expires","camera_order"})
            self.assertEqual(first["portrait"],"")
            await self.demonstrate(q,"start_camera",{"camera":True})
            first=await self.feed.updates.get()
            self.assertEqual(first["portrait"],self.opts["portrait"])
            self.assertFalse(first["speaking"])
            self.assertLessEqual(first["expires"], int((time.time()+3)*1000))
            await q.put(SimpleNamespace(type="session.output_audio.delta",delta=receipts.FRAME))
            self.assertTrue((await self.feed.updates.get())["speaking"])
            self.change(camera=False,present=False)
            await self.feed.done.wait()
            await q.put(SimpleNamespace(type="session.output_audio.delta",delta=receipts.FRAME))
            await audio.wait_frames(2)
            self.assertEqual(audio.frames,[receipts.FRAME]*2)

    def test_playout_uses_the_current_sound_at_different_volumes(self):
        from math import pi, sin
        from struct import pack

        pose = meet.cloud_meet_stage.speech_pose
        self.assertEqual(pose(b""), 0)
        self.assertEqual(pose(bytes(2400)), 0)
        # Two simultaneous tones approximate three different vowel sounds.
        for want, low, high, mix in ((1,260,910,.33), (2,260,2420,.28), (3,750,1450,.44)):
            for gain in (1400,9200):
                samples = (sin(2*pi*low*i/24000) + mix*sin(2*pi*high*i/24000) for i in range(1200))
                pcm = pack("<1200h", *(round(s*gain) for s in samples))
                self.assertEqual(pose(pcm), want)
                self.assertEqual(pose(bytes(2400)), 0)

    def test_refreshes_keep_the_time_of_the_participants_turn(self):
        stage = meet.cloud_meet_stage.Stage(None,None,None)
        stage.visible = stage.articulated = True
        elapsed = 0
        clock = SimpleNamespace(monotonic=lambda:10+elapsed, time=lambda:200+elapsed)
        with patch.object(meet.cloud_meet_stage,"time",clock):
            self.assertEqual(stage._heard_at(),0)
            stage.listening()
            for elapsed in (.5, 1, 3):
                self.assertEqual(stage._heard_at(),200000)
            stage.listening()
            self.assertEqual(stage._heard_at(),203000)
            stage.show_camera(False,"stop")
            self.assertEqual(stage._heard_at(),0)

    def test_each_visible_camera_notices_a_turn_once_and_clears_it_on_stop(self):
        left, right = [meet.cloud_meet_stage.Stage(None,None,None) for _ in range(2)]
        clock = SimpleNamespace(monotonic=lambda:10)
        with patch.object(meet.cloud_meet_stage,"time",clock):
            for stage in (left,right):
                stage.listening()
                self.assertEqual(stage.attending_until,0)
                stage.camera = stage.articulated = stage.visible = True
                stage.ack_until = 20
            left.listening()
            self.assertTrue(left.changed.is_set())
            self.assertEqual(right.attending_until,0)
            left.changed.clear()
            clock.monotonic = lambda:10.5
            left.listening()
            self.assertFalse(left.changed.is_set())
            self.assertGreater(left.attending_until,11.8)
            clock.monotonic = lambda:12
            left.listening()
            self.assertTrue(left.changed.is_set())
            right.listening()
            until = left.attending_until
            left.show_camera(True,"gesture",2)
            self.assertEqual(left.attending_until,until)
            self.assertTrue(left.articulated)
            left.show_camera(False,"only-left")
            self.assertEqual(left.attending_until,0)
            self.assertGreater(right.attending_until,12)
            right.stop()
            self.assertEqual(right.attending_until,0)

    def test_pcm_uses_the_queue_not_the_quiet_tail_and_never_replays_on_stop(self):
        stage = meet.cloud_meet_stage.Stage(None, None, None)
        clock = SimpleNamespace(monotonic=lambda:10, time=lambda:100)
        frame = b"".join(value.to_bytes(2,"little",signed=True)*1200
                         for value in (327, -328, 1638, -1639, 4587, -4588))
        with patch.object(meet.cloud_meet_stage,"time",clock):
            stage.played(10.48,frame)
            self.assertFalse(stage.levels)
            stage.camera = stage.articulated = stage.visible = True
            stage.ack_until = 20
            stage.played(10.48,frame)
            stage.show_camera(True,"cue",3)
            self.assertEqual(stage.gesture,3)
            stage.played(10.78,frame)
            levels = stage._upcoming(103)
            self.assertEqual(levels[:7],[[100000+i*50,n] for i,n in enumerate([0,1,1,2,2,3,0])])
            self.assertTrue(all(at<=100500 for at,_ in levels))
            self.assertEqual(stage._upcoming(100.12),levels[:3])
            stage.stop()
            stage.played(11.08,frame)
            self.assertFalse(stage.levels)

    async def test_only_played_audio_drives_levels_under_the_same_authorized_lease(self):
        def sheet(key):
            return {"portrait":key,"articulation":f"/motion/{key}-articulation.webm"}
        with patch.object(call_media,"motion",side_effect=sheet):
            self.change()
            async with self.connected() as (q, audio):
                self.assertFalse((await self.feed.updates.get())["motion"])
                await self.demonstrate(q,"start_camera",{"camera":True})
                first = await self.feed.updates.get()
                self.assertEqual((first["motion"], first["levels"]), ("articulation", []))
                # Four 50 ms slices plus a burst queued ahead of playout.
                frame = b"".join(value.to_bytes(2,"little",signed=True)*1200
                                 for value in (0, -400, 1800, -5100))
                chunk = b64encode(frame).decode()
                for _ in range(7):
                    await q.put(SimpleNamespace(type="session.output_audio.delta",delta=chunk))
                packet = await self.feed.updates.get()
                self.assertEqual(set(packet), set(first))
                self.assertTrue(packet["levels"])
                self.assertTrue(all(at<packet["expires"] and 0<=level<=3 for at,level in packet["levels"]))
                later = await self.feed.updates.get()
                self.assertEqual(later["expires"],packet["expires"])
                self.assertLessEqual(len(later["levels"]),13)
                # Camera ticks and audio deliveries have independent clocks.
                await audio.wait_frames(7)
                self.assertLess(time.time()*1000, packet["expires"])
                self.assertEqual(audio.frames,[chunk]*7)
                self.change(camera=False)
                while (off := await self.feed.updates.get())["portrait"]:
                    self.assertLessEqual(len(off["levels"]),13)
                self.assertNotIn("levels",off)
                self.assertFalse(off["motion"])
                self.assertNotIn("levels",await self.feed.updates.get())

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

    async def test_gestures_follow_separate_cameras_during_concurrent_presentations(self):
        with patch.dict(os.environ,STUDIO_ARTICULATED_PORTRAITS="p01,p02,p03,p04"):
            self.change()
            await self._two_agents(("glance","focus"))

    async def _two_agents(self, gestures=()):
        from dataclasses import replace
        f = self.f
        second = replace(f.invite, actor="coordinator", address="second@example.invalid")
        with store.database(f.path,write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,
                key_ref,checked_at) VALUES(?,'email','agentmail','second',?,'fixture',?)""",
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
                    task = asyncio.create_task(meet.visit(f.service,self.api,self.lobby,invite,
                                                          floor, connect=self.connect))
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
                    if gestures:
                        camera["gesture"] = gestures[i]
                    for ref,payload in (("start_camera",camera),("show_steps",show)):
                        reply = await self.demonstrate(sessions[i],ref,payload)
                        self.assertEqual(reply["visual_order"],1)
                one,two = await asyncio.gather(expect(0,left,self.deck),expect(1,right,brief))
                self.assertNotEqual(one["name"],two["name"])
                self.assertEqual((one.get("gesture"),two.get("gesture")), (2,6) if gestures else (None,None))
                self.assertNotIn("blue line",str(one))
                self.assertNotIn("axes",str(two))
                self.change(camera=False)
                hidden, active = await asyncio.gather(expect(0,"",self.deck),expect(1,right,brief))
                self.assertNotIn("gesture",hidden)
                self.assertEqual(active.get("gesture"),6 if gestures else None)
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
