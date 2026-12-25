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

    def pending(self, postgres=False):
        from studio import agent_arrival, org_arrivals
        from studio.agent_peers import Client
        from tests.independent_fixtures import current, place
        from tests.test_agent_arrival import PROFILE
        from tests.test_peer_exact_branch import ExactBranch
        t=ExactBranch.fixture(self,postgres)
        p=t.p
        actors={name:getattr(t,name).sync()["actor"] for name in ("aster","ada","bob","cam","dan")}
        def read(who):
            with store.database(p.path) as db:
                db.execute("PRAGMA query_only=ON")
                steps=[]
                db.set_progress_handler(lambda:steps.append(1) or 0,100)
                try:
                    value=review.reviews(db,actors[who],p.now)
                finally:
                    db.set_progress_handler(None,0)
                return value,len(steps)
        def ids(who):
            return [row["id"] for row in read(who)[0]]
        with patch.object(review,"_review_scope",side_effect=AssertionError("No pending roots")):
            self.assertEqual(ids("cam"),[])

        # Actual signed placement into a deeper team, then publication by its
        # leaf. Two authors share a root; only the exact assigned reviewer
        # gets each version, even though the entire root must be validated.
        lead=Client(p.submit("Eve"),p.exchange)
        chart=t.aster.placements()
        plan=current(chart["packet"])
        ref=next(row["application"] for row in chart["packet"]["applications"] if row["name"]=="Eve")
        plan["Eve"]=place(ref,plan["Cam"]["application"],"community",rank="manager",role="Writer lead")
        plan["Dan"]=place(plan["Dan"]["application"],ref,"community",role="Writer")
        t.aster.place(chart,dict(placements=list(plan.values())),operation="nested")
        actors["eve"]=lead.sync()["actor"]
        first=t.post(t.dan,dict(recipe(t.key),format="tool",artifact=echo()))
        other=t.post(t.bob,dict(recipe(t.key),format="tool",artifact=echo()))
        other_root=t.post(t.bob,need())
        other2=t.post(t.bob,dict(recipe(other_root),format="tool",artifact=echo()))
        self.assertEqual(ids("eve"),[review.key(first)])
        self.assertEqual(ids("ada"),[review.key(other),review.key(other2)])
        for who in ("aster","cam","bob","dan"):
            self.assertEqual(ids(who),[])
        page=lead.sync()
        lead.review_tool(records(page)[first],grant=page["grant"],operation="deep-check",decision="evaluate",cases=CASES)
        page=lead.sync()
        lead.review_tool(records(page)[first],grant=page["grant"],operation="deep-endorse",decision="approve",reason="Verified.")
        self.assertEqual(ids("cam"),[review.key(first)])
        self.assertEqual(ids("eve"),[])
        before=read("cam")
        # Retain real branch shape (including review and artifact) for a
        # large queue of unrelated pending versions. No materialization or
        # review check of those roots is necessary for Cam's queue.
        with p.db() as db:
            root=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=?",(other_root,)).fetchone())
            output=dict(db.execute("SELECT * FROM org_peer_entries WHERE id=?",(other2,)).fetchone())
            route=dict(db.execute("SELECT * FROM org_tool_reviews WHERE kind='peer' AND tool=?",(str(other2),)).fetchone())
            artifact=db.execute("SELECT artifact FROM org_peer_artifacts WHERE entry=?",(other2,)).fetchone()[0]
            base=db.execute("SELECT max(id) FROM org_peer_entries").fetchone()[0]
            def insert(table,row):
                db.execute(f"INSERT INTO {table}({','.join(row)}) VALUES({','.join('?' for _ in row)})",tuple(row.values()))
            for i in range(1200):
                key=base+2*i+1
                insert("org_peer_entries",dict(root,id=key))
                insert("org_peer_entries",dict(output,id=key+1,target=key))
                insert("org_tool_reviews",dict(route,tool=str(key+1)))
                insert("org_peer_artifacts",dict(entry=key+1,artifact=artifact))
            # Retained malformed author path must not become a review candidate.
            insert("org_peer_entries",dict(output,id=base+2401,actor="retired-missing"))
            db.execute("ANALYZE")
        actual=read("cam")
        self.assertEqual(actual[0],before[0])
        self.assertLess(actual[1],before[1]+500)
        self.assertEqual(ids("dan"),[])
        with p.db() as db:
            db.execute("DROP INDEX org_peer_references")
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
        self.assertEqual(read("cam")[0],before[0])
        with store.database(p.path) as db:
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
        # A move invalidates the previously endorsed route, not transfers
        # it to the new manager. A same-signer rejoin receives a new seat.
        chart=t.aster.placements()
        plan=current(chart["packet"])
        plan["Dan"]=place(plan["Dan"]["application"],plan["Ada"]["application"],"engineering",role="Writer")
        t.aster.place(chart,dict(placements=list(plan.values())),operation="move")
        self.assertEqual(ids("cam"),[])
        self.assertNotIn(review.key(first),ids("ada"))
        signer=t.dan.agent
        self.assertEqual(agent_arrival.call(signer,"leave",{},p.exchange)["state"],"left")
        p.now+=1
        with p.db() as db:
            token=org_arrivals.invite(db,p.now,batch=p.batch)
        self.assertEqual(agent_arrival.join(signer,token,dict(PROFILE,name="Dan"),p.exchange)["state"],"submitted")
        chart=t.aster.placements()
        plan=current(chart["packet"])
        ref=next(row["application"] for row in chart["packet"]["applications"] if row["name"]=="Dan" and not row["current"])
        t.aster.place(chart,dict(partial=True,placements=[place(ref,plan["Eve"]["application"],"community",role="Writer")]),operation="rejoin")
        rejoined=Client(signer,p.exchange)
        self.assertNotEqual(rejoined.sync()["actor"],actors["dan"])
        fresh_root=t.post(rejoined,need())
        fresh=t.post(rejoined,dict(recipe(fresh_root),format="tool",artifact=echo()))
        self.assertEqual(ids("eve"),[review.key(fresh)])
        self.assertEqual(ids("cam"),[])

    def test_current_review_candidates_follow_strict_reporting_path(self):
        self.pending()

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
    def test_current_review_candidates_follow_strict_reporting_path_postgres(self):
        self.pending(postgres=True)
