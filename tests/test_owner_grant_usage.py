"""Actual owner Learning lifetime usage on current and retained service permissions."""
from hashlib import sha256
import os
from unittest import TestCase, skipUnless

from studio import cloud_learning, org_grants as grants, org_store as store
from tests import test_peer_services


class Scenario:
    postgres=False

    def setUp(self):
        f=self.fixture=test_peer_services.SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp(postgres=self.postgres)
        self.addCleanup(f.transport.assert_not_called)
        self.workspace=f.w
        f.share()
        self.approve()
        if self.postgres:
            from studio import pg_workspace
            self.assertIsInstance(self.workspace.service.swarm.db_path,pg_workspace.Workspace)

    def approve(self, hours=24*30):
        f,w=self.fixture,self.workspace
        self.current=f.approve(dict(f.permission(),day_limit=1000,limit_micros=10000000,
                                    expires_at=w.now+3600*hours))['id']
        return self.current

    def claims(self):
        w,g=self.workspace,self.current
        ids=[]
        with w.db(write=True) as db:
            actor,action,target=db.execute('SELECT actor,action,target FROM org_grants WHERE id=?',(g,)).fetchone()
            # Genuine local reservations and settlement state; never dispatch.
            for i,(outcome,spent) in enumerate((('succeeded',25),('failed',None),('unknown',12),('pending',None),('failed',0))):
                claim=grants.claim(db,w.now,actor,action,target,f'fixture-request-{g}-{i}',
                                  max_micros=80,evidence=f'fixture-evidence-{g}-{i}',grant_id=g)
                self.assertIsNotNone(claim)
                ids.append(claim)
                if outcome!='pending':
                    self.assertTrue(grants.finish(db,w.now,claim,outcome,spent_micros=spent,receipt=f'fixture-receipt-{g}-{i}'))
        return ids

    def insert(self, db, table, template, changes):
        columns=list(template)
        db.executemany('INSERT INTO '+table+'('+','.join(columns)+') VALUES('+','.join('?' for _ in columns)+')',
            (tuple(dict(template,**change)[k] for k in columns) for change in changes))

    def clone_claims(self, db, source, targets, at):
        row=dict(db.execute('SELECT * FROM org_grant_claims WHERE id=?',(source,)).fetchone())
        expense=dict(db.execute('SELECT * FROM org_cost_usage WHERE usage_ref=?',(f'operation:{source}',)).fetchone())
        start=db.execute('SELECT max(id) FROM org_grant_claims').fetchone()[0]+1
        targets=list(targets)
        def token(k):return sha256(f'fixture:{k}'.encode()).hexdigest()
        self.insert(db,'org_grant_claims',row,(dict(id=start+i,grant_id=g,request_id=token(start+i),
            evidence=token(start+i+len(targets)),started=at(g,i),reported=at(g,i)+1 if row['reported'] is not None else None,
            receipt=token(start+i+2*len(targets)) if row['receipt'] else '') for i,g in enumerate(targets)))
        self.insert(db,'org_cost_usage',expense,(dict(usage_ref=f'operation:{start+i}',charge_ref=f'operation:{start+i}',
            started=at(g,i)) for i,g in enumerate(targets)))

    def archive(self, source, count, receipt=None):
        w=self.workspace
        with w.db(write=True) as db:
            grant=dict(db.execute('SELECT * FROM org_grants WHERE id=?',(source,)).fetchone())
            member=dict(db.execute('SELECT * FROM org_grant_members WHERE grant_id=?',(source,)).fetchone())
            first=db.execute('SELECT max(id) FROM org_grants').fetchone()[0]+1
            keys=range(first,first+count)
            def at(k):return w.now-2*store.DAY-(k-first)*3601
            # Retained snapshots model successive expired/revoked genuine
            # permissions, keeping their original reporting and usage shape.
            self.insert(db,'org_grants',grant,(dict(id=k,created_at=at(k),expires_at=at(k)+3600) for k in keys))
            self.insert(db,'org_grant_members',member,(dict(grant_id=k) for k in keys))
            if source in grants.managed(db):
                db.executemany('INSERT INTO org_managed_grants VALUES(?)',((k,) for k in keys))
            if receipt is not None:
                self.clone_claims(db,receipt,keys,lambda g,i:at(g))

    def owner(self):
        w=self.workspace
        trace=[]
        with w.db() as db:
            db.execute('PRAGMA query_only=ON')
            before=db.total_changes
            db.set_trace_callback(trace.append)
            try:
                page=cloud_learning.view(db,w.now,deployment=self.fixture.deployment)
            finally:
                db.set_trace_callback(None)
            self.assertEqual(db.total_changes,before)
        return page,sum('sum(spent_micros)' in query and 'FROM org_grant_claims' in query for query in trace)

    def amounts(self, page):
        return {g['id']:(g['status'],g['spent_micros'],g['held_micros']) for g in page['grants']}

    def test_owner_grants_use_one_exact_lifetime_aggregate(self):
        f,w=self.fixture,self.workspace
        initial,_=self.owner()
        self.assertEqual(self.amounts(initial),{self.current:('active',0,0)})
        receipts=self.claims();revoked=self.current
        f.revoke()
        expired=self.approve(hours=1);expired_receipts=self.claims()
        w.now+=3601
        current=self.approve();self.claims()
        self.archive(revoked,600);self.archive(expired,600)
        for receipt in receipts:
            self.archive(revoked,120,receipt)
        for receipt in expired_receipts:
            self.archive(expired,120,receipt)
        page,aggregates=self.owner()
        amounts=self.amounts(page)
        self.assertEqual(amounts[revoked],('revoked',37,228))
        self.assertEqual(amounts[expired],('expired',37,228))
        self.assertEqual(amounts[current],('active',37,228))
        self.assertEqual(len(amounts),2403)
        # Compare every visible lifetime amount to the still-authoritative
        # per-grant budget check, including zero receipts, failed unknown prices,
        # partial unknown charges, and unresolved pending claims after expiry.
        with w.db() as db:
            for ident,(_,spent,held) in amounts.items():
                self.assertEqual((spent,held),tuple(grants._usage(db,w.now,ident)[:2]))
        self.assertEqual(aggregates,1)
        # The aggregate is a read, not a cached amount or schema migration.
        # A late real receipt after revocation still changes only its totals.
        with w.db(write=True) as db:
            self.assertTrue(grants.finish(db,w.now,receipts[2],'succeeded',spent_micros=20,receipt='late'))
            self.assertTrue(grants.finish(db,w.now,receipts[1],'failed',spent_micros=0))
            db.execute('DROP INDEX org_grant_usage')
        updated,aggregates=self.owner()
        self.assertEqual(self.amounts(updated),amounts|{revoked:('revoked',45,80)})
        self.assertEqual(aggregates,1)
        with w.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM pragma_index_list('org_grant_claims') WHERE name='org_grant_usage'").fetchone())

    def test_one_busy_current_grant_keeps_lifetime_and_daily_limits(self):
        w=self.workspace
        receipts=self.claims()
        created=w.now
        w.now+=13*store.DAY
        with w.db(write=True) as db:
            # 1,000 settled receipts on each of 12 preceding days within the
            # still-current, genuinely issued 30-day permission.
            self.clone_claims(db,receipts[0],[self.current]*12000,
                              lambda grant,i:created+(1+i//1000)*store.DAY+i%1000)
            db.execute('ANALYZE')
            self.assertEqual(tuple(grants._usage(db,w.now,self.current)),(300037,228,1001))
        page,aggregates=self.owner()
        self.assertEqual(self.amounts(page),{self.current:('active',300037,228)})
        self.assertEqual(aggregates,1)


class OwnerGrantUsage(Scenario,TestCase):
    pass


@skipUnless(os.getenv('STUDIO_TEST_PG_URL'),'Use isolated loopback PostgreSQL.')
class PostgresOwnerGrantUsage(Scenario,TestCase):
    postgres=True
