"""Current lane continuations survive an unrelated committed or rolled-back burst."""
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch

from scripts import bench_team_board as bench
from studio import org_store, org_team_board
from tests.borrowed_fixture import setup_fixture


class TeamBoardScale(TestCase):
    def test_standalone_measurement_reports_cleanup_failure_after_partial_setup(self):
        def fail_cleanup():
            raise RuntimeError("cleanup failed")

        def partial(team):
            team.addCleanup(fail_cleanup)
            raise ValueError("setup stopped")

        for measure in (bench.run, bench.run_dense):
            with self.subTest(measure=measure.__name__), patch.object(bench.Placement, "setUp", partial):
                with self.assertRaisesRegex(RuntimeError, "cleanup failed") as error:
                    measure(10, samples=2)
                self.assertIsInstance(error.exception.__context__, ValueError)

    def test_dense_owner_http_keeps_all_reports_on_exact_task(self):
        result = bench.run_dense(1000, samples=0)
        self.assertEqual(result["worklog_commitments"], 1000)
        self.assertLess(result["overview"]["body_bytes"], 32 * 1024)
        self.assertLess(result["continuation"]["body_bytes"], 32 * 1024)

    def test_tied_pages_and_competing_progress(self):
        team = setup_fixture(self, bench.Placement())
        day = (team.now // bench.DAY + 2) * bench.DAY
        tasks = bench.seed(team, bench.roster(team, 100), day)
        initial = bench.snapshot(team, day)
        bench.archive(team, tasks["done"][0][0], 1100, day-1)
        self.assertEqual(bench.snapshot(team, day), initial)
        # The older approvals span two peer batches when their day is selected.
        with org_store.database(team.path) as db:
            previous = org_team_board.read(db, day+1, day_start=day-bench.DAY, day_end=day)
        self.assertEqual({lane["id"]: lane["count"] for lane in previous["lanes"]},
                         dict(ready=20, working=20, attention=20, review=20, done=1100))
        # Three overview cards, twelve on continuation, five at the tail.
        self.assertEqual(bench.pages(team, day, tasks, initial)["latency"]["n"], 10)
        cursor = next(lane["before"] for lane in initial["lanes"] if lane["id"] == "ready")
        ready = bench.snapshot(team, day, lane="ready", before=cursor)
        # A single quiet refresh of all visible lanes visits the authorized
        # set once, with the same results as five independent continuations.
        visible = {lane["id"]:lane["before"] for lane in initial["lanes"]}
        with patch.object(org_team_board, "_peers", wraps=org_team_board._peers) as peers:
            combined = bench.snapshot(team, day, expanded=visible)
            peers.assert_called_once()
        self.assertEqual(combined["lanes"], initial["lanes"])
        for name, before in visible.items():
            separate = bench.snapshot(team, day, lane=name, before=before)
            self.assertEqual(dict(id=name, **combined["expanded"][name]), separate["lanes"][0])
            self.assertEqual({k:combined["names"][k] for k in separate["names"]}, separate["names"])
        revision = team.path.revision()

        def report(*, interrupt=False):
            with team.db() as db:
                bench.update(db, tasks["working"], day+1, 1)
                if interrupt:
                    raise InterruptedError("Interrupted before commit")

        with self.assertRaises(InterruptedError):
            report(interrupt=True)
        self.assertEqual(team.path.revision(), revision)
        self.assertEqual(bench.snapshot(team, day), initial)

        with ThreadPoolExecutor(max_workers=1) as worker, org_store.database(team.path) as db:
            self.assertEqual(bench.read(db, day), initial)
            worker.submit(report).result(timeout=30)
            self.assertEqual(bench.read(db, day), initial)
            self.assertEqual(bench.read(db, day, expanded=visible), combined)
        self.assertEqual(team.path.revision(), revision+1)
        refreshed = bench.snapshot(team, day)
        self.assertEqual({lane["id"]: lane["count"] for lane in refreshed["lanes"]},
                         dict(ready=20, working=0, attention=40, review=20, done=20))
        self.assertEqual(bench.snapshot(team, day, lane="ready", before=cursor), ready)
        after = bench.snapshot(team, day, expanded=visible)
        self.assertEqual(after["expanded"]["working"]["items"], [])
        self.assertEqual(after["expanded"]["ready"], combined["expanded"]["ready"])
