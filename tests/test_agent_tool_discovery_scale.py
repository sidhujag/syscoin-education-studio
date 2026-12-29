"""Current local tool selection must seek active pointers, not retired versions."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_decisions, agent_discovery, agent_inference, agent_models, agent_tools as tools, agent_wasm
from studio.agent import Agent
from tests.test_agent_tools import TRAIN, NOW, copy_tool, module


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

    def test_typed_discovery_encodes_each_eligible_input_kind_once(self):
        # Real sandboxed methods accepting the same locally held list, without
        # returning that potentially large list in their bounded output.
        code = module("""(if (result i32) (i32.eq (local.get 0) (i32.const 2))
          (then (memory.copy (i32.const 32768) (i32.const 40000) (i32.const 5)) (i32.const 5))
          (else (memory.copy (i32.const 32768) (i32.const 40005) (i32.const 4)) (i32.const 4)))""",
                      before='(data (i32.const 40000) "falsetrue")')
        ids = {}
        for i in range(6):
            name = f"Check labels {i}"
            result = self.agent.author(dict(name=name, purpose="Check whether a label list has entries.",
                contract=dict(input="strings", output="boolean"), source=code,
                tests=[dict(input=[], output=False), dict(input=["sample"], output=True)]),
                objective=name)
            self.assertTrue(result["ok"], result)
            ids[name] = result["id"]
        groups = {"strings": set(ids.values()), "string": {self.first["id"], self.other["id"]}}
        for kind, value in (("integer", 7), ("boolean", True)):
            result = self.agent.author(dict(copy_tool(), name=kind, contract=dict(input=kind, output=kind),
                tests=[dict(input=value, output=value)]), objective=kind)
            self.assertTrue(result["ok"], result)
            groups[kind] = {result["id"]}

        value = [f"Local label {i} " + "é"*108 for i in range(128)]
        self.assertGreater(len(agent_wasm.encode(value, "strings").encode()), 28000)
        goal = self.agent.goal("Check labels 0", tool="auto", args=value, exact=True)
        explicit = self.agent.goal("Check labels 0", tool=ids["Check labels 0"], args=value, exact=True)
        named = self.agent.goal("Check labels 0", tool="Check labels 0", args=value, exact=True)
        practice = self.agent.goal("fixture", examples=TRAIN, args="first{example}")
        route = "llama:typed-discovery"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=route, private=True, calls=2)

        with self.agent.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            cards = tools.discover(db, self.agent.actor)
            self.assertEqual(len(cards), 10)
            def rank(argument, expected, *, row=row, kinds=agent_wasm.TYPES):
                with patch.object(agent_wasm, "encode", wraps=agent_wasm.encode) as encode:
                    result = agent_discovery.rank(cards, row, argument, db=db, choosing=True)
                self.assertEqual({c["id"] for _, c in result}, expected)
                # One check of the exact current value per eligible input
                # kind, even when it rejects every method of that kind.
                self.assertCountEqual([call.args[1] for call in encode.call_args_list], kinds)
                return result
            ranked = rank(agent_discovery.argument(db, row), groups["strings"])
            self.assertEqual(ranked[0][1]["id"], ids["Check labels 0"])
            for argument, kind in (([], "strings"), ("example", "string"), (None, "string"),
                                   (False, "boolean"), (0, "integer"), (2**63-1, "integer")):
                with self.subTest(argument=argument):
                    rank(argument, groups[kind])
            for argument in ([""]*129, ["é"*16383], [7], 2**63, "é"*16385, {}):
                rank(argument, set())
            rank(["é"*16382], groups["strings"])
            rank("é"*16384, groups["string"])
            for selected, argument, expected, kinds in (
                    (explicit, value, {ids["Check labels 0"]}, ("strings",)),
                    (named, value, {ids["Check labels 0"]}, ("strings",)),
                    (practice, "first{example}", groups["string"], ("string",))):
                selected_row = db.execute("SELECT * FROM goals WHERE id=?", (selected,)).fetchone()
                rank(argument, expected, row=selected_row, kinds=kinds)

            offered = agent_decisions._offer(db, self.agent, row, route, None, True)
            self.assertEqual(list(offered.methods.values()), [c for _, c in ranked])
            self.assertNotIn(value[0], agent_decisions._prompt(row, offered))

        # Retain the actual isolated tool invocation and pin; a new argument
        # must not inherit the result of checking an earlier one.
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db, self.agent.actor, route)
        with patch.object(agent_models, "HTTPConnection", side_effect=AssertionError("No provider call")) as http:
            completed = Agent(self.agent.path).run(goal=goal, steps=3)
            self.assertEqual(completed["state"], "completed", completed)
            self.assertIs(json.loads(completed["text"]), True)
            self.assertEqual(completed["receipt"]["delivery"], "exact")
            held = self.agent.goal("Check labels 0", tool=ids["Check labels 0"], args="wrong type", exact=True)
            self.assertEqual(self.agent.run(goal=held)["state"], "help")
            self.agent.replan(held, tool=ids["Check labels 0"], args=[])
            completed = self.agent.run(goal=held, steps=3)
            self.assertEqual(completed["state"], "completed", completed)
            self.assertIs(json.loads(completed["text"]), False)
            http.assert_not_called()
        with self.agent.store() as db:
            for current in (goal, held):
                checkpoint = db.execute("SELECT receipt FROM checkpoints WHERE goal=? AND phase='tool'",
                                        (current,)).fetchone()
                self.assertEqual(json.loads(checkpoint["receipt"])["tool"], agent_discovery.pin(ranked[0][1]))

    def test_local_topic_discovery_only_checks_availability_for_matching_versions(self):
        ids = []
        for i in range(24):
            topic = "quartzneedle Café" if i == 0 else "pinebranch prioritytag" if i == 1 else "pinebranch"
            proposal = dict(copy_tool(), name=f"{topic} {i}", purpose=f"Echo {topic} list item",
                            tests=[dict(input="sample", output="sample")])
            receipt = self.agent.author(proposal, objective=f"Check {topic} {i}", request_id=f"topic-{i}")
            self.assertTrue(receipt["ok"], receipt)
            ids.append(receipt["id"])

        cold = Agent(self.agent.path)
        with cold.store() as db, patch.object(agent_wasm, "run", side_effect=AssertionError("No tool execution")):
            db.execute("PRAGMA query_only=ON")

            def read(query, reader_metadata=True, shared_only=False):
                statements = []
                db.set_trace_callback(statements.append)
                try:
                    with patch.object(tools, "_available", wraps=tools._available) as available:
                        cards = tools.discover(db, cold.actor, query, now=NOW,
                                               reader_metadata=reader_metadata, shared_only=shared_only)
                    return cards, [call.args[2]["id"] for call in available.call_args_list], len(statements)
                finally:
                    db.set_trace_callback(None)

            for reader_metadata in (True, False):
                all_cards, checked, full_sql = read("", reader_metadata)
                self.assertEqual(len(all_cards), 26)
                self.assertEqual(checked, [card["id"] for card in all_cards])
                one = [card for card in all_cards if card["id"] == ids[0]]
                dense = [card for card in all_cards if card["id"] in ids[1:]]
                ranked = sorted(dense, key=lambda card: card["id"] != ids[1])
                for query, expected in (("quartzneedle", one), ("CAFE\u0301", one), (ids[0], one),
                                        ("missingtopiczz", []), ("pinebranch", dense),
                                        ("pinebranch prioritytag", ranked)):
                    with self.subTest(query=query, reader_metadata=reader_metadata):
                        cards, checked, sql = read(query, reader_metadata)
                        self.assertEqual(cards, expected)
                        self.assertEqual(checked, [c["id"] for c in all_cards if c in expected])
                        self.assertLessEqual(sql + len(all_cards) - len(expected), full_sql)
                self.assertEqual(read("quartzneedle", reader_metadata, shared_only=True)[:2], ([], []))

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
