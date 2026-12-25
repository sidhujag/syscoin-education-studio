"""Init and restore print only their checked person record on both stores."""
from contextlib import contextmanager, nullcontext, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_cli, agent_cloud
from studio.agent import Agent


_PERSON = "SELECT actor,identity,name,paused,preferences FROM person"


class PersonChecks:
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        if self.postgres:
            from tests.pg_fixture import pg_pool
            self.fleet = agent_cloud.Fleet(self.enterContext(pg_pool()), os.urandom(32))
        else:
            self.fleet = None

    def location(self, name):
        return self.root/name if self.fleet is None else self.fleet.slot(name)

    def command(self, slot, *args, code=0):
        out, err = io.StringIO(), io.StringIO()
        trace = []
        original = Agent.store

        @contextmanager
        def traced(agent, write=False):
            with original(agent, write=write) as db:
                db.set_trace_callback(trace.append)
                try:
                    yield db
                finally:
                    db.set_trace_callback(None)

        backend = ["--db", str(self.location(slot))] if self.fleet is None else ["--cloud", slot]
        deployment = nullcontext() if self.fleet is None else patch.object(
            agent_cloud, "deployment", side_effect=lambda: nullcontext(self.fleet))
        with deployment, patch.object(Agent, "store", traced), redirect_stdout(out), redirect_stderr(err):
            self.assertEqual(agent_cli.main(Agent, [*backend, *args]), code, err.getvalue())
        # The ordinary store identity guard still runs; only trace statements
        # after its checked entry. No goal, tool, usage or memory enumeration.
        self.assertEqual(trace, [_PERSON] if code == 0 else [])
        stream = out if code == 0 else err
        self.assertEqual((err if code == 0 else out).getvalue(), "")
        return json.loads(stream.getvalue())

    def test_init_keeps_the_complete_person_output(self):
        who = self.command("new", "init", "Éducation worker", "--actor", "reader")
        agent = Agent(self.location("new"))
        self.assertEqual(who, agent.inspect()["person"])
        self.assertEqual(who, dict(actor="reader", identity=agent.identity, name="Éducation worker",
                                   paused=False, preferences={}))

    def test_restore_checks_archive_but_reads_no_other_snapshot_rows(self):
        source = Agent.create(self.location("source"), "Éducation worker", actor="reader")
        notes = [source.remember(f"Distinct synthetic observation {n}.") for n in range(30)]
        goal = source.goal("Which step failed?", text="Compile passed. Linking failed.")
        self.assertEqual(source.run(goal=goal, route="local:extractive")["state"], "completed")
        source.preferences(voice="calm", recall=3)
        source.pause()
        original = source.inspect()
        archive = self.root/"personal.json"
        source.export(archive)
        who = self.command("restored", "restore", str(archive))
        restored = Agent(self.location("restored")).inspect()
        self.assertEqual(who, original["person"])
        self.assertEqual(restored["person"], who)
        self.assertEqual(who["preferences"], dict(recall=3, voice="calm"))
        self.assertIs(who["paused"], True)
        self.assertEqual([row["id"] for row in restored["memories"]], notes)
        self.assertEqual(restored["goals"][0]["id"], goal)
        self.assertEqual(restored["goals"][0]["state"], "completed")
        self.assertEqual(restored["checkpoints"], original["checkpoints"])
        # A minimal success response must not weaken validation of the full
        # archive, including records not needed for the person projection.
        damaged = self.root/"damaged.json"
        envelope = json.loads(archive.read_text())
        envelope["data"]["memories"][0][1] = "Damaged note"
        damaged.write_text(json.dumps(envelope))
        failure = self.command("not-created", "restore", str(damaged), code=2)
        self.assertEqual(failure["state"], "error")
        if self.fleet is None:
            self.assertFalse(self.location("not-created").exists())
        else:
            with self.assertRaises(FileNotFoundError):
                Agent(self.location("not-created"))


class SQLitePerson(PersonChecks, TestCase):
    postgres = False


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use disposable loopback PostgreSQL")
class PostgresPerson(PersonChecks, TestCase):
    postgres = True
