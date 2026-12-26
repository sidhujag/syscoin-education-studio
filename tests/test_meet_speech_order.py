"""Private Meet relay ordering preserves typed acknowledgments, not Studio speech history."""
import asyncio
from importlib.util import find_spec
from unittest import TestCase, skipUnless

from studio import cloud_captions, cloud_voice, org_agent_history, org_meet_chat
from tests import test_agent_memory_mail as mail, test_agent_voice_inbox as inbox
from tests import test_independent_voice as calls, test_meet_queue as queue


QUESTION = "Who just spoke about our work?"
HEARD = "Mara reviewed our antenna on Cypress."
LATER = "The logistics staff need apricots."


@skipUnless(find_spec("agents"), "Voice setup needs the hosted SDK.")
class SpeechOrder(TestCase):
    def setUp(self):
        h = self.h = inbox.Inbox()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.v, self.p = h.v, h.p
        self.h.open(True)
        self.ticket = self.h.ticket
        self.start = self.p.now
        self.p.now += 2
        self.assertEqual(self.write(calls.line(HEARD,0)),0)
        self.initial = self.cursor()

    def cursor(self, ticket=None):
        with self.p.db() as db:
            return db.execute("SELECT dm_cursor FROM org_calls WHERE ticket=%s",
                              (ticket or self.ticket,)).fetchone()[0]

    def anchor(self, event):
        with self.p.db() as db:
            return org_agent_history.anchors(db, self.p.now, self.v.actor, event, [event])[0]

    def write(self, *lines):
        return cloud_voice.process(self.v.service, self.ticket, dict(lines=list(lines)), meeting=True)["saved"]

    def signed_reply(self, before):
        event = self.h.ask(QUESTION)
        offset = (self.p.now - self.start)*1000 + 220
        self.v.pump()
        self.assertEqual(self.cursor(), event)
        original = self.anchor(event)
        def later():
            self.p.now += 2
            line = calls.line(LATER, offset)
            self.assertEqual(self.write(line), 0)
            self.assertEqual(self.write(line), 0)
            self.assertEqual(self.anchor(event), original)
        if before:
            later()
        def answer(*args, **kwargs):
            if not before:
                later()
            return mail.offer("I can answer the private message.")
        self.h.model.side_effect = answer
        self.h.w.wake()
        self.assertFalse(self.h.speech())
        self.assertEqual(self.v.chat()["items"][-1]["body"], "I can answer the private message.")
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
        self.h.w.wake("idle")
        self.assertEqual(self.h.model.call_count, 1)
        self.assertEqual(len(self.h.w.c.requests("deliver")), 1)
        self.assertNotIn(LATER,str(self.anchor(self.h.ask("What about that?"))))

    def test_post_ack_speech_before_worker_wake_never_joins_dm(self):
        self.signed_reply(True)

    def test_post_ack_speech_during_generation_does_not_cancel_an_owner_answer(self):
        self.signed_reply(False)

    def test_delayed_earlier_speech_and_labels_never_join_central_history(self):
        event = self.h.ask(QUESTION)
        self.v.pump()
        self.p.now += 2
        earlier = "The gear manufacturer confirmed the new schedule."
        self.assertEqual(self.write(calls.line(earlier,1600), calls.line(LATER,3220)), 0)
        captions = cloud_captions.Captions(None, "test_bot", 0, transient=True)
        captions.ingest([dict(speaker_uuid="a", speaker_name="Rowan Dale", timestamp_ms=1600,
                              duration_ms=400, transcription=dict(transcript=earlier))], [], self.p.now)
        self.assertFalse(captions.reconcile_live())
        self.v.reply("I can check the private message.")
        self.assertFalse(self.h.speech())
        anchor=self.anchor(event)
        for text in (earlier,HEARD,LATER,"Rowan Dale"):
            self.assertNotIn(text,str(anchor))
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)

    def test_partial_frames_cannot_advance_the_cursor(self):
        message = self.h.ask("A"+"🌿"*830+"Z")
        observed = []
        async def receipt(key):
            self.v.ack(key)
            await self.v.guide.flush()
            observed.append(self.cursor())
        asyncio.run(queue.GuidanceTiming.pump(self.v, receipt))
        self.assertGreater(len(observed), 1)
        self.assertEqual(observed[:-1], [self.initial]*(len(observed)-1))
        self.assertEqual(observed[-1], message)

    def test_only_claimed_receipts_on_the_same_ticket_advance_and_never_rewind(self):
        old = self.h.ask(QUESTION)
        new = self.h.ask("Please check again.")
        self.v.guide._received(new)
        self.assertEqual(self.cursor(), self.initial)
        self.assertEqual(self.v.guide._claim()[0], old)
        self.assertEqual(self.v.guide._claim()[0], new)
        with self.p.db() as db:
            org_meet_chat.received(db,"unknown-visit",new,self.p.now)
        self.assertEqual(self.cursor(), self.initial)
        self.v.guide._received(new)
        self.v.guide._received(old)
        self.v.guide._received(new)
        self.assertEqual(self.cursor(), new)

    def test_late_ack_after_departure_cannot_move_either_visit(self):
        old = self.h.ask(QUESTION)
        self.assertEqual(self.v.guide._claim()[0], old)
        original = self.v.guide
        cloud_voice.end(self.v.service,self.ticket,departed=True)
        self.p.now += 960
        current = self.v.join()
        baseline = self.cursor(current)
        message = self.h.ask("Who spoke in this session?")
        self.assertEqual(self.v.guide._claim()[0], message)
        original._received(old)
        original._received(message)
        self.assertEqual(self.cursor(), self.initial)
        self.assertEqual(self.cursor(current), baseline)
        self.v.guide._received(message)
        self.assertEqual(self.cursor(current), message)
