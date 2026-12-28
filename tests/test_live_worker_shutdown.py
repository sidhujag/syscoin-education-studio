"""Private worker shutdown with a single in-memory socket and local callbacks."""
import asyncio
import threading
from types import SimpleNamespace as Event
from unittest import IsolatedAsyncioTestCase

from studio import agent_call_memory, agent_live_sdk


def terminal(seconds,**extra):
    return Event(type="session.closed",session=Event(id="s1"),reason="remote_hangup",
                 usage=Event(seconds=seconds),**extra)


class Shutdown(IsolatedAsyncioTestCase):
    def setUp(self):
        self.ends=[]
        self.reads=[]
        self.writes=[]
        self.final_ready=asyncio.Event()
        self.final_ready.set()
        self.grant=Event(context="private",api_key="local-test-key",current=lambda:True,
                         observer_current=lambda **kw:True,end_observer=lambda sid,closed:self.ends.append((sid,closed)))

    async def __aiter__(self):
        self.reads.append(asyncio.current_task())
        yield Event(type="session.usage.updated",usage=Event(seconds=3))
        await self.final_ready.wait()
        yield terminal(8)

    async def send(self,event):
        self.writes.append(event)
        self.final_ready.set()

    async def run_relay(self,notify,receive):
        relay=agent_live_sdk._Relay(self.grant,self,notify,set(),"s1",worker=object())
        try:
            await relay.pump(receive)
        finally:
            await relay.finish_observer()

    async def test_broken_notification_does_not_discard_final_usage(self):
        calls=[]; notices=[]
        self.grant.settle=lambda usage,final:calls.append((usage,final))
        async def notify(event):
            notices.append(event["type"])
            raise BrokenPipeError("Call pipe closed")
        with self.assertRaises(BrokenPipeError):
            await asyncio.wait_for(self.run_relay(notify,asyncio.Queue().get),3)
        self.assertEqual(calls,[({"seconds":3},False),({"seconds":8},True)])
        self.assertEqual(notices,["session.usage.updated"])
        self.assertEqual(len(self.reads),1)
        self.assertEqual(self.ends,[("s1",False)])

    async def test_explicit_close_releases_a_blocked_delivery_and_reads_the_receipt(self):
        # This socket returns the final only after the outgoing close.
        self.final_ready.clear()
        calls=[]; notices=[]
        pending=asyncio.Event()
        self.grant.settle=lambda usage,final:calls.append((usage,final))
        async def notify(event):
            notices.append(event["type"])
            pending.set()
            await asyncio.Event().wait()
        async def receive():
            await pending.wait()
            return {"type":"session.close"}
        async with asyncio.timeout(4):
            with self.assertRaises(TimeoutError):
                await self.run_relay(notify,receive)
        self.assertEqual(calls,[({"seconds":3},False),({"seconds":8},True)])
        self.assertEqual(notices,["session.usage.updated"])
        self.assertEqual(self.writes,[{"type":"session.close"}])
        self.assertEqual(self.ends,[("s1",False)])

    async def cancel_during_write(self,*,hold_final=False,fail=False):
        loop=asyncio.get_running_loop()
        writing=asyncio.Event()
        release=threading.Event()
        self.commits=[]
        def settle(usage,final):
            if final==hold_final:
                loop.call_soon_threadsafe(writing.set)
                if not release.wait(4):
                    raise TimeoutError("Fixture did not release storage")
                if fail:
                    raise OSError("Local usage write failed")
            self.commits.append((usage,final))
        self.grant.settle=settle
        async def notify(event): pass
        task=asyncio.create_task(self.run_relay(notify,asyncio.Queue().get))
        try:
            await asyncio.wait_for(writing.wait(),1)
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            # The real local transaction can outlive the socket deadline.
            loop.call_later(2.15 if hold_final else .05,release.set)
            await asyncio.wait_for(task,4)
        finally:
            release.set()
            await asyncio.gather(task,return_exceptions=True)

    async def test_stop_keeps_the_original_reader_and_usage_order(self):
        with self.assertRaises(asyncio.CancelledError):
            await self.cancel_during_write()
        self.assertEqual(len(self.reads),1)
        self.assertEqual(self.commits,[({"seconds":3},False),({"seconds":8},True)])
        self.assertEqual(self.ends,[("s1",False)])

    async def test_failed_interim_cannot_be_overtaken_by_a_final(self):
        with self.assertRaisesRegex(OSError,"Local usage write failed"):
            await self.cancel_during_write(fail=True)
        self.assertEqual(len(self.reads),1)
        self.assertEqual(self.commits,[])
        self.assertEqual(self.ends,[("s1",False)])

    async def test_rejected_tool_still_drains_a_receipt_on_the_same_iterator(self):
        self.grant.context="meet"
        self.final_ready.clear()
        calls=[]; sent=[]
        class Socket:
            async def __aiter__(inner):
                self.reads.append(asyncio.current_task())
                yield Event(type="response.event",event=dict(type="response.output_item.done",
                    item=dict(type="function_call",name="send_studio_message",call_id="not-permitted",arguments="{}")))
                await self.final_ready.wait()
                yield terminal(9)
            async def send(inner,event): await self.send(event)
        self.grant.settle=lambda usage,final:calls.append((usage,final))
        async def notify(event): sent.append(event)
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1")
        try:
            with self.assertRaises(ValueError):
                await asyncio.wait_for(relay.pump(asyncio.Queue().get),2)
        finally:
            await relay.finish_observer()
        self.assertEqual(len(self.reads),1)
        self.assertEqual(self.writes,[{"type":"session.close"}])
        self.assertEqual(calls,[({"seconds":9},True)])
        self.assertEqual(sent,[])

    async def test_slow_final_storage_error_is_observed_before_teardown(self):
        with self.assertRaisesRegex(OSError,"Local usage write failed"):
            await self.cancel_during_write(hold_final=True,fail=True)
        self.assertEqual(self.commits,[({"seconds":3},False)])
        self.assertEqual(self.ends,[("s1",False)])

    async def test_close_interrupts_pending_media_but_keeps_ordered_usage(self):
        self.grant.context="meet"
        self.final_ready.clear()
        pending=asyncio.Event()
        release=asyncio.Event()
        delivered=[]
        loop=asyncio.get_running_loop()
        class Socket:
            async def __aiter__(inner):
                yield Event(type="session.usage.updated",usage=Event(seconds=3))
                yield Event(type="session.input_transcript.delta",event_id="heard",start_ms=1,end_ms=5,delta="speech")
                yield Event(type="session.output_audio.delta",delta="AAA=")
                await self.final_ready.wait()
                yield terminal(8)
            async def send(inner,event): await self.send(event)
        def settle(data,final):
            if final:
                loop.call_soon_threadsafe(release.set)
        async def notify(event):
            if event["type"]=="session.usage.updated":
                pending.set()
                await release.wait()
            delivered.append(event["type"])
        async def receive():
            await pending.wait()
            return {"type":"session.close"}
        self.grant.settle=settle
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1")
        try:
            await asyncio.wait_for(relay.pump(receive),3)
        finally:
            release.set()
            await relay.finish_observer()
        self.assertEqual(delivered,["session.usage.updated","session.closed"])
        self.assertEqual(self.writes,[{"type":"session.close"}])

    async def test_close_reads_the_final_before_joining_a_dispatched_worker_tool(self):
        await self.close_during_operation(Event(type="response.event",event=dict(type="response.output_item.done",
            item=dict(type="function_call",name="studio_status",call_id="progress",arguments="{}"))),
            ("studio_status","progress"))

    async def test_close_while_recording_a_rate_limit_keeps_the_final(self):
        await self.close_during_operation(Event(type="error",error=Event(code="rate_limit_exceeded")),
                                          ("cooldown",60))

    async def test_disconnect_joins_cooldown_without_losing_the_socket_error(self):
        loop=asyncio.get_running_loop()
        async def disconnect(broken):
            entered,release=asyncio.Event(),threading.Event()
            pauses=[]
            def cooldown(seconds):
                loop.call_soon_threadsafe(entered.set)
                if not release.wait(5):
                    raise TimeoutError("Fixture did not release cooldown")
                pauses.append(seconds)
            class Live:
                async def __aiter__(inner):
                    yield Event(type="error",error=Event(type="rate_limit_error",code="rate_limit_exceeded"))
                    await entered.wait()
                    if broken:
                        raise ConnectionError("Lost socket")
                async def send(inner,event): await self.send(event)
            grant=Event(**vars(self.grant),cooldown=cooldown)
            relay=agent_live_sdk._Relay(grant,Live(),None,set(),"s1")
            reader=asyncio.create_task(relay.outgoing(notify=False))
            try:
                await asyncio.wait_for(entered.wait(),2)
                # The two-second socket deadline must not cancel the local write.
                done,_=await asyncio.wait({reader},timeout=2.2)
            finally:
                release.set()
                result,=await asyncio.wait_for(asyncio.gather(reader,return_exceptions=True),2)
            return broken,done,pauses,result

        for broken,done,pauses,result in await asyncio.gather(disconnect(False),disconnect(True)):
            with self.subTest(broken=broken):
                self.assertFalse(done,"Reader returned while cooldown was still writing")
                self.assertEqual(pauses,[60])
                self.assertIsInstance(result,ConnectionError if broken else RuntimeError)
                self.assertEqual(str(result),"Lost socket" if broken else "Missing Live receipt.")

    async def test_failed_delivery_on_cancellation_preserves_queued_usage(self):
        sending=asyncio.Event()
        receipts=[]
        class Live:
            async def __aiter__(inner):
                yield Event(type="response.event",event=dict(type="response.output_item.done",
                    item=dict(type="function_call",name="studio_status",call_id="read",arguments="{}")))
                await sending.wait()
                yield Event(type="session.usage.updated",usage=Event(seconds=3))
                yield Event(type="error",error=Event(type="server_error"))
                yield terminal(8)
            async def send(inner,event):
                self.writes.append(event["type"])
                if event["type"]=="response.item.create":
                    sending.set()
                    try:
                        await asyncio.Future()
                    except asyncio.CancelledError:
                        raise OSError("Write interrupted") from None
        self.grant.live_tool=lambda *_:{"result":{"state":"ok"}}
        self.grant.settle=lambda usage,final:receipts.append((usage,final))
        relay=agent_live_sdk._Relay(self.grant,Live(),None,{"studio_status"},"s1",worker=object())
        with self.assertRaisesRegex(RuntimeError,"Live interrupted"):
            await asyncio.wait_for(relay.outgoing(notify=False),3)
        self.assertEqual(receipts,[({"seconds":3},False),({"seconds":8},True)])
        self.assertEqual(self.writes,["response.item.create","session.close"])

    async def test_provider_stop_does_not_wait_for_a_stalled_native_continuation(self):
        for fatal in (False,True):
            with self.subTest(fatal=fatal):
                sending=asyncio.Event()
                writes=[];receipts=[]
                class Live:
                    async def __aiter__(inner):
                        yield Event(type="response.event",event=dict(type="response.output_item.done",
                            item=dict(type="function_call",name="studio_native",call_id="read",arguments='{"choice":"catalog"}')))
                        await sending.wait()
                        yield Event(type="response.event",event=dict(type="response.incomplete",
                            response=dict(id="answer",usage=dict(input_tokens=3,output_tokens=2))))
                        if fatal:
                            yield Event(type="error",error=Event(type="server_error"))
                        yield terminal(8)
                    async def send(inner,event):
                        writes.append(event["type"])
                        if event["type"]=="response.create":
                            sending.set()
                            await asyncio.Future()
                self.grant.settle=lambda usage,final:receipts.append((usage,final))
                native=Event(choose=lambda *args:dict(state="read"),current_results=lambda calls:calls,close=lambda:None)
                relay=agent_live_sdk._Relay(self.grant,Live(),None,{"studio_native"},"s1",worker=object(),native=native)
                try:
                    work=asyncio.wait_for(relay.outgoing(notify=False),2)
                    if fatal:
                        with self.assertRaisesRegex(RuntimeError,"Live interrupted"):
                            await work
                    else:
                        await work
                    self.assertEqual(writes,["response.item.create","response.create"]+(["session.close"] if fatal else []))
                    self.assertEqual(receipts,[({"responses":[dict(id="answer",inputs=3,outputs=2,cached=None)]},False),
                                               ({"seconds":8},True)])
                finally:
                    await relay.finish_observer()

    async def test_accepted_hangup_retires_work_before_ordered_reader(self):
        # The media callback runs before older data-channel messages drain.
        # A result may return in that gap, while the relay still owns the receipt.
        for stop in ("before", "during", "open"):
            with self.subTest(stop=stop):
                peer=Event(media_stopped=stop=="before")
                calls,writes,receipts=[],[],[]
                def tool(name,*_):
                    calls.append(name)
                    if stop=="during":
                        peer.media_stopped=True
                    return {"result":"ready"}
                class Live:
                    async def send(inner,event):
                        writes.append(event["type"])
                async def events():
                    yield Event(type="response.event",event=dict(type="response.output_item.done",
                        item=dict(type="function_call",name="studio_status",call_id="tool",arguments="{}")))
                    yield Event(type="session.usage.updated",usage=Event(seconds=3))
                grant=Event(**vars(self.grant),live_tool=tool,
                            settle=lambda usage,final:receipts.append((usage,final)))
                relay=agent_live_sdk._Relay(grant,Live(),None,{"studio_status"},"s1",worker=peer)
                await relay._read(events(),None)
                self.assertEqual(calls,[] if stop=="before" else ["studio_status"])
                self.assertEqual(writes,["response.item.create","response.create"] if stop=="open" else [])
                self.assertFalse(relay.pending)
                self.assertEqual(receipts,[({"seconds":3},False)])
                self.assertFalse(relay.draining)  # The ordered close is still pending.

    async def test_accepted_hangup_during_private_context_validation(self):
        peer=Event(media_stopped=False)
        def current():
            peer.media_stopped=True
            return True
        self.grant.live_context=lambda *_:"new context"
        self.grant.context_access=lambda *args,**kwargs:True
        self.grant.current=current
        relay=agent_live_sdk._Relay(self.grant,self,None,set(),"s1",worker=peer)
        await relay.refresh_context()
        self.assertEqual(self.writes,[])
        self.assertIsNone(relay._context_read)
        self.assertFalse(relay.draining)

    async def test_provider_error_while_a_tool_is_held(self):
        for kind,code,recoverable in (
                ("rate_limit_error","rate_limit_exceeded",False),
                ("server_error","service_unavailable",False),
                ("invalid_request_error","invalid_payload",True),
                ("client_error","responses_validation_failed",True)):
            with self.subTest(kind=kind,code=code):
                await self.held_tool_error(kind,code,recoverable)

    async def held_tool_error(self,kind,code,recoverable):
        loop=asyncio.get_running_loop()
        running,read,release=asyncio.Event(),asyncio.Event(),threading.Event()
        resume,settled=asyncio.Event(),asyncio.Event()
        cooldown,complete=threading.Event(),threading.Event()
        writes,receipts,pauses=[],[],[]
        def tool(*_):
            loop.call_soon_threadsafe(running.set)
            if not release.wait(5):
                raise TimeoutError("Tool not released")
            complete.set()
            return {"result":{"state":"ok"}}
        def pause(seconds):
            pauses.append(seconds)
            if not cooldown.wait(5):
                raise TimeoutError("Cooldown not released")
        def settle(usage,final):
            receipts.append((usage,final))
            if final:
                loop.call_soon_threadsafe(settled.set)
        class Live:
            async def __aiter__(inner):
                yield Event(type="response.event",event=dict(type="response.output_item.done",
                    item=dict(type="function_call",name="studio_status",call_id="tool",arguments="{}")))
                await running.wait()
                yield Event(type="session.usage.updated",usage=Event(seconds=3))
                read.set()
                yield Event(type="error",error=Event(type=kind,code=code))
                await resume.wait()
                yield terminal(7)
            async def send(inner,event):
                writes.append(event["type"])
                if event["type"] in ("session.close","response.create"):
                    resume.set()
        grant=Event(**vars(self.grant),live_tool=tool,cooldown=pause,settle=settle)
        relay=agent_live_sdk._Relay(grant,Live(),None,{"studio_status"},"s1",worker=object())
        work=asyncio.create_task(relay.outgoing(notify=False))
        try:
            await asyncio.wait_for(read.wait(),3)
            self.assertEqual(relay.draining,not recoverable)
            if recoverable:
                release.set()
            await asyncio.wait_for(settled.wait(),3)
            if not recoverable:
                self.assertFalse(work.done())
            self.assertEqual(receipts,[({"seconds":3},False),({"seconds":7},True)])
        finally:
            resume.set();release.set();cooldown.set()
            result,=await asyncio.wait_for(asyncio.gather(work,return_exceptions=True),3)
        self.assertTrue(complete.is_set())
        self.assertEqual(pauses,[60] if kind=="rate_limit_error" else [])
        if recoverable:
            self.assertIsNone(result)
            self.assertEqual(writes,["response.item.create","response.create"])
        else:
            self.assertIsInstance(result,RuntimeError)
            self.assertEqual(str(result),"Live interrupted.")
            self.assertEqual(writes,["session.close"])

    async def close_during_operation(self,operation,expected):
        self.final_ready.clear()
        entered=asyncio.Event()
        confirmed=asyncio.Event()
        release=threading.Event()
        loop=asyncio.get_running_loop()
        tools=[]; receipts=[]; notices=[]
        def tool(name,call,args):
            tools.append((name,call))
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(5):
                raise TimeoutError("Test did not release the operation")
            tools.append("finished")
            return {"result":{"state":"ok"}}
        class Socket:
            async def __aiter__(inner):
                self.reads.append(asyncio.current_task())
                yield operation
                await self.final_ready.wait()
                yield terminal(7)
            async def send(inner,event): await self.send(event)
        async def receive():
            await entered.wait()
            return {"type":"session.close"}
        async def notify(event):
            notices.append(event)
            if event["type"]=="session.closed":
                confirmed.set()
        self.grant.live_tool=tool
        self.grant.cooldown=lambda seconds:tool("cooldown",seconds,None)
        self.grant.settle=lambda usage,final:receipts.append((usage,final))
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,{"studio_status"},"s1",worker=object())
        pump=asyncio.create_task(relay.pump(receive))
        try:
            try:
                await asyncio.wait_for(confirmed.wait(),3)
                self.assertEqual(receipts,[({"seconds":7},True)])
                self.assertEqual(tools,[expected])
                self.assertFalse(pump.done())
            finally:
                release.set()
                if operation.type=="error":
                    with self.assertRaisesRegex(RuntimeError,r"^Live interrupted\.$"):
                        await asyncio.wait_for(pump,3)
                else:
                    await asyncio.wait_for(pump,3)
            self.assertEqual(tools,[expected,"finished"])
        finally:
            await relay.finish_observer()
        self.assertEqual(len(self.reads),1)
        self.assertEqual(self.writes,[{"type":"session.close"}])
        final=dict(type="session.closed",reason="remote_hangup",usage={"seconds":7})
        if operation.type=="error":
            final["status"]="interrupted"
        self.assertEqual(notices,[final])
        self.assertEqual(self.ends,[("s1",True)])

    async def test_remote_end_interrupts_playback_and_discards_queued_effects(self):
        playing=asyncio.Event()
        stopped=asyncio.Event()
        receipts=[]; notices=[]; actions=[]
        async def output(pcm,*,start_ms):
            actions.append(start_ms)
            playing.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        class Socket:
            async def __aiter__(inner):
                self.reads.append(asyncio.current_task())
                yield Event(type="session.output_audio.delta",delta="AAA=",start_ms=40)
                await playing.wait()
                yield Event(type="session.usage.updated",usage=Event(seconds=4))
                yield Event(type="response.event",event=dict(type="response.output_item.done",
                    item=dict(type="function_call",name="studio_status",call_id="late",arguments="{}")))
                yield Event(type="session.output_audio.delta",delta="AAA=",start_ms=60)
                yield terminal(8)
            async def send(inner,event): self.writes.append(event)
        async def notify(event): notices.append(event["type"])
        self.grant.live_tool=lambda *args:actions.append(args)
        self.grant.settle=lambda usage,final:receipts.append((usage,final))
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,{"studio_status"},"s1",worker=Event(output_pcm=output))
        try:
            await asyncio.wait_for(relay.pump(asyncio.Queue().get),3)
        finally:
            await relay.finish_observer()
        self.assertTrue(stopped.is_set())
        self.assertEqual(actions,[40])
        self.assertEqual(len(self.reads),1)
        self.assertEqual(receipts,[({"seconds":4},False),({"seconds":8},True)])
        self.assertEqual(notices,["session.usage.updated","session.closed"])
        self.assertEqual(self.writes,[])
        self.assertEqual(self.ends,[("s1",True)])

    async def test_private_audio_backpressure_releases_the_reader_on_close(self):
        self.final_ready.clear()
        playing=asyncio.Event()
        stopped=asyncio.Event()
        receipts=[]; notices=[]
        async def output(pcm,*,start_ms):
            self.assertEqual((pcm,start_ms),(bytes(2),40))
            playing.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()
        class Socket:
            async def __aiter__(inner):
                self.reads.append(asyncio.current_task())
                yield Event(type="session.usage.updated",usage=Event(seconds=3))
                yield Event(type="session.output_audio.delta",delta="AAA=",start_ms=40)
                await self.final_ready.wait()
                self.assertTrue(stopped.is_set())
                yield terminal(8)
            async def send(inner,event): await self.send(event)
        async def receive():
            await playing.wait()
            return {"type":"session.close"}
        async def notify(event): notices.append(event["type"])
        self.grant.settle=lambda usage,final:receipts.append((usage,final))
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1",worker=Event(output_pcm=output))
        try:
            await asyncio.wait_for(relay.pump(receive),3)
        finally:
            await relay.finish_observer()
        self.assertEqual(len(self.reads),1)
        self.assertEqual(receipts,[({"seconds":3},False),({"seconds":8},True)])
        self.assertEqual(notices,["session.usage.updated","session.closed"])
        self.assertEqual(self.writes,[{"type":"session.close"}])
        self.assertEqual(self.ends,[("s1",True)])

    async def test_hangup_publishes_usage_before_joining_the_open_watchdog(self):
        self.final_ready.clear()
        loop=asyncio.get_running_loop()
        release=threading.Event()
        notified=asyncio.Event()
        checks,receipts,notices=[],[],[]
        def observer(*,ended=False):
            if not ended:
                loop.call_soon_threadsafe(self.final_ready.set)
                if not release.wait(5):
                    raise TimeoutError("Open watchdog not released")
            checks.append(ended)
            return True
        async def notify(event):
            notices.append(event["type"])
            if event["type"]=="session.closed":
                notified.set()
        self.grant.observer_current=observer
        self.grant.settle=lambda usage,final:receipts.append((usage,final))
        task=asyncio.create_task(self.run_relay(notify,asyncio.Queue().get))
        try:
            await asyncio.wait_for(notified.wait(),3)
            self.assertEqual(receipts,[({"seconds":3},False),({"seconds":8},True)])
            self.assertEqual(notices,["session.usage.updated","session.closed"])
            await asyncio.wait([task],timeout=.1)
            self.assertFalse(task.done())
            self.assertEqual(checks,[])
        finally:
            release.set()
            await asyncio.wait_for(task,3)
        self.assertEqual(checks,[False,True])
        self.assertEqual(self.ends,[("s1",True)])

    async def test_open_grant_watcher_hands_off_to_ended_grant_before_commit(self):
        for allowed in (True,False):
            with self.subTest(allowed=allowed):
                committed=asyncio.Event()
                loop=asyncio.get_running_loop()
                checks=[]
                def settle(data,final):
                    if final:
                        loop.call_soon_threadsafe(committed.set)
                async def notify(event):
                    if event["type"]=="session.closed":
                        await asyncio.sleep(.05)  # The open-state poll could now see an ended grant.
                self.grant.settle=settle
                self.grant.observer_current=lambda *,ended:checks.append(ended) or allowed
                relay=agent_live_sdk._Relay(self.grant,self,notify,set(),"s1",worker=object())
                relay.authorized=committed.wait
                try:
                    await asyncio.wait_for(relay.pump(asyncio.Queue().get),2)
                finally:
                    await relay.finish_observer()
                self.assertEqual(checks,[True])
                self.assertEqual(self.ends[-1],("s1",allowed))

    async def test_withdrawal_during_local_close_survives_a_later_successful_grant_check(self):
        for renderer in (False,True):
            with self.subTest(renderer=renderer):
                self.final_ready.clear()
                release=threading.Event()
                withdrawn=asyncio.Event()
                loop=asyncio.get_running_loop()
                saved=[]; receipts=[]
                def current():
                    loop.call_soon_threadsafe(withdrawn.set)
                    if not release.wait(3):
                        raise TimeoutError("Watchdog did not finish")
                    return True
                def output(n):
                    return Event(type=agent_call_memory.OUTPUT_PROVIDER,event_id=f"out-{n}",
                                 start_ms=n,end_ms=n+1,delta="speech")
                class Socket:
                    async def __aiter__(inner):
                        await self.final_ready.wait()
                        if renderer:
                            yield output(1)
                            yield terminal(8,local_output=output(2))
                        else:
                            withdrawn.set()
                            await relay._authority
                            yield terminal(8)
                    async def send(inner,event): await self.send(event)
                async def notify(event): pass
                async def receive(): return {"type":"session.close"}
                self.grant.media={"renderer":"local"} if renderer else None
                self.grant.current=current
                self.grant.remember_captions=lambda sid,rows,**kw:saved.extend(rows)
                self.grant.settle=lambda usage,final:receipts.append((usage,final))
                relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1",worker=object())
                relay.authorized=withdrawn.wait
                task=asyncio.create_task(relay.pump(receive))
                try:
                    await asyncio.wait_for(withdrawn.wait(),2)
                    await asyncio.wait_for(asyncio.shield(relay._authority),2)
                finally:
                    release.set()
                    try:
                        await asyncio.wait_for(task,4)
                    finally:
                        await relay.finish_observer()
                self.assertEqual(receipts,[({"seconds":8},True)])
                self.assertEqual(saved,[])
                self.assertEqual(self.ends[-1],("s1",False))

    async def test_remote_end_during_caption_admission_delivers_only_the_receipt(self):
        started=asyncio.Event()
        release=threading.Event()
        loop=asyncio.get_running_loop()
        receipts=[]; notices=[]
        def current():
            loop.call_soon_threadsafe(started.set)
            if not release.wait(3):
                raise TimeoutError("Receipt waited for caption permission")
            return True
        class Socket:
            async def __aiter__(inner):
                yield Event(type="session.input_transcript.delta",event_id="pending",start_ms=0,end_ms=1,delta="Hi")
                await started.wait()
                yield terminal(8)
            async def send(inner,event): self.writes.append(event)
        async def notify(event):
            notices.append(event["type"])
            if event["type"]=="session.closed":
                release.set()
        self.grant.context="meet"
        self.grant.current=current
        self.grant.remember_captions=self.fail
        self.grant.settle=lambda usage,final:receipts.append((usage,final))
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1")
        try:
            await asyncio.wait_for(relay.outgoing(),4)
        finally:
            release.set()
        self.assertEqual(self.writes,[])
        self.assertEqual(receipts,[({"seconds":8},True)])
        self.assertEqual(notices,["session.closed"])
        self.assertTrue(relay.captions.empty())
        self.assertEqual(relay._closing_captions,[])

    async def test_busy_caption_writer_backpressures_an_open_call_without_closing_it(self):
        release=threading.Event()
        writing=asyncio.Event()
        delivered=asyncio.Event()
        loop=asyncio.get_running_loop()
        events=[Event(type="session.input_transcript.delta",event_id=f"s{i}",start_ms=i,end_ms=i+1,delta="Hi")
                for i in range(120)]
        saved=[]; visible=[]
        def remember(sid,batch,**kw):
            if not saved:
                loop.call_soon_threadsafe(writing.set)
                if not release.wait(4):
                    raise TimeoutError("Writer did not resume")
            saved.extend(row["event_id"] for row in batch)
        class Socket:
            async def __aiter__(inner):
                for index,event in enumerate(events):
                    yield event
                    if not index:
                        await writing.wait()
                await delivered.wait()
                yield terminal(8)
            async def send(inner,event):
                self.writes.append(event)
                delivered.set()
        async def notify(event):
            if "event_id" in event:
                visible.append(event["event_id"])
                if len(visible)==len(events):
                    delivered.set()
        self.grant.context="meet"
        self.grant.remember_captions=remember
        self.grant.settle=lambda usage,final:None
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1")
        relay.captions=asyncio.Queue(maxsize=4)
        call=asyncio.create_task(relay.pump(asyncio.Queue().get))
        try:
            async with asyncio.timeout(3):
                while not relay.captions.full() and not call.done():
                    await asyncio.sleep(0)
                # Let a burst reach both queues while storage is unavailable.
                await asyncio.sleep(.05)
                self.assertFalse(relay.draining)
        finally:
            release.set()
            await asyncio.wait_for(call,4)
            await relay.finish_observer()
        self.assertEqual(self.writes,[])
        self.assertEqual(saved,[event.event_id for event in events])
        self.assertEqual(visible,saved)

    async def test_provider_cancelling_its_stream_does_not_abandon_the_consumer(self):
        class Socket:
            async def __aiter__(inner):
                yield Event(type="session.usage.updated",usage=Event(seconds=3))
                raise asyncio.CancelledError
            async def send(inner,event): self.writes.append(event)
        async def notify(event): pass
        saved=[]
        self.grant.settle=lambda usage,final:saved.append((usage,final))
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1")
        try:
            with self.assertRaises(ConnectionError):
                await asyncio.wait_for(relay.pump(asyncio.Queue().get),3)
        finally:
            await relay.finish_observer()
        self.assertEqual(saved,[({"seconds":3},False)])
        self.assertEqual(self.ends,[("s1",False)])

    async def test_close_keeps_the_pending_renderer_decision_with_its_caption(self):
        for local in (False,True):
            for allowed in (True,False):
                with self.subTest(local=local,allowed=allowed):
                    started=asyncio.Event()
                    closing=asyncio.Event()
                    stopped=threading.Event()
                    loop=asyncio.get_running_loop()
                    saved=[]; receipts=[]
                    def current():
                        if stopped.is_set():
                            return True  # A later grant cannot replace the original check.
                        loop.call_soon_threadsafe(started.set)
                        if not stopped.wait(3):
                            raise TimeoutError("Caption admission blocked the media stop")
                        return allowed
                    def caption(n):
                        return Event(type=agent_call_memory.OUTPUT_PROVIDER,event_id=str(n),
                                     start_ms=n,end_ms=n+1,delta="speech")
                    class Socket:
                        async def __aiter__(inner):
                            yield caption(1)
                            await (closing if local else started).wait()
                            yield caption(2)
                            yield terminal(7,local_output=caption(3))
                        async def send(inner,event):
                            self.assertEqual(event,{"type":"session.close"})
                            closing.set()
                    async def receive():
                        await started.wait()
                        return {"type":"session.close"}
                    async def notify(event):
                        self.assertEqual(event["type"],"session.closed")
                    self.grant.media={"renderer":"local"}
                    self.grant.current=current
                    self.grant.remember_captions=lambda sid,rows,**kw:saved.extend(rows)
                    self.grant.settle=lambda usage,final:receipts.append((usage,final))
                    relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1",worker=Event(stop_output=stopped.set))
                    relay.authorized=asyncio.Event().wait
                    try:
                        await asyncio.wait_for(relay.pump(receive if local else asyncio.Queue().get),4)
                    finally:
                        stopped.set()
                        await relay.finish_observer()
                    self.assertEqual(receipts,[({"seconds":7},True)])
                    self.assertEqual(saved,[vars(caption(i)) for i in (1,2,3)] if allowed else [])
                    self.assertEqual(self.ends[-1],("s1",allowed))

    async def test_terminal_preserves_original_renderer_input_decision(self):
        kinds=(agent_call_memory.OUTPUT_PROVIDER,agent_call_memory.INPUT_COMPLETE,
               agent_call_memory.INPUT_PARTIAL)
        for local in (False,True):
            for allowed in (True,False):
                for kind in kinds:
                    for buffered in kinds:
                        with self.subTest(local=local,allowed=allowed,kind=kind,buffered=buffered):
                            started=asyncio.Event()
                            closing=asyncio.Event()
                            stopped=threading.Event()
                            release=threading.Event()
                            lock=threading.Lock()
                            first=True
                            loop=asyncio.get_running_loop()
                            saved=[]; receipts=[]
                            def current():
                                nonlocal first
                                with lock:
                                    original=first
                                    first=False
                                if not original:
                                    return True
                                loop.call_soon_threadsafe(started.set)
                                if not release.wait(3):
                                    raise TimeoutError("Original permission was not released at the terminal")
                                return allowed
                            def caption(n,event_type=agent_call_memory.OUTPUT_PROVIDER):
                                partial=event_type==agent_call_memory.INPUT_PARTIAL
                                return Event(type=event_type,event_id=str(n),
                                             start_ms=0 if partial else n,end_ms=0 if partial else n+1,
                                             delta="speech")
                            class Socket:
                                async def __aiter__(inner):
                                    yield caption(1,kind)
                                    await (closing if local else started).wait()
                                    yield caption(2,buffered)
                                    yield terminal(7,local_output=caption(3))
                                async def send(inner,event):
                                    self.assertEqual(event,{"type":"session.close"})
                                    closing.set()
                            async def receive():
                                await started.wait()
                                return {"type":"session.close"}
                            async def notify(event):
                                self.assertEqual(event["type"],"session.closed")
                            self.grant.media={"renderer":"local"}
                            self.grant.current=current
                            self.grant.remember_captions=lambda sid,rows,**kw:saved.extend(rows)
                            self.grant.settle=lambda usage,final:receipts.append((usage,final))
                            relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1",worker=Event(stop_output=stopped.set))
                            relay.authorized=asyncio.Event().wait
                            async def release_terminal():
                                while not relay._terminal_received:
                                    await asyncio.sleep(.001)
                                release.set()
                            monitor=asyncio.create_task(release_terminal())
                            try:
                                await asyncio.wait_for(relay.pump(receive if local else asyncio.Queue().get),4)
                                self.assertTrue(started.is_set() and relay._terminal_received and release.is_set())
                            finally:
                                release.set();monitor.cancel()
                                await asyncio.gather(monitor,return_exceptions=True)
                                await relay.finish_observer()
                            self.assertEqual(receipts,[({"seconds":7},True)])
                            self.assertEqual(saved,[vars(caption(1,kind)),vars(caption(2,buffered)),
                                                    vars(caption(3))] if allowed else [])
                            self.assertEqual(self.ends[-1],("s1",allowed))

    async def test_full_caption_queue_does_not_block_final_usage(self):
        def caption(n):
            return Event(type=agent_call_memory.OUTPUT_PROVIDER,event_id=f"spoken-{n}",start_ms=n,end_ms=n+1,delta="speech")
        release=threading.Event()
        writing=asyncio.Event()
        saved=[]; calls=[]
        loop=asyncio.get_running_loop()
        def remember(sid,batch,**kwargs):
            if not saved:
                loop.call_soon_threadsafe(writing.set)
                if not release.wait(3):
                    raise TimeoutError("Final settlement did not release writer")
            saved.extend(row["event_id"] for row in batch)
        def settle(usage,final):
            calls.append((usage,final))
            release.set()
        self.grant.media={"renderer":"local"}
        self.grant.current=lambda:not calls
        self.grant.remember_captions=remember
        self.grant.settle=settle
        async def notify(event): pass
        class Socket:
            async def __aiter__(inner):
                yield caption(0)
                await writing.wait()
                for index in range(1,65):
                    yield caption(index)
                yield terminal(8,local_output=caption(65))
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1",worker=object())
        try:
            await asyncio.wait_for(relay.pump(asyncio.Queue().get),4)
        finally:
            release.set()
            await relay.finish_observer()
        self.assertEqual(calls,[({"seconds":8},True)])
        self.assertEqual(saved,[f"spoken-{n}" for n in range(66)])

    async def test_close_preserves_an_admitted_caption_waiting_for_space(self):
        writing=asyncio.Event()
        waiting=asyncio.Event()
        release=threading.Event()
        loop=asyncio.get_running_loop()
        saved=[]; receipts=[]
        class Queue(asyncio.Queue):
            async def put(inner,item):
                if inner.full():
                    waiting.set()
                await super().put(item)
        def remember(sid,batch,**kwargs):
            loop.call_soon_threadsafe(writing.set)
            if not release.wait(4):
                raise TimeoutError("Missing terminal")
            saved.extend(row["event_id"] for row in batch)
        def settle(usage,final):
            receipts.append((usage,final))
            release.set()
        def caption(n,kind="session.input_transcript.delta"):
            return Event(type=kind,event_id=f"text-{n}",start_ms=n,end_ms=n+1,delta="speech")
        class Socket:
            async def __aiter__(inner):
                yield caption(0)
                await writing.wait()
                yield caption(1)
                yield caption(2)
                yield terminal(7,local_output=caption(3,agent_call_memory.OUTPUT_PROVIDER))
            async def send(inner,event): await self.send(event)
        async def receive():
            await waiting.wait()
            return {"type":"session.close"}
        async def notify(event): pass
        self.grant.media={"renderer":"local"}
        self.grant.remember_captions=remember
        self.grant.settle=settle
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,set(),"s1",worker=object())
        relay.captions=Queue(maxsize=1)
        try:
            await asyncio.wait_for(relay.pump(receive),5)
        finally:
            release.set()
            await relay.finish_observer()
        self.assertEqual(receipts,[({"seconds":7},True)])
        self.assertEqual(saved,[f"text-{n}" for n in range(4)])

    async def test_local_stop_during_a_native_continuation_keeps_response_and_session_usage(self):
        sending=asyncio.Event()
        interrupted=asyncio.Event()
        loop=asyncio.get_running_loop()
        receipts=[]
        class Socket:
            async def __aiter__(inner):
                yield Event(type="response.event",event=dict(type="response.output_item.done",
                    item=dict(type="function_call",name="studio_native",call_id="read",arguments='{"choice":"catalog"}')))
                await sending.wait()
                yield Event(type="response.event",event=dict(type="response.incomplete",
                    response=dict(id="answer",usage=dict(input_tokens=3,output_tokens=2))))
                yield terminal(8)
            async def send(inner,event):
                self.writes.append(event["type"])
                if event["type"]=="response.create":
                    sending.set()
                    await asyncio.Future()
        def settle(usage,final):
            receipts.append((usage,final))
            if not final:
                loop.call_soon_threadsafe(interrupted.set)
        async def receive():
            await interrupted.wait()
            return {"type":"session.close"}
        async def notify(event): pass
        self.grant.settle=settle
        native=Event(choose=lambda *args:dict(state="read"),current_results=lambda calls:calls,close=lambda:None)
        relay=agent_live_sdk._Relay(self.grant,Socket(),notify,{"studio_native"},"s1",worker=object(),native=native)
        try:
            await asyncio.wait_for(relay.pump(receive),4)
        finally:
            await relay.finish_observer()
        self.assertEqual(self.writes,["response.item.create","response.create","session.close"])
        self.assertEqual(receipts,[({"responses":[dict(id="answer",inputs=3,outputs=2,cached=None)]},False),
                                   ({"seconds":8},True)])
        self.assertEqual(self.ends,[("s1",True)])
