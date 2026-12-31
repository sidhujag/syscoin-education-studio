"""A private lesson from an observed conversation never travels in its reply."""
import json
from unittest import TestCase

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_messages, agent_store
from studio import agent_observation_turn as attention, agent_recall, agent_mail_context, agent_local
from tests import test_agent_owner_unified as owner
from tests.borrowed_fixture import setup_fixture
from tests.native_work_fixture import actual_functions


class SharedLearning(TestCase):
    def setUp(self):
        self.w = setup_fixture(self, owner.OwnerUnified())
        self.offers = []
        self.sent = []
        self.drop = False
        self.action = "answer"
        self.w.model.side_effect = self.decide

    def message(self, group):
        w = self.w
        kind = "group" if group else "handoff"
        thread = "group:7" if group else "pair:colleague:worker"
        title = "Workshop" if group else "Colleague · Rae"
        w.msg.update(kind=kind, sender="colleague", subject="Group #7" if group else "Calibration",
                     observation=dict(at=1800000025, name="Colleague", title=title))
        if group:
            w.msg.update(group_id=7, revision=1, can_acknowledge=True)
        w.rows[-1] = w.event(25, kind, thread, "colleague", "Colleague", title, w.question)
        self.source = attention.qualify("studio_chat", 25, w.scope, {})

    def decide(self, route, prompt, **options):
        functions = actual_functions(options)
        self.offers.append(functions)
        result = dict(action=self.action, text="" if self.action == "read" else "I will check.")
        if "remember_reflection" in functions:
            draft, _ = self.w.private_answer(route, prompt, **options)
            result["reflection"] = json.loads(draft)["reflection"]
        return json.dumps(result), (30, 10)

    def send(self, packet):
        w = self.w
        req = wire._verify(packet["public_key"], b"request", packet)
        data = req["data"]
        self.assertNotIn(w.lesson, str(data))
        if req["action"] == "events":
            return w.send(packet)
        if req["action"] == "poll":
            self.assertFalse({"recall", "lookup", "receipt"} & data.keys())
            result = (dict(event=0) if "checksum" in data else
                      dict(enabled=True, busy=False, contacts=[], messages=[] if self.sent else [w.msg]))
        else:
            self.assertEqual(req["action"], "deliver")
            self.assertEqual(data, dict(event=w.msg["id"], source=w.msg["source"],
                                        body="" if self.action == "read" else "I will check."))
            if self.drop:
                raise OSError("outward transport unavailable")
            self.sent.append(data)
            result = (dict(state="delivered", event=w.msg["id"]+1) if data["body"]
                      else dict(state="read", event=w.msg["id"]))
        return wire._signed(w.signer, b"reply", dict(request=agent_store.digest(packet), id=1,
                            state="placed", member=w.scope[2], result=result))

    def run_mail(self):
        return mail.idle(self.w.agent, self.send, decide=True)

    def lesson(self):
        rows = self.w.agent.reflections("Marigold")
        self.assertEqual([r["insight"] for r in rows], [self.w.lesson])
        with self.w.agent.store() as db:
            scope, origins = db.execute("SELECT scope,origins FROM agent_insights WHERE id=?",
                                        (rows[0]["id"],)).fetchone()
            self.assertEqual(scope, "personal")
            self.assertEqual(json.loads(origins)["direct_observations"], {self.source: True})
            item = agent_recall.exact_record(db, "reflection:"+rows[0]["id"], self.w.agent)
            self.assertEqual(item["audience"], "agent_private")
        return rows[0]["id"]

    def test_peer_reply_can_learn_without_owner_tools(self):
        self.message(False)
        self.assertEqual(self.run_mail(), "completed")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.offers), 1)
        self.assertCountEqual(self.offers[0], ["local_recall", "remember_reflection", "write_notepad"])
        self.lesson()
        self.w.agent.consume_observations([self.source], retain=False)
        self.assertEqual(self.w.agent.reflections("Marigold"), [])

    def test_group_acknowledgement_can_learn_privately(self):
        self.message(True)
        self.action = "read"
        self.assertEqual(self.run_mail(), "completed")
        self.assertEqual(len(self.offers), 1)
        self.assertCountEqual(self.offers[0], ["local_recall", "remember_reflection", "listen", "write_notepad"])
        self.lesson()

    def test_conversation_only_keeps_the_speakers_own_message_without_authorizing_lookups(self):
        w = self.w
        w.msg["conversation_only"] = True
        self.source = attention.qualify("studio_chat", w.msg["id"], w.scope, {})
        self.assertEqual(self.run_mail(), "completed")
        self.assertEqual(len(self.offers), 1)
        self.assertCountEqual(self.offers[0], ["local_recall", "remember_reflection", "write_notepad"])
        self.lesson()

    def test_optional_quote_is_context_and_removing_it_preserves_the_current_source(self):
        self.message(True)
        w = self.w
        w.msg["body"] = "A separate earlier suggestion."
        agent_messages.poll(w.agent, self.send, observe=True)
        quote = self.source
        w.msg.update(id=26, body=w.question, source="d"*64, reply_to=25,
                     quote=dict(sender="colleague", text=w.msg["body"]))
        w.msg["observation"]["at"] += 1
        agent_messages.poll(w.agent, self.send, observe=True)

        def read(**fields):
            msg = dict(w.msg, **fields)
            prompt = agent_mail_context._question(msg)
            with w.agent.store() as db:
                frame = agent_mail_context._draft(db, w.agent, msg, prompt, agent_local.now())
            self.assertIsNotNone(frame)
            self.assertEqual(frame.event, 26)
            return prompt, json.loads(frame.source)

        prompt, sources = read()
        self.assertEqual(prompt["quote"], w.msg["quote"])
        self.assertIn(quote, sources["local_records"])
        w.agent.consume_observations([quote], retain=False)
        prompt, sources = read()
        self.assertNotIn("quote", prompt)
        self.assertNotIn(quote, str(sources))
        self.assertNotIn("earlier suggestion", str(prompt))
        self.assertEqual(read(media=[dict(name="optional.png")])[1], sources)
        self.source = attention.qualify("studio_chat", 26, w.scope, {})
        self.assertEqual(self.run_mail(), "completed")
        self.assertEqual(w.model.call_count, 1)
        self.assertNotIn("earlier suggestion", w.model.call_args.args[1])
        self.lesson()
        self.assertFalse(w.agent.open_observations([quote])["items"])

    def test_media_metadata_does_not_disqualify_an_observed_message(self):
        self.message(False)
        w = self.w
        agent_messages.poll(w.agent, self.send, observe=True)
        with w.agent.store() as db:
            prompt = agent_mail_context._question(w.msg)
            plain = agent_mail_context._draft(db, w.agent, w.msg, prompt, agent_local.now())
            media = agent_mail_context._draft(db, w.agent, dict(w.msg, media=[]), prompt, agent_local.now())
        self.assertIsNotNone(plain)
        self.assertIsNotNone(media)
        self.assertEqual(json.loads(media.source), json.loads(plain.source))

    def test_group_delivery_failure_and_recovery_do_not_repeat_learning(self):
        self.message(True)
        self.drop = True
        with self.assertRaises(OSError):
            self.run_mail()
        self.assertFalse(self.sent)
        key = self.lesson()
        self.drop = False
        self.assertEqual(self.run_mail(), "completed")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(len(self.offers), 1)
        self.assertEqual(self.lesson(), key)

    def test_discarded_peer_source_is_not_reinstated_by_another_poll(self):
        self.message(False)
        agent_messages.poll(self.w.agent, self.send, observe=True)
        self.w.agent.consume_observations([self.source], retain=False)
        self.assertEqual(self.run_mail(), "completed")
        # The generic optional private tool is not a source or permission.
        # Even when the simulated model proposes a reflection, a fresh poll
        # of the same explicitly discarded event cannot restore its lesson.
        self.assertEqual(len(self.offers), 1)
        self.assertCountEqual(self.offers[0], ["local_recall", "remember_reflection", "write_notepad"])
        self.assertEqual(self.w.model.call_count, 1)
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.w.agent.open_observations([self.source]), {"items": []})
        self.assertFalse(self.w.agent.reflections("Marigold"))
        agent_messages.catch_up(self.w.agent, self.send)
        agent_messages.poll(self.w.agent, self.send, observe=True)
        self.assertEqual(self.w.agent.open_observations([self.source]), {"items": []})
        self.assertFalse(self.w.agent.reflections("Marigold"))
