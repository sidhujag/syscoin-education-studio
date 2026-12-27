"""Worker admission at actual execution, and provider errors during a tool."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from threading import Event
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase, SkipTest

from studio.agent_live_sdk import _Relay

try:
    from openai.types.live.error_event import ErrorEvent
except ImportError:
    raise SkipTest("Use the voice SDK test environment.")


class QueuedExecutor(ThreadPoolExecutor):
    """Occupy the sole thread after local approval and before signed work."""
    def __init__(self):
        super().__init__(max_workers=1)
        self.loop = asyncio.get_running_loop()
        self.queued = asyncio.Event()
        self.release = Event()
        self.armed = False

    def approve(self):
        if not self.armed:
            self.submit(self.release.wait, 5)
            self.armed = True
        return True

    def submit(self, *args, **kwargs):
        future = super().submit(*args, **kwargs)
        if self.armed:
            self.loop.call_soon_threadsafe(self.queued.set)
        return future


class WorkerAdmission(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.loop = asyncio.get_running_loop()
        self.frames = asyncio.Queue()
        self.started, self.received, self.continued, self.ended = (asyncio.Event() for _ in range(4))
        self.release = Event()
        self.current = True
        self.with_final = True
        self.calls, self.sent, self.notices = [], [], []
        self.usage, self.cooldowns, self.observers = [], [], []
        self.grant = NS(context="private", api_key="offline", current=lambda:True, live_tool=self.tool,
                        settle=lambda data, final:self.usage.append((data, final)), cooldown=self.cooldowns.append,
                        observer_current=lambda ended:ended,
                        end_observer=lambda sid, closed:self.observers.append((sid, closed)))
        self.relay = _Relay(self.grant, self, self.notify, {"present_steps"}, "sid", worker=object())

    async def __aiter__(self):
        while (event := await self.frames.get()) is not None:
            if event.type == "error":
                self.received.set()
            yield event

    def tool_current(self, call):
        return self.current

    def discard_tool(self, call):
        self.current = False

    def tool(self, name, call, args):
        self.calls.append(call)
        self.loop.call_soon_threadsafe(self.started.set)
        if not self.release.wait(5):
            raise TimeoutError("Camera acknowledgement not released")
        return dict(result="ok", agent_camera_id=call, agent_camera=True)

    async def send(self, packet):
        self.sent.append(packet["type"])
        if packet["type"] == "response.create":
            self.continued.set()
        if packet["type"] == "session.close":
            self.end()

    async def notify(self, packet):
        self.notices.append(packet["type"])
        if packet["type"] == "session.closed":
            self.ended.set()

    def end(self):
        self.frames.put_nowait(NS(type="session.closed", session=NS(id="sid"), reason="remote_hangup",
                                   usage=NS(seconds=7)) if self.with_final else None)

    async def begin(self, *, queued=False):
        if queued:
            executor = QueuedExecutor()
            self.loop.set_default_executor(executor)
            self.grant.current = executor.approve
            self.release = executor.release
        item = dict(type="function_call", name="present_steps", call_id="camera",
                    arguments=json.dumps({"deck":'{"camera":true}'}))
        self.frames.put_nowait(NS(type="session.usage.updated", usage=NS(seconds=3)))
        self.frames.put_nowait(NS(type="response.event", event=dict(type="response.output_item.done", item=item)))
        self.reader = asyncio.create_task(self.relay.outgoing())
        self.addAsyncCleanup(self.stop)
        await asyncio.wait_for((executor.queued if queued else self.started).wait(), 2)
        if queued:
            self.assertFalse(self.calls)

    async def stop(self):
        self.release.set()
        self.end()
        await asyncio.wait_for(asyncio.gather(self.reader, return_exceptions=True), 3)

    async def error(self, code="rate_limit_exceeded", kind="rate_limit_error"):
        self.frames.put_nowait(ErrorEvent(type="error", event_id="err",
            error=dict(type=kind, code=code, message="private diagnostic")))
        await asyncio.wait_for(self.received.wait(), 2)

    async def finish(self, *, fatal=False):
        if fatal:
            with self.assertRaises(RuntimeError) as error:
                await asyncio.wait_for(self.reader, 3)
            self.assertEqual(str(error.exception), "Live interrupted." if self.with_final else "Missing Live receipt.")
        else:
            await asyncio.wait_for(self.reader, 3)
        await self.relay.finish_observer()
        expected = [({"seconds":3}, False)]
        if self.with_final:
            expected.append(({"seconds":7}, True))
        self.assertEqual(self.usage, expected)
        self.assertEqual(self.observers, [("sid", self.with_final)])
        self.assertEqual(self.notices.count("session.closed"), int(self.with_final))

    def assert_no_output(self):
        self.assertNotIn("studio.display", self.notices)
        self.assertEqual([kind for kind in self.sent if kind != "session.close"], [])
        self.assertLessEqual(self.sent.count("session.close"), 1)

    async def test_turn_invalidated_while_camera_queued_in_executor(self):
        await self.begin(queued=True)
        self.current = False
        self.release.set()
        # A terminal must not mask the missing execution-time turn check.
        await self.loop.run_in_executor(None, lambda:None)
        self.end()
        await self.finish()
        self.assertEqual(self.calls, [])
        self.assert_no_output()

    async def test_fatal_error_before_physical_dispatch(self):
        await self.begin(queued=True)
        await self.error()
        self.release.set()
        await self.finish(fatal=True)
        self.assertEqual(self.calls, [])
        self.assertEqual(self.cooldowns, [60])
        self.assert_no_output()

    async def test_repeated_rate_limit_keeps_one_cooldown_and_one_final(self):
        self.frames.put_nowait(NS(type="session.usage.updated", usage=NS(seconds=3)))
        for ident in ("first", "second"):
            self.frames.put_nowait(ErrorEvent(type="error", event_id=ident,
                error=dict(type="rate_limit_error", code="rate_limit_exceeded", message="private diagnostic")))
        self.reader = asyncio.create_task(self.relay.outgoing())
        self.addAsyncCleanup(self.stop)
        await self.finish(fatal=True)
        self.assertEqual(self.cooldowns, [60])
        self.assert_no_output()

    async def test_local_media_stop_before_control_reader_receives_close(self):
        peer = self.relay.worker = NS(media_stopped=False)
        await self.begin(queued=True)
        peer.media_stopped = True
        self.release.set()
        await self.loop.run_in_executor(None, lambda:None)
        self.end()
        await self.finish()
        self.assertEqual(self.calls, [])
        self.assert_no_output()

    async def test_fatal_error_during_camera_does_not_invent_final(self):
        self.with_final = False
        await self.begin()
        await self.error()
        self.release.set()
        await self.finish(fatal=True)
        self.assertEqual(self.calls, ["camera"])
        self.assertEqual(self.cooldowns, [60])
        self.assert_no_output()

    async def test_other_fatal_error_keeps_real_final_without_cooldown(self):
        await self.begin()
        await self.error("server_error", "server_error")
        self.release.set()
        await self.finish(fatal=True)
        self.assertEqual(self.calls, ["camera"])
        self.assertEqual(self.cooldowns, [])
        self.assert_no_output()

    async def check_recoverable(self, code, kind):
        await self.begin()
        await self.error(code, kind)
        self.release.set()
        await asyncio.wait_for(self.continued.wait(), 2)
        self.end()
        await self.finish()
        self.assertEqual(self.calls, ["camera"])
        self.assertEqual(self.cooldowns, [])
        self.assertEqual(self.sent, ["response.item.create", "response.create"])
        self.assertEqual(self.notices.count("studio.display"), 1)

    async def test_recoverable_error_type_does_not_cancel_camera(self):
        await self.check_recoverable("invalid_value", "invalid_request_error")

    async def test_recoverable_error_code_does_not_cancel_camera(self):
        await self.check_recoverable("responses_validation_failed", "validation_error")

    async def test_terminal_settles_before_dispatched_camera_returns(self):
        await self.begin()
        self.end()
        await asyncio.wait_for(self.ended.wait(), 2)
        self.assertFalse(self.reader.done())
        self.release.set()
        await self.finish()
        self.assertEqual(self.calls, ["camera"])
        self.assert_no_output()
