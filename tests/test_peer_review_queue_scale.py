"""Owner Inspection must not materialize unrelated task history for reviews."""
import os
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_wasm, cloud_inspection, org_peer_methods as review, org_store as store
from tests.test_agent_peer_tools import echo
from tests.test_agent_tools import module
from tests.test_peer_records import evidence, need, recipe, records
from tests.test_peer_signoffs import CASES


class ReviewQueue(TestCase):
    def check(self, postgres=False):
        from tests.test_peer_exact_branch import ExactBranch
        t=ExactBranch.fixture(self,postgres)
        p=t.p
        actors={name:getattr(t,name).sync()["actor"] for name in ("aster","ada","bob","cam","dan")}

        def measured(who, *, full=True):
            with store.database(p.path) as db, patch.object(
                    agent_wasm,"run",side_effect=AssertionError("Review inspection is read only")):
                db.execute("PRAGMA query_only=ON")
                steps=[]
                db.set_progress_handler(lambda:steps.append(1) or 0,100)
                try:
                    value=(cloud_inspection.view(db,p.service.swarm,actors[who],p.now)
                           if full else review.reviews(db,actors[who],p.now))
                finally:
                    db.set_progress_handler(None,0)
                return value,len(steps)

        def ids(who):
            return [r["id"] for r in measured(who,full=False)[0]]

        first=t.post(t.dan,dict(recipe(t.key),format="tool",artifact=echo()))
        other_root=t.post(t.bob,need())
        second=t.post(t.bob,dict(recipe(other_root),format="tool",artifact=echo()))
        team_root=t.post(t.dan,dict(need(),audience="team"))
        t.post(t.dan,dict(recipe(team_root),format="tool",artifact=echo()))
        self.assertEqual(ids("cam"),[review.key(first)])
        self.assertEqual(ids("ada"),[review.key(second)])
        for who in ("aster","bob","dan"):
            self.assertEqual(ids(who),[])

        def decision(client,key,operation,action,**fields):
            page=client.sync()
            return client.review_tool(records(page)[key],grant=page["grant"],
                operation=operation,decision=action,**fields)

        self.assertEqual(decision(t.cam,first,"checked-first","evaluate",cases=CASES)["state"],"checked")
        card,=measured("cam",full=False)[0]
        self.assertEqual((card["state"],card["evaluation"]["passed"]),("checked",2))
        self.assertEqual(decision(t.cam,first,"endorsed-first","approve",reason="Reviewed.")["state"],"checked")
        self.assertEqual(ids("cam"),[])
        self.assertEqual(ids("aster"),[review.key(first)])
        self.assertEqual(decision(t.aster,first,"approved-first","approve",reason="Reviewed.")["state"],"active")
        replacement=t.post(t.dan,dict(recipe(t.key),format="tool",
            artifact=dict(echo(),source=module("(i32.const 0)")),replaces=first))
        note=t.post(t.dan,recipe(t.key))
        t.post(t.bob,evidence(note,"fail","Negative independent evidence"))
        self.assertEqual(ids("cam"),[review.key(replacement)])
        self.assertEqual(ids("ada"),[review.key(second)])

        # The exact Inspection packet includes the current review, names,
        # evidence counts, permission status and usage. Neighboring closed
        # tasks and their saved progress receipts must not change that packet.
        before={who:measured(who) for who in ("cam","ada","aster","bob")}
        t.archive_tasks()
        for analyzed in (False,True):
            if analyzed:
                with p.db() as db: db.execute("ANALYZE")
            for who,(expected,small) in before.items():
                current,large=measured(who)
                self.assertEqual(current,expected)
                self.assertLessEqual(large,small+100,(who,small,large))
        with p.db() as db:
            db.execute("DROP INDEX org_peer_references")
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
        for who,(expected,_) in before.items():
            self.assertEqual(measured(who)[0],expected)
        with store.database(p.path) as db:
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)

        # The original predecessor remains part of the selected branch.
        # Withdrawing it must remove the pending replacement, not reveal it
        # to a different reviewer. The independent other branch remains.
        t.dan.withdraw(first,grant=t.dan.sync()["grant"],operation="withdraw-first",reason="Rework.")
        self.assertEqual(ids("cam"),[])
        self.assertEqual(ids("ada"),[review.key(second)])
        p.share(False)
        self.assertEqual(ids("ada"),[])
        self.assertEqual(ids("cam"),[])
        p.share(True)
        # Do not invent a new pending review or move it between managers.
        self.assertEqual(ids("cam"),[])
        self.assertEqual(ids("ada"),[review.key(second)])

    def test_current_manager_reviews_skip_unrelated_task_archive(self):
        self.check()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_current_manager_reviews_skip_unrelated_task_archive_postgres(self):
        self.check(postgres=True)
