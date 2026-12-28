"""Native work measured on the owner board's actual cursor and branch SELECTs."""
from unittest import TestCase
from unittest.mock import patch

from scripts import bench_team_board as bench
from studio import org_store
from tests.borrowed_fixture import setup_fixture
from tests.native_pg_fixture import native_workspace, reopen_workspace
from tests.native_pg_metrics import index_exists


_CURRENT = "org_peer_current_opportunity"
_CLOSED = "org_peer_closed_opportunity"
_ARCHIVE = 5000


def _evidence(team, at):
    """Attach a delivery and check to each approved or pending submission at this time."""
    with team.db() as db:
        db.execute("""WITH deliveries AS (
            INSERT INTO org_peer_entries
                (goal,actor,seat,name,created,kind,target,audience,circle,details,state,changed)
            SELECT r.goal,t.actor,t.seat,t.name,t.at,'contribution',t.target,r.audience,r.circle,
                '{"format":"recipe","title":"Build recipe","body":"Check the target.","source":"Guide"}',
                'active',t.at
            FROM org_peer_entries r JOIN org_peer_task_events t ON t.target=r.id
            WHERE t.at=%s AND t.step='submit' RETURNING *),
            approvals AS (
                UPDATE org_peer_task_events a SET through=d.id,output=d.id,submission=0
                FROM deliveries d WHERE a.target=d.target AND a.step='approve')
            INSERT INTO org_peer_entries
                (goal,actor,seat,name,created,kind,target,audience,circle,details,state,changed)
            SELECT r.goal,r.actor,r.seat,r.name,d.created,'evidence',d.id,r.audience,r.circle,
                json_build_object('title','Build review','body','Checked the recipe.',
                    'result','pass','receipt',lpad(to_hex(d.id),64,'0'),'sample',lpad(to_hex(r.id),64,'0')),
                'active',d.created FROM deliveries d JOIN org_peer_entries r ON r.id=d.target""", (at,))
        db.execute("ANALYZE org_peer_entries, org_peer_task_events")


def _read(team, day, **page):
    plans = {}
    with org_store.database(team.path) as db:
        execute, stream = db.execute, db.stream

        def explain(key, sql, params):
            if not sql.lstrip().startswith("SELECT "):
                raise AssertionError("Measure read-only board SELECTs only.")
            # DECLARE preserves the named cursor's startup-cost planning.
            prefix = "DECLARE measured CURSOR FOR " if key == "roots" else ""
            query = "EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON, TIMING OFF) " + prefix + sql
            plans.setdefault(key, []).append(execute(query, params).fetchone()[0][0]["Plan"])

        def observed_stream(sql, params=None):
            if "org_peer_entries" in sql:
                explain("roots", sql, params)
            return stream(sql, params)

        def observed_read(sql, params=None):
            if "org_peer_entries" in sql:
                # The exact relation/index discovery names the peer table in
                # a catalog predicate; it is not a second branch traversal.
                catalog = ("FROM pg_catalog.pg_class" in sql and
                           "relname IN ('org_peer_entries','org_peer_references')" in sql)
                explain("catalog" if catalog else "branches", sql, params)
            if "org_peer_task_events" in sql:
                explain("receipts", sql, params)
            return execute(sql, params)

        with patch.object(db, "stream", observed_stream), patch.object(db, "execute", observed_read):
            result = bench.read(db, day, **page)
    return result, plans


def _nodes(plan):
    yield plan
    for child in plan.get("Plans", ()):
        yield from _nodes(child)


def _work(plans):
    # Count original relation tuples, including dropped rows and rechecks,
    # plus actual execution buffers. A bitmap's index and heap aren't two rows.
    scans = [node for plan in plans for node in _nodes(plan)
             if node.get("Relation Name") in ("org_peer_entries", "org_peer_task_events")]
    visits = sum(node["Actual Loops"] * (node["Actual Rows"] + node.get("Rows Removed by Filter", 0)
                 + node.get("Rows Removed by Index Recheck", 0)) for node in scans)
    blocks = sum(plan.get(field, 0) for plan in plans for field in
                 ("Shared Hit Blocks", "Shared Read Blocks", "Temp Read Blocks", "Temp Written Blocks"))
    return visits, blocks


def _measure(team, day):
    overview, plans = _read(team, day)
    reads = {"overview": (overview, plans)}
    for lane in overview["lanes"]:
        if lane["id"] in ("ready", "done"):
            reads[lane["id"]] = _read(team, day, lane=lane["id"], before=lane["before"])
    return reads


def _fixture(team, members=100):
    day = (team.now // bench.DAY + 2) * bench.DAY
    tasks = bench.seed(team, bench.roster(team, members), day)
    _evidence(team, day)
    initial = _measure(team, day)
    bench.archive(team, tasks["done"][0][0], _ARCHIVE, day-1)
    _evidence(team, day-1)
    return initial, _measure(team, day), tasks


class BoardIndexes(TestCase):
    def setUp(self):
        self.team = setup_fixture(self, bench.Placement())

    def test_physical_work_tracks_current_branches_and_completion_day(self):
        team = self.team
        initial, archived, _ = _fixture(team)
        self.assertEqual(set(archived), {"overview", "ready", "done"})
        day = initial["overview"][0]["day_start"]
        with org_store.database(team.path) as db:
            self.assertEqual(dict(db.execute("""SELECT kind,count(*) FROM org_peer_entries
                WHERE created=%s GROUP BY kind""", (day-1,))),
                dict(opportunity=_ARCHIVE, contribution=_ARCHIVE, evidence=_ARCHIVE))
            previous = bench.read(db, day-bench.DAY)
        counts = {lane["id"]:lane["count"] for lane in previous["lanes"]}
        self.assertEqual(counts, dict(ready=20, working=20, attention=20, review=20, done=_ARCHIVE))
        for lane, roots, indexes in (("overview", 100, {_CURRENT, _CLOSED}),
                                     ("ready", 80, {_CURRENT}), ("done", 20, {_CLOSED})):
            with self.subTest(lane=lane):
                original, baseline = initial[lane]
                board, plans = archived[lane]
                self.assertEqual(original, board)
                self.assertTrue(all(item["count"] == 20 for item in board["lanes"]))
                # One cursor, one bounded catalog lookup, one complete set
                # of branches and one receipt read. Never replay per card.
                for reads in (baseline, plans):
                    self.assertEqual({key:len(value) for key,value in reads.items()},
                                     {"roots":1, "catalog":1, "branches":1, "receipts":1})
                    self.assertEqual(reads["roots"][0]["Actual Rows"], roots)
                    self.assertEqual(reads["catalog"][0]["Actual Rows"], 2)
                    self.assertEqual(_work(reads["catalog"])[0], 0)
                chosen = {node.get("Index Name") for node in _nodes(plans["roots"][0])}
                self.assertTrue(indexes <= chosen, chosen)
                # Both index-only and bitmap paths are valid. No old roots
                # should be scanned and discarded after looking them up.
                visits, blocks = _work(plans["roots"])
                self.assertEqual(visits, roots)
                self.assertLessEqual(blocks, max(64, _work(baseline["roots"])[1]))
                # Small initial tables may use sequential scans. Allow for
                # btree descent per current root, output, check and receipt.
                for key in ("branches", "receipts"):
                    # Charge the catalog lookup to branch work as before;
                    # classification must not loosen any physical threshold.
                    measured = plans[key] + (plans["catalog"] if key == "branches" else [])
                    small = baseline[key] + (baseline["catalog"] if key == "branches" else [])
                    visits, blocks = _work(measured)
                    self.assertLessEqual(visits, max(_work(small)[0], 6*roots))
                    self.assertLessEqual(blocks, 32*roots)

    def test_larger_root_cursor_still_seeks_both_sets_and_keeps_page_order(self):
        # On a larger current set, forcing root ID order can select the
        # primary key over both selective paths for a named cursor.
        initial, archived, tasks = _fixture(self.team, 1000)
        for name, roots in (("overview", 1000), ("ready", 800), ("done", 200)):
            with self.subTest(lane=name):
                board, plans = archived[name]
                self.assertEqual(initial[name][0], board)
                visits, blocks = _work(plans["roots"])
                self.assertEqual(visits, roots)
                self.assertLessEqual(blocks, 250)
                for lane in board["lanes"]:
                    self.assertEqual(lane["count"], 200)
                    offset = 0 if name == "overview" else 3
                    keys = [f"peer:{n}" for n, *_ in tasks[lane["id"]]]
                    self.assertEqual([item["key"] for item in lane["items"]],
                                     sorted(keys, reverse=True)[offset:offset+(12 if offset else 3)])


class BoardInstallation(TestCase):
    def test_fresh_and_reopened_native_workspace_have_both_indexes(self):
        path = self.enterContext(native_workspace())
        with org_store.database(path, write=True) as db:
            self.assertTrue(index_exists(db, _CURRENT) and index_exists(db, _CLOSED))
            # Model an earlier native deployment only in this disposable schema.
            db.execute("DROP INDEX org_peer_current_opportunity, org_peer_closed_opportunity")
        revision = path.revision()
        with org_store.database(path) as db:
            self.assertFalse(index_exists(db, _CURRENT) or index_exists(db, _CLOSED))
        cold = reopen_workspace(self, path)
        self.assertEqual(cold.revision(), revision)
        with org_store.database(cold) as db:
            self.assertTrue(index_exists(db, _CURRENT) and index_exists(db, _CLOSED))
