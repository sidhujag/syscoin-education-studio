"""Ordinary signed Board pages project only their selected task commitments."""
from hashlib import sha256
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peer_access, org_peer_tasks, org_peers, org_roster, org_store as store
from tests import test_peer_tasks
from tests.test_peer_records import evidence, need, recipe, records


class Scenario:
    def setUp(self):
        f = self.fixture = test_peer_tasks.Tasks()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.team = f.p

    def page(self, client, before=0, *, initial=None):
        # Use the ordinary signed route on both paths. The full Board
        # constructor is still the production default for other callers.
        init = org_peers.Board.__init__

        def full(board, *args, **kwargs):
            if "defer_tasks" in kwargs:
                kwargs["defer_tasks"] = False
            return init(board, *args, **kwargs)

        with patch.object(org_peers.Board, "__init__", full):
            expected = client.sync(before=before)
        with patch.object(org_peer_tasks, "_project", wraps=org_peer_tasks._project) as projected:
            actual = client.sync(before=before)
        self.assertEqual(actual, expected)
        roots = [r["id"] for r in actual["records"] if r["kind"] == "opportunity"]
        # When the existing byte envelope trims the initial page, all its
        # initial task projections are needed to compute that exact cut.
        self.assertCountEqual([call.args[1]["id"] for call in projected.call_args_list],
                              roots if initial is None else initial)
        return actual

    def extend(self, db, table, row, changes):
        columns = tuple(k for k in row if k != "id")
        values = dict(row, **changes)
        return db.execute(f"INSERT INTO {table}({','.join(columns)}) VALUES({','.join('?' for _ in columns)})",
                          tuple(values[k] for k in columns)).lastrowid

    def test_signed_pages_keep_global_counts_and_exact_current_task_receipts(self):
        f, p = self.fixture, self.team
        root = f.key
        f.act(f.dan, "volunteer")
        f.act(f.dan, "update", body="Current progress.")
        output = f.post(f.dan, recipe(root))
        objection = f.post(f.bob, evidence(output, "fail", "contrary-check"))
        private = f.post(f.bob, need(audience="team"))
        f.key = private
        f.act(f.bob, "volunteer")
        lease = f.post(f.cam, need(exclusive=True))
        claimed = f.ada.claim(lease, grant=f.ada.sync()["grant"], operation="page-existing-lease")
        self.assertTrue(claimed["lease"])
        with p.db() as db:
            rows = [dict(db.execute("SELECT * FROM org_peer_entries WHERE id=?", (key,)).fetchone())
                    for key in (root, output, objection)]
            log = [dict(row) for row in db.execute("SELECT * FROM org_peer_task_events WHERE target=?", (root,))]
            for _ in range(120):
                key = self.extend(db, "org_peer_entries", rows[0], {})
                contribution = self.extend(db, "org_peer_entries", rows[1], {"target": key})
                self.extend(db, "org_peer_entries", rows[2], {"target": contribution})
                for event in log:
                    self.extend(db, "org_peer_task_events", event, {"target": key, "through": key})
            db.execute("ANALYZE")

        first = self.page(f.aster)
        self.assertTrue(first["before"])
        self.assertGreater(first["counts"]["open"], 120)
        self.assertGreaterEqual(first["counts"]["attention"], 120)
        self.page(f.aster, first["before"])
        empty = self.page(f.aster, 1)
        self.assertEqual(empty["records"], [])
        self.assertEqual(empty["counts"], first["counts"])
        self.assertNotIn(private, records(self.page(f.dan)))

        # The projected stamp still authorizes exactly its ordinary signed
        # mutation, with immutable retry/reconciliation and no extra writes.
        new = f.post(f.cam, dict(need(), title="Actual fresh assignment"))
        page = self.page(f.bob)
        card = records(page)[new]
        self.assertIn("volunteer", card["task"]["offers"])
        request = dict(target=new, step="volunteer", member="", grant=page["grant"],
                       operation="page-fresh-action", stamp=card["task"]["stamp"], body="Current undertaking.")
        accepted = f.bob.task(**request)
        self.assertEqual(f.bob.task(**request), accepted)
        self.assertEqual(f.bob.reconcile(request["operation"]), accepted)
        after = self.page(f.bob)
        self.assertTrue(any(c["member"] == after["actor"] and c["state"] == "working"
                            for c in records(after)[new]["task"]["commitments"]))
        self.assertEqual(f.bob.task_history(new, grant=after["grant"])["events"][0]["id"], accepted["id"])
        p.now += 900
        self.assertNotIn("lease", f.ada.reconcile("page-existing-lease"))
        self.page(f.aster)
        p.share(False)
        self.assertRaises(ValueError, f.bob.sync)
        p.share(True)
        renewed = self.page(f.bob)
        self.assertNotEqual(renewed["grant"], page["grant"])
        self.assertRaises(ValueError, f.bob.task, **dict(request, operation="stale-page"))
        self.assertEqual(f.bob.reconcile(request["operation"]), accepted)
        with p.db() as db:
            db.execute("DROP INDEX org_peer_task")
        self.page(f.bob)
        with p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM pragma_index_list('org_peer_task_events') "
                                        "WHERE name='org_peer_task'").fetchone())

    def test_selected_task_projection_keeps_exact_utf8_envelope_cut(self):
        f, p = self.fixture, self.team
        root = f.key
        f.act(f.dan, "volunteer")
        worker = f.dan.sync()["actor"]
        manager = f.ada.sync()["actor"]
        with p.db() as db:
            sample = dict(db.execute("SELECT * FROM org_arrivals WHERE member=? AND state='placed'",
                                     (worker,)).fetchone())
            # Current eligible, distinct placed seats in a valid two-level
            # branch, with a bounded reporting fanout and no hosted inference.
            members = []
            for i in range(2):
                lead = org_roster.add(db, manager, "manager", f"Page lead {i}", "Lead", "Global", p.now)
                members.append(lead)
                for j in range(12):
                    members.append(org_roster.add(db, lead, "staff", f"Page worker {i}-{j}",
                                                  "Reviewer", "Global", p.now))
            for member in members:
                row = dict(sample, member=member, identity=sha256(("id-" + member).encode()).hexdigest()[:32],
                           public_key=sha256(("key-" + member).encode()).hexdigest(),
                           reference=sha256(("ref-" + member).encode()).hexdigest(), serial=0)
                self.extend(db, "org_arrivals", row, {})
            scope = org_peer_access.Scope(db, p.now, "owner", owner=True)
            entry = dict(db.execute("SELECT * FROM org_peer_entries WHERE id=?", (root,)).fetchone())
            event = dict(db.execute("SELECT * FROM org_peer_task_events WHERE target=?", (root,)).fetchone())
            roots = [root]
            for _ in range(20):
                key = self.extend(db, "org_peer_entries", entry, {})
                roots.append(key)
                for member in members:
                    seat = scope.eligible_seat(member)
                    self.assertIsNotNone(seat)
                    self.extend(db, "org_peer_task_events", event, dict(target=key, actor=member, seat=seat.key,
                                name=seat.name, body="界"*280, through=0))
        # The first 16 visible candidates are all opportunities. Their
        # complete UTF-8 task bodies exceed the existing response envelope;
        # the exact original halving rule and cursor must still apply.
        first = self.page(f.bob, initial=roots[-16:])
        self.assertGreater(len(first["records"]), 0)
        self.assertLess(len(first["records"]), 16)
        self.assertEqual(first["before"], first["records"][-1]["id"])
        self.assertTrue(all(len(r["task"]["commitments"]) == len(members) for r in first["records"]))
        eligible = [key for key in roots if key < first["before"]]
        second = self.page(f.bob, first["before"], initial=eligible[-16:])
        self.assertFalse({r["id"] for r in first["records"]} & {r["id"] for r in second["records"]})
        self.assertTrue(second["records"])


class SQLitePageProjection(Scenario, TestCase):
    pass


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Use isolated loopback PostgreSQL.")
class PostgresPageProjection(Scenario, TestCase):
    def setUp(self):
        super().setUp()
        from studio import pg_workspace
        from tests.pg_fixture import pg_pool
        pool = self.enterContext(pg_pool())
        p = self.team
        with patch.object(pg_workspace, "_initial_image", return_value=p.path.read_bytes()):
            p.path = p.service.swarm.db_path = pg_workspace.Workspace(pool, None)
        self.assertIsInstance(p.path, pg_workspace.Workspace)
