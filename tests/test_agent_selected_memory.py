"""Exact local input selection, including large explicitly selected notebooks."""
from contextlib import contextmanager
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_local, agent_models
from studio.agent import Agent


class SelectedMemory(TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(home / "worker", "Reader")
        for name in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(name, side_effect=AssertionError("Offline only.")))

    @contextmanager
    def reads(self):
        original = self.agent.store
        statements = []
        @contextmanager
        def measured(write=False):
            with original(write=write) as db:
                db.set_trace_callback(statements.append)
                try:
                    yield db
                finally:
                    db.set_trace_callback(None)
        with patch.object(self.agent, "store", measured):
            yield statements

    @staticmethod
    def memory_reads(statements):
        return [sql for sql in statements if " FROM memories WHERE id" in sql]

    def test_selected_input_batches_creation_and_runtime_without_changing_prompt(self):
        texts = [f"Build package {i:03d} 測定 completed." for i in range(160)]
        keys = [self.agent.remember(line) for line in texts]
        self.agent.remember("Unselected private evidence must not enter the input.")
        for count in (0, 1, 160):
            with self.subTest(count=count):
                ordered = keys[:count][::-1]
                selected = [*ordered, *ordered[:1]]
                with self.reads() as creation:
                    goal = self.agent.goal("Which package completed?", text="Build summary.",
                                           memories=selected)
                self.assertEqual(len(self.memory_reads(creation)), int(bool(count)))
                with self.agent.store() as db:
                    row = db.execute("SELECT memories FROM goals WHERE id=?", (goal,)).fetchone()
                    self.assertEqual(json.loads(row["memories"]), ordered)
                with self.reads() as execution, patch.object(
                        agent_models, "complete", wraps=agent_models.complete) as model:
                    result = self.agent.run(goal=goal, route="local:extractive")
                self.assertEqual(result["state"], "completed")
                self.assertEqual(len(self.memory_reads(execution)), int(bool(count)))
                model.assert_called_once()
                self.assertEqual(model.call_args.args[1], "\n".join(
                    ["Which package completed?", "Build summary.", *texts[:count][::-1]]))
                with patch.object(agent_models, "complete", side_effect=AssertionError("No replay.")):
                    self.assertEqual(self.agent.run(goal=goal)["text"], result["text"])

    def test_selection_failures_keep_original_order_and_roll_back(self):
        valid = self.agent.remember("A present note.")
        with self.agent.store() as db:
            before = db.execute("SELECT count(*) FROM goals").fetchone()[0]
        for selected, message in (
                (["missing", "invalid space"], "Choose a memory from this agent."),
                (["invalid space", "missing"], "Use a short, stable agent or operation ID."),
                ([valid, "missing", valid], "Choose a memory from this agent.")):
            with self.subTest(selected=selected), self.reads() as statements:
                with self.assertRaisesRegex(ValueError, message):
                    self.agent.goal("Check", text="Evidence.", memories=selected)
                self.assertFalse(any("invalid space" in sql for sql in self.memory_reads(statements)))
        notes = [self.agent.remember(chr(65 + i) * 11000) for i in range(6)]
        with self.assertRaisesRegex(ValueError, "Use plain text within the size limit"):
            self.agent.goal("Check", text="Evidence.", memories=notes)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM goals").fetchone()[0], before)

    def test_missing_runtime_note_never_dispatches_and_summary_stays_separate(self):
        note = self.agent.remember("An explicitly selected private note.")
        goal = self.agent.goal("Check", text="Input.", memories=[note])
        with self.agent.store(write=True) as db:
            db.execute("DELETE FROM memories WHERE id=?", (note,))
        with patch.object(agent_models, "complete", side_effect=AssertionError("No dispatch.")):
            with self.assertRaisesRegex(ValueError, "A selected memory is missing."):
                self.agent.run(goal=goal)
        with self.agent.store(write=True) as db:
            self.assertEqual(tuple(db.execute("SELECT lease,deadline FROM goals WHERE id=?", (goal,)).fetchone()),
                             ("", 0))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 0)
            # The summary driver uses only the committed tool observation,
            # never the original private note (even when that note is missing).
            db.execute("INSERT INTO checkpoints(goal,step,phase,value,receipt,recorded) VALUES(?,0,'tool',?,'{}',1)",
                       (goal, json.dumps("Verified tool result.")))
            db.execute("UPDATE goals SET phase='summarize',step=1 WHERE id=?", (goal,))
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            statements = []
            db.set_trace_callback(statements.append)
            try:
                self.assertEqual(agent_local._prompt(db, row), "Check\nVerified tool result.")
            finally:
                db.set_trace_callback(None)
            self.assertEqual(self.memory_reads(statements), [])
