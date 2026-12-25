"""One exact retained-suite validation for a current typed private revision."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_authoring, agent_tools as tools, agent_wasm as wasm
from studio.agent import Agent
from tests.test_agent_tools import NOW, copy_tool
from tests.test_peer_revisions import GOAL, NAME, ECHO, NARROW, labels, program


class HistoryChecks:
    def setup_agent(self, location):
        self.agent = Agent.create(location, "Builder")
        self.actor = self.agent.actor

    def build(self, cases, key, *, source=ECHO, selected=None):
        with self.agent.store(write=True) as db:
            card, = tools.discover(db, self.actor)
            choices = SimpleNamespace(authoring="string", methods={"use:1": selected or card})
            return agent_authoring.build(db, self.actor, choices, "revise:1", program(cases, source),
                                         objective=GOAL, key=key, now=NOW)

    def test_current_private_revision_uses_one_verified_history(self):
        suites = [labels(*[f"Version {v} case {n}" for n in range(6)]) for v in range(1, 5)]
        suites[0][1] = labels("Zebra")[0]
        old_contract = dict(input="string", output="string")
        with self.agent.store(write=True) as db:
            for i, cases in enumerate(suites[:3], 1):
                old = tools.author(db, self.actor, dict(copy_tool(), name=NAME, tests=cases),
                                   objective=GOAL, request_id=f"version-{i}", now=NOW)
                self.assertTrue(old["ok"], old)
            previous = tools._history(db, old["id"], old["version"], old_contract, NOW)
            saved, = tools.discover(db, self.actor)
        # One known input is replayed in the submission and still belongs
        # to the complete prior regression receipt, but counts once in output.
        examples = labels(suites[0][0]["input"], suites[3][0]["input"])
        with patch.object(tools, "_history", wraps=tools._history) as history, patch.object(wasm, "run", wraps=wasm.run) as guest:
            result = self.build(examples, "typed-revision")
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["version"], result["passed"], result["total"]), (4, 19, 19))
        self.assertEqual(result["regression"]["suite_sha256"], wasm.digest(previous))
        self.assertEqual([call.args[2] for call in guest.call_args_list],
            [[c["input"] for c in examples], *[[c["input"] for c in previous[i:i+6]] for i in range(0,len(previous),6)]])
        with self.agent.store() as db:
            active, = tools.discover(db, self.actor)
            self.assertEqual((active["version"], active["digest"]), (4, result["digest"]))
            receipt = json.loads(db.execute("SELECT result FROM agent_tool_runs WHERE ref=?",
                                            (result["usage_ref"],)).fetchone()[0])
            self.assertEqual((receipt["passed"],receipt["total"]), (2,2))
            self.assertEqual(receipt["regression"],result["regression"])
        self.assertEqual(history.call_count, 1)
        self.assertEqual(history.call_args.args[1:],(old["id"],old["version"],old_contract,NOW))

        # Fresh selected proof remains mandatory; neither a stale pin nor
        # contradictory previous labels may start a guest or create a receipt.
        with patch.object(wasm, "run", side_effect=AssertionError("Unexpected guest")):
            with self.assertRaises(ValueError):
                self.build(labels("Other", "Later"), "stale", selected=saved)
            with self.assertRaisesRegex(ValueError, "cannot silently change"):
                self.build([dict(input=examples[0]["input"],output="changed"),examples[1]], "bad-label")
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_versions").fetchone()[0],4)
        # An unavailable older manifest cannot be accepted from the earlier
        # checked suite. This new write transaction fails before any guest;
        # its synthetic corruption rolls back with the refused operation.
        with self.assertRaisesRegex(ValueError, "Tool version changed"), self.agent.store(write=True) as db, \
                patch.object(wasm, "run", side_effect=AssertionError("Unexpected guest")):
            original_digest = db.execute("SELECT digest FROM agent_tool_versions WHERE tool=? AND version=1",
                                         (old["id"],)).fetchone()[0]
            db.execute("UPDATE agent_tool_versions SET digest=? WHERE tool=? AND version=1",
                       ("0"*64,old["id"]))
            choices = SimpleNamespace(authoring="string",methods={"use:1":active})
            agent_authoring.build(db,self.actor,choices,"revise:1",program(labels("Two","Three")),
                                  objective=GOAL,key="corrupt",now=NOW)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT digest FROM agent_tool_versions WHERE tool=? AND version=1",
                                        (old["id"],)).fetchone()[0],original_digest)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_versions").fetchone()[0],4)

        # The fresh submission still runs first. A later historical failure
        # keeps the original active revision and exact receipt; retry no guest.
        with patch.object(tools,"_history",wraps=tools._history) as history:
            failed = self.build(labels("Two","Three"),"regression-fail",source=NARROW)
        self.assertFalse(failed["ok"],failed)
        self.assertEqual((failed["version"],failed["passed"],failed["total"]),(5,20,21))
        self.assertEqual(history.call_count,1)
        self.assertEqual((failed["regression"]["passed"],failed["regression"]["total"]),(18,19))
        with self.agent.store() as db:
            current, = tools.discover(db,self.actor)
            self.assertEqual(current,active)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_versions").fetchone()[0],5)
        with patch.object(wasm,"run",side_effect=AssertionError("Replayed guest")):
            self.assertEqual(self.build(labels("Two","Three"),"regression-fail",source=NARROW),failed)

        # Ordinary registry authors continue to build their own complete
        # verified history; no typed preflight survives into a later call.
        with self.agent.store(write=True) as db, patch.object(tools, "_history", wraps=tools._history) as history:
            ordinary = tools.author(db,self.actor,dict(copy_tool(),name=NAME,tests=labels("Other", "Later")),
                                    objective=GOAL,request_id="ordinary",now=NOW)
            self.assertTrue(ordinary["ok"],ordinary)
            self.assertEqual(history.call_count,1)


class SQLiteHistory(HistoryChecks, TestCase):
    def setUp(self):
        self.setup_agent(Path(self.enterContext(TemporaryDirectory()))/"personal")


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
class PostgresHistory(HistoryChecks, TestCase):
    def setUp(self):
        from studio import agent_cloud
        from tests.pg_fixture import pg_pool
        fleet = agent_cloud.Fleet(self.enterContext(pg_pool()), os.urandom(32))
        self.setup_agent(fleet.slot("personal"))
