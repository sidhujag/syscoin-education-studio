"""Real signed --mail-tools wakes over the simulated Studio stream."""
from contextlib import nullcontext
from itertools import count
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_cloud, agent_inference, agent_memory_mail, agent_models, agent_online, agent_worker
from tests import test_agent_memory_mail as memory, test_agent_push as push
from tests.test_agent_hiring import PARENT
from tests.native_work_fixture import NativeMemoryFixture


class Inbox(TestCase):
    argv = [PARENT, "--mail-tools"]
    core = "Choose the Cedar stencil."
    lesson = "Compare the Olivine compiler."

    def setUp(self):
        p = self.p = push.Push()
        self.addCleanup(p.doCleanups)
        p.setUp()
        # Keep the worker and Studio on the fixture's placement clock.
        self.enterContext(patch("time.time", side_effect=lambda: p.now))
        self.addCleanup(p.run_links.http.assert_not_called)
        original=agent_arrival.https
        def transport(origin):
            stream=original(origin)
            def send(message):
                if message.get("action")=="presence":
                    return p.f.send(message)
                return stream(message)
            send.studio_origin=stream.studio_origin
            return send
        self.enterContext(patch.object(agent_arrival,"https",transport))
        p.agent.memory(enabled=True, profile="Use plain language.", core=[p.agent.remember(self.core)])
        with p.agent.store(write=True) as db:
            agent_inference.grant(db, p.agent.actor, route="llama:demo", private=True, calls=4)
        p.agent.prefer("llama:demo")
        self.enterContext(patch.object(agent_cloud, "deployment", side_effect=lambda: nullcontext(p.f.fleet)))
        self.model = self.enterContext(patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
            return_value=memory.offer("Build seven.", lesson=self.lesson)))
        self.sequence = count(1)
        self.inbox = agent_online.Inbox()
        self.inbox.links, p.manager.wake = p.manager, self.inbox.wake
        args, names, _, host = agent_worker.configuration(self.argv)
        self.inbox.sync(p.f.fleet, args, names, host)
        self.respond("idle")
        self.peer, = p.run_links.peers
        self.assertEqual(self.peer.proof["capabilities"], ["context", "inbox"])
        self.assertEqual([m["action"] for m in self.requests(include_events=True)], ["events", "poll"])
        self.model.assert_not_called()

    def requests(self, *, include_events=False):
        queue = self.peer.requests
        messages = [queue.get_nowait()["message"] for _ in range(queue.qsize())]
        for private in (self.core, self.lesson, "Use plain language."):
            self.assertNotIn(private, str(messages))
        return messages if include_events else [m for m in messages if m["action"]!="events"]

    def respond(self, expected):
        self.assertTrue(self.inbox.event.wait(3))
        self.assertEqual(self.inbox.respond(self.argv, self.inbox.take()), [expected])

    def push(self, expected="completed"):
        self.peer.push(self.p.frame(self.peer, next(self.sequence)))
        self.respond(expected)
        return self.requests()

    def test_warm_owner_message_uses_pushed_context_and_only_sends_the_signed_answer(self):
        event = self.p.ask("Which Magnolia build passed?")
        sent, = self.push()
        self.model.assert_called_once()
        call = self.model.call_args
        prompt = json.loads(call.args[1])
        self.assertEqual(prompt["message"], "Which Magnolia build passed?")
        self.assertIn("Use plain language.", prompt["your_memory"]["profile"])
        note, = prompt["your_memory"]["reminders"]
        self.assertEqual((note["kind"], note["thought"]), ("core", self.core))
        schema = call.kwargs["schema"]
        self.assertIn("reflection", schema["required"])
        self.assertIn("history", schema["properties"]["action"]["enum"])
        self.assertEqual(sent["action"], "deliver")
        self.assertEqual(sent["data"]["recall"], [event])
        self.assertEqual(sent["data"]["body"], "Build seven.")
        self.assertEqual(self.p.agent.reflections()[0]["insight"], self.lesson)
        self.assertFalse(self.inbox.event.is_set())

    def passive_group(self):
        from studio import org_chat, org_people
        with self.p.f.db() as db:
            room=org_chat.change(db,self.p.now,dict(action="create_group",title="Passive timeline",members=["coordinator"]))["group_id"]
            human=org_people.change(db,self.p.now,dict(action="add",group_id=room,revision=1,
                name="Synthetic Human",email="human@example.invalid"),owner="owner@example.invalid")["id"]
            return org_chat.post(db,self.p.now,dict(group_id=room,revision=2,body="An unrelated passive update.",mentions=[human]))["event_id"]

    def test_coalesced_passive_events_follow_exact_fast_reply_without_new_inference(self):
        from studio import agent_messages
        passive=self.passive_group()
        event=self.p.ask("Which Magnolia build passed?")
        sent,=self.push()
        self.assertEqual(sent["action"],"deliver")
        self.assertEqual(sent["data"]["event"],event)
        self.model.assert_called_once()
        with self.p.agent.store() as db:
            rows=db.execute("SELECT event FROM arrival_observations WHERE payload IS NOT NULL").fetchall()
        self.assertIn(passive,[r[0] for r in rows])
        self.assertFalse(self.inbox.event.is_set())

    def test_coalesced_passive_events_survive_interrupted_exact_reply(self):
        passive=self.passive_group()
        self.interrupted()
        with self.p.agent.store() as db:
            rows=db.execute("SELECT event FROM arrival_observations WHERE payload IS NOT NULL").fetchall()
        self.assertIn(passive,[r[0] for r in rows])
        self.model.assert_called_once()

    def test_older_lesson_reopens_both_messages_before_delivery(self):
        first = self.p.ask("Which Magnolia build passed?")
        self.push()
        second = self.p.ask("Discuss the compiler.")
        messages = self.push()
        reads = [m["data"]["recall"] for m in messages if m["action"] == "poll" and "recall" in m["data"]]
        self.assertEqual(reads, [[second, first], [second, first]])
        self.assertEqual(messages[-1]["action"], "deliver")
        self.assertEqual(messages[-1]["data"]["recall"], [second, first])
        reminders = json.loads(self.model.call_args.args[1])["your_memory"]["reminders"]
        card, = (r for r in reminders if r["thought"] == self.lesson)
        self.assertEqual(card["sources"][0]["id"], first)
        self.assertIn("Magnolia", card["sources"][0]["text"])
        self.assertEqual(self.model.call_count, 2)

    def interrupted(self):
        event = self.p.ask()
        # Inference completed, but the outgoing answer has not been staged.
        with patch.object(agent_memory_mail, "sending", side_effect=OSError("Interrupted")):
            self.assertEqual(self.push("check slot"), [])
        self.assertFalse(self.p.agent.reflections())
        return event

    def test_withdrawn_core_blocks_an_interrupted_answer_even_with_a_fresh_push(self):
        self.interrupted()
        self.p.agent.memory(core=[])
        for _ in range(2):
            self.assertEqual({m["action"] for m in self.push("held")}, {"poll"})
        self.model.assert_called_once()
        self.assertFalse(self.p.agent.reflections())

    def test_unchanged_interrupted_answer_rechecks_and_sends_once_without_new_inference(self):
        event = self.interrupted()
        messages = self.push()
        self.assertTrue(any(m["data"].get("recall") == [event] for m in messages if m["action"] == "poll"))
        sent, = (m for m in messages if m["action"] == "deliver")
        self.assertEqual(sent["data"]["event"], event)
        self.respond("idle")
        self.assertEqual({m["action"] for m in self.requests()}, {"poll"})
        self.model.assert_called_once()
        self.assertEqual(self.p.agent.reflections()[0]["insight"], self.lesson)
