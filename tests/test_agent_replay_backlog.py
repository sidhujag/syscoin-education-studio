"""One signed backlog continuation per slot; never another decision."""
from types import SimpleNamespace
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_arrival, agent_online, org_chat, org_people
from tests import test_agent_online as fixture


class Backlog(TestCase):
    postgres = False

    def setUp(self):
        if self.postgres:
            from tests.pg_fixture import pg_pool
            pool = self.enterContext(pg_pool())
            class Pool:
                db = SimpleNamespace(close=lambda: None)
                connection = pool.connection
            self.enterContext(patch("tests.test_agent_hiring._Pool", return_value=Pool()))
        self.f = fixture.Wake()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.inbox = self.f.inbox
        self.team = self.f.t
        self.slots = self.team.slots[:2]
        self.agents = self.team.workers[:2]
        for agent in self.agents:
            agent.memory(enabled=True, profile="Keep ordinary local history.")
        self.argv = [*self.slots, "--parallel", "2"]

    def messages(self, agent, count, label):
        with self.team.f.db() as db:
            member = agent_arrival.receipt(agent)["member"]
            room = org_chat.change(db, fixture.hiring.NOW, dict(action="create_group",
                title=label, members=[member]))["group_id"]
            human = org_people.change(db, fixture.hiring.NOW, dict(action="add", group_id=room,
                revision=1,name=f"Synthetic {label}",email=f"{label}@example.invalid"),
                owner="owner@example.invalid")["id"]
            return {org_chat.post(db,fixture.hiring.NOW,dict(group_id=room,revision=2,
                body=f"{label} passive update {i}.",mentions=[human]))["event_id"]
                    for i in range(count)}

    def captured(self, agent, ids):
        with agent.store() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_observations'").fetchone():
                return set()
            return ids & {r[0] for r in db.execute("SELECT event FROM arrival_observations WHERE payload IS NOT NULL")}

    def burst(self):
        ids = self.messages(self.agents[0],80,"burst")
        other = self.messages(self.agents[1],1,"sibling")
        for slot in self.slots:
            self.inbox.wake(slot,"chat")
        self.assertEqual(self.inbox.respond(self.argv,self.inbox.take()),["idle","idle"])
        self.assertEqual(len(self.captured(self.agents[0],ids)),60)
        self.assertEqual(self.captured(self.agents[1],other),other)
        self.f.model.assert_not_called()
        self.assertTrue(self.inbox.event.is_set())
        return ids

    def test_single_hint_drains_bounded_signed_backlog_without_a_second_decision(self):
        ids = self.burst()
        self.team.f.sent.clear()
        work = self.inbox.take()
        self.assertEqual(set(work),{self.slots[0]})
        self.assertEqual(self.inbox.respond(self.argv,work),["idle"])
        self.assertEqual(self.captured(self.agents[0],ids),ids)
        self.assertFalse(self.inbox.event.is_set())
        self.assertEqual([m["action"] for m in self.team.f.sent],["events"])
        self.f.model.assert_not_called()

    def test_new_ordinary_hint_does_not_become_replay_inference(self):
        ids = self.burst()
        self.inbox.wake(self.slots[0],"chat")
        self.assertEqual(self.inbox.respond(self.argv,self.inbox.take()),["idle"])
        self.assertEqual(self.captured(self.agents[0],ids),ids)
        self.assertFalse(self.inbox.event.is_set())
        self.f.model.assert_not_called()

    def test_pause_resume_drops_old_continuation(self):
        ids = self.burst()
        self.agents[0].pause()
        self.agents[0].resume()
        self.team.f.sent.clear()
        self.assertEqual(self.inbox.respond(self.argv,self.inbox.take()),["idle"])
        self.assertEqual(len(self.captured(self.agents[0],ids)),60)
        self.assertFalse(self.inbox.event.is_set())
        self.assertFalse(self.team.f.sent)
        # A real fresh wake under the new approval can continue.
        self.inbox.wake(self.slots[0],"chat")
        self.assertEqual(self.inbox.respond(self.argv,self.inbox.take()),["idle"])
        self.assertEqual(self.captured(self.agents[0],ids),ids)
        self.f.model.assert_not_called()

    def test_removed_slot_drops_old_continuation(self):
        ids = self.burst()
        self.team.f.sent.clear()
        self.assertEqual(self.inbox.respond([self.slots[1]], self.inbox.take()),[])
        self.assertFalse(self.team.f.sent)
        self.assertEqual(len(self.captured(self.agents[0],ids)),60)
        self.assertFalse(self.inbox.event.is_set())
        self.f.model.assert_not_called()

    def test_unavailable_replay_does_not_spin(self):
        ids = self.burst()
        original=self.team.send
        def offline(message):
            if message["action"]=="events":
                raise OSError("Synthetic disconnected transport")
            return original(message)
        offline.studio_origin=original.studio_origin
        with patch.object(agent_arrival,"https",return_value=offline):
            self.assertEqual(self.inbox.respond(self.argv,self.inbox.take()),["idle"])
        self.assertEqual(len(self.captured(self.agents[0],ids)),60)
        self.assertFalse(self.inbox.event.is_set())
        # Timer's existing independent local catch-up still works.
        self.assertEqual(self.team.f.fleet.tick([self.slots[0]])[self.slots[0]],"idle")
        self.assertEqual(self.captured(self.agents[0],ids),ids)
        self.f.model.assert_not_called()


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use disposable PostgreSQL")
class PostgresBacklog(Backlog):
    postgres = True

class MailTools(TestCase):
    def test_followup_replays_new_addressed_message_without_answering_it(self):
        from tests import test_agent_inbox
        f = test_agent_inbox.Inbox()
        self.addCleanup(f.doCleanups)
        f.setUp()
        with f.p.f.db() as db:
            room=org_chat.change(db,f.p.now,dict(action="create_group",
                title="Passive timeline",members=["coordinator"]))["group_id"]
            human=org_people.change(db,f.p.now,dict(action="add",group_id=room,revision=1,
                name="Synthetic Human",email="human@example.invalid"),owner="owner@example.invalid")["id"]
            for i in range(80):
                org_chat.post(db,f.p.now,dict(group_id=room,revision=2,
                    body=f"Passive update {i}.",mentions=[human]))
        f.peer.push(dict(type="changed",area="chat"))
        f.respond("idle")
        f.requests(include_events=True)
        f.model.assert_not_called()
        self.assertTrue(f.inbox.event.is_set())
        event=f.p.ask("Which build passed?")
        # No additional chat hint has arrived. The local continuation may
        # retain this newer experience but cannot start an ordinary answer.
        f.respond("idle")
        self.assertTrue(all(m["action"]=="events" for m in f.requests(include_events=True)))
        f.model.assert_not_called()
        self.assertFalse(f.inbox.event.is_set())
        with f.p.agent.store() as db:
            self.assertTrue(db.execute("SELECT 1 FROM arrival_observations WHERE event=? AND payload IS NOT NULL",(event,)).fetchone())
        sent,=f.push()
        self.assertEqual((sent["action"],sent["data"]["event"]),("deliver",event))
        f.model.assert_called_once()
