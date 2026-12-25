"""The local current pin inventory must not scan other studies' check receipts."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_peer_tools as methods, agent_peer_work as work
from studio import agent_peers, agent_store, agent_wasm
from tests.peer_workspace import peer_workspace
from tests.test_agent_peer_tools import echo
from tests.test_agent_tools import module
from tests.test_peer_records import need, recipe


_INDEX = "agent_peer_tool_pins"


def _installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name=?", (_INDEX,)).fetchone())


def _work(db, study):
    ticks = 0
    def progress():
        nonlocal ticks
        ticks += 1
    db.set_progress_handler(progress, 100)
    try:
        return study._pins(db), ticks
    finally:
        db.set_progress_handler(None, 0)


class CurrentPins(TestCase):
    def exercise(self, postgres):
        with peer_workspace(postgres=postgres) as team:
            packets = []
            def transport(packet):
                packets.append(packet)
                return team.transport(packet)

            maker = agent_peers.Client(team.reopen(0), transport)
            agent = team.reopen(1)
            grant = maker.sync()["grant"]
            root = maker.publish(need(audience="team"), grant=grant, operation="pin-root")["id"]
            method = echo()
            def named(i):
                return dict(method, name=f"Copy helper {i}", source=module(
                    f"(drop (i32.const {i})) (memory.copy (i32.const 32768) "
                    "(i32.const 0) (local.get 0)) (local.get 0)"))

            def publish(artifact, op):
                return maker.publish(dict(recipe(root), format="tool", title=artifact["name"], artifact=artifact),
                                     grant=grant, operation=op)["id"]

            first, second = publish(method, "pin-first"), publish(named(1200), "pin-second")
            cells = [dict(input=f"Check {i}", output=f"Check {i}") for i in range(2)]
            work.approve(agent, operation="pins", objective=team.goal, topic="Build checks", calls=0, batches=2,
                         cases=[dict(input="New example", output="New example")], checks=cells,
                         share=True, transport=transport)

            def current():
                with agent.store() as db:
                    study = work.Study(agent, work._row(db, "pins"),
                                       db.execute("SELECT epoch FROM person").fetchone()[0], transport)
                study.snapshot()
                return study

            # Mock only the deterministic test runner, not the fetch, local
            # receipt, placement, study checkpoint or signed board operation.
            def copy(source, contract, inputs, **options):
                return dict(cases=[dict(value=v, fuel=1) for v in inputs],
                            module_sha256=agent_store.digest(source), elapsed_ns=1)

            with patch.object(agent_wasm, "run", side_effect=copy) as runner:
                study = current()
                self.assertEqual(study.consider(study.public[first], 0), "ready")
                self.assertEqual(runner.call_count, 1)
                self.assertEqual(current().send(), "ready")
                study = current()
                packets.clear()
                self.assertEqual(study.checked(), {first})
                self.assertEqual(packets, [])
                with agent.store(write=True) as db:
                    self.assertTrue(_installed(db))
                    original, small = _work(db, study)
                    # Retained checks and subsequent suspensions are genuine
                    # local operations under earlier, unrelated objectives.
                    for i in range(1000):
                        artifact = named(i)
                        options = dict(objective=f"Prior study {i}", now=team.now)
                        methods.evaluate(db, agent.actor, artifact, cells, pin=True,
                                         request_id=f"old-check-{i}", **options)
                        methods.suspend(db, agent.actor, artifact, reason="Retired after testing.",
                                        request_id=f"old-stop-{i}", **options)
                    db.execute("DROP INDEX " + _INDEX)
                    db.execute("ANALYZE")

                # An older persisted store can still read and replay the
                # existing exact receipt without migrating or executing.
                study = current()
                packets.clear()
                self.assertEqual(study.checked(), {first})
                self.assertEqual(packets, [])
                with agent.store(write=True) as db:
                    before = runner.call_count
                    methods.evaluate(db, agent.actor, method, cells, objective=study.goal, pin=True,
                                     request_id=study._id("check", first), now=team.now)
                    self.assertEqual(runner.call_count, before)
                    changes = db.total_changes
                    legacy, legacy_work = _work(db, study)
                    self.assertEqual(db.total_changes, changes)
                    self.assertFalse(_installed(db))
                    self.assertEqual(agent_store.encode(legacy), agent_store.encode(original))

                # Process loss after the new validation but before its study
                # checkpoint rolls the receipt and index installation back.
                def crash(db, *args, **kwargs):
                    self.assertTrue(_installed(db))
                    raise RuntimeError("Lost the local transaction")
                study = current()
                with patch.object(study, "save", side_effect=crash):
                    with self.assertRaisesRegex(RuntimeError, "Lost the local transaction"):
                        study.consider(study.public[second], 0)
                with agent.store() as db:
                    self.assertFalse(_installed(db))
                    self.assertEqual(study._pins(db), original)

                study = current()
                self.assertEqual(study.consider(study.public[second], 0), "ready")
                with agent.store() as db:
                    self.assertTrue(_installed(db))
                self.assertEqual(current().send(), "ready")
                study = current()
                packets.clear()
                self.assertEqual(study.checked(), {first, second})
                self.assertEqual(packets, [])
                with agent.store(write=True) as db:
                    current_pins, stale = _work(db, study)
                    db.execute("ANALYZE")
                    mature_pins, mature = _work(db, study)
                    self.assertEqual(agent_store.encode(mature_pins), agent_store.encode(current_pins))
                    # Exact same data and receipt checks with the legacy
                    # natural plan. Roll back this test-only schema change.
                    db.execute("SAVEPOINT legacy")
                    db.execute("DROP INDEX " + _INDEX)
                    old_pins, old_work = _work(db, study)
                    db.execute("ROLLBACK TO legacy")
                    db.execute("RELEASE legacy")
                    self.assertEqual(agent_store.encode(old_pins), agent_store.encode(current_pins))
                    self.assertLess(max(stale, mature), small + 35)
                    self.assertGreater(min(old_work, legacy_work), 2 * max(stale, mature))

                    # A later genuine suspension does not reinstall the
                    # index or let the old signed pass revive this check.
                    trace = []
                    db.set_trace_callback(trace.append)
                    try:
                        methods.suspend(db, agent.actor, method, objective=study.goal, now=team.now,
                                        request_id="pin-retired", reason="Retired.")
                    finally:
                        db.set_trace_callback(None)
                    self.assertFalse(any("CREATE INDEX" in sql for sql in trace))
                study = current()
                packets.clear()
                self.assertEqual(study.checked(), {second})
                self.assertEqual(packets, [])
            team.service.swarm.org_api_request.assert_not_called()

    def test_current_pins_skip_prior_study_receipts(self):
        self.exercise(False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
    def test_current_pins_skip_prior_study_receipts_postgres(self):
        self.exercise(True)
