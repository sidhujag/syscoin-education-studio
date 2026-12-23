"""Independent stores, real Studio transactions and a scripted ordinary hosted peer."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_relay, org_chat, org_store
from studio.agent import Agent
from studio.agent_connector import Studio, Unavailable, WorkspaceOffline
from tests import test_org_runtime as hosted


NOW = 1_800_000_000
BRIEF = "Check which crate failed."
LOG = "The net crate passed. The codec crate failed."
ANSWER = "The codec crate failed."


class Relay(TestCase):
    def setUp(self):
        for key in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(key, side_effect=AssertionError("This test runs offline.")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.path = self.root / "workspace"
        self.now = NOW
        org_store.init(self.path, NOW)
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
        self.assertEqual(self.rows("SELECT count(*) FROM org_chat_log WHERE thread=?",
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

    def test_an_unclassified_legacy_outbox_needs_a_deliberate_send(self):
        prior = self.a.message("auxpow", BRIEF, kind="question")
        with self.a.store(write=True) as db:
            db.execute("ALTER TABLE relay_out DROP COLUMN reserved")
        restored, _ = self.copies(self.a)
        for source in (self.a, restored):
            source.connect(self.writer)
            self.assertEqual(source.outbox()[0]["state"], "held")
        self.b.sync()
        self.assertFalse(self.b.inbox())
        fresh = self.a.message("auxpow", "Current personal note.")
        self.a.sync()
        self.b.sync()
        self.assertEqual([e["operation"] for e in self.b.inbox()], [fresh])
        self.a.sync(only=prior)
        self.assertEqual(self.a.outbox()[0]["state"], "held")
        self.a.review_message(prior)
        self.a.sync(only=prior)
        restored.sync()
        self.b.sync()
        self.assertCountEqual([e["operation"] for e in self.b.inbox()], [fresh, prior])

    def test_selecting_an_offline_reply_upgrades_the_queue_before_connect(self):
        question = self.a.message("auxpow", BRIEF, kind="question")
        self.a.sync()
        self.b.sync()
        with self.b.store(write=True) as db:
            db.execute("ALTER TABLE relay_out DROP COLUMN reserved")
        cold = Agent(self.b.path)
        reply = cold.reply(question, ANSWER)
        cold.connect(self.reader)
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
        offline = self.root / "offline"
        self.path.rename(offline)
        self.assertFalse(self.b.sync())
        self.b.accept(task)
        self.b.reply(task, ANSWER)
        self.assertFalse(self.path.exists())
        offline.rename(self.path)
        self.b.sync()
        self.a.sync()
        self.assertEqual(self.a.outbox()[0]["state"], "answered")

    def test_fresh_worker_can_finish_received_task_after_failed_reconnect(self):
        task = self.a.message("auxpow", BRIEF, kind="task")
        self.a.sync()
        self.b.sync()
        offline = self.root / "offline"
        self.path.rename(offline)
        worker = Agent(self.b.path)
        with self.assertRaises(WorkspaceOffline):
            worker.connect(self.reader)
        self.assertEqual([r["operation"] for r in worker.inbox()], [task])
        worker.accept(task)
        goal = worker.goal(BRIEF, text=LOG)
        self.assertEqual(worker.run(goal=goal)["text"], ANSWER)
        Agent(worker.path).reply(task, goal=goal)
        self.assertEqual([r["state"] for r in worker.sync()], ["queued", "queued"])
        self.assertFalse(self.path.exists())
        offline.rename(self.path)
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
        other = self.root / "different"
        org_store.init(other, NOW)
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


class Hosted(TestCase):
    """Use the real hosted scheduler, turn builder, handoff routes and pair history."""

    def setUp(self):
        self.team = hosted.OrganizationRuntime()
        self.addCleanup(self.team.doCleanups)
        self.team.setUp()
        self.team.update("UPDATE org_minds SET next_at=?,review_at=0", NOW+600)
        self.a = Agent.create(self.team.path.parent / "independent", "Mika")
        self.link = Studio(self.team.path, "engineering", clock=lambda: self.team.now)
        self.link.authorize(self.a, kinds=["relay"], hosted_peers=["coordinator"], expires=NOW+300)
        self.a.connect(self.link)

    def test_hosted_check_and_private_return_never_wake_the_portable_recipient(self):
        op = self.a.message("coordinator", BRIEF, kind="question")
        self.assertEqual(self.a.sync()[0]["state"], "delivered")
        self.assertFalse(self.team.sent)
        self.team.restart()
        self.assertTrue(self.team.tick(messages=[hosted.mail("engineering", ANSWER)]))
        self.assertEqual(self.team.sent[0]["messages"][0]["body"], BRIEF)
        self.assertEqual(self.team.one("SELECT next_at FROM org_minds WHERE id='engineering'")[0], NOW+600)
        self.a.sync()
        self.assertEqual(self.a.outbox()[0]["state"], "answered")
        self.assertEqual([(r["text"],r["parent"]) for r in self.a.inbox()], [(ANSWER,op)])
        self.assertFalse(self.a.sync())
        self.assertEqual(self.team.one("SELECT count(*) FROM org_turns WHERE charged")[0], 1)
        self.assertFalse(self.team.tick(after=10))

    def test_ordinary_assignment_returns_once_to_the_original_owner_dm_after_restart(self):
        owner = self.team.ask("coordinator", "Ask Mika for a build check. Private owner context.")
        self.assertTrue(self.team.tick(messages=[hosted.mail("engineering", BRIEF)]))
        self.a.sync()
        task, = self.a.inbox()
        self.assertEqual(task["kind"], "task")
        self.assertNotIn("Private owner context", str(task))
        self.assertFalse(self.team.tick(after=10))
        self.a.disconnect()
        self.a.accept(task["operation"])
        self.a.connect(self.link)
        self.assertFalse(self.team.tick(after=10))
        self.a.reply(task["operation"], ANSWER)
        self.a.sync()
        self.team.restart()
        reopened = Agent(self.a.path)
        reopened.connect(self.link)
        self.assertTrue(self.team.tick(after=10, report=ANSWER))
        self.assertEqual(self.team.sent[-1]["owner_followups"][0]["result"], ANSWER)
        event, answer, report = self.team.one("SELECT event,answer,report FROM org_chat_routes WHERE question=?", owner)
        self.assertEqual(event, task["event"])
        self.assertEqual(self.team.one("SELECT body FROM org_events WHERE id=?", answer)[0], ANSWER)
        self.assertEqual(self.team.one("SELECT message FROM org_chat_answers WHERE report=?", report)[0], owner)
        self.assertEqual([turn["you"]["id"] for turn in self.team.sent], ["coordinator","coordinator"])
        self.assertFalse(self.team.tick(after=10))

    def test_new_owner_check_while_the_previous_result_is_arriving(self):
        first = self.team.ask("coordinator", "Check the failure with Mika.")
        self.assertTrue(self.team.tick(messages=[hosted.mail("engineering", BRIEF)]))
        self.a.sync()
        old, = self.a.inbox()
        self.a.accept(old["operation"])
        self.a.reply(old["operation"], ANSWER)
        self.a.sync()
        second = self.team.ask("coordinator", "Ask Mika which crate passed.")
        self.team.restart()
        self.assertTrue(self.team.tick(after=5, messages=[hosted.mail("engineering", "Which crate passed?")]))
        self.a.sync()
        _, new = self.a.inbox()
        self.assertEqual((new["kind"], new["parent"]), ("task", ""))
        self.assertEqual(self.team.one("SELECT next_at FROM org_minds WHERE id='engineering'")[0], NOW+600)
        self.a.accept(new["operation"])
        self.a.reply(new["operation"], "The net crate passed.")
        self.a.sync()
        self.team.restart()
        rows = self.team.rows("SELECT question,event FROM org_chat_routes ORDER BY question")
        self.assertEqual(list(map(tuple, rows)), [(first, old["event"]), (second, new["event"])])

    def test_status_does_not_absorb_two_checks_or_their_reverse_order_answers(self):
        self.a.message("coordinator", "I have the build logs.")
        self.a.sync()
        first = self.team.ask("coordinator", "Verify the failure with Mika.")
        second = self.team.ask("coordinator", "Verify the success with Mika.")
        self.assertTrue(self.team.tick(messages=[
            dict(hosted.mail("engineering", BRIEF), for_owner=first),
            dict(hosted.mail("engineering", "Which crate passed?"), for_owner=second)]))
        self.a.sync()
        failed, passed = self.a.inbox()
        self.assertEqual([failed["kind"], passed["kind"]], ["task", "task"])
        self.assertEqual(self.a.outbox()[0]["state"], "delivered")
        for task, result in [(passed, "The net crate passed."), (failed, ANSWER)]:
            self.a.accept(task["operation"])
            self.a.reply(task["operation"], result)
        self.a.sync()
        self.assertFalse(Agent(self.a.path).connect(self.link))
        self.team.restart()
        rows = self.team.rows("""SELECT r.question,e.body FROM org_chat_routes r
            JOIN org_events e ON e.id=r.answer ORDER BY r.question""")
        self.assertEqual(list(map(tuple, rows)), [(first, ANSWER), (second, "The net crate passed.")])

    def test_only_one_final_feedback_message_for_an_ordinary_status(self):
        status = self.a.message("coordinator", "I have the build logs.")
        self.a.sync()
        self.assertTrue(self.team.tick(messages=[hosted.mail("engineering", "Thanks."),
                                                 hosted.mail("engineering", "Thanks again.")]))
        self.a.sync()
        self.assertEqual([(r["parent"], r["text"]) for r in self.a.inbox()], [(status, "Thanks.")])
        self.assertFalse(self.a.sync())

    def test_explicit_answers_in_one_turn_keep_their_request_ids(self):
        first = self.a.message("coordinator", "Approve seven?", kind="question")
        second = self.a.message("coordinator", "Approve eight?", kind="question")
        self.a.sync()
        ids = [r["event"] for r in self.team.rows("SELECT event FROM org_portable_relay ORDER BY event")]
        self.team.ask("coordinator", "What is your role?")
        self.assertTrue(self.team.tick(messages=[
            dict(hosted.mail("engineering", "No."), answering=[event]) for event in reversed(ids)]))
        self.a.sync()
        self.assertEqual([(r["parent"], r["text"]) for r in self.a.inbox()], [(second, "No."), (first, "No.")])
        self.assertFalse(self.a.sync())

    def test_clones_during_stop_queue_one_hosted_handoff(self):
        self.team.stop()
        self.a.message("coordinator", BRIEF, kind="task")
        archive = self.team.path.parent / "queued.json"
        self.a.export(archive, include_outgoing=True)
        with ThreadPoolExecutor(2) as pool:
            clones = [Agent.restore(self.team.path.parent / name, archive) for name in ("x","y")]
            list(pool.map(lambda agent: agent.connect(self.link), clones))
        self.assertEqual(self.team.one("SELECT count(*) FROM org_events WHERE unread")[0], 1)
        self.assertEqual(self.team.one("SELECT count(*) FROM org_chat_routes")[0], 1)
        self.assertFalse(self.team.tick())
        self.assertFalse(self.team.sent)

    def test_revoked_between_hosted_packet_and_answer_cannot_return_to_portable(self):
        self.a.message("coordinator", BRIEF, kind="question")
        self.a.sync()
        self.assertTrue(self.team.tick(messages=[hosted.mail("engineering", ANSWER)],
                                       during=lambda: self.link.revoke(self.a)))
        self.assertFalse(self.team.rows("SELECT id FROM org_events WHERE body=?", ANSWER))
        self.assertEqual(self.team.one("SELECT count(*) FROM org_portable_relay")[0], 1)
        self.assertFalse(self.a.inbox())
        self.assertFalse(self.team.tick(after=10))
