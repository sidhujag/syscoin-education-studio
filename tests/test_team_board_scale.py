"""Current lane continuations survive an unrelated committed or rolled-back burst."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from unittest import TestCase
from unittest.mock import patch

from scripts import bench_team_board as bench
from studio import org_peers, org_store, org_team_board
from tests.borrowed_fixture import setup_fixture


class TeamBoardScale(TestCase):
    def test_short_histories_use_one_raw_read_and_overflow_includes_the_last_update(self):
        team = setup_fixture(self, bench.Placement())
        day = (team.now // bench.DAY + 2) * bench.DAY
        tasks = bench.seed(team, bench.roster(team, 5), day)
        target, = tasks["working"]
        key = f"peer:{target[0]}"

        def measure():
            with org_store.database(team.path) as db:
                read = db.execute
                counts = []

                def record(sql, *args, **kwargs):
                    rows = read(sql, *args, **kwargs)
                    if "org_peer_task_events" in sql:
                        counts.append(rows.rowcount)
                    return rows

                with patch.object(db, "execute", record):
                    result = bench.read(db, day)
            item, = [card for lane in result["lanes"] for card in lane["items"] if card["key"] == key]
            return counts, item["update"]

        # Five different histories, including a reviewed task with three receipts.
        self.assertEqual(measure(), ([10], "Checking."))
        with team.db() as db:
            for i in range(1, 6):
                bench.update(db, [target], day + i, i)
        self.assertEqual(measure(), ([15], "Round 5"))
        with team.db() as db:
            for i in range(6, 21):
                bench.update(db, [target], day + i, i)
        counts, text = measure()
        self.assertEqual(text, "Round 20")
        self.assertEqual(len(counts), 2)
        self.assertEqual(counts[0], 16)
        self.assertLess(sum(counts), 30)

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
        reads = []
        select = org_team_board._card_events

        def measured(board, roots):
            rows = select(board, roots)
            reads.append((len(roots), rows.rowcount))
            return rows

        with patch.object(org_team_board, "_card_events", measured):
            result = bench.run_dense(1000, samples=0)
        self.assertEqual(result["worklog_commitments"], 1000)
        self.assertLess(result["overview"]["body_bytes"], 32 * 1024)
        self.assertLess(result["continuation"]["body_bytes"], 32 * 1024)
        self.assertEqual([size for size, _ in reads], [27, 24])
        for size, rows in reads:
            self.assertLessEqual(rows, 3 * size)

    def test_dense_handoffs_replay_the_participants_without_every_unrelated_report(self):
        from studio import org_peer_access, org_peer_tasks

        team = setup_fixture(self, bench.Placement())
        day = (team.now // bench.DAY + 2) * bench.DAY
        members = bench.roster(team, 48, departments=True)
        tasks = bench.dense_tasks(team, members[:-2], day)
        keys = [int(ref.split(":")[1]) for ref in tasks["attention"]]
        sender, recipient, successor = members[1], members[-2], members[-1]

        def act(targets, actor, step, member=""):
            with team.db() as db:
                board = org_peers.Board(org_peer_access.Scope(db, day+5, actor), opportunities=targets)
                for key in targets:
                    task = org_peer_tasks.summary(board, key)
                    org_peer_tasks.apply(board, dict(target=key, step=step, member=member,
                        body="Check the remaining package.", stamp=task["stamp"]))

        select = org_team_board._card_events

        def measured(board, roots):
            rows = select(board, roots)
            self.assertLessEqual(rows.rowcount, 8 * len(roots))
            reports = Counter()
            for row in rows:
                if row["step"] == "update":
                    reports[row["target"], row["actor"]] += 1
                yield row
            self.assertLessEqual(max(reports.values()), 2)

        def full(board, roots):
            return board.scope.db.execute("""SELECT *, NULL AS workers FROM org_peer_task_events
                WHERE target=ANY(%s::bigint[]) ORDER BY id""", (roots,))

        def compare():
            with org_store.database(team.path) as db:
                with patch.object(org_team_board, "_card_events", measured):
                    first = bench.read(db, day)
                    cursor = next(row["before"] for row in first["lanes"] if row["id"] == "attention")
                    more = bench.read(db, day, lane="attention", before=cursor)
                with patch.object(org_team_board, "_card_events", full):
                    self.assertEqual(first, bench.read(db, day))
                    self.assertEqual(more, bench.read(db, day, lane="attention", before=cursor))

        # At the same timestamp a plain update carries the sender's blocker.
        # Only acceptance retires that sender and reveals the competing report.
        act(keys, sender, "transfer", recipient)
        act(keys, members[2], "update")
        for _ in range(8):
            act(keys, sender, "update")
        compare()
        act(keys[1:], recipient, "decline")
        act(keys[:1], recipient, "accept")
        compare()
        act(keys[:1], recipient, "transfer", successor)
        act(keys[:1], successor, "accept")
        act(keys[:1], successor, "submit")
        act(keys[:1], members[0], "approve", successor)
        compare()

        # Other people's handoffs do not change the sender's blocker.
        # Keep its source and the latest plain update, even across a tied report.
        target = keys[1:2]
        act(target, members[2], "transfer", successor)
        act(target, sender, "update")
        act(target, successor, "accept")
        act(target, members[3], "update")
        act(target, sender, "update")
        compare()

    def test_plain_and_handoff_cards_share_a_page_across_a_seat_change(self):
        from studio import org_peer_access, org_peer_tasks

        team = setup_fixture(self, bench.Placement())
        day = (team.now // bench.DAY + 2) * bench.DAY
        members = bench.roster(team, 24, departments=True)
        tasks = bench.dense_tasks(team, members[:-1], day)
        sender, recipient = members[1], members[-1]
        key = int(tasks["attention"][0].split(":")[1])

        def full(board, roots):
            return board.scope.db.execute("""SELECT *, NULL AS workers FROM org_peer_task_events
                WHERE target=ANY(%s::bigint[]) ORDER BY id""", (roots,))

        def compare():
            with org_store.database(team.path) as db:
                first = bench.read(db, day)
                before = next(lane["before"] for lane in first["lanes"] if lane["id"] == "attention")
                more = bench.read(db, day, expanded={"attention": before})
                with patch.object(org_team_board, "_card_events", full):
                    self.assertEqual(first, bench.read(db, day))
                    self.assertEqual(more, bench.read(db, day, expanded={"attention": before}))

        # The same person reports independently on the other dense roots.
        # Only this one needs the sender and recipient's exact history.
        for actor, step, member in ((sender, "transfer", recipient), (recipient, "accept", "")):
            with team.db() as db:
                board = org_peers.Board(org_peer_access.Scope(db, day+5, actor), opportunities=[key])
                task = org_peer_tasks.summary(board, key)
                org_peer_tasks.apply(board, dict(target=key, step=step, member=member,
                    body="Review the next build.", stamp=task["stamp"]))
            compare()
        with team.db() as db:
            db.execute("UPDATE org_members SET role='New reviewer' WHERE id=%s", (recipient,))
        compare()

    def test_dense_submissions_skip_unrelated_transfer_scans(self):
        import sys
        from studio import org_peer_access, org_peer_tasks
        team = setup_fixture(self, bench.Placement())
        day = (team.now // bench.DAY + 2) * bench.DAY
        members = bench.roster(team, 100, departments=True)
        with team.db() as db:
            scope = org_peer_access.Scope(db, day, "coordinator")
            key = org_peers.Board(scope).add(dict(kind="opportunity", title="Check every submission",
                body="Reproduce the build.", expected="Build logs."))["id"]
            seats = [scope.eligible_seat(member) for member in members]
            for step, at in (("volunteer", day), ("submit", day+1)):
                db.executemany(bench._INSERT, ((key, member, seat.key, seat.name, at, step, "Checked.", None)
                    for member, seat in zip(members, seats)))

        with org_store.database(team.path) as db:
            scope = org_peer_access.Scope(db, day+1, "owner", owner=True, read_only=True)
            board = org_peers.Board(scope, opportunities=[key], task_order=True)
            entry = board.records[key]
            expected, receipts, steps = entry["task"], dict(board.task_receipts), dict(board.task_steps)
            calls = visits = 0
            source = org_peer_tasks._project.__code__.co_filename

            def trace(frame, event, arg):
                nonlocal calls, visits
                if event == "call":
                    if frame.f_code.co_name != "cancel_transfer" or frame.f_code.co_filename != source:
                        return None
                    calls += 1
                    return trace
                if event == "line" and "item" in frame.f_locals and "member" in frame.f_locals:
                    # Observe actual loop-local reads, not wall time or line numbers.
                    visits += 1
                return trace

            prior = sys.gettrace()
            try:
                sys.settrace(trace)
                actual = org_peer_tasks._project(board, entry)
            finally:
                sys.settrace(prior)
            self.assertEqual(calls, len(members))
            self.assertEqual(visits, 0)
            self.assertEqual(actual, expected)
            self.assertEqual(board.task_receipts, receipts)
            self.assertEqual(board.task_steps, steps)
            self.assertEqual(len(actual["commitments"]), len(members))
            self.assertTrue(all(item["state"] == "submitted" for item in actual["commitments"]))

    def test_projection_matches_full_receipts_across_progress_and_seat_changes(self):
        team = setup_fixture(self, bench.Placement())
        day = (team.now // bench.DAY + 2) * bench.DAY
        members = bench.roster(team, 12, departments=True)
        tasks = bench.dense_tasks(team, members, day)
        target = int(tasks["attention"][-1].split(":")[1])

        def full(view, start, end, lane, add_tool=None):
            # Same owner, goal and completion day. The exact Work reader
            # always merges the whole timeline, regardless of page size.
            board = org_peers.Board(view._scope, task_order=True)
            if add_tool:
                for item in org_team_board._peer_tools(board, board.records, with_evidence=True):
                    add_tool(item)
            for entry in board.records.values():
                if entry["kind"] == "opportunity" and (item := org_team_board._peer(view, board, entry)):
                    yield item

        def compare():
            with org_store.database(team.path) as db:
                first = bench.read(db, day)
                cursor = next(row["before"] for row in first["lanes"] if row["id"] == "attention")
                options = [{}, dict(lane="attention", before=cursor), dict(expanded=dict(attention=cursor))]
                for args in options:
                    actual = bench.read(db, day, **args)
                    with patch.object(org_team_board, "_peers", full):
                        self.assertEqual(actual, bench.read(db, day, **args))

        compare()
        with team.db() as db:
            def add(member, at, step, progress=None):
                row = db.execute("""SELECT actor,seat,name FROM org_peer_task_events
                    WHERE target=%s AND actor=%s LIMIT 1""", (target, member)).fetchone()
                db.execute(bench._INSERT, (target, *row, at, step, "Same-second change", progress))

            # Plain updates inherit a blocker. A new commitment does not.
            add(members[1], day+5, "update")
            add(members[2], day+5, "decline")
            add(members[2], day+5, "volunteer")
            add(members[3], day+5, "update", bench.progress(False))
            add(members[4], day+5, "submit")
            add(members[5], day+5, "decline")
        compare()
        with team.db() as db:
            db.execute("UPDATE org_members SET role='Release reviewer' WHERE id=%s", (members[-2],))
        compare()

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
