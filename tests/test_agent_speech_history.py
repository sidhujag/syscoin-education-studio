"""Private cross-channel recall through signed worker calls and synthetic transcripts."""
from importlib.util import find_spec
import json
import os
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail, agent_history, cloud_captions, cloud_voice
from studio import org_attendance, org_continuity, org_dialogue, org_knowledge, org_spoken, org_store
from tests import test_agent_memory_mail as mail, test_org_attendance as attendance
from tests.test_agent_mail_context import decision


@skipUnless(find_spec("agents"), "Voice setup needs the hosted SDK.")
class Speech(TestCase):
    def setUp(self):
        worker = self.worker = mail.OwnerMemory()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        self.p, self.f, self.model = worker.p, worker.f, worker.model
        self.service = self.p.service
        self.service.config.model = "offline"
        self.service.vault = SimpleNamespace(metadata=lambda: dict(configured=True, revision=1))
        clock = self.enterContext(patch.object(cloud_voice, "time", wraps=cloud_voice.time))
        clock.time.side_effect = lambda: self.p.now
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
        self.assertTrue(agent_arrival.voice(self.f.a, self.p.exchange, enabled=True)["enabled"])

    def say(self, *words, meeting=False, label=None):
        self.p.now += 1
        actor = self.f.member
        invitation = None
        if meeting:
            event = attendance.event(actor, self.p.now)
            with self.p.db() as db:
                db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                    VALUES(?,'email','agentmail',?,?,'test',?)""", (actor, actor, event.address, self.p.now))
                invitation = org_attendance.sync(db, {actor: event}, self.p.now)[actor]
        ticket = invitation.ticket if meeting else f"synthetic-voice-turn-{self.p.now}"
        cloud_voice.reserve(self.service, actor, ticket, room=invitation.room if meeting else "",
                            invitation=invitation)
        cloud_voice.preflight(self.service, ticket, admitted=True, address=invitation.address if meeting else None)
        cloud_voice.mark_live(self.service, ticket, "offline")
        lines = [{"id": str(i), "role": speaker, "from": i*1000, "to": i*1000+900, "text": text}
                 for i, (speaker, text) in enumerate(words)]
        self.p.now += len(lines)
        if meeting:
            from tests.meet_legacy_fixture import seed
            self.assertEqual(seed(self.service,ticket,lines,now=self.p.now),len(lines))
        else:
            receipt=cloud_voice.process(self.service,ticket,dict(lines=lines))
            self.assertEqual(receipt["saved"],len(lines))
        if label:
            captions = cloud_captions.Captions(None, "test", 0)
            captions.ingest([dict(speaker_uuid="a", speaker_name=label, timestamp_ms=0, duration_ms=900,
                                  transcription=dict(transcript=words[0][1]))], [], self.p.now)
            self.assertTrue(captions.reconcile(self.p.path, ticket))
        cloud_voice.end(self.service, ticket)

    def history(self, query="", *, agent=None, **kwargs):
        data = agent_history.selector(query, **kwargs)
        return agent_arrival.call(agent or self.f.a, "history", data, self.p.exchange)["result"]

    def test_authorized_owner_and_self_reach_one_private_turn_after_restart(self):
        self.say(("user", "The compiler uses Magnolia."), ("assistant", "I checked the compiler on Arm."))
        event = self.worker.ask("What about the compiler?")
        self.model.return_value = mail.offer("Magnolia on Arm.", lesson="Check both targets.")
        self.worker.wake()
        cards = self.worker.packet()["your_memory"]["reminders"]
        speech, = [row["sources"] for row in cards if row["kind"] == "speech"]
        self.assertEqual({s["sender"] for s in speech}, {"you", "owner"})
        for item in speech:
            self.assertEqual(item["via"], "Studio call")
            self.assertRegex(item["ref"], r"^voice:[1-9][0-9]*$")
            self.assertLess(item["at"], self.p.now)
        self.assertIn("Magnolia", str(cards))
        sent, = self.worker.c.requests("deliver")
        self.assertEqual(sent["recall"], [event])
        self.assertNotIn("I checked the compiler", str(self.p.sent))
        self.assertNotIn(self.worker.secret, str(self.p.sent))
        self.assertNotIn("Magnolia", str(self.f.a.reflections()))
        self.assertIn("Magnolia on Arm.", str(self.f.history()))
        self.assertNotIn("Magnolia on Arm.", str(self.history()))
        self.worker.wake("idle")
        self.assertEqual(self.model.call_count, 1)

    def test_signed_meet_has_participant_and_current_label_only_in_private_history(self):
        self.say(("user", "The Cypress release has been delayed."), meeting=True, label="Rowan Dale")
        org_store.init(self.p.path, self.p.now)
        line, = self.history("Cypress")["speech"]
        self.assertEqual((line["via"], line["sender"], line["display_name"]), ("Meet", "participant", "Rowan Dale"))
        self.assertRegex(line["ref"], r"^meet:[1-9][0-9]*$")
        self.assertNotIn("speech", self.history("Cypress", agent=self.p.agent))
        for filters in (dict(group="1"), dict(person="owner"), dict(before=15), dict(direction="sent")):
            self.assertNotIn("speech", self.history(**filters))
        self.worker.ask("What did Rowan say about Cypress?")
        self.model.return_value = mail.offer("The meeting participant mentioned a delay.")
        self.worker.wake()
        self.assertIn("Rowan Dale", str(self.worker.packet()))
        self.f.group_question()
        agent_arrival_mail.post(self.p.agent, self.f.member, "What about Cypress?", self.p.exchange,
                                operation="ask", needs_reply=True)
        self.model.return_value = "I will check.", (3, 2)
        for _ in range(2):
            self.worker.wake()
            self.assertNotIn("Rowan Dale", str(self.model.call_args))
            self.assertNotIn("has been delayed", str(self.model.call_args))

    def test_private_correction_during_generation_invalidates_the_spoken_source(self):
        self.say(("user", "The Cypress budget is 0.250 SYS."),
                 ("assistant", "I will use 0.250 SYS for Cypress."))
        self.worker.ask("What is the Cypress budget?")
        def correct(*args, **kwargs):
            self.worker.ask("The Cypress budget is now 0.075 SYS.")
            return mail.offer("0.250 SYS.", lesson="Invalidated.")
        self.model.side_effect = correct
        self.worker.wake("held")
        self.assertIn("0.250", str(self.worker.packet()))
        self.assertNotIn("0.250", str(self.history("Cypress")))
        self.assertFalse(self.worker.c.requests("deliver"))
        self.assertFalse(self.f.a.reflections())

    def test_distant_owner_and_self_statements_survive_a_busy_window(self):
        self.say(("user", "The Cypress budget is 0.250 SYS."),
                 ("assistant", "I checked Juniper on Arm."))
        for i in range(3):
            self.say(*[("assistant", f"Routine review {i*23+j}.") for j in range(23)])
        self.assertNotIn("Juniper", str(self.history()))
        self.assertEqual(self.history("Juniper")["speech"][0]["sender"], "you")
        self.worker.ask("What is the Cypress budget?")
        self.model.return_value = mail.offer("It was 0.250 SYS.")
        self.worker.wake()
        self.assertIn("0.250", str(self.worker.packet()))
        self.assertNotIn("Routine review", str(self.worker.packet()))
        self.assertEqual(self.model.call_count, 1)

    def test_withdrawal_invalidates_the_associated_reflection_after_restart(self):
        self.say(("user", "The compiler release uses Magnolia."))
        self.worker.ask("What is the compiler target?")
        self.model.return_value = mail.offer("Magnolia.", lesson="Check the Starlight compiler variant.")
        self.worker.wake()
        self.assertIn("Starlight", str(self.f.a.reflections()))
        with self.p.db() as db:
            note = db.execute("SELECT note FROM org_spoken").fetchone()[0]
            org_knowledge.withdraw(db, note, now=self.p.now)
        self.worker.ask("Which compiler target?")
        self.model.return_value = mail.offer("Can you confirm the target?")
        self.worker.wake()
        self.assertNotIn("Starlight", str(self.worker.packet()))
        self.assertNotIn("Magnolia", str(self.worker.packet()))
        self.assertEqual(self.model.call_count, 2)

    def test_explicit_history_lookup_still_works_when_automatic_memory_is_off(self):
        self.say(("user", "Juniper passed on the second attempt."))
        self.f.a.memory(enabled=False)
        self.worker.ask("Please check the Juniper result.")
        self.model.side_effect = [decision("history", "Juniper"), decision("answer", "It passed.")]
        self.worker.wake("ready")
        self.assertNotIn("second attempt", str(self.worker.packet()))
        self.assertFalse(any("recall" in item for item in self.worker.c.requests("poll")))
        self.worker.wake()
        self.assertIn("second attempt", str(self.worker.packet()["page"]["speech"]))
        self.assertEqual(self.model.call_count, 2)

    def test_stopping_future_calls_preserves_prior_words_but_sharing_controls_reads(self):
        self.say(("user", "The compiler is available."))
        self.assertFalse(agent_arrival.voice(self.f.a, self.p.exchange, enabled=False)["enabled"])
        self.assertIn("compiler", str(self.history()))
        self.p.share(False)
        self.assertRaises(ValueError, self.history)

    def test_voice_followup_returns_once_and_withdrawal_retires_both_sides(self):
        ticket, actor = "synthetic-voice-followup", self.f.member
        question, answer = "What is the current Juniper score?", "Juniper reached eighteen."
        cloud_voice.reserve(self.service, actor, ticket)
        cloud_voice.preflight(self.service, ticket, admitted=True)
        cloud_voice.mark_live(self.service, ticket, "offline")
        self.p.now += 1
        line = {"id": "ask", "role": "user", "from": 0, "to": 900, "text": question}
        tool = dict(name="studio_work", call_id="followup", arguments=json.dumps(dict(request=question)))
        queued = cloud_voice.process(self.service, ticket, dict(lines=[line], tools=[tool]))
        self.model.return_value = mail.offer(answer)
        self.worker.wake()
        update = cloud_voice.process(self.service, ticket, dict(through=queued["through"]))
        self.assertIn(answer, str(update["events"]))
        self.assertFalse(cloud_voice.process(self.service, ticket, dict(through=update["through"]))["events"])
        cloud_voice.end(self.service, ticket)
        self.assertEqual(self.model.call_count, 1)
        self.assertEqual([m["text"] for m in self.history()["items"]], [answer, question])
        with self.p.db() as db:
            self.assertIn(answer, str(org_dialogue.rows(db, actor, self.p.now)))
            note, message = db.execute("SELECT note,message FROM org_voice_followups").fetchone()
            self.assertEqual(message, queued["message_id"])
            org_knowledge.withdraw(db, note, now=self.p.now)
        org_store.init(self.p.path, self.p.now)
        self.assertEqual(self.history(), dict(items=[], before=0))
        with self.p.db() as db:
            self.assertFalse(org_dialogue.rows(db, actor, self.p.now, direct=True))
            self.assertFalse(org_spoken.history(db, actor, self.p.now))
            self.assertFalse(org_continuity.lookup(db, actor, self.p.now, f"@dialogue:dm:{message}",
                                                   direct=True)[0])
        # An ordinary typed message with the exact same wording stays visible.
        current = self.worker.ask(question)
        self.assertEqual([m["id"] for m in self.history()["items"]], [current])

    def test_changed_attribution_after_last_worker_check_prevents_commit(self):
        self.say(("user", "The compiler now works."), meeting=True, label="Rowan Dale")
        self.worker.ask("Who tested the compiler?")
        self.model.return_value = mail.offer("Rowan did.", lesson="Invalidated.")
        def rotate(packet):
            if packet["action"] == "deliver":
                with self.p.db() as db:
                    db.execute("UPDATE org_meet_names SET display='Eli Park'")
            return self.p.exchange(packet)
        self.worker.wake("check slot", send=rotate)
        self.assertIn("Rowan Dale", str(self.worker.packet()))
        self.assertNotIn("Rowan did.", str(self.f.history()))
        self.assertFalse(self.f.a.reflections())
        self.assertEqual(self.history()["speech"][0]["display_name"], "Eli Park")

    def test_sensitive_and_other_placement_speech_never_return(self):
        self.say(("user", "The compiler passcode is eight."), ("user", "The compiler is ready."))
        safe, = self.history("compiler")["speech"]
        self.assertEqual(safe["text"], "The compiler is ready.")
        with self.p.db() as db:
            db.execute("""UPDATE org_voice_call_grants SET applicant=(
                SELECT id FROM org_arrivals WHERE member='coordinator')""")
        self.assertNotIn("speech", self.history("compiler"))
        self.assertNotIn("speech", self.history("compiler", agent=self.p.agent))
