"""Current signed service receipts: the owner review page skips settled history."""
from hashlib import sha256
from unittest import TestCase

from studio import cloud_learning, org_expenses, org_grants, org_requests
from studio import org_service_receipts, org_store as store
from tests import test_peer_services
from tests.test_peer_services import PowerLoss
from tests.native_pg_metrics import measure_reads, index_exists, trace_statements


class ServiceReviewHistory(TestCase):
    def pressure(self):
        f=test_peer_services.SignedServices()
        self.addCleanup(f.doCleanups)
        f.setUp()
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
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                return cloud_learning.view(db,w.now,deployment=f.deployment)["service_reviews"]

        def measure():
            with w.db() as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                counts=[]
                previous=None
                # Measure the same actual native query twice on one snapshot.
                # These are PostgreSQL logical blocks, not SQLite VM100 ticks.
                for _ in range(2):
                    with measure_reads() as work:
                        rows=org_service_receipts.reviews(db)
                    if previous is not None:
                        self.assertEqual(rows,previous)
                    counts.append(work.blocks)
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
            row=db.execute("SELECT * FROM org_service_requests WHERE id=%s",(reviewed,)).fetchone()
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
            old=dict(db.execute("SELECT * FROM org_service_requests WHERE id=%s",(failed,)).fetchone())
            claim=dict(db.execute("SELECT * FROM org_grant_claims WHERE id=%s",(old["claim"],)).fetchone())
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
                key=db.execute(f"INSERT INTO org_grant_claims({','.join(cf)}) VALUES({','.join('%s' for _ in cf)}) RETURNING id",
                               tuple(c[k] for k in cf)).fetchone()[0]
                org_expenses.bind(db,when,f"operation:{key}",old["action"],old["actor"])
                r=dict(old,request=request,digest=proof,claim=key,created=when,updated=when+1,
                       deadline=when+120,receipt=receipt,notice=None)
                event=db.execute(f"INSERT INTO org_service_requests({','.join(rf)}) VALUES({','.join('%s' for _ in rf)}) RETURNING id",
                                 tuple(r[k] for k in rf)).fetchone()[0]
                notice=store.event(db,when+1,"studio","service",f"Service request #{event}",
                                   "The request failed.",peer=old["actor"],notify=True)
                db.execute("UPDATE org_service_requests SET notice=%s WHERE id=%s",(notice,event))
                ids.append((event,key))
            w.now=when+300
        self.assertEqual(read(),expected)
        stale,actual=measure()
        self.assertEqual(actual,expected)
        # Keep the original numeric gates provisionally for native block work
        # before and after scoped statistics; this is not VM-step equivalence.
        self.assertLess(stale[0],1100)
        self.assertLessEqual(stale[1],small[1]+15)
        with w.db(write=True) as db:
            db.execute("ANALYZE org_service_requests, org_grant_claims, org_service_reviews, org_events")
        mature,actual=measure()
        self.assertEqual(actual,expected)
        self.assertLessEqual(mature[1],small[1]+15)
        print(f"owner review native blocks cold/warm: {small} -> {stale} -> {mature}")

        with w.db(write=True) as db:
            # Several genuine-shaped unresolved receipts, one with an invalid
            # proof. The latter consumes a SQL slot, rather than exposing the
            # seventeenth receipt or a reviewed result in its place.
            for event,key in ids[:17]:
                db.execute("UPDATE org_service_requests SET state='unknown',receipt='' WHERE id=%s",(event,))
                db.execute("UPDATE org_grant_claims SET outcome='unknown',spent_micros=NULL,receipt='' WHERE id=%s",(key,))
            db.execute("UPDATE org_grant_claims SET evidence=%s WHERE id=%s",
                       (sha256(b"nonmatching proof").hexdigest(),ids[0][1]))
        expected_ids=[pending,*[e for e,k in ids[1:15]]]
        self.assertEqual([r["id"] for r in read()],expected_ids)
        with w.db(write=True) as db:
            # Restore the unreviewed queue to one and add two equally dated,
            # independently reviewed late-settled historical receipts.
            for event,key in ids[:17]:
                row=db.execute("SELECT * FROM org_service_requests WHERE id=%s",(event,)).fetchone()
                receipt=sha256(f"late retained {event}".encode()).hexdigest()
                db.execute("UPDATE org_grant_claims SET evidence=%s WHERE id=%s",
                           (org_grants._digest(row["digest"]),key))
                org_requests.report(db,row,w.now,"withheld",spent=25,receipt=receipt)
            db.executemany("INSERT INTO org_service_reviews VALUES(%s,%s,%s,%s)",(
                (event,"recorded",sha256(f"review evidence {event}".encode()).hexdigest(),w.now)
                for event,key in ids[:2]))
        expected=read()
        self.assertEqual([r["id"] for r in expected],[pending,ids[0][0],ids[1][0],reviewed])
        # At exactly a full reviewed page and then above it, the same raw cap
        # and checked-time/ID order apply. Neither branch may refill an invalid
        # proof from beyond the original sixteen SQL rows.
        for start,end in ((2,15),(15,17)):
            with w.db(write=True) as db:
                db.executemany("INSERT INTO org_service_reviews VALUES(%s,%s,%s,%s)",(
                    (event,"recorded",sha256(f"review evidence {event}".encode()).hexdigest(),w.now)
                    for event,key in ids[start:end]))
            self.assertEqual([r["id"] for r in read()],[pending,*[e for e,k in ids[:15]]])
        # A historical relational mismatch fails the SQL join itself;
        # unlike an invalid digest, it must be replaced by the next raw row.
        with w.db(write=True) as db:
            target=db.execute("SELECT target FROM org_service_requests WHERE id=%s",(ids[0][0],)).fetchone()[0]
            db.execute("UPDATE org_service_requests SET target='historical mismatch' WHERE id=%s",(ids[0][0],))
        self.assertEqual([r["id"] for r in read()],[pending,*[e for e,k in ids[1:16]]])
        with w.db(write=True) as db:
            db.execute("UPDATE org_service_requests SET target=%s WHERE id=%s",(target,ids[0][0]))
        with w.db(write=True) as db:
            proof=db.execute("SELECT evidence FROM org_grant_claims WHERE id=%s",(ids[0][1],)).fetchone()[0]
            db.execute("UPDATE org_grant_claims SET evidence=%s WHERE id=%s",
                       (sha256(b"nonmatching reviewed proof").hexdigest(),ids[0][1]))
        self.assertEqual([r["id"] for r in read()],[pending,*[e for e,k in ids[1:15]]])
        with w.db(write=True) as db:
            db.execute("UPDATE org_grant_claims SET evidence=%s WHERE id=%s",(proof,ids[0][1]))
        expected=read()
        bounded,actual=measure()
        self.assertEqual(actual,expected)
        with w.db(write=True) as db:
            # Model earlier unknown attempts with an authentic terminal
            # receipt arriving after the owner's retained observation.
            # The already reviewed prefix retains its actual signed history.
            archive=ids[17:]
            archive_events=[event for event,_ in archive]
            archive_claims=[claim for _,claim in archive]
            db.execute("UPDATE org_service_requests SET updated=created+130 WHERE id=ANY(%s)",(archive_events,))
            db.execute("UPDATE org_grant_claims SET reported=started+130 WHERE id=ANY(%s)",(archive_claims,))
            db.execute("""INSERT INTO org_service_reviews(request,observation,evidence,checked)
                SELECT r.id,'recorded',x.evidence,r.created+125
                FROM unnest(%s::bigint[],%s::text[]) x(id,evidence)
                JOIN org_service_requests r ON r.id=x.id""",
                (archive_events,[sha256(f"archived independent review {e}".encode()).hexdigest()
                                 for e in archive_events]))
            self.assertEqual(db.execute("SELECT count(*) FROM org_service_reviews").fetchone()[0],len(ids)+1)
            db.execute("ANALYZE org_service_reviews,org_service_requests,org_grant_claims")
        dense,actual=measure()
        self.assertEqual(actual,expected)
        self.assertLessEqual(dense[1],bounded[1]+80)
        self.assertLess(dense[1],500)
        print(f"reviewed archive native blocks cold/warm: {bounded} -> {dense}")
        with w.db(write=True) as db:
            newest=[event for event,_ in ids[-3:]]
            db.execute("UPDATE org_service_reviews SET checked=%s WHERE request=ANY(%s)",(w.now+1,newest))
        w.now+=1
        expected=read()
        self.assertEqual([r["id"] for r in expected],[pending,*newest,*[e for e,k in ids[:12]]])
        self.assertEqual(len(expected),16)
        with w.db() as db:
            self.assertTrue(index_exists(db,"org_service_review_recent"))
        with w.db(write=True) as db:
            db.execute("DROP INDEX org_service_due")
            db.execute("DROP INDEX org_service_review_recent")
            schema=list(db.execute("""SELECT relname,relkind FROM pg_class
                WHERE relnamespace=current_schema()::regnamespace ORDER BY relname"""))
        with trace_statements() as statements:
            self.assertEqual(read(),expected)
        self.assertFalse(any(q.lstrip().upper().startswith(("CREATE ","ALTER ","DROP ")) for q in statements))
        with w.db() as db:
            self.assertEqual(list(db.execute("""SELECT relname,relkind FROM pg_class
                WHERE relnamespace=current_schema()::regnamespace ORDER BY relname""")),schema)
            self.assertFalse(index_exists(db,"org_service_due"))
            self.assertFalse(index_exists(db,"org_service_review_recent"))
        from tests.native_pg_fixture import reopen_workspace
        cold=reopen_workspace(self,w.workspace)
        with store.database(cold) as db:
            self.assertTrue(index_exists(db,"org_service_review_recent"))
            self.assertEqual(org_service_receipts.reviews(db),expected)
        self.assertEqual(f.transport.call_count,3)

    def test_current_owner_reviews_skip_settled_history(self):
        self.pressure()

