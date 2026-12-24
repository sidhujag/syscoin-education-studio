"""Worker-funded avatar paths with signed consent and local audio only."""
import asyncio
from contextlib import asynccontextmanager
from importlib.util import find_spec
import json
import os
import time
import unittest
from unittest.mock import patch

from studio import agent_anam, agent_arrival, agent_live_sdk, agent_store, call_media, agent_anam_account, agent_live
from studio import client_live, cloud_meet, cloud_meet_stage, cloud_operator_live, cloud_voice, org_appearance, org_arrivals, org_store
from tests.anam_local import MEDIA, Session, text_client, tool, until
from tests.test_agent_anam import AVAILABLE


@unittest.skipUnless(AVAILABLE and find_spec("agents"), "Install the optional call dependencies")
class SignedMedia(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from tests.test_agent_live import Live
        self.worker = Live()
        self.addCleanup(self.worker.doCleanups)
        self.worker.setUp()
        member = self.worker.record()["member"]
        # Real calls use the accepted signed appearance. This transport
        # fixture isolates its exact public profile without legacy host maps.
        self.enterContext(patch.object(org_appearance,"persona",return_value=MEDIA))
        self.enterContext(patch.dict(os.environ,ANAM_API_KEY="unused-host-global-synthetic"))
        self.anam_key="synthetic-unique-worker-anam-key"
        agent_anam_account.configure(self.worker.agent,"renderer","test-org",value=self.anam_key,media=MEDIA)
        self.peer = Session()
        self.requests, self.responses, self.external = [], [[tool()],["I hear you."]], []
        client = await self.enterAsyncContext(text_client(self.responses, self.requests))

        @asynccontextmanager
        async def connect(key, media, *, account, speaker=None):
            self.assertEqual((key,media),(self.grant.api_key,MEDIA))
            self.assertEqual(account.key,self.anam_key)
            self.assertEqual(account.organization,"test-org")
            self.live = agent_anam.Conversation(client, self.peer.client, media, speaker=speaker,
                                    duration=lambda sid: 7 if sid==self.peer.session_id else None)
            try:
                yield self.live
            finally:
                await self.live.close()

        self.enterContext(patch.object(agent_anam, "connect", connect))
        self.commands, self.events = asyncio.Queue(), asyncio.Queue()
        self.member = member

    async def open(self, offer=None, *, change=False, lost=False, performance=None, make_turn=None,
                   altered=None):
        shared = offer is None
        with self.worker.f.db() as db:
            config = cloud_voice.setup(db, org_store.member(db,self.member), self.worker.now,
                                       "placeholder", shared=shared, screen=not shared)
        if performance is not None:
            config["performance"]=performance
        call_media.offer(config,camera=True,worker=True)
        packet = dict(type="session.start" if shared else "private",session=config)
        from secrets import token_hex
        ticket=token_hex(18)
        if offer:
            packet["sdp"] = offer
            from tests.test_client_turn import DATA
            expiry=int(time.time())+120
            turn=dict(ticket=ticket,relay=DATA,ice=dict(urls=DATA["urls"],
                username=f"{expiry}:studio:"+"a"*32,credential="a"*27+"="),expires=expiry)
            if make_turn is not None:
                turn=make_turn(turn)
            if turn is not None:
                packet["turn"]=turn
        record=self.worker.record(channel="Meet" if shared else "Studio call",ticket=ticket,content=agent_store.digest(packet))
        self.grant=agent_live.reserve(self.worker.f.fleet,self.worker.cfg,record,packet=packet)
        if change:
            # A changed sealed renderer binding must invalidate the signed
            # call, even if the old public pair is still shown in Studio.
            agent_anam_account.configure(self.worker.agent,"renderer","test-org",value="synthetic-replacement-anam-key",replace=True,media=MEDIA)
        await self.commands.put(altered(packet) if altered is not None else packet)

        async def send(data):
            if data["type"] in ("dispatch","background"):
                purpose = client_live.DISPATCH if data["type"]=="dispatch" else client_live.BACKGROUND
                with self.worker.f.db() as db:
                    proof = agent_arrival._signed(org_arrivals._signer(db),purpose,
                        dict(binding=agent_store.digest(self.grant._record),nonce=data["nonce"]))
                await self.commands.put(dict(type=data["type"],authorization=proof))
            else:
                if lost and data["type"]=="session.started":
                    raise ConnectionError("Opening reply lost")
                self.external.append(data)
                await self.events.put(data)

        self.pump = asyncio.create_task(agent_live_sdk.run(self.grant, self.commands.get, send))
        self.addAsyncCleanup(self.stop,self.pump)
        return await asyncio.wait_for(self.events.get(),5)

    async def stop(self, task):
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)

    async def ledger(self):
        await asyncio.wait_for(self.pump,5)
        call, = self.worker.rows()
        charge, = self.worker.rows("agent_model_runs")
        self.assertEqual((call["state"],call["final"],call["seconds"]),("ended",1,7))
        self.assertEqual((charge["state"],charge["dispatches"]),("completed",1))
        self.assertEqual(call["model"],client_live.media_id(MEDIA))
        self.assertEqual(len(self.worker.rows("agent_live_responses")),len(self.requests))
        self.assertTrue(all(req["model"]==self.grant.model for req in self.requests))
        self.assertNotIn(self.grant.api_key,str(self.external))
        self.assertNotIn(self.anam_key,str(self.external))
        self.peer.client.connect_async.assert_awaited_once()

    async def test_lost_starting_reply_settles_the_original_session(self):
        self.assertEqual(await self.open(lost=True),dict(type="error",status="unknown"))
        await self.ledger()
        self.peer.client.close.assert_awaited_once()

    async def test_local_expression_reaches_the_performer_without_sharing_private_notes(self):
        self.worker.agent.memory(enabled=True,profile="Quiet lavender reflections.")
        mood = dict(feeling="distressed", minutes_ago=1, weight=.98)
        with patch("studio.agent_memory.recent_mood", return_value=mood):
            self.assertEqual((await self.open())["type"],"session.started")
        persona = self.peer.client.get_persona_config().to_dict()
        self.assertEqual(persona["directorNotes"],{"presetStyle":"distressed"})
        self.assertIn("distressed",self.live.config["instructions"])
        self.assertNotIn("lavender",str(self.live.config))
        self.assertNotIn("lavender",str(persona))
        await self.commands.put(dict(type="session.close"))
        await self.ledger()
        self.assertNotIn("distressed",str(self.external))

    async def test_worker_performance_and_mood_share_only_public_direction_in_live_session(self):
        mood=dict(feeling="curious",minutes_ago=1,weight=.98)
        style=dict(speaking="Bright and relaxed",listening="Attentive, gentle nods",expressivity=.6)
        self.worker.agent.memory(enabled=True,profile="Quiet lavender reflections.")
        with patch("studio.agent_memory.performance",return_value=style),patch("studio.agent_memory.recent_mood",return_value=mood):
            remote=dict(speaking="Unapproved remote direction",listening="",expressivity=.9)
            self.assertEqual((await self.open(performance=remote))["type"],"session.started")
        result=self.peer.client.get_persona_config().to_dict()
        self.assertEqual(result["directorNotes"],dict(customStylePrompt="Bright and relaxed. Current mood: curious",
            customIdlingStylePrompt="Attentive, gentle nods",expressivity=.6))
        self.assertNotIn("lavender",str(result))
        self.assertNotIn("lavender",str(self.external))
        self.assertNotIn("Bright and relaxed",str(self.external))
        await self.commands.put(dict(type="session.close"))
        await self.ledger()

    async def test_worker_never_uses_remote_performance_without_local_choice(self):
        remote=dict(speaking="Unapproved remote direction",listening="",expressivity=.9)
        with patch("studio.agent_memory.performance",return_value=None):
            self.assertEqual((await self.open(performance=remote))["type"],"session.started")
        self.assertNotIn("directorNotes",self.peer.client.get_persona_config().to_dict())
        self.assertNotIn("performance",self.live.config)
        await self.commands.put(dict(type="session.close"))
        await self.ledger()

    async def test_disabling_memory_during_confirmation_drops_the_style(self):
        from studio import agent_live, agent_memory
        self.worker.agent.memory(enabled=True)
        original = agent_live.Grant.confirm
        async def disable(grant, *args, **kwargs):
            self.worker.agent.memory(enabled=False)
            return await original(grant, *args, **kwargs)

        def current(db, now):
            if agent_memory.settings(db):
                return dict(feeling="distressed", minutes_ago=1, weight=.98)

        with patch.object(agent_live.Grant, "confirm", disable), patch.object(agent_memory, "recent_mood", current):
            self.assertEqual((await self.open())["type"], "session.started")
        self.assertNotIn("delivery", self.live.config)
        self.assertNotIn("distressed", self.live.config["instructions"])
        self.assertNotIn("directorNotes", self.peer.client.get_persona_config().to_dict())
        await self.commands.put(dict(type="session.close"))
        await self.ledger()

    async def test_changed_pair_never_dispatches(self):
        self.assertEqual(await self.open(change=True),dict(type="error",status="refused"))
        self.peer.client.connect_async.assert_not_awaited()
        self.assertEqual(self.worker.rows("agent_model_runs"),[])

    async def test_meeting_receives_the_selected_camera_and_actual_audio(self):
        from tests.test_meet_receipts import Peer
        self.assertEqual((await self.open())["type"],"session.started")
        stream = cloud_operator_live._Stream(None,self.events.get,self.commands.put,None,None)
        stream.started = True
        stage = cloud_meet_stage.Stage(None,None,None)
        stage.camera, stage.live, stage.ack_until = True, True, time.monotonic()+30
        peer, batches, observed = Peer(), [], []
        def record(batch):
            self.assertNotIn("lines",batch)
            batches.append(batch)
            if batch["tools"]:
                item, = batch["tools"]
                call = item["call_id"]
                receipt = dict(type="function_call_output",call_id=call,
                               output=json.dumps(dict(visual="camera",visual_order=1)))
                return dict(agent_camera=True,agent_camera_id=call,relay_until=86400000,events=[
                    dict(type="response.item.create",item=receipt),dict(type="response.create")])
            return dict(events=[],relay_until=86400000)
        async with asyncio.timeout(8):
            task = asyncio.create_task(cloud_meet.relay(peer,stream,"bot_one",self.member,cloud_meet.Floor(),
                                                        record,stage=stage,observe=observed.extend))
            self.addAsyncCleanup(self.stop,task)
            await self.peer.words("user1","Can you hear me?")
            await until(lambda:self.live.camera and stage.visible and self.peer.speech)
            self.peer.tone(9)
            self.peer.frame()
            await peer.wait_frames(7)
            await until(lambda:stage.latest)
            await self.peer.words("reply","I hear you.","assistant",
                                  utterance_id=self.peer.speech[0].correlation_id)
            self.peer.tone(25, silent=True)
            await until(lambda:any(p["type"]=="session.output_draft.delta" for p in self.external))
            await stream.send(dict(type="session.close"))
            await task
        self.assertIsNone(stage.latest)
        self.assertFalse(any(p["type"]=="session.output_transcript.delta" for p in self.external))
        self.assertEqual([(line["role"],line["text"]) for line in observed],
                         [("user","Can you hear me?")])
        self.assertTrue(all("lines" not in batch and "image_url" not in str(batch) for batch in batches))
        self.assertNotIn("Can you hear me?",str(batches))
        self.assertNotIn("I hear you.",str(batches))
        await self.ledger()
        with self.worker.agent.store() as db:
            self.assertEqual([(row["role"],row["body"]) for row in db.execute(
                "SELECT role,body FROM agent_private_captions ORDER BY rowid")],
                [("user","Can you hear me?"),("draft","I hear you.")])

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_RTC")=="1", "Requires local WebRTC")
    async def test_private_peer_survives_the_signalling_reply(self):
        from aiortc import AudioStreamTrack, RTCPeerConnection, RTCConfiguration, RTCSessionDescription, VideoStreamTrack
        from tests.anam_local import local_camera_peer
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        from tests.test_client_turn import DATA
        self.enterContext(patch.dict(os.environ, ANAM_TURN=json.dumps(DATA)))
        browser = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(browser.close)
        events, channel = asyncio.Queue(), browser.createDataChannel("oai-events")
        channel.on("message",lambda data:events.put_nowait(json.loads(data)))
        browser.addTrack(AudioStreamTrack())
        browser.addTrack(VideoStreamTrack())
        async with asyncio.timeout(10):
            await browser.setLocalDescription(await browser.createOffer())
            result = await self.open(browser.localDescription.sdp)
            self.assertEqual(result["type"],"private")
            await browser.setRemoteDescription(RTCSessionDescription(type="answer",sdp=result["sdp"]))
            self.assertEqual((await events.get())["session"]["id"],self.peer.session_id)
            self.assertEqual((await events.get())["event"]["type"],"response.completed")
            self.assertEqual((await events.get())["event"]["item"]["name"],"present_steps")
            self.assertFalse(self.pump.done())
            await self.peer.mic.get()
            channel.send(json.dumps(dict(type="session.close")))
            self.assertEqual((await events.get())["type"],"session.closed")
            await browser.close()
            await self.ledger()

    async def test_private_rejects_missing_expired_wrong_or_altered_signed_turn_before_provider(self):
        from studio import agent_camera, client_turn
        from tests.test_client_turn import DATA, RAW
        offer=client_turn.sanitize(RAW,client_turn.Relay.read(DATA))[0]
        with patch.dict(os.environ,ANAM_TURN=json.dumps(DATA)), \
                patch.object(agent_camera,"answer") as camera,patch.object(agent_anam,"connect") as connect:
            for change in (lambda g:None,lambda g:dict(g,ticket="wrong"),
                           lambda g:dict(g,expires=int(time.time())-1),
                           lambda g:dict(g,relay=dict(DATA,last=50014)),
                           lambda g:dict(g,ice=dict(g["ice"],credential=""))):
                result=await self.open(offer,make_turn=change)
                self.assertEqual(result,dict(type="error",status="refused"))
                await self.pump
            # A stale or substituted packet cannot reuse the original signed
            # receipt even if the replacement's transport fields look valid.
            def alter(packet):
                turn=packet["turn"]
                return dict(packet,turn=dict(turn,ice=dict(turn["ice"],
                    username=turn["ice"]["username"][:-1]+"b")))
            self.assertEqual(await self.open(offer,altered=alter),dict(type="error",status="refused"))
            await self.pump
            with patch.dict(os.environ,ANAM_TURN=json.dumps(dict(DATA,username="old",credential="old"))):
                self.assertEqual(await self.open(offer),dict(type="error",status="refused"))
                await self.pump
            camera.assert_not_called();connect.assert_not_called()
        self.peer.client.connect_async.assert_not_awaited()
        self.assertFalse(self.worker.rows("agent_model_runs"))
        self.assertTrue(all(row["state"]=="refused" for row in self.worker.rows()))

    async def test_private_turn_expiry_during_gather_refuses_before_provider(self):
        from studio import agent_camera, client_turn
        from tests.test_client_turn import DATA, RAW
        offer=client_turn.sanitize(RAW,client_turn.Relay.read(DATA))[0]
        from types import SimpleNamespace
        clock=[int(time.time())]
        @asynccontextmanager
        async def delayed(offer,*,transport=None):
            relay,ice=transport
            self.assertEqual(relay.public(),DATA)
            self.assertNotIn("static",str(ice))
            clock[0]+=121
            yield object(),offer
        with patch.dict(os.environ,ANAM_TURN=json.dumps(DATA)),patch.object(agent_camera,"answer",delayed), \
                patch.object(client_turn,"time",SimpleNamespace(time=lambda:clock[0])), \
                patch.object(agent_anam,"connect") as connect:
            self.assertEqual(await self.open(offer),dict(type="error",status="refused"))
            await self.pump
            connect.assert_not_called()
        self.peer.client.connect_async.assert_not_awaited()
        self.assertFalse(self.worker.rows("agent_model_runs"))
