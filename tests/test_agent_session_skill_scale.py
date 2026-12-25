"""Current personal sessions recheck only their original pinned skill artifacts."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_session_skills as skills, agent_tools
from studio.agent import Agent
from tests.test_agent_session_skills import echo


class SkillSelection(TestCase):
    def _selection(self, postgres=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        if postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            path = Postgres(self.enterContext(pg_pool()), "worker", os.urandom(32))
        else:
            path = root / "worker"
        agent = Agent.create(path, "Local label worker")
        actor = agent.actor

        def author(i, *, purpose=None):
            proposal = echo(name=f"Label check {i:02d}", sample=f"Sample label {i}",
                            purpose=purpose or ("Compiler label" if i < 4 else "Other exercise"))
            result = agent.author(proposal, objective="Check practice label")
            self.assertTrue(result["ok"], result)
            return result

        for i in range(4):
            author(i)
        with agent.store() as db:
            pins = skills.snapshot(db, actor, brief="compiler label")
        self.assertEqual(len(pins), 4)

        def read(expected, items, ids):
            with Agent(path).store() as db:
                db.execute("PRAGMA query_only=ON")
                with patch.object(agent_tools, "_checked_version", wraps=agent_tools._checked_version) as validation:
                    self.assertIs(skills.current(db, actor, items), expected)
                checked = [c.args[0]["id"] for c in validation.call_args_list]
                self.assertEqual(len(checked), len(ids))
                self.assertCountEqual(checked, ids)

        original = [item["id"] for item in pins]
        read(True, pins, original)
        for i in range(4, 32):
            author(i)

        # The actual catalog still includes all relevant alternatives in the
        # same ranking, including zero-overlap entries, before taking sixteen.
        with Agent(path).store() as db:
            cards = agent_tools.discover(db, actor)
            self.assertEqual(len(cards), 32)
            words = skills._topics("compiler label")
            entries = [skills._entry(card, words) for card in cards]
            expected = sorted(entries, key=lambda item: -len(item["topics"]))[:16]
            catalog = skills.snapshot(db, actor, brief="compiler label")
            self.assertEqual(skills.encode(catalog), skills.encode(expected))
            self.assertEqual(catalog[:4], pins)

        read(True, pins, original)
        read(True, catalog, [item["id"] for item in catalog])
        read(False, pins + pins[:1], original)
        read(False, [dict(pins[0], description="Different label"), *pins[1:]], original)
        author(31, purpose="Revised unrelated exercise")
        read(True, pins, original)
        with agent.store(write=True) as db:
            agent_tools.withdraw(db, actor, pins[0]["id"], pins[0]["version"],
                                 now=1800000000, reason="Recheck the examples.")
            db.execute("ANALYZE")
        read(False, pins, original[1:])
        read(True, pins[1:], original[1:])

    def test_selected_private_inventory(self):
        self._selection()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_selected_private_inventory_postgres(self):
        self._selection(postgres=True)
