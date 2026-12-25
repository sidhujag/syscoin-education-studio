"""Current signed service receipts: the owner review page skips settled history."""
from hashlib import sha256
from unittest import TestCase

from studio import cloud_learning, org_expenses, org_grants, org_requests
from studio import org_service_receipts, org_store as store
from tests.test_peer_services import PowerLoss, SignedServices


class ServiceReviewHistory(TestCase):
    def pressure(self, postgres=False):
        f=SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp(postgres=postgres)
        w=f.w
        f.share()
        f.approve(dict(f.permission(),expires_at=w.now+80*store.DAY,
                       day_limit=1000,limit_micros=3000000))
        menu=f.menu()
        service,=menu["services"]

        def submit(operation):
            data=dict(action="preview",grant=menu["grant"],grant_id=service["grant_id"],
                revision=service["revision"],target=service["target"],method="check",
                arguments=dict(id=operation),purpose="Verify the release candidate.")
            preview=f.call(data)
            return f.call(dict(data,action="request",digest=preview["digest"],operation=operation))["id"]

        f.transport.return_value=(400,b'{}')
        failed=submit("ordinary-failed")
        self.assertTrue(f.tick())
        self.assertFalse(f.tick())

        def uncertain(operation):
            f.transport.side_effect=PowerLoss
            key=submit(operation)
            with self.assertRaises(PowerLoss):
                f.tick()
            w.now+=121
            self.assertTrue(f.tick())
            self.assertFalse(f.tick())
            f.transport.side_effect=None
            return key

        def read():
            with w.db() as db:
                db.execute("PRAGMA query_only=ON")
                return cloud_learning.view(db,w.now,deployment=f.deployment)["service_reviews"]

        def measure():
            with w.db() as db:
                db.execute("PRAGMA query_only=ON")
                counts=[]
                previous=None
                # First read includes the cold schema/statistics load (some
                # SQLite builds hydrate STAT4 samples after ANALYZE). Measure
                # the same actual query again on this snapshot to isolate work.
                for _ in range(2):
                    ticks=[]
                    db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                    try:
                        rows=org_service_receipts.reviews(db)
                    finally:
                        db.set_progress_handler(None,0)
                    if previous is not None:
                        self.assertEqual(rows,previous)
                    counts.append(len(ticks))
                    previous=rows
                return tuple(counts),rows

        reviewed=uncertain("reviewed-unknown")
        before,=read()
        self.assertEqual((before["id"],before["state"]),(reviewed,"unknown"))
        self.assertIn("binding",before)
        note=dict(action="service_review",id=reviewed,binding=before["binding"],
            observation="declined",evidence=sha256(b"reviewed service receipt").hexdigest(),
            confirm=True,request_id="stated-owner-observation")
        with w.db(write=True) as db:
            decision=cloud_learning.decide(db,w.now,note,deployment=f.deployment)
            row=db.execute("SELECT * FROM org_service_requests WHERE id=?",(reviewed,)).fetchone()
            org_requests.report(db,row,w.now,"withheld",spent=25,
                                receipt=sha256(b"synthetic late receipt").hexdigest())
        self.assertEqual(decision["result"]["status"],"reviewed")
        pending=uncertain("unreviewed-unknown")
        expected=read()
        self.assertEqual([r["id"] for r in expected],[pending,reviewed])
        self.assertEqual((expected[0]["state"],expected[1]["state"]),("unknown","withheld"))
        self.assertNotIn("binding",expected[1])
        small,actual=measure()
        self.assertEqual(actual,expected)

        with w.db(write=True) as db:
            old=dict(db.execute("SELECT * FROM org_service_requests WHERE id=?",(failed,)).fetchone())
            claim=dict(db.execute("SELECT * FROM org_grant_claims WHERE id=?",(old["claim"],)).fetchone())
            self.assertEqual((old["state"],claim["outcome"]),("failed","failed"))
            # Scale the genuine terminal receipt shape within one real grant's
            # 80-day, 1000/day and 3M-micro budget. All proof IDs are independent.
            cf=[k for k in claim if k!="id"]
            rf=[k for k in old if k!="id"]
            ids=[]
            for i in range(4000):
                when=old["created"]+1000+216*i
                request="peer:"+sha256(f"retained request {i}".encode()).hexdigest()
                proof=sha256(f"retained proof {i}".encode()).hexdigest()
                receipt=sha256(f"retained receipt {i}".encode()).hexdigest()
                c=dict(claim,request_id=org_grants._digest(request),evidence=org_grants._digest(proof),
                    started=when,reported=when+1,receipt=org_grants._digest(receipt))
                key=db.execute(f"INSERT INTO org_grant_claims({','.join(cf)}) VALUES({','.join('?' for _ in cf)})",
                               tuple(c[k] for k in cf)).lastrowid
                org_expenses.bind(db,when,f"operation:{key}",old["action"],old["actor"])
                r=dict(old,request=request,digest=proof,claim=key,created=when,updated=when+1,
                       deadline=when+120,receipt=receipt,notice=None)
                event=db.execute(f"INSERT INTO org_service_requests({','.join(rf)}) VALUES({','.join('?' for _ in rf)})",
                                 tuple(r[k] for k in rf)).lastrowid
                notice=store.event(db,when+1,"studio","service",f"Service request #{event}",
                                   "The request failed.",peer=old["actor"],notify=True)
                db.execute("UPDATE org_service_requests SET notice=? WHERE id=?",(notice,event))
                ids.append((event,key))
            w.now=when+300
        self.assertEqual(read(),expected)
        stale,actual=measure()
        self.assertEqual(actual,expected)
        # Keep the cold archive gate and require a bounded query even before
        # ANALYZE, without confusing one-time STAT4 hydration with the seek.
        self.assertLess(stale[0],1100)
        self.assertLessEqual(stale[1],small[1]+15)
        with w.db(write=True) as db:
            db.execute("ANALYZE")
        mature,actual=measure()
        self.assertEqual(actual,expected)
        self.assertLessEqual(mature[1],small[1]+15)
        print(f"owner review VM100 cold/warm: {small} -> {stale} -> {mature}")

        with w.db(write=True) as db:
            # Several genuine-shaped unresolved receipts, one with an invalid
            # proof. The latter consumes a SQL slot, rather than exposing the
            # seventeenth receipt or a reviewed result in its place.
            for event,key in ids[:17]:
                db.execute("UPDATE org_service_requests SET state='unknown',receipt='' WHERE id=?",(event,))
                db.execute("UPDATE org_grant_claims SET outcome='unknown',spent_micros=NULL,receipt='' WHERE id=?",(key,))
            db.execute("UPDATE org_grant_claims SET evidence=? WHERE id=?",
                       (sha256(b"nonmatching proof").hexdigest(),ids[0][1]))
        expected_ids=[pending,*[e for e,k in ids[1:15]]]
        self.assertEqual([r["id"] for r in read()],expected_ids)
        with w.db(write=True) as db:
            # Restore the unreviewed queue to one and add two equally dated,
            # independently reviewed late-settled historical receipts.
            for event,key in ids[:17]:
                row=db.execute("SELECT * FROM org_service_requests WHERE id=?",(event,)).fetchone()
                receipt=sha256(f"late retained {event}".encode()).hexdigest()
                db.execute("UPDATE org_grant_claims SET evidence=? WHERE id=?",
                           (org_grants._digest(row["digest"]),key))
                org_requests.report(db,row,w.now,"withheld",spent=25,receipt=receipt)
            db.executemany("INSERT INTO org_service_reviews VALUES(?,?,?,?)",(
                (event,"recorded",sha256(f"review evidence {event}".encode()).hexdigest(),w.now)
                for event,key in ids[:2]))
        expected=read()
        self.assertEqual([r["id"] for r in expected],[pending,ids[0][0],ids[1][0],reviewed])
        # At exactly a full reviewed page and then above it, the same raw cap
        # and checked-time/ID order apply. Neither branch may refill an invalid
        # proof from beyond the original sixteen SQL rows.
        for start,end in ((2,15),(15,17)):
            with w.db(write=True) as db:
                db.executemany("INSERT INTO org_service_reviews VALUES(?,?,?,?)",(
                    (event,"recorded",sha256(f"review evidence {event}".encode()).hexdigest(),w.now)
                    for event,key in ids[start:end]))
            self.assertEqual([r["id"] for r in read()],[pending,*[e for e,k in ids[:15]]])
        # A historical relational mismatch fails the SQL join itself;
        # unlike an invalid digest, it must be replaced by the next raw row.
        with w.db(write=True) as db:
            target=db.execute("SELECT target FROM org_service_requests WHERE id=?",(ids[0][0],)).fetchone()[0]
            db.execute("UPDATE org_service_requests SET target='historical mismatch' WHERE id=?",(ids[0][0],))
        self.assertEqual([r["id"] for r in read()],[pending,*[e for e,k in ids[1:16]]])
        with w.db(write=True) as db:
            db.execute("UPDATE org_service_requests SET target=? WHERE id=?",(target,ids[0][0]))
        with w.db(write=True) as db:
            proof=db.execute("SELECT evidence FROM org_grant_claims WHERE id=?",(ids[0][1],)).fetchone()[0]
            db.execute("UPDATE org_grant_claims SET evidence=? WHERE id=?",
                       (sha256(b"nonmatching reviewed proof").hexdigest(),ids[0][1]))
        self.assertEqual([r["id"] for r in read()],[pending,*[e for e,k in ids[1:15]]])
        with w.db(write=True) as db:
            db.execute("UPDATE org_grant_claims SET evidence=? WHERE id=?",(proof,ids[0][1]))
        expected=read()
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_service_due")
            schema=db.execute("PRAGMA schema_version").fetchone()[0]
        self.assertEqual(read(),expected)
        with w.db() as db:
            self.assertEqual(db.execute("PRAGMA schema_version").fetchone()[0],schema)
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_service_due'").fetchone())
        self.assertEqual(f.transport.call_count,3)

    def test_current_owner_reviews_skip_settled_history(self):
        self.pressure()

    def test_current_owner_reviews_skip_settled_history_postgres(self):
        self.pressure(postgres=True)
