"""Signed deliveries and lost receipts on cold, separate worker files."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_messages
from studio import agent_arrival, agent_mail_archive as archive, agent_mail_outbox, agent_store, org_team_plan
from studio.agent import Agent
from tests import test_agent_mail_context as mail, test_agent_memory_mail as memory
from tests import test_agent_resource_turn as resources


QUESTION = "Can we confirm the Maplewing build?"
ANSWER = "The Pinecrest build is ready."


def runs(agent):
    with agent.store() as db:
        return [dict(row) for row in db.execute("SELECT * FROM agent_model_runs ORDER BY rowid")]


def audit(rows):
    return [{k: v for k, v in row.items() if k not in ("text", "proposed")} for row in rows]


class Archive(TestCase):
    def fixture(self, cls):
        instance = cls()
        self.addCleanup(instance.doCleanups)
        instance.setUp()
        return instance

    def assert_compacted(self, rows):
        for row in rows:
            self.assertEqual(row["text"],"")
            if row["proposed"] is None:
                continue
            # Source-only alias metadata preserves the original own identity;
            # no selectors, body, raw effect arguments or pending draft survive.
            proposal=json.loads(row["proposed"])
            self.assertEqual(set(proposal),{"own_context","own_reply","mail_compacted"})
            self.assertIs(proposal["mail_compacted"],True)
            self.assertIsInstance(proposal["own_context"],dict)
            alias=proposal["own_reply"]
            self.assertEqual(set(alias),{"id","stamp"})
            self.assertTrue(alias["id"].startswith("studio_chat:"))
            self.assertTrue(agent_arrival._hex(alias["stamp"],64))

    def test_terminal_private_answer_keeps_receipt_and_memory_across_restart_and_export(self):
        x = self.fixture(memory.OwnerMemory)
        c = x.c
        event = x.ask(QUESTION)
        x.model.return_value = memory.offer(ANSWER, lesson="Favor concise compiler evidence.")
        before = []

        def send(packet):
            if packet["action"] == "deliver":
                before.extend(runs(c.actor))
            return c.p.exchange(packet)

        x.wake(send=send)
        self.assertEqual(before[0]["text"], ANSWER)
        self.assertEqual(c.f.history()[-1]["body"], ANSWER)
        self.assertEqual(c.actor.reflections()[0]["insight"], "Favor concise compiler evidence.")
        x.wake("idle")
        after = runs(c.actor)
        self.assertEqual(audit(after), audit(before))
        self.assert_compacted(after)
        with c.actor.store() as db:
            delivery, = c.requests("deliver")
            source, checksum, reply = db.execute("SELECT source,checksum,reply FROM arrival_outgoing").fetchone()
            self.assertEqual((source, checksum), (delivery["source"], agent_store.digest(delivery)))
            self.assertGreater(reply, event)
            self.assertFalse(db.execute("SELECT 1 FROM agent_pending_insights").fetchone())
            # Paid draft and checkpoint text are still compacted. The
            # local received-chat store intentionally retains the canonical
            # question and answer, not a second unreconciled model draft.
            items = agent_messages.observations(c.actor, pending=False)["items"]
            self.assertEqual([(item["id"],item["text"]) for item in items],
                             [(event,QUESTION),(reply,ANSWER)])
        with TemporaryDirectory() as folder:
            path = Path(folder) / "copy"
            c.actor.export(path)
            for text in (QUESTION, ANSWER, "Favor concise compiler evidence."):
                self.assertNotIn(text, path.read_text())
            restored = Agent.restore(Path(folder) / "fresh", path)
            self.assertEqual(runs(restored), [dict(row,text="",proposed=None) for row in after])
        x.model.assert_called_once()

    def test_held_draft_survives_until_exact_pre_send_recovery(self):
        c = self.fixture(mail.Context)
        event = c.f.owner(body=QUESTION)["event_id"]
        c.model.return_value = mail.decision("answer", ANSWER)

        def drop(packet):
            if packet["action"] == "deliver":
                raise TimeoutError
            return c.p.exchange(packet)

        self.assertEqual(c.wake(cold=True, send=drop), "check slot")
        before = runs(c.actor)
        self.assertEqual(before[0]["text"], ANSWER)
        with c.actor.store(write=True) as db:
            row = db.execute("SELECT * FROM arrival_outgoing WHERE event=?", (event,)).fetchone()
            self.assertIsNone(row["reply"])
            archive.compact(db, row["reference"], event, event + 1, row["source"], row["checksum"])
        self.assertEqual(runs(c.actor), before)
        self.assertEqual(c.wake(cold=True), "completed")
        self.assertEqual(c.wake(cold=True), "idle")
        self.assertEqual(runs(c.actor)[0]["text"], "")
        self.assertEqual(audit(runs(c.actor)), audit(before))
        self.assertEqual(len(c.requests("deliver")), 1)
        c.model.assert_called_once()

    def _lost(self, with_memory):
        x = self.fixture(memory.OwnerMemory if with_memory else mail.Context)
        c = x.c if with_memory else x
        event = c.f.owner(body=QUESTION)["event_id"]
        c.model.return_value = (memory.offer(ANSWER, lesson="Learn when to check release labels.")
                                if with_memory else mail.decision("answer", ANSWER))

        def lose_after_commit(packet):
            receipt = c.p.exchange(packet)
            if packet["action"] == "deliver":
                raise TimeoutError
            return receipt

        self.assertEqual(c.wake(cold=True, send=lose_after_commit), "check slot")
        before = runs(c.actor)
        self.assertEqual(before[0]["text"], ANSWER)
        self.assertEqual(c.f.history()[-1]["body"], ANSWER)
        self.assertEqual(c.wake(cold=True), "idle")
        self.assertEqual(c.wake(cold=True), "idle")
        self.assertEqual(len(c.requests("deliver")), 1)
        check = "receipt" if with_memory else "delivered"
        self.assertEqual([p[check] for p in c.requests("poll") if check in p], [event])
        self.assertEqual(audit(runs(c.actor)), audit(before))
        self.assertEqual(runs(c.actor)[0]["text"], "")
        if with_memory:
            self.assertEqual(len(c.actor.reflections()), 1)
        c.model.assert_called_once()

    def test_lost_ack_without_a_memory_draft(self):
        self._lost(False)

    def test_lost_ack_commits_its_lesson_once(self):
        self._lost(True)

    def _local_pages(self, *, lost=False, audience="owner", silent=False):
        c = self.fixture(mail.Context)
        c.actor.memory(enabled=True)
        for i in range(9):
            c.actor.remember(f"Cypress ordinary note {i}.")
        if audience == "group":
            thread, event = c.f.group_question()
        elif audience == "peer":
            from studio import agent_arrival_mail, org_chat
            event = agent_arrival_mail.post(c.p.agent, c.f.member, QUESTION, c.p.exchange,
                                            operation="archive-check", needs_reply=True)["result"]["event"]
            thread = org_chat.pair(c.f.member, "coordinator")
        else:
            event = c.f.owner(body=QUESTION)["event_id"]
            thread = None
        calls = []

        def choose(route, prompt, **kw):
            packet = json.loads(prompt)
            calls.append(packet)
            if len(calls) == 1:
                return mail.decision("history", dict(query="Cypress", cursor="", open=[]))
            if len(calls) == 2:
                return mail.decision("history", dict(query="Cypress", cursor=packet["local_history"]["cursor"], open=[]))
            return mail.decision("read") if silent else mail.decision("answer", ANSWER)

        c.model.side_effect = choose
        self.assertEqual(c.wake(cold=True), "ready")
        self.assertEqual(c.wake(cold=True), "ready")
        before = []

        def send(packet):
            if packet["action"] == "deliver":
                before.extend(runs(c.actor))
            result = c.p.exchange(packet)
            if lost and packet["action"] == "deliver":
                raise TimeoutError("Lost committed reply")
            return result

        self.assertEqual(c.wake(cold=True, send=send), "check slot" if lost else "completed")
        self.assertEqual(len(before), 3)
        if lost:
            self.assertEqual(runs(c.actor), before)
            with c.actor.store() as db:
                staged = [r[0] for r in db.execute("SELECT request FROM agent_pending_insights")]
            self.assertCountEqual(staged, [r["request_id"] for r in before])
        self.assertEqual(c.wake(cold=True), "idle")
        after = runs(c.actor)
        self.assertEqual(audit(before), audit(after))
        self.assert_compacted(after)
        self.assertEqual([row["request_id"].partition(":")[0] for row in after],
                         ["mail-choose", "mail-memory", "mail-memory"])
        self.assertEqual(len(c.requests("deliver")), 1)
        delivery, = c.requests("deliver")
        self.assertEqual((delivery["event"], delivery["body"]), (event, "" if silent else ANSWER))
        self.assertNotIn("Cypress", str(c.p.sent))
        history = c.f.history(thread)
        if silent:
            self.assertEqual([item["id"] for item in history], [event])
        else:
            self.assertEqual(history[-1]["body"], ANSWER)
        with c.actor.store() as db:
            if audience == "owner":
                observations = agent_messages.observations(c.actor, pending=False)["items"]
                self.assertEqual([(item["id"], item["text"]) for item in observations],
                                 [(event, QUESTION), (c.f.history()[-1]["id"], ANSWER)])
            self.assertEqual(tuple(db.execute(
                "SELECT source,checksum,reply FROM arrival_outgoing WHERE event=?", (event,)).fetchone()),
                (delivery["source"], agent_store.digest(delivery), history[-1]["id"]))
            self.assertFalse(db.execute("SELECT 1 FROM agent_pending_insights").fetchone())
        self.assertEqual(c.model.call_count, 3)

    def test_signed_group_replay_identifies_only_exact_reply_operation(self):
        from studio import agent_chat
        c=self.fixture(mail.Context)
        c.actor.memory(enabled=True)
        thread,event=c.f.group_question()
        c.model.return_value=mail.decision("answer",ANSWER)
        def lose(packet):
            response=c.p.exchange(packet)
            if packet["action"]=="deliver":
                raise TimeoutError("Lost exact reply acknowledgment")
            return response
        self.assertEqual(c.wake(cold=True,send=lose),"check slot")
        with c.actor.store() as db:
            outbox=db.execute("SELECT checksum,reply FROM arrival_outgoing WHERE event=?",(event,)).fetchone()
            self.assertIsNone(outbox["reply"])
        # An independent actual group post can repeat the same words and
        # quote the same parent. It is not the original reply operation.
        client=agent_chat.Client(c.actor,c.p.exchange)
        other=client.post(client.get(int(thread.partition(":")[2])),ANSWER,
                          operation="distinct-signed-post",reply_to=event)["event_id"]
        replay=[item for item in agent_messages.events(c.actor,c.p.exchange,after=event)["events"]
                if item.get("sender")==c.f.member and item.get("reply_to")==event]
        self.assertEqual(len(replay),2)
        repeated,=[item for item in replay if item["id"]==other]
        original,=[item for item in replay if item["id"]!=other]
        self.assertNotIn("reply_checksum",repeated)
        self.assertEqual(original["reply_checksum"],outbox["checksum"])
        self.assertEqual(original["text"],repeated["text"])
        self.assertEqual(agent_messages.catch_up(c.actor,c.p.exchange),"caught_up")
        with c.actor.store() as db:
            self.assertIsNone(db.execute("SELECT reply FROM arrival_outgoing WHERE event=?",(event,)).fetchone()[0])
        self.assertEqual(c.wake(cold=True),"idle")
        c.model.assert_called_once()

    def test_local_history_pages_compact_only_after_delivery(self):
        self._local_pages()

    def test_local_history_pages_compact_after_lost_ack(self):
        self._local_pages(lost=True)

    def test_lost_group_ack_releases_the_exact_history_context(self):
        self._local_pages(lost=True, audience="group")

    def test_lost_peer_ack_releases_the_exact_history_context(self):
        self._local_pages(lost=True, audience="peer")

    def test_lost_silent_read_releases_context_without_posting(self):
        self._local_pages(lost=True, audience="group", silent=True)

    def _lookup_feeling(self, lost):
        from studio import agent_local, agent_memory
        c = self.fixture(mail.Context)
        c.actor.memory(enabled=True)
        note = c.actor.remember("Magnolia private decision.")
        c.f.owner(body=QUESTION)
        c.model.side_effect = [
            memory.offer(dict(query="", cursor="", open=[note]), action="history", feeling="warm"),
            memory.offer(ANSWER, feeling="curious"),
        ]
        self.assertEqual(c.wake(cold=True), "ready")

        def send(packet):
            result = c.p.exchange(packet)
            if lost and packet["action"] == "deliver":
                raise TimeoutError("Lost committed reply")
            return result

        self.assertEqual(c.wake(cold=True, send=send), "check slot" if lost else "completed")
        self.assertEqual(c.wake(cold=True), "idle")
        self.assertEqual(c.model.call_count, 2)
        self.assertEqual(len(c.requests("deliver")), 1)
        with c.actor.store() as db:
            self.assertEqual(agent_memory.recent_mood(db, agent_local.now())["feeling"], "curious")
            self.assertFalse(db.execute("SELECT 1 FROM agent_pending_insights").fetchone())

    def test_completed_answer_cue_follows_the_lookup(self):
        self._lookup_feeling(False)

    def test_recovered_answer_cue_follows_the_lookup(self):
        self._lookup_feeling(True)

    def test_local_history_compaction_does_not_sweep_another_turn(self):
        from studio import agent_inference, agent_recall
        c = self.fixture(mail.Context)
        c.actor.memory(enabled=True)
        with c.actor.store(write=True) as db:
            agent_inference.grant(db, c.actor.actor, route="llama:test", private=True, calls=8)
        for i in range(9):
            c.actor.remember(f"Cypress ordinary note {i}.")

        def turn(question):
            c.f.owner(body=question)
            calls = []

            def choose(route, prompt, **kw):
                packet = json.loads(prompt)
                calls.append(packet)
                if len(calls) == 1:
                    return mail.decision("history", dict(query="Cypress", cursor="", open=[]))
                if len(calls) == 2:
                    return mail.decision("history", dict(query="Cypress", cursor=packet["local_history"]["cursor"], open=[]))
                return mail.decision("answer", ANSWER)

            c.model.side_effect = choose
            self.assertEqual(c.wake(cold=True), "ready")
            self.assertEqual(c.wake(cold=True), "ready")
            self.assertEqual(c.wake(cold=True), "completed")

        # Simulate a separate already-delivered turn whose archive is still
        # retained by an older worker. A later exact acknowledgement may
        # compact only its own chain, not every local memory receipt.
        with patch.object(archive, "compact", return_value=False):
            turn(QUESTION)
        unrelated = runs(c.actor)
        self.assertEqual(len(unrelated), 3)
        self.assertTrue(all(row["text"] or row["proposed"] for row in unrelated))
        key = "model:" + unrelated[2]["request_id"]
        with c.actor.store() as db:
            pin = agent_recall.record_pin(db, key, c.actor, current_work=True)
            self.assertTrue(pin)
            first = db.execute("SELECT reference,event,reply,source,checksum FROM arrival_outgoing").fetchone()
        # Isolate the first turn's own signed replay before creating the
        # second request. It can replace its paid body with an exact link.
        self.assertEqual(agent_messages.catch_up(c.actor, c.p.exchange), "caught_up")
        settled = runs(c.actor)
        self.assertEqual(settled[:2], unrelated[:2])
        self.assertEqual(audit(settled), audit(unrelated))
        before = json.loads(unrelated[2]["proposed"])
        after = json.loads(settled[2]["proposed"])
        self.assertEqual(settled[2]["text"], "")
        self.assertEqual(after["own_context"], before["own_context"])
        self.assertEqual(after["own_reply"]["stamp"], before["own_reply"]["stamp"])
        with c.actor.store() as db:
            self.assertEqual(archive.reply_words(db, c.actor, after["own_reply"]), (ANSWER, True))
            self.assertEqual(agent_recall.record_pin(db, key, c.actor, current_work=True), pin)
        turn("Please check the other earlier notes.")
        rows = runs(c.actor)
        self.assertEqual(rows[:3], settled)
        self.assertNotEqual(after["own_reply"]["id"], json.loads(rows[-1]["proposed"])["own_reply"]["id"])
        self.assert_compacted(rows[3:])
        with c.actor.store(write=True) as db:
            self.assertEqual(agent_recall.record_pin(db, key, c.actor, current_work=True), pin)
            self.assertTrue(archive.compact(db, *first))
            self.assertEqual(agent_recall.record_pin(db, key, c.actor, current_work=True), pin)
        later = runs(c.actor)
        self.assert_compacted(later[:3])
        self.assertEqual(later[3:], rows[3:])
        self.assertEqual(c.wake(cold=True), "idle")
        self.assertEqual(len(c.requests("deliver")), 2)
        self.assertEqual(c.model.call_count, 6)

    def test_archived_history_lookup_reopens_the_signed_source(self):
        x = self.fixture(memory.OwnerMemory)
        first = x.ask("The latest compiler target is Magnolia.")
        x.model.return_value = memory.offer()
        x.wake()
        x.ask("Which target did we choose?")
        x.model.side_effect = [memory.offer("Magnolia", action="history"), mail.decision("answer", ANSWER)]
        x.wake("ready")
        self.assertIn("Magnolia", runs(x.c.actor)[-1]["proposed"])
        x.wake()
        self.assert_compacted(runs(x.c.actor))
        with x.c.actor.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM arrival_reads WHERE length(evidence)=64").fetchone()[0], 1)
        x.model.side_effect = None
        x.model.return_value = memory.offer("I'll check that target.")
        x.ask("What was decided for Magnolia?")
        x.wake()
        # A history lookup alone does not create a lesson. The agent can
        # still read the original message after the model drafts are gone.
        original, = [line for line in x.packet()["your_memory"]["recent_dialogue"] if line["id"] == first]
        self.assertEqual((original["sender"], original["text"]),
                         ("owner", "The latest compiler target is Magnolia."))
        self.assertFalse(x.c.actor.reflections("Magnolia"))
        self.assertEqual(x.model.call_count, 4)

    def _resource(self, follow):
        x = self.fixture(resources.Resources)
        x.h.sweep()
        x.read = "worklog" if follow else ""
        x.result = ANSWER
        x.ask("Check our work and the worker capacity we can use.")
        self.assertEqual(x.wake(), "ready")
        if follow:
            self.assertEqual(x.wake(), "ready")
        self.assertEqual(x.wake(), "waiting")
        agent = x.f.agent
        pending = runs(agent)
        self.assertIn("Coordinate the release.", pending[-1]["proposed"])
        self.assertEqual(x.h.sweep(), "completed")
        if follow:
            def lost(packet):
                receipt = x.h.send(packet)
                if packet["action"] == "deliver":
                    raise TimeoutError
                return receipt

            lost.studio_origin = x.h.cfg.origin
            self.assertEqual(x.wake(send=lost), "check slot")
            self.assertEqual(runs(agent)[-1]["text"], ANSWER)
            self.assertEqual(runs(agent)[:-1], pending)
        else:
            self.assertEqual(x.wake(), "completed")
        self.assertEqual(x.wake(), "idle")
        self.assertEqual(x.answers(), [ANSWER])
        self.assertEqual(len(x.calls), 4 if follow else 3)
        with agent.store() as db:
            operation, job = db.execute("SELECT operation,job FROM agent_shared_calls").fetchone()
        self.assertGreater(job, 0)
        after = runs(agent)
        self.assertEqual(audit(after[:-1]), audit(pending))
        self.assertEqual([r["text"] for r in after], [""] * len(x.calls))
        self.assertEqual([json.loads(r["proposed"]) for r in after[:-1] if r["proposed"]], [dict(operation=operation)])
        self.assert_compacted(after[-1:])
        answer=json.loads(after[-1]["proposed"])
        self.assertEqual(answer["own_reply"]["stamp"],agent_store.digest(ANSWER))
        self.assertNotIn("Coordinate the release.",after[-1]["proposed"])
        with agent.store() as db:
            self.assertEqual(archive.reply_words(db,agent,answer["own_reply"]),(ANSWER,True))
            self.assertEqual(db.serialize().count(ANSWER.encode()),1)
        with x.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 1)

    def test_direct_resource_keeps_job_reference_without_purpose(self):
        self._resource(False)

    def test_private_lookup_followed_by_resource_keeps_only_job_reference(self):
        self._resource(True)

    def test_large_proposal_leaves_no_text_in_reassigned_pages(self):
        x = self.fixture(resources.Resources)
        marker = "研究記録"
        x.method, x.result = "plan_departments", ANSWER
        x.args = dict(departments=[dict(name=f"Review lab {i}", purpose=marker * 40) for i in range(16)])
        event=x.ask("Plan several review labs for the sample study.")
        self.assertEqual(x.wake(), "ready")
        self.assertEqual(x.wake(), "ready")
        with x.f.agent.store() as db:
            self.assertIn(marker.encode(), db.serialize())
            plan = db.execute("SELECT proposed FROM agent_model_runs ORDER BY rowid DESC LIMIT 1").fetchone()[0]
            self.assertGreater(len(plan.encode()), 8192)  # More than two standard SQLite pages.
        self.assertEqual(x.wake(), "completed")
        self.assertEqual(x.wake(), "idle")
        from studio import agent_observation_turn as attention
        agent=x.f.agent
        with agent.store() as db:
            image=db.serialize()
            self.assertEqual(image.count(marker.encode()),0)
            # The exact committed answer is intentionally retained once as an
            # authored experience, never a second copy of the paid proposal.
            reply,checksum=db.execute("SELECT reply,checksum FROM arrival_outgoing WHERE event=?",(event,)).fetchone()
            own,=[item for item in attention.iter_observations(db,agent,["studio_chat"]) if item["source_id"]==reply]
            self.assertEqual((own["body"]["text"],own["body"]["direction"],own["pending"]),(ANSWER,"outgoing",False))
            self.assertEqual(image.count(ANSWER.encode()),1)
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs WHERE text!=''").fetchone())
        agent.consume_observations([own["id"]],retain=False)
        # Discard the sole intentional copy, then exercise receipt recovery:
        # old pages must be scrubbed, and the exact tombstone prevents replay.
        agent=Agent(agent.path)
        for action in ("receipt","delivered"):
            result=agent_arrival.call(agent,"poll",{action:event,"checksum":checksum},x.h.send)["result"]
            self.assertEqual((result["event"],result["observation"]["text"]),(reply,ANSWER))
        agent_messages.catch_up(agent,x.h.send)
        self.assertEqual(agent.open_observations([own["id"]]),{"items":[]})
        self.assertEqual(x.wake(),"idle")
        self.assertEqual(x.model.call_count,3)
        with agent.store() as db:
            image=db.serialize()
            self.assertEqual(image.count(marker.encode()),0)
            self.assertEqual(image.count(ANSWER.encode()),0)
            tombstone,=db.execute("SELECT payload,pending FROM arrival_observations WHERE event=?",(reply,)).fetchall()
            self.assertEqual(tuple(tombstone),(None,0))
        with x.f.db() as db:
            self.assertEqual(org_team_plan.planned(db), x.args["departments"])

    def test_old_worker_without_outbox_cannot_promote_a_guess_to_a_receipt(self):
        c = self.fixture(mail.Context)
        event = c.f.owner(body=QUESTION)["event_id"]
        c.model.return_value = mail.decision("answer", ANSWER)
        # Older workers did not associate a model request with delivery.
        with patch.object(agent_mail_outbox, "stage", return_value=None):
            self.assertEqual(c.wake(cold=True), "completed")
        data, = c.requests("deliver")
        checksum = agent_store.digest(data)
        receipt = agent_arrival.call(c.actor, "poll", dict(receipt=event, checksum=checksum), c.p.exchange)
        reply = receipt["result"]["event"]
        self.assertGreater(reply, event)
        with c.actor.store(write=True) as db:
            reference = agent_arrival._link(db)["reference"]
            self.assertFalse(archive.compact(db, reference, event, reply, data["source"], checksum))
        self.assertEqual(runs(c.actor)[0]["text"], ANSWER)
        self.assertEqual(c.wake(cold=True), "idle")
        c.model.assert_called_once()

    def test_compaction_requires_every_confirmed_field_and_is_idempotent(self):
        c = self.fixture(mail.Context)
        event = c.f.owner(body=QUESTION)["event_id"]
        c.model.return_value = mail.decision("answer", ANSWER)
        # Defer only compaction to exercise stale candidates against the
        # unmodified signed delivery and actual saved outbox acknowledgment.
        with patch.object(archive, "compact"):
            self.assertEqual(c.wake(cold=True), "completed")
        with c.actor.store(write=True) as db:
            row = db.execute("SELECT * FROM arrival_outgoing WHERE event=?", (event,)).fetchone()
            exact = [row[k] for k in ("reference", "event", "reply", "source", "checksum")]
            for index, value in enumerate(exact):
                wrong = exact.copy()
                wrong[index] = value + 1 if type(value) is int else "0" * len(value)
                archive.compact(db, *wrong)
                self.assertEqual(db.execute("SELECT text FROM agent_model_runs").fetchone()[0], ANSWER)
            archive.compact(db, *exact)
            archive.compact(db, *exact)
            self.assert_compacted(db.execute("SELECT text,proposed FROM agent_model_runs").fetchall())
            self.assertTrue(db.execute("SELECT blocked FROM arrival_reads").fetchone()[0])
        self.assertEqual(c.wake(cold=True), "idle")
        c.model.assert_called_once()
