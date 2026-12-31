"""Natural exchanges retain attributed experience; explicit supersedes invalidate exact sources."""
from unittest import TestCase

from studio import agent_history, agent_inference
from tests import test_agent_mail_context as context
from tests import test_agent_live_recall as live, test_agent_memory_mail as mail
from tests import test_voice_reminder_reply as voice


QUESTION = "How many token metadata fields shall we include for Explorer?"
ANSWER = "Include 12 fields."
LESSON = "The Explorer launch plan includes 12 fields."
CORRECTION = "Correction, Explorer token metadata covers 14 fields."
FOLLOWUP = "Which Explorer field count did we settle on?"


class Text(TestCase):
    def setUp(self):
        worker = self.worker = mail.OwnerMemory()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        self.f, self.model = worker.f, worker.model
        with worker.c.actor.store(write=True) as db:
            agent_inference.grant(db, worker.c.actor.actor, route="llama:test", private=True, calls=32)

    def turn(self, question, reply="I need details.", *, topic="", lesson="", target=None, lose=False):
        def lost(packet):
            response = self.worker.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return response

        source = self.f.owner(body=question, **({"reply_to": target} if target else {}))["event_id"]
        self.model.return_value = mail.offer(reply, topic=topic, lesson=lesson)
        self.worker.wake("check slot" if lose else "completed", lost if lose else None)
        last = self.f.history()[-1]
        self.assertEqual(last["body"], reply)
        return source, last["id"]

    def gap(self):
        for n in range(3):
            self.turn(f"Is poster {n} ready?")

    def check_corrected(self, question, *, lost=False):
        original, answer = self.turn(question, ANSWER, topic="Explorer", lesson=LESSON, lose=lost)
        correction, _ = self.turn(CORRECTION, target=answer)
        current = self.worker.packet()
        self.assertIn(CORRECTION, str(current["message"]))
        quoted, = [row for row in current["your_memory"]["recent_dialogue"] if row["id"] == answer]
        self.assertEqual(quoted["basis"], "your past words only")
        self.gap()
        # The model's old lesson is historical, not a new owner assertion.
        self.assertEqual(self.f.a.reflections("Explorer")[0]["events"], [original])
        self.turn(FOLLOWUP)
        packet = self.worker.packet()
        lesson, = [row for row in packet["your_memory"]["reminders"] if row["thought"] == LESSON]
        self.assertEqual((lesson["source_kind"], lesson["who"], lesson["audience"]),
                         ("reflection", "self", "agent_private"))
        local = self.f.a.history("Explorer fields")["personal"]["items"]
        self.assertTrue(any(CORRECTION in row["text"] and row["source"] == "studio_chat"
                            and row["audience"] == "direct" for row in local))
        history = self.f.a.history("fields", person="owner", transport=self.worker.p.exchange)["studio"]["items"]
        self.assertIn(correction, [row["id"] for row in history])
        self.assertIn(original, [row["id"] for row in history])
        self.assertIsNone(next(row for row in history if row["id"] == original).get("superseded_by"))
        self.assertEqual(len(self.f.runs()), 6)
        self.assertEqual(len(self.worker.c.requests("deliver")), 6)
        self.assertNotIn(LESSON, str(self.worker.p.sent))

    def test_quoted_reply_to_original_claim(self):
        self.check_corrected("Explorer token metadata covers 12 fields.")

    def test_lost_receipt_before_correction_to_answered_question(self):
        self.check_corrected(QUESTION, lost=True)

    def test_question_quoting_the_answer_is_not_a_correction(self):
        _, answer = self.turn(QUESTION, ANSWER, topic="Explorer", lesson=LESSON)
        self.turn("Are you sure that is correct?", target=answer)
        self.gap()
        self.turn(FOLLOWUP)
        self.assertIn(LESSON, str(self.worker.packet()))

    def test_same_answer_on_a_different_subject_survives(self):
        other = "Wallet uses 12 fields."
        wallet, _ = self.turn("How many fields does Wallet use?", ANSWER, topic="Wallet", lesson=other)
        self.gap()
        explorer, answer = self.turn(QUESTION, ANSWER, topic="Explorer", lesson=LESSON)
        self.turn(CORRECTION, target=answer)
        self.gap()
        self.turn("Which Wallet field count did we settle on?")
        memory = self.worker.packet()["your_memory"]
        card, = [row for row in memory["reminders"] if row["thought"] == other]
        self.assertEqual((card["topic"], card["source_kind"], card["who"]), ("Wallet", "reflection", "self"))
        self.assertEqual(self.worker.source_events([card]), [wallet])
        self.assertNotIn(LESSON, str(memory["reminders"]))
        # A reply is not a supersession. Recent experience can still include
        # the separate Explorer hypothesis with its own original source.
        prior, = [r for r in self.f.a.reflections("Explorer") if r["insight"] == LESSON]
        observed, = [r for r in memory["recent_observations"] if r["id"] == "reflection:" + prior["id"]]
        self.assertEqual((observed["source"], observed["audience"], observed["text"]),
                         ("reflection", "agent_private", "Explorer\n" + LESSON))
        self.assertTrue(observed["tentative"])
        self.assertIn(explorer, prior["events"])

    def after_read(self, event, action, body, *, lesson=""):
        query = "Explorer" if action == "history" else ""
        lookup = agent_history.selector(query) if action == "history" else {"action": "worklog"}
        self.model.side_effect = [mail.offer(query, action=action), mail.offer(body, topic="Explorer", lesson=lesson)]
        self.worker.wake("ready")
        self.assertEqual(self.worker.c.requests("poll")[-1]["lookup"], lookup)
        self.worker.wake()
        self.model.side_effect = None
        delivery = self.worker.c.requests("deliver")[-1]
        self.assertEqual((delivery["event"], delivery["lookup"], delivery["body"]), (event, lookup, body))
        self.assertRegex(delivery["check"], r"^[a-f0-9]{64}$")
        report = self.f.history()[-1]
        self.assertEqual(report["body"], body)
        return report["id"]

    def isolated_answer(self):
        # Opening a private page isolates the exchange. Remembering an
        # earlier lesson in this same DM does not change its audience.
        question = self.worker.ask(QUESTION)
        answer = self.after_read(question, "worklog", ANSWER, lesson=LESSON)
        with self.worker.p.db() as db:
            self.assertTrue(db.execute("SELECT 1 FROM org_private_exchanges WHERE event=%s", (answer,)).fetchone())
        saved, = [r for r in self.f.a.reflections("Explorer") if r["insight"] == LESSON]
        self.assertIn(question, saved["events"])
        self.assertIn("studio_resource", saved["provenance"])
        return answer

    def test_isolated_reply_can_be_corrected_without_reopening_the_reply(self):
        self.turn("Please check the original Explorer design.", topic="Explorer",
                  lesson="Check the Explorer design before release.")
        answer = self.isolated_answer()
        self.turn(CORRECTION, target=answer)
        self.gap()
        self.turn(FOLLOWUP)
        packet = str(self.worker.packet())
        self.assertIn(LESSON, packet)
        self.assertIn("Check the Explorer design", packet)
        self.assertTrue(any(CORRECTION in row["text"] for row in self.f.a.history("Explorer fields")["personal"]["items"]))

    def private_correction(self, lookup, text=CORRECTION):
        self.turn("Check the original Explorer design.", topic="Explorer", lesson="Check design first.")
        answer = self.isolated_answer()
        change = self.f.owner(body=text, reply_to=answer)["event_id"]
        self.after_read(change, lookup, "Understood.")
        self.gap()
        self.turn(FOLLOWUP)
        history = self.f.a.history("", person="owner", transport=self.worker.p.exchange)["studio"]["items"]
        self.assertTrue({answer, change}.isdisjoint(row["id"] for row in history))
        self.assertIn("Check design first.", str(self.worker.packet()))
        self.assertTrue(any(text in row["text"] and row["source"] == "studio_chat" and row["audience"] == "direct"
                            for row in self.f.a.history(text)["personal"]["items"]))
        return str(self.worker.packet())

    def test_correction_to_isolated_answer_followed_by_history_read(self):
        self.assertIn(LESSON, self.private_correction("history"))

    def test_correction_to_isolated_answer_followed_by_worklog_read(self):
        self.assertIn(LESSON, self.private_correction("worklog"))

    def test_private_followup_question_does_not_retire_a_lesson(self):
        self.assertIn(LESSON, self.private_correction("worklog", "Which build was this?"))

    def repeat(self, *, save=False, hidden=False):
        self.turn("Check the original Explorer design.", topic="Explorer", lesson="Check design first.")
        _, answer = self.turn(QUESTION, ANSWER, topic="Explorer", lesson=LESSON)
        change, _ = self.turn(CORRECTION, target=answer, topic="Explorer", lesson="Explorer has 14 fields.")
        self.gap()
        latest = "Correction, use 16 fields for Explorer instead."
        if hidden:
            key = self.f.owner(body=latest, reply_to=answer)["event_id"]
            self.model.side_effect = [mail.offer("", action="worklog"), context.decision("answer", "Understood.")]
            self.worker.wake("ready")
            self.worker.wake()
            self.model.side_effect = None
        else:
            key, _ = self.turn(latest, target=answer, topic="Explorer", lesson=latest if save else "")
        self.gap()
        self.turn(FOLLOWUP)
        packet = str(self.worker.packet())
        self.assertIn("14 fields", packet)
        self.assertIn(LESSON, packet)
        # A recent signed statement is part of the actor's private experience
        # even when no durable reflection was chosen. Do not mistake it for
        # a saved lesson or republish a private lookup into shared history.
        memory = self.worker.packet()["your_memory"]
        self.assertEqual(any(row.get("thought") == latest and row.get("source_kind") == "reflection"
                             for row in memory["reminders"]), save)
        self.assertEqual(any(row["insight"] == latest for row in self.f.a.reflections("Explorer")), save)
        if not save:
            observed, = [row for row in memory["recent_observations"] if row["text"] == latest]
            self.assertEqual((observed["source"], observed["audience"], observed["sender"]),
                             ("studio_chat", "direct", "owner"))
            self.assertTrue(observed["id"].startswith(f"studio_chat:{key}:"))
        self.assertNotIn(latest, str(self.worker.p.sent))
        self.assertIn("Check design first.", packet)
        history = self.f.a.history("fields", person="owner", transport=self.worker.p.exchange)["studio"]["items"]
        self.assertIn(change, [r["id"] for r in history])
        self.assertIsNone(next(row for row in history if row["id"] == change).get("superseded_by"))
        local = self.f.a.history("Explorer fields")["personal"]["items"]
        for correction in (CORRECTION, latest):
            self.assertTrue(any(correction in row["text"] and row["source"] == "studio_chat"
                                for row in local))
        self.assertEqual(key in [r["id"] for r in history], not hidden)

    def test_repeated_correction_of_original_isolated_answer(self):
        self.repeat(save=True)

    def test_newest_correction_need_not_save_a_lesson(self):
        self.repeat()

    def test_newest_correction_is_a_private_lookup(self):
        self.repeat(hidden=True)

    def overlap(self, *, before_delivery):
        original, _ = self.turn(QUESTION, ANSWER, topic="Explorer", lesson=LESSON)
        self.gap()
        self.worker.ask(FOLLOWUP)

        def change():
            self.f.owner(body=CORRECTION, reply_to=original, supersedes=original)

        def dispatch(packet):
            if before_delivery and packet["action"] == "deliver":
                change()
            return self.worker.p.exchange(packet)

        def model(*args, **kwargs):
            if not before_delivery:
                change()
            return mail.offer("The old estimate stands.", topic="Explorer", lesson="Never committed.")

        self.model.side_effect = model
        self.worker.wake("check slot" if before_delivery else "held", dispatch)
        self.assertNotIn("The old estimate stands.", str(self.f.history()))
        self.assertNotIn("Never committed.", str(self.f.a.reflections()))
        self.assertEqual(len(self.f.runs()), 5)

    def test_late_edit_reopens_the_corrected_experience_once(self):
        self.overlap(before_delivery=True)
        self.model.side_effect = None
        self.model.return_value = mail.offer("Fourteen.", topic="Explorer", lesson="Use fourteen fields.")
        self.worker.wake("held")
        self.worker.wake()
        self.assertIn(CORRECTION, str(self.worker.packet()))
        self.worker.wake("held")
        self.assertEqual([i["body"] for i in self.f.history()].count("Fourteen."), 1)
        self.assertIn("Use fourteen fields.", str(self.f.a.reflections()))
        self.assertNotIn("Never committed.", str(self.f.a.reflections()))
        self.assertEqual(len(self.f.runs()), 6)

    def test_correction_during_generation(self):
        self.overlap(before_delivery=False)

    def test_correction_between_last_check_and_signed_delivery(self):
        self.overlap(before_delivery=True)


class Voice(TestCase):
    def test_corrected_answer_disqualifies_its_legacy_private_lesson_on_call_open(self):
        fixture = live.Recall()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        question = fixture.teach()
        with fixture.f.db() as db:
            answer = db.execute("SELECT report FROM org_chat_answers WHERE message=%s", (question,)).fetchone()[0]
        fixture.ask("Use Cherry for the compiler instead.", reply_to=answer)
        fixture.ask("Please discuss compiler testing.")
        instructions = fixture.start()
        self.assertEqual(fixture.requests(), [])
        self.assertNotIn(live.LESSON, instructions)
        self.assertIn(fixture.call.secret, instructions)

    def test_prior_answer_correction_between_delivery_and_spoken_receipt(self):
        fixture = voice.Reminder()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        with fixture.f.db() as db:
            answer = db.execute("SELECT report FROM org_chat_answers WHERE message=%s",
                                (fixture.source,)).fetchone()[0]
        fixture.start()
        fixture.work()
        text = "Use Cherry for the compiler instead."
        event = fixture.r.ask(text, reply_to=answer)
        events = fixture.poll()
        correction, = [e for e in events if e["text"] == text]
        self.assertEqual((correction["id"], correction["sender"], correction["thread"], correction["reply_to"]),
                         (event, "owner", "dm:coordinator", answer))
        fixture.assert_private_answer_context(events)
