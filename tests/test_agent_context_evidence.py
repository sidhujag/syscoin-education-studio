"""Exact private context dependencies on a synthetic, offline worker."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_history, agent_inference, agent_memory, agent_models, agent_recall, agent_store
from studio import agent_observation_turn as attention
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice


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

    def test_authored_work_reopens_the_original_iteration_context(self):
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, private=True, payer="own", calls=3)
        goal = practice.selected_goal(self.agent, dict(query="", cursor="", open=[self.received]))
        with patch.object(agent_models, "complete", return_value=practice.response("answer", "Checked.")):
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
            owner = self.save(db, "owner", dict(events={"10":"event"}), agent_memory.owner(db))
            app = self.save(db, "app", dict(apps={"workshop":"receipt"}))
            indirect = self.save(db, "indirect", dict(local_records={app:agent_recall.record_pin(db, app)}))
            self.assertTrue(agent_recall.record_pin(db, indirect))
            for ident in (owner, app, indirect):
                self.assertEqual(agent_recall.context_evidence(db, ident, self.agent), (None, ()))
