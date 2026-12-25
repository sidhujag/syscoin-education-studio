"""Current local tool selection must seek active pointers, not retired versions."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_discovery, agent_tools as tools
from studio.agent import Agent
from tests.test_agent_tools import TRAIN, NOW, copy_tool


class DiscoveryChecks:
    def setup_agent(self, location):
        self.agent = Agent.create(location, "Worker")
        self.first = self.agent.synthesize("fixture", TRAIN, objective="Extract a field", request_id="create")
        self.assertTrue(self.first["ok"], self.first)
        echo = dict(copy_tool(), tests=[dict(input="sample", output="sample")])
        self.other = self.agent.author(echo, objective="Echo a value", request_id="echo")
        self.assertTrue(self.other["ok"], self.other)
        self.goal = self.agent.goal("fixture", text="new first{example}!", tool="auto", args="first{example}")

    def read(self):
        cold = Agent(self.agent.path)
        with cold.store() as db:
            db.execute("PRAGMA query_only=ON")
            row = db.execute("SELECT * FROM goals WHERE id=?", (self.goal,)).fetchone()
            ticks = []
            db.set_progress_handler(lambda: ticks.append(1) or 0, 100)
            try:
                result = (
                    tools.discover(db, cold.actor),
                    tools.discover(db, cold.actor, "fixture"),
                    tools.discover(db, cold.actor, "unrelated-term"),
                    tools.discover(db, cold.actor, shared_only=True),
                    agent_discovery.ranked(db, cold.actor, row, "first{example}", agent=cold, choosing=True),
                )
            finally:
                db.set_progress_handler(None, 0)
            return result, len(ticks)

    def archive(self, count):
        with self.agent.store(write=True) as db:
            row = db.execute("SELECT * FROM agent_tool_versions WHERE tool=? AND version=?",
                             (self.first["id"], self.first["version"])).fetchone()
            # Actual active tool, with a synthetic history of failed later
            # revisions. The active pointer and its proof are unchanged.
            db.executemany("""INSERT INTO agent_tool_versions
                (tool,version,parent,manifest,digest,origin,created,validation,state)
                VALUES(?,?,?,?,?,?,?,?, 'failed')""",
                ((row["tool"], i, row["version"], row["manifest"], row["digest"], row["origin"],
                  row["created"]+i, '{"ok":false,"error":"Failed candidate","total":1,"passed":0}')
                 for i in range(row["version"]+1,row["version"]+count+1)))

    def test_current_discovery_and_goal_menu_do_not_scan_failed_revisions(self):
        small = self.read()
        self.assertEqual({c["id"] for c in small[0][0]}, {self.first["id"], self.other["id"]})
        self.assertEqual([c["id"] for c in small[0][1]], [self.first["id"]])
        self.assertEqual(small[0][2:4], ([], []))
        self.assertTrue(any(c["id"] == self.first["id"] for _, c in small[0][4]))
        self.archive(12000)
        large = self.read()
        self.assertEqual(large[0], small[0])
        self.assertLessEqual(large[1], small[1]+60)
        # An explicitly authorized real subsequent revision must be the new
        # active version. Failed siblings remain archived, not regressions.
        updated = self.agent.synthesize("fixture", TRAIN, objective="Extract a field", request_id="revised")
        self.assertTrue(updated["ok"], updated)
        self.assertEqual(updated["id"], self.first["id"])
        self.assertEqual(updated["version"], 12002)
        self.assertEqual(self.read()[0][1][0]["version"], updated["version"])
        with self.agent.store(write=True) as db:
            tools.withdraw(db, self.agent.actor, updated["id"], updated["version"], now=NOW,
                           reason="Keep the original verified implementation.")
            db.execute("ANALYZE")
        self.assertEqual(self.read()[0][1][0]["version"], self.first["version"])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_versions WHERE tool=?",
                                        (updated["id"],)).fetchone()[0], 12002)


class SQLiteDiscovery(DiscoveryChecks, TestCase):
    def setUp(self):
        self.setup_agent(Path(self.enterContext(TemporaryDirectory()))/"personal")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
class PostgresDiscovery(DiscoveryChecks, TestCase):
    def setUp(self):
        from studio import agent_cloud
        from tests.pg_fixture import pg_pool
        self.setup_agent(agent_cloud.Fleet(self.enterContext(pg_pool()), os.urandom(32)).slot("personal"))
