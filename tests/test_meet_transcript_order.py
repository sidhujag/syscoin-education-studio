"""Meet relay preserves DM acknowledgments without storing either surrounding sentence."""
import asyncio
from importlib.util import find_spec
from threading import Event
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_meet as meet, cloud_voice
from tests import test_meet_duplex as duplex, test_meet_receipts as relay
from tests import test_meet_queue as queue
from tests import test_meet_speech_order as order, test_independent_voice as calls


CORRECTION = "Nora reviewed the antenna instead."


@skipUnless(find_spec("agents"), "Voice setup needs the hosted SDK.")
class TranscriptOrder(TestCase):
    def setUp(self):
        f = self.f = order.SpeechOrder()
        self.addCleanup(f.doCleanups)
        f.setUp()

    async def exchange(self, delay_ack, split):
        f = self.f
        guide = f.v.guide
        timer, ticks = duplex.timers()
        loop = asyncio.get_running_loop()
        sent, saved = asyncio.Queue(), asyncio.Event()
        release, writing = Event(), asyncio.Event()
        received = guide._received
        commits = []

        def ack(message):
            loop.call_soon_threadsafe(writing.set)
            if delay_ack and not release.wait(4):
                raise TimeoutError
            received(message)
            commits.append("ack")

        def record(batch):
            self.assertNotIn("lines",batch)
            result = cloud_voice.process(f.v.service, f.ticket, batch, meeting=True)
            commits.append(result["saved"])
            loop.call_soon_threadsafe(saved.set)
            return result

        class Stream:
            async def send(self, frame):
                if frame["type"] == "session.thinking.append":
                    sent.put_nowait(frame["event_id"])

            async def __aiter__(self):
                if split:
                    f.question = f.h.ask(order.QUESTION + " More details please." * 26)
                    guide.ready.set()
                    first = SimpleNamespace(type="session.thinking.appended", client_event_id=await sent.get())
                    yield first
                    yield first  # repeated acknowledgement cannot complete the two-part DM
                yield relay.words(CORRECTION, 3060, 3350, "input")
                checkpoint = await ticks[.2].get()
                if not split:
                    f.question = f.h.ask(order.QUESTION)
                    guide.ready.set()
                yield SimpleNamespace(type="session.thinking.appended", client_event_id=await sent.get())
                await writing.wait()
                if not delay_ack:
                    await guide.flush()
                yield relay.words(order.LATER, 3500, 3760, "input")
                checkpoint.set()
                await saved.wait()
                release.set()
                await guide.flush()

        try:
            async with asyncio.timeout(6):
                with patch.object(meet, "asyncio", timer), patch.object(guide, "_received", ack):
                    await meet.relay(relay.Peer(), Stream(), "test_bot", f.v.actor, meet.Floor(),
                                     record, guidance=guide)
        finally:
            release.set()
        self.assertEqual(commits, [0, "ack"] if delay_ack else ["ack", 0])

    def check_turn(self, *, delay_ack, split=False):
        f = self.f
        deliveries = len(f.h.w.c.requests("deliver"))
        asyncio.run(self.exchange(delay_ack, split))
        self.assertEqual(f.cursor(), f.question)
        with f.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
        f.v.reply("I received the private message.")
        self.assertFalse(f.h.speech())
        f.h.w.wake("idle")
        self.assertEqual(len(f.h.w.c.requests("deliver")), deliveries + 1)
        anchor=f.anchor(f.h.ask("What about that?"))
        for text in (CORRECTION,order.LATER,order.HEARD):
            self.assertNotIn(text,str(anchor))

    def test_preceding_sentence_not_stored_after_ack_saved_before_batch(self):
        self.check_turn(delay_ack=False)

    def test_following_sentence_not_stored_when_ack_persistence_lags(self):
        self.check_turn(delay_ack=True)

    def test_only_the_final_part_advances_the_cursor(self):
        self.check_turn(delay_ack=True, split=True)

    def test_a_replacement_visit_keeps_its_own_starting_cursor(self):
        f = self.f
        original, ticket, initial = f.v.guide, f.ticket, f.initial
        event = f.h.ask("Can you check audio?")
        asyncio.run(queue.GuidanceTiming.pump(f.v, lambda key: asyncio.sleep(0)))
        key, = f.v.sent
        f.v.reply("Audio checked.")
        cloud_voice.end(f.v.service, ticket, departed=True)
        f.p.now += 960
        f.ticket = f.h.ticket = f.v.join()
        f.initial = f.cursor()
        self.assertGreater(f.initial, event)

        async def late():
            original.observe(SimpleNamespace(type="session.thinking.appended", client_event_id=key))
            await original.flush()

        asyncio.run(late())
        self.assertEqual(f.cursor(ticket), initial)
        self.assertEqual(f.cursor(), f.initial)
        f.p.now += 2
        self.check_turn(delay_ack=False)

    def test_wire_transcript_cannot_supply_its_own_cursor(self):
        f = self.f
        event = f.h.ask(order.QUESTION)
        f.v.pump()
        line = calls.line(order.LATER, 3500)
        self.assertEqual(f.write(dict(line, after_event=0)),0)
        self.assertEqual(f.write(line),0)
        self.assertEqual(f.cursor(),event)
        self.assertNotIn(order.LATER,str(f.anchor(event)))
        with f.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
