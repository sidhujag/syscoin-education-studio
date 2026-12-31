"""Agent-local history after a portable transfer, with a simulated assignment and no network."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_assignment, agent_inference, agent_initiative, agent_iterative
from studio import agent_local, agent_models, agent_recall, agent_store, client_expenses
from studio.agent import Agent
from tests.test_event_replay_scale import instruction_count


class TransferredWork(TestCase):
    def assigned(self, a):
        route = "llama:fixture"
        with a.store(write=True) as db:
            agent_inference.grant(db, a.actor, route=route, private=True, payer="work", calls=3)
            generation, = db.execute("SELECT generation FROM agent_model_grants WHERE route=?", (route,)).fetchone()
        a.continuation(dict(route=route, effort="low", steps=2, budget_micros=0))
        # A local private answer to one previously accepted task.
        cfg = dict(calls=3, allow_paid=False, objective="Review manifest", link=["room", "seat"],
                   goal=client_expenses.objective_id("Review manifest"), member="reader", grant="current")
        card = dict(id=1, task=dict(offers=dict(submit=[""])))
        run = dict(prompt=agent_store.encode(dict(team_only=True, records=[card])), key="choice",
                   stamps={"1": "source", "assignment": "accepted"}, route=route, effort="low", generation=generation)
        with a.store(write=True) as db:
            agent_initiative._save(db, "review", cfg)
            offer = agent_assignment.offer(db, a, cfg, dict(spent=0), run)
            goal = agent_iterative.create_local_goal(db, a, offer["config"], offer["objective"],
                                                      offer["operation"], brief=offer["brief"], reserved=True)
            db.execute("UPDATE peer_initiative SET run=?", (agent_store.encode(dict(run, work_offer=offer)),))
        answer = agent_models.NativeTurn("Manifest confirmed.")
        with patch.object(agent_models, "complete", return_value=(answer, (30, 8))):
            result = agent_local.run(a, goal=goal, route="", effort="", steps=1,
                                     selection=lambda db, row: agent_assignment.private_context(db, goal))
        self.assertEqual(result["state"], "completed")
        return goal

    def test_only_local_work_is_visited_after_transfer(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.object(agent_local, "now", return_value=1800000000))

        def finish(a):
            key = a.goal("Review manifest", text="Manifest verified.")
            self.assertEqual(a.run(goal=key, route="local:extractive")["state"], "completed")
            return key

        source = Agent.create(root/"source", "Reader")
        old = finish(source)

        def measure(name, transferred):
            archive = root/(name+".json")
            source.export(archive)
            a = Agent.restore(root/name, archive)
            with a.store() as db:
                self.assertEqual(db.execute("SELECT count(*) FROM checkpoints").fetchone()[0], transferred)
            a.memory(enabled=True)
            local = [finish(a) for _ in range(6)]
            assigned = self.assigned(a)
            a = Agent(a.path)
            with a.store() as db:
                db.execute("PRAGMA query_only=ON")

                def read(query="manifest", ids=(), cursor=""):
                    return agent_recall.model_page(db, a, dict(query=query, open=list(ids), cursor=cursor))

                def ordinary():
                    return agent_recall.page(db, "manifest", agent=a, limit=6)

                first, cost = instruction_count(db, read)
                plain, ordinary_cost = instruction_count(db, ordinary)
                exact, exact_cost = instruction_count(db, lambda: read("", (old, local[0], assigned)))
                self.assertEqual(first, plain)
                self.assertEqual([r["id"] for r in first["items"]], [assigned, *local[:0:-1]])
                last = read(cursor=first["cursor"])
                self.assertEqual([r["id"] for r in last["items"]], local[:1])
                self.assertFalse(last.get("cursor"))
                self.assertEqual([r["id"] for r in exact["items"]], [local[0], assigned])
                self.assertTrue(exact["items"][1]["assignment"])
                return cost, ordinary_cost, exact_cost

        small = measure("small", 1)
        for _ in range(127):
            finish(source)
        large = measure("large", 128)
        # Each tick counts 100 SQLite instructions. Allow minor variation
        # while ruling out a second pass over the transferred checkpoints.
        for kind, before, after in zip(("ranked", "ordinary", "exact"), small, large):
            with self.subTest(kind=kind):
                self.assertLessEqual(after, before + 10)
