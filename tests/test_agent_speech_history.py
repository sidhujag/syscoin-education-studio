"""Actual actor-local speech and current signed typed quotes, no hosted archive."""
from unittest import TestCase
from studio import agent_arrival,agent_arrival_mail,org_store
from tests import test_agent_memory_mail as mail
from tests.received_speech_fixture import received,SPEECH


class Speech(TestCase):
    def test_actor_local_speech_in_same_private_memory_and_explicit_forget(self):
        worker=mail.OwnerMemory()
        self.addCleanup(worker.doCleanups)
        worker.setUp()
        source=received(worker.c.actor)
        event=worker.ask("What was the private speech datum?")
        lesson="Keep the previous private call datum in mind."
        worker.model.return_value=mail.offer("I considered the previous call.",lesson=lesson)
        worker.wake()
        packet=worker.packet()["your_memory"]
        observations=packet.get("recent_observations",[])
        # The exact actor-local source can be relevant as a reminder or recent
        # observation, but is never copied into the signed external request.
        self.assertIn(SPEECH,str(packet))
        self.assertIn("studio_calls",str(packet))
        self.assertNotIn(SPEECH,str(worker.p.sent))
        self.assertFalse(any(card.get("kind")=="speech" for card in packet["reminders"]))
        self.assertTrue(worker.c.actor.reflections("compiler"))
        worker.c.actor.consume_observations([source],retain=False)
        worker.ask("What did I say privately?")
        worker.model.return_value=mail.offer("I have no retained passage.")
        worker.wake()
        self.assertNotIn(lesson,str(worker.packet()))
        self.assertNotIn(SPEECH,str(worker.packet()))
        with worker.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)

    def test_explicit_quoted_dm_keeps_same_authorized_dialogue_despite_call_wording(self):
        for query in ("What did I say in this call?", "What did I say during the previous call?"):
            with self.subTest(query=query):
                w=mail.OwnerMemory()
                self.addCleanup(w.doCleanups)
                w.setUp()
                text="The exact quoted source is the blue ramp."
                quoted=w.ask(text)
                w.model.return_value=mail.offer("Noted.")
                w.wake()
                later=w.ask("Unrelated later typed message.")
                w.wake()
                other=w.f.owner(member_id="coordinator",body="Other audience source.")["event_id"]
                with self.assertRaises(org_store.Conflict):
                    w.f.owner(body=query,reply_to=other)
                event=w.f.owner(body=query,reply_to=quoted)["event_id"]
                def context(event):
                    msg=next(m for m in agent_arrival_mail.poll(w.f.a,w.p.exchange)["result"]["messages"] if m["id"]==event)
                    return agent_arrival.call(w.f.a,"poll",dict(event=event,source=msg["source"],recall=[event]),w.p.exchange)["result"]["items"][0]
                source=context(event)
                expected=source["earlier"]
                self.assertEqual([r["text"] for r in expected],[text,"Noted.","Unrelated later typed message.","Noted."])
                self.assertEqual([r["id"] for r in expected if r.get("quoted")],[quoted])
                self.assertEqual(expected[2]["id"],later)
                self.assertNotIn(other,[r["id"] for r in expected])
                w.wake()
                memory=w.packet()["your_memory"]
                rows=memory.get("recent_dialogue",[])
                self.assertNotIn("your_previous_replies",memory)
                self.assertEqual([(r["id"],r["text"],r.get("quoted")) for r in rows],[(r["id"],r["text"],r.get("quoted")) for r in expected])
                self.assertEqual([r["speaker"] for r in rows],["owner","you","owner","you"])
                self.assertEqual([r["basis"] for r in rows],["participant statement","your past words only"]*2)
                unquoted=w.ask(query)
                prior=context(unquoted)["earlier"]
                self.assertIn(event,[r["id"] for r in prior])
                self.assertIn(later,[r["id"] for r in prior])
                self.assertNotIn(other,[r["id"] for r in prior])
                self.assertFalse(any(r.get("quoted") for r in prior))
