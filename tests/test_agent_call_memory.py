"""Private phone and attended Meet observations stay on the original local worker."""
import asyncio
import threading
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,reflection_fields

from studio import agent_anam_account, agent_call_memory, agent_live, agent_live_sdk, client_live
from studio import agent_observation_turn as attention, agent_recall
from studio.agent_store import StoreError, digest, seal
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_live
from tests.test_agent_live import fixture, ROUTE, TERMS
from tests.test_agent_anam_account import profile


class CallMemory(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=setup_fixture(self,test_agent_live.Live())
        self.agent=self.f.agent
        agent_anam_account.configure(self.agent,"renderer","test-org",
            value="synthetic-local-renderer-key",media=profile(0))

    def open(self,agent=None,media=None,channel="Studio call",cfg=None):
        agent=agent or self.agent
        media=media or profile(0)
        packet=dict(type="private" if channel=="Studio call" else "session.start",
                    session=dict(model="anam",audio={"output":{"voice":client_live.media_id(media)}}))
        record=self.f.record(agent,channel=channel,content=digest(packet))
        return agent_live.reserve(self.f.f.fleet,cfg or self.f.cfg,record,packet=packet)

    def assert_status_frames(self, packets, expected):
        self.assertTrue(packets)
        ids=[]
        for packet in packets:
            self.assertEqual(set(packet),{"type","delegation_id","event_id","content"})
            self.assertEqual(packet["type"],"session.thinking.append")
            self.assertIsNone(packet["delegation_id"])
            self.assertRegex(packet["event_id"],r"^hint-[0-9a-f]{32}$")
            ids.append(packet["event_id"])
            self.assertGreater(len(packet["content"].encode()),0)
            self.assertLessEqual(len(packet["content"].encode()),client_live.HINT_BYTES)
        self.assertEqual(len(ids),len(set(ids)))
        self.assertEqual("".join(packet["content"] for packet in packets),expected)

    async def test_previous_forwarding_receipts_survive_reopen_retry_and_discard(self):
        grant=self.open(channel="Meet")
        sid="existing-room"
        grant.dispatch()
        grant.settle({"session_id":sid},final=False)
        grant.begin_observer(sid)
        event=dict(type=agent_call_memory.MEET_TEXT,event_id="earlier",start_ms=0,end_ms=0,delta="Room update.")
        grant.remember_captions(sid,[event])
        with self.agent.store(write=True) as db:
            db.execute("UPDATE agent_private_captions SET role='context' WHERE event='text:earlier'")
            old,=attention.observations(db,self.agent,["meet_calls"],limit=8)
            self.assertEqual(old["body"]["speech"],"context_sent")
            selector=dict(open=[old["id"]],cursor="",query="")
            page,pin=agent_recall.capture_page(db,self.agent,selector)
        grant.remember_captions(sid,[event,dict(event,event_id="current")])
        with self.agent.store() as db:
            self.assertEqual(agent_recall.restore_page(db,self.agent,selector,pin),page)
            items=attention.observations(db,self.agent,["meet_calls"],limit=8)
            self.assertCountEqual([i["body"]["speech"] for i in items],["context_sent","context_received"])
        self.agent.consume_observations([old["id"]],retain=False)
        grant.remember_captions(sid,[event])
        self.assertFalse(self.agent.open_observations([old["id"]])["items"])
        with self.assertRaises(ValueError):
            grant.remember_captions(sid,[dict(event,delta="Different room update.")])


    async def test_capture_arrival_times_survive_delayed_batch_and_duplicate(self):
        grant=self.open()
        sid="arrival-times"
        grant.dispatch()
        grant.settle({"session_id":sid},final=False)
        grant.begin_observer(sid)
        relay=agent_live_sdk._Relay(grant,None,None,set(),sid)
        line=dict(type="session.input_transcript.delta",event_id="first",start_ms=1,end_ms=4,delta="First")
        with patch.object(agent_live.Grant,"current",return_value=True):
            with patch.object(agent_live_sdk.time,"time",return_value=100):
                await relay._caption(line)
            with patch.object(agent_live_sdk.time,"time",return_value=102):
                await relay._caption(dict(line,event_id="second",delta="Second"))
            with patch.object(agent_live_sdk.time,"time",return_value=104):
                await relay._caption(line)
        await relay.captions.put(None)
        await relay._remember()
        with self.agent.store() as db:
            rows=db.execute("SELECT event,observed FROM agent_private_captions ORDER BY rowid").fetchall()
            self.assertEqual([tuple(row) for row in rows],[("first",100),("second",102)])

    async def test_late_caption_writer_failure_is_observed_after_valid_terminal(self):
        for kind,opening,late,error in (("native",self.f.reserve,True,StoreError),
                ("Anam",self.open,True,StoreError),("native",self.f.reserve,False,TimeoutError)):
            with self.subTest(kind=kind,late=late):
                grant=opening()
                sid=f"late-local-write-{kind}-{late}"
                grant.dispatch()
                grant.settle({"session_id":sid},final=False)
                grant.begin_observer(sid)
                words="A private utterance actually received."
                first=SimpleNamespace(type="session.input_transcript.delta",event_id="original-audio",
                    start_ms=0,end_ms=100,delta=words)
                terminal=SimpleNamespace(type="session.closed",session=SimpleNamespace(id=sid),
                    reason="close_requested",usage=SimpleNamespace(seconds=3))
                entered,release=threading.Event(),threading.Event()
                finished=[]
                sent=[]
                class Stream:
                    async def __aiter__(stream):
                        yield first
                        self.assertTrue(await asyncio.to_thread(entered.wait,3))
                        yield terminal
                    async def send(stream,event):
                        return None
                async def send(event):
                    sent.append(event)
                relay=agent_live_sdk._Relay(grant,Stream(),send,set(),sid,
                    worker=object() if kind=="native" else None)
                discard=relay._discard_context
                async def drain():
                    if finished:
                        return await discard()
                    writer=next(task for task in asyncio.all_tasks()
                        if task.get_coro().__qualname__=="_Relay._remember")
                    finished.append(writer)
                    if late:
                        release.set()
                        await asyncio.wait({writer})
                    else:
                        # The local timeout itself, not the drain's own
                        # three-second deadline, must also propagate.
                        asyncio.get_running_loop().call_soon(release.set)
                def fail(*args,**kwargs):
                    entered.set()
                    self.assertTrue(release.wait(3))
                    raise error("Synthetic local caption write failure.")
                async def watch():
                    await asyncio.Event().wait()
                with (patch.object(agent_live.Grant,"observer_current",return_value=True),
                      patch.object(relay,"authorized",side_effect=watch),
                      patch.object(agent_live.Grant,"remember_captions",side_effect=fail) as writes,
                      patch.object(relay,"_discard_context",side_effect=drain)):
                    try:
                        with self.assertRaisesRegex(error,"Synthetic local caption write failure"):
                            await relay.pump(asyncio.Queue().get)
                    finally:
                        release.set()
                        await relay.finish_observer()
                        # Baseline can finish the late writer without reading
                        # its error. Retrieve it here, even when assertions fail.
                        if finished and finished[0].done() and not finished[0].cancelled():
                            finished[0].exception()
                    writes.assert_called_once()
                self.assertTrue(any(e["type"]=="session.closed" for e in sent))
                with self.agent.store() as db:
                    row=db.execute("SELECT state,seconds,final FROM agent_live_calls WHERE ticket=?",(grant.ticket,)).fetchone()
                    self.assertEqual(tuple(row),("ended",3,1))
                    self.assertEqual(db.execute("SELECT state FROM agent_direct_observers WHERE ticket=?",(grant.ticket,)).fetchone()[0],"closed")
                    self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_private_captions'").fetchone())
                self.assertNotIn(words,str(self.f.f.sent))

    async def test_optional_context_drain_does_not_masquerade_as_revoked_voice(self):
        from studio import agent_arrival
        original=agent_live.Grant.settle
        for revoked in (False,True):
            with self.subTest(revoked=revoked):
                grant=self.f.reserve()
                sid=f"context-terminal-{revoked}"
                grant.dispatch()
                grant.settle({"session_id":sid},final=False)
                grant.begin_observer(sid)
                speech=SimpleNamespace(type="session.input_transcript.delta",event_id="input",
                    start_ms=1,end_ms=100,delta="Actual received input.")
                output=SimpleNamespace(type="session.output_transcript.delta",event_id="output",
                    start_ms=101,end_ms=200,delta="Actual unconfirmed output.")
                terminal=SimpleNamespace(type="session.closed",session=SimpleNamespace(id=sid),
                    reason="close_requested",usage=SimpleNamespace(seconds=3))
                context_started,close_requested=asyncio.Event(),asyncio.Event()
                settling,release=threading.Event(),threading.Event()
                extra=[]
                sent=[]
                def saved():
                    with self.agent.store() as db:
                        return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_private_captions'").fetchone()
                            and db.execute("SELECT count(*) FROM agent_private_captions WHERE ticket=?",(grant.ticket,)).fetchone()[0]==2)
                class Stream:
                    async def __aiter__(stream):
                        await asyncio.wait_for(context_started.wait(),3)
                        yield speech
                        yield output
                        async with asyncio.timeout(3):
                            while not await asyncio.to_thread(saved):
                                await asyncio.sleep(.01)
                        if revoked:
                            await asyncio.to_thread(agent_arrival.voice,self.agent,self.f.f.send,enabled=False)
                            self.assertFalse(await asyncio.to_thread(grant.current))
                            await asyncio.wait_for(close_requested.wait(),4)
                        yield terminal
                    async def send(stream,event):
                        if event["type"]=="session.close":
                            extra.append(event)
                            release.set()
                            close_requested.set()
                async def send(event):sent.append(event)
                relay=agent_live_sdk._Relay(grant,Stream(),send,set(),sid,worker=object())
                async def context():
                    context_started.set()
                    if revoked:
                        await asyncio.Event().wait()
                    else:
                        self.assertTrue(await asyncio.to_thread(settling.wait,3))
                        self.assertTrue(relay.draining)
                def settle(call,*args,**kw):
                    if kw.get("final") and not revoked:
                        settling.set()
                        release.wait(.5)  # optional context finishes before the signed terminal
                    return original(call,*args,**kw)
                with (patch.object(agent_live.Grant,"observer_current",return_value=True),
                      patch.object(relay,"refresh_context",side_effect=context),
                      patch.object(agent_live.Grant,"settle",autospec=True,side_effect=settle)):
                    await relay.pump(asyncio.Queue().get)
                    await relay.finish_observer()
                self.assertEqual(relay.authority_lost,revoked)
                self.assertEqual(len(extra),int(revoked))
                self.assertTrue(any(e["type"]=="session.closed" for e in sent))
                if revoked:
                    # A delayed replay of admitted output must stay idempotent.
                    grant.remember_captions(sid,[vars(output)],admitted=True)
                    with self.assertRaises(ValueError):
                        grant.remember_captions(sid,[dict(vars(output),event_id="late")])
                with self.agent.store() as db:
                    self.assertEqual(tuple(db.execute("SELECT state,seconds,final FROM agent_live_calls WHERE ticket=?",(grant.ticket,)).fetchone()),("ended",3,1))
                    self.assertEqual(db.execute("SELECT state FROM agent_direct_observers WHERE ticket=?",(grant.ticket,)).fetchone()[0],"unknown" if revoked else "closed")
                    rows=db.execute("SELECT role,body FROM agent_private_captions WHERE ticket=? ORDER BY rowid",(grant.ticket,))
                    expected=[("user",speech.delta),("draft",output.delta)]
                    self.assertEqual([tuple(r) for r in rows],expected)
                self.assertNotIn(speech.delta,str(self.f.f.sent))
                self.assertNotIn(output.delta,str(self.f.f.sent))

    async def test_private_direct_captions_reopen_local_context_without_duplicate_or_meet_upload(self):
        grant=self.open()
        grant.dispatch()
        grant.settle({"session_id":"actual-private-session"},final=False)
        grant.begin_observer("actual-private-session")
        first=SimpleNamespace(type="session.input_transcript.delta",event_id="user-1",
                         start_ms=0,end_ms=400,delta="My private call reference")
        draft=SimpleNamespace(type=client_live.OUTPUT_DRAFT,event_id="draft-1",
                         start_ms=400,end_ms=900,delta="The private answer remains a draft.")
        terminal=SimpleNamespace(type="session.closed",session=SimpleNamespace(id="actual-private-session"),
                                 reason="close_requested",usage=SimpleNamespace(seconds=3))
        draft_received=asyncio.Event()
        class Stream:
            async def __aiter__(self):
                for event in (first,first,draft):
                    yield event
                # Keep the call open through the last observation. A queued
                # terminal can interrupt delivery during an authority check.
                await asyncio.wait_for(draft_received.wait(),3)
                yield terminal
            async def send(self,packet):
                return None
        delivered=[]
        async def send(data):
            delivered.append(data)
            if data["type"]==client_live.OUTPUT_DRAFT:
                draft_received.set()
        receive=asyncio.Queue()
        relay=agent_live_sdk._Relay(grant,Stream(),send,set(),"actual-private-session")
        with patch.object(agent_live.Grant,"observer_current",return_value=True):
            await relay.pump(receive.get)
            await relay.finish_observer()
        self.assertEqual(sum(d["type"]=="session.input_transcript.delta" for d in delivered),2)
        with self.agent.store() as db:
            rows=db.execute("SELECT event,role,body FROM agent_private_captions ORDER BY rowid").fetchall()
            self.assertEqual([tuple(r) for r in rows],
                 [("user-1","user",first.delta),("draft-1","draft",draft.delta)])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
        self.agent.memory(enabled=True)
        again=self.open()
        self.assertNotIn(first.delta,again.instructions)
        self.assertNotIn(draft.delta,again.instructions)
        again.dispatch()
        again.settle({"session_id":"next-private"},final=False)
        again.begin_observer("next-private")
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=self.f.f.send):
            seen={}
            context=again.live_context("",seen)
            self.assertEqual(context.count(first.delta),1)
            self.assertIn(draft.delta,context)
            self.assertIn('"speech":"playback_unconfirmed"',context)
            self.assertIn('"audience":"private_call"',context)
            self.assertIn('"source":"studio_calls"',context)
            self.assertTrue(all(key.startswith("studio_calls:") for key in seen))
            self.assertEqual(again.live_context("",seen),"")
        again.settle({"seconds":1},final=True)
        again.end_observer("next-private",closed=True)
        meeting=self.open(channel="Meet")
        self.assertNotIn(first.delta,meeting.instructions)
        meeting.unstarted()
        # No raw local call words went through any signed Studio transport.
        self.assertNotIn(first.delta,str(self.f.f.sent))
        self.assertNotIn(draft.delta,str(self.f.f.sent))

    async def test_audio_startup_uses_current_source_permission(self):
        await self._startup_context(False)

    async def test_anam_startup_uses_current_source_permission(self):
        await self._startup_context(True)

    async def _startup_context(self,video):
        from studio import agent_observation_turn as attention
        from unittest.mock import AsyncMock
        opening=self.open if video else self.f.reserve
        self.agent.memory(enabled=True)
        prior=opening()
        text="Unique previous rendered observation" if video else "Unique previous audio observation"
        sid="prior-video" if video else "prior-audio"
        prior.dispatch()
        prior.settle({"session_id":sid},final=False)
        prior.begin_observer(sid)
        prior.remember_captions(sid,[dict(type="session.input_transcript.delta",
            event_id="received",start_ms=1,end_ms=2,delta=text)])
        prior.settle({"seconds":1},final=True)
        prior.end_observer(sid,closed=True)
        with self.agent.store() as db:
            item=next(i for i in attention.iter_observations(db,self.agent,["studio_calls"])
                      if i["body"]["text"]==text)
        # Opt out before reservation: the provider gets no stale text.
        self.agent.memory(enabled=False)
        held=opening()
        self.assertNotIn(text,held.instructions)
        disabled_sid="disabled-"+sid
        held.dispatch()
        held.settle({"session_id":disabled_sid},final=False)
        held.begin_observer(disabled_sid)
        live=SimpleNamespace(send=AsyncMock())
        disabled=agent_live_sdk._Relay(held,live,None,set(),disabled_sid,worker=object())
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=self.f.f.send):
            await disabled.refresh_context()
            if video:
                context,_,admit=live.private_input_context("",set())
                self.assertEqual(context,"")
                self.assertEqual(admit(),(held.self_status(),set()))
                self.assertNotIn(text,held.self_status())
            else:
                packets=[call.args[0] for call in live.send.await_args_list]
                self.assert_status_frames(packets,held.self_status())
                self.assertNotIn(text,str(packets))
                self.assertNotIn(item["id"],str(packets))
        held.settle({"seconds":1},final=True)
        held.end_observer(disabled_sid,closed=True)
        self.agent.memory(enabled=True)
        allowed=opening()
        self.assertNotIn(text,allowed.instructions)
        allowed.dispatch()
        checked_sid="checked-"+sid
        allowed.settle({"session_id":checked_sid},final=False)
        allowed.begin_observer(checked_sid)
        live=SimpleNamespace(send=AsyncMock())
        relay=agent_live_sdk._Relay(allowed,live,None,set(),checked_sid,worker=object())
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=self.f.f.send):
            await relay.refresh_context()
            projected=live.private_input_context("",set())[0] if video else str(live.send.await_args_list)
            # The same exact source, not a legacy startup copy.
            self.assertIn(text,projected)
            self.assertIn(item["id"],projected)
            self.assertIn("private_call",projected)
        if video:
            live.send.assert_not_awaited()
        allowed.settle({"seconds":1},final=True)
        allowed.end_observer(checked_sid,closed=True)
        # Discard after reserve but before dispatch, and confirm no
        # cached copy can enter either provider's reasoning context.
        current=opening()
        self.agent.consume_observations([item["id"]],retain=False)
        self.assertTrue(current.current())
        self.assertNotIn(text,current.instructions)
        current.dispatch()
        final_sid="discarded-"+sid
        current.settle({"session_id":final_sid},final=False)
        current.begin_observer(final_sid)
        live=SimpleNamespace(send=AsyncMock())
        relay=agent_live_sdk._Relay(current,live,None,set(),final_sid,worker=object())
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=self.f.f.send):
            await relay.refresh_context()
            projected=live.private_input_context("",set())[0] if video else str(live.send.await_args_list)
            self.assertNotIn(text,projected)
            self.assertNotIn(item["id"],projected)
        current.settle({"seconds":1},final=True)
        current.end_observer(final_sid,closed=True)

    async def test_literal_recall_pins_private_partial_until_same_source_completes(self):
        self.agent.memory(enabled=True)
        self.agent.remember("Unrelated garden note.")
        grant=self.open()
        sid="literal-private-source"
        grant.dispatch()
        grant.settle({"session_id":sid},final=False)
        grant.begin_observer(sid)
        partial=dict(type=agent_call_memory.INPUT_PARTIAL,event_id="identifier",start_ms=0,end_ms=0,
                     delta="HTTP transport received fragment")
        grant.remember_captions(sid,[partial])
        selector=dict(query="http",cursor="",open=[])
        with self.agent.store() as db:
            found,pin=agent_recall.capture_page(db,self.agent,selector)
            item,=found["items"]
            self.assertEqual(item["source"],"studio_calls")
            self.assertEqual((item["audience"],item["direction"],item["speech"]),("private_call","incoming","fragment"))
            self.assertIn(partial["delta"],item["text"])
            self.assertEqual(agent_recall.restore_page(db,self.agent,selector,pin),found)
            observed,=attention.observations(db,self.agent,["studio_calls"],"HTTP")
            self.assertEqual(observed["id"],item["id"])
            self.assertEqual([x["id"] for x in attention.observations(db,self.agent,["studio_calls"],"http")],[item["id"]])
            self.assertEqual(attention.observations(db,self.agent,["studio_calls"],"http",literal=False),[])
            self.assertEqual(attention.observations(db,self.agent,["studio_calls"],"HTTPS"),[])
        grant.settle({"seconds":1},final=True)
        grant.end_observer(sid,closed=True)
        complete=dict(partial,type=agent_call_memory.INPUT_COMPLETE,
                      delta=partial["delta"]+" now completed.")
        grant.remember_captions(sid,[complete],admitted=True)
        with self.agent.store() as db:
            with self.assertRaises(ValueError):
                agent_recall.restore_page(db,self.agent,selector,pin)
            current,=agent_recall.page(db,"http",agent=self.agent)["items"]
            self.assertEqual(current["id"],item["id"])
            self.assertEqual(current["source"],"studio_calls")
            self.assertIn(complete["delta"],current["text"])
            self.assertNotIn("Unrelated garden note",current["text"])
        self.assertNotIn(partial["delta"],str(self.f.f.sent))

    async def test_renderer_cache_rechecks_exact_stamp_before_fresh_provider_request(self):
        from studio import agent_observation_turn as attention
        from unittest.mock import AsyncMock
        self.agent.memory(enabled=True)
        prior=self.open()
        prior.dispatch()
        sid="prior-renderer-cache"
        prior.settle({"session_id":sid},final=False)
        prior.begin_observer(sid)
        partial=dict(type=agent_call_memory.INPUT_PARTIAL,event_id="one",start_ms=0,end_ms=0,
                     delta="Earlier privately received words")
        prior.remember_captions(sid,[partial])
        prior.settle({"seconds":1},final=True)
        prior.end_observer(sid,closed=True)
        with self.agent.store() as db:
            item,=attention.iter_observations(db,self.agent,["studio_calls"])
        current=self.open()
        current.dispatch()
        current_sid="current-renderer-cache"
        current.settle({"session_id":current_sid},final=False)
        current.begin_observer(current_sid)
        live=SimpleNamespace(send=AsyncMock())
        relay=agent_live_sdk._Relay(current,live,None,set(),current_sid,worker=object())
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=self.f.f.send):
            await relay.refresh_context()
            initial=live.private_input_context("",set())[0]
            self.assertIn(item["id"],initial)
            self.assertIn(partial["delta"],initial)
            self.assertEqual(live.private_input_context("new question",set())[0],initial)
            # A late admitted final fragment may commit after the previous
            # provider terminal. The old partial must not enter a new model call.
            complete=dict(partial,type=agent_call_memory.INPUT_COMPLETE,
                          delta=partial["delta"]+" now completed.")
            prior.remember_captions(sid,[complete],admitted=True)
            _,_,admit=live.private_input_context("",set())
            self.assertEqual(admit(),(current.self_status(),set()))
            await relay.refresh_context()
            self.assertIn(complete["delta"],live.private_input_context("",set())[0])
            self.assertIn(item["id"],live.private_input_context("",set())[0])
            # Withdraw between selecting the passage and actual model input.
            _,_,pending=live.private_input_context("",set())
            self.agent.consume_observations([item["id"]],retain=False)
            self.assertEqual(pending(),(current.self_status(),set()))
            await relay.refresh_context()
            context,_,admit=live.private_input_context("",set())
            self.assertEqual(context,"")
            self.assertEqual(admit(),(current.self_status(),set()))
        live.send.assert_not_awaited()
        current.settle({"seconds":1},final=True)
        current.end_observer(current_sid,closed=True)

    async def test_direct_auth_receipt_and_unknown_keeps_received_and_own_draft(self):
        grant=self.f.reserve()
        grant.dispatch()
        grant.settle({"session_id":"direct"},final=False)
        line=dict(type="session.input_transcript.delta",event_id="direct-line",
                  start_ms=1,end_ms=2,delta="Direct authorized private voice")
        with self.assertRaises(ValueError):
            grant.remember_captions("direct",[line])
        grant.begin_observer("direct")
        grant.remember_captions("direct",[line])
        grant.remember_captions("direct",[line])
        with self.agent.store() as db:
            item,=attention.observations(db,self.agent,["studio_calls"])
            self.assertEqual((item["body"]["text"],item["body"]["audience"],item["body"]["speech"]),
                             (line["delta"],"private_call","fragment"))
            ident=item["id"]
            pin=agent_recall.record_pin(db,ident,self.agent)
            self.assertTrue(pin)
        grant.settle({"seconds":1},final=True)
        grant.end_observer("direct",closed=True)
        with self.agent.store() as db:
            item,=attention.observations(db,self.agent,["studio_calls"])
            self.assertEqual((item["body"]["text"],item["body"]["audience"],item["body"]["speech"]),
                             (line["delta"],"private_call","fragment"))
            self.assertEqual(agent_recall.record_pin(db,ident,self.agent),pin)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions").fetchone()[0],1)
        lost=self.f.reserve()
        lost.dispatch()
        lost.settle({"session_id":"lost"},final=False)
        lost.begin_observer("lost")
        lost.remember_captions("lost",[dict(line,delta="Received before uncertain cutoff"),
             dict(line,type=client_live.OUTPUT_DRAFT,event_id="draft",delta="withhold unconfirmed draft")])
        lost.end_observer("lost",closed=False)
        with self.agent.store() as db:
            rows=attention.observations(db,self.agent,["studio_calls"])
            self.assertEqual({item["body"]["text"] for item in rows if item["body"]["role"]=="user"},
                             {line["delta"],"Received before uncertain cutoff"})
            draft,=[item["body"] for item in rows if item["body"]["role"]=="draft"]
            self.assertEqual((draft["direction"],draft["speech"],draft["text"]),
                             ("outgoing","playback_unconfirmed","withhold unconfirmed draft"))
            self.assertEqual(agent_recall.record_pin(db,ident,self.agent),pin)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions").fetchone()[0],3)

    async def test_disconnect_without_terminal_preserves_only_observed_generation(self):
        grant=self.f.reserve()
        grant.dispatch()
        sid="lost-stream"
        output=SimpleNamespace(type="session.output_transcript.delta",event_id="out",
                               start_ms=5,end_ms=40,delta="A private unfinished sentence")
        class Stream:
            async def send(stream,packet):
                sent.append(packet)
            async def __aiter__(stream):
                yield output
                async with asyncio.timeout(3):
                    while not self.agent.observations()["items"]:
                        await asyncio.sleep(.01)
                raise ConnectionError("Lost provider stream")
        sent=[]
        async def send(packet): sent.append(packet)
        relay=agent_live_sdk._Relay(grant,Stream(),send,set(),sid,worker=object())
        with patch.object(relay,"authorized",side_effect=asyncio.Event().wait):
            with self.assertRaisesRegex(ConnectionError,"Lost provider stream"):
                async with agent_live_sdk._opened(relay):
                    await relay.pump(asyncio.Queue().get)
        draft,=self.agent.observations()["items"]
        self.assertEqual((draft["text"],draft["direction"],draft["speech"]),
                         (output.delta,"outgoing","playback_unconfirmed"))
        with self.agent.store() as db:
            self.assertEqual(agent_call_memory.direct_observer(db,grant.ticket)["state"],"unknown")
            call=db.execute("SELECT state,seconds,final FROM agent_live_calls WHERE ticket=?",(grant.ticket,)).fetchone()
            self.assertEqual(tuple(call),("open",None,0))
            self.assertEqual([r[0] for r in db.execute("SELECT dispatches FROM agent_model_runs")],[1])
        self.assertNotIn(output.delta,str((sent,self.f.f.sent)))

    async def test_only_admitted_observations_can_finish_writing_after_unknown_end(self):
        grant=self.open(channel="Meet")
        sid="delayed-output"
        grant.dispatch()
        grant.settle({"session_id":sid},final=False)
        grant.begin_observer(sid)
        relay=agent_live_sdk._Relay(grant,None,None,set(),sid)
        partial=dict(type=agent_call_memory.OUTPUT_PARTIAL,event_id="own",start_ms=0,end_ms=0,delta="My fragment")
        forwarded=dict(partial,type=agent_call_memory.MEET_TEXT,event_id="other",delta="Broker text")
        grant.remember_captions(sid,[partial,forwarded])
        draft,context=self.agent.observations()["items"]
        self.assertEqual(draft["delivery"],"provider_fragment")
        self.assertEqual((context["direction"],context["text"]),("context",forwarded["delta"]))
        with self.agent.store() as db:
            pin=agent_recall.record_pin(db,draft["id"],self.agent)
            self.assertTrue(pin)
        interrupted=dict(partial,type=agent_call_memory.OUTPUT_INTERRUPTED,delta="My fragment before interruption")
        await relay._caption(interrupted)
        await relay._caption(dict(forwarded,event_id="later"),incoming=True)
        await relay.captions.put(None)
        grant.end_observer(sid,closed=False)
        with self.assertRaises(ValueError):
            grant.remember_captions(sid,[interrupted])
        with self.assertRaises(ValueError):
            grant.remember_captions(sid,[dict(forwarded,event_id="not-admitted")])
        with self.assertRaises(ValueError):
            grant.remember_captions("another-session",[interrupted],admitted=True)
        await relay._remember()
        rows={row["id"]:row for row in self.agent.observations()["items"]}
        item=rows.pop(draft["id"])
        self.assertEqual(rows.pop(context["id"]),context)
        later,=rows.values()
        self.assertNotEqual(later["id"],context["id"])
        self.assertEqual((later["direction"],later["text"]),("context",forwarded["delta"]))
        self.assertEqual((item["id"],item["observed"],item["text"],item["delivery"],item["speech"]),
                         (draft["id"],draft["observed"],interrupted["delta"],"interrupted","playback_unconfirmed"))
        with self.agent.store() as db:
            updated=agent_recall.record_pin(db,item["id"],self.agent)
            self.assertTrue(updated)
            self.assertNotEqual(updated,pin)
            self.assertEqual([r[0] for r in db.execute("SELECT role FROM agent_private_captions ORDER BY rowid")],
                             ["draft_interrupted","room_input","room_input"])
        self.agent.consume_observations([item["id"]],retain=False)
        grant.remember_captions(sid,[interrupted],admitted=True)
        self.assertFalse(self.agent.open_observations([item["id"]])["items"])
        self.assertNotIn(interrupted["delta"],str(self.f.f.sent))

    async def test_anam_browser_close_cannot_qualify_memory_or_override_terminal_usage(self):
        from studio import agent_arrival as wire
        sid="anam-receipt"
        grant=self.open()
        grant.dispatch()
        grant.settle({"session_id":sid},final=False)
        line=dict(type="session.input_transcript.delta",event_id="observed",start_ms=1,end_ms=20,
                  delta="Private rendered caption")
        with self.assertRaises(ValueError):
            grant.remember_captions(sid,[line])
        grant.begin_observer(sid)
        grant.remember_captions(sid,[line])
        self.f.outside(grant.ticket,state="ended",seconds=99)
        self.assertEqual(agent_live.reconcile(self.agent,self.f.f.send),1)
        with self.agent.store() as db:
            call=db.execute("SELECT state,seconds,final FROM agent_live_calls WHERE ticket=?",(grant.ticket,)).fetchone()
            self.assertEqual(tuple(call),("ended",None,0))
            self.assertIn(line["delta"],str(list(agent_call_memory.pending(db,self.agent,"Studio call"))))
        relay=agent_live_sdk._Relay(grant,None,None,set(),sid)
        actual=SimpleNamespace(reason="close_requested",session=SimpleNamespace(id=sid),
                               usage=SimpleNamespace(seconds=3),local_terminal=True)
        await relay.terminal(actual)
        with patch.object(wire,"https",return_value=self.f.f.send):
            await relay.finish_observer()
        with self.agent.store() as db:
            call=db.execute("SELECT seconds,final FROM agent_live_calls WHERE ticket=?",(grant.ticket,)).fetchone()
            self.assertEqual(tuple(call),(3,1))
            self.assertEqual(agent_call_memory.direct_observer(db,grant.ticket)["state"],"closed")
            _,item=next(agent_call_memory.pending(db,self.agent,"Studio call"))
            self.assertEqual(item["text"],line["delta"])
        self.assertNotIn(line["delta"],str(self.f.f.sent))

    async def test_anam_unobserved_teardown_preserves_received_input_even_if_call_is_ended(self):
        from studio import agent_arrival as wire
        grant=self.open()
        sid="anam-unknown"
        grant.dispatch()
        grant.settle({"session_id":sid},final=False)
        grant.begin_observer(sid)
        grant.remember_captions(sid,[dict(type=agent_call_memory.INPUT_COMPLETE,event_id="seen",
             start_ms=0,end_ms=0,delta="Received local renderer caption"),
             dict(type=client_live.OUTPUT_DRAFT,event_id="draft",start_ms=1,end_ms=20,delta="Unqualified local renderer draft")])
        self.f.outside(grant.ticket,state="ended",seconds=5)
        relay=agent_live_sdk._Relay(grant,None,None,set(),sid)
        await relay.terminal(SimpleNamespace(reason="close_requested",session=SimpleNamespace(id=sid),
                                             local_terminal=False))
        with patch.object(wire,"https",return_value=self.f.f.send):
            await relay.finish_observer()
        with self.agent.store() as db:
            rows=list(agent_call_memory.pending(db,self.agent,"Studio call"))
            self.assertEqual([row["role"] for _,row in rows],["user_complete","draft"])
            self.assertIn("Received local renderer caption",str(rows))
            self.assertEqual(rows[1][1]["text"],"Unqualified local renderer draft")
            self.assertEqual(agent_call_memory.direct_observer(db,grant.ticket)["state"],"unknown")
            draft,=[r["body"] for r in attention.observations(db,self.agent,["studio_calls"]) if r["body"]["role"]=="draft"]
            self.assertEqual((draft["direction"],draft["speech"]),("outgoing","playback_unconfirmed"))

    async def test_bound_caption_receipt_and_scope(self):
        grant=self.open()
        grant.dispatch()
        grant.settle({"session_id":"exact"},final=False)
        grant.begin_observer("exact")
        line=dict(type="session.input_transcript.delta",event_id="private-line",
                  start_ms=0,end_ms=1,delta="Original authorized private voice.")
        with self.assertRaises(ValueError):
            grant.remember_captions("another-session",[line])
        grant.remember_captions("exact",[line])
        grant.remember_captions("exact",[line])
        with self.assertRaises(ValueError):
            grant.remember_captions("exact",[dict(line,delta="Changed event")])
        grant.settle({"seconds":1},final=True)
        grant.end_observer("exact",closed=True)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions").fetchone()[0],1)
        # A new placement/signature would not inherit the old local captions.
        with self.agent.store(write=True) as db:
            item,=attention.observations(db,self.agent,["studio_calls"])
            pin=agent_recall.record_pin(db,item["id"],self.agent)
            self.assertTrue(pin)
            old=db.execute("SELECT reference FROM arrival_link").fetchone()[0]
            db.execute("UPDATE arrival_link SET reference='new-placement'")
            self.assertEqual(attention.observations(db,self.agent,["studio_calls"]),[])
            self.assertIsNone(agent_recall.record_pin(db,item["id"],self.agent))
            db.execute("UPDATE arrival_link SET reference=?",(old,))
            self.assertEqual(agent_recall.record_pin(db,item["id"],self.agent),pin)

    async def test_provider_output_without_playback_proof_is_always_a_draft(self):
        grant=self.f.reserve("Meet")
        grant.dispatch()
        sid="meeting-output-unconfirmed"
        grant.settle({"session_id":sid},final=False)
        output=dict(type="session.output_transcript.delta",event_id="native-output",
                    start_ms=1,end_ms=30,delta="The provider generated this, not proof anyone heard it.")
        earlier=dict(output,event_id="original-output",delta="Original unconfirmed output.")
        grant.remember_captions(sid,[output,earlier])
        # Existing actor-local rows produced before output was normalized.
        # No playback evidence exists in this receipt store.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE agent_private_captions SET role='assistant' WHERE ticket=? AND event=?",
                       (grant.ticket,earlier["event_id"]))
            self.assertEqual([r[0] for r in db.execute("SELECT role FROM agent_private_captions ORDER BY rowid")],
                             ["draft","assistant"])
        self.assertFalse(self.agent.observations()["items"])
        grant.settle({"seconds":3},final=True)
        grant.remember_captions(sid,[earlier])  # Exact retry does not mutate old row.
        with self.assertRaises(ValueError):
            grant.remember_captions(sid,[dict(earlier,delta="Different replay")])
        items=self.agent.observations()["items"]
        self.assertEqual(len(items),2)
        self.assertEqual({(x["source"],x["role"],x["speech"]) for x in items},
                         {("meet_calls","draft","playback_unconfirmed")})
        self.assertEqual([x["text"] for x in items],[output["delta"],earlier["delta"]])
        with self.agent.store() as db:
            projected=attention.observations(db,self.agent,["meet_calls"])
            self.assertEqual({item["body"]["text"] for item in projected},{earlier["delta"],output["delta"]})
            self.assertEqual([(i["body"]["speech"],i["body"]["direction"],i["body"]["audience"]) for i in projected],
                             [("playback_unconfirmed","outgoing","meeting")]*2)
            self.assertEqual(db.execute("SELECT role FROM agent_private_captions WHERE event=?",
                                        (earlier["event_id"],)).fetchone()[0],"assistant")
        self.agent.consume_observations([items[-1]["id"]],retain=False)
        grant.remember_captions(sid,[earlier])
        self.assertEqual(len(self.agent.observations()["items"]),1)
        self.assertNotIn(earlier["delta"],str(self.f.f.sent))

    async def test_meet_rendered_and_audio_relays_keep_only_own_observations(self):
        for rendered in (True,False):
            with self.subTest(rendered=rendered):
                grant=self.open(channel="Meet") if rendered else self.f.reserve("Meet")
                self.assertEqual(grant.instructions,"")
                grant.dispatch()
                sid="meet-video" if rendered else "meet-audio"
                grant.settle({"session_id":sid},final=False)
                speech=SimpleNamespace(type="session.input_transcript.delta",event_id="same",
                    start_ms=0,end_ms=400,delta=sid+" actual speech")
                draft=SimpleNamespace(type=client_live.OUTPUT_DRAFT,event_id="draft",
                    start_ms=400,end_ms=900,delta=sid+" draft only")
                terminal=SimpleNamespace(type="session.closed",session=SimpleNamespace(id=sid),
                    reason="close_requested",usage=SimpleNamespace(seconds=3))
                keyed=dict(type="session.thinking.append",delegation_id=None,event_id="same",
                           content=sid+" direct colleague text")
                unkeyed=dict(type="session.thinking.append",delegation_id=None,
                             content=sid+" repeated room text")
                invitation=dict(type="session.instructions.append",delegation_id=None,event_id="invitation",
                                content="Ephemeral floor invitation")
                sent=[]
                activity=grant.self_status()
                hints=[]
                ready=asyncio.Event()
                draft_received=asyncio.Event()
                class Stream:
                    async def __aiter__(self):
                        await ready.wait()
                        for event in (speech,speech,draft):
                            yield event
                        # Keep the call open through the last observation. A queued
                        # terminal can interrupt delivery during an authority check.
                        await asyncio.wait_for(draft_received.wait(),3)
                        yield terminal
                    async def send(self,packet):
                        if packet.get("event_id","").startswith("hint-"):
                            hints.append(packet)
                            return
                        sent.append(packet)
                        if len(sent)==5:
                            ready.set()
                delivered=[]
                async def send(data):
                    delivered.append(data)
                    if data["type"]==client_live.OUTPUT_DRAFT:
                        draft_received.set()
                incoming=asyncio.Queue()
                for event in (keyed,keyed,unkeyed,unkeyed,invitation):
                    incoming.put_nowait(event)
                await agent_live_sdk._Relay(grant,Stream(),send,set(),sid).pump(incoming.get)
                self.assertEqual(sent,[keyed,keyed,unkeyed,unkeyed,invitation])
                if rendered:
                    self.assertEqual(hints,[])
                else:
                    self.assert_status_frames(hints,activity)
                self.assertEqual(sum(d["type"]=="session.input_transcript.delta" for d in delivered),2)
                with self.agent.store() as db:
                    rows=db.execute("""SELECT event,role,body FROM agent_private_captions
                                         WHERE ticket=? ORDER BY rowid""",(grant.ticket,)).fetchall()
                    self.assertEqual(len(rows),5)
                    self.assertIn(("same","user",speech.delta),[tuple(r) for r in rows])
                    self.assertIn(("text:same","room_input",keyed["content"]),[tuple(r) for r in rows])
                    self.assertIn(("draft","draft",draft.delta),[tuple(r) for r in rows])
                    repeated=[r["event"] for r in rows if r["body"]==unkeyed["content"]]
                    self.assertEqual(len(set(repeated)),2)
                    self.assertNotIn(invitation["content"],str([tuple(r) for r in rows]))
                with self.assertRaises(ValueError):
                    grant.remember_captions("other-session",[dict(type=agent_call_memory.MEET_TEXT,
                        event_id="same",start_ms=0,end_ms=0,delta=keyed["content"])])
                grant.remember_captions(sid,[dict(type=agent_call_memory.MEET_TEXT,
                    event_id="secret",start_ms=0,end_ms=0,delta="synthetic-local-renderer-key")])
                with self.agent.store() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions WHERE ticket=?",
                        (grant.ticket,)).fetchone()[0],5)
        self.agent.memory(enabled=True)
        private=self.open()
        self.assertNotIn("actual speech",private.instructions)
        with self.agent.store(write=True) as db:
            items=attention.observations(db,self.agent,["meet_calls"])
            self.assertEqual(len(items),10)
            texts=[item["body"]["text"] for item in items]
            for sid in ("meet-video","meet-audio"):
                self.assertEqual(texts.count(sid+" actual speech"),1)
                self.assertEqual(texts.count(sid+" draft only"),1)
                self.assertEqual(texts.count(sid+" direct colleague text"),1)
                self.assertEqual(texts.count(sid+" repeated room text"),2)
            self.assertNotIn("floor invitation",str(texts))
            self.assertTrue(all(i["body"]["audience"]=="meeting" for i in items))
            self.assertEqual(attention.observations(db,self.agent,["studio_calls"]),[])
            ids=[item["id"] for item in items]
            pins={key:agent_recall.record_pin(db,key,self.agent) for key in ids}
            self.assertTrue(all(pins.values()))
            # The generic source resolver is the real placement fence, not
            # the old formatter's caller-supplied record.
            for field in ("workspace","reference","member","signer"):
                saved=db.execute(f"SELECT {field} FROM arrival_link").fetchone()[0]
                replacement="other"
                if field=="signer":
                    # A raw key is unreadable in an operator slot. Use a valid
                    # alternative signer to exercise the placement check.
                    alternate=agent_live.wire.Ed25519PrivateKey.generate()
                    raw=alternate.private_bytes_raw()
                    db.execute("UPDATE arrival_link SET signer=?",(raw,))
                    self.assertRaises(StoreError,attention.open_ids,db,self.agent,ids)
                    replacement=seal(db,"arrival.signer",raw)
                db.execute(f"UPDATE arrival_link SET {field}=?",(replacement,))
                if field=="signer":
                    self.assertEqual(agent_live.wire.seed(db),agent_live.wire._public(alternate))
                self.assertEqual(attention.open_ids(db,self.agent,ids),[])
                self.assertEqual(attention.observations(db,self.agent,["meet_calls"]),[])
                db.execute(f"UPDATE arrival_link SET {field}=?",(saved,))
            other=SimpleNamespace(identity="other",actor=self.agent.actor,path=self.agent.path)
            self.assertEqual(attention.open_ids(db,other,ids),[])
            self.assertEqual(attention.observations(db,other,["meet_calls"]),[])
            self.assertEqual({key:agent_recall.record_pin(db,key,self.agent) for key in ids},pins)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],2)
        private.dispatch()
        private.settle({"session_id":"selected-meeting-context"},final=False)
        private.begin_observer("selected-meeting-context")
        self.f.outside(private.ticket,state="live",seconds=0)
        from studio.agent_store import encode
        with patch.object(agent_live.Grant,"observer_current",return_value=True), \
             patch("studio.agent_arrival.https",return_value=self.f.f.send):
            ambient=private.live_context("",{})
            self.assertIn("actual speech",ambient)
            self.assertIn('"source":"meet_calls"',ambient)
            self.assertIn('"audience":"meeting"',ambient)
            self.assertNotIn("floor invitation",ambient)
            selected=[]
            for offset in range(0,len(ids),4):
                offer=private.local_recall(encode(dict(query="",cursor="",open=ids[offset:offset+4])))
                page=private.current_recall(offer["result"],offer["pins"],offer["shared"])
                self.assertEqual(offer["pins"],{key:pins[key] for key in ids[offset:offset+4]})
                selected.extend(page["items"])
            self.assertEqual([i["id"] for i in selected],ids)
            self.assertTrue(all(i["source"]=="meet_calls" for i in selected))
        private.settle({"seconds":1},final=True)
        private.end_observer("selected-meeting-context",closed=True)
        future_meet=self.open(channel="Meet")
        self.assertEqual(future_meet.instructions,"")
        future_meet.unstarted()
        self.assertNotIn("actual speech",str(self.f.f.sent))
        self.assertNotIn("direct colleague text",str(self.f.f.sent))

    async def test_failed_send_keeps_received_room_text_and_rejects_a_private_source(self):
        grant=self.f.reserve("Meet")
        grant.dispatch()
        grant.settle({"session_id":"meet"},final=False)
        class Stream:
            async def send(self,packet):
                raise OSError("send lost")
        relay=agent_live_sdk._Relay(grant,Stream(),None,set(),"meet")
        async def incoming():
            return dict(type="session.thinking.append",delegation_id=None,event_id="not-sent",
                        content="Unsent meeting text")
        with self.assertRaises(OSError):
            await relay.incoming(incoming)
        relay.captions.put_nowait(None)
        await relay._remember()
        grant.settle({"seconds":1},final=True)
        private=self.open()
        private.dispatch()
        private.settle({"session_id":"phone"},final=False)
        with self.assertRaises(ValueError):
            private.remember_captions("phone",[dict(type=agent_call_memory.MEET_TEXT,
                event_id="foreign",start_ms=0,end_ms=0,delta="Not a phone caption")])
        private.settle({"seconds":1},final=True)
        with self.agent.store() as db:
            rows=db.execute("SELECT ticket,event,role,body FROM agent_private_captions").fetchall()
            self.assertEqual([tuple(row) for row in rows],
                             [(grant.ticket,"text:not-sent","room_input","Unsent meeting text")])

    async def test_meet_renderer_closing_keeps_only_received_context(self):
        from studio.agent_anam import Conversation
        grant=self.open(channel="Meet")
        grant.dispatch()
        grant.settle({"session_id":"closed-renderer"},final=False)
        # Exercise the actual adapter's terminal transition without needing
        # an optional provider package or any live media. The terminal event
        # is queued, but the relay's reader hasn't consumed it yet.
        live=Conversation.__new__(Conversation)
        live.closing=False
        live.turn=0
        live.reply=None
        live.ready=asyncio.Event()
        live.queue=asyncio.Queue()
        live.history=[]
        live.output_chunks={}
        live.output_partial=None
        live._finish("connection_lost")
        relay=agent_live_sdk._Relay(grant,live,None,set(),"closed-renderer")
        self.assertFalse(relay.draining)
        pending=asyncio.Queue()
        pending.put_nowait(dict(type="session.thinking.append",delegation_id=None,event_id="late",
                                content="Text too late for this meeting"))
        pending.put_nowait(dict(type="session.close"))
        await relay.incoming(pending.get)
        relay.captions.put_nowait(None)
        await relay._remember()
        self.assertEqual(live.history,[])
        self.assertEqual((await live.recv()).type,"session.closed")
        grant.settle({"seconds":1},final=True)
        with self.agent.store() as db:
            rows=db.execute("SELECT ticket,event,role,body,start,end FROM agent_private_captions").fetchall()
            self.assertEqual([tuple(row) for row in rows],
                             [(grant.ticket,"text:late","room_input","Text too late for this meeting",0,0)])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)

    async def test_local_attention_sources_separate_exact_call_and_meet_receipts(self):
        from studio import agent_observation_turn as attention,agent_messages
        grants=[]
        for i,channel in enumerate(("Studio call","Meet")):
            grant=self.open(channel=channel)
            grant.dispatch()
            sid=f"caption-session-{i}"
            grant.settle({"session_id":sid},final=False)
            if channel=="Studio call":
                grant.begin_observer(sid)
            line=dict(type="session.input_transcript.delta",event_id="same",
                      start_ms=0,end_ms=100,delta=channel+" local caption Atlas")
            grant.remember_captions(sid,[line])
            with self.agent.store() as db:
                self.assertIn(line["delta"],str(list(agent_call_memory.pending(db,self.agent,channel))))
            grant.settle({"seconds":1},final=True)
            if channel=="Studio call":
                grant.end_observer(sid,closed=True)
            grants.append((grant,sid,line))
        with self.agent.store(write=True) as db:
            page,=attention._pages(db,self.agent,dict(observation_sources=["studio_calls","meet_calls"]))
            self.assertEqual(page["source"],"mixed")
            by_source={i["source"]:i for i in page["items"]}
            self.assertEqual(set(by_source),{"studio_calls","meet_calls"})
            self.assertEqual([by_source[k]["body"]["channel"] for k in ("studio_calls","meet_calls")],["Studio call","Meet"])
            self.assertTrue(all("ticket" not in p["body"] for p in page["items"]))
            self.assertNotEqual(by_source["studio_calls"]["id"],by_source["meet_calls"]["id"])
            # Discard removes actual text and exact replay cannot reinsert it.
            a,b=(attention.pin(dict(page,items=[by_source[k]])) for k in ("studio_calls","meet_calls"))
            attention.apply(db,self.agent,attention.pin(page),[dict(id=a["items"][0]["id"],retain=False),
                                                               dict(id=b["items"][0]["id"],retain=True)])
            retained=attention.retained_observations(db,self.agent,["studio_calls","meet_calls"],query="Atlas")
            self.assertEqual([i["id"] for i in retained],[b["items"][0]["id"]])
            self.assertEqual([i["id"] for i in attention.open_ids(db,self.agent,[a["items"][0]["id"],b["items"][0]["id"]])],
                             [b["items"][0]["id"]])
            self.assertFalse(attention.origins_current(db,{digest(a):a},retained=True))
            self.assertTrue(attention.origins_current(db,{digest(b):b},retained=True))
            self.assertEqual(list(attention._pages(db,self.agent,dict(observation_sources=["studio_calls","meet_calls"]))),[])
        with self.agent.store(write=True) as db:
            # Verify the exact lower-level duplicate path; ticket settlement
            # may separately deny later provider callbacks at the outer layer.
            grant,sid,line=grants[0]
            agent_call_memory.remember(db,grant._record,sid,[line],now=100,keys=())
            self.assertEqual(db.execute("SELECT body FROM agent_private_captions WHERE ticket=?",(grant.ticket,)).fetchone()[0],"")
            with self.assertRaises(ValueError):
                agent_call_memory.remember(db,grant._record,sid,[dict(line,delta="changed")],now=100,keys=())
            # A different placement cannot reopen the retained private caption.
            old=db.execute("SELECT reference FROM arrival_link").fetchone()[0]
            db.execute("UPDATE arrival_link SET reference='different-placement'")
            self.assertFalse(attention.origins_current(db,{digest(b):b},retained=True))
            db.execute("UPDATE arrival_link SET reference=?",(old,))
        ident=b["items"][0]["id"]
        self.assertEqual([i["id"] for i in self.agent.open_observations([ident])["items"]],[ident])
        self.assertEqual(self.agent.consume_observations([ident],retain=False)["pending"],0)
        self.assertEqual(self.agent.open_observations([ident])["items"],[])
        with self.agent.store() as db:
            self.assertFalse(attention.origins_current(db,{digest(b):b},retained=True))
        self.assertNotIn("local caption Atlas",str(self.f.f.sent))

    async def test_live_caption_on_quiet_board_can_generate_private_scoped_lesson(self):
        import json
        from unittest.mock import patch
        from studio import agent_inference,agent_models,agent_cloud
        local="llama:observations"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=local,private=True,calls=5)
        self.agent.prefer(local)
        self.agent.memory(enabled=True,profile="I learn from my own calls.")
        self.agent.continuation(dict(route=local,effort="low",steps=3,budget_micros=0,
                                    observation_sources=["studio_calls"],observation_wake=True))
        grant=self.open()
        grant.dispatch()
        grant.settle({"session_id":"quiet-call"},final=False)
        grant.begin_observer("quiet-call")
        caption=dict(type="session.input_transcript.delta",event_id="one",start_ms=0,end_ms=10,
                     delta="For Orion releases compare the manifest.")
        grant.remember_captions("quiet-call",[caption])
        # A genuine received observation can be retained/reflected before the call ends.
        def decide(route,prompt,**kw):
            body=json.loads(prompt)
            row,=body["local_observations"]
            self.assertEqual(row["channel"],"Studio call")
            self.assertEqual(row["text"],caption["delta"])
            self.assertNotIn("quiet-call",prompt)
            return json.dumps(dict(action="answer",text="Local consideration complete.",next="keep",
                consider=[dict(id=row["id"],retain=True)],reflection=dict(topic="Orion releases",
                insight="A manifest comparison helps test Orion releases.",summary="Compare manifests.",
                importance="normal",feeling=""))),(100,20)
        fleet=agent_cloud.Fleet(self.f.f.personal,self.f.f.key)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(fleet.tick([fixture.PARENT],peers={fixture.PARENT:self.f.f.send})[fixture.PARENT],"ready")
            model.assert_not_called()
            self.assertEqual(fleet.tick([fixture.PARENT],peers={fixture.PARENT:self.f.f.send})[fixture.PARENT],"completed")
            self.assertEqual(fleet.tick([fixture.PARENT],peers={fixture.PARENT:self.f.f.send})[fixture.PARENT],"idle")
            model.assert_called_once()
        self.assertEqual(self.agent.reflections("Orion releases")[0]["insight"],
                         "A manifest comparison helps test Orion releases.")
        grant.settle({"seconds":1},final=True)
        grant.end_observer("quiet-call",closed=True)
        self.assertEqual(self.agent.reflections("Orion releases")[0]["insight"],"A manifest comparison helps test Orion releases.")
        self.assertNotIn(caption["delta"],str(self.f.f.sent))
