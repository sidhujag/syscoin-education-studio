"""Independent stores, real Studio transactions and a scripted ordinary hosted peer."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_relay, org_chat, org_store
from studio.agent import Agent
from studio.agent_connector import Studio, Unavailable, WorkspaceOffline
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


NOW = 1_800_000_000
BRIEF = "Check which crate failed."
LOG = "The net crate passed. The codec crate failed."
ANSWER = "The codec crate failed."


class Relay(TestCase):
    def setUp(self):
        for key in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(key, side_effect=AssertionError("This test runs offline.")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.now = NOW
        self.path = seeded_roster.init(self,NOW)
        self.a = Agent.create(self.root / "one", "Mika")
        self.b = Agent.create(self.root / "two", "Bina")
        self.writer = Studio(self.path, "engineering", clock=lambda: self.now)
        self.reader = Studio(self.path, "auxpow", clock=lambda: self.now)
        self.writer.authorize(self.a, kinds=["relay"], peers=["auxpow"], expires=NOW + 100)
        self.reader.authorize(self.b, kinds=["relay"], peers=["engineering"], expires=NOW + 200)
        self.a.connect(self.writer)
        self.b.connect(self.reader)

    def rows(self, sql, *params):
        with org_store.database(self.path) as db:
            return [tuple(r) for r in db.execute(sql, params)]

    def copies(self, agent):
        archive = self.root / "selected.json"
        agent.export(archive, include_outgoing=True)
        return [Agent.restore(self.root / name, archive) for name in ("clone1", "clone2")]

    def test_explicit_return_and_offline_selection_use_no_hosted_worker(self):
        self.a.remember("One private notebook")
        self.b.remember("Another private notebook")
        self.a.disconnect()
        op = Agent(self.a.path).message("auxpow", BRIEF, kind="task", operation="case-1")
        self.assertEqual(self.a.sync()[0]["state"], "queued")
        self.assertFalse(self.b.sync())
        self.assertEqual(self.a.connect(self.writer)[0]["state"], "delivered")
        self.assertEqual(self.b.sync(), [dict(operation=op, state="received")])
        self.assertFalse(self.b.sync())
        self.assertEqual(self.b.inbox()[0]["text"], BRIEF)
        self.assertEqual(self.a.sync()[0]["state"], "received")
        self.b.disconnect()
        with self.assertRaises(ValueError):
            self.b.reply(op, "Premature")
        acceptance = self.b.accept(op)
        self.assertEqual(self.b.accept(op), acceptance)
        goal = self.b.goal(BRIEF, text=LOG)
        with self.assertRaises(ValueError):
            self.b.reply(op, goal=goal)
        self.assertEqual(Agent(self.b.path).run(goal=goal)["text"], ANSWER)
        reply = self.b.reply(op, goal=goal)
        self.assertEqual([x["state"] for x in self.b.sync()], ["queued", "queued"])
        self.b = Agent(self.b.path)
        self.b.connect(self.reader)
        self.a.sync()
        self.assertEqual([(e["operation"],e["parent"]) for e in self.a.inbox()], [(acceptance,op),(reply,op)])
        self.assertEqual(self.a.inbox()[-1]["text"], ANSWER)
        self.assertEqual(self.a.outbox()[0]["state"], "answered")
        self.assertEqual(self.b.inbox()[0]["state"], "answered")
        self.assertFalse(self.a.sync())
        self.assertFalse(self.rows("SELECT id FROM org_turns"))
        self.assertEqual(self.rows("SELECT body,unread FROM org_events ORDER BY id"),
                         [(BRIEF,0),("Assignment accepted.",0),(ANSWER,0)])
        self.assertEqual(self.rows("SELECT count(*) FROM org_chat_log WHERE thread=%s",
                                   org_chat.pair("engineering", "auxpow")), [(3,)])

    def test_direct_question_and_decline_keep_distinct_ids(self):
        first = self.a.message("auxpow", BRIEF, kind="question")
        second = self.a.message("auxpow", BRIEF, kind="task")
        self.a.sync()
        self.b.sync()
        self.b.decline(second, "No test fixtures yet.")
        self.b.reply(first, ANSWER)
        self.b.sync()
        self.a.sync()
        self.assertEqual([e["state"] for e in self.a.outbox()], ["answered", "declined"])
        self.assertEqual([e["parent"] for e in self.a.inbox()], [second, first])
        with self.assertRaises(ValueError):
            self.b.reply(second, ANSWER)

    def test_two_offline_clones_and_lost_commit_share_one_delivery(self):
        op = self.a.message("auxpow", BRIEF, kind="task", operation="log-check")
        first, second = self.copies(self.a)
        send = agent_relay.send
        def lose(*args):
            send(*args)
            raise TimeoutError
        with patch.object(agent_relay, "send", side_effect=lose):
            self.assertEqual(self.a.sync()[0]["state"], "unknown")
        with ThreadPoolExecutor(2) as pool:
            replies = list(pool.map(lambda clone: clone.connect(self.writer), (first, second)))
        self.assertEqual([reply[0]["state"] for reply in replies], ["delivered", "delivered"])
        self.assertEqual(Agent(self.a.path).connect(self.writer)[0]["state"], "delivered")
        self.assertEqual(self.b.sync(), [dict(operation=op, state="received")])
        self.assertFalse(self.b.sync())
        self.assertEqual(len(self.b.inbox()), 1)
        self.assertEqual(self.rows("SELECT operation,received FROM org_portable_relay"), [(op, NOW)])
        self.now += 10
        self.assertFalse(self.b.sync())
        self.assertEqual(self.rows("SELECT operation,received FROM org_portable_relay"), [(op, NOW)])
        self.assertEqual(self.rows("SELECT count(*) FROM org_events"), [(1,)])
        with self.assertRaises(ValueError):
            first.message("auxpow", "Different brief", kind="task", operation="log-check")

    def test_lost_inbox_ack_is_replayed_after_restart(self):
        op = self.a.message("auxpow", BRIEF)
        self.a.sync()
        with patch.object(agent_relay, "acknowledge", side_effect=TimeoutError):
            self.assertEqual(self.b.sync()[0]["state"], "received")
        self.assertEqual(self.rows("SELECT received FROM org_portable_relay"), [(None,)])
        self.assertEqual(self.a.outbox()[0]["state"], "delivered")
        self.now += 10
        reopened = Agent(self.b.path)
        self.assertFalse(reopened.connect(self.reader))
        self.assertEqual([m["operation"] for m in reopened.inbox()], [op])
        self.assertEqual(self.rows("SELECT received FROM org_portable_relay"), [(self.now,)])
        self.assertEqual(self.a.sync()[0]["state"], "received")

    def test_clones_race_to_answer_or_decline(self):
        op = self.a.message("auxpow", BRIEF, kind="question")
        self.a.sync()
        self.b.sync()
        first, second = self.copies(self.b)
        first.connect(self.reader)
        second.connect(self.reader)
        self.assertEqual(first.reply(op, ANSWER), second.decline(op, "I cannot answer."))
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(lambda clone: clone.sync(), (first, second)))
        self.assertEqual(sorted(x.outbox()[0]["state"] for x in (first,second)), ["delivered","held"])
        self.a.sync()
        self.assertEqual(len(self.a.inbox()), 1)
        self.assertEqual(self.rows("SELECT count(*) FROM org_events"), [(2,)])

    def test_only_explicit_selection_carries_outgoing_text_between_devices(self):
        self.a.message("auxpow", BRIEF)
        self.a.sync()
        self.b.sync()
        self.b.message("engineering", "Draft pending.")
        archive = self.root / "receipt.json"
        self.b.export(archive)
        raw = archive.read_text()
        self.assertNotIn(BRIEF, raw)
        self.assertNotIn("Draft pending.", raw)
        copy = Agent.restore(self.root / "other", archive)
        self.assertFalse(copy.inbox())
        copy.connect(self.reader)
        self.assertEqual(copy.outbox()[0]["state"], "held")
        self.assertEqual(copy.inbox()[0]["text"], BRIEF)
        first, second = self.copies(self.b)
        self.assertNotIn(BRIEF, (self.root / "selected.json").read_text())
        first.connect(self.reader)
        second.connect(self.reader)
        self.a.sync()
        self.assertEqual([e["text"] for e in self.a.inbox()], ["Draft pending."])

    def test_reserved_outbox_stays_reserved_after_restart_reselection_and_transfer(self):
        opts = dict(kind="question", operation="queued-on-board")
        prior = self.a.message("auxpow", BRIEF, **opts)
        self.assertEqual(agent_relay.queue(self.a, "auxpow", BRIEF, reserved=True, **opts), prior)
        self.assertEqual(self.a.message("auxpow", BRIEF, **opts), prior)
        restored, _ = self.copies(self.a)
        cold = Agent(self.a.path)
        for source in (cold, restored):
            source.connect(self.writer)
            source.sync(only=prior)
            self.assertEqual(source.outbox()[0]["state"], "queued")
        self.b.sync()
        self.assertFalse(self.b.inbox())
        fresh = cold.message("auxpow", "Current personal note.")
        cold.sync()
        self.b.sync()
        self.assertEqual([e["operation"] for e in self.b.inbox()], [fresh])
        agent_relay.exchange(cold, only=prior, assigned=lambda db=None: False)
        self.b.sync()
        self.assertEqual([e["operation"] for e in self.b.inbox()], [fresh])
        agent_relay.exchange(cold, only=prior, assigned=lambda db=None: True)
        restored.sync()
        self.b.sync()
        self.assertCountEqual([e["operation"] for e in self.b.inbox()], [fresh, prior])

    def test_restore_requires_a_definite_outbox_reservation(self):
        self.a.message("auxpow", BRIEF)
        with self.a.store(write=True) as db:
            record, = agent_relay.snapshot(db, True)
            for value in (None, "0", 2):
                with self.subTest(value=value), self.assertRaisesRegex(ValueError, "outgoing handoff"):
                    agent_relay.restore(db, [dict(record, reserved=value)])
            del record["reserved"]
            with self.assertRaisesRegex(ValueError, "outgoing handoff"):
                agent_relay.restore(db, [record])
        self.assertEqual(len(self.a.outbox()), 1)

    def test_selecting_an_offline_reply_survives_reopen_before_connect(self):
        question = self.a.message("auxpow", BRIEF, kind="question")
        self.a.sync()
        self.b.sync()
        cold = Agent(self.b.path)
        reply = cold.reply(question, ANSWER)
        Agent(self.b.path).connect(self.reader)
        self.a.sync()
        self.assertEqual([r["operation"] for r in self.a.inbox()], [reply])

    def test_stale_destination_and_explicit_review(self):
        op = self.a.message("auxpow", BRIEF, kind="task")
        self.reader.bump(self.b)
        self.assertEqual(self.a.sync()[0]["state"], "held")
        self.assertEqual(self.a.connect(self.writer)[0]["state"], "held")
        self.assertFalse(self.rows("SELECT * FROM org_portable_relay"))
        self.a.review_message(op)
        self.a.sync()
        self.b.connect(self.reader)
        self.assertEqual(self.b.inbox()[0]["operation"], op)
        self.writer.revoke(self.a)
        self.b.decline(op, "Out of scope.")
        self.assertEqual(self.b.sync()[0]["state"], "held")
        self.assertFalse(self.b.inbox())
        self.assertEqual(self.rows("SELECT count(*) FROM org_events"), [(1,)])

    def test_contact_scope_expiry_and_no_implicit_hosted_fallback(self):
        with self.assertRaises(Unavailable):
            self.a.message("coordinator", "Not approved.")
        with self.assertRaises(ValueError):
            self.writer.authorize(self.a, kinds=["relay"], hosted_peers=["auxpow"], expires=NOW+600)
        self.a.message("auxpow", BRIEF, kind="task")
        self.now += 100
        self.assertEqual(self.a.sync()[0]["state"], "held")
        self.assertFalse(self.rows("SELECT * FROM org_events"))

    def test_retired_member_and_stale_sender_stay_held(self):
        self.a.message("auxpow", BRIEF)
        self.writer.bump(self.a)
        self.assertEqual(self.a.sync()[0]["state"], "held")
        self.a.connect(self.writer)
        self.a.review_message(self.a.outbox()[0]["operation"])
        with org_store.database(self.path, write=True) as db:
            org_store.retire(db, NOW, org_store.member(db,"auxpow"), "New role", True, owner=True)
        self.assertEqual(self.a.sync()[0]["state"], "held")
        self.assertFalse(self.rows("SELECT * FROM org_portable_relay"))

    def test_no_ack_after_delivery_or_replay_after_unrelated_peer_expiry(self):
        third = Agent.create(self.root / "third", "Aster")
        operator = Studio(self.path, "coordinator", clock=lambda: self.now)
        operator.authorize(third, kinds=["relay"], peers=["auxpow"], expires=NOW + 20)
        self.reader.authorize(self.b, kinds=["relay"], peers=["engineering","coordinator"], expires=NOW+100)
        self.a.connect(self.writer)
        self.b.connect(self.reader)
        third.connect(operator)
        self.a.message("auxpow", BRIEF)
        third.message("auxpow", "Other task")
        self.a.sync()
        third.sync()
        self.assertEqual(len(self.b.sync()), 2)
        self.now += 30
        with patch.object(agent_relay, "acknowledge", side_effect=AssertionError("Duplicate receipt")):
            self.assertFalse(self.b.connect(self.reader))
            self.assertEqual([r["text"] for r in self.b.inbox()], [BRIEF])

    def test_disappearing_workspace_retains_local_received_question(self):
        task = self.a.message("auxpow", BRIEF, kind="task")
        self.a.sync()
        self.b.sync()
        replacement = reopen_workspace(self,self.path)
        self.assertEqual(replacement.record_namespace,self.path.record_namespace)
        self.path.pool.close()
        self.assertFalse(self.b.sync())
        self.b.accept(task)
        self.b.reply(task, ANSWER)
        self.assertTrue(self.path.pool._connections.closed)
        self.path = self.reader.workspace = self.writer.workspace = replacement
        self.b.sync()
        self.a.sync()
        self.assertEqual(self.a.outbox()[0]["state"], "answered")

    def test_fresh_worker_can_finish_received_task_after_failed_reconnect(self):
        task = self.a.message("auxpow", BRIEF, kind="task")
        self.a.sync()
        self.b.sync()
        replacement = reopen_workspace(self,self.path)
        self.assertEqual(replacement.record_namespace,self.path.record_namespace)
        self.path.pool.close()
        worker = Agent(self.b.path)
        with self.assertRaises(WorkspaceOffline):
            worker.connect(self.reader)
        self.assertEqual([r["operation"] for r in worker.inbox()], [task])
        worker.accept(task)
        goal = worker.goal(BRIEF, text=LOG)
        self.assertEqual(worker.run(goal=goal)["text"], ANSWER)
        Agent(worker.path).reply(task, goal=goal)
        self.assertEqual([r["state"] for r in worker.sync()], ["queued", "queued"])
        self.assertTrue(self.path.pool._connections.closed)
        self.path = self.reader.workspace = self.writer.workspace = replacement
        Agent(worker.path).connect(self.reader)
        self.assertFalse(worker.connect(self.reader))
        self.a.sync()
        self.assertEqual([r["text"] for r in self.a.inbox()], ["Assignment accepted.", ANSWER])

    def test_unknown_destination_does_not_retarget_messages_or_prove_revocation(self):
        task = self.a.message("auxpow", BRIEF, kind="task")
        self.a.sync()
        self.b.sync()
        with self.assertRaises(WorkspaceOffline):
            self.b.connect(Studio(self.root / "other", "auxpow"))
        with self.assertRaises(ValueError):
            Agent(self.b.path).message("engineering", "Different workspace.")
        self.b.decline(task, "No fixtures.")
        self.reader.revoke(self.b)
        with self.assertRaises(Unavailable):
            self.b.connect(self.reader)
        self.assertFalse(Agent(self.b.path).inbox())
        self.assertEqual(self.b.outbox()[0]["state"], "held")
        self.assertEqual(self.rows("SELECT body FROM org_events"), [(BRIEF,)])

    def test_old_worker_cannot_choose_a_new_identity_in_the_same_role(self):
        other = Agent.create(self.root / "new-member", "Other engineer")
        cold = Agent(self.b.path)
        self.writer.revoke(self.a)
        self.writer.authorize(other, kinds=["relay"], peers=["auxpow"], expires=NOW+100)
        other.connect(self.writer)
        current = Agent(self.b.path)
        current.connect(self.reader)
        for old in (self.b, cold):
            with self.assertRaises(Unavailable):
                old.message("engineering", "Only for the previous engineer.")
        current.message("engineering", "Welcome to the team.")
        current.sync()
        other.sync()
        self.assertEqual([r["text"] for r in other.inbox()], ["Welcome to the team."])

    def test_older_worker_cannot_address_another_workspace_by_role(self):
        # Both teams have the same role IDs, but different colleagues.
        other = seeded_roster.init(self,NOW)
        colleague = Agent.create(self.root / "other", "Other engineer")
        writer = Studio(other, "engineering", clock=lambda: NOW)
        reader = Studio(other, "auxpow", clock=lambda: NOW)
        writer.authorize(colleague, kinds=["relay"], peers=["auxpow"], expires=NOW+100)
        reader.authorize(self.b, kinds=["relay"], peers=["engineering"], expires=NOW+100)
        colleague.connect(writer)
        cold = Agent(self.b.path)
        current = Agent(self.b.path)
        current.connect(reader)
        colleague.message("auxpow", "Specific to team two.")
        colleague.sync()
        current.sync()
        for old in (self.b, cold):
            with self.assertRaises(Unavailable):
                old.message("engineering", "For team one.", kind="question")
            self.assertFalse(old.inbox())
        self.assertFalse(self.b.sync())
        self.reader.revoke(self.b)
        with self.assertRaises(Unavailable):
            self.b.connect(self.reader)
        self.assertEqual(current.inbox()[0]["text"], "Specific to team two.")
        current.message("engineering", "For team two.")
        current.sync()
        colleague.sync()
        self.assertEqual([r["text"] for r in colleague.inbox()], ["For team two."])
        self.reader.authorize(self.b, kinds=["relay"], peers=["engineering"], expires=NOW+100)
        self.b.connect(self.reader)
        self.b.message("engineering", "For team one.")
        self.b.sync()
        self.a.sync()
        self.assertEqual([r["text"] for r in self.a.inbox()], ["For team one."])
