"""Private capacity is a read-only diagnostic, never a retention decision."""
from contextlib import redirect_stdout
from io import StringIO
import json
from os import urandom
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio.agent import Agent, main
from studio.agent_store import Slot
from tests.agent_fixture import operator_directory


def check(test, status):
    test.assertEqual(set(status), {"allocated_bytes","reusable_bytes","used_bytes","limit_bytes","available_bytes"})
    test.assertTrue(all(type(v) is int and v>=0 for v in status.values()))
    test.assertEqual(status["used_bytes"]+status["reusable_bytes"], status["allocated_bytes"])
    test.assertEqual(status["used_bytes"]+status["available_bytes"],status["limit_bytes"])


class Capacity(TestCase):
    def test_local_cli_and_diagnostic_read_no_model_or_network(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"agent.db"
            a=Agent.create(path,"Ada")
            with patch("socket.socket.connect",side_effect=AssertionError("No network")):
                before=a.storage()
                check(self,before)
                self.assertEqual(a.inspect()["storage"],before)
                log=StringIO()
                with redirect_stdout(log):
                    self.assertEqual(main(["--db",str(path),"storage"]),0)
                self.assertEqual(json.loads(log.getvalue()),before)
                keys=[a.remember("Private source "+str(i)+" "+("words "*1900)) for i in range(12)]
                larger=a.storage()
                self.assertGreater(larger["used_bytes"],before["used_bytes"])
                self.assertEqual(len(a.inspect()["memories"]),12)
                with a.store(write=True) as db:
                    db.executemany("DELETE FROM memories WHERE id=?",((key,) for key in keys))
                after=a.storage()
                check(self,after)
                self.assertLess(after["used_bytes"],larger["used_bytes"])

    def test_managed_capacity_is_sqlite_capacity_and_read_does_not_change_file(self):
        store = Slot(operator_directory(self), "capacity-test", urandom(32))
        a = Agent.create(store, "Ada")
        base = a.storage()
        check(self, base)
        with a.store() as db:
            page = db.execute("PRAGMA page_size").fetchone()[0]
            limit = db.execute("PRAGMA max_page_count").fetchone()[0]
        self.assertEqual(base["limit_bytes"], page * limit)
        with a.store(write=True) as db:
            db.execute("CREATE TABLE diagnostic_fixture(payload BLOB)")
            db.execute("INSERT INTO diagnostic_fixture VALUES(zeroblob(262144))")
        bigger=a.storage()
        self.assertGreaterEqual(bigger["used_bytes"]-base["used_bytes"],262144)
        prior = store.file.read_bytes()
        check(self, a.storage())
        self.assertEqual(a.inspect()["storage"], bigger)
        self.assertEqual(store.file.read_bytes(), prior)
        with a.store(write=True) as db:
            db.execute("DELETE FROM diagnostic_fixture")
        smaller=a.storage()
        self.assertLess(smaller["used_bytes"],bigger["used_bytes"])
        self.assertGreater(smaller["available_bytes"],bigger["available_bytes"])
