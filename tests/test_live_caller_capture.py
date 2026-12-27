"""Private caller input still in flight when the provider hangs up."""
import asyncio
import threading
from types import SimpleNamespace as Event
from unittest import IsolatedAsyncioTestCase

from studio.agent_live_sdk import _Relay
from tests.test_live_worker_shutdown import terminal


class CallerCapture(IsolatedAsyncioTestCase):
    async def exercise(self,*,playback,allowed):
        started=asyncio.Event()
        release=threading.Event()
        loop=asyncio.get_running_loop()
        saved=[]; receipts=[]; ends=[]
        def current():
            if playback:
                return allowed
            if release.is_set():
                return True  # Later approval cannot replace the pending decision.
            loop.call_soon_threadsafe(started.set)
            if not release.wait(3):
                raise TimeoutError("Caller check did not resume")
            return allowed
        async def audio(raw,**kwargs):
            started.set()
            await asyncio.Event().wait()
        async def notify(event):
            self.assertEqual(event["type"],"session.closed")
        def word(n):
            return Event(type="session.input_transcript.delta",event_id=str(n),start_ms=n,end_ms=n+1,
                         delta=f"Literal [warm] {n}.")
        class Socket:
            async def __aiter__(inner):
                if playback:
                    yield Event(type="session.output_audio.delta",delta="AAA=")
                    await started.wait()
                yield word(1)
                await started.wait()
                bad=word(0)
                bad.end_ms=-1
                yield bad
                yield word(2)
                loop.call_soon(release.set)
                yield terminal(7)
        grant=Event(context="private",api_key="offline",current=current,observer_current=lambda **kw:True,
                    settle=lambda usage,final:receipts.append((usage,final)),
                    remember_captions=lambda sid,rows,**kw:saved.extend(rows),
                    end_observer=lambda sid,closed:ends.append(closed))
        relay=_Relay(grant,Socket(),notify,set(),"s1",worker=Event(output_pcm=audio))
        relay.authorized=asyncio.Event().wait
        try:
            await asyncio.wait_for(relay.pump(asyncio.Queue().get),3)
        finally:
            release.set()
            await relay.finish_observer()
        self.assertEqual(receipts,[({"seconds":7},True)])
        self.assertEqual(saved,[vars(word(1)),vars(word(2))] if allowed else [])
        self.assertEqual(ends,[allowed])

    async def test_remote_end_keeps_only_authorized_preterminal_speech(self):
        for playback in (True,False):
            for allowed in (True,False):
                with self.subTest(playback=playback,allowed=allowed):
                    await self.exercise(playback=playback,allowed=allowed)
