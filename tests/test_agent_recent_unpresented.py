"""Previously presented private sources don't consume a new ambient window."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_context, agent_inference, agent_local, agent_memory, agent_models, agent_recall, agent_reflection
from studio.agent import Agent


ROUTE = "llama:local-native"


class RecentUnpresented(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Stay offline.")))
        self.clock = self.enterContext(patch.object(agent_local, "now", return_value=1_800_000_000))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "worker", "Reader")
        self.agent.memory(enabled=True)
        self.seed = self.agent.remember("Original fictional evidence.")
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=ROUTE, private=True, calls=30, payer="own")

    def reflections(self, count):
        keys = []
        with self.agent.store(write=True) as db:
            pin = agent_recall.record_pin(db, self.seed, self.agent)
            for i in range(count):
                self.clock.return_value += 1
                key = f"lesson{i}"
                agent_memory._remember(db, key, "personal",
                    dict(topic=f"Finding {i}", insight=f"Distinct reflection {i}.", summary="", importance=1,
                         origins=dict(local_records={self.seed:pin}), parents=[]), self.clock.return_value)
                keys.append("reflection:" + key)
        return keys

    def work(self, count):
        keys = []
        for i in range(count):
            self.clock.return_value += 1
            goal = self.agent.goal(f"Review fictional source {i}", text="Private synthetic supporting brief.")
            with patch.object(agent_models, "complete",
                    return_value=(agent_models.NativeTurn(f"Verified distinct fictional result {i}."), (30,8))) as model:
                result = self.agent.run(goal=goal, route=ROUTE)
            self.assertEqual(result["state"], "completed")
            model.assert_called_once()
            keys.append(goal)
        return keys

    def check(self, source, presented, expected, *, more):
        current = Agent(self.agent.path)
        with current.store() as db:
            original = {key:agent_recall.record_pin(db,key,current) for key in expected}
            self.assertTrue(all(original.values()))
            db.execute("PRAGMA query_only=ON")
            rows, omitted = agent_context.recent(db,current,(source,),prompt_ids=presented)
            self.assertEqual([row["id"] for row in rows],expected)
            self.assertEqual(omitted,more)
            self.assertEqual({row["id"]:row["body_stamp"].stamp for row in rows},original)
            self.assertEqual({key:agent_recall.record_pin(db,key,current) for key in expected},original)
            self.assertNotIn("Private synthetic supporting brief",str([agent_context.payload(row) for row in rows]))
            self.assertEqual(db.total_changes,0)

    def test_exact_current_reminders_leave_room_for_other_eligible_reflections(self):
        keys = self.reflections(5)
        self.check("reflection", set(keys[-2:]), [keys[2],keys[1]], more=True)
        self.check("reflection", set(keys[-3:]), [keys[1],keys[0]], more=False)
        self.check("reflection", set(keys), [], more=False)

    def test_exact_already_presented_work_does_not_hide_older_authored_results(self):
        keys = self.work(10)
        self.check("work", set(keys[-4:]), list(reversed(keys[2:6])), more=True)
        self.check("work", set(keys[-8:]), [keys[1],keys[0]], more=False)
        self.check("work", set(keys), [], more=False)

    def test_next_cross_source_prompt_uses_other_private_results_with_no_duplicate(self):
        work = self.work(6)
        reflections = self.reflections(4)
        presented = set(work[-4:]+reflections[-2:])
        expected = set(work[:2]+reflections[:2])
        with self.agent.store() as db:
            records,pins,omitted = agent_reflection._recent(db,ROUTE,exclude=presented)
            self.assertEqual({row["id"] for row in records},expected)
            self.assertEqual(set(pins),expected)
            self.assertFalse(omitted)
            self.assertFalse(expected & presented)
            self.assertEqual(pins,{key:agent_recall.record_pin(db,key,self.agent) for key in expected})

    def test_same_second_thoughts_use_recorded_order_and_keep_recalled_sources(self):
        with self.agent.store(write=True) as db:
            pin = agent_recall.record_pin(db, self.seed, self.agent)
            # Opaque IDs deliberately sort in the opposite order to receipt time.
            for key in ("z", "a"):
                self.assertTrue(agent_memory._remember(db, key, "personal",
                    dict(topic="Booking", insight=f"Observation {key}.", summary="", importance=1,
                         origins=dict(local_records={self.seed:pin}), parents=[]), self.clock.return_value))
        current = Agent(self.agent.path)
        with current.store() as db:
            rows, partial = agent_context.recent(db, current, ("reflection",), limit=1)
            self.assertTrue(partial)
            self.assertEqual([row["id"] for row in rows], ["reflection:a"])
            records, pins, omitted = agent_reflection._recent(db, ROUTE)
            self.assertFalse(omitted)
            self.assertEqual([row["id"] for row in records], ["reflection:z", "reflection:a"])
            for row in records:
                exact = agent_recall.exact_record(db, row["id"], current)
                self.assertEqual(row.get("recalled_provenance"), exact["recalled_provenance"])
                self.assertEqual(pins[row["id"]], agent_recall.record_pin(db, row["id"], current))
                self.assertNotIn("Original fictional evidence.", str(row))
