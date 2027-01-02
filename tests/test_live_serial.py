"""The worker must admit a signed tool reply before its own next event sweep."""
import asyncio
import json
from functools import partial
from threading import Event, Lock
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival, agent_live_sdk, agent_messages, org_arrival_mail, org_arrivals, org_store
from tests import test_agent_live
from tests.borrowed_fixture import setup_fixture


def command(name="present_steps", arguments=None, call="one"):
    return NS(type="response.event", event=dict(type="response.output_item.done",
        item=dict(type="function_call", name=name, call_id=call,
                  arguments=json.dumps(arguments or {"deck":json.dumps({"camera":False})}))))


class Socket:
    def __init__(self):
        self.events = asyncio.Queue()
        self.sent = []
        self.continued = asyncio.Event()

    async def __aiter__(self):
        while True:
            yield await self.events.get()

    async def send(self, event):
        self.sent.append(event)
        if event["type"] == "response.create":
            self.continued.set()
        if event["type"] == "session.close":
            self.end()

    def end(self, reason="close_requested"):
        self.events.put_nowait(NS(type="session.closed", session=NS(id="sid"),
                                  reason=reason, usage=NS(seconds=7)))


class Signed(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = f = setup_fixture(self, test_agent_live.Live())
        agent_arrival.voice(f.agent, f.f.send, enabled=True, worker=True)
        f.agent.memory(enabled=True, profile="Private call context")
        self.grant = f.reserve()
        self.grant.dispatch()
        self.grant.settle({"session_id":"sid"}, final=False)
        f.outside(self.grant.ticket, state="live", seconds=0, remote="sid")
        with f.f.db() as db:
            db.execute("INSERT INTO org_private_voice_calls SELECT id FROM org_calls WHERE ticket=%s", (self.grant.ticket,))
            db.execute("UPDATE org_calls SET sector=%s WHERE ticket=%s",
                       (org_store.member(db,self.grant._record["member"])["sector"],self.grant.ticket))
        service = NS(config=NS(deployment="test-build"), vault=NS(metadata=lambda:dict(revision=1)))
        self.entered, self.release, self.signed = Event(), Event(), []
        self.hold = "tool"

        def exchange(packet):
            action = "tool" if "tool" in packet["data"] else packet["action"]
            self.signed.append((action,packet["serial"]))
            with org_store.database(f.f.path, write=not org_arrivals.read_only(packet)) as db:
                reply = org_arrivals.exchange(db, f.now, packet, deployment="test-build",
                    handler=partial(org_arrival_mail.handle, service=service))
            if action == self.hold:
                self.entered.set()  # Committed at Studio, still in flight on the worker.
                if not self.release.wait(5):
                    raise TimeoutError("Signed response not released")
            return reply

        exchange.studio_origin = f.f.send.studio_origin
        self.enterContext(patch.object(agent_arrival, "https", return_value=exchange))
        self.browser = []
        self.terminal = asyncio.Event()
        async def deliver(event):
            self.browser.append(event)
            if event["type"] == "session.closed":
                self.terminal.set()
            return True
        self.socket = Socket()
        self.relay = agent_live_sdk._Relay(self.grant, self.socket, deliver, {"present_steps"}, "sid", worker=object())
        self.reader = asyncio.create_task(self.relay.outgoing())
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        self.release.set()
        self.socket.end()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.relay.abort()

    async def test_refresh_during_committed_tool(self):
        self.socket.events.put_nowait(command())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        refresh = asyncio.create_task(self.relay.refresh_context())
        try:
            # A concurrent observer is read-only and can return right away.
            self.assertTrue(await asyncio.wait_for(asyncio.to_thread(self.grant.observer_current), 2))
            await asyncio.wait([refresh], timeout=.3)
        finally:
            self.release.set()
        await asyncio.wait_for(refresh, 3)
        await asyncio.wait_for(self.socket.continued.wait(), 3)
        self.socket.end()
        await asyncio.wait_for(self.reader, 3)
        self.assertEqual([e["type"] for e in self.socket.sent if e["type"]!="session.thinking.append"],
                         ["response.item.create","response.create"])
        self.assertEqual(self.browser[0], dict(type="studio.display", agent_camera=False, agent_camera_id="one"))
        self.assertEqual([k for k,_ in self.signed if k!="voice"], ["tool","events"])
        with self.fixture.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)

    async def test_superseded_recall_observer_checks_current_approval_again(self):
        self.hold = "voice"
        self.relay.names.add("local_recall")
        self.socket.events.put_nowait(command("local_recall", dict(query="note", cursor="", open=[])))
        self.assertTrue(await asyncio.to_thread(self.entered.wait,3))
        try:
            # Another signed event page can advance the serial of a
            # read-only approval check without changing the approval.
            await asyncio.to_thread(agent_messages.events, self.fixture.agent,
                                    agent_arrival.https(self.fixture.cfg.origin))
        finally:
            self.release.set()
        await asyncio.wait_for(self.socket.continued.wait(), 3)
        self.socket.end()
        await asyncio.wait_for(self.reader,3)
        self.assertEqual([k for k,_ in self.signed], ["voice","events","voice"])
        initial=self.signed[0][1]
        self.assertEqual([serial for _,serial in self.signed], [initial,initial+1,initial+1])
        self.assertEqual([e["type"] for e in self.socket.sent], ["response.item.create","response.create"])

    async def test_hangup_during_committed_tool_never_repeats_or_delivers_it(self):
        self.socket.events.put_nowait(command())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        try:
            self.socket.end("remote_hangup")
            # The terminal must settle before the already committed reply returns.
            await asyncio.wait_for(self.terminal.wait(), 2)
            self.assertTrue(self.relay.closed)
            self.assertFalse(self.reader.done())
        finally:
            self.release.set()
        await asyncio.wait_for(self.reader, 3)
        self.assertEqual(self.browser,[dict(type="session.closed",reason="remote_hangup",usage=dict(seconds=7))])
        self.assertEqual(self.socket.sent,[])
        self.assertEqual([k for k,_ in self.signed], ["tool"])
        with self.fixture.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)

    async def test_hangup_during_superseded_read(self):
        self.hold = "voice"
        self.relay.names.add("local_recall")
        self.socket.events.put_nowait(command("local_recall", dict(query="note", cursor="", open=[])))
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        try:
            await asyncio.to_thread(agent_messages.events, self.fixture.agent,
                                    agent_arrival.https(self.fixture.cfg.origin))
            self.socket.end("remote_hangup")
            await asyncio.wait_for(self.terminal.wait(), 2)
            self.assertTrue(self.relay.closed)
            self.assertFalse(self.reader.done())
            row, = self.fixture.rows()
            self.assertEqual((row["state"],row["seconds"],row["final"]), ("ended",7,1))
            self.assertEqual(self.browser,[dict(type="session.closed", reason="remote_hangup", usage=dict(seconds=7))])
        finally:
            self.release.set()
        await asyncio.wait_for(self.reader,3)
        self.assertEqual([a for a,_ in self.signed],["voice","events"])
        self.assertEqual(self.socket.sent,[])
        self.assertEqual(self.browser,[dict(type="session.closed", reason="remote_hangup", usage=dict(seconds=7))])

    async def test_hangup_cannot_hide_superseded_committed_tool(self):
        self.socket.events.put_nowait(command())
        self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
        try:
            await asyncio.to_thread(agent_messages.events, self.fixture.agent,
                                    agent_arrival.https(self.fixture.cfg.origin))
            self.socket.end("remote_hangup")
            await asyncio.wait_for(self.terminal.wait(), 2)
        finally:
            self.release.set()
        with self.assertRaises(agent_arrival.Superseded):
            await asyncio.wait_for(self.reader, 3)
        self.assertEqual([a for a,_ in self.signed], ["tool","events"])
        self.assertEqual(self.socket.sent, [])
        with self.fixture.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)

    async def test_close_while_waiting_for_signed_read(self):
        self.hold = "events"
        status = await asyncio.to_thread(self.grant.self_status)
        refresh = asyncio.create_task(self.relay.refresh_context())
        try:
            self.assertTrue(await asyncio.to_thread(self.entered.wait, 3))
            # Private activity was sent before the signed read began.
            opening = list(self.socket.sent)
            self.assertTrue(all(e["type"] == "session.thinking.append" for e in opening))
            self.assertEqual("".join(e["content"] for e in opening), status)
            self.socket.events.put_nowait(command())
            async with asyncio.timeout(2):
                while "one" not in self.relay.pending:
                    await asyncio.sleep(.005)
            self.relay._request_close()
            await asyncio.wait_for(self.reader, 2)
            self.assertEqual(self.browser,[dict(type="session.closed",reason="close_requested",usage=dict(seconds=7))])
        finally:
            self.release.set()
            await asyncio.wait_for(refresh,3)
        self.assertNotIn("tool",[k for k,_ in self.signed])
        self.assertEqual(self.socket.sent, [*opening, dict(type="session.close")])


    async def status_overlap(self,mode):
        self.hold="voice"
        original=agent_arrival.https(self.fixture.cfg.origin)
        tool_return,tool_release=Event(),Event()
        final_enter,final_release=Event(),Event()
        voice_count=0
        guard=Lock()
        def exchange(packet):
            nonlocal voice_count
            action="tool" if "tool" in packet["data"] else packet["action"]
            nth=0
            if action=="voice":
                with guard:
                    voice_count+=1
                    nth=voice_count
            reply=original(packet)
            if action=="tool":
                tool_return.set()
                if not tool_release.wait(5):raise TimeoutError("Tool reply not released")
            elif action=="voice" and nth==2:
                final_enter.set()
                if not final_release.wait(5):raise TimeoutError("Current status reply not released")
            return reply
        exchange.studio_origin=original.studio_origin
        self.enterContext(patch.object(agent_arrival,"https",return_value=exchange))
        entered_send=asyncio.Event()
        send=self.relay._send_tool
        async def observe_send(*args,**kw):
            entered_send.set()
            return await send(*args,**kw)
        self.enterContext(patch.object(self.relay,"_send_tool",side_effect=observe_send))
        marker=self.relay._visit_check
        now=asyncio.get_running_loop().time()
        refresh=asyncio.Event()
        watcher=asyncio.create_task(self.relay._remote_authority(now+30,refresh))
        self.relay._authority=watcher
        try:
            self.assertTrue(await asyncio.to_thread(self.entered.wait,3))
            # The real old signed observer response is retained on its worker.
            self.socket.events.put_nowait(command())
            self.assertTrue(await asyncio.to_thread(tool_return.wait,3))
            with self.fixture.f.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)
                if mode=="refused":
                    db.execute("UPDATE org_calls SET status='ended',live_seconds=7 WHERE ticket=%s",(self.grant.ticket,))
            self.assertEqual(self.browser,[])
            self.hold=None
            self.release.set()
            self.assertTrue(await asyncio.to_thread(final_enter.wait,3))
            self.assertIs(self.relay._visit_check,marker)
            tool_release.set()
            await asyncio.wait_for(entered_send.wait(),3)
            # The actual command committed, but the retry's real signed
            # status response is still held. No output may overtake it.
            self.assertEqual(self.browser,[])
            self.assertFalse(self.socket.continued.is_set())
            if mode=="terminal":
                self.socket.end("remote_hangup")
                await asyncio.wait_for(self.terminal.wait(),3)
                self.assertEqual([e["type"] for e in self.browser],["session.closed"])
                self.assertFalse(self.socket.continued.is_set())
            final_release.set()
            if mode=="current":
                await asyncio.wait_for(self.socket.continued.wait(),3)
                self.assertEqual(self.browser[0],dict(type="studio.display",agent_camera=False,agent_camera_id="one"))
                self.assertEqual([e["type"] for e in self.socket.sent],["response.item.create","response.create"])
                self.assertIs(self.relay._visit_check,marker)
            elif mode=="refused":
                # A genuine refusal closes the relay and cancels its watchdog.
                # Wait for the actual terminal and worker ownership, not an
                # artificial successful return from that cancelled task.
                await asyncio.wait_for(self.terminal.wait(),3)
                done,_=await asyncio.wait({watcher},timeout=3)
                self.assertIn(watcher,done)
                if not watcher.cancelled():self.assertIsNone(watcher.exception())
                self.assertTrue(self.relay.authority_lost)
                self.assertIs(self.relay._visit,False)
                self.assertNotEqual(self.relay._visit_check,marker)
                self.assertFalse(self.socket.continued.is_set())
                self.assertFalse(any(e["type"]=="studio.display" for e in self.browser))
            else:
                self.assertFalse(self.socket.continued.is_set())
            self.assertEqual(sum(k=="tool" for k,_ in self.signed),1)
            with self.fixture.f.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)
            self.assertEqual([k for k,_ in self.signed],["voice","tool","voice"])
            first=self.signed[0][1]
            self.assertEqual([serial for _,serial in self.signed],[first,first+1,first+1])
        finally:
            self.release.set();tool_release.set();final_release.set()
            watcher.cancel()
            await asyncio.gather(watcher,return_exceptions=True)
            if not self.reader.done():self.socket.end()
            await asyncio.gather(self.reader,return_exceptions=True)
        self.assertEqual(sum(e["type"]=="studio.display" for e in self.browser),int(mode=="current"))
        self.assertEqual(self.socket.continued.is_set(),mode=="current")

    async def test_status_conflict_current_result(self):await self.status_overlap("current")
    async def test_status_conflict_refused_result(self):await self.status_overlap("refused")
    async def test_status_conflict_terminal_result(self):await self.status_overlap("terminal")

    async def recall_overlap(self,mode):
        from studio import agent_call_memory,agent_notepad
        OLD="Synthetic amber note, never a spoken or forwarded message."
        NEW="Synthetic copper note, revised after the selected read."
        agent=self.fixture.agent
        with agent.store(write=True) as db:
            agent_notepad.write(db,agent.actor,dict(text=OLD),now=100)
        self.relay.names.add("local_recall")
        self.hold="voice"
        entered=asyncio.Event()
        send=self.relay._send_recall
        async def arrive(sender,event,call,value,result):
            self.assertEqual(call,"one")
            self.assertIn(OLD,str(value))
            self.assertIn(OLD,str(event))
            entered.set()
            return await send(sender,event,call,value,result)
        self.enterContext(patch.object(self.relay,"_send_recall",side_effect=arrive))
        marker=self.relay._visit_check
        now=asyncio.get_running_loop().time()
        watcher=asyncio.create_task(self.relay._remote_authority(now+30,asyncio.Event()))
        self.relay._authority=watcher
        try:
            self.assertTrue(await asyncio.to_thread(self.entered.wait,3))
            # The first actual signed read is in flight. Other exact voice
            # reads for the selected recall are free to finish independently.
            self.hold=None
            self.socket.events.put_nowait(command("local_recall",dict(query="",cursor="",open=[agent_notepad.ID])))
            await asyncio.wait_for(entered.wait(),3)
            self.assertIs(self.relay._visit_check,marker)
            self.assertEqual(self.socket.sent,[])
            self.assertEqual(self.browser,[])
            if mode=="revised":
                with agent.store(write=True) as db:
                    agent_notepad.write(db,agent.actor,dict(text=NEW),now=101)
            elif mode=="withdrawn":
                with agent.store(write=True) as db:
                    agent_notepad.write(db,agent.actor,dict(text=""),now=101)
            self.release.set()
            await asyncio.wait_for(self.socket.continued.wait(),3)
            self.assertEqual([e["type"] for e in self.socket.sent],["response.item.create","response.create"])
            hit=self.socket.sent[0]["item"]["output"]
            expected_old=mode=="current"
            self.assertEqual(OLD in hit,expected_old)
            self.assertNotIn(NEW,hit)
            if not expected_old:
                self.assertIn(agent_call_memory.RECALL_UNAVAILABLE,hit)
            self.assertEqual(self.browser,[])
            self.assertIs(self.relay._visit_check,marker)
            self.assertEqual([k for k,_ in self.signed],["voice","voice","voice"])
            self.assertEqual(len({serial for _,serial in self.signed}),1)
        finally:
            self.release.set()
            watcher.cancel()
            await asyncio.gather(watcher,return_exceptions=True)
            if not self.reader.done():self.socket.end()
            await asyncio.gather(self.reader,return_exceptions=True)

    async def test_recall_observer_current(self):await self.recall_overlap("current")
    async def test_recall_observer_revised(self):await self.recall_overlap("revised")
    async def test_recall_observer_withdrawn(self):await self.recall_overlap("withdrawn")

    async def catchup_overlap(self,count,mode="current"):
        pages=(count+19)//20
        self.hold=None
        actor=self.grant._record["member"]
        with self.fixture.f.db() as db:
            after=db.execute("SELECT max(id) FROM org_events").fetchone()[0] or 0
            ids=[org_store.event(db,self.fixture.now,"owner","message","Current context",
                    f"Synthetic incoming source {i}.",peer=actor,notify=True) for i in range(count)]
        entered=[Event() for _ in range(pages+1)]
        release=[Event() for _ in range(pages+1)]
        lock=Lock()
        voice_count=0
        original=agent_arrival.https(self.fixture.cfg.origin)
        def transport(packet):
            nonlocal voice_count
            action="tool" if "tool" in packet["data"] else packet["action"]
            index=None
            if action=="voice":
                with lock:
                    index=voice_count
                    voice_count+=1
            result=original(packet)
            if index is not None and index<=pages:
                entered[index].set()
                if not release[index].wait(10):raise TimeoutError("Signed status response not released.")
            return result
        transport.studio_origin=original.studio_origin
        self.enterContext(patch.object(agent_arrival,"https",return_value=transport))
        sending=asyncio.Event()
        send=self.relay._send_tool
        async def observe_send(*args,**kwargs):
            sending.set()
            return await send(*args,**kwargs)
        self.enterContext(patch.object(self.relay,"_send_tool",side_effect=observe_send))
        marker=self.relay._visit_check
        now=asyncio.get_running_loop().time()
        watcher=asyncio.create_task(self.relay._remote_authority(now+30,asyncio.Event()))
        self.relay._authority=watcher
        try:
            self.assertTrue(await asyncio.to_thread(entered[0].wait,3))
            self.socket.events.put_nowait(command())
            await asyncio.wait_for(sending.wait(),3)
            self.assertEqual(self.browser,[])
            cursor=None
            seen=[]
            lengths=[]
            for i in range(pages):
                self.assertTrue(await asyncio.to_thread(entered[i].wait,3))
                page=await asyncio.to_thread(agent_messages.events,self.fixture.agent,transport,
                    **(dict(cursor=cursor) if cursor else dict(after=after)))
                seen.extend(e["id"] for e in page["events"])
                lengths.append(len(page["events"]))
                self.assertEqual(page["more"],i+1<pages)
                cursor=page["cursor"]
                self.assertEqual(self.browser,[])
                self.assertFalse(self.socket.continued.is_set())
                if mode=="refused" and i+1==pages:
                    with self.fixture.f.db() as db:
                        db.execute("UPDATE org_calls SET status='ended',live_seconds=7 WHERE ticket=%s",(self.grant.ticket,))
                release[i].set()
            self.assertEqual(lengths,[min(20,count-i*20) for i in range(pages)])
            self.assertEqual(seen,ids)
            self.assertTrue(await asyncio.to_thread(entered[pages].wait,8))
            self.assertEqual(self.browser,[])
            self.assertFalse(self.socket.continued.is_set())
            release[pages].set()
            if mode=="refused":
                await asyncio.wait_for(self.terminal.wait(),3)
                self.assertTrue(self.relay.authority_lost)
                self.assertIs(self.relay._visit,False)
                self.assertNotEqual(self.relay._visit_check,marker)
                self.assertFalse(self.socket.continued.is_set())
                self.assertFalse(any(e["type"]=="studio.display" for e in self.browser))
            else:
                await asyncio.wait_for(self.socket.continued.wait(),3)
                self.assertIs(self.relay._visit_check,marker)
                self.assertEqual(self.browser[0],dict(type="studio.display",agent_camera=False,agent_camera_id="one"))
                self.assertEqual([e["type"] for e in self.socket.sent],["response.item.create","response.create"])
            self.assertEqual(sum(k=="tool" for k,_ in self.signed),1)
            self.assertEqual(sum(k=="events" for k,_ in self.signed),pages)
            with self.fixture.f.db() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM org_voice_tools").fetchone()[0],1)
            first=self.signed[0][1]
            expected=[("voice",first),("tool",first+1)]
            for i in range(pages):expected.extend([("events",first+i+2),("voice",first+i+2)])
            self.assertEqual(self.signed,expected)
        finally:
            for flag in release:flag.set()
            watcher.cancel()
            await asyncio.gather(watcher,return_exceptions=True)
            if not self.reader.done():self.socket.end()
            await asyncio.gather(self.reader,return_exceptions=True)
        self.assertEqual(sum(e["type"]=="studio.display" for e in self.browser),int(mode=="current"))
        self.assertEqual(self.socket.continued.is_set(),mode=="current")

    async def test_three_event_pages_during_committed_tool(self):await self.catchup_overlap(41)
    async def test_six_event_pages_during_committed_tool(self):await self.catchup_overlap(101)
    async def test_catchup_then_genuine_refusal(self):await self.catchup_overlap(41,"refused")

    async def test_same_local_sequence_rejection_is_not_progress(self):
        # A real signed page reaches Studio. Restore the original local
        # sequence to model a stale local copy of the same exact placement.
        self.hold=None
        agent=self.fixture.agent
        with agent.store() as db:
            old=db.execute("SELECT serial FROM arrival_link").fetchone()[0]
        await asyncio.to_thread(agent_messages.events,agent,agent_arrival.https(self.fixture.cfg.origin))
        with agent.store(write=True) as db:
            self.assertEqual(db.execute("SELECT serial FROM arrival_link").fetchone()[0],old+1)
            db.execute("UPDATE arrival_link SET serial=?",(old,))
        self.signed.clear()
        marker=self.relay._visit_check
        now=asyncio.get_running_loop().time()
        create=asyncio.create_task
        observer=None
        def track(coro,*args,**kw):
            nonlocal observer
            task=create(coro,*args,**kw)
            if observer is None and coro.__qualname__=="to_thread":
                observer=task
                # Cancel at actual worker completion, before the shielded
                # watchdog has a chance to resume and retrieve the rejection.
                task.add_done_callback(lambda _:watcher.cancel())
            return task
        with patch.object(asyncio,"create_task",side_effect=track):
            watcher=create(self.relay._remote_authority(now+30,asyncio.Event()))
            self.relay._authority=watcher
            try:
                async with asyncio.timeout(3):
                    while observer is None or not observer.done():await asyncio.sleep(0)
                self.assertNotEqual(self.relay._visit_check,marker)
                self.assertEqual(self.signed,[("voice",old)])
                self.assertFalse(self.socket.continued.is_set())
                self.assertEqual(self.browser,[])
                await asyncio.gather(watcher,return_exceptions=True)
                self.assertTrue(watcher.cancelled())
                await asyncio.sleep(0)
                # CPython logs an un-retrieved task exception when this
                # flag remains set. Checking it does not consume the error.
                self.assertFalse(observer._log_traceback)
            finally:
                watcher.cancel()
                await asyncio.gather(watcher,return_exceptions=True)
                if not self.reader.done():self.socket.end()
                await asyncio.gather(self.reader,return_exceptions=True)

class ReadFailure(IsolatedAsyncioTestCase):
    async def test_only_abandoned_sequence_conflicts_can_be_discarded(self):
        for failure in (agent_arrival.StaleSequence, agent_arrival.SequenceRejected,
                        agent_arrival.ResponseRejected, OSError, ValueError, RuntimeError):
            with self.subTest(failure=failure):
                socket = Socket()
                release, entered = Event(), Event()
                def read(*args):
                    entered.set()
                    if not release.wait(5):
                        raise AssertionError("Read not released")
                    raise failure("Late read")
                async def notice(event):
                    self.assertEqual(event["type"],"session.closed")
                    release.set()
                grant = NS(context="private", api_key="fixture", current=lambda:True,
                           settle=lambda *a, **kw:None, live_tool=read)
                relay = agent_live_sdk._Relay(grant, socket, notice, {"local_recall"}, "sid", worker=object())
                socket.events.put_nowait(command("local_recall", dict(query="note", cursor="", open=[])))
                reader = asyncio.create_task(relay.outgoing())
                try:
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    socket.end("remote_hangup")
                    if failure in (agent_arrival.StaleSequence,agent_arrival.SequenceRejected):
                        await asyncio.wait_for(reader,3)
                    else:
                        with self.assertRaisesRegex(failure,"Late read"):
                            await asyncio.wait_for(reader,3)
                finally:
                    release.set()
                    reader.cancel()
                    await asyncio.gather(reader,return_exceptions=True)
                self.assertTrue(relay.closed)
                self.assertEqual(socket.sent,[])


class Native(IsolatedAsyncioTestCase):
    async def test_untagged_read_cannot_dispatch_after_cancellation(self):
        for reason in ("replacement", "response.failed", "response.incomplete"):
            with self.subTest(reason=reason):
                entered, release = Event(), Event()
                admitted = []

                def choose(choice, call, selection):
                    current = relay._admit_tool(lambda: True, call_id=call, current=lambda db: True)
                    if call == "old":
                        entered.set()
                        if not release.wait(5):
                            raise TimeoutError("Read not released")
                    if current and current():
                        admitted.append(call)

                grant = NS(context="private", api_key="fixture", current=lambda: True,
                           settle=lambda *a, **kw: None)
                relay = agent_live_sdk._Relay(grant, Socket(), None, {"studio_native"}, "sid",
                                              worker=object(), native=NS(choose=choose, close=lambda: None))
                args = {"choice":"catalog", "arguments":""}

                async def events():
                    yield command("studio_native", args, "old")
                    self.assertTrue(await asyncio.to_thread(entered.wait, 2))
                    if reason != "replacement":
                        yield NS(type="response.event", event=dict(type=reason, response=dict(id="first")))
                        self.assertNotIn("old", relay.pending)
                    yield command("studio_native", args, "fresh")
                    self.assertNotIn("old", relay.pending)
                    release.set()

                try:
                    await relay._read(events(), None)
                    await asyncio.wait_for(relay._native_task, 3)
                finally:
                    release.set()
                self.assertEqual(admitted, ["fresh"])
                self.assertFalse(relay.pending)

    async def test_cancelled_native_read_finishes_before_next_signed_tool(self):
        await self.cancelled_read(hangup=False)

    async def test_hangup_during_cancelled_native_read_blocks_queued_tool(self):
        await self.cancelled_read(hangup=True)

    async def cancelled_read(self, *, hangup):
        reading, release, called = Event(), Event(), Event()
        stopped = asyncio.Event()
        order = []
        def choose(choice, call, selection):
            reading.set()
            if not release.wait(5):
                raise TimeoutError("Read not released")
            order.append("read finished")
            return dict(state="unavailable")
        def tool(*args):
            order.append("tool")
            called.set()
            return dict(result="ok")
        native = NS(choose=choose, close=stopped.set)
        grant = NS(context="private", api_key="fixture", current=lambda:True,
                   settle=lambda *a, **kw:None, live_tool=tool)
        socket = Socket()
        async def deliver(event):
            pass
        relay = agent_live_sdk._Relay(grant, socket, deliver, {"studio_native","present_steps"},
                                      "sid", worker=object(), native=native)
        reader = asyncio.create_task(relay.outgoing())
        try:
            socket.events.put_nowait(command("studio_native", {"choice":"catalog","arguments":""}))
            self.assertTrue(await asyncio.to_thread(reading.wait, 2))
            first = relay._native_task
            socket.events.put_nowait(command(call="two"))
            done, _ = await asyncio.wait({first}, timeout=2)
            self.assertIn(first, done)
            self.assertNotIn("one", relay.pending)
            self.assertFalse(stopped.is_set())
            self.assertFalse(await asyncio.to_thread(called.wait,.2))
            if hangup:
                socket.end("remote_hangup")
                await asyncio.wait_for(reader, 2)
                self.assertTrue(relay.closed)
            else:
                release.set()
                await asyncio.wait_for(socket.continued.wait(), 3)
        finally:
            release.set()
            if not reader.done():
                socket.end()
            await asyncio.wait_for(reader, 3)
        self.assertTrue(stopped.is_set())
        if hangup:
            # Join the admitted thread even though its reader has already ended.
            async with asyncio.timeout(2), relay._serial:
                pass
            self.assertEqual(order, ["read finished"])
            self.assertEqual(socket.sent, [])
            return
        self.assertEqual(order, ["read finished","tool"])
        self.assertEqual([e["item"]["call_id"] for e in socket.sent if "item" in e],["two"])
