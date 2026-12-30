"""Private work as a bounded answer projection of the existing history source."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_discovery, agent_inference, agent_local, agent_models, agent_recall, agent_store, agent_tools
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice
from tests.test_agent_personal_reflections import lesson
from tests.test_event_replay_scale import instruction_count


class WorkChecks:
    def setup_worker(self, path):
        self.a = Agent.create(path, "Worker")
        self.a.memory(enabled=True)
        self.clock = self.enterContext(patch.object(agent_local, "now", return_value=1_800_000_000))

    def finish(self, text="The package passed.", **options):
        key = self.a.goal("Which package passed?\nAnswer\nPrivate instructions.", text=text, **options)
        result = self.a.run(goal=key, route="local:extractive")
        self.assertEqual(result["state"], "completed")
        return key

    def test_authored_answers_require_current_placement_and_the_original_run(self):
        practice.seed_messages(self.a)
        with self.a.store(write=True) as db:
            agent_inference.grant(db, self.a.actor, route=practice.ROUTE, private=True, payer="own", calls=2)
        answer = "The package passed."
        goal = self.a.goal("Review the package.", text="Private supporting material.")
        response = dict(text=answer, reflection=lesson("", ""))
        with patch.object(agent_models, "complete", return_value=(agent_store.encode(response), (30, 8))):
            self.assertEqual(self.a.run(goal=goal, route=practice.ROUTE)["text"], answer)
        # Identical wording from an extractive receipt stays in explicit history.
        copied = self.finish(answer)
        with Agent(self.a.path).store(write=True) as db:
            (row, pin), = agent_recall.recent_work(db, authored=True)
            self.assertEqual((row["id"], row["text"]), (goal, answer))
            self.assertEqual(agent_recall.work_pin(db, goal, authored=True), pin)
            self.assertIsNone(agent_recall.work_pin(db, copied, authored=True))
            self.assertTrue(agent_recall.record_pin(db, copied))
            for statement, args in (
                ("UPDATE checkpoints SET receipt='invalid' WHERE goal=?", (goal,)),
                ("UPDATE agent_model_runs SET text='Changed.'", ()),
                ("UPDATE agent_model_runs SET request_id=request_id||'-other'", ()),
                ("UPDATE agent_model_steps SET goal='different' WHERE goal=?", (goal,)),
                ("UPDATE arrival_link SET reference='different'", ()),
                ("INSERT INTO selected VALUES('op','result',?,'d','w',1,'withdrawing','',1)", (goal,)),
            ):
                with self.subTest(statement=statement):
                    db.execute("SAVEPOINT change")
                    db.execute(statement, args)
                    self.assertFalse(agent_recall.recent_work(db, authored=True))
                    self.assertIsNone(agent_recall.work_pin(db, goal, authored=True))
                    db.execute("ROLLBACK TO change")
                    db.execute("RELEASE change")
                    self.assertEqual(agent_recall.work_pin(db, goal, authored=True), pin)

    def test_terminal_answer_only_order_and_exact_pins_after_restart(self):
        self.clock.return_value += 1
        first = self.finish()
        self.clock.return_value -= 1
        second = self.finish("Second package passed.")
        third = self.finish("Third package passed.")
        self.a.goal("Unfinished assignment.")
        with Agent(self.a.path).store() as db, patch.object(agent_models, "complete", side_effect=AssertionError):
            db.execute("PRAGMA query_only=ON")
            rows = agent_recall.recent_work(db, self.a, limit=3)
            self.assertEqual([r["id"] for r, _ in rows], [first, third, second])
            self.assertEqual(rows[0][0], dict(id=first, source="work", at=self.clock.return_value+1,
                                             audience="agent_private", text="The package passed."))
            for record, pin in rows:
                key = record["id"]
                raw, stamp = agent_recall.record_evidence(db, key)
                self.assertIn("Private instructions", raw["text"])
                self.assertEqual(pin, stamp)
                self.assertEqual(agent_recall.record_pin(db, key), pin)
                self.assertEqual(agent_recall.work_pin(db, key), pin)
            self.assertEqual(db.total_changes, 0)
            for limit in (0, True, -1, 129):
                with self.assertRaises(ValueError):
                    agent_recall.recent_work(db, limit=limit)

    def test_scope_and_opt_out_are_rechecked_separately_from_explicit_history(self):
        standalone = self.finish()
        practice.seed_messages(self.a)
        self.a.memory(enabled=False)
        unbound = self.finish()
        self.a.memory(enabled=True)
        current = self.finish()
        with self.a.store(write=True) as db:
            rows = agent_recall.recent_work(db, self.a)
            self.assertEqual([r["id"] for r, _ in rows], [current])
            self.assertIsNone(agent_recall.work_pin(db, standalone))
            self.assertIsNone(agent_recall.work_pin(db, unbound))
            self.assertTrue(agent_recall.record_pin(db, standalone))
            for other in (SimpleNamespace(identity="other", actor=self.a.actor),
                          SimpleNamespace(identity=self.a.identity, actor="other")):
                self.assertFalse(agent_recall.recent_work(db, other))
                self.assertIsNone(agent_recall.work_pin(db, current, other))
        self.a.memory(enabled=False)
        with self.a.store() as db:
            self.assertFalse(agent_recall.recent_work(db))
            self.assertIsNone(agent_recall.work_pin(db, current))
        self.a.memory(enabled=True)
        with self.a.store(write=True) as db:
            self.assertEqual(agent_recall.recent_work(db), rows)
            db.execute("UPDATE arrival_link SET reference='different'")
            self.assertFalse(agent_recall.recent_work(db))
            self.assertIsNone(agent_recall.work_pin(db, current))
            self.assertTrue(agent_recall.record_pin(db, current))

    def test_private_source_correction_and_withdrawal(self):
        goal = self.finish()
        with self.a.store(write=True) as db:
            pin = agent_recall.work_pin(db, goal)
            self.assertTrue(pin)
            db.execute("UPDATE goals SET brief='A correction.' WHERE id=?", (goal,))
            self.assertNotEqual(agent_recall.work_pin(db, goal), pin)
            for statement in (
                "UPDATE goals SET result='Uncheckpointed.' WHERE id=?",
                "UPDATE checkpoints SET value='invalid' WHERE goal=?",
                "UPDATE goals SET context='minimal' WHERE id=?",
                "UPDATE goals SET objective='password=x' WHERE id=?",
                "UPDATE goals SET state='held' WHERE id=?",
                "DELETE FROM originated WHERE goal=?",
                "INSERT INTO selected VALUES('op','result',?,'d','w',1,'withdrawing','',1)",
                "INSERT INTO agent_model_trials VALUES((SELECT actor FROM person),?,'check','case')",
            ):
                with self.subTest(statement=statement):
                    db.execute("SAVEPOINT change")
                    db.execute(statement, (goal,))
                    self.assertFalse(agent_recall.recent_work(db))
                    self.assertIsNone(agent_recall.work_pin(db, goal))
                    db.execute("ROLLBACK TO change")
                    db.execute("RELEASE change")
                    self.assertTrue(agent_recall.work_pin(db, goal))

    def test_automatic_selection_respects_ordinary_history_exclusions(self):
        own = self.finish(operation="local:retry")
        self.finish(operation="mail:pending")
        self.finish("password=x")
        reserved = self.finish()
        foreign = self.finish()
        with self.a.store(write=True) as db:
            agent_store.reserve_goal(db, reserved)
            agent_discovery._install(db)
            db.execute("INSERT INTO goal_collaboration VALUES(?,'other','actor',1,'[]',0)", (foreign,))
            self.assertEqual([r["id"] for r, _ in agent_recall.recent_work(db)], [own])

    def test_long_decision_uses_existing_excerpt_and_full_source_stamp(self):
        with self.a.store(write=True) as db:
            agent_inference.grant(db, self.a.actor, route=practice.ROUTE, private=True, payer="own", calls=2)
        goal = self.a.goal("Review the build.", text="Private brief.")
        answer = "Older observation. " * 100 + "Final result confirmed."
        with patch.object(agent_models, "complete", return_value=practice.response("answer", answer)):
            result = self.a.run(goal=goal, decide=True, route=practice.ROUTE)
            self.assertEqual(result["state"], "completed")
        with self.a.store() as db:
            (row, pin), = agent_recall.recent_work(db)
            self.assertTrue(row["excerpt"])
            self.assertNotIn("Private brief", row["text"])
            self.assertTrue(row["text"].endswith("Final result confirmed."))
            self.assertLessEqual(len(row["text"].encode()), agent_recall._FIELD)
            self.assertEqual(agent_recall.work_pin(db, goal), pin)
            self.assertIn(answer, agent_recall.exact_record(db, goal)["text"])
            self.assertEqual(agent_recall.recent_work(db, authored=True), [(row, pin)])

    def test_iterative_reconsideration_exposes_only_verified_terminal_result(self):
        _, practice_goal = practice.prepare(self.a)
        goal = practice.selected_goal(self.a, dict(query="Café", cursor="", open=[]))
        with self.a.store() as db:
            self.assertIsNone(agent_recall.work_pin(db, goal))
        with patch.object(agent_models, "complete", return_value=practice.response("answer", "The result is ready.")):
            self.assertEqual(self.a.run(goal=goal)["state"], "completed")
        with self.a.store(write=True) as db:
            step=db.execute("SELECT step FROM checkpoints WHERE goal=? AND phase='tool'",(practice_goal,)).fetchone()[0]
            observed=agent_recall.work_observation_id(practice_goal,step)
            rows = agent_recall.recent_work(db)
            self.assertEqual([(r["id"], r["text"]) for r, _ in rows],
                             [(goal, "The result is ready."), (observed, "stdio")])
            self.assertEqual(rows[1][0]["source_kind"],"tool_result")
            self.assertEqual(agent_recall.work_pin(db, goal), rows[0][1])
            self.assertTrue(agent_recall.work_pin(db,practice_goal))  # deliberately open the raw goal
            self.assertIsNone(agent_recall.work_pin(db,practice_goal,authored=True))
            self.assertEqual(agent_recall.recent_work(db, authored=True), rows)
            db.execute("UPDATE agent_model_runs SET text='Different.' WHERE text='The result is ready.'")
            self.assertIsNone(agent_recall.work_pin(db, goal))
            self.assertIsNone(agent_recall.work_pin(db, goal, authored=True))
            self.assertEqual(agent_recall.recent_work(db), rows[1:])
            tool, = db.execute("SELECT id,personal FROM agent_tools")
            agent_tools.withdraw(db, self.a.actor, *tool, now=self.clock.return_value, reason="Retired")
            self.assertIsNone(agent_recall.work_pin(db,practice_goal))
            self.assertEqual(agent_recall.recent_work(db),rows[1:])
            self.assertEqual(agent_recall.recent_work(db,authored=True),rows[1:])


class LocalWork(WorkChecks, TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Offline only.")))
        self.setup_worker(Path(self.enterContext(TemporaryDirectory())) / "worker")

    def test_legacy_store_stays_read_only_until_next_ordinary_write(self):
        goal = self.finish()
        with self.a.store(write=True) as db:
            before = agent_recall.recent_work(db)
            db.execute("DROP INDEX agent_selected_ref")
            db.execute("DROP INDEX agent_checkpoint_time")
            version = db.execute("PRAGMA schema_version").fetchone()[0]
        with self.a.store() as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(agent_recall.recent_work(db), before)
            self.assertEqual(agent_recall.work_pin(db, goal), before[0][1])
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0], version)
        with self.a.store(write=True) as db:
            self.assertEqual(db.execute("""SELECT count(*) FROM sqlite_master WHERE type='index'
                AND name IN ('agent_selected_ref','agent_checkpoint_time')""").fetchone()[0], 2)
            self.assertEqual(agent_recall.recent_work(db), before)

    def test_bounded_tail_and_exact_reopen_ignore_unrelated_history_and_tools(self):
        _, older = practice.prepare(self.a)
        with self.a.store() as db:
            pin = agent_recall.work_pin(db, older)
            step=db.execute("SELECT step FROM checkpoints WHERE goal=? AND phase='tool'",(older,)).fetchone()[0]
            observed=agent_recall.work_observation_id(older,step)
            observed_pin=agent_recall.work_pin(db,observed,authored=True)
        self.assertTrue(pin and observed_pin)
        with self.a.store(write=True) as db:
            agent_discovery._install(db)
            db.execute("CREATE TABLE reserved_goals(goal TEXT PRIMARY KEY REFERENCES goals(id))")
            db.execute("CREATE TABLE goal_operations(operation TEXT PRIMARY KEY,signature TEXT,goal TEXT UNIQUE)")
            def read():
                self.assertIsNone(agent_recall.work_pin(db, older, authored=True))
                actual=agent_recall.recent_work(db, limit=1, authored=True)
                self.assertTrue(all(r["id"]==observed and r["source_kind"]=="tool_result" for r,_ in actual))
                return (agent_recall.recent_work(db, limit=1), agent_recall.work_pin(db, older),
                        actual,agent_recall.work_pin(db,observed,authored=True))
            (first, original, current, observed_exact), small = instruction_count(db, read)
            self.assertEqual(original, pin)
            self.assertEqual(observed_exact,observed_pin)
            self.assertEqual([r["id"] for r,_ in current],[observed])
            ids = [f"archive-{i}" for i in range(6000)]
            db.executemany("""INSERT INTO goals(id,objective,brief,memories,context,tool,arguments,step,
                phase,state,reason,result,created) VALUES(?,'Archive','','[]','private','','null',1,
                'done','completed','','Ready.',1)""", ((key,) for key in ids))
            for table in ("originated", "reserved_goals"):
                db.executemany(f"INSERT INTO {table} VALUES(?)", ((key,) for key in ids))
            db.executemany("""INSERT INTO checkpoints VALUES(?,0,'answer','"Ready."','{}',1)""",
                           ((key,) for key in ids))
            db.executemany("INSERT INTO goal_operations VALUES(?,'signature',?)", ((key,key) for key in ids))
            db.executemany("INSERT INTO agent_model_steps VALUES(?,?,?,'answer','')",
                           ((self.a.actor,key,key) for key in ids))
            db.executemany("INSERT INTO goal_collaboration VALUES(?,'other','actor',1,'[]',0)",
                           ((key,) for key in ids))
            db.executemany("INSERT INTO selected VALUES(?,'result',?,'d','w',1,'withdrawn','',1)",
                           ((key,key) for key in ids))
            db.executemany("INSERT INTO agent_tools VALUES(?,?,?,1,0)", ((key,self.a.actor,key) for key in ids))
            db.executemany("""INSERT INTO agent_tool_versions(tool,version,parent,manifest,digest,origin,
                created,validation,state) VALUES(?,1,0,'{}','test','authored',0,'{}','private')""",
                           ((key,) for key in ids))
            db.execute("ANALYZE")
            (window, raw, authored, exact), large = instruction_count(db, read)
            self.assertEqual((window, raw,authored,exact), (first, pin,current,observed_pin))
            self.assertLess(large, small+100)
            db.execute("UPDATE checkpoints SET recorded=? WHERE recorded=1", (self.clock.return_value+1,))
            (window, raw, authored, exact), large = instruction_count(db, read)
            self.assertEqual((window,raw,authored,exact), ([],pin,[],observed_pin))
            self.assertLess(large, small+100)


class ManagedWork(WorkChecks, TestCase):
    def setUp(self):
        from tests.agent_fixture import operator_directory
        self.setup_worker(agent_store.Slot(operator_directory(self), "worker", os.urandom(32)))
