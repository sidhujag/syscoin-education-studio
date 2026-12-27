"""Native grant and expense invariants using actual PostgreSQL, no provider."""
from hashlib import sha256
from unittest import TestCase

from studio import org_cost_sources, org_expenses, org_grants, org_learning, org_requests
from studio import org_service_receipts, org_store, org_study_expenses, pg_org
from tests.pg_fixture import pg_pool

NOW=1800000000
ACTOR="coordinator"
TARGET="service:synthetic"
ACTION="service_read"


def _grant(db):
    return org_grants.manage(db,NOW,dict(action="grant",operation=ACTION,target=TARGET,
        actor=ACTOR,team=False,day_limit=4,expires_at=NOW+3600,max_micros=80,limit_micros=200,
        evidence="Exact fixture receipt",remedy="Check original",confirm=True,managed=True),
        [dict(action=ACTION,target=TARGET)])


def _bootstrap(db):
    org_store.install_core(db)
    org_store.seed_core(db,NOW)
    org_expenses.install(db)
    org_grants.install(db)
    org_requests.install(db)
    org_service_receipts.install(db)
    org_learning.install(db)
    org_study_expenses.install(db)


class Accounting(TestCase):
    def test_native_reservation_unknown_replay_late_price_and_missing_pin(self):
        with pg_pool() as pool, pool.connection() as pg:
            db=pg_org.Database(pg,write=True)
            _bootstrap(db)
            grant=_grant(db)
            self.assertIn(grant["id"],org_grants.managed(db))
            claim=org_grants.claim(db,NOW,ACTOR,ACTION,TARGET,"request-one",evidence="proof-one",max_micros=80)
            self.assertIs(type(claim),int)
            self.assertIsNone(org_grants.claim(db,NOW,ACTOR,ACTION,TARGET,"request-one",evidence="proof-one",max_micros=80))
            self.assertEqual(org_grants._usage(db,NOW,grant["id"]),(0,80,1))
            self.assertTrue(org_grants.finish(db,NOW+1,claim,"unknown",spent_micros=12))
            self.assertEqual(org_grants._usage(db,NOW,grant["id"]),(12,68,1))
            self.assertTrue(org_grants.finish(db,NOW+2,claim,"unknown",spent_micros=5))
            self.assertEqual(org_grants._usage(db,NOW,grant["id"]),(12,68,1))
            receipt=f"operation:{claim}"
            self.assertEqual(org_cost_sources.cumulative(db,receipt),(12,True))
            self.assertEqual(org_grants.manage(db,NOW+3,dict(action="revoke",**grant),[]),
                             dict(id=grant["id"],revision=2))
            self.assertFalse(org_grants.current(db,NOW+3,claim))
            self.assertTrue(org_grants.finish(db,NOW+4,claim,"succeeded",spent_micros=40,receipt="final"))
            self.assertFalse(org_grants.finish(db,NOW+5,claim,"succeeded",spent_micros=80))
            self.assertEqual(org_grants._usage(db,NOW,grant["id"]),(40,0,1))
            view=org_grants.view(db,NOW)[0]
            self.assertEqual((view["status"],view["spent_micros"],view["held_micros"]),("revoked",40,0))
            self.assertIs(type(view["spent_micros"]),int)
            self.assertEqual(org_cost_sources.cumulative(db,receipt),(40,False))
            db.execute("DELETE FROM org_cost_usage WHERE usage_ref=%s",(receipt,))
            self.assertEqual(org_cost_sources.cumulative(db,receipt),(None,True))
            self.assertNotIn(receipt,org_cost_sources.usage_prices(db,[]))
            self.assertIsNone(db.execute("SELECT 1 FROM org_cost_usage WHERE usage_ref=%s",(receipt,)).fetchone())

    def test_native_unknown_review_receipt_and_invoice_allocation(self):
        with pg_pool() as pool, pool.connection() as pg:
            db=pg_org.Database(pg,write=True)
            _bootstrap(db)
            grant=_grant(db)
            selected=dict(target=TARGET,action=ACTION,grant_id=grant["id"],connection="synthetic")
            plan=dict(max_micros=80,digest="a"*64,operation="inspect")
            live=db.execute("SELECT * FROM org_members WHERE id=%s",(ACTOR,)).fetchone()
            request=org_requests.enqueue(db,NOW,live,selected,plan,"{}","peer:request")
            row=db.execute("SELECT claim FROM org_service_requests WHERE id=%s",(request,)).fetchone()
            self.assertTrue(org_grants.finish(db,NOW+1,row["claim"],"unknown"))
            db.execute("UPDATE org_service_requests SET state='unknown',updated=%s WHERE id=%s",(NOW+1,request))
            review,=org_service_receipts.reviews(db)
            self.assertEqual(review["id"],request)
            self.assertIsNone(review["spent_micros"])
            data=dict(action="service_review",id=request,binding=review["binding"],observation="recorded",
                      evidence=sha256(b"actual synthetic observation").hexdigest(),confirm=True)
            self.assertEqual(org_service_receipts.record(db,NOW+2,data),dict(id=request,status="reviewed",observation="recorded",evidence=data["evidence"]))
            reviewed,=org_service_receipts.reviews(db)
            self.assertNotIn("binding",reviewed)
            with self.assertRaises(org_store.Conflict):
                org_service_receipts.record(db,NOW+2,data)
            self.assertEqual(org_grants._usage(db,NOW,grant["id"]),(0,80,1))
            # Two current study reports explicitly allocate one invoice.
            def study(metric, pin=True):
                key=db.execute("""INSERT INTO org_studies(author,lead,scope,metric,source,design,start,"end",created,updated)
                    VALUES(%s,%s,'live:scope',%s,'owner','{}',%s,%s,%s,%s) RETURNING id""",
                    (ACTOR,ACTOR,metric,NOW,NOW+100,NOW,NOW)).fetchone()[0]
                if pin:
                    org_expenses.bind(db,NOW,f"study:{key}","studies",ACTOR)
                return db.execute("SELECT * FROM org_studies WHERE id=%s",(key,)).fetchone()
            a,b=study("onboarding_completion"),study("return_7d")
            self.assertEqual(org_study_expenses.record(db,a,dict(expense_ref="Invoice 77",allocation_micros=40),"a","sample a",100),40)
            self.assertEqual(org_study_expenses.record(db,b,dict(expense_ref="Invoice 77",allocation_micros=60),"b","sample b",100),60)
            bill,=org_study_expenses.rollup(db)
            self.assertEqual((bill[1],bill[2],bill[3]),(100,{a["id"]:40,b["id"]:60},False))
            with self.assertRaises(org_store.Conflict):
                org_study_expenses.record(db,b,dict(expense_ref="Invoice 77",allocation_micros=1),"c","sample c",100)
            missing=study("question_resolution",False)
            with self.assertRaises(org_store.Conflict):
                org_study_expenses.record(db,missing,{},"missing","sample missing",20)
            self.assertEqual(len(org_study_expenses.rollup(db)),1)
