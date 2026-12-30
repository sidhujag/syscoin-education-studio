"""Current private reflection cards on an isolated worker, without model or Studio calls."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from studio import agent_memory as memory, agent_recall
from studio.agent import Agent


class RecentReflections(TestCase):
    def setUp(self):
        path = Path(self.enterContext(TemporaryDirectory())) / "worker"
        self.worker = Agent.create(path, "Rowan")
        self.note = self.worker.remember("The release window is Friday.")
        self.db = self.enterContext(self.worker.store(write=True))
        self.assertEqual(memory.recent_reflections(self.db), ())
        memory.configure(self.db, enabled=True)
        self.pin = agent_recall.record_pin(self.db, self.note)
        self.assertTrue(self.pin)

    def save(self, key, at, *, scope="personal", **changes):
        draft = dict(topic="Schedule", insight=key, summary="", importance=1,
                     origins=dict(local_records={self.note:self.pin}), parents=[])
        memory._remember(self.db, key, scope, draft | changes, at)

    def test_creation_order_exclusion_and_owner_scope(self):
        self.save("early", 1)
        self.save("first", 4)
        self.save("second", 4)
        self.save("late-import", 2, used=["early"])
        self.save("pointer", 5, insight="")
        # Current learning is actor-local. Simulate the historical stored scope.
        self.save("private-reply", 6, origins=dict(events={"3":"stamp"}))
        self.db.execute("UPDATE agent_insights SET scope='owner:seat' WHERE id='private-reply'")
        before = self.db.total_changes
        cards = memory.recent_reflections(self.db)
        self.assertEqual([card["key"] for card in cards], ["second", "first"])
        self.assertEqual([card["key"] for card in memory.recent_reflections(
            self.db, exclude=["reflection:second"])], ["first", "late-import"])
        self.assertEqual(self.db.total_changes, before)
        self.assertIsNotNone(memory.open_reflection(self.db, "reflection:pointer"))
        memory.configure(self.db, enabled=False)
        self.assertEqual(memory.recent_reflections(self.db), ())

    def test_compaction_uses_authored_summary_until_only_pointer_remains(self):
        summary = "Friday agreed. Who will check the final build?"
        self.save("release", 0, insight=summary + " Check the reports." * 8, summary=summary)
        interval = memory.INTERVALS[1] * memory.DAY
        memory.compact(self.db, interval)
        card, = memory.recent_reflections(self.db)
        self.assertEqual(card["view"]["thought"], summary)
        memory.compact(self.db, 2 * interval)
        self.assertEqual(memory.recent_reflections(self.db), ())
        self.assertIn(dict(id=self.note, relation="source"),
                      memory.open_reflection(self.db, card["view"]["source_id"])["links"])

    def test_revision_keeps_original_link_and_rechecks_evidence(self):
        self.save("initial", 1, aspect="view")
        self.save("revised", 2, aspect="question", parents=["initial"], replaces="initial")
        card, = memory.recent_reflections(self.db)
        view = card["view"]
        self.assertEqual((view["source_id"], view["audience"], view["recalled_provenance"]),
                         ("reflection:revised", "agent_private", ["note", "reflection"]))
        self.assertNotIn("origins", view)
        self.assertTrue(agent_recall.record_pin(self.db, view["source_id"]))
        original = memory.open_reflection(self.db, "reflection:initial")
        self.assertTrue(original["revised"])
        self.assertIn(dict(id=original["id"], relation="parent"),
                      memory.open_reflection(self.db, view["source_id"])["links"])
        self.db.execute("UPDATE memories SET text=? WHERE id=?", ("Moved to Tuesday.", self.note))
        self.assertIsNone(agent_recall.record_pin(self.db, view["source_id"]))
        self.assertEqual(memory.recent_reflections(self.db), ())
