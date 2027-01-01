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
from tests.borrowed_fixture import setup_fixture
from tests.anam_local import MEDIA, Session, text_client, tool, until
from tests.test_agent_anam import AVAILABLE


async def cached_renderer_context(live):
    # The callback is installed before the optional opening read. It may
    # still be running when media starts. Wait for publication, then let
    # one actual boundary check decide whether the source is authorized.
    await until(lambda:getattr(live.private_input_context,"__name__","")=="current_renderer_context")
    relay=live.private_input_context.__self__
    await until(lambda:relay.renderer_context is not None)
    return (await asyncio.to_thread(live.private_input_context,"",set()))[0]


@unittest.skipUnless(AVAILABLE and find_spec("agents"), "Install the optional call dependencies")
class SignedMedia(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from tests.test_agent_live import Live
        self.worker = setup_fixture(self,Live())
        member = self.worker.record()["member"]
        # Real calls use the accepted signed appearance. This transport
        # fixture isolates its exact public profile without legacy host maps.
        self.enterContext(patch.object(org_appearance,"persona",return_value=MEDIA))
        self.enterContext(patch.dict(os.environ,ANAM_API_KEY="unused-host-global-synthetic"))
        self.anam_key="synthetic-unique-worker-anam-key"
        agent_anam_account.configure(self.worker.agent,"renderer","test-org",value=self.anam_key,media=MEDIA)
        self.peer = Session()
        self.duration_seconds=7
        self.current_private=False
        self.requests, self.responses, self.external = [], [[tool()],["I hear you."]], []
        client = await self.enterAsyncContext(text_client(self.responses, self.requests))

        @asynccontextmanager
        async def connect(key, media, *, account, duration_current, speaker=None):
            self.assertTrue(callable(duration_current))
            self.assertEqual((key,media),(self.grant.api_key,MEDIA))
            self.assertEqual(account.key,self.anam_key)
            self.assertEqual(account.organization,"test-org")
            self.live = agent_anam.Conversation(client, self.peer.client, media, speaker=speaker,
                                    duration=lambda sid: self.duration_seconds if sid==self.peer.session_id else None)
            try:
                yield self.live
            finally:
                await self.live.close()

        self.enterContext(patch.object(agent_anam, "connect", connect))
        self.enterContext(patch.object(agent_arrival,"https",return_value=self.worker.f.send))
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
                if shared and data["type"]=="session.started":
                    from studio import org_spoken,org_voice_access
                    with self.worker.f.db() as db:
                        self.assertTrue(org_spoken.installed(db))
                        pin=org_voice_access.require(db,self.member,"test-build",meeting=True)
                        call,=db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,revision,
                            remote,deployment,live_seconds) VALUES(%s,%s,'Meet','ops',%s,%s, 'live',1,%s,'test-build',0) RETURNING id""",
                            (self.grant.ticket,self.member,self.worker.now,self.worker.now+1800,self.peer.session_id)).fetchone()
                        org_voice_access.bind(db,call,pin,operator=True,private_transcript=True)
                        org_appearance.bind_call(db,call,self.member)
                if self.current_private and data["type"]=="private":
                    self.worker.outside(self.grant.ticket,state="live",seconds=0,remote=self.peer.session_id)
                    with self.worker.f.db() as db:
                        db.execute("INSERT INTO org_private_voice_calls SELECT id FROM org_calls WHERE ticket=%s",(self.grant.ticket,))
                        db.execute("UPDATE org_calls SET sector=%s WHERE ticket=%s",(org_store.member(db,self.member)["sector"],self.grant.ticket))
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

    async def test_actual_meet_local_tool_result_remains_private_and_reopenable(self):
        from studio import agent_inference,agent_recall
        actor=self.worker.agent
        route="llama:private-meet-local-tool"
        with actor.store(write=True) as db:
            agent_inference.grant(db,actor.actor,route=route,private=True,calls=12,payer="own")
        actor.continuation(dict(route=route,effort="low",steps=3,budget_micros=0))
        actor.memory(enabled=True)
        self.assertEqual((await self.open())["type"],"session.started")
        self.assertEqual({tool["name"] for tool in self.grant.reminder_tools()},{"schedule_reminder","cancel_reminder"})
        now=self.worker.now
        for index,configured in enumerate((self.grant.api_key,self.anam_key)):
            refused=await asyncio.to_thread(self.grant.local_reminder,"schedule_reminder",f"secret-{index}",
                json.dumps(dict(at=now+60,reason="Remember "+configured)))
            self.assertIn("error",refused["result"])
            refused=await asyncio.to_thread(self.grant.local_notepad,f"secret-note-{index}",json.dumps(dict(text=configured)))
            self.assertIn("error",refused["result"])
        from studio import agent_reminders
        with actor.store() as db:
            self.assertFalse(agent_reminders.pending(db))
        reason="Review the violet shipment after the meeting."
        result=await asyncio.to_thread(self.grant.local_reminder,"schedule_reminder","real-local-callback",
            json.dumps(dict(at=now+60,reason=reason)))
        self.assertEqual(result["result"]["at"],now+60)
        row,=actor.history(reason)["personal"]["items"]
        self.assertEqual((row["source_kind"],row["tool"],row["at"]),("tool_result","schedule_reminder",now))
        self.assertEqual((row["source"],row.get("source_context")),("work","meet"))
        self.assertIn(result["result"]["id"],row["text"])
        with actor.store() as db:
            self.assertEqual(agent_recall.model_page(db,actor,dict(query="",cursor="",open=[row["id"]]))["items"],[row])
            self.assertNotIn(reason,json.dumps(agent_inference.export_state(db,actor.actor)))
        self.assertNotIn(reason,str(self.external))
        canceled=await asyncio.to_thread(self.grant.local_reminder,"cancel_reminder","real-local-cancel",
            json.dumps(dict(id=result["result"]["id"])))
        self.assertEqual(canceled["result"],dict(canceled=result["result"]["id"]))
        self.assertEqual({item["tool"] for item in actor.history(reason)["personal"]["items"]},
                         {"schedule_reminder","cancel_reminder"})
        note="Private indigo follow-up."
        note_result=await asyncio.to_thread(self.grant.local_notepad,"real-local-notepad",
            json.dumps(dict(text=note)))
        self.assertEqual(note_result["result"],dict(id="working-notepad",updated=True))
        edit,=[r for r in actor.history("write_notepad")["personal"]["items"] if r.get("tool")=="write_notepad"]
        self.assertNotIn(note,edit["text"])
        self.assertEqual((edit["source"],edit.get("source_context")),("work","meet"))
        with actor.store() as db:
            pad,=agent_recall.model_page(db,actor,dict(query="",cursor="",open=["working-notepad"]))["items"]
            self.assertEqual(pad["text"],note)
            self.assertNotIn(note,json.dumps(agent_inference.export_state(db,actor.actor)))
        self.assertNotIn(note,str(self.external))
        from studio import agent_context
        entries=actor.history(reason)["personal"]["items"]+[edit]
        ids=[item["id"] for item in entries]
        selector=json.dumps(dict(query="",cursor="",open=ids))
        recalled=await asyncio.to_thread(self.grant.local_recall,selector)
        self.assertEqual({item["id"] for item in recalled["result"]["items"]},set(ids))
        self.assertEqual(agent_context.families(recalled["pins"]),{"work"})
        self.assertTrue(self.grant.context_access(["work"],pins=recalled["pins"]))
        self.assertFalse(self.grant.context_access(["effect"],pins=recalled["pins"]))
        unknown=ids[0].rsplit(":",1)[0]+":999"
        self.assertFalse(self.grant.context_access(["work"],pins={unknown:recalled["pins"][ids[0]]}))
        current=await asyncio.to_thread(self.grant.current_recall,recalled["result"],recalled["pins"],recalled["shared"])
        self.assertEqual(current,recalled["result"])
        self.assertNotIn(note,str(self.external))
        actor.continuation(False)
        refused=await asyncio.to_thread(self.grant.local_reminder,"schedule_reminder","revoked-own-standing",
            json.dumps(dict(at=now+60,reason="Not authorized")))
        self.assertIn("error",refused["result"])
        await self.commands.put(dict(type="session.close"))
        await self.ledger()
        self.assertIsNone(await asyncio.to_thread(self.grant.local_reminder,"schedule_reminder","closed-timer",
            json.dumps(dict(at=now+60,reason="Closed session"))))
        self.assertIsNone(await asyncio.to_thread(self.grant.local_notepad,"closed-pad",json.dumps(dict(text="Closed session"))))
        with actor.store() as db:
            self.assertFalse(agent_reminders.pending(db))
            self.assertEqual(agent_recall.model_page(db,actor,dict(query="",cursor="",open=["working-notepad"]))["items"][0]["text"],note)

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

    async def test_meet_native_catalog_reaches_only_current_actor_renderer_brain(self):
        from types import SimpleNamespace as NS
        from studio import app_native,cloud_assembly,org_apps
        app=app_native.App("studio.measurement","Exact native measurement","Current native measurement.",
            lambda ctx:[app_native.Tool("measure","Measure","Read the count.",
                lambda ctx,args:app_native.Reply("Current count",dict(count=42)),
                recheck=lambda ctx,stamp:True)] if ctx.agent else [])
        hub=org_apps.Hub(native=(app,))
        service=NS(swarm=NS(db_path=self.worker.f.path,model_provider="local",org_apps=hub),
                   config=NS(deployment="test-build"),apps=hub)
        original=self.worker.f.send
        def exchange(packet):
            if packet["action"]=="voice" and "sources" in packet["data"]:
                from functools import partial
                from studio import org_arrival_mail
                with org_store.database(self.worker.f.path,write=not org_arrivals.read_only(packet)) as db:
                    return org_arrivals.exchange(db,self.worker.now,packet,
                        deployment="test-build",handler=partial(org_arrival_mail.handle,service=service))
            return cloud_assembly.exchange(service,packet) if packet["action"]=="apps" else original(packet)
        exchange.studio_origin=original.studio_origin
        self.enterContext(patch.object(agent_arrival,"https",return_value=exchange))
        self.enterContext(patch.object(cloud_assembly,"time",NS(time=lambda:self.worker.now)))
        self.worker.agent.continuation(dict(route=self.worker.cfg.live_route,effort="low",steps=9,
            budget_micros=100000,studio_actions=["apps"]))
        self.responses[:]=[[dict(tool(),name="studio_native",arguments='{"choice":"catalog","arguments":""}')],
                           ["I have the catalog."]]
        self.assertEqual((await self.open())["type"],"session.started")
        await self.peer.words("user1","Check the native catalog.")
        await until(lambda:len(self.requests)==2 and self.live.reply.done(),duration=6)
        self.assertIn("Exact native measurement",str(self.requests[1]["input"]))
        self.assertNotIn("Exact native measurement",str(self.external))
        self.assertNotIn("studio_native",str(self.external))
        await self.commands.put(dict(type="session.close"))
        await self.ledger()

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
            def draft():
                return next((item for item in self.worker.agent.history("hear you")["personal"]["items"]
                             if item["source"]=="meet_calls" and item.get("speech")=="playback_unconfirmed"),None)
            await until(draft)
            self.assertFalse(self.pump.done())
            outgoing=draft()["id"]
            self.assertEqual(self.worker.agent.open_observations([outgoing])["items"][0]["role"],"draft")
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
                [("user_complete","Can you hear me?"),("draft","I hear you.")])

    async def test_matched_provider_output_before_audio_and_known_close_before_quiet(self):
        from studio import agent_call_memory,agent_recall
        self.responses[:]=[["A larch matched synthetic answer."]]
        self.assertEqual((await self.open())["type"],"session.started")
        await self.peer.words("meet-user","A question about larch.")
        await until(lambda:self.peer.speech and self.peer.speech[0].done.is_set())
        def outgoing():
            return [row for row in self.worker.agent.history("larch")["personal"]["items"]
                    if row["source"]=="meet_calls" and row.get("speech")=="playback_unconfirmed"]
        # Model text alone and a wrong provider utterance never qualify.
        self.assertFalse(outgoing())
        await self.peer.words("wrong","A larch matched synthetic answer.","assistant",
                              utterance_id="wrong-stream")
        self.assertFalse(outgoing())
        talk=self.peer.speech[0].correlation_id
        async def chunk(index,content,final=False):
            await self.peer.data("speechText",message_id="matched",role="assistant",content=content,
                                 content_index=index,end_of_speech=final,utterance_id=talk)
        await chunk(0,"A larch matched")
        await until(lambda:any(row.get("delivery")=="provider_fragment" for row in outgoing()))
        fragment,=outgoing()
        self.assertEqual(fragment["timing"],"unobserved")
        with self.worker.agent.store() as db:
            fragment_pin=agent_recall.record_pin(db,fragment["id"],self.worker.agent)
        await chunk(0,"A larch matched")  # Exact duplicate does not duplicate memory.
        await chunk(1," synthetic answer.",True)
        await until(lambda:any(row.get("delivery")=="provider_generated" for row in outgoing()))
        initial,=outgoing()
        self.assertEqual(initial["id"],fragment["id"])
        self.assertEqual((initial["direction"],initial["delivery"],initial["timing"]),
                         ("outgoing","provider_generated","unobserved"))
        self.assertFalse(self.pump.done())
        with self.worker.agent.store() as db:
            pin=agent_recall.record_pin(db,initial["id"],self.worker.agent)
        self.assertTrue(pin)
        self.assertNotEqual(pin,fragment_pin)
        self.peer.tone(9)
        await until(lambda:self.live.said)
        self.assertGreater(self.live.said[1],self.live.said[0])
        await self.commands.put(dict(type="session.close"))
        await self.ledger()
        final,=outgoing()
        self.assertEqual(final["id"],initial["id"])
        row,=self.worker.agent.open_observations([initial["id"]])["items"]
        self.assertGreater(row["end"],row["start"])
        self.assertEqual(row["delivery"],"provider_generated")
        self.assertNotIn("timing",row)
        with self.worker.agent.store() as db:
            self.assertNotEqual(agent_recall.record_pin(db,initial["id"],self.worker.agent),pin)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions WHERE role LIKE 'draft%'").fetchone()[0],1)
        self.assertFalse(any(row["type"] in agent_call_memory.RENDERER_OUTPUTS for row in self.external))
        self.assertNotIn("matched synthetic answer",str(self.worker.f.sent))

    async def test_interrupted_provider_output_stays_unconfirmed_and_discard_sticks(self):
        from studio import agent_call_memory
        self.responses[:]=[["Larch interrupted output."],["Larch discarded output."]]
        self.assertEqual((await self.open())["type"],"session.started")
        def drafts():
            return [row for row in self.worker.agent.history("larch")["personal"]["items"]
                    if row["source"]=="meet_calls" and row.get("speech")=="playback_unconfirmed"]
        await self.peer.words("first","Larch first question.")
        await until(lambda:self.peer.speech and self.peer.speech[0].done.is_set())
        first_talk=self.peer.speech[0].correlation_id
        async def first_chunk(interrupted=False):
            await self.peer.data("speechText",message_id="first-output",role="assistant",
                content="Larch interrupted",content_index=0,end_of_speech=False,
                utterance_id=first_talk,interrupted=interrupted)
        await first_chunk()
        await until(lambda:any(row.get("delivery")=="provider_fragment" for row in drafts()))
        first,=drafts()
        # Exact same content, new provider interruption flag.
        await first_chunk(interrupted=True)
        await until(lambda:any(row.get("delivery")=="interrupted" for row in drafts()))
        self.assertEqual(drafts()[0]["id"],first["id"])
        await self.peer.words("second","Larch second question.")
        await until(lambda:len(self.peer.speech)==2 and self.peer.speech[1].done.is_set())
        await self.peer.words("second-output","Larch discarded output.","assistant",
                              utterance_id=self.peer.speech[1].correlation_id)
        await until(lambda:len(drafts())==2 and all(row.get("delivery")!="provider_fragment" for row in drafts()))
        discard=next(row["id"] for row in drafts() if row["id"]!=first["id"])
        self.worker.agent.consume_observations([discard],retain=False)
        self.peer.tone(9)
        await until(lambda:self.live.said)
        self.peer.tone(25,silent=True)
        await until(lambda:self.live.caption is None)
        await self.commands.put(dict(type="session.close"))
        await self.ledger()
        self.assertEqual([row["id"] for row in drafts()],[first["id"]])
        self.assertFalse(self.worker.agent.open_observations([discard])["items"])
        self.assertFalse(any(row["type"] in agent_call_memory.RENDERER_OUTPUTS for row in self.external))

    async def test_correlated_provider_gap_preserves_prefix_not_fabricated_aggregate(self):
        from studio import agent_call_memory
        self.responses[:]=[["Larch intended worker wording."]]
        self.assertEqual((await self.open())["type"],"session.started")
        await self.peer.words("meet-user","Larch question.")
        await until(lambda:self.peer.speech and self.peer.speech[0].done.is_set())
        talk=self.peer.speech[0].correlation_id
        async def chunk(key,index,value,final=False,utterance=talk):
            await self.peer.data("speechText",message_id=key,role="persona",content=value,
                content_index=index,end_of_speech=final,utterance_id=utterance)
        def outgoing():
            return [row for row in self.worker.agent.history("larch")["personal"]["items"]
                    if row["source"]=="meet_calls" and row.get("speech")=="playback_unconfirmed"]
        await chunk("wrong",0,"Larch uncorrelated prefix",utterance="wrong")
        await chunk("wrong",1," fabricated ending",True)
        self.assertFalse(outgoing())
        await chunk("gap",0,"Larch authentic prefix")
        await until(outgoing)
        first,=outgoing()
        self.assertEqual(first["delivery"],"provider_fragment")
        await chunk("gap",2," fabricated ending",True)
        await chunk("gap",1," late missing part",True)
        await self.commands.put(dict(type="session.close"))
        await self.ledger()
        final,=outgoing()
        self.assertEqual(final["id"],first["id"])
        self.assertEqual(final["delivery"],"provider_fragment")
        self.assertIn("Larch authentic prefix",final["text"])
        self.assertNotIn("fabricated",final["text"])
        self.assertNotIn("late missing",final["text"])
        self.assertFalse(any(row["type"] in agent_call_memory.RENDERER_OUTPUTS for row in self.external))

    async def test_correlated_provider_partial_discard_and_unknown_terminal(self):
        from studio import agent_call_memory,agent_recall
        self.duration_seconds=None
        self.responses[:]=[["Larch synthetic partial answer."],["Larch second synthetic partial."]]
        self.assertEqual((await self.open())["type"],"session.started")
        await self.peer.words("meet-user","Larch question.")
        await until(lambda:self.peer.speech and self.peer.speech[0].done.is_set())
        talk=self.peer.speech[0].correlation_id
        async def chunk(index,value,final=False):
            await self.peer.data("speechText",message_id="partial-output",role="persona",content=value,
                content_index=index,end_of_speech=final,utterance_id=talk)
        def outgoing():
            return [row for row in self.worker.agent.history("larch")["personal"]["items"]
                    if row["source"]=="meet_calls" and row.get("speech")=="playback_unconfirmed"]
        await chunk(0,"Larch synthetic partial")
        await until(outgoing)
        first,=outgoing()
        self.worker.agent.consume_observations([first["id"]],retain=False)
        await chunk(1," answer.",True)
        await self.peer.words("meet-second","Larch second question.")
        await until(lambda:len(self.peer.speech)==2 and self.peer.speech[1].done.is_set())
        await self.peer.data("speechText",message_id="second-partial",role="persona",
            content="Larch second synthetic",content_index=0,end_of_speech=False,
            utterance_id=self.peer.speech[1].correlation_id)
        await until(outgoing)
        second,=outgoing()
        self.assertNotEqual(first["id"],second["id"])
        self.assertEqual(second["delivery"],"provider_fragment")
        with self.worker.agent.store() as db:
            pin=agent_recall.record_pin(db,second["id"],self.worker.agent)
            self.assertTrue(pin)
        await self.commands.put(dict(type="session.close"))
        await asyncio.wait_for(self.pump,5)
        self.assertEqual(outgoing(),[second])
        with self.worker.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM agent_direct_observers WHERE ticket=?",
                                        (self.grant.ticket,)).fetchone()[0],"unknown")
            self.assertIsNone(agent_recall.record_pin(db,first["id"],self.worker.agent))
            self.assertEqual(agent_recall.record_pin(db,second["id"],self.worker.agent),pin)
            rows=db.execute("SELECT role,body FROM agent_private_captions WHERE role LIKE 'draft%' AND body!=''")
            self.assertEqual(list(map(tuple,rows)),[("draft_partial","Larch second synthetic")])
        self.assertTrue(any(row.get("speech")=="complete" for row in self.worker.agent.history("larch")["personal"]["items"]))
        self.assertFalse(any(row["type"] in agent_call_memory.RENDERER_OUTPUTS for row in self.external))

    async def test_meet_unknown_terminal_preserves_emitted_draft_and_received_speech(self):
        from studio import agent_recall
        self.duration_seconds=None
        self.responses[:]=[["A local answer about larch."]]
        self.assertEqual((await self.open())["type"],"session.started")
        await self.peer.words("meet-user","A question about larch.")
        await until(lambda:self.peer.speech and self.peer.speech[0].done.is_set())
        self.peer.tone(9)
        await until(lambda:self.live.said)
        await self.peer.words("meet-answer","A local answer about larch.","assistant",
                              utterance_id=self.peer.speech[0].correlation_id)
        def records():
            return {row["speech"]:row for row in self.worker.agent.history("larch")["personal"]["items"]
                    if row["source"]=="meet_calls"}
        await until(lambda:records().get("playback_unconfirmed",{}).get("delivery")=="provider_generated")
        provisional=records()["playback_unconfirmed"]["id"]
        self.peer.tone(25,silent=True)
        await until(lambda: set(records())=={"complete","playback_unconfirmed"} and
                    "delivery" not in records()["playback_unconfirmed"])
        self.assertEqual(records()["playback_unconfirmed"]["id"],provisional)
        items=records()
        draft=items["playback_unconfirmed"]["id"]
        received=items["complete"]["id"]
        self.assertFalse(self.pump.done())
        with self.worker.agent.store() as db:
            pin=agent_recall.record_pin(db,draft,self.worker.agent)
            self.assertTrue(pin)
        await self.commands.put(dict(type="session.close"))
        await asyncio.wait_for(self.pump,5)
        with self.worker.agent.store() as db:
            self.assertEqual(db.execute("SELECT state FROM agent_direct_observers WHERE ticket=?",(self.grant.ticket,)).fetchone()[0],"unknown")
            self.assertEqual(agent_recall.record_pin(db,draft,self.worker.agent),pin)
            self.assertTrue(agent_recall.record_pin(db,received,self.worker.agent))
        self.assertEqual(records(),items)
        self.assertNotIn("question about larch",str(self.worker.f.sent))
        self.assertNotIn("answer about larch",str(self.worker.f.sent))
        self.peer.client.connect_async.assert_awaited_once()

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_RTC")=="1", "Requires local WebRTC")
    async def test_private_peer_survives_the_signalling_reply(self):
        from aiortc import AudioStreamTrack, RTCPeerConnection, RTCConfiguration, RTCSessionDescription, VideoStreamTrack
        from tests.anam_local import local_camera_peer
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        from tests.test_client_turn import DATA
        self.enterContext(patch.dict(os.environ, ANAM_TURN=json.dumps(DATA)))
        # Exercise the actual signed worker-tool receipt, not an old raw
        # model response sent to the browser.
        from types import SimpleNamespace as NS
        from functools import partial
        from studio import org_arrival_mail
        self.current_private=True
        self.assertTrue(agent_arrival.voice(self.worker.agent,self.worker.f.send,enabled=True,worker=True)["worker"])
        service=NS(config=NS(deployment="test-build"),vault=NS(metadata=lambda:dict(revision=1)))
        interleaved=[]
        def exchange(packet):
            read_only=org_arrivals.read_only(packet)
            with org_store.database(self.worker.f.path,write=not read_only) as db:
                if read_only:self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                response=org_arrivals.exchange(db,self.worker.now,packet,deployment="test-build",
                  handler=partial(org_arrival_mail.handle,service=service))
            if "tool" in packet["data"]:
                # Force the remote watchdog to check while the committed
                # tool's exact receipt is still awaiting its local ACK.
                self.assertTrue(self.grant.observer_current())
                interleaved.append(packet["data"]["tool"]["call_id"])
            return response
        exchange.studio_origin=self.worker.f.send.studio_origin
        self.enterContext(patch.object(agent_arrival,"https",return_value=exchange))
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
            self.assertEqual(result["id"],self.peer.session_id)
            self.assertEqual(await events.get(),dict(type="session.started"))
            self.assertEqual(await events.get(),dict(type="studio.display",agent_camera=True,agent_camera_id="t0"))
            channel.send(json.dumps(dict(type="studio.display.ack",id="t0")))
            await until(lambda:self.live.camera)
            self.assertTrue(self.requests)
            self.assertNotIn(self.anam_key,str(self.external))
            self.assertFalse(self.pump.done())
            await self.peer.mic.get()
            channel.send(json.dumps(dict(type="session.close")))
            terminal=await events.get()
            self.assertEqual(terminal,dict(type="session.closed",reason="close_requested",usage=dict(seconds=7)))
            await browser.close()
            await self.ledger()
            self.assertEqual(interleaved,["t0"])
            with self.worker.f.db() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT request FROM org_voice_tools")],["t0"])

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_RTC")=="1", "Requires local WebRTC")
    async def test_cached_group_source_withdrawn_during_renderer_observer(self):
        from aiortc import AudioStreamTrack,RTCPeerConnection,RTCConfiguration,RTCSessionDescription,VideoStreamTrack
        from tests.anam_local import local_camera_peer
        from tests.test_client_turn import DATA
        from types import SimpleNamespace as NS
        from studio import agent_messages,organization,org_arrival_mail
        self.current_private=True
        self.responses[:]=[["Hello."],[]]
        self.worker.agent.memory(enabled=True)
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        self.enterContext(patch.dict(os.environ,ANAM_TURN=json.dumps(DATA)))
        def action(op,**fields):
            with self.worker.f.db() as db:
                version=org_store.settings(db)["version"]
            self.worker.now+=1
            return organization.act(NS(db_path=self.worker.f.path,model_provider="local"),
                dict(action=op,version=version,request_id=f"cache-{self.worker.now}",**fields),now=self.worker.now)
        room=action("create_group",title="Workshop",members=[self.member])["group_id"]
        secret="Exact cached group source."
        action("group_message",group_id=room,revision=1,body=secret)
        action("message",member_id=self.member,body="Independent private owner source.")
        def exchange(packet):
            with self.worker.f.db() as db:
                from functools import partial
                service=NS(config=NS(deployment="test-build"))
                return org_arrivals.exchange(db,self.worker.now,packet,
                    handler=partial(org_arrival_mail.handle,service=service),deployment="test-build")
        exchange.studio_origin=self.worker.f.send.studio_origin
        self.enterContext(patch.object(agent_arrival,"https",return_value=exchange))
        agent_messages.catch_up(self.worker.agent,exchange)
        browser=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(browser.close)
        channel=browser.createDataChannel("oai-events")
        browser.addTrack(AudioStreamTrack())
        browser.addTrack(VideoStreamTrack())
        async with asyncio.timeout(15):
            await browser.setLocalDescription(await browser.createOffer())
            result=await self.open(browser.localDescription.sdp)
            self.assertEqual(result["type"],"private")
            await browser.setRemoteDescription(RTCSessionDescription(type="answer",sdp=result["sdp"]))
            context=await cached_renderer_context(self.live)
            self.assertIn(secret,context)
            from threading import get_ident
            changed=False
            boundary_thread=None
            def check():
                nonlocal boundary_thread
                boundary_thread=get_ident()
                return self.live.private_input_context("",set())[0]
            original=exchange
            def withdraw(packet):
                nonlocal changed
                if (get_ident()==boundary_thread and packet["action"]=="voice" and packet["data"].get("sources")
                        and not changed):
                    changed=True
                    action("remove_group",members=[self.member],group_id=room,revision=1)
                return original(packet)
            withdraw.studio_origin=exchange.studio_origin
            with patch.object(agent_arrival,"https",return_value=withdraw):
                for _ in range(20):
                    context=await asyncio.to_thread(check)
                    if changed:
                        break
                    await asyncio.sleep(.04)
                self.assertTrue(changed)
                self.assertNotIn(secret,context)
                bodies=json.loads(context[context.index("[{"):])
                self.assertEqual([(body["source"],body["audience"],body["sender"],body["text"])
                                  for body in bodies],
                                 [("studio_chat","direct","owner","Independent private owner source.")])
            from studio.agent_studio_turn import read_current
            self.assertTrue(await asyncio.to_thread(read_current,self.grant.observer_current,self.grant.current))
            await until(lambda:channel.readyState=="open")
            channel.send(json.dumps(dict(type="session.close")))
            await self.ledger()

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_RTC")=="1", "Requires local WebRTC")
    async def test_joint_renderer_context_and_recall_withdrawn_during_observer(self):
        from threading import get_ident
        from types import SimpleNamespace as NS
        from studio import agent_messages,organization,org_arrival_mail
        from tests.anam_local import local_camera_peer,tool
        from tests.test_client_turn import DATA
        from aiortc import AudioStreamTrack,RTCPeerConnection,RTCConfiguration,RTCSessionDescription,VideoStreamTrack
        self.current_private=True
        self.worker.agent.memory(enabled=True)
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        self.enterContext(patch.dict(os.environ,ANAM_TURN=json.dumps(DATA)))
        def action(op,**fields):
            with self.worker.f.db() as db:
                version=org_store.settings(db)["version"]
            self.worker.now+=1
            return organization.act(NS(db_path=self.worker.f.path,model_provider="local"),
                dict(action=op,version=version,request_id=f"mixed-{self.worker.now}",**fields),now=self.worker.now)
        room=action("create_group",title="Workshop",members=[self.member])["group_id"]
        secret="Mixed ambient exact cached group source."
        action("group_message",group_id=room,revision=1,body=secret)
        retained="Independent owner source for explicit recall."
        source=action("message",member_id=self.member,body=retained)["event_id"]
        def exchange(packet):
            with self.worker.f.db() as db:
                from functools import partial
                service=NS(config=NS(deployment="test-build"))
                return org_arrivals.exchange(db,self.worker.now,packet,
                    handler=partial(org_arrival_mail.handle,service=service),deployment="test-build")
        exchange.studio_origin=self.worker.f.send.studio_origin
        self.enterContext(patch.object(agent_arrival,"https",return_value=exchange))
        agent_messages.catch_up(self.worker.agent,exchange)
        from studio import agent_observation_turn as attention
        with self.worker.agent.store() as db:
            key=next(i["id"] for i in attention.observations(db,self.worker.agent,["studio_chat"]) if i["source_id"]==source)
        args=json.dumps(dict(query="",cursor="",open=[key]))
        self.responses[:]=[[],[dict(tool(),name="local_recall",arguments=args)],[]]
        browser=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(browser.close)
        channel=browser.createDataChannel("oai-events")
        browser.addTrack(AudioStreamTrack());browser.addTrack(VideoStreamTrack())
        async with asyncio.timeout(15):
            await browser.setLocalDescription(await browser.createOffer())
            result=await self.open(browser.localDescription.sdp)
            self.assertEqual(result["type"],"private")
            await browser.setRemoteDescription(RTCSessionDescription(type="answer",sdp=result["sdp"]))
            context=await cached_renderer_context(self.live)
            self.assertIn(secret,context)
            await until(lambda:len(self.requests)>=1 and self.live.reply.done())
            callback=self.live.private_input_context
            boundary_thread=None
            changed=False
            snapshots=[]
            def wrapped(query,ids,**kwargs):
                nonlocal boundary_thread
                if ids:
                    boundary_thread=get_ident()
                try:
                    return callback(query,ids,**kwargs)
                finally:
                    boundary_thread=None
            self.live.private_input_context=wrapped
            original=exchange
            def withdraw(packet):
                nonlocal changed
                if boundary_thread==get_ident() and packet["action"]=="voice" and packet["data"].get("sources"):
                    snapshots.append(packet["data"]["sources"])
                    if not changed:
                        changed=True
                        action("remove_group",members=[self.member],group_id=room,revision=1)
                return original(packet)
            withdraw.studio_origin=exchange.studio_origin
            with patch.object(agent_arrival,"https",return_value=withdraw):
                await self.peer.words("mixed-user","Check the owner source.")
                await until(lambda:len(self.requests)>=3 and self.live.reply.done())
            self.assertTrue(changed)
            actual=self.requests[2]
            # A concurrent signed replay may supersede a response; the
            # bounded readback repeats the identical coherent source request.
            self.assertTrue(1<=len(snapshots)<=3)
            self.assertTrue(all(check==snapshots[0] for check in snapshots))
            await until(lambda:channel.readyState=="open")
            channel.send(json.dumps(dict(type="session.close")))
            await self.ledger()
            self.assertNotIn(secret,actual["instructions"])
            self.assertIn(retained,str(actual["input"]))
            self.assertNotIn(secret,str(self.external))
            self.assertNotIn(retained,str(self.external))

    @unittest.skipUnless(os.environ.get("STUDIO_TEST_RTC")=="1", "Requires local WebRTC")
    async def test_authenticated_complete_user_message_is_memory_before_billing(self):
        from aiortc import AudioStreamTrack, RTCPeerConnection, RTCConfiguration, RTCSessionDescription, VideoStreamTrack
        from tests.anam_local import local_camera_peer
        from tests.test_client_turn import DATA
        from studio.agent import Agent
        self.current_private=True
        self.duration_seconds=None
        self.responses[:]=[["Hello."],["I hear you."]]
        self.worker.agent.memory(enabled=True)
        self.enterContext(local_camera_peer(patch))
        self.enterContext(patch("aioice.ice.get_host_addresses",return_value=["127.0.0.1"]))
        self.enterContext(patch.dict(os.environ, ANAM_TURN=json.dumps(DATA)))
        self.enterContext(patch.object(agent_arrival,"https",return_value=self.worker.f.send))
        browser=RTCPeerConnection(RTCConfiguration(iceServers=[]))
        self.addAsyncCleanup(browser.close)
        browser_messages=[]
        channel=browser.createDataChannel("oai-events")
        channel.on("message",lambda data:browser_messages.append(json.loads(data)))
        browser.addTrack(AudioStreamTrack())
        browser.addTrack(VideoStreamTrack())
        from studio import agent_recall
        first="Anam completed spoken larch"
        actual=first+" observation."
        def observed(expected=actual,speech="complete"):
            history=Agent(self.worker.agent.path).history("larch")["personal"]["items"]
            match=[row for row in history if row["source"]=="studio_calls" and expected in row["text"]]
            if not match:
                return None
            self.assertEqual(len(match),1)
            item,=self.worker.agent.open_observations([match[0]["id"]])["items"]
            if item["speech"]!=speech or item["text"]!=expected:
                return None
            self.assertEqual(item["timing"],"unobserved")
            self.assertEqual(item["text"],expected)
            return match[0]["id"]
        async with asyncio.timeout(15):
            await browser.setLocalDescription(await browser.createOffer())
            result=await self.open(browser.localDescription.sdp)
            self.assertEqual(result["type"],"private")
            await browser.setRemoteDescription(RTCSessionDescription(type="answer",sdp=result["sdp"]))
            await self.peer.mic.get()
            await until(lambda:len(self.requests)==1)
            baseline=len(self.requests)
            # Actual SDK emits id/index stream callbacks before its complete
            # aggregate. Duplicate fragment must never double the final body.
            async def chunk(key,index,text,final=False,**flags):
                await self.peer.data("speechText",message_id=key,role="user",content=text,
                                     content_index=index,end_of_speech=final,**flags)
            await chunk("received-user",0,first)
            await until(lambda:observed(first,"fragment"),duration=6)
            partial=observed(first,"fragment")
            with self.worker.agent.store() as db:
                old_pin=agent_recall.record_pin(db,partial,self.worker.agent)
            await chunk("received-user",0,first)
            await chunk("received-user",1," observation.",True)
            await chunk("received-user",1," observation.",True)
            await until(observed,duration=6)
            source=observed()
            self.assertEqual(source,partial)
            with self.worker.agent.store() as db:
                self.assertNotEqual(agent_recall.record_pin(db,source,self.worker.agent),old_pin)
            self.assertFalse(self.pump.done())
            await until(lambda:len(self.requests)==baseline+1)
            await until(lambda:len(self.peer.speech)>=2 and self.peer.speech[-1].done.is_set())
            self.peer.tone(9)
            await until(lambda:self.live.said)
            await self.peer.words("answered-user","I hear you.","assistant",
                                  utterance_id=self.peer.speech[-1].correlation_id)
            self.peer.tone(25,silent=True)
            def outgoing():
                return next((item for item in self.worker.agent.history("hear you")["personal"]["items"]
                             if item["source"]=="studio_calls" and item.get("speech")=="playback_unconfirmed"),None)
            # Wait for media timing to refine the provider text before pinning it.
            await until(lambda:outgoing() and "delivery" not in outgoing())
            draft=outgoing()["id"]
            with self.worker.agent.store() as db:
                pin=agent_recall.record_pin(db,draft,self.worker.agent)
                self.assertTrue(pin)
            self.assertFalse(self.pump.done())
            # Preserve actual prefixes after gaps, explicit interruption or
            # a missing terminal receipt; never qualify the SDK aggregate.
            await chunk("gap",0,"Larch gapped prefix")
            await chunk("gap",2," fabricated ending",True)
            await chunk("interrupt",0,"Larch interrupted fragment",True,interrupted=True)
            await chunk("conflict",0,"Larch original prefix")
            await chunk("conflict",0,"Larch changed prefix")
            await chunk("conflict",1," fabricated ending",True)
            await chunk("discard",0,"Larch explicitly discarded partial")
            await until(lambda:observed("Larch explicitly discarded partial","fragment"))
            discarded=observed("Larch explicitly discarded partial","fragment")
            self.worker.agent.consume_observations([discarded],retain=False)
            await chunk("discard",1," later captured words",True,interrupted=True)
            await chunk("loss",0,"Larch receipt lost partial")
            await until(lambda:observed("Larch receipt lost partial","fragment"))
            self.assertEqual(len(self.requests),baseline+1)
            self.assertNotIn(actual,str(browser_messages))
            self.assertNotIn(actual,str(self.external))
            self.assertNotIn(actual,str(self.worker.f.sent))
            channel.send(json.dumps(dict(type="session.close")))
            await until(lambda:any(e["type"]=="session.closed" for e in browser_messages),duration=5)
            await browser.close()
            await self.pump
        self.assertEqual(observed(),source)
        self.assertEqual(outgoing()["id"],draft)
        with self.worker.agent.store() as db:
            self.assertEqual(agent_recall.record_pin(db,draft,self.worker.agent),pin)
            call=db.execute("SELECT seconds,final FROM agent_live_calls WHERE ticket=?",(self.grant.ticket,)).fetchone()
            self.assertEqual(tuple(call),(None,0))
            self.assertEqual(db.execute("SELECT state FROM agent_direct_observers WHERE ticket=?",(self.grant.ticket,)).fetchone()[0],"unknown")
            self.assertFalse(self.worker.agent.open_observations([discarded])["items"])
            rows=db.execute("SELECT role,body FROM agent_private_captions WHERE ticket=? AND body!='' ORDER BY rowid",(self.grant.ticket,)).fetchall()
            self.assertEqual([tuple(row) for row in rows],[("user_complete",actual),("draft","I hear you."),("user_partial","Larch gapped prefix"),
                ("user_partial","Larch interrupted fragment"),("user_partial","Larch original prefix"),
                ("user_partial","Larch receipt lost partial")])
        self.peer.client.connect_async.assert_awaited_once()
        self.assertNotIn(actual,str(browser_messages))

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


def cold_renderer(testcase,worker,member):
    """Reconnect the same named operator slot after configuring its renderer."""
    from studio.agent import Agent
    from studio import agent_cloud
    from tests.test_agent_hiring import PARENT
    hiring=worker.f
    identity=worker.agent.identity
    hiring.fleet=agent_cloud.Fleet(hiring.personal,hiring.key)
    worker.agent=hiring.agent=Agent(hiring.fleet.slot(PARENT))
    testcase.assertEqual(worker.agent.identity,identity)
    testcase.assertEqual(worker.record()["member"],member)


@unittest.skipUnless(AVAILABLE and find_spec("agents") and os.getenv("STUDIO_TEST_PG_URL"),
                     "Requires installed media dependencies and disposable PostgreSQL")
class ReopenedSignedUtterance(unittest.IsolatedAsyncioTestCase):
    open,stop,ledger=SignedMedia.open,SignedMedia.stop,SignedMedia.ledger
    test_matched_provider_output_before_audio_and_known_close_before_quiet=SignedMedia.test_matched_provider_output_before_audio_and_known_close_before_quiet
    test_interrupted_provider_output_stays_unconfirmed_and_discard_sticks=SignedMedia.test_interrupted_provider_output_stays_unconfirmed_and_discard_sticks
    test_correlated_provider_gap_preserves_prefix_not_fabricated_aggregate=SignedMedia.test_correlated_provider_gap_preserves_prefix_not_fabricated_aggregate
    test_correlated_provider_partial_discard_and_unknown_terminal=SignedMedia.test_correlated_provider_partial_discard_and_unknown_terminal
    test_meet_unknown_terminal_preserves_emitted_draft_and_received_speech=SignedMedia.test_meet_unknown_terminal_preserves_emitted_draft_and_received_speech
    test_authenticated_complete_user_message_is_memory_before_billing=SignedMedia.test_authenticated_complete_user_message_is_memory_before_billing
    test_cached_group_source_withdrawn_during_renderer_observer=SignedMedia.test_cached_group_source_withdrawn_during_renderer_observer
    test_joint_renderer_context_and_recall_withdrawn_during_observer=SignedMedia.test_joint_renderer_context_and_recall_withdrawn_during_observer

    async def asyncSetUp(self):
        await SignedMedia.asyncSetUp(self)
        cold_renderer(self,self.worker,self.member)

    
class RelativeReminderMedia(SignedMedia):
    async def test_actual_renderer_relative_reminder_schema_and_result(self):
        from studio import agent_inference,agent_reminders
        actor=self.worker.agent
        route="llama:private-reminder-clock"
        with actor.store(write=True) as db:
            agent_inference.grant(db,actor.actor,route=route,private=True,payer="own",calls=12)
        actor.continuation(dict(route=route,effort="low",steps=3,budget_micros=0))
        self.responses[:]=[[dict(tool("relative"),name="schedule_reminder",
                                arguments=json.dumps(dict(at=None,after_seconds=300,reason="Check the runner.")))],
                           ["Synthetic reminder choice."]]
        self.assertEqual((await self.open())["type"],"session.started")
        await self.peer.words("relative-clock-user","Remind me to check the runner in five minutes.")
        await until(lambda:len(self.requests)==2 and self.live.reply.done(),duration=8)
        definition=next(t for t in self.requests[0]["tools"] if t.get("name")=="schedule_reminder")
        self.assertEqual(set(definition["parameters"]["required"]),{"at","after_seconds","reason"})
        self.assertEqual(definition["parameters"]["properties"]["after_seconds"]["anyOf"],
                         [dict(type="integer"),dict(type="null")])
        with actor.store() as db:
            timer,=agent_reminders.pending(db)
        self.assertEqual(timer["at"],self.worker.now+300)
        self.assertNotIn("Check the runner.",str(self.external))
        await self.commands.put(dict(type="session.close"))
        await self.ledger()
