"""Only currently authorized, actually played speech can transiently reach admitted peers."""
import asyncio
from base64 import b64encode
from collections import deque
import json
import threading
import time
from types import SimpleNamespace as Event
from unittest import IsolatedAsyncioTestCase

from studio import cloud_meet as meet


def audio(start):
    fields = {} if start is None else dict(start_ms=start,end_ms=start+100)
    return Event(type="session.output_audio.delta",delta=b64encode(b"\1\2"*2400).decode(),**fields)


def words(start, text, *, source="output"):
    return Event(type=f"session.{source}_transcript.delta",event_id=f"line_{start}",
                 delta=text,start_ms=start,end_ms=start+100)


LEAVE = Event(type="response.event",event=dict(type="response.output_item.done",
              item=dict(type="function_call",name="meet_attendance",call_id="leave",arguments="{}")))
CLOSED = Event(type="session.closed",usage=Event(seconds=6),reason="remote_hangup")


class Parting(IsolatedAsyncioTestCase):
    def setUp(self):
        self.floor = meet.Floor()
        self.peer = self.join("peer")
        self.frames = []
        self.batches = []
        self.signals = []
        self.notes = asyncio.Queue()
        self.confirmed = asyncio.Event()
        self.closing = asyncio.Event()
        self.lost = asyncio.Event()

    def join(self, actor):
        self.floor.admitted[actor] = time.monotonic()
        self.floor.listeners[actor] = inbox = deque()
        return inbox

    @staticmethod
    def captions(inbox):
        return [item["said"] for item in inbox]

    async def relay(self, events, *, receipt=None, cancel=False, before_commit=None):
        test = self
        started = asyncio.Event()
        class Participant:
            async def __aiter__(self):
                await test.lost.wait()
                return
                yield

            async def send(self, raw):
                test.frames.append(json.loads(raw)["data"]["chunk"])

        class Live:
            def __aiter__(self):
                return events(started)

            async def send(self, event):
                test.signals.append(event["type"])
                if event["type"]=="session.thinking.append":
                    test.notes.put_nowait(event["content"])
                if event["type"] == "session.close":
                    test.closing.set()

        def save(batch):
            self.assertNotIn("lines",batch)
            self.batches.append(dict(batch))
            if before_commit and batch.get("seconds")==4:
                before_commit()
            result=dict(saved=0,events=[],leaving=bool(batch["tools"]))
            # The actual server returns authorization/cutoff metadata only;
            # stale or revoked receipts deliberately omit it.
            result.update({"relay_until":86400000} if receipt is None else receipt)
            return result

        async with asyncio.timeout(3):
            task = asyncio.create_task(meet.relay(Participant(),Live(),"bot","a",self.floor,
                                       save,name="Aster",confirmed=self.confirmed))
            if cancel:
                await started.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
            else:
                await task
        self.assertNotIn("a",self.floor.listeners)
        self.assertNotIn("a",self.floor.admitted)
        self.assertTrue(self.confirmed.is_set())
        self.assertEqual([b["seconds"] for b in self.batches if b.get("terminal")],[6])
        self.assertTrue(all("lines" not in b for b in self.batches))

    async def test_long_final_fee_reaches_the_peer_after_leave(self):
        text=("Before I sign off, please tell the Pali team that the fee shown in the old screenshot "
              "came from our last release test environment, so when you update the numbers in the "
              "release notes use the revised Pali network fee of 0.0025 SYS, not 0.025 SYS.")
        async def events(_):
            yield audio(100)
            yield words(100,text)
            yield LEAVE
            await self.closing.wait()
            yield CLOSED

        await self.relay(events)
        self.assertEqual(len(self.peer),1)
        note,=meet._caption_messages(self.peer[0])
        self.assertEqual(json.loads(note.split(": ",1)[1]),dict(name="Aster",said=text))

    def test_bounded_live_parts_keep_signed_amounts_at_every_boundary(self):
        label="李"*56
        amount="−1,234.56789000e-5"
        for who,field in (("name","said"),("display","heard")):
            for offset in range(len(amount)+2):
                text=('計算"\\😀'*16+'a'*offset+amount+" SYS, no +0,0025 SYS. ")*8
                parts=list(meet._caption_messages({who:label,field:text}))
                self.assertGreater(len(parts),1)
                self.assertTrue(all(len(part.encode())<512 for part in parts))
                rows=[json.loads(part.split(": ",1)[1]) for part in parts]
                self.assertEqual([r["part"] for r in rows],[f"{i+1}/{len(rows)}" for i in range(len(rows))])
                self.assertTrue(all(r[who]==label for r in rows))
                self.assertEqual("".join(r[field] for r in rows),text)
                for number in (amount+" SYS","+0,0025 SYS"):
                    self.assertEqual(sum(r[field].count(number) for r in rows),text.count(number))

    def test_unrepresentable_number_never_looks_like_a_smaller_amount(self):
        text="Before −0."+"5"*600+" after"
        notes=meet._caption_messages(dict(display="Ana",heard=text))
        self.assertEqual("".join(json.loads(n.split(": ",1)[1])["heard"] for n in notes),
                         "Before [value omitted] after")

    async def test_leave_in_same_batch_preserves_one_caption(self):
        async def events(_):
            yield audio(1000)
            yield words(1000,"Please hold the release.")
            yield LEAVE
            await self.closing.wait()
            yield audio(2200)
            yield words(2200,"After departure")
            yield LEAVE
            yield CLOSED

        await self.relay(events)
        self.assertEqual(self.captions(self.peer),["Please hold the release."])
        self.assertEqual(len(self.frames),1)
        self.assertEqual(self.signals,["session.close"])
        self.assertEqual(sum(len(b["tools"]) for b in self.batches),1)

    async def test_remote_close_uses_exact_validated_caption_cutoff(self):
        async def events(_):
            yield audio(100)
            yield words(100,"Filtered\x00text")
            yield words(500,"Private input",source="input")
            yield audio(1100)
            yield words(1100,"Keep this")
            yield audio(2400)
            yield words(2400,"After the cutoff")
            yield CLOSED

        await self.relay(events,receipt=dict(relay_until=1300))
        self.assertEqual(self.captions(self.peer),["Keep this"])

    async def test_missing_authorized_cutoff_cannot_share_played_lines(self):
        async def events(_):
            yield audio(100)
            yield words(100,"Earlier")
            yield audio(1400)
            yield words(1400,"Later")
            yield CLOSED

        await self.relay(events,receipt=dict(saved=1))
        self.assertFalse(self.peer)

    async def test_revoked_receipt_cannot_share_played_words(self):
        async def events(_):
            yield audio(100)
            yield words(100,"No longer authorized")
            yield CLOSED
        await self.relay(events,receipt=dict(leaving=True))
        self.assertFalse(self.peer)

    def test_actual_self_leave_has_cutoff_but_subsequent_stale_batch_has_none(self):
        from tests.test_private_meet import Privacy
        from studio import cloud_voice, org_spoken, org_store
        from unittest.mock import patch
        # Register the shared setup on the running test; a nested async
        # TestCase has no runner to execute its own cleanup callbacks.
        Privacy.setUp(self)
        speech=dict(id="last",role="assistant",text="Last already played words",**{"from":10,"to":20})
        with patch.object(org_spoken,"write",side_effect=AssertionError("No central transcript")):
            result=cloud_voice.process(self.service,self.ticket,
                        {"lines":[speech],"tools":[{"name":"leave_call","call_id":"self-leave","arguments":"{}"}]},
                        meeting=True)
            self.assertTrue(result["leaving"])
            self.assertEqual(result["saved"],0)
            self.assertGreaterEqual(result["relay_until"],speech["to"])
            late=cloud_voice.process(self.service,self.ticket,{"lines":[speech],"seconds":1},meeting=True)
            self.assertTrue(late["leaving"])
            self.assertNotIn("relay_until",late)
        with org_store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)

    async def test_eof_accepts_delayed_caption_for_played_audio_only(self):
        async def events(_):
            yield audio(None)
            self.lost.set()
            await self.closing.wait()
            yield words(0,"Last audible words")
            yield words(1200,"No audio")
            yield CLOSED

        await self.relay(events)
        self.assertEqual(self.captions(self.peer),["Last audible words"])

    async def test_admission_uses_playback_time_even_with_ahead_of_clock_timestamps(self):
        old = self.join("replacement")
        async def events(_):
            yield audio(1200)
            self.late = self.join("late")
            self.new = self.join("replacement")
            yield words(1200,"Before admission")
            yield audio(2600)
            yield words(2600,"After admission")
            yield CLOSED

        await self.relay(events)
        self.assertEqual(self.captions(self.peer),["Before admission","After admission"])
        self.assertEqual(self.captions(self.new),["After admission"])
        self.assertEqual(self.captions(self.late),["After admission"])
        self.assertFalse(old)

    async def test_cancellation_does_not_replay_to_a_new_listener_or_send_more_audio(self):
        async def events(started):
            yield audio(1000)
            yield words(1000,"Already played")
            started.set()
            await self.closing.wait()
            self.late = self.join("late")
            yield audio(2200)
            yield words(2200,"Never played")
            yield LEAVE
            yield CLOSED

        await self.relay(events,cancel=True)
        self.assertEqual(self.captions(self.peer),["Already played"])
        self.assertFalse(self.late)
        self.assertEqual(len(self.frames),1)
        self.assertFalse(any(b["tools"] for b in self.batches))

    async def test_new_admission_while_saving_cannot_inherit_previous_words(self):
        entered = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()
        def pause():
            loop.call_soon_threadsafe(entered.set)
            self.assertTrue(release.wait(2))
        async def events(_):
            yield audio(1200)
            yield words(1200,"Already spoken.")
            yield Event(type="session.usage.updated",usage=Event(seconds=4))
            await entered.wait()
            self.late = self.join("late")
            # A new frame with a repeated Live offset cannot retroactively
            # qualify this listener for the old caption awaiting a receipt.
            yield audio(1200)
            release.set()
            yield CLOSED

        await self.relay(events,before_commit=pause)
        self.assertEqual(self.captions(self.peer),["Already spoken."])
        self.assertFalse(self.late)

    async def test_suppressed_output_cannot_create_a_caption(self):
        self.floor.claim("peer",audio(0).delta)
        async def events(_):
            yield audio(500)
            yield words(500,"Never spoken")
            yield CLOSED

        await self.relay(events)
        self.assertFalse(self.frames)
        self.assertFalse(self.peer)

    async def test_private_feedback_and_new_speech_are_independent(self):
        self.floor.claim("peer",audio(0).delta)
        async def events(_):
            for t in (0,100,200):
                yield audio(t)
            yield words(0,"This was suppressed.")
            # The private notice and the other member's receipt both arrive
            # before the next heartbeat, even while audio is still flowing.
            status=await asyncio.wait_for(self.notes.get(),1)
            self.assertIn("not sent",status)
            self.assertNotIn("suppressed",status)
            self.floor.heard("peer","Sam","A different contribution.",time.monotonic())
            other=await asyncio.wait_for(self.notes.get(),1)
            self.assertEqual(json.loads(other.split(": ",1)[1]),
                             dict(name="Sam",said="A different contribution."))
            yield CLOSED

        await self.relay(events)
        self.assertTrue(self.notes.empty())
        self.assertFalse(self.peer)
        self.assertFalse(self.frames)
        self.assertTrue(all("lines" not in batch for batch in self.batches))

    async def test_untimed_tail_without_enough_audio_cannot_be_shared_on_close(self):
        async def events(_):
            yield audio(None)
            yield words(0,"Audible")
            yield words(1200,"Unplayed tail")
            yield CLOSED

        await self.relay(events)
        self.assertEqual(self.captions(self.peer),["Audible"])
