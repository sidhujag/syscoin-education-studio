"""Local startup writes can finish after the caller cancels the paid session."""
import asyncio
from contextlib import asynccontextmanager
import os
from threading import Event
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from studio import agent_anam, agent_camera, agent_live_sdk, client_live, client_turn
from tests.test_live_worker_shutdown import terminal


class Opening(IsolatedAsyncioTestCase):
    async def exercise(self,context,renderer,hold):
        entered=asyncio.Event()
        release=Event()
        loop=asyncio.get_running_loop()
        writes=[]; notices=[]; commands=[]
        def pause():
            loop.call_soon_threadsafe(entered.set)
            if not release.wait(3):
                raise TimeoutError("Opening write did not resume")
        def settle(usage,*,final):
            if not final and hold=="session":
                pause()
            writes.append((usage,final))
        def begin(sid):
            if hold in ("paused","refused"):
                if hold=="paused":
                    pause()
                raise ValueError("Paused locally")
            writes.append(("attached",sid))
            if hold=="observer":
                pause()  # The observer committed before the caller saw success.
        async def notify(packet):
            notices.append(packet["type"])
        class Provider:
            async def send(self,packet):
                commands.append(packet["type"])
            async def recv(self):
                return SimpleNamespace(type="session.started",session=SimpleNamespace(id="s1",model=client_live.MODEL))
            async def __aiter__(self):
                yield terminal(7)
        @asynccontextmanager
        async def connect(*args,**kw):
            yield Provider()
        @asynccontextmanager
        async def answer(*args,**kw):
            async def run(live,relay):
                await relay.pump(asyncio.Queue().get)
            yield SimpleNamespace(send=notify,run=run),"answer"

        grant=SimpleNamespace(context=context,ticket="local",api_key="offline-test",instructions="",
            media={"provider":"anam"} if renderer else None,anam_account=None,anam_account_current=lambda:True,
            current=lambda:True,dispatch=lambda:("",None),confirm=AsyncMock(return_value=True),
            settle=settle,begin_observer=begin,observer_current=lambda **kw:True,
            end_observer=lambda sid,closed:writes.append((sid,closed)))
        incoming=asyncio.Queue()
        incoming.put_nowait({"sdp":"offer","turn":{}} if context=="private" else {})
        with (patch.dict(os.environ,{},clear=True),
              patch.object(agent_live_sdk,"_profile",return_value=({"audio":{}},set())),
              patch.object(client_live,"meeting_sdk",connect),patch.object(agent_anam,"connect",connect),
              patch.object(agent_camera,"answer",answer),patch.object(client_turn,"worker_config"),
              patch.object(client_turn,"grant_current")):
            work=asyncio.create_task(agent_live_sdk.run(grant,incoming.get,notify))
            if hold and hold!="refused":
                try:
                    await asyncio.wait_for(entered.wait(),2)
                    work.cancel()
                    await asyncio.sleep(0)
                    work.cancel()
                    done,_=await asyncio.wait({work},timeout=.05)
                finally:
                    release.set()
                with self.assertRaises(asyncio.CancelledError):
                    await asyncio.wait_for(work,2)
                self.assertFalse(done,"Owner returned before the local write completed")
                self.assertEqual(commands,["session.start","session.close"])
                self.assertEqual(notices,[])
            elif hold=="refused":
                await asyncio.wait_for(work,2)
                self.assertEqual(commands,["session.start","session.close"])
                self.assertEqual(notices,["error"])
            else:
                await asyncio.wait_for(work,2)
                self.assertEqual(commands,["session.start"])
                self.assertEqual(notices,["private" if context=="private" else "session.started","session.closed"])
        expected=[({"session_id":"s1"},False)]
        if hold in ("observer",None):
            expected.append(("attached","s1"))
        expected.append(({"seconds":7},True))
        if hold in ("observer",None):
            expected.append(("s1",not hold))
        self.assertEqual(writes,expected)

    async def test_private_context_ack_preserves_response_usage_without_admitting_tools(self):
        frames=asyncio.Queue()
        writes=[]
        async def append(packet):
            usage=dict(input_tokens=9,output_tokens=6,input_tokens_details=dict(cached_tokens=2))
            item=dict(type="function_call",name="studio_status",call_id="early",arguments="{}")
            frames.put_nowait(SimpleNamespace(type="session.usage.updated",usage=SimpleNamespace(seconds=3)))
            frames.put_nowait(SimpleNamespace(type="response.event",event=dict(type="response.completed",
                response=dict(id="reply",usage=usage))))
            frames.put_nowait(SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",item=item)))
            frames.put_nowait(SimpleNamespace(type="session.thinking.appended",client_event_id=packet["event_id"]))
        live=SimpleNamespace(send=append,recv=frames.get)
        grant=SimpleNamespace(context="private",api_key="offline-test",instructions="Call context",
            confirm=AsyncMock(return_value=True),current=lambda:True,settle=lambda usage,final:writes.append((usage,final)))
        relay=agent_live_sdk._Relay(grant,live,None,{"studio_status"},"s1")
        await asyncio.wait_for(agent_live_sdk._append_context(grant,live,None,None,relay),2)
        self.assertTrue(frames.empty())
        self.assertFalse(relay.pending)
        await relay.terminal(terminal(7))
        self.assertEqual(writes,[({"seconds":3},False),
            ({"responses":[dict(id="reply",inputs=9,outputs=6,cached=2)]},False),({"seconds":7},True)])

    async def test_cancel_during_opening_joins_writes_before_final_usage(self):
        for context in ("private","meet"):
            for renderer in (False,True):
                for hold in ("session","observer","paused","refused",None):
                    with self.subTest(context=context,renderer=renderer,hold=hold):
                        await self.exercise(context,renderer,hold)
