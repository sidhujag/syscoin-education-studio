"""A local author proposal must describe one unambiguous checked artifact."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cli, agent_cloud, agent_tools, agent_wasm
from studio.agent import Agent
from tests.test_agent_tools import copy_tool


class AuthorChecks:
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        if self.postgres:
            from tests.pg_fixture import pg_pool
            self.fleet = agent_cloud.Fleet(self.enterContext(pg_pool()), os.urandom(32))
            location = self.fleet.slot("author")
            self.backend = ["--cloud", "author"]
        else:
            self.fleet = None
            location = self.root / "author"
            self.backend = ["--db", str(location)]
        self.agent = Agent.create(location, "Fixture author")
        self.proposal = dict(copy_tool(), name="fixture-copy", tests=[
            {"input": "first 𠮷", "output": "first 𠮷"}, {"input": "second", "output": "second"}])

    def command(self, raw, request):
        source = self.root / "proposal.json"
        source.write_text(raw, encoding="utf-8")
        out, err = StringIO(), StringIO()
        deployment = nullcontext() if self.fleet is None else patch.object(
            agent_cloud, "deployment", side_effect=lambda: nullcontext(self.fleet))
        with deployment, redirect_stdout(out), redirect_stderr(err):
            code = agent_cli.main(Agent, [*self.backend, "author", "--proposal", str(source),
                                         "--objective", "Copy an exhibit label", "--request-id", request])
        return code, json.loads(out.getvalue() or err.getvalue())

    def inventory(self):
        with self.agent.store() as db:
            versions = agent_tools.versions(db, self.agent.actor)
            receipts = (db.execute("SELECT count(*) FROM agent_tool_runs").fetchone()[0]
                        if agent_tools.installed(db) else 0)
            return versions, receipts

    def test_repeated_fields_do_not_replace_an_authored_expectation(self):
        raw = json.dumps(self.proposal, ensure_ascii=False)
        ambiguous = raw.replace('"output": "first 𠮷"',
                                '"output": "different expectation", "output": "first 𠮷"', 1)
        self.assertNotEqual(ambiguous, raw)
        with patch.object(agent_wasm, "run", wraps=agent_wasm.run) as launch:
            code, error = self.command(ambiguous, "exact-artifact")
            self.assertEqual((code, error), (2, {"state": "error", "reason": "Repeated JSON field."}))
            launch.assert_not_called()
            self.assertEqual(self.inventory(), ([], 0))

            code, accepted = self.command(raw, "exact-artifact")
            self.assertEqual((code, accepted["ok"], accepted["passed"]), (0, True, 2))
            launch.assert_called_once()
            versions, receipts = self.inventory()
            version, = versions
            self.assertEqual(receipts, 1)
            with self.agent.store() as db:
                manifest = agent_tools.publish(db, self.agent.actor, version["id"], version["version"])["manifest"]
            self.assertEqual(manifest["tests"], self.proposal["tests"])
            self.assertEqual(manifest["name"], self.proposal["name"])

            # A duplicate outer label is likewise ambiguous. Retrying the
            # unambiguous original remains idempotent with its exact receipt.
            duplicate = raw.replace('"name": "fixture-copy"',
                                    '"name": "other-copy", "name": "fixture-copy"', 1)
            self.assertNotEqual(duplicate, raw)
            code, error = self.command(duplicate, "second-artifact")
            self.assertEqual((code, error), (2, {"state": "error", "reason": "Repeated JSON field."}))
            self.assertEqual(self.inventory(), ([version], 1))
            self.assertEqual(self.command(raw, "exact-artifact"), (0, accepted))
            self.assertEqual(self.inventory(), ([version], 1))
            launch.assert_called_once()


class SQLiteAuthor(AuthorChecks, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable loopback PostgreSQL")
class PostgresAuthor(AuthorChecks, TestCase):
    postgres = True
