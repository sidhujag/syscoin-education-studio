"""Current local excerpt rendering must not copy every unconsumed sentence tail."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_recall, client_terms
from studio.agent import Agent


class LocalExcerpt(TestCase):
    def _excerpt(self, postgres=False):
        root = Path(self.enterContext(TemporaryDirectory()))
        if postgres:
            from studio.agent_postgres import Postgres
            from tests.pg_fixture import pg_pool
            path = Postgres(self.enterContext(pg_pool()), "worker", os.urandom(32))
        else:
            path = root / "worker"
        agent = Agent.create(path, "Local sentence worker")
        # A real supported multilingual note with a long, dense single line.
        source = "Target. " + "Café. " * 1300 + "Done."
        ids = [agent.remember(source) for _ in range(8)]
        # The first sentence matches the query. Keep the following complete
        # sentences up to the existing UTF-8 field limit, never clip bytes.
        extra = " Café."
        expected = "Target." + extra * ((1000 - len("Target.".encode())) // len(extra.encode()))
        copied = 0

        class Counted(str):
            def __getitem__(self, key):
                nonlocal copied
                value = super().__getitem__(key)
                if isinstance(key, slice):
                    copied += len(value)
                return value

        split = client_terms._sentences
        with patch.object(client_terms, "_sentences", lambda text: split(Counted(text))):
            page = Agent(path).history("target", limit=6)["personal"]
        self.assertEqual([row["id"] for row in page["items"]], list(reversed(ids))[:6])
        self.assertTrue(all(row["text"] == expected and row["excerpt"] for row in page["items"]))
        self.assertTrue(page["truncated"])
        self.assertTrue(page["cursor"])
        self.assertLessEqual(copied, len(source) * len(ids))

        # Preserve exact pinned excerpt recovery independently of the live
        # inventory; this read still uses the existing source and view pins.
        selector = dict(query="target", cursor="", open=[])
        with agent.store() as db:
            db.execute("PRAGMA query_only=ON")
            selected, pin = agent_recall.capture_page(db, agent, selector)
            self.assertEqual(selected, page)
            self.assertEqual(agent_recall.restore_page(db, agent, selector, pin), page)

    def test_dense_local_excerpt(self):
        self._excerpt()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
    def test_dense_local_excerpt_postgres(self):
        self._excerpt(postgres=True)
