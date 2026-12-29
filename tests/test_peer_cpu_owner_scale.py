"""Actual owner CPU inventory with older current grants and settled grant history."""
import os
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peer_compute as cpu, org_store as store
from studio.agent_peer_compute import Client
from tests import test_peer_compute as fixture
from tests.native_pg_metrics import measure_reads,index_exists,trace_statements


class OwnerCPUInventory(TestCase):
    def fixture(self):
        from studio import cloud_assembly, pg_workspace
        from tests.peer_workspace import peer_workspace
        w=self.enterContext(peer_workspace())
        def api(data=None):
            return (cloud_assembly.status(w.service) if data is None else
                    cloud_assembly.change(w.service,data,authorize=lambda:True))
        self.f=f=SimpleNamespace(batch=w.batch,member=w.members[0],agent=w.reopen(0))
        self.i=i=SimpleNamespace(service=w.service,path=w.workspace,db=w.db,api=api,
                                 now=w.now,agent=w.founder,send=w.transport)
        self.assertIsInstance(i.path,pg_workspace.Workspace)
        with i.db(True) as db:
            fixture.sample(db,i.now)
        self.worker=Client(f.agent,i.send)
        self.manager=Client(i.agent,i.send)
        self.old=self.approve(f.member,"old-grant")
        self.old_job=self.queued("old-job")
        i.api(dict(action="compute_revoke",batch=f.batch,id=self.old,operation="revoke-old"))
        self.active=self.approve(f.member,"current-grant")
        self.current_job=self.queued("current-job")
        self.root_active=self.approve("coordinator","root-grant")

    def approve(self,actor,operation):
        seat=next(r for r in self.i.api()["compute"]["actors"] if r["actor"]==actor)
        packet=self.i.api(dict(action="compute_grant",batch=self.f.batch,actor=actor,scope=seat["scope"],
            slot=fixture.SLOT,revision=1,limit=2,minutes=20,operation=operation))
        return next(r["id"] for r in packet["compute"]["grants"] if r["actor"]==actor and r["state"]=="active")

    def queued(self,operation):
        # Synthetic signed request only; no worker is run or program executed.
        token=self.worker.status()["grants"][0]["grant"]
        return self.worker.submit(grant=token,purpose=fixture.PURPOSE,
                                  program=fixture.PROGRAM,operation=operation)["id"]

    @staticmethod
    def counts_queries(statements):
        return [q for q in statements if "org_peer_cpu_jobs" in q and "GROUP BY state" in q]

    def assert_counts(self, grants):
        # Independent set aggregate checks all returned counts, including
        # no-job historical grants and the original claimed→queued display.
        states=("queued","claimed","running","completed","failed","unknown","cancelled")
        expected={g["id"]:dict.fromkeys(states,0) for g in grants}
        with self.i.db() as db:
            for key,state,n in db.execute("""SELECT grant_id,state,count(*) FROM org_peer_cpu_jobs
                WHERE grant_id = ANY(%s::bigint[]) GROUP BY grant_id,state""",(list(expected),)):
                expected[key][state]=n
        for grant in grants:
            counts=expected[grant["id"]]
            counts["queued"]+=counts.pop("claimed")
            self.assertEqual({k:grant[k] for k in counts},counts)

    def owner(self):
        with measure_reads() as work:
            packet=self.i.api()
        counts=self.counts_queries(work.statements)
        self.assertEqual(len(counts),1)
        self.assertIn("CROSS JOIN LATERAL",counts[0])
        self.assert_counts(packet["compute"]["grants"])
        self.assertTrue(any("UNION ALL SELECT id FROM org_peer_cpu_grants" in q
                            for q in work.statements))
        self.assertFalse(any(q.lstrip().upper().startswith(("INSERT ","UPDATE ","DELETE ","CREATE ","DROP "))
                             for q in work.statements))
        return packet,work.blocks

    def actor_scopes(self, packet, *, physical=False):
        with self.i.db() as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            view=cpu._View(db,self.i.now,self.i.service.config.deployment)
            expected=[view.actor(a,prior=db.execute("""SELECT * FROM org_peer_cpu_grants
                       WHERE actor=%s ORDER BY id DESC LIMIT 1""",(a,)).fetchone()) for a in view.members]
            self.assertEqual([view.actor(a) for a in view.members],expected)
            self.assertEqual(expected,packet["compute"]["actors"])
            with measure_reads() as work:
                self.assertEqual(view.actors(),expected)
            self.assertLessEqual(len(work.statements),4)
            self.assertEqual(sum("JOIN LATERAL (SELECT * FROM org_peer_cpu_grants" in q for q in work.statements),1)
            if physical and index_exists(db,"org_peer_cpu_actor"):
                def nodes(plan):
                    yield plan
                    for child in plan.get("Plans",()):
                        yield from nodes(child)
                [scan]=[n for p in work.plans for n in nodes(p) if n.get("Relation Name")=="org_peer_cpu_grants"]
                self.assertEqual((scan.get("Index Name"),scan["Actual Loops"]),("org_peer_cpu_actor",len(view.members)))
                self.assertLessEqual(sum(scan.get(k,0) for k in ("Actual Rows","Rows Removed by Filter",
                    "Rows Removed by Index Recheck")),1)

    def history(self):
        with self.i.db(True) as db:
            # Clear versions from approving and revoking the sample grants before
            # adding history. An older transaction can otherwise make PostgreSQL
            # defer both rebuilt indexes even though the grants are identical.
            db.execute("CLUSTER org_peer_cpu_grants USING org_peer_cpu_grants_pkey")
            row=dict(db.execute("SELECT * FROM org_peer_cpu_grants WHERE id=%s",(self.old,)).fetchone())
            columns=[key for key in row if key!="id"]
            insert="INSERT INTO org_peer_cpu_grants("+",".join(columns)+") VALUES("+",".join("%s" for _ in columns)+")"
            def values(**fields):
                current=dict(row,**fields)
                return tuple(current[key] for key in columns)
            older=[]
            for actor,created,expires in (("former-fixture",self.i.now-60,self.i.now+60),
                                          ("boundary-fixture",self.i.now-60,self.i.now),
                                          ("future-fixture",self.i.now+1,self.i.now+1200)):
                older.append(db.execute(insert+" RETURNING id",values(actor=actor,created=created,expires=expires,
                    revoked=0,revoker="",reason="")).fetchone()[0])
            stale,boundary,future=older
            # Sequential, old revoked or expired permissions, not overlapping
            # current authority. Only the genuine approvals above have jobs.
            start=db.execute("SELECT max(id) FROM org_peer_cpu_grants").fetchone()[0]
            def archived(n):
                created=self.i.now-(n+4)*1200
                revoked=created+1 if n%2 else 0
                return values(created=created,expires=created+1200,revoked=revoked,
                              revoker="owner" if revoked else "",reason="Revoked by owner." if revoked else "")
            db.executemany(insert,(archived(n) for n in range(24000)))
            db.execute("ANALYZE org_peer_cpu_grants,org_peer_cpu_jobs")
            return stale,boundary,future,start+24000

    def exercise(self):
        self.fixture()
        initial,small=self.owner()
        self.actor_scopes(initial)
        initial_ids=[r["id"] for r in initial["compute"]["grants"]]
        self.assertEqual(initial_ids,sorted({self.old,self.active,self.root_active},reverse=True))
        self.assertIn(self.old_job,[r["id"] for r in initial["compute"]["jobs"]])
        self.assertIn(self.current_job,[r["id"] for r in initial["compute"]["jobs"]])
        stale,boundary,future,last=self.history()

        def check(packet):
            grants=packet["compute"]["grants"]
            expected=sorted(set(range(last-63,last+1))|{self.active,self.root_active,stale,future},reverse=True)
            self.assertEqual([r["id"] for r in grants],expected)
            self.assertNotIn(boundary,expected)
            self.assertEqual({r["id"]:r["state"] for r in grants if r["id"] in (stale,future)},
                             {stale:"stale",future:"stale"})
            self.assertEqual([r["id"] for r in packet["compute"]["jobs"]],[self.current_job])

        current,work=self.owner()
        self.actor_scopes(current,physical=True)
        check(current)
        # An older restored store still reads exact receipts, without installing
        # an index from the owner page. Compare the entire owner response.
        with self.i.db(True) as db:
            db.execute("DROP INDEX org_peer_cpu_current_permissions")
        legacy,legacy_work=self.owner()
        self.assertEqual(legacy,current)
        self.actor_scopes(legacy,physical=True)
        self.assertGreater(legacy_work,small)
        self.assertLess(work,legacy_work)
        # The independent latest-per-actor index may also be absent in a
        # restored read-only image; keep the earlier index gate unchanged.
        with self.i.db(True) as db:
            db.execute("DROP INDEX org_peer_cpu_actor")
        actor_legacy,_=self.owner()
        self.assertEqual(actor_legacy,current)
        self.actor_scopes(actor_legacy)
        with self.i.db() as db:
            self.assertFalse(index_exists(db,"org_peer_cpu_current_permissions"))
            self.assertFalse(index_exists(db,"org_peer_cpu_actor"))

        # Ordinary existing signed status/overview owns the existing legacy
        # migration. Manager authority and job records are still exact.
        with trace_statements() as statements:
            manager=self.manager.overview()
        self.assertEqual(len(self.counts_queries(statements)),1)
        self.assert_counts(manager["grants"])
        self.assertIn(self.active,[r["id"] for r in manager["grants"]])
        self.assertTrue(all(r["actor"]==self.f.member for r in manager["grants"]))
        self.assertEqual([r["id"] for r in manager["jobs"]],[self.current_job])
        with self.i.db(True) as db:
            self.assertFalse(index_exists(db,"org_peer_cpu_current_permissions"))
            db.execute(cpu._PERMISSIONS_INDEX)
            db.execute("CREATE INDEX org_peer_cpu_actor ON org_peer_cpu_grants(actor,id)")
            db.execute("ANALYZE org_peer_cpu_grants,org_peer_cpu_jobs")
        final,final_work=self.owner()
        self.assertEqual(final,current)
        self.assertLess(final_work,legacy_work)
        self.actor_scopes(final,physical=True)
        self.i.service.swarm.org_api_request.assert_not_called()

    def test_owner_cpu_report_seeks_exact_recent_and_unexpired_grants(self):
        from tests.pg_fixture import pg_pool
        import psycopg
        # Keep a real unrelated transaction open across setup and both
        # index rebuilds, as when another test shares this server.
        with pg_pool() as pressure, psycopg.connect(pressure.fixture_dsn) as holder:
            holder.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ")
            self.assertIsNotNone(holder.execute("SELECT pg_current_xact_id()").fetchone()[0])
            self.exercise()
