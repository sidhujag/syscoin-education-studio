"""Exact private context dependencies on a synthetic, offline worker."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_history, agent_inference, agent_memory, agent_messages, agent_models, agent_recall, agent_store
from studio import agent_observation_turn as attention, agent_reflection
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice
from tests.native_work_fixture import NativeMemoryFixture, actual_functions


class ContextEvidence(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "worker", "Reader")
        self.agent.memory(enabled=True)
        self.received, self.sent = practice.seed_messages(self.agent)

    def save(self, db, key, origins, scope="personal"):
        agent_memory._remember(db, key, scope, dict(topic="Inspection", insight=key,
            importance=1, summary="", parents=[], origins=origins), 1_800_000_000)
        return "reflection:" + key

    def test_read_memo_rechecks_withdrawn_origin_after_unmemoized_schema_read(self):
        note=self.agent.remember("Review after lunch.")
        with self.agent.store(write=True) as db:
            self.assertIsNotNone(agent_messages._scope(db))
            agent_messages._reply_receipt(db,agent_messages._scope(db),11)
            origins=dict(local_records={self.sent:agent_recall.record_pin(db,self.sent)},
                         notes={note:agent_store.digest(agent_memory._seed(db,note))})
            memo=agent_recall._recall_read(db)
            self.assertTrue(agent_memory._valid(memo,origins))
            db.execute("INSERT INTO selected VALUES('op','memory',?,'d','w',1,'withdrawing','',1)",(note,))
            trace=[]
            db.set_trace_callback(trace.append)
            try:
                # An uncached statement invalidates even this same read memo.
                memo.execute("PRAGMA schema_version").fetchone()
                self.assertFalse(agent_memory._valid(memo,origins))
            finally:
                db.set_trace_callback(None)
            self.assertTrue(any("PRAGMA schema_version" in sql for sql in trace))
            self.assertFalse(any("PRAGMA table_info(arrival_observation_receipts)" in sql for sql in trace))

    def test_read_memo_keeps_distinct_sqlite_parameter_types(self):
        with self.agent.store() as db:
            memo=agent_recall._recall_read(db)
            self.assertEqual(memo.execute("SELECT typeof(?)",(1,)).fetchone()[0],"integer")
            self.assertEqual(memo.execute("SELECT typeof(?)",(1.0,)).fetchone()[0],"real")
            self.assertEqual(memo.execute("SELECT typeof(?)",(1,)).fetchone()[0],"integer")

    def test_nested_retained_page_and_local_records_are_qualified_once(self):
        self.agent.consume_observations([self.received])
        with self.agent.store(write=True) as db:
            item, = attention.open_ids(db, self.agent, [self.received])
            page = attention.pin(dict(source="mixed", scope=item["scope"], items=[item]))
            parent = self.save(db, "parent", dict(observations={agent_store.digest(page):page}))
            child = self.save(db, "child", dict(local_records={
                key:agent_recall.record_pin(db, key) for key in (parent, self.sent)}))
            root = self.save(db, "root", dict(local_records={
                key:agent_recall.record_pin(db, key) for key in (child, self.sent)}))
            db.execute("PRAGMA query_only=ON")
            for key, ids in ((self.sent, (self.sent,)), (parent, (self.received,)),
                             (root, tuple(sorted((self.received, self.sent))))):
                pin = agent_recall.record_pin(db, key)
                self.assertTrue(pin)
                self.assertEqual(agent_recall.context_evidence(db, key, self.agent), (pin, ids))
            with patch.object(agent_history, "MAX_REFERENCES", 1):
                self.assertEqual(agent_recall.context_evidence(db, root, self.agent), (None, ()))
        self.agent.consume_observations([self.received], retain=False)
        with self.agent.store() as db:
            self.assertEqual(agent_recall.context_evidence(db, root, self.agent), (None, ()))
            self.assertEqual(agent_recall.context_evidence(db, self.sent, self.agent)[1], (self.sent,))

    def test_only_recognized_sources_can_support_context_evidence(self):
        self.agent.consume_observations([self.received])
        with self.agent.store(write=True) as db:
            item, = attention.open_ids(db, self.agent, [self.received])
            page = attention.pin(dict(source="mixed", scope=item["scope"], items=[item]))
            qualified = dict(observations={agent_store.digest(page):page})
            key = self.save(db, "checked", qualified)
            pin = agent_recall.record_pin(db, key)
            self.assertTrue(pin)
            self.assertEqual(agent_recall.context_evidence(db, key, self.agent), (pin, (self.received,)))

            def replace(origins):
                db.execute("UPDATE agent_insights SET origins=? WHERE id='checked'", (agent_store.encode(origins),))

            for malformed in ({"events":{"4":"receipt"}}, {"events":[4]}, {"other":{"4":"receipt"}},
                              dict(qualified, unsupported=[4]), dict(qualified, local_records=["untyped"])):
                with self.subTest(kinds=list(malformed)):
                    replace(malformed)
                    self.assertEqual(agent_recall.context_evidence(db, key, self.agent), (None, ()))
            replace(qualified)
            self.assertEqual(agent_recall.context_evidence(db, key, self.agent), (pin, (self.received,)))

    def test_authored_work_reopens_the_original_iteration_context(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=3)
        goal = practice.selected_goal(self.agent, dict(query="", cursor="", open=[self.received]))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=practice.response("answer", "Checked.")):
            self.assertEqual(self.agent.run(goal=goal)["state"], "completed")
        with self.agent.store(write=True) as db:
            pin = agent_recall.work_pin(db, goal, self.agent, authored=True)
            self.assertTrue(pin)
            # The explicit selection names only the incoming message. Both
            # directions also entered the worker's automatic recent window.
            sources = db.execute("SELECT sources FROM agent_iteration_context WHERE goal=? AND step=0",
                                 (goal,)).fetchone()[0]
            ids = tuple(sorted((self.received, self.sent)))
            self.assertCountEqual(json.loads(sources)["local_records"], ids)
            self.assertEqual(agent_recall.context_evidence(db, goal, self.agent, authored=True),
                             (pin, ids))
            root = self.save(db, "result", dict(work=[goal], iterations={goal:agent_recall.iteration_receipt(db, goal)}))
            self.assertEqual(agent_recall.context_evidence(db, root, self.agent)[1], ids)
            db.execute("UPDATE agent_model_runs SET text='Changed.' WHERE text='Checked.'")
            self.assertEqual(agent_recall.context_evidence(db, goal, self.agent, authored=True), (None, ()))
            self.assertEqual(agent_recall.context_evidence(db, root, self.agent), (None, ()))

    def test_private_note_and_unqualified_owner_sources(self):
        note = self.agent.remember("Review after lunch.")
        with self.agent.store(write=True) as db:
            self.assertEqual(agent_recall.context_evidence(db, note, self.agent),
                             (agent_recall.record_pin(db, note), ()))
            other = SimpleNamespace(identity=self.agent.identity, actor="other")
            self.assertEqual(agent_recall.context_evidence(db, note, other), (None, ()))
            self.assertEqual(agent_recall.context_evidence(db, note, self.agent, authored=True), (None, ()))
            source=dict(local_records={note:agent_recall.record_pin(db,note)})
            with self.assertRaisesRegex(ValueError, "belongs to the local actor"):
                self.save(db, "owner", source, agent_memory.owner(db))
            self.assertIsNone(agent_recall.record_pin(db, "reflection:owner"))
            app = self.save(db, "app", dict(apps={"workshop":"receipt"}))
            indirect = self.save(db, "indirect", dict(local_records={app:agent_recall.record_pin(db, app)}))
            self.assertTrue(agent_recall.record_pin(db, indirect))
            for ident in (app, indirect):
                self.assertEqual(agent_recall.context_evidence(db, ident, self.agent), (None, ()))

    def answer(self, *, decide=False):
        from tests.test_agent_personal_reflections import lesson
        goal = self.agent.goal("Plan a workshop.", text="Choose the next step.")
        response = (practice.response("answer", "Ready.") if decide else
                    (json.dumps(dict(text="Ready.", reflection=lesson("", ""))), (12, 6)))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=response) as model:
            result = self.agent.run(goal=goal, route=practice.ROUTE, decide=decide)
            self.assertEqual(result["state"], "completed")
            self.assertIn("memory_context", result["receipt"])
            self.assertNotIn(self.received, str(result))
            self.assertEqual(Agent(self.agent.path).run(goal=goal, route=practice.ROUTE, decide=decide), result)
            model.assert_called_once()
        return goal

    def test_regular_answer_and_decision_keep_private_sources_without_a_lesson(self):
        note = self.agent.remember("Start with the independent review.")
        self.agent.memory(core=[note])
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=3)
        goals = [self.answer(), self.answer(decide=True)]
        self.assertFalse(self.agent.reflections())
        with self.agent.store(write=True) as db:
            ids = tuple(sorted((self.received, self.sent)))
            for goal in goals:
                pin = agent_recall.record_pin(db, goal)
                self.assertTrue(pin)
                for authored in (False, True):
                    self.assertEqual(agent_recall.context_evidence(db, goal, self.agent, authored=authored),
                                     (pin, ids))
                origins = agent_recall.context_origins(db, {goal:pin})
                self.assertEqual(origins["notes"], {note:agent_store.digest(agent_memory._seed(db, note))})
                self.assertCountEqual(origins["local_records"], ids)
            self.assertEqual(len(agent_recall.recent_work(db, self.agent, authored=True)), 2)
            db.execute("SAVEPOINT unpin")
            agent_memory.configure(db, core=[])
            self.assertFalse(agent_recall.recent_work(db, self.agent, authored=True))
            db.execute("ROLLBACK TO unpin")
            db.execute("RELEASE unpin")
            db.execute("INSERT INTO selected VALUES('op','memory',?,'d','w',1,'withdrawing','',1)", (note,))
            self.assertFalse(agent_recall.recent_work(db, self.agent, authored=True))
            for goal in goals:
                self.assertIsNone(agent_recall.work_pin(db, goal, self.agent, authored=True))
                self.assertEqual(agent_recall.context_evidence(db, goal, self.agent), (None, ()))
                self.assertIsNone(agent_recall.context_origins(db, {goal:agent_recall.record_pin(db, goal)}))

    def test_regular_receipt_is_bound_and_legacy_work_stays_explicit(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=2)
        goal = self.answer()
        with self.agent.store(write=True) as db:
            for statement in (
                "UPDATE agent_iteration_context SET sources='{}' WHERE goal=?",
                "DELETE FROM agent_iteration_context WHERE goal=?",
                "UPDATE checkpoints SET receipt=json_remove(receipt,'$.memory_context') WHERE goal=?",
            ):
                with self.subTest(statement=statement):
                    db.execute("SAVEPOINT receipt")
                    db.execute(statement, (goal,))
                    self.assertFalse(agent_recall.recent_work(db, self.agent, authored=True))
                    self.assertIsNone(agent_recall.work_pin(db, goal, self.agent, authored=True))
                    self.assertTrue(agent_recall.record_pin(db, goal))
                    db.execute("ROLLBACK TO receipt")
                    db.execute("RELEASE receipt")
        self.agent.consume_observations([self.received], retain=False)
        with self.agent.store() as db:
            self.assertEqual(agent_recall.context_evidence(db, goal, self.agent, authored=True), (None, ()))

    def test_recent_reflection_ages_but_its_answer_still_needs_the_original_sources(self):
        note = self.agent.remember("Approved on Friday.")
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=4)
            source = self.save(db, "decision", dict(local_records={note:agent_recall.record_pin(db, note)}))
            original = agent_recall.record_pin(db, source)
        goals = [self.answer(), self.answer(decide=True)]
        loop = self.agent.goal("Plan the next session.",
                               loop=dict(route=practice.ROUTE, effort="low", steps=2, budget_micros=0))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=practice.response("answer", "Checked.")):
            self.assertEqual(self.agent.run(goal=loop)["state"], "completed")
        goals.append(loop)
        with self.agent.store(write=True) as db:
            def pins():
                return [agent_recall.work_pin(db, goal, authored=True) for goal in goals]
            before = pins()
            self.assertTrue(all(before))
            for stage in (1, 2):
                agent_memory.compact(db, 1_800_000_000 + stage * agent_memory.INTERVALS[1] * agent_memory.DAY)
                self.assertNotEqual(agent_recall.record_pin(db, source), original)
                self.assertEqual(pins(), before)
            db.execute("SAVEPOINT correction")
            db.execute("UPDATE memories SET text='Moved to Tuesday.' WHERE id=?", (note,))
            self.assertFalse(any(pins()))
            db.execute("ROLLBACK TO correction")
            db.execute("RELEASE correction")
            self.assertEqual(pins(), before)
            self.assertEqual(agent_memory.forget(db, "decision"), 1)
            self.assertFalse(any(pins()))

    def test_iteration_rechecks_its_direct_answer_and_original_inputs(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=5)
        goals = [self.answer()]
        for i in range(2):
            with self.agent.store() as db:
                (item, pin), = agent_recall.recent_work(db, self.agent, limit=1, authored=True)
                self.assertEqual(item["id"], goals[-1])
            goal = self.agent.goal(f"Workshop {i}",
                                   loop=dict(route=practice.ROUTE, effort="low", steps=1, budget_micros=0))
            with patch.object(agent_reflection, "_recent", return_value=((item,), {goals[-1]:pin}, False)), \
                 patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=practice.response("answer", f"Checked {i}.")):
                self.assertEqual(self.agent.run(goal=goal)["state"], "completed")
            with self.agent.store() as db:
                raw, = db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?", (goal,)).fetchone()
                sources = json.loads(raw)
                self.assertEqual(sources["recent"], {goals[-1]:pin})
                self.assertCountEqual(sources["local_records"], (self.received, self.sent))
            goals.append(goal)
        with Agent(self.agent.path).store(write=True) as db:
            self.assertTrue(agent_recall.iteration_receipt(db, goal))
            for index, available in ((0, True), (1, False)):
                db.execute("SAVEPOINT withdrawal")
                db.execute("INSERT INTO selected VALUES('op','result',?,'d','w',1,'withdrawing','',1)",
                           (goals[index],))
                self.assertEqual(bool(agent_recall.iteration_receipt(db, goal)), available)
                db.execute("ROLLBACK TO withdrawal")
                db.execute("RELEASE withdrawal")
            agent_messages._amend_observation(db, agent_messages._scope(db), dict(
                id=12, supersedes=10, sender="colleague", thread="group:4"))
            self.assertIsNone(agent_recall.iteration_receipt(db, goal))

    def test_one_recent_thought_can_represent_more_inputs_than_the_prompt_has_cards(self):
        notes = [self.agent.remember(f"Archived schedule item {n}.") for n in range(24)]
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=2)
            source = self.save(db, "archive", dict(local_records={
                note:agent_recall.record_pin(db, note) for note in notes}))
        goal = self.agent.goal("Plan the next workshop.",
                               loop=dict(route=practice.ROUTE, effort="low", steps=1, budget_micros=0))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=practice.response("answer", "Checked.")):
            self.assertEqual(self.agent.run(goal=goal)["state"], "completed")
        with Agent(self.agent.path).store(write=True) as db:
            raw, = db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?", (goal,)).fetchone()
            sources = json.loads(raw)
            self.assertIn(source, sources["recent"])
            self.assertTrue(set(notes) <= sources["local_records"].keys())
            self.assertTrue(agent_recall.iteration_receipt(db, goal))
            db.execute("UPDATE memories SET text='Revised.' WHERE id=?", (notes[-1],))
            self.assertIsNone(agent_recall.iteration_receipt(db, goal))

    def test_automatic_sources_share_one_limit_before_the_model_is_called(self):
        from studio import agent_context
        notes = [self.agent.remember(f"Schedule entry {i}.") for i in range(129)]
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=3)
            pins = {note:agent_recall.record_pin(db, note) for note in notes}
            first = self.save(db, "agenda", dict(local_records={note:pins[note] for note in notes[:65]}))
            second = self.save(db, "timetable", dict(local_records={note:pins[note] for note in notes[65:]}))
            candidates, partial = agent_context.recent(db, self.agent, ["reflection"])
            self.assertTrue(partial)
            self.assertEqual(len(candidates), 1)
            selected = candidates[0]["id"]
            self.assertIn(selected, (first, second))
            omitted = second if selected == first else first
        goal = self.agent.goal("Plan the next workshop.",
                               loop=dict(route=practice.ROUTE, effort="low", steps=1, budget_micros=0))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=practice.response("answer", "Ready.")) as model:
            result = self.agent.run(goal=goal)
            self.assertEqual(result["state"], "completed")
            self.assertEqual(Agent(self.agent.path).run(goal=goal), result)
            model.assert_called_once()
            self.assertIn(agent_context.HISTORY_HINT, str(model.call_args))
            recent = json.loads(model.call_args.args[1])["your_memory"]["recent_observations"]
            self.assertIn(selected, {row["id"] for row in recent})
            self.assertNotIn(omitted, {row["id"] for row in recent})
        with self.agent.store(write=True) as db:
            self.assertTrue(agent_recall.iteration_receipt(db, goal))
            self.assertTrue(agent_recall.context_evidence(db, goal, self.agent, authored=True)[0])
            saved = db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?", (goal,)).fetchone()
            self.assertNotIn(omitted, json.loads(saved[0])["recent"])
            self.assertTrue(agent_recall.record_pin(db, omitted))

    def test_shared_original_inputs_are_counted_once(self):
        from studio import agent_context
        notes = [self.agent.remember(f"Workshop detail {n}.") for n in range(80)]
        with self.agent.store(write=True) as db:
            origins = dict(local_records={key:agent_recall.record_pin(db, key) for key in notes})
            ids = {self.save(db, key, origins) for key in ("schedule", "budget")}
            candidates, partial = agent_context.recent(db, self.agent, ["reflection"])
            self.assertFalse(partial)
            self.assertEqual({row["id"] for row in candidates}, ids)

    def test_cached_record_metadata_does_not_use_goal_slots(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=2)
        goal = self.agent.goal("Archive a workshop.",
                               loop=dict(route=practice.ROUTE, effort="low", steps=1, budget_micros=0))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=practice.response("answer", "Ready.")):
            self.assertEqual(self.agent.run(goal=goal)["state"], "completed")
        with self.agent.store() as db:
            expected = agent_recall.iteration_receipt(db, goal)
            self.assertTrue(expected)
            memo = {}
            for key in (self.received, self.sent):
                self.assertTrue(agent_recall.record_pin(db, key, memo=memo))
            with patch.object(agent_history, "MAX_REFERENCES", 4):
                self.assertEqual(agent_recall.iteration_receipt(db, goal, memo), expected)
                full = {str(i): None for i in range(4)}
                self.assertIsNone(agent_recall.iteration_receipt(db, goal, full))

    def test_a_full_recent_summary_cannot_displace_original_input_or_pinned_notes(self):
        from studio import agent_context
        # Two original messages and this note already need three slots.
        core = self.agent.remember("Open each workshop with a discussion.")
        self.agent.memory(core=[core])
        notes = [self.agent.remember(f"Earlier workshop on day {n}.") for n in range(6)]
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=3)
            summary = self.save(db, "archive", dict(local_records={
                key:agent_recall.record_pin(db, key) for key in notes}))
            with patch.object(agent_history, "MAX_REFERENCES", 6):
                rows, partial = agent_context.recent(db, self.agent, ["studio_chat", "reflection"])
                self.assertTrue(partial)
                self.assertCountEqual([row["id"] for row in rows], [self.received, self.sent])
        with patch.object(agent_history, "MAX_REFERENCES", 8):
            goal = self.answer()
            with self.agent.store() as db:
                raw, = db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?", (goal,)).fetchone()
                sources = json.loads(raw)
                self.assertIn(core, sources["notes"])
                self.assertCountEqual(sources["local_records"], [self.received, self.sent])
                self.assertNotIn(summary, sources.get("recent", {}))
                self.assertTrue(agent_recall.context_evidence(db, goal, self.agent, authored=True)[0])

    def test_ranked_lessons_leave_room_for_the_current_observations(self):
        from studio import agent_context, agent_local
        notes = [self.agent.remember(f"Prior inspection {n}.") for n in range(agent_history.MAX_REFERENCES)]
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=2)
            large = self.save(db, "schedule", dict(local_records={
                key:agent_recall.record_pin(db, key) for key in notes}))
            small = self.save(db, "checklist", dict(local_records={
                self.sent:agent_recall.record_pin(db, self.sent)}))
        goal = self.agent.goal("Inspection of the old schedule")
        with self.agent.store() as db:
            ranked = agent_memory.personal(db, goal, agent_local.now()).cards
            self.assertCountEqual([card["view"]["source_id"] for card in ranked], [large, small])
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=practice.response("answer", "Ready.")) as model:
            result = self.agent.run(goal=goal, route=practice.ROUTE, decide=True)
            self.assertEqual(result["state"], "completed")
            self.assertIn("memory_context", result["receipt"])
            self.assertEqual(Agent(self.agent.path).run(goal=goal, route=practice.ROUTE, decide=True), result)
            model.assert_called_once()
            packet = json.loads(model.call_args.args[1])["your_memory"]
            self.assertEqual([(c["source_id"], c["number"]) for c in packet["reminders"]], [(small, 1)])
            self.assertCountEqual([r["id"] for r in packet["recent_observations"]], [self.received, self.sent])
            self.assertIn(agent_context.HISTORY_HINT, str(model.call_args))
        with self.agent.store() as db:
            reopened = agent_recall.exact_record(db, large, self.agent)
            self.assertCountEqual([link["id"] for link in reopened["links"]], notes)
            pin, observations = agent_recall.context_evidence(db, goal, self.agent, authored=True)
            self.assertTrue(pin)
            self.assertCountEqual(observations, [self.received, self.sent])

    def test_retained_lesson_fits_private_request_without_granting_live_access(self):
        from studio import agent_local
        from tests.test_agent_personal_reflections import lesson
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=2)
            app = self.save(db, "workshop", dict(apps={"workshop":"receipt"}))
        goal = self.agent.goal("Inspection of the workshop", text="What did I learn?")
        with self.agent.store() as db:
            ranked = agent_memory.personal(db, goal, agent_local.now()).cards
            self.assertEqual([card["view"]["source_id"] for card in ranked], [app])
            self.assertEqual(agent_recall.context_evidence(db, app, self.agent), (None, ()))
        reply = json.dumps(dict(text="Checked.", reflection=lesson("", ""))), (12, 6)
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=reply) as model:
            result = Agent(self.agent.path).run(goal=goal, route=practice.ROUTE)
            self.assertEqual(result["state"], "completed")
            self.assertIn("memory_context", result["receipt"])
            self.assertEqual(Agent(self.agent.path).run(goal=goal, route=practice.ROUTE), result)
            model.assert_called_once()
            packet = json.loads(model.call_args.args[1])["your_memory"]
            self.assertEqual([(card["source_id"], card["provenance"]) for card in packet["reminders"]],
                             [(app, ["studio_app"])])
        with self.agent.store() as db:
            self.assertEqual(agent_recall.context_evidence(db, goal, self.agent, authored=True), (None, ()))

    def test_private_reminder_budget_counts_each_typed_source_once(self):
        from studio import agent_context
        reminders = [dict(key="first", origins=dict(apps={"4":"app"})),
                     dict(key="same", origins=dict(apps={"4":"app"})),
                     dict(key="other", origins=dict(resources={"4":"resource"}))]
        with self.agent.store() as db, patch.object(agent_history, "MAX_REFERENCES", 2):
            kept, used = agent_context._fit_reminders(db, reminders, {self.received})
            self.assertEqual(kept, reminders[:2])
            self.assertEqual(len(used), 2)
            self.assertEqual(agent_context._fit_reminders(db, reminders, set())[0], reminders)

    def test_private_resource_label_counts_but_cannot_become_a_chat_only_live_pin(self):
        from studio import agent_context
        from tests.test_agent_personal_reflections import lesson
        self.agent.consume_observations([self.received])
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=2)
            item, = attention.open_ids(db, self.agent, [self.received])
            page = attention.pin(dict(source="mixed", scope=item["scope"], items=[item]))
            origins = dict(observations={agent_store.digest(page):page}, direct_observations={self.received:True},
                           resources={agent_store.digest("operation"):agent_store.digest("result")})
            key = self.save(db, "calibration", origins)
            card = dict(key="calibration", origins=origins)
            with patch.object(agent_history, "MAX_REFERENCES", 1):
                self.assertEqual(agent_context._fit_reminders(db, [card], set())[0], [])
            with patch.object(agent_history, "MAX_REFERENCES", 2):
                self.assertEqual(agent_context._fit_reminders(db, [card], set())[0], [card])
            self.assertIsNone(agent_context.private_pin(db, self.agent, ("reflection", item["source"]), key))
        goal = self.agent.goal("Inspection of calibration", text="What did I learn?")
        reply = json.dumps(dict(text="Reviewed.", reflection=lesson("", ""))), (12, 6)
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=reply) as model:
            answer = Agent(self.agent.path).run(goal=goal, route=practice.ROUTE)
            self.assertEqual(answer["state"], "completed")
            self.assertEqual(Agent(self.agent.path).run(goal=goal, route=practice.ROUTE), answer)
            model.assert_called_once()
            packet = json.loads(model.call_args.args[1])["your_memory"]
            self.assertIn(key, [row["source_id"] for row in packet["reminders"]])
        with self.agent.store() as db:
            self.assertEqual(agent_recall.context_evidence(db, goal, self.agent, authored=True), (None, ()))
        self.agent.consume_observations([self.received], retain=False)
        with self.agent.store() as db:
            self.assertIsNone(agent_recall.record_pin(db, key))

    def test_context_rejects_an_overfull_selection_before_reopening_it(self):
        with self.agent.store(write=True) as db:
            oversized = {self.received:agent_recall.record_pin(db, self.received),
                         self.sent:agent_recall.record_pin(db, self.sent)}
            parent = self.save(db, "summary", dict(local_records=oversized))
            with patch.object(agent_history, "MAX_REFERENCES", 1), patch.object(
                    agent_recall, "record_pin", side_effect=AssertionError("Overfull selection opened.")):
                self.assertIsNone(agent_recall.context_origins(db, oversized))
            with patch.object(agent_history, "MAX_REFERENCES", 1), patch.object(
                    attention, "open_ids", side_effect=AssertionError("Nested selection opened.")):
                self.assertEqual(agent_recall.context_evidence(db, parent, self.agent), (None, ()))

    def recent_lesson(self):
        from tests.test_agent_personal_reflections import lesson
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=5)
            key = self.save(db, "riverside", dict(local_records={self.received:agent_recall.record_pin(db, self.received)}))

        def respond(route, prompt, **kwargs):
            memory = json.loads(prompt)["your_memory"]
            self.assertNotIn("riverside", str(memory["reminders"]))
            row, = [r for r in memory["recent_observations"] if r["id"] == key]
            place = row["text"].splitlines()[-1]
            result = dict(text="Prepared.", reflection=lesson("Directions", "Gather at " + place))
            self.assertIn("remember_reflection", actual_functions(kwargs))
            return json.dumps(result), (20, 8)
        return respond

    def test_forget_direct_recent_lesson_preserves_paid_answers_and_unrelated_notes(self):
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, side_effect=self.recent_lesson()) as model:
            goals = [self.agent.goal("Arrange transport."), self.agent.goal("Choose a meeting time.")]
            results = [self.agent.run(goal=goal, route=practice.ROUTE, decide=bool(i))
                       for i, goal in enumerate(goals)]
            self.assertEqual([r["state"] for r in results], ["completed", "completed"])
            self.assertEqual(model.call_count, 2)
        with self.agent.store(write=True) as db:
            self.save(db, "separate", dict(local_records={self.sent:agent_recall.record_pin(db, self.sent)}))
        cold = Agent(self.agent.path)
        self.assertEqual(len(cold.reflections("Directions")), 2)
        self.assertEqual(cold.forget_reflection("riverside"), 3)
        fresh = Agent(self.agent.path)
        self.assertEqual([r["id"] for r in fresh.reflections()], ["separate"])
        with fresh.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_insights").fetchone()[0], 1)
            for goal in goals:
                self.assertFalse(agent_recall.work_pin(db, goal, authored=True))
                self.assertTrue(agent_recall.record_pin(db, goal))
        with patch.object(agent_models, "complete", side_effect=AssertionError("Repurchase")):
            self.assertEqual([fresh.run(goal=g, route=practice.ROUTE, decide=bool(i))
                              for i, g in enumerate(goals)], results)

    def test_forget_recent_source_scrubs_a_paid_but_uncommitted_lesson(self):
        from studio import agent_decisions, agent_local
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, side_effect=self.recent_lesson()) as model:
            goals = [self.agent.goal("Prepare a map."), self.agent.goal("Plan the journey.")]
            for i, owner in enumerate((agent_local.Personal, agent_decisions)):
                with patch.object(owner, "_save", side_effect=OSError("Interrupted")):
                    with self.assertRaises(OSError):
                        self.agent.run(goal=goals[i], route=practice.ROUTE, decide=bool(i))
            def pending():
                with self.agent.store() as db:
                    return [json.loads(row[0])["draft"] for row in db.execute("SELECT data FROM agent_pending_insights")]
            self.assertEqual([d["insight"] for d in pending()], ["Gather at riverside"] * 2)
            self.assertEqual(Agent(self.agent.path).forget_reflection("riverside"), 1)
            self.assertFalse(any("insight" in d for d in pending()))
            fresh = Agent(self.agent.path)
            for i, goal in enumerate(goals):
                result = fresh.run(goal=goal, route=practice.ROUTE, decide=bool(i))
                self.assertEqual(result["state"], "held")
                self.assertNotIn("Prepared.", str(result))
            self.assertFalse(fresh.reflections())
            self.assertEqual(model.call_count, 2)

    def test_explicit_old_answer_links_to_the_reflection_it_used(self):
        from studio import agent_local
        from tests.test_agent_personal_reflections import lesson
        self.enterContext(patch.object(agent_local, "now", return_value=1_800_000_000))
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=12)
            source = self.save(db, "riverside", {})

        def first_answer(route, prompt, **kwargs):
            recent = json.loads(prompt)["your_memory"]["recent_observations"]
            row, = [item for item in recent if item["id"] == source]
            return json.dumps(dict(text="Gather at " + row["text"].splitlines()[-1],
                                   reflection=lesson("", ""))), (20, 8)

        first = self.agent.goal("Arrange transport.")
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, side_effect=first_answer):
            self.assertEqual(self.agent.run(goal=first, route=practice.ROUTE)["state"], "completed")
        # Move both records out of the automatic window with independent work.
        with self.agent.store(write=True) as db:
            for key in ("copper", "silver", "gold"):
                self.save(db, key, {})
        for _ in range(5):
            self.answer()

        def use_history(route, prompt, **kwargs):
            recent = json.loads(prompt)["your_memory"].get("recent_observations", ())
            self.assertNotIn(source, str(recent))
            self.assertNotIn(first, str(recent))
            self.assertIn("Gather at riverside", prompt)
            return json.dumps(dict(text="Confirmed.", action="answer", next="keep",
                                   reflection=lesson("Transport", "Meet at riverside."))), (20, 8)

        goal = practice.selected_goal(self.agent, dict(query="", cursor="", open=[first]))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, side_effect=use_history):
            self.assertEqual(self.agent.run(goal=goal)["state"], "completed")
        cold = Agent(self.agent.path)
        child, = cold.reflections("Transport")
        with cold.store() as db:
            row = db.execute("SELECT origins FROM agent_insights WHERE id=?", (child["id"],)).fetchone()
            self.assertIn(first, json.loads(row[0])["local_records"])
        self.assertEqual(cold.forget_reflection("riverside"), 2)
        fresh = Agent(self.agent.path)
        self.assertCountEqual([r["id"] for r in fresh.reflections()], ["copper", "silver", "gold"])
        with fresh.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_insights WHERE id=?", (child["id"],)).fetchone())
            self.assertTrue(agent_recall.record_pin(db, first))

    def test_forget_only_the_iterations_that_received_a_recent_source(self):
        from studio import agent_iterative, agent_local
        from tests.test_agent_personal_reflections import lesson

        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=5)

        def interrupt(goal, name, step):
            result = dict(action="answer", text="Complete.", next="keep", reflection=lesson(name, name+" insight."))
            with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=(json.dumps(result), (20, 8))) as model, \
                    patch.object(agent_iterative.Iterative, "_commit", side_effect=OSError("Lost checkpoint")):
                with self.assertRaises(OSError):
                    self.agent.run(goal=goal)
            request = agent_local.decision_key(self.agent.identity, goal, step)
            with self.agent.store() as db:
                return request, agent_memory.pending(db, request), model.call_args.args[1]

        loop = dict(route=practice.ROUTE, effort="low", steps=2, budget_micros=0)
        independent, original, first = interrupt(self.agent.goal("Garden", loop=loop), "Garden", 0)
        with self.agent.store(write=True) as db:
            source = self.save(db, "riverside", {})
        self.assertNotIn(source, first)

        # Both decisions see this source only on their first paid step.
        reply = practice.response("reconsider", dict(query="", cursor="", open=[self.received]))
        goals = [self.agent.goal(name, loop=loop) for name in ("Travel", "Timetable")]
        for goal in goals:
            with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=reply) as model:
                self.assertEqual(self.agent.run(goal=goal, steps=1)["state"], "ready")
                self.assertIn(source, model.call_args.args[1])
        with self.agent.store(write=True) as db:
            for name in ("north", "south"):
                self.save(db, name, {})
            db.execute("UPDATE agent_insights SET created=created+1 WHERE id IN ('north','south')")

        exposed, draft, second = interrupt(goals[1], "Timetable", 1)
        self.assertNotIn(source, second)
        self.assertIn("insight", draft["draft"])
        result = dict(action="answer", text="Complete.", next="keep", reflection=lesson("Travel", "Arrive early."))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=(json.dumps(result), (20, 8))) as model:
            self.assertEqual(self.agent.run(goal=goals[0])["state"], "completed")
            self.assertNotIn(source, model.call_args.args[1])
        cold = Agent(self.agent.path)
        self.assertEqual(cold.forget_reflection("riverside"), 2)
        with cold.store() as db:
            self.assertEqual(agent_memory.pending(db, independent), original)
            self.assertNotIn("insight", agent_memory.pending(db, exposed)["draft"])
            self.assertCountEqual([row[0] for row in db.execute("SELECT id FROM agent_insights")], ["north", "south"])
        with patch.object(agent_models, "complete", side_effect=AssertionError("Repurchase")):
            self.assertEqual(cold.run(goal=goals[1])["state"], "held")

    def test_recent_work_forwards_leaves_without_chaining_every_previous_answer(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=8)
        goal = self.answer()
        for _ in range(5):
            with self.agent.store() as db:
                (item, pin), = agent_recall.recent_work(db, self.agent, limit=1, authored=True)
                self.assertEqual(item["id"], goal)
            previous = goal
            with patch.object(agent_reflection, "_recent", return_value=((item,), {goal:pin}, False)):
                goal = self.answer()
            with self.agent.store() as db:
                row = db.execute("SELECT sources FROM agent_iteration_context WHERE goal=?", (goal,)).fetchone()
                sources = json.loads(row[0])
                self.assertEqual(sources["recent"], {previous:pin})
                self.assertCountEqual(sources["local_records"], (self.received, self.sent))
        with self.agent.store(write=True) as db:
            db.execute("SAVEPOINT correction")
            agent_messages._amend_observation(db, agent_messages._scope(db), dict(
                id=12, supersedes=10, sender="colleague", thread="group:4"))
            self.assertIsNone(agent_recall.work_pin(db, goal, self.agent, authored=True))
            self.assertEqual(agent_recall.context_evidence(db, goal, self.agent), (None, ()))
            db.execute("ROLLBACK TO correction")
            db.execute("RELEASE correction")
            self.assertTrue(agent_recall.work_pin(db, goal, self.agent, authored=True))
            db.execute("INSERT INTO selected VALUES('op','result',?,'d','w',1,'withdrawing','',1)", (previous,))
            self.assertIsNone(agent_recall.work_pin(db, goal, self.agent, authored=True))
