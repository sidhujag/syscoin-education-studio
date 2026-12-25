"""Actual owner CPU inventory with older current grants and settled grant history."""
import os
from contextlib import contextmanager
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import org_peer_compute as cpu, org_store as store
from studio.agent_peer_compute import Client
from tests import test_peer_compute as fixture, test_peer_resources


class OwnerCPUInventory(TestCase):
    def fixture(self,postgres):
        if postgres:
            # Use the real persisted workspace's ordinary trusted owner
            # entrypoint; the local HTTP fixture has a synthetic session pool.
            from studio import cloud_assembly, pg_workspace
            from tests.peer_workspace import peer_workspace
            w=self.enterContext(peer_workspace(postgres=True))
            def api(data=None):
                return (cloud_assembly.status(w.service) if data is None else
                        cloud_assembly.change(w.service,data,authorize=lambda:True))
            self.f=f=SimpleNamespace(batch=w.batch,member=w.members[0],agent=w.reopen(0))
            self.i=i=SimpleNamespace(service=w.service,path=w.workspace,db=w.db,api=api,
                                     now=w.now,agent=w.founder,send=w.transport)
            self.assertIsInstance(i.path,pg_workspace.Workspace)
        else:
            self.f=f=test_peer_resources.Resources()
            self.addCleanup(f.doCleanups)
            f.setUp()
            self.i=i=f.f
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

    def owner(self,indexed):
        database=store.database
        work,queries=[],[]
        @contextmanager
        def counted(path,write=False):
            with database(path,write=write) as db:
                prior=db.total_changes
                db.set_progress_handler(lambda:work.append(1) or 0,100)
                db.set_trace_callback(queries.append)
                try:
                    yield db
                finally:
                    db.set_progress_handler(None,0)
                    db.set_trace_callback(None)
                    self.assertEqual(db.total_changes,prior)
        with patch.object(store,"database",counted):
            packet=self.i.api()
        self.assertEqual(any("UNION ALL SELECT id FROM org_peer_cpu_grants INDEXED BY org_peer_cpu_current_permissions" in q
                             for q in queries),indexed)
        return packet,len(work)

    def actor_scopes(self, packet, *, fallback=False):
        with self.i.db() as db:
            db.execute("PRAGMA query_only=ON")
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
            view=cpu._View(db,self.i.now,self.i.service.config.deployment)
            expected=[view.actor(a) for a in view.members]
            self.assertEqual(expected,packet["compute"]["actors"])
            queries=[]
            db.set_trace_callback(queries.append)
            try:
                self.assertEqual(view.actors(),expected)
            finally:
                db.set_trace_callback(None)
            indexed=db.execute("SELECT 1 FROM pragma_index_list('org_peer_cpu_grants') WHERE name='org_peer_cpu_actor'").fetchone()
            if indexed:
                # The table-valued index pragma adds a trace event of its own.
                self.assertLessEqual(len(queries),4)
                self.assertEqual(sum("JOIN org_peer_cpu_grants g ON g.id=(" in sql for sql in queries),1)
            else:
                self.assertTrue(any("WHERE actor=" in sql and "ORDER BY id DESC LIMIT 1" in sql
                                    for sql in queries))
                self.assertFalse(any("JOIN org_peer_cpu_grants g ON g.id=(" in sql for sql in queries))
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            if fallback:
                db.commit()
                self.assertFalse(db.in_transaction)
                self.assertEqual(view.actors(),expected)

    def history(self):
        with self.i.db(True) as db:
            row=dict(db.execute("SELECT * FROM org_peer_cpu_grants WHERE id=?",(self.old,)).fetchone())
            columns=[key for key in row if key!="id"]
            insert="INSERT INTO org_peer_cpu_grants("+",".join(columns)+") VALUES("+",".join("?" for _ in columns)+")"
            def values(**fields):
                current=dict(row,**fields)
                return tuple(current[key] for key in columns)
            older=[]
            for actor,created,expires in (("former-fixture",self.i.now-60,self.i.now+60),
                                          ("boundary-fixture",self.i.now-60,self.i.now),
                                          ("future-fixture",self.i.now+1,self.i.now+1200)):
                older.append(db.execute(insert,values(actor=actor,created=created,expires=expires,
                    revoked=0,revoker="",reason="")).lastrowid)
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
            return stale,boundary,future,start+24000

    def exercise(self,postgres):
        self.fixture(postgres)
        initial,small=self.owner(indexed=True)
        self.actor_scopes(initial,fallback=True)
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

        current,work=self.owner(indexed=True)
        self.actor_scopes(current)
        check(current)
        # An older restored store still reads exact receipts, without installing
        # an index from the owner page. Compare the entire owner response.
        with self.i.db(True) as db:
            db.execute("DROP INDEX org_peer_cpu_current_permissions")
        legacy,legacy_work=self.owner(indexed=False)
        self.assertEqual(legacy,current)
        self.actor_scopes(legacy,fallback=True)
        self.assertGreater(legacy_work,small+1000)
        self.assertLess(work,legacy_work//2)
        # The independent latest-per-actor index may also be absent in a
        # restored read-only image; keep the earlier index gate unchanged.
        with self.i.db(True) as db:
            db.execute("DROP INDEX org_peer_cpu_actor")
        actor_legacy,_=self.owner(indexed=False)
        self.assertEqual(actor_legacy,current)
        self.actor_scopes(actor_legacy,fallback=True)
        with self.i.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_cpu_current_permissions'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_cpu_actor'").fetchone())

        # Ordinary existing signed status/overview owns the existing legacy
        # migration. Manager authority and job records are still exact.
        manager=self.manager.overview()
        self.assertIn(self.active,[r["id"] for r in manager["grants"]])
        self.assertTrue(all(r["actor"]==self.f.member for r in manager["grants"]))
        self.assertEqual([r["id"] for r in manager["jobs"]],[self.current_job])
        with self.i.db(True) as db:
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_peer_cpu_current_permissions'").fetchone())
            db.execute("CREATE INDEX org_peer_cpu_actor ON org_peer_cpu_grants(actor,id)")
            db.execute("ANALYZE")
        final,final_work=self.owner(indexed=True)
        self.assertEqual(final,current)
        self.assertLess(final_work,legacy_work//2)
        self.i.service.swarm.org_api_request.assert_not_called()

    def test_owner_cpu_report_seeks_exact_recent_and_unexpired_grants(self):
        self.exercise(postgres=False)

    @skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Requires isolated loopback Postgres.")
    def test_owner_cpu_report_seeks_exact_recent_and_unexpired_grants_postgres(self):
        self.exercise(postgres=True)
