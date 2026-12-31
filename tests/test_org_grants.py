"""Standing authority, turnover and accounting in disposable native PostgreSQL workspaces."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from time import monotonic, sleep
from unittest import TestCase

from studio import org_grants as grants, org_store as store
from tests import seeded_roster


NOW = 1_800_000_000
REPO = "example/guide"
TARGETS = [{"action": "draft_pr", "target": REPO}, {"action": "draft_pr", "target": "example/tools"},
           {"action": "social_read", "target": "x:42"}, {"action": "publish", "target": "x:42"},
           {"action": "correct", "target": "x:42"}, {"action": "rpc_rollout", "target": "preview"}]


def payload(**changes):
    return dict(dict(action="grant", operation="draft_pr", actor="engineering", team=True, target=REPO,
                     expires_at=NOW+7*store.DAY, day_limit=5, limit_micros=100, max_micros=60,
                     evidence="Tested commit", remedy="Close draft", confirm=True, request_id="owner-request"),
                **changes)


def issue(db, **changes):
    return grants.manage(db, NOW, payload(**changes), TARGETS)["id"]


def reserve(db, key="try-1", actor="rpc", when=NOW, **changes):
    options = dict(evidence=key)
    options.update(changes)
    return grants.claim(db, when, actor, "draft_pr", REPO, key, **options)


class StandingPermissions(TestCase):
    def setUp(self):
        self.path = seeded_roster.init(self, NOW-1)

    def write(self):
        return store.database(self.path, write=True)

    def test_owner_snapshot_batches_exact_current_grant_paths(self):
        from tests.native_pg_metrics import trace_statements

        with self.write() as db:
            keys=[]
            for i in range(128):
                target=f"example/fixture-{i}"
                actor=("rpc","operations","marketing","protocol")[i%4]
                item=grants.manage(db,NOW,payload(actor=actor,team=False,target=target),
                                   [dict(action="draft_pr",target=target)])
                keys.append(item["id"])
            for i,action in ((0,"pause"),(1,"revoke")):
                grants.manage(db,NOW,dict(action=action,id=keys[i],revision=1),[])
            db.execute("UPDATE org_grant_members SET path='[]' WHERE grant_id=%s",(keys[2],))
            db.execute("UPDATE org_grants SET expires_at=%s WHERE id=%s",(NOW,keys[3]))
            db.execute("UPDATE org_grants SET created_at=%s WHERE id=%s",(NOW+1,keys[4]))
            # Supported approval refuses this overlap. A malformed retained
            # conflict must keep each permission's original lookup.
            duplicate=db.execute("""INSERT INTO org_grants(actor,team,action,target,created_at,expires_at,day_limit,
                limit_micros,max_micros,evidence,remedy,status)
                SELECT actor,team,action,target,created_at,expires_at,day_limit,limit_micros,max_micros,evidence,remedy,status
                FROM org_grants WHERE id=%s RETURNING id""",(keys[5],)).fetchone()[0]
            db.execute("INSERT INTO org_grant_members SELECT %s,member,path FROM org_grant_members WHERE grant_id=%s",
                       (duplicate,keys[5]))
            db.execute("ANALYZE org_grants")
            db.execute("ANALYZE org_grant_members")
            expected=grants.view(db,NOW)
        with store.database(self.path) as db:
            self.assertTrue(db.repeatable_snapshot)
            with trace_statements() as sql:
                actual=grants.view(db,NOW)
            self.assertEqual(len(actual),129)
            self.assertLessEqual(len(sql),12)
            self.assertEqual(sum("FROM unnest(" in q and "org_grant_members" in q for q in sql),1)
            self.assertEqual(sum("SELECT g.* FROM org_grant_members" in q for q in sql),2)
            self.assertEqual(actual,expected)
            by_id={row["id"]:row for row in actual}
            self.assertEqual([by_id[k]["status"] for k in keys[:5]],["paused","revoked","paused","expired","paused"])
            self.assertEqual(sum(by_id[k]["status"]=="active" for k in (keys[5],duplicate)),1)
            self.assertTrue(all(by_id[k]["status"]=="active" for k in keys[6:]))
        # No cached eligibility crosses a native view, even when a member's
        # exact path has changed while the grant remains nominally active.
        with self.write() as db:
            db.execute("UPDATE org_grant_members SET path='[]' WHERE grant_id=%s",(keys[-1],))
            fresh=grants.view(db,NOW)
        with store.database(self.path) as db:
            self.assertEqual(grants.view(db,NOW),fresh)
            self.assertEqual(next(row["status"] for row in fresh if row["id"]==keys[-1]),"paused")

    def test_empty_workspace_query_only_and_rollback(self):
        with store.database(self.path) as db:
            self.assertEqual(grants.view(db, NOW), [])
            self.assertIsNone(grants.find(db, NOW, "rpc", "draft_pr", REPO))
            self.assertIsNone(reserve(db))
            self.assertFalse(grants.current(db, NOW, 1))
            self.assertEqual(db.execute("SELECT count(*) FROM org_grants").fetchone()[0],0)
        with self.assertRaisesRegex(RuntimeError, "rollback"), self.write() as db:
            issue(db)
            self.assertTrue(reserve(db))
            raise RuntimeError("rollback")
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_grants").fetchone()[0],0)

    def test_owner_scope_and_amounts_are_exact(self):
        invalid = [
            dict(confirm=1), dict(confirm=False), dict(operation="merge"), dict(operation="publish"),
            dict(target=REPO+" "), dict(target=REPO.upper()), dict(actor="owner"), dict(team=1),
            dict(actor="rpc", team=True), dict(expires_at=NOW+3599), dict(expires_at=NOW+90*store.DAY+1),
            dict(day_limit=False), dict(day_limit=0), dict(day_limit=1001), dict(max_micros=100.0),
            dict(max_micros=101), dict(max_micros=-1), dict(limit_micros=2**53),
            dict(evidence=" "), dict(remedy="x"*241), dict(evidence="password="+"x"*20),
            dict(action="resume"), dict(revision=2),
        ]
        with self.write() as db:
            for item in invalid:
                with self.subTest(item=item), self.assertRaises(ValueError):
                    issue(db, **item)
            self.assertEqual(grants.view(db, NOW), [])
            with self.assertRaises(ValueError):
                grants.manage(db, NOW, payload(), [])
            key = issue(db, actor="rpc", team=False, expires_at=NOW+3600, day_limit=1)
            self.assertEqual(key, 1)
            self.assertIsNone(grants.find(db, NOW, "rpc", "publish", REPO))
            self.assertIsNone(grants.find(db, NOW, "rpc", "draft_pr", "example/tools"))
            self.assertIsNone(grants.find(db, NOW, "engineering", "draft_pr", REPO))
            self.assertIsNone(grants.find(db, NOW, "operations", "draft_pr", REPO))
            self.assertIsNone(reserve(db, grant_id=True))
            self.assertIsNone(reserve(db, grant_id=key+1))
            for bad in (dict(max_micros=61), dict(max_micros=-1), dict(max_micros=True), dict(evidence="")):
                self.assertIsNone(reserve(db, **bad))
            self.assertIsNone(reserve(db, key=""))
            claim = reserve(db, grant_id=key)
            self.assertTrue(grants.current(db, NOW+3599, claim))
            self.assertFalse(grants.current(db, NOW+3600, claim))
            self.assertIsNone(reserve(db, key="later", when=NOW+3600))
            row, = grants.view(db, NOW+3600)
            self.assertIs(row["team"], False)
            self.assertEqual(row["status"], "expired")

    def test_scopes_are_snapshotted_and_rechecked_across_team_replacement(self):
        with self.write() as db:
            issue(db)
            former = store.member(db, "engineering-team")
            old = reserve(db)
            self.assertTrue(grants.current(db, NOW, old))
            new = store.hire(db, NOW, former, "staff", role="Release coordinator")
            self.assertIsNone(reserve(db, actor=new))
            successor = store.retire(db, NOW, former, "New mandate", True, owner=True)
        with self.write() as db:
            self.assertFalse(grants.current(db, NOW+1, old))
            for actor in ("engineering-team", successor, "rpc", "marketing", new):
                self.assertIsNone(grants.find(db, NOW+1, actor, "draft_pr", REPO))
            for actor in ("engineering", "protocol", "auxpow"):
                self.assertIsNotNone(grants.find(db, NOW+1, actor, "draft_pr", REPO))
            self.assertIsNone(reserve(db, key="replacement", actor=successor))
            self.assertTrue(grants.finish(db, NOW+1, old, "succeeded", receipt="pull-7"))

    def test_retired_member_never_transfers_individual_authority(self):
        with self.write() as db:
            issue(db, actor="rpc", team=False)
            original = reserve(db)
            successor = store.retire(db, NOW, store.member(db, "rpc"), "New role", True, owner=True)
            self.assertIsNone(reserve(db, key="second", actor=successor))
            self.assertFalse(grants.current(db, NOW, original))
            self.assertEqual(grants.view(db, NOW)[0]["status"], "paused")

    def test_versions_pause_then_revoke_and_never_recycle_request_ids(self):
        with self.write() as db:
            key = issue(db)
            first = reserve(db)
            with self.assertRaises(store.Conflict):
                issue(db, actor="rpc", team=False)
            edit = dict(action="pause", id=key, revision=1)
            self.assertEqual(grants.manage(db, NOW, edit, []), dict(id=key, revision=2))
            self.assertIsNone(reserve(db, key="second"))
            self.assertFalse(grants.current(db, NOW, first))
            for stale in (edit, dict(edit, action="revoke"), dict(edit, revision=2)):
                with self.assertRaises(store.Conflict):
                    grants.manage(db, NOW, stale, [])
            with self.assertRaises(store.Conflict):
                issue(db)
            grant = grants.manage(db, NOW, dict(edit, action="revoke", revision=2), [])
            self.assertEqual(grant, dict(id=key, revision=3))
            new = issue(db)
            self.assertNotEqual(key, new)
            grants.finish(db, NOW, first, "failed", spent_micros=0)
            self.assertIsNone(reserve(db, actor="auxpow"))
            self.assertIsNone(reserve(db, key="second", grant_id=key))
            self.assertTrue(reserve(db, key="second", grant_id=new))
            self.assertEqual([g["status"] for g in grants.view(db, NOW)], ["active", "revoked"])

    def test_same_key_is_independent_only_for_distinct_actions_or_targets(self):
        with self.write() as db:
            for target in TARGETS:
                action, name = target["action"], target["target"]
                key = issue(db, operation=action, target=name, expires_at=NOW+90*store.DAY, day_limit=1000)
                do = lambda member: grants.claim(db, NOW, member, action, name, "single", evidence="proof", grant_id=key)
                self.assertTrue(do("rpc"))
                self.assertIsNone(do("auxpow"))
            self.assertEqual(len(grants.view(db, NOW)), len(TARGETS))

    def test_unknown_delivery_keeps_cost_and_cannot_repeat_after_restart(self):
        with self.write() as db:
            issue(db, day_limit=2)
            first = reserve(db, evidence="one-commit", max_micros=60)
            self.assertIsNone(reserve(db, key="attempt-2", evidence="one-commit"))
            grants.finish(db, NOW, first, "unknown", receipt="timeout")
        later = NOW+store.DAY+1
        with self.write() as db:
            self.assertFalse(grants.current(db, later, first))
            self.assertEqual(grants.view(db, later)[0]["held_micros"], 60)
            self.assertIsNone(reserve(db, "another-id", when=later, evidence="one-commit"))
            self.assertIsNone(reserve(db, "too-much", when=later, max_micros=41))
            second = reserve(db, "next", when=later, max_micros=40)
            self.assertTrue(second)
            self.assertIsNone(reserve(db, "daily", when=later))
            self.assertTrue(grants.finish(db, later, first, "succeeded", receipt="pull-8", spent_micros=18))
            self.assertFalse(grants.finish(db, later, first, "failed", spent_micros=0))
            self.assertFalse(grants.finish(db, later, first, "unknown"))
            self.assertIsNone(reserve(db, when=later))
            self.assertTrue(reserve(db, "new", when=later, max_micros=42))
            status, = grants.view(db, later)
            self.assertEqual((status["spent_micros"], status["held_micros"]), (18, 82))

    def test_unknown_cost_can_settle_late_even_after_a_pause(self):
        with self.write() as db:
            key = issue(db)
            claim = reserve(db, max_micros=60)
            self.assertTrue(grants.finish(db, NOW, claim, "failed"))
            self.assertIsNone(reserve(db, key="other", max_micros=41))
            grants.manage(db, NOW, dict(action="pause", id=key, revision=1), [])
            self.assertEqual(grants.view(db, NOW)[0]["held_micros"], 60)
            self.assertTrue(grants.finish(db, NOW+5, claim, "failed", spent_micros=5))
            self.assertFalse(grants.finish(db, NOW+5, claim, "failed", spent_micros=0))
            status, = grants.view(db, NOW+5)
            self.assertEqual((status["status"], status["spent_micros"], status["held_micros"]), ("paused", 5, 0))

    def test_rolling_daily_ceiling_survives_restarts_and_does_not_block_read_only_checks(self):
        with self.write() as db:
            key = issue(db, day_limit=1, max_micros=0, limit_micros=0)
            claim = reserve(db)
            self.assertTrue(grants.current(db, NOW, claim))
            grants.finish(db, NOW, claim, "succeeded", receipt="pull-1")
        with store.database(self.path) as db:
            self.assertEqual(grants.find(db, NOW+1, "rpc", "draft_pr", REPO)["id"], key)
            self.assertFalse(grants.current(db, NOW+1, claim))
            self.assertEqual(grants.view(db, NOW+1)[0]["spent_micros"], 0)
        with self.write() as db:
            self.assertIsNone(reserve(db, "too-early", actor="auxpow", when=NOW+store.DAY-1))
            self.assertTrue(reserve(db, "permitted", actor="auxpow", when=NOW+store.DAY))

    def test_unexpected_overrun_is_recorded_and_invalidates_other_pending_sends(self):
        with self.write() as db:
            issue(db)
            first = reserve(db, max_micros=60)
            second = reserve(db, "next", max_micros=40)
            for invalid in (-1, True, 1.0):
                with self.assertRaises(ValueError):
                    grants.finish(db, NOW, first, "succeeded", spent_micros=invalid)
            self.assertTrue(grants.current(db, NOW, second))
            grants.finish(db, NOW, first, "succeeded", spent_micros=101)
            self.assertFalse(grants.current(db, NOW, second))
            self.assertIsNone(reserve(db, "free"))
            self.assertEqual(grants.view(db, NOW)[0]["spent_micros"], 101)

    def test_parallel_workers_share_one_remaining_budget(self):
        with self.write() as db:
            issue(db, day_limit=1000)
        start = Barrier(6)

        def reserve_once(num):
            start.wait(timeout=10)
            with self.write() as db:
                return reserve(db, f"parallel-{num}", max_micros=60)

        with ThreadPoolExecutor(max_workers=6) as workers:
            results = list(workers.map(reserve_once, range(6)))
        self.assertEqual(sum(x is not None for x in results), 1)
        with self.write() as db:
            self.assertEqual(grants.view(db, NOW)[0]["held_micros"], 60)
            self.assertTrue(reserve(db, "last", max_micros=40))

    def test_partial_charge_retains_remaining_ceiling_until_delivery_and_cumulative_bill(self):
        with self.write() as db:
            issue(db)
            claim = reserve(db, max_micros=60)
            grants.finish(db, NOW, claim, "unknown", spent_micros=7)
            row, = grants.view(db, NOW)
            self.assertEqual((row["spent_micros"], row["held_micros"]), (7, 53))
            self.assertIsNone(reserve(db, "expensive", max_micros=41))
            grants.finish(db, NOW+2, claim, "succeeded", spent_micros=53, receipt="verified")
            row, = grants.view(db, NOW+2)
            self.assertEqual((row["spent_micros"], row["held_micros"]), (53, 0))
            self.assertIsNone(reserve(db, "too-high", when=NOW+2, max_micros=48))
            self.assertTrue(reserve(db, "within", when=NOW+2, max_micros=47))

    def test_fresh_grant_cannot_make_a_stale_reporting_chain_appear_active(self):
        with self.write() as db:
            old = issue(db, actor="rpc", team=False)
            initial = reserve(db)
            store.retire(db, NOW, store.member(db, "engineering-team"), "Review handoff", True, owner=True)
            self.assertFalse(grants.current(db, NOW, initial))
            new = issue(db, actor="rpc", team=False)
            self.assertEqual({g["id"]: g["status"] for g in grants.view(db, NOW)}, {old:"paused", new:"active"})
            self.assertFalse(grants.current(db, NOW, initial))
            self.assertTrue(reserve(db, key="new", grant_id=new))

    def test_unconfirmed_and_failed_receipts_across_expiry_and_regrant(self):
        with self.write() as db:
            old = issue(db, expires_at=NOW+3600)
            claim = reserve(db, grant_id=old, evidence="version-a", max_micros=50)
            grants.finish(db, NOW+1, claim, "unknown")
            at = NOW+3600
            new = grants.manage(db, at, payload(), TARGETS)["id"]
            self.assertIsNone(reserve(db, "same-proof", when=at, evidence="version-a", grant_id=new))
            self.assertTrue(grants.finish(db, at+1, claim, "failed", spent_micros=0))
            self.assertFalse(grants.current(db, at+1, claim))
            self.assertIsNone(reserve(db, when=at+1, evidence="version-a", grant_id=new))
            self.assertTrue(reserve(db, "new-request", when=at+1, evidence="version-a", grant_id=new))
            self.assertEqual({g["id"]: g["status"] for g in grants.view(db, at+1)}, {old:"expired", new:"active"})

    def test_parallel_approvals_cannot_stack_current_overlapping_scopes(self):
        start=Barrier(2)
        def approve(team):
            start.wait(timeout=10)
            try:
                with self.write() as db:
                    return issue(db,actor="engineering" if team else "rpc",team=team)
            except store.Conflict:
                return None
        with ThreadPoolExecutor(max_workers=2) as workers:
            results=list(workers.map(approve,(False,True)))
        self.assertEqual(sum(key is not None for key in results),1)
        with store.database(self.path) as db:
            row,=grants.view(db,NOW)
            self.assertEqual(grants.find(db,NOW,"rpc","draft_pr",REPO)["id"],row["id"])

    def test_revoked_grant_is_rechecked_after_blocked_reservation(self):
        with self.write() as db:
            key=issue(db)
        ready=Event()
        waiting=[]
        def reserve_once():
            # Obtain the actual backend PID before entering the authority
            # transaction, so the test proves a genuine PostgreSQL lock wait.
            with self.path.pool.connection() as pg:
                waiting.append(pg.execute("SELECT pg_backend_pid()").fetchone()[0])
                ready.set()
                with self.write() as db:
                    return reserve(db,key="racing",max_micros=60)
        with ThreadPoolExecutor(max_workers=1) as worker:
            with self.write() as db:
                self.assertEqual(grants.manage(db,NOW,dict(action="revoke",id=key,revision=1),[]),
                                 dict(id=key,revision=2))
                owner=db.execute("SELECT pg_backend_pid()").fetchone()[0]
                attempt=worker.submit(reserve_once)
                self.assertTrue(ready.wait(5))
                deadline=monotonic()+5
                blocked=False
                while monotonic()<deadline and not attempt.done():
                    blocked=db.execute("SELECT %s = ANY(pg_blocking_pids(%s))",
                                       (owner,waiting[0])).fetchone()[0]
                    if blocked:
                        break
                    sleep(.01)
                self.assertTrue(blocked,"The exact current reservation did not fence its revocation.")
            self.assertIsNone(attempt.result(timeout=5))
        with self.write() as db:
            self.assertIsNone(reserve(db,key="after-revoke"))
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims WHERE grant_id=%s",(key,)).fetchone())
            row,=grants.view(db,NOW)
            self.assertEqual((row["status"],row["spent_micros"],row["held_micros"]),("revoked",0,0))
