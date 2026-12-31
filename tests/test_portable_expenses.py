"""A shared portable receipt settles one objective without assigning arbitrary shares."""
from unittest.mock import patch

from studio import client_expenses
from tests.native_pg_metrics import measure_reads

from studio import cloud_inspection, org_expenses as expenses, org_grants, org_outcome_costs
from studio import org_store as store
from tests import test_cloud_learning as desk, test_org_grants as permissions
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


class PortableExpenses(desk.Fixture):
    def test_owner_only_aggregate_matches_full_fold_and_preserves_callback(self):
        with self.write() as db:
            for charge, actors in (("sole", ("Rpc", "Rpc")), ("case", ("Rpc", "rpc")),
                                   ("empty", ("", "")), ("mixed", ("", "rpc")),
                                   ("multi", ("rpc", "operations", "rpc"))):
                for i, actor in enumerate(actors):
                    expenses.record(db, self.now, objective=expenses.current(db),
                                    actor=actor, usage_ref=f"owner:{charge}:{i}", charge_ref=charge,
                                    kind=("ordinary" if i % 2 else "helper"),
                                    state=("pending" if i == 0 else "failed"),
                                    cost_micros=(0 if charge == "empty" else None))
            expenses.bind(db, self.now, "operation:999", "helper", "rpc")
            expenses.settle(db, self.now, "sole", 123)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
            expected = client_expenses._fold_portable(expenses.portable(db))
            self.assertEqual(expected, {"sole": "Rpc", "case": None, "empty": "",
                                        "mixed": None, "multi": None})
            with measure_reads() as work:
                self.assertEqual(expenses._portable_owners(db), expected)
            actual_calls, expected_calls = [], []
            def callback(calls):
                return lambda *args, **kwargs: calls.append((args, kwargs))
            self.assertEqual(expenses._portable_owners(db, callback(actual_calls)), expected)
            self.assertEqual(client_expenses._fold_portable(
                expenses.portable(db), callback(expected_calls)), expected)
            self.assertCountEqual(actual_calls, expected_calls)
            expected_snapshot = org_outcome_costs.snapshot(db, self.now, members=True, objectives=[])
            self.assertEqual(org_outcome_costs.snapshot(db, self.now, members=True), expected_snapshot)
            self.assertEqual(len(work.plans), 1)
            self.assertNotIn("org_cost_receipts", work.statements[0],
                             "Owner-only fold read the full portable receipt rows")

    def record(self, db, actor, usage, *, charge="batch", kind="ordinary", price=None, state="completed"):
        expenses.record(db, self.now, objective=expenses.current(db), actor=actor, kind=kind,
                        usage_ref=usage, charge_ref=charge, cost_micros=price, state=state, inputs=10, outputs=3)

    def reopen(self):
        self.now += 1
        previous=self.path
        self.path=self.swarm.db_path=reopen_workspace(self,previous)
        previous.pool.close()
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            expected=org_outcome_costs.snapshot(db,self.now,members=True,objectives=[])
            with patch.object(expenses,"Ledger",side_effect=AssertionError("Category-only projection")):
                self.assertEqual(org_outcome_costs.snapshot(db,self.now,members=True),expected)
        return self.read()

    def test_shared_cost_in_both_import_orders_with_replay_and_cold_member_views(self):
        results = []
        for order in (("rpc", "operations"), ("operations", "rpc")):
            self.path = self.swarm.db_path = seeded_roster.init(self,self.now)
            self.swarm.org_api_model = "test-local"
            with self.write() as db:
                goal = expenses.current(db)
                self.record(db, order[0], "use:" + order[0], price=1_250_000)
                expenses.outcome(db, self.now, objective=goal, evidence_ref="proof:one")
            first, = self.reopen()["costs"]["ordinary"]["members"]
            self.assertEqual((first["member"], first["reported_micros"], first["unknown"]),
                             (order[0], 1_250_000, 0))
            with self.write() as db:
                for actor in (*order, order[1]):
                    self.record(db, actor, "use:" + actor, price=1_250_000)
            desk_view = self.reopen()
            goal_row, = desk_view["objectives"]
            category = desk_view["costs"]["ordinary"]
            for row in (category, goal_row):
                self.assertEqual((row["attempts"], row["inputs"], row["outputs"], row["unknown"],
                                  row["reported_micros"]), (2, 20, 6, 0, 1_250_000))
            self.assertEqual((goal_row["charges"], goal_row["per_outcome_micros"]), (1, 1_250_000))
            self.assertEqual((category["shared_invoices"], category["unallocated_micros"]), (1, 1_250_000))
            with store.database(self.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(expenses.totals(db, self.now), [goal_row])
                oversight = org_outcome_costs.oversight(db, self.now)
                self.assertEqual(oversight["objectives"], [goal_row])
                self.assertNotIn("members", oversight["categories"]["ordinary"])
                self.assertEqual([m["member"] for m in category["members"]], ["operations", "rpc"])
                for member in category["members"]:
                    view = cloud_inspection.view(db, self.swarm, member["member"], self.now)
                    usage, = view["usage"]
                    for row in (member, usage):
                        self.assertEqual((row["attempts"], row["unknown"], row["unallocated_attempts"],
                                          row["reported_micros"], row["per_outcome_micros"]), (1, 1, 1, None, None))
            results.append((category, goal_row))
        self.assertEqual(*results)

    def test_single_member_retries_and_separate_member_bills_keep_actual_prices(self):
        with self.write() as db:
            self.record(db, "rpc", "attempt", state="failed", price=45)
            self.record(db, "rpc", "retry")
            self.record(db, "operations", "separate", charge="another", price=75)
        desk_view = self.reopen()
        row = desk_view["costs"]["ordinary"]
        self.assertEqual((row["attempts"], row["failed"], row["reported_micros"], row["unknown"]), (3, 1, 120, 0))
        self.assertNotIn("unallocated_micros", row)
        self.assertEqual({m["member"]: m["reported_micros"] for m in row["members"]},
                         {"rpc": 45, "operations": 75})
        self.assertEqual(desk_view["objectives"][0]["charges"], 2)

    def test_late_shared_price_keeps_personal_subtotals_and_withdrawal_keeps_spend(self):
        with self.write() as db:
            goal = expenses.current(db)
            self.record(db, "rpc", "first", state="failed")
            self.record(db, "rpc", "second")
            self.record(db, "operations", "third")
            self.record(db, "rpc", "separate", charge="own", price=11)
            expenses.outcome(db, self.now, objective=goal, evidence_ref="proof")
        before = self.reopen()
        self.assertEqual(before["costs"]["ordinary"]["unknown"], 3)
        self.assertEqual(before["objectives"][0]["unknown"], 1)
        with self.write() as db:
            self.assertTrue(expenses.settle(db, self.now, "batch", 99))
            self.assertFalse(expenses.settle(db, self.now, "batch", 99))
        after = self.reopen()
        self.assertEqual(after["objectives"][0]["per_outcome_micros"], 110)
        row = after["costs"]["ordinary"]
        self.assertEqual((row["attempts"], row["failed"], row["reported_micros"], row["unknown"]), (4, 1, 110, 0))
        self.assertEqual(row["unallocated_micros"], 99)
        self.assertEqual({m["member"]: (m["unknown"], m["reported_micros"]) for m in row["members"]},
                         {"rpc": (2, 11), "operations": (1, None)})
        with self.write() as db:
            expenses.outcome(db, self.now, objective=goal, evidence_ref="proof", withdrawn=True)
        final, = self.reopen()["objectives"]
        self.assertEqual((final["reported_micros"], final["outcomes"], final["per_outcome_micros"]), (110, 0, None))

    def test_one_charge_crossing_categories_has_no_single_member_in_either(self):
        with self.write() as db:
            self.record(db, "rpc", "publication:batch", charge="publication:batch", kind="publication")
        with self.assertRaises(store.Conflict):
            self.post(dict(action="cost_receipt", request_id="portable", usage_ref="publication:batch",
                           cost_micros=37))
        with self.write() as db:
            self.record(db, "operations", "other", charge="publication:batch", kind="helper", price=37)
        desk_view = self.reopen()
        objective, = desk_view["objectives"]
        self.assertEqual((objective["reported_micros"], objective["charges"]), (37, 1))
        for kind in ("helper", "publication"):
            row = desk_view["costs"][kind]
            self.assertEqual((row["reported_micros"], row["unknown"]), (37, 0))
            member, = row["members"]
            self.assertEqual((member["reported_micros"], member["unknown"]), (None, 1))
        # Portable invoices have their own settlement path. Only native
        # execution receipts belong in the owner's manual pricing window.
        self.assertEqual(desk_view["confirmed_usage"], [])
        self.assertEqual(desk_view["unpriced"], [])

    def test_native_verified_operation_keeps_its_rate_only_at_category_level(self):
        with self.write() as db:
            permissions.issue(db)
            claim = permissions.reserve(db)
            self.assertTrue(org_grants.finish(db, self.now, claim, "succeeded", spent_micros=7, receipt="ok"))
            self.record(db, "rpc", "first", kind="draft_pr", price=89)
            self.record(db, "operations", "second", kind="draft_pr", price=89)
        desk_view = self.reopen()
        row = desk_view["costs"]["draft_pr"]
        self.assertEqual((row["reported_micros"], row["per_outcome_micros"], row["unknown"]), (96, 96, 0))
        members = {m["member"]: m for m in row["members"]}
        self.assertEqual(members["rpc"]["reported_micros"], 7)
        self.assertIsNone(members["operations"]["reported_micros"])
        self.assertTrue(all(m["unknown"] == 1 and m["per_outcome_micros"] is None for m in members.values()))
        grant, = desk_view["grants"]
        self.assertEqual((grant["spent_micros"], grant["held_micros"]), (7, 0))

    def test_confirmed_free_use_is_distinct_from_missing_price(self):
        with self.write() as db:
            for actor in ("operations", "rpc"):
                self.record(db, actor, actor, price=0)
        row = self.reopen()["costs"]["ordinary"]
        self.assertEqual((row["reported_micros"], row["unknown"]), (0, 0))
        self.assertEqual([(m["reported_micros"], m["unknown"]) for m in row["members"]], [(0, 0), (0, 0)])

    def test_linking_a_shared_receipt_to_a_study_preserves_only_explicit_shares(self):
        with self.write() as db:
            for charge in ("batch", "extra"):
                for actor in ("rpc", "operations"):
                    self.record(db, actor, charge + ":" + actor, charge=charge, price=125)
        for index, (charge, share) in enumerate((("batch", None), ("extra", 35))):
            study = self.study(subject="Group " + str(index))
            self.post(dict(study, request_id="observe-" + charge, source_ref="report-" + charge,
                           expense_ref="usage:" + charge + ":rpc", cost_micros=125, allocation_micros=share))
        desk_view = self.reopen()
        objective, = desk_view["objectives"]
        self.assertEqual((objective["reported_micros"], objective["charges"]), (250, 2))
        studies = desk_view["costs"]["studies"]
        self.assertEqual((studies["reported_micros"], studies["unallocated_micros"]), (250, 215))
        lead, = studies["members"]
        self.assertEqual((lead["reported_micros"], lead["unknown"], lead["unallocated_attempts"]), (35, 1, 1))
        self.assertTrue(all(m["reported_micros"] is None for m in desk_view["costs"]["ordinary"]["members"]))
