"""Offline actual local RTC audio stream and signed agent memory/authority.

No provider calls, public media relay, key or network access. Loopback ICE is
explicitly injected only for the fixture; production still requires TURN.
"""
import asyncio
from base64 import b64decode,b64encode
from contextlib import asynccontextmanager,contextmanager
import json
from secrets import token_hex
import os
import time
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase,skipUnless
from unittest.mock import patch

from studio import agent_arrival,agent_live,agent_live_sdk,agent_messages,agent_models,agent_inference,client_live
from studio import org_arrivals,org_arrival_mail,org_store,organization,cloud_voice
from studio.agent import Agent
from studio.agent_store import digest
from tests.borrowed_fixture import drain_fixture_executor,setup_fixture
from tests.anam_local import local_camera_peer,until
from tests import test_agent_live as live_fixture
from tests.test_agent_anam import AVAILABLE

USER="Birch streamed caller observation."
USER_NEXT="Birch second spoken fragment."
CONTEXT_ECHO="Maple context echo, not actual speech."
NOTE="Maple original local note."
UPDATE="Maple revised review direction."
HEARD="Synthetic spoken response."
SID="actor-audio-pcm-fixture"


class PCM:
    """Synthetic worker-owned provider connection, with independently scheduled events."""
    def __init__(self):
        self.incoming=asyncio.Queue()
        self.commands=[]
        self.mic=asyncio.Event()
        self.started=asyncio.Event()
        self.close_count=0
        self.lost=False
        self.fail_start=False

    async def send(self,event):
        self.commands.append(event)
        kind=event["type"]
        if kind=="session.start":
            if self.fail_start:
                raise TimeoutError("Synthetic lost start")
            self.started.set()
            await self.incoming.put(NS(type="session.started",session=NS(id=SID,model=client_live.MODEL)))
        elif kind=="session.input_audio.append":
            raw=b64decode(event["audio"],validate=True)
            assert raw and len(raw)%2==0
            if any(raw):
                self.mic.set()
        elif kind=="session.thinking.append":
            key=event.get("event_id")
            if key:
                await self.incoming.put(NS(type="session.thinking.appended",client_event_id=key))
        elif kind=="session.close":
            self.close_count+=1
            if self.lost:
                await self.incoming.put(NS(type="session.closed",session=NS(id=SID),reason="connection_lost"))
            else:
                await self.incoming.put(NS(type="session.closed",session=NS(id=SID),reason="close_requested",usage=NS(seconds=3)))

    async def recv(self):
        return await self.incoming.get()

    def __aiter__(self): return self
    async def __anext__(self): return await self.recv()

    async def transcript(self,event_id,text,start=10,end=50):
        await self.incoming.put(NS(type="session.input_transcript.delta",event_id=event_id,
                                  start_ms=start,end_ms=end,delta=text))

    async def spoken(self):
        # PCM audio streamed in 20ms packets. No provider-side speech decoder
        # is needed to verify the worker transport and exact actor receipts.
        import numpy as np
        for i in range(12):
            raw=(np.sin(np.arange(i*480,(i+1)*480)*.08)*12000).astype("<i2").tobytes()
            await self.incoming.put(NS(type="session.output_audio.delta",delta=b64encode(raw).decode()))
            await asyncio.sleep(.01)

    async def draft(self):
        await self.incoming.put(NS(type="session.output_transcript.delta",event_id="spoken-output",
                                  start_ms=100,end_ms=340,delta=HEARD))


@skipUnless(AVAILABLE,"Requires installed RTC/media test dependencies")
class ActorAudio(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from aiortc import AudioStreamTrack,RTCPeerConnection,RTCConfiguration
        import numpy as np
        self.prepare_store()
        self.live_fixture=setup_fixture(self,live_fixture.Live())
        self.hiring=self.live_fixture.f
        self.enterContext(patch("studio.agent_local.now",side_effect=lambda:self.live_fixture.now))
        self.enterContext(patch.object(agent_inference,"time",NS(time=lambda:self.live_fixture.now,
                   sleep=time.sleep,monotonic_ns=time.monotonic_ns)))
        self.agent=self.live_fixture.agent
        note=self.agent.remember(NOTE)
        self.agent.memory(enabled=True,profile="I check sources before giving conclusions.",core=[note])
        # A normal private call/DM needs only existing memory and private
        # provider consent, not autonomous standing work or attention wake.
        self.assertFalse(self.agent.continuation()["enabled"])
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        self.browser=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(self.browser.close)
        self.events=self.browser.createDataChannel("oai-events")
        self.received=[]
        self.tracks={}
        self.events.on("message",lambda raw:self.received.append(json.loads(raw)))
        self.browser.on("track",lambda track:self.tracks.update({track.kind:track}))
        class Mic(AudioStreamTrack):
            active=True
            async def recv(track):
                frame=await super().recv()
                if track.active:
                    for p in frame.planes:
                        tone=(np.sin(np.arange(frame.samples)*.08)*10000).astype("<i2").tobytes()
                        p.update(tone+bytes(p.buffer_size-len(tone)))
                return frame
        self.mic=Mic()
        self.browser.addTrack(self.mic)
        self.provider=PCM()
        self.wire=[]
        self.requests=asyncio.Queue()
        self.answer=asyncio.Future()
        self.calls=0

    async def asyncTearDown(self):
        # Canceling an asyncio wrapper does not stop its running executor
        # thread. Finish media and signed local exchanges before unittest
        # restores the offline patches and drops the disposable schemas.
        try:
            if hasattr(self,"runner"):
                await self.cancel(self.runner)
        finally:
            try:
                await self.browser.close()
            finally:
                await drain_fixture_executor()

    def prepare_store(self):
        pass

    def owner(self,body):
        with self.hiring.db() as db:
            version=org_store.settings(db)["version"]
        self.live_fixture.now+=1
        return organization.act(NS(db_path=self.hiring.path,model_provider="local"),
            dict(action="message",version=version,request_id=token_hex(16),member_id="coordinator",body=body),
            now=self.live_fixture.now)["event_id"]

    def exchange(self,packet):
        self.hiring.sent.append(packet)
        from functools import partial
        with org_store.database(self.hiring.path,write=not org_arrivals.read_only(packet)) as db:
            service=NS(config=NS(deployment="test-build"))
            return org_arrivals.exchange(db,self.live_fixture.now,packet,
                                         handler=partial(org_arrival_mail.handle,service=service),deployment="test-build")

    def catch(self):
        def transport(packet): return self.exchange(packet)
        transport.studio_origin=self.hiring.send.studio_origin
        for _ in range(20):
            try:
                return agent_messages.catch_up(self.agent,transport)
            except ValueError as exc:
                # The actor-local or Studio side can reject a stale sequence
                # when the concurrent signed observer wins. Re-read only.
                if not isinstance(exc,(agent_arrival.Superseded,agent_arrival.StaleSequence)):
                    raise
                time.sleep(.02)
        self.fail("Local event replay did not regain its signed sequence.")

    async def cancel(self,task):
        task.cancel()
        await asyncio.gather(task,return_exceptions=True)

    async def open(self,*,prior=True):
        from aiortc import RTCSessionDescription
        if prior:
            self.owner("Maple previous review direction.")
            self.catch()
        await self.browser.setLocalDescription(await self.browser.createOffer())
        with self.hiring.db() as db:
            config=cloud_voice.setup(db,org_store.member(db,"coordinator"),self.live_fixture.now,"fixture-route")
        # Exact signed transport admission is independent of the fixture's
        # explicit loopback nominated-pair validation.
        ticket=token_hex(18)
        relay=dict(urls="turn:8.8.8.8:3478?transport=udp",ip="8.8.8.8",first=50000,last=50015)
        expires=int(time.time())+120
        turn=dict(ticket=ticket,relay=relay,expires=expires,
                  ice=dict(urls=relay["urls"],username=f"{expires}:studio:"+token_hex(16),
                           credential=b64encode(bytes(20)).decode()))
        self.enterContext(patch.dict(os.environ,ANAM_TURN=json.dumps(relay)))
        self.packet=packet=dict(type="private",session=config,sdp=self.browser.localDescription.sdp,turn=turn)
        self.record=record=self.live_fixture.record(ticket=ticket,content=digest(packet))
        self.grant=agent_live.reserve(self.hiring.fleet,self.live_fixture.cfg,record,packet=packet)
        await self.requests.put(packet)
        async def send(data):
            self.wire.append(data)
            kind=data["type"]
            if kind in ("dispatch","background"):
                purpose=client_live.DISPATCH if kind=="dispatch" else client_live.BACKGROUND
                proof=dict(binding=digest(self.grant._record),nonce=data["nonce"])
                with self.hiring.db() as db:
                    signed=agent_arrival._signed(org_arrivals._signer(db),purpose,proof)
                await self.requests.put(dict(type=kind,authorization=signed))
            elif kind=="private":
                self.live_fixture.outside(self.grant.ticket,state="live",seconds=0,remote=SID)
                self.answer.set_result(data)
            elif kind=="error":
                self.answer.set_exception(RuntimeError(data["status"]))
        @asynccontextmanager
        async def provider(key):
            self.assertEqual(key,self.grant.api_key)
            self.calls+=1
            yield self.provider
        self.enterContext(patch.object(client_live,"meeting_sdk",provider))
        self.enterContext(patch.object(client_live,"sdk",side_effect=AssertionError("No browser-to-provider startup.")))
        self.assertFalse(hasattr(agent_live_sdk,"_sideband"))
        def transport(packet): return self.exchange(packet)
        transport.studio_origin=self.hiring.send.studio_origin
        self.enterContext(patch.object(agent_arrival,"https",return_value=transport))
        self.runner=asyncio.create_task(agent_live_sdk.run(self.grant,self.requests.get,send))
        self.addAsyncCleanup(self.cancel,self.runner)
        data=await asyncio.wait_for(self.answer,5)
        await self.browser.setRemoteDescription(RTCSessionDescription(type="answer",sdp=data["sdp"]))
        await asyncio.wait_for(self.provider.mic.wait(),6)
        self.assertEqual(self.calls,1)
        self.assertNotIn("video",self.tracks)
        return self.grant

    async def hangup(self):
        self.events.send(json.dumps(dict(type="session.close")))
        async with asyncio.timeout(5):
            while not any(e["type"]=="session.closed" for e in self.received):
                await asyncio.sleep(.02)
        await self.browser.close()

    async def close(self):
        await self.hangup()
        await asyncio.wait_for(self.runner,4)

    def text_turn(self,check,*,route=None):
        from studio import agent_arrival_mail
        self.catch()
        route=route or self.live_fixture.cfg.live_route
        self.agent.prefer(route)
        def transport(packet): return self.exchange(packet)
        transport.studio_origin=self.hiring.send.studio_origin
        def decide(route,prompt,**kw):
            check(prompt+" "+str(kw.get("instructions","")),json.loads(prompt)["your_memory"]["recent_observations"])
            answer="I'm following the current conversation."
            if kw.get("functions"):
                return agent_models.NativeTurn(answer),(20,15)
            if (kw.get("schema") or {}).get("properties"):
                return json.dumps(dict(action="answer",text=answer)),(20,15)
            return answer,(20,15)
        with patch.object(agent_models,"complete",side_effect=decide) as model:
            result=agent_arrival_mail.run_one(self.agent,transport,route=route,automatic=True,mail_tools=True)
            self.assertEqual(result["state"],"delivered")
            model.assert_called_once()
            return result["event"]

    async def test_private_pcm_uses_actor_voice_and_preserves_signed_envelope(self):
        with self.hiring.db() as db:
            default=cloud_voice.setup(db,org_store.member(db,"coordinator"),self.live_fixture.now,
                                      "fixture-route")["audio"]["output"]["voice"]
        choice="marin" if default!="marin" else "ash"
        self.agent.preferences(voice=choice)
        await self.open(prior=False)
        [start]=[c for c in self.provider.commands if c["type"]=="session.start"]
        self.assertEqual(start["session"]["audio"]["output"]["voice"],choice)
        self.assertEqual(self.packet["session"]["audio"]["output"]["voice"],default)
        self.assertEqual(digest(self.packet),self.record["content"])
        self.assertEqual(start["session"]["delegation"]["responses"]["model"],self.grant.model)
        await self.close()
        [run]=self.live_fixture.rows("agent_model_runs")
        self.assertEqual((run["state"],run["dispatches"],run["route"]),("completed",1,live_fixture.ROUTE))

    async def test_pcm_two_way_and_private_context_never_browser(self):
        await self.open()
        # The owner writes after call startup. The worker's signed inbox
        # receives it independently, never via browser datachannel injection.
        self.owner(UPDATE)
        self.catch()
        await self.provider.transcript("caller-final",USER)
        await self.provider.transcript("caller-final",USER) # exact replay
        await self.provider.transcript("caller-next",USER_NEXT,start=50,end=80)
        await self.provider.transcript("context-echo",CONTEXT_ECHO,start=80,end=80)
        count=sum(e["type"]=="session.input_audio.append" for e in self.provider.commands)
        await self.provider.spoken()
        await self.provider.draft()
        self.assertGreater(sum(e["type"]=="session.input_audio.append" for e in self.provider.commands),count)
        async with asyncio.timeout(6):
            while True:
                frame=await self.tracks["audio"].recv()
                if any(bytes(frame.planes[0])):
                    break
        # Provider-own reasoning receives current context, but browser and
        # Studio never get the actor's memory/transcript payloads.
        # Live context is intentionally byte-bounded and may split a word
        # across adjacent provider commands. Assert the ordered wire text,
        # not Python's string representation of packet boundaries.
        await until(lambda: UPDATE in "".join(p["content"] for p in self.provider.commands
                                             if p["type"]=="session.thinking.append"),duration=8)
        self.assertEqual(self.calls,1)
        # The next actual text decision while the call is still open must
        # access speech from the same local memory. Timed native fragments
        # are observations, not complete utterances.
        self.owner("What did you hear about Birch just now and how does Maple relate?")
        from studio import client_dialogue
        def check(visible,recent):
            self.assertIn(USER,visible)
            self.assertIn(USER_NEXT,visible)
            draft,=[row for row in recent if row.get("text")==HEARD]
            self.assertEqual((draft["direction"],draft["speech"],draft["audience"]),
                             ("outgoing","playback_unconfirmed","private_call"))
            self.assertIn("I check sources before giving conclusions.",visible)
            self.assertIn(NOTE,visible)
            self.assertIn("Maple previous review direction.",visible)
            self.assertNotIn(CONTEXT_ECHO,visible)
            self.assertIn("source",visible)
            self.assertIn(client_dialogue.MEMORY_DISCRETION,visible)
            self.assertIn("fragment",visible) # native stream does not prove utterance completion
        self.text_turn(check)
        self.assertFalse(any(USER in str(p) for p in self.hiring.sent))
        for secret in (NOTE,UPDATE,USER,USER_NEXT,HEARD,CONTEXT_ECHO):
            self.assertNotIn(secret,str(self.received))
        for secret in (NOTE,USER,USER_NEXT,HEARD,CONTEXT_ECHO):
            self.assertNotIn(secret,str(self.wire))
            self.assertNotIn(secret,str(self.hiring.sent))
        await self.close()
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions WHERE event='caller-final'").fetchone()[0],1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions WHERE event='caller-next'").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM agent_private_captions WHERE event='context-echo'").fetchone())
        self.assertIn(USER,str(Agent(self.agent.path).history("Birch")))

    async def test_unknown_provider_start_never_automatically_reopens(self):
        self.provider.fail_start=True
        with self.assertRaisesRegex(RuntimeError,"unknown"):
            await self.open()
        await asyncio.wait_for(self.runner,4)
        self.assertEqual(self.calls,1)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM agent_live_calls WHERE ticket=?",(self.grant.ticket,)).fetchone()[0],"unknown")
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs WHERE kind='live'").fetchone()[0],1)
        with self.assertRaises(ValueError):
            agent_live.reserve(self.hiring.fleet,self.live_fixture.cfg,self.record,packet=self.packet)
        self.assertEqual(self.calls,1)

    def speech(self, text):
        # The ordinary history index and exact observation loader must agree
        # on source identity while the call is live and after losing billing.
        rows=[row for row in Agent(self.agent.path).history("Birch")["personal"]["items"]
              if row["source"]=="studio_calls" and text in row["text"]]
        if not rows:
            return None
        self.assertEqual(len(rows),1)
        item,=self.agent.open_observations([rows[0]["id"]])["items"]
        self.assertEqual(item["text"],text)
        self.assertEqual(item["speech"],"fragment")
        return rows[0]["id"]

    def draft(self):
        rows=[row for row in Agent(self.agent.path).history("Synthetic")["personal"]["items"]
              if row["source"]=="studio_calls" and HEARD in row["text"]]
        if rows:
            item,=self.agent.open_observations([rows[0]["id"]])["items"]
            self.assertEqual(item["speech"],"playback_unconfirmed")
            self.assertEqual(item["role"],"draft")
            return item["id"]

    async def test_provider_loss_retains_received_input_and_stays_single_session(self):
        await self.open()
        await self.provider.transcript("actual-fragment",USER)
        await self.provider.transcript("actual-fragment",USER)
        await self.provider.transcript("context-echo",CONTEXT_ECHO,start=80,end=80)
        await self.provider.draft()
        await until(lambda:self.speech(USER),duration=6)
        source=self.speech(USER)
        self.assertIsNotNone(source)
        await until(self.draft,duration=6)
        output=self.draft()
        from studio import agent_recall
        with self.agent.store(write=True) as db:
            pin=agent_recall.record_pin(db,output,self.agent)
            self.assertTrue(pin)
            state,expiry=db.execute("SELECT state,expires FROM agent_live_calls WHERE ticket=?",(self.grant.ticket,)).fetchone()
            self.assertEqual(state,"open")
            # Query the exact original source after its admission expiry,
            # without changing the live external session or other receipts.
            db.execute("UPDATE agent_live_calls SET expires=? WHERE ticket=?",(self.live_fixture.now,self.grant.ticket))
            self.assertFalse(self.grant.current(db))
            self.assertEqual(agent_recall.record_pin(db,output,self.agent),pin)
            self.assertTrue(agent_recall.record_pin(db,source,self.agent))
            db.execute("UPDATE agent_live_calls SET expires=? WHERE ticket=?",(expiry,self.grant.ticket))
        self.assertNotIn(CONTEXT_ECHO,str(self.agent.history("Maple")))
        self.provider.lost=True
        await self.close()
        self.agent=Agent(self.agent.path)
        with self.agent.store() as db:
            rows=db.execute("SELECT event,role FROM agent_private_captions WHERE ticket=? ORDER BY rowid",(self.grant.ticket,)).fetchall()
            self.assertEqual([tuple(row) for row in rows],[("actual-fragment","user"),("spoken-output","draft")])
            self.assertEqual(db.execute("SELECT state FROM agent_direct_observers WHERE ticket=?",(self.grant.ticket,)).fetchone()[0],"unknown")
            self.assertEqual(tuple(db.execute("SELECT seconds,final FROM agent_live_calls WHERE ticket=?",(self.grant.ticket,)).fetchone()),(None,0))
            self.assertEqual(agent_recall.record_pin(db,output,self.agent),pin)
        self.assertEqual(self.speech(USER),source)
        self.assertEqual(self.draft(),output)
        with self.assertRaises(ValueError):
            agent_live.reserve(self.hiring.fleet,self.live_fixture.cfg,self.record,packet=self.packet)
        self.assertFalse(any(packet["action"]=="deliver" for packet in self.hiring.sent))
        for secret in (USER,HEARD):
            self.assertNotIn(secret,str(self.received))
            self.assertNotIn(secret,str(self.wire))
            self.assertNotIn(secret,str(self.hiring.sent))
        self.assertEqual(self.calls,1)

    async def test_next_dm_after_disconnect_can_use_own_unconfirmed_draft(self):
        await self.open(prior=False)  # No older messages waiting for an answer.
        await self.provider.draft()
        await until(self.draft,duration=6)
        output=self.draft()
        self.provider.lost=True
        await self.close()
        self.agent=Agent(self.agent.path)
        self.assertFalse(any(packet["action"]=="deliver" for packet in self.hiring.sent))
        question="We got cut off. What were you saying?"
        event=self.owner(question)
        def check(visible,recent):
            self.assertIn(question,visible)
            draft,=[row for row in recent if row.get("text")==HEARD]
            self.assertEqual((draft["id"],draft["direction"],draft["role"],draft["speech"],draft["audience"]),
                             (output,"outgoing","draft","playback_unconfirmed","private_call"))
        self.assertEqual(self.text_turn(check),event)
        self.assertNotIn(HEARD,str((self.received,self.wire,self.hiring.sent)))
        self.assertEqual(self.calls,1)

    async def test_current_authority_revoked_during_pcm_preserves_prior_source_only(self):
        await self.open()
        await self.provider.transcript("before-revoke",USER)
        await until(lambda:self.speech(USER),duration=6)
        source=self.speech(USER)
        await self.provider.draft()
        await until(self.draft,duration=6)
        output=self.draft()
        self.assertIsNotNone(output)
        for attempt in range(3):
            try:
                decision=agent_arrival.voice(self.agent,self.hiring.send,enabled=False)
                break
            except agent_arrival.Superseded:
                if attempt==2: raise
                await asyncio.sleep(.05)
        self.assertFalse(decision["enabled"])
        self.assertFalse(self.grant.current())
        self.assertEqual(self.draft(),output)
        # This is the same local signer, which has now received an exact
        # acknowledged withdrawal. It must fence capture before heartbeat.
        await self.provider.transcript("after-revoke","Alder late unqualified speech.")
        await self.provider.incoming.put(NS(type="session.output_transcript.delta",event_id="late-output",
            start_ms=500,end_ms=625,delta="Alder late unqualified output."))
        async with asyncio.timeout(8):
            while self.provider.close_count==0:
                await asyncio.sleep(.02)
        await self.browser.close()
        await asyncio.wait_for(self.runner,4)
        with self.agent.store() as db:
            rows=db.execute("SELECT event FROM agent_private_captions WHERE ticket=? ORDER BY rowid",(self.grant.ticket,))
            self.assertEqual([row[0] for row in rows],["before-revoke","spoken-output"])
        self.assertEqual(self.speech(USER),source)
        self.assertEqual(self.draft(),output)
        self.assertNotIn("Alder late unqualified speech.",str(self.agent.history("Alder")))
        self.assertNotIn("Alder late unqualified output.",str(self.agent.history("Alder")))
        self.assertEqual(self.calls,1)

    async def test_known_local_pause_cannot_capture_later_input(self):
        await self.open()
        await self.provider.transcript("before-pause",USER)
        await until(lambda:self.speech(USER),duration=6)
        source=self.speech(USER)
        self.assertTrue(self.agent.pause()["paused"])
        await self.provider.transcript("after-pause","Alder late locally revoked speech.")
        async with asyncio.timeout(8):
            while self.provider.close_count==0:
                await asyncio.sleep(.02)
        await self.browser.close()
        await asyncio.wait_for(self.runner,4)
        with self.agent.store() as db:
            self.assertEqual([tuple(row) for row in db.execute("SELECT event FROM agent_private_captions WHERE ticket=?",(self.grant.ticket,))],[("before-pause",)])
        self.assertFalse(self.agent.resume()["paused"])
        self.assertEqual(self.speech(USER),source)
        self.assertNotIn("Alder late locally revoked speech.",str(self.agent.history("Alder")))
        self.assertEqual(self.calls,1)

    async def test_known_local_pause_stops_raw_pcm_even_during_stalled_remote_check(self):
        import inspect
        import threading
        await self.open()
        entered,release=threading.Event(),threading.Event()
        original=agent_live.Grant.observer_current
        checks=[]
        def stalled(grant,*,ended=False):
            # Block only the actual remote heartbeat; local source capture
            # and the separate context reader keep their original behavior.
            inner=any(frame.function=="live_context" and frame.filename.endswith("agent_call_memory.py")
                      for frame in inspect.stack())
            if not ended and not inner and grant.ticket==self.grant.ticket:
                checks.append(grant.ticket)
                entered.set()
                release.wait(8)
            return original(grant,ended=ended)
        with patch.object(agent_live.Grant,"observer_current",stalled):
            try:
                self.assertTrue(await asyncio.to_thread(entered.wait,8))
                self.assertTrue(self.agent.pause()["paused"])
                await until(lambda:self.provider.close_count>0,duration=2)
                # The blocked heartbeat has not returned. Local authority
                # owns the termination and no replacement read has started.
                self.assertFalse(release.is_set())
                self.assertEqual(checks,[self.grant.ticket])
                stopped=sum(e["type"]=="session.input_audio.append" for e in self.provider.commands)
                await self.browser.close()
                # Media is already stopped. The worker still owns the
                # heartbeat that this fixture is holding on another thread.
                await asyncio.wait([self.runner],timeout=.1)
                self.assertFalse(self.runner.done())
                self.assertEqual(sum(e["type"]=="session.input_audio.append" for e in self.provider.commands),stopped)
            finally:
                release.set()
            await asyncio.wait_for(self.runner,4)
            await asyncio.sleep(.10)
            self.assertEqual(sum(e["type"]=="session.input_audio.append" for e in self.provider.commands),stopped)
            self.assertEqual(self.provider.close_count,1)
            self.assertEqual(self.calls,1)

    def native_fixture(self,*,lost=False,knowledge=False):
        from threading import Event
        from studio import app_native,cloud_assembly,cloud_apps,org_apps,org_chat_sources
        entered,release=Event(),Event()
        calls=[]
        self.native_source_current=True
        self.native_source_event=None
        def read(ctx,args):
            calls.append(args)
            return app_native.Reply("Current native measurement",dict(count=42))
        app=app_native.App("studio.measurement","Measurement","Current measurement.",
            lambda ctx:[app_native.Tool("measure","Measure","Read the count.",read,
            recheck=lambda context,stamp:self.native_source_current and stamp==digest({"count":42})
              and (self.native_source_event is None or not org_chat_sources.replaced(
                  context.db,[self.native_source_event])))] if ctx.agent else [])
        from studio import app_knowledge
        hub=org_apps.Hub(native=(app,app_knowledge.APP) if knowledge else (app,))
        service=NS(swarm=NS(db_path=self.hiring.path,model_provider="local",org_apps=hub),
                   config=NS(deployment="test-build"),apps=hub)
        self.enterContext(patch.object(cloud_assembly,"time",NS(time=lambda:self.live_fixture.now)))
        # Signed native app reads and their final voice-source recheck share one fixture clock.
        self.enterContext(patch.object(cloud_apps,"time",NS(time=lambda:self.live_fixture.now)))
        original=self.exchange
        signed=[]
        def exchange(packet):
            if packet["action"]=="voice" and "sources" in packet["data"]:
                # Same real signed service/transaction as the native read.
                from functools import partial
                with org_store.database(self.hiring.path,write=not org_arrivals.read_only(packet)) as db:
                    return org_arrivals.exchange(db,self.live_fixture.now,packet,
                        handler=partial(org_arrival_mail.handle,service=service),deployment="test-build")
            if packet["action"]!="apps":
                return original(packet)
            signed.append(packet)
            if packet["data"]["action"]=="catalog":
                entered.set()
                if not release.wait(5):
                    raise TimeoutError("Synthetic native catalog delay.")
            reply=cloud_assembly.exchange(service,packet)
            if lost and packet["data"]["action"]=="call":
                raise TimeoutError("Lost the original signed native result.")
            return reply
        self.exchange=exchange
        route=self.live_fixture.cfg.live_route
        self.agent.continuation(dict(route=route,effort="low",steps=9,budget_micros=100000,
            studio_actions=["apps"]))
        native_reader=agent_live.Grant.native_reader
        def reader(grant):
            self.native_reader=native_reader(grant)
            return self.native_reader
        self.enterContext(patch.object(agent_live.Grant,"native_reader",reader))
        return entered,release,calls,signed

    async def native_choice(self,choice,call,arguments=None):
        await self.provider.incoming.put(NS(type="response.event",event=dict(type="response.output_item.done",
            item=dict(type="function_call",name="studio_native",call_id=call,
                      arguments=json.dumps(dict(choice=choice,arguments="" if arguments is None else json.dumps(arguments)))))))

    async def native_result(self,call):
        def continued():
            # The provider starts its next reasoning turn only after the
            # function output and the actual continuation command arrived.
            for i,p in enumerate(self.provider.commands):
                if p["type"]=="response.item.create" and p["item"]["call_id"]==call:
                    return any(e["type"]=="response.create" for e in self.provider.commands[i+1:])
            return False
        await until(continued,duration=8)
        return json.loads(next(p["item"]["output"] for p in self.provider.commands
                     if p["type"]=="response.item.create" and p["item"]["call_id"]==call))

    async def test_native_studio_read_keeps_pcm_running_and_result_actor_local(self):
        entered,release,calls,signed=self.native_fixture()
        await self.open()
        start=next(p["session"] for p in self.provider.commands if p["type"]=="session.start")
        self.assertIn("studio_native",[t.get("name") for t in start["delegation"]["responses"]["tools"]])
        await self.native_choice("catalog","native-catalog")
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,4))
            count=sum(p["type"]=="session.input_audio.append" for p in self.provider.commands)
            await self.provider.spoken()
            async with asyncio.timeout(5):
                while not any(bytes((await self.tracks["audio"].recv()).planes[0])):
                    pass
            self.assertGreater(sum(p["type"]=="session.input_audio.append" for p in self.provider.commands),count)
            self.assertFalse(any(p["type"]=="response.item.create" for p in self.provider.commands))
        finally:
            release.set()
        value=await self.native_result("native-catalog")
        for name,call in (("inspect_app","native-app"),("inspect_operation","native-schema"),("measure","native-read")):
            self.assertEqual(value["state"],"read",str(value))
            selected,=[item["id"] for item in value["choices"] if item["name"]==name]
            await self.native_choice(selected,call)
            value=await self.native_result(call)
        self.assertEqual(value["observations"][-1]["result"]["data"],{"count":42})
        self.assertEqual(calls,[{}])
        self.assertEqual(len([p for p in signed if p["data"]["action"]=="call"]),1)
        self.assertNotIn("Current native measurement",str(self.received)+str(self.wire))
        self.assertNotIn("studio_native",str(self.received)+str(self.wire))
        # A fresh renderer request would re-open exactly this previous raw
        # result. The same signed source change must now withhold it.
        self.assertEqual(await asyncio.to_thread(self.native_reader.current_results,{"native-read"}),{"native-read"})
        from studio.agent_studio_turn import read_current
        proof,=self.native_reader.source_checks(self.native_reader.selected_results({"native-read"}))
        for wrong in (dict(proof,source_stamp="0"*64),dict(proof,request_id="missing-original-receipt")):
            self.assertEqual(read_current(lambda:self.grant.source_snapshot({},[wrong]),self.grant.current),({},set()))
        with self.assertRaises(ValueError):
            self.grant.source_snapshot({},[dict(proof,body="Not a proof.")])
        self.native_source_current=False
        self.assertEqual(await asyncio.to_thread(self.native_reader.current_results,{"native-read"}),set())
        self.assertEqual(calls,[{}])
        await self.close()
        self.assertEqual(self.calls,1)

    async def test_live_native_required_input_uses_common_signed_selection_and_fixed_read(self):
        _,release,calls,signed=self.native_fixture(knowledge=True)
        self.agent.continuation(dict(route=self.live_fixture.cfg.live_route,effort="low",steps=15,
                                     budget_micros=100000,studio_actions=["apps"]))
        release.set()
        await self.open()
        await self.native_choice("catalog","wrong-catalog",{"query":"Not a catalog input."})
        self.assertEqual(await self.native_result("wrong-catalog"),{"state":"unavailable"})
        self.assertFalse(signed)
        self.assertFalse(self.native_reader.stopped.is_set())
        await self.native_choice("catalog","catalog")
        page=await self.native_result("catalog")
        for app,operation,prefix in (("studio.knowledge","search","knowledge"),
                                     ("studio.measurement","measure","measurement")):
            key,=[item["id"] for item in page["choices"] if item["name"]=="inspect_app" and item["app"]==app]
            await self.native_choice(key,prefix+"-app")
            page=await self.native_result(prefix+"-app")
            key,=[item["id"] for item in page["choices"] if item["name"]=="inspect_operation"
                  and item["app"]==app and item["operation"]==operation]
            await self.native_choice(key,prefix+"-schema")
            page=await self.native_result(prefix+"-schema")
            self.assertEqual(page["state"],"read")
            self.assertFalse(self.native_reader.stopped.is_set())
            if operation=="search":
                choice,=[item for item in page["choices"] if item["name"]=="search"]
                self.assertEqual(choice["selection"],"arguments")
                self.assertEqual(choice["contract"],page["observations"][-1]["result"]["inputSchema"])
                self.assertEqual(choice["contract"]["required"],["query"])
                before=len(self.native_reader.records)
                for bad,call in (({}, "missing-query"), ({"query":"test","other":"not offered"}, "unknown-field")):
                    await self.native_choice(choice["id"],call,bad)
                    self.assertEqual(await self.native_result(call),{"state":"unavailable"})
                    self.assertFalse(self.native_reader.stopped.is_set())
                    self.assertEqual(len(self.native_reader.records),before)
                for raw,call in (("{", "malformed-json"), ('{"query":"first","query":"second"}', "duplicate-json"),
                                 ('{"query":NaN}', "nan-json"), ('{"query":Infinity}', "infinite-json")):
                    await self.provider.incoming.put(NS(type="response.event",event=dict(type="response.output_item.done",
                        item=dict(type="function_call",name="studio_native",call_id=call,
                                  arguments=json.dumps(dict(choice=choice["id"],arguments=raw))))))
                    self.assertEqual(await self.native_result(call),{"state":"unavailable"})
                    self.assertFalse(self.native_reader.stopped.is_set())
                    self.assertEqual(len(self.native_reader.records),before)
                # Use only the synthetic fixture's assigned local marker.
                # Each JSON layer can encode an identical value differently.
                marker=self.grant.api_key
                plain=json.dumps({"query":marker})
                escaped="\\u%04x" % ord(marker[0])+marker[1:]
                outer=json.dumps(dict(choice=choice["id"],arguments=plain))
                for raw,call in ((outer,"private-key-plain"),
                                 (outer.replace(marker,escaped,1),"private-key-outer"),
                                 (json.dumps(dict(choice=choice["id"],arguments=plain.replace(marker,escaped,1))),"private-key-inner")):
                    self.assertEqual(json.loads(json.loads(raw)["arguments"]),{"query":marker})
                    if call!="private-key-plain":
                        self.assertNotIn(marker,raw)
                    await self.provider.incoming.put(NS(type="response.event",event=dict(type="response.output_item.done",
                        item=dict(type="function_call",name="studio_native",call_id=call,arguments=raw))))
                    self.assertEqual(await self.native_result(call),{"state":"unavailable"})
                    self.assertFalse(self.native_reader.stopped.is_set())
                    self.assertEqual(len(self.native_reader.records),before)
                    self.assertFalse(any(p["data"]["action"]=="call" for p in signed))
                query={"query":"release checklist"}
                await self.native_choice(choice["id"],"knowledge-read",query)
                page=await self.native_result("knowledge-read")
                self.assertEqual(page["state"],"read")
                self.assertEqual(page["observations"][-1]["result"]["tool"],"search")
                self.assertEqual(page["observations"][-1]["kind"],"call")
                self.assertEqual(await asyncio.to_thread(self.native_reader.current_results,{"knowledge-read"}),{"knowledge-read"})
                await self.native_choice(choice["id"],"repeat-query",query)
                self.assertEqual(await self.native_result("repeat-query"),{"state":"unavailable"})
                self.assertEqual(len(self.native_reader.records),before+1)
                self.assertFalse(calls)
        selected,=[item["id"] for item in page["choices"] if item["name"]=="measure"]
        await self.native_choice(selected,"measurement-read")
        value=await self.native_result("measurement-read")
        self.assertEqual(value["observations"][-1]["result"]["data"],{"count":42})
        self.assertFalse(self.native_reader.stopped.is_set())
        self.assertEqual(calls,[{}])
        invoked=[p["data"] for p in signed if p["data"]["action"]=="call"]
        self.assertEqual([(p["tool"],p["arguments"]) for p in invoked],
                         [("search",{"query":"release checklist"}),("measure",{})])
        self.assertNotIn("release checklist",str(self.received)+str(self.wire))
        await self.close()

    async def test_live_native_can_choose_a_distinct_required_query_within_same_grant(self):
        _,release,calls,signed=self.native_fixture(knowledge=True)
        self.agent.continuation(dict(route=self.live_fixture.cfg.live_route,effort="low",steps=13,
                                     budget_micros=100000,studio_actions=["apps"]))
        release.set()
        await self.open()
        await self.native_choice("catalog","catalog")
        page=await self.native_result("catalog")
        for name,call in (("inspect_app","app"),("inspect_operation","schema")):
            selected,=[item["id"] for item in page["choices"] if item["name"]==name
                       and item["app"]=="studio.knowledge" and (name!="inspect_operation" or item["operation"]=="search")]
            await self.native_choice(selected,call)
            page=await self.native_result(call)
        choice,=[item for item in page["choices"] if item["name"]=="search"]
        for query,call in (("first checklist","first"),("second checklist","second")):
            await self.native_choice(choice["id"],call,{"query":query})
            self.assertEqual((await self.native_result(call))["state"],"read")
        invoked=[p["data"] for p in signed if p["data"]["action"]=="call"]
        self.assertEqual([(p["tool"],p["arguments"]) for p in invoked],
                         [("search",{"query":"first checklist"}),("search",{"query":"second checklist"})])
        self.assertEqual(calls,[])
        await self.close()

    async def test_unheard_discovery_can_resume_but_an_executed_operation_stays_spent(self):
        _,release,calls,signed=self.native_fixture()
        self.agent.continuation(dict(route=self.live_fixture.cfg.live_route,effort="low",steps=13,
                                     budget_micros=100000,studio_actions=["apps"]))
        release.set()
        lost={key:asyncio.Event() for key in ("tools-first","measure-first")}
        send=self.provider.send
        async def interrupt(packet):
            if packet["type"]=="response.item.create" and (key:=packet["item"]["call_id"]) in lost:
                lost[key].set()
                return False
            return await send(packet)
        self.provider.send=interrupt
        await self.open()
        await self.native_choice("catalog","start")
        page=await self.native_result("start")
        for name,key,kind in (("inspect_app","tools","discovery"),("inspect_operation","schema","discovery"),
                              ("measure","measure","operation")):
            item,=[c for c in page["choices"] if c["name"]==name]
            self.assertEqual(item["kind"],kind)
            if (first:=key+"-first") in lost:
                await self.native_choice(item["id"],first)
                await asyncio.wait_for(lost[first].wait(),5)
            await self.native_choice(item["id"],key)
            page=await self.native_result(key)
        self.assertEqual(page,{"state":"unavailable"})
        reader=self.native_reader
        self.assertLess(len(reader.records),reader.limit)
        self.assertEqual(reader.selected_results(set(lost)),{})
        self.assertEqual(calls,[{}])
        actions=[p["data"]["action"] for p in signed]
        self.assertEqual(actions.count("tools"),2)
        self.assertEqual(actions.count("call"),1)
        await self.close()

    async def native_measurement(self):
        entered,release,calls,signed=self.native_fixture()
        release.set()
        await self.open()
        await self.native_choice("catalog","catalog")
        value=await self.native_result("catalog")
        for name,call in (("inspect_app","app"),("inspect_operation","schema")):
            selected,=[item["id"] for item in value["choices"] if item["name"]==name]
            await self.native_choice(selected,call)
            value=await self.native_result(call)
        selected,=[item["id"] for item in value["choices"] if item["name"]=="measure"]
        return selected,calls

    async def test_native_output_source_withdrawn_before_atomic_voice_snapshot(self):
        selected,calls=await self.native_measurement()
        original=self.exchange
        changed=False
        def exchange(packet):
            nonlocal changed
            if packet["action"]=="voice" and packet["data"].get("sources",{}).get("native") and not changed:
                changed=True
                self.native_source_current=False
            return original(packet)
        self.exchange=exchange
        await self.native_choice(selected,"read")
        result=await self.native_result("read")
        self.assertTrue(changed)
        self.assertEqual(result,{"state":"unavailable"})
        self.assertEqual(calls,[{}])
        await self.close()

    async def test_renderer_native_source_withdrawn_before_atomic_voice_snapshot(self):
        selected,calls=await self.native_measurement()
        await self.native_choice(selected,"read")
        value=await self.native_result("read")
        self.assertEqual(value["observations"][-1]["result"]["data"],{"count":42})
        original=self.exchange
        def exchange(packet):
            if packet["action"]=="voice" and packet["data"].get("sources",{}).get("native"):
                self.native_source_current=False
            return original(packet)
        self.exchange=exchange
        self.assertEqual(await asyncio.to_thread(self.native_reader.current_results,{"read"}),set())
        self.assertEqual(calls,[{}])
        await self.close()

    async def test_native_output_voice_ends_before_final_source_snapshot(self):
        selected,calls=await self.native_measurement()
        original=self.exchange
        changed=False
        def exchange(packet):
            nonlocal changed
            data=packet["data"]
            if self.native_reader.records and self.native_reader.records[-1]["call_id"]=="read" and not changed and (
                packet["action"]=="apps" and data.get("action")=="check_source" or
                packet["action"]=="voice" and data.get("sources",{}).get("native")):
                changed=True
                with self.hiring.db() as db:
                    db.execute("UPDATE org_calls SET status='ended' WHERE ticket=%s",(self.grant.ticket,))
            return original(packet)
        self.exchange=exchange
        await self.native_choice(selected,"read")
        async with asyncio.timeout(8):
            while not changed or not self.runner.done() and not any(
                    p["type"]=="response.item.create" and p["item"]["call_id"]=="read" for p in self.provider.commands):
                await asyncio.sleep(.02)
        raw=[p for p in self.provider.commands if p["type"]=="response.item.create" and p["item"]["call_id"]=="read"]
        self.assertEqual(calls,[{}])
        self.assertTrue(changed)
        self.assertEqual(raw,[])

    async def test_renderer_voice_ends_before_final_native_source_snapshot(self):
        selected,calls=await self.native_measurement()
        await self.native_choice(selected,"read")
        self.assertEqual((await self.native_result("read"))["observations"][-1]["result"]["data"],{"count":42})
        original=self.exchange
        changed=False
        def exchange(packet):
            nonlocal changed
            data=packet["data"]
            if not changed and (packet["action"]=="apps" and data.get("action")=="check_source"
                    or packet["action"]=="voice" and data.get("sources",{}).get("native")):
                changed=True
                with self.hiring.db() as db:
                    db.execute("UPDATE org_calls SET status='ended' WHERE ticket=%s",(self.grant.ticket,))
            return original(packet)
        self.exchange=exchange
        with self.assertRaisesRegex(ValueError,"Check the current call authority"):
            await asyncio.to_thread(self.native_reader.current_results,{"read"})
        self.assertTrue(changed)
        self.assertEqual(calls,[{}])

    async def test_atomic_native_multibyte_reference_query_keeps_original_proof(self):
        from studio import agent_apps
        from studio.agent_studio_turn import read_current
        entered,release,calls,signed=self.native_fixture(knowledge=True)
        release.set()
        query="界"*200
        def choose_read():
            def transport(packet):return self.exchange(packet)
            transport.studio_origin=self.hiring.send.studio_origin
            client=agent_apps.Client(self.agent,transport)
            app,=[item for item in client.catalog()["items"] if item["id"]=="studio.knowledge"]
            tool,=[item for item in client.tools(app)["items"] if item["name"]=="search"]
            tool=client.describe(app,tool,source_check=True)
            return client.call(app,tool,{"query":query},request_id="multibyte-live-source",source_check=True)
        # One original native invocation before the concurrent voice
        # watchdog starts. The current call requalifies its exact receipt,
        # without replaying the invocation after a superseded response.
        result=await asyncio.to_thread(choose_read)
        await self.open()
        proof={key:result[key] for key in ("app","revision","tool","version","request_id","source_stamp")}
        proof["query"]=query
        self.assertEqual(read_current(lambda:self.grant.source_snapshot({},[proof]),self.grant.current),
                         ({},{proof["request_id"]}))
        wrong=dict(proof,query="文"*200)
        self.assertEqual(read_current(lambda:self.grant.source_snapshot({},[wrong]),self.grant.current),
                         ({},set()))
        with self.assertRaises(ValueError):
            self.grant.source_snapshot({},[dict(proof,query=query+"界")])
        self.assertEqual(calls,[])
        self.assertEqual(len([p for p in signed if p["data"]["action"]=="call"]),1)
        await self.close()

    async def test_atomic_authored_card_receipt_is_exact_digest_only(self):
        from studio import client_cards,agent_observation_turn as attention
        question=self.owner("Give the checked current card.")
        def transport(packet): return self.exchange(packet)
        transport.studio_origin=self.hiring.send.studio_origin
        msg,=[m for m in agent_messages.poll(self.agent,transport)["result"]["messages"] if m["id"]==question]
        card={"title":"Exact authored private card","text":"Actor-local result","data":{"ready":True}}
        result=agent_messages.deliver(self.agent,question,client_cards.BODY,transport,source=msg["source"],
                                      attachment=card,reply_card=msg["reply_card"])["result"]
        event=result["observation"]["id"]
        await self.open()
        with self.agent.store() as db:
            item=next(i for i in attention.observations(db,self.agent,["studio_chat"]) if i["source_id"]==event)
        pins={item["id"]:item["body_stamp"]}
        self.assertEqual(item["body"]["card_data"],card["data"])
        original=self.exchange
        proofs=[]
        def exchange(packet):
            reply=original(packet)
            if packet["action"]=="voice" and packet["data"].get("sources"):
                proofs.append((packet["data"]["sources"],reply["result"]["sources"]))
            return reply
        self.exchange=exchange
        from studio.agent_studio_turn import read_current
        self.assertEqual(read_current(lambda:self.grant.source_snapshot(pins,[]),self.grant.current)[0],pins)
        checks,proof=proofs[-1]
        self.assertEqual(checks["events"],[event])
        self.assertEqual(checks["authored"][0][:2],[event,question])
        self.assertIn(str(event),proof["authored"])
        self.assertNotIn(card["title"],str(proof))
        with self.hiring.db() as db:
            revision=org_store.settings(db)["version"]
        self.live_fixture.now+=1
        organization.act(NS(db_path=self.hiring.path,model_provider="local"),
            dict(action="message",version=revision,request_id=token_hex(16),member_id="coordinator",
                 body="Corrected owner question.",supersedes=question),now=self.live_fixture.now)
        self.assertEqual(read_current(lambda:self.grant.source_snapshot(pins,[]),self.grant.current)[0],{})
        await self.close()

    async def test_sparse_renderer_sources_use_one_final_signed_event_snapshot(self):
        from studio import agent_observation_turn as attention
        await self.open()
        first=self.owner("Exact earlier signed source for a sparse page.")
        for i in range(24):
            self.owner(f"Independent intervening source {i}.")
        second=self.owner("Exact later signed source for a sparse page.")
        self.catch()
        with self.agent.store() as db:
            keys={i["source_id"]:i["id"] for i in attention.observations(db,self.agent,["studio_chat"],limit=128)}
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),SID)
        for event,call in ((first,"a"),(second,"b")):
            args=json.dumps(dict(query="",cursor="",open=[keys[event]]))
            raw=self.grant.local_recall(args)
            page=self.grant.current_recall(raw["result"],raw["pins"],raw["shared"])
            self.assertEqual([i["id"] for i in page["items"]],[keys[event]])
            relay.remember_recall(call,page,raw)
        original=self.exchange
        final=[]
        def exchange(packet):
            if packet["action"]=="voice" and (checks:=packet["data"].get("sources")):
                final.append(checks)
                if len(final)>1:
                    return original(packet)  # Same exact readback if a concurrent signature supersedes it.
                with self.hiring.db() as db:
                    version=org_store.settings(db)["version"]
                self.live_fixture.now+=1
                organization.act(NS(db_path=self.hiring.path,model_provider="local"),
                    dict(action="message",version=version,request_id=token_hex(16),member_id="coordinator",
                         body="Corrected the earlier exact source before the combined snapshot.",supersedes=first),
                    now=self.live_fixture.now)
            return original(packet)
        self.exchange=exchange
        self.assertEqual(relay.current_tool_results({"a","b"}),{"a","b"})
        self.assertTrue(1<=len(final)<=3)
        self.assertTrue(all(check==final[0] for check in final))
        self.assertEqual(final[0]["events"],[])
        self.assertEqual(final[0]["native"],[])
        # The correction changes the local historical source only once it
        # has entered the actor's own authenticated event stream.
        self.exchange=original
        self.catch()
        self.assertEqual(relay.current_tool_results({"a","b"}),{"b"})
        await self.close()

    async def test_mixed_renderer_recall_and_native_share_final_voice_boundary(self):
        from studio import agent_observation_turn as attention
        selected,calls=await self.native_measurement()
        await self.native_choice(selected,"read")
        value=await self.native_result("read")
        self.assertEqual(value["observations"][-1]["result"]["data"],{"count":42})
        first=self.owner("Exact recalled source beside native result.")
        second=self.owner("Unrelated retained source during correction.")
        self.catch()
        with self.agent.store() as db:
            keys={i["source_id"]:i["id"] for i in attention.observations(db,self.agent,["studio_chat"])}
        relay=agent_live_sdk._Relay(self.grant,None,None,set(),SID,native=self.native_reader)
        ids={f"recall-{i}" for i in range(24)}
        for event,group in ((first,ids),(second,{"retained"})):
            args=json.dumps(dict(query="",cursor="",open=[keys[event]]))
            raw=self.grant.local_recall(args)
            page=self.grant.current_recall(raw["result"],raw["pins"],raw["shared"])
            self.assertEqual([i["id"] for i in page["items"]],[keys[event]])
            for key in group:
                relay.remember_recall(key,page,raw)
        original=self.exchange
        final=[]
        def exchange(packet):
            if packet["action"]=="voice" and (checks:=packet["data"].get("sources")):
                final.append(checks)
                if len(final)>1:
                    return original(packet)  # Same exact readback if a concurrent signature supersedes it.
                self.native_source_current=False
                with self.hiring.db() as db:
                    version=org_store.settings(db)["version"]
                self.live_fixture.now+=1
                organization.act(NS(db_path=self.hiring.path,model_provider="local"),
                    dict(action="message",version=version,request_id=token_hex(16),member_id="coordinator",
                         body="Corrected source before the coherent voice snapshot.",supersedes=first),now=self.live_fixture.now)
            return original(packet)
        self.exchange=exchange
        # Exactly one signed workspace snapshot for the actual native
        # approval and visit; previously received local memory is not fetched.
        self.assertEqual(relay.current_tool_results(ids|{"read","retained"}),ids|{"retained"})
        self.assertTrue(1<=len(final)<=3)
        self.assertTrue(all(check==final[0] for check in final))
        self.assertEqual(final[0]["events"],[])
        self.assertEqual(len(final[0]["native"]),1)
        self.assertEqual(calls,[{}])
        self.assertNotIn("Exact recalled source",str(relay.recall_results))
        self.exchange=original
        self.catch()
        self.assertEqual(relay.current_tool_results(ids|{"read","retained"}),{"retained"})
        await self.close()

    async def test_live_native_lost_ack_reads_only_original_receipt(self):
        entered,release,calls,signed=self.native_fixture(lost=True)
        release.set()
        await self.open()
        await self.native_choice("catalog","native-catalog")
        value=await self.native_result("native-catalog")
        for name,call in (("inspect_app","native-app"),("inspect_operation","native-schema"),("measure","native-read")):
            selected,=[item["id"] for item in value["choices"] if item["name"]==name]
            await self.native_choice(selected,call)
            value=await self.native_result(call)
        self.assertEqual(value["observations"][-1]["result"]["state"],"confirmed_status_only")
        self.assertNotIn("data",value["observations"][-1]["result"])
        self.assertEqual(calls,[{}])
        request,=[p for p in signed if p["data"]["action"]=="call"]
        receipts=[p for p in signed if p["data"]["action"]=="receipt"]
        self.assertTrue(receipts)
        self.assertTrue(all(p["data"]["request_id"]==request["data"]["request_id"] for p in receipts))
        # A replayed provider function-call event never invokes the app or
        # asks for a second continuation.
        before=len([p for p in self.provider.commands if p["type"]=="response.create"])
        await self.native_choice(selected,"native-read")
        await asyncio.sleep(.10)
        self.assertEqual(calls,[{}])
        self.assertEqual(len([p for p in self.provider.commands if p["type"]=="response.create"]),before)
        await self.close()

    async def test_native_read_cancellation_never_sends_late_result(self):
        entered,release,calls,signed=self.native_fixture()
        await self.open()
        await self.native_choice("catalog","slow-catalog")
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,4))
            await self.hangup()
            # The user receives the terminal before the signed read drains.
            self.assertEqual(self.provider.close_count,1)
            self.assertTrue(self.native_reader.stopped.is_set())
            await asyncio.wait([self.runner],timeout=.1)
            self.assertFalse(self.runner.done())
            self.assertFalse(any(p["type"] in ("response.item.create","response.create") for p in self.provider.commands))
        finally:
            release.set()
        await asyncio.wait_for(self.runner,4)
        await asyncio.sleep(.10)
        self.assertFalse(any(p["type"]=="response.item.create" for p in self.provider.commands))
        self.assertFalse(any(p["type"]=="response.create" for p in self.provider.commands))
        self.assertEqual(self.provider.close_count,1)
        self.assertEqual(calls,[])

    async def test_standing_native_revocation_does_not_end_voice_or_expose_result(self):
        entered,release,calls,signed=self.native_fixture()
        await self.open()
        await self.native_choice("catalog","disabled-catalog")
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,4))
            self.agent.continuation(False)
        finally:
            release.set()
        self.assertEqual(await self.native_result("disabled-catalog"),{"state":"unavailable"})
        self.assertNotIn("Current measurement",str(self.provider.commands))
        self.assertEqual(self.provider.close_count,0)
        self.assertEqual(calls,[])
        await self.close()

    async def test_native_read_remote_revocation_withholds_delayed_response(self):
        entered,release,calls,signed=self.native_fixture()
        await self.open()
        await self.native_choice("catalog","revoked-catalog")
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait,4))
            # The worker has not received a local voice withdrawal. The
            # original server observer is already revoked.
            with self.hiring.db() as db:
                db.execute("UPDATE org_calls SET status='ended' WHERE ticket=%s",(self.grant.ticket,))
        finally:
            release.set()
        async with asyncio.timeout(8):
            while not self.runner.done() and self.provider.close_count==0:
                await asyncio.sleep(.02)
        await self.browser.close()
        await asyncio.wait_for(self.runner,4)
        self.assertNotIn("Current measurement",str(self.provider.commands))
        self.assertFalse(any(p["type"] in ("response.item.create","response.create") for p in self.provider.commands))
        self.assertEqual(calls,[])
        self.assertEqual(self.provider.close_count,1)

    async def test_browser_cannot_inject_context_or_dispatch_a_model(self):
        await self.open()
        forged="Browser injected context must not reach native Live."
        self.events.send(json.dumps(dict(type="session.thinking.append",content=forged,
                                        delegation_id=None,event_id="browser-forgery")))
        self.events.send(json.dumps(dict(type="response.create")))
        async with asyncio.timeout(6):
            while not self.runner.done() and self.provider.close_count==0:
                await asyncio.sleep(.02)
        await self.browser.close()
        await asyncio.wait_for(self.runner,4)
        self.assertNotIn(forged,str(self.provider.commands))
        self.assertFalse(any(e["type"]=="response.create" for e in self.provider.commands))
        self.assertEqual(self.calls,1)


@skipUnless(os.environ.get("STUDIO_TEST_PG_URL"),"Use disposable PostgreSQL")
class PostgresActorAudio(ActorAudio):
    def test_hard_stop_without_a_terminal_keeps_speech_for_the_next_dm(self):
        self.check_saved_speech(withdraw=False)

    def test_voice_withdrawal_after_unknown_close_keeps_speech_for_the_next_dm(self):
        self.check_saved_speech(withdraw=True)

    def check_saved_speech(self,*,withdraw):
        from tests.test_agent_anam_transport import cold_renderer
        from studio import agent_recall
        worker=self.live_fixture
        grant=worker.reserve()
        grant.dispatch()
        grant.settle({"session_id":SID},final=False)
        grant.begin_observer(SID)
        heard=dict(type="session.input_transcript.delta",event_id="in",start_ms=10,end_ms=50,delta=USER)
        draft=dict(type="session.output_transcript.delta",event_id="out",start_ms=100,end_ms=340,delta=HEARD)
        grant.remember_captions(SID,[heard,draft])
        ids=[self.speech(USER),self.draft()]
        def pins():
            with self.agent.store() as db:
                return [agent_recall.record_pin(db,key,self.agent) for key in ids]
        original=pins()
        self.assertTrue(all(original))
        worker.outside(grant.ticket,remote=SID)
        if withdraw:
            # Accounting still has an open call when the owner disables voice.
            grant.end_observer(SID,closed=False)
            self.assertFalse(agent_arrival.voice(self.agent,self.hiring.send,enabled=False)["enabled"])
            self.assertEqual(pins(),original)
            self.assertTrue(agent_arrival.voice(self.agent,self.hiring.send,enabled=True)["enabled"])
            self.assertFalse(grant.current())
            self.assertEqual(pins(),original)
        # A stopped worker may never record a terminal or run observer cleanup.
        worker.now=grant._record["expires"]+agent_live._GRACE+1
        with self.assertRaises(ValueError):
            grant.remember_captions(SID,[dict(draft,event_id="new")])
        self.enterContext(patch.dict(os.environ,{key:"" for key in live_fixture.accounts.NAMES}))
        cold_renderer(self,worker,grant._record["member"])
        self.agent=worker.agent
        self.assertEqual(worker.rows()[0]["state"],"open")
        self.assertEqual(pins(),original)
        self.assertEqual(agent_live.reconcile(self.agent,self.hiring.send),1)
        self.assertEqual(pins(),original)
        route="llama:local"
        with self.agent.store(write=True) as db:
            self.assertFalse(agent_live.funding(db,self.agent,worker.cfg))
            call=db.execute("""SELECT c.state,c.seconds,c.final,d.state FROM agent_live_calls c
                JOIN agent_direct_observers d ON d.ticket=c.ticket WHERE c.ticket=?""",(grant.ticket,)).fetchone()
            self.assertEqual(tuple(call),("ended",None,0,"unknown" if withdraw else "attached"))
            self.assertEqual([r[0] for r in db.execute("SELECT dispatches FROM agent_model_runs")],[1])
            agent_inference.grant(db,self.agent.actor,route=route,payer="local",private=True)
        self.assertFalse(any(packet["action"]=="deliver" for packet in self.hiring.sent))
        event=self.owner("What were you saying when we got cut off?")
        def check(visible,recent):
            items=[r for r in recent if r["source"]=="studio_calls"]
            self.assertEqual([r["id"] for r in items],ids)
            self.assertEqual([(r["text"],r["direction"],r["speech"]) for r in items],
                [(USER,"incoming","fragment"),(HEARD,"outgoing","playback_unconfirmed")])
        self.assertEqual(self.text_turn(check,route=route),event)
        self.assertFalse(any(text in str(self.hiring.sent) for text in (USER,HEARD)))
        self.agent.consume_observations([ids[1]],retain=False)
        self.assertEqual(pins(),[original[0],None])

    async def test_atomic_source_voice_snapshot_survives_concurrent_queued_withdrawal(self):
        await self.check_queued_withdrawal(supersede=False)

    async def test_superseded_source_snapshot_rechecks_both_withdrawals(self):
        await self.check_queued_withdrawal(supersede=True)

    async def check_queued_withdrawal(self,*,supersede):
        from threading import Event,get_ident
        from studio import cloud_apps,agent_observation_turn as attention
        from tests.native_pg_fixture import reopen_workspace
        # Cold shared authority is the same native workspace, not an image copy.
        previous=self.hiring.path
        ws=self.hiring.path=reopen_workspace(self,previous)
        previous.pool.close()
        # Use the call's real signed queue. A second relay has its own lock
        # and lets a periodic event sweep decide which snapshot we observe.
        with patch.object(agent_live_sdk,"_opened",wraps=agent_live_sdk._opened) as opening:
            selected,calls=await self.native_measurement()
        relay,=opening.call_args.args
        self.native_source_event=self.owner("Native source remains current.")
        await self.native_choice(selected,"read")
        self.assertEqual((await self.native_result("read"))["observations"][-1]["result"]["data"],{"count":42})
        first=self.owner("Exact retained source before concurrent correction.")
        self.catch()
        with self.agent.store() as db:
            key=next(i["id"] for i in attention.observations(db,self.agent,["studio_chat"]) if i["source_id"]==first)
        raw=self.grant.local_recall(json.dumps(dict(query="",cursor="",open=[key])))
        page=self.grant.current_recall(raw["result"],raw["pins"],raw["shared"])
        relay.remember_recall("recall",page,raw)
        entered,writing,withdrawn=Event(),Event(),Event()
        original,open_scope=cloud_apps.current_native_sources,ws.org_database
        reader_id=writer_id=None
        proofs=[]
        exchange=self.exchange
        def observe(packet):
            reply=exchange(packet)
            if get_ident()==reader_id and packet["action"]=="voice" and "sources" in packet["data"]:
                proofs.append(len(reply["result"]["sources"]["native"]))
                if supersede and len(proofs)==1:
                    # Let a real signed event page overtake this reply only
                    # after both corrections are committed. No local catch-up.
                    self.assertTrue(withdrawn.wait(5))
                    agent_messages.events(self.agent,agent_arrival.https(self.hiring.send.studio_origin))
            return reply
        def read():
            nonlocal reader_id
            reader_id=get_ident()
            return relay.current_tool_results({"recall","read"})
        def check(db,now,service,applicant,checks):
            # The live context refresh also checks shared sources. Only the
            # intended combined snapshot may release the queued withdrawal.
            if get_ident()!=reader_id or not checks:
                return original(db,now,service,applicant,checks)
            self.assertTrue(db.execute("SELECT 1 FROM org_calls WHERE ticket=%s AND status='live'",
                                       (self.grant.ticket,)).fetchone())
            entered.set()
            self.assertTrue(writing.wait(5))
            return original(db,now,service,applicant,checks)
        @contextmanager
        def checkout(write=False,**options):
            if write and get_ident()==writer_id and entered.is_set(): writing.set()
            with open_scope(write=write,**options) as db:
                yield db
        def withdraw():
            nonlocal writer_id
            self.assertTrue(entered.wait(5))
            writer_id=get_ident()
            for event in (self.native_source_event,first):
                with self.hiring.db() as db:
                    revision=org_store.settings(db)["version"]
                self.live_fixture.now+=1
                organization.act(NS(db_path=ws,model_provider="local"),
                    dict(action="message",version=revision,request_id=token_hex(16),member_id="coordinator",
                         body="Corrected original source.",supersedes=event),now=self.live_fixture.now)
            withdrawn.set()
        with (patch.object(cloud_apps,"current_native_sources",side_effect=check),
              patch.object(ws,"org_database",side_effect=checkout),patch.object(self,"exchange",observe)):
            reader=asyncio.create_task(relay._signed(read))
            writer=asyncio.create_task(asyncio.to_thread(withdraw))
            self.assertEqual(await asyncio.wait_for(reader,10),{"recall"} if supersede else {"recall","read"})
            await asyncio.wait_for(writer,10)
            self.assertEqual(proofs,[1,0] if supersede else [1])
        self.assertEqual(await asyncio.to_thread(relay.current_tool_results,{"recall","read"}),{"recall"})
        self.catch()
        self.assertEqual(await asyncio.to_thread(relay.current_tool_results,{"recall","read"}),set())
        cloud_voice.end(NS(swarm=NS(db_path=ws)),self.grant.ticket)
        with self.assertRaisesRegex(ValueError,"Check the current call authority"):
            await asyncio.to_thread(relay.current_tool_results,{"recall","read"})
        self.assertEqual(calls,[{}])

    async def asyncSetUp(self):
        from tests.test_agent_anam_transport import cold_renderer
        await super().asyncSetUp()
        cold_renderer(self,self.live_fixture,self.live_fixture.record()["member"])
        self.agent=self.live_fixture.agent
