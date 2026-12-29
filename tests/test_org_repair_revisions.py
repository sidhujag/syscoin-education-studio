"""Revision-specific checks, one supported calculation per root and one reviewed raise."""
from contextlib import contextmanager
from unittest import TestCase

from studio import org_growth, org_knowledge, org_repairs, org_standing
from studio import org_store as store
from tests import test_org_repair_checks as checks, test_org_repairs as r

REPLACEMENT = 'return None if data["count"] == 0 else data["total"]/data["count"]'


class Revisions(TestCase):
    def fresh(self):
        case = self.case = checks.Checks()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.path = case.path

    def cold(self):
        self.case.cold()
        self.path=self.case.path

    @contextmanager
    def read(self):
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            yield db

    def test_checked_revision_remains_available_in_both_withdrawal_orders(self):
        for before in (True,False):
            with self.subTest(before=before):
                self.fresh()
                with store.database(self.path,write=True) as db:
                    failed=r.save(db,ok=False)
                    source,context=r.Repairs().reviewed_handoff(db)
                    first=r.save(db,failed,r.FIXED,r.ONE,context=context,title=r.FACT,reviewed=True,output=90)
                    self.assertEqual(r.active_repairs(db),[first])
                    if before:
                        self.assertTrue(org_knowledge.withdraw(db,source,now=r.NOW+21))
                    later=r.save(db,first,REPLACEMENT,r.ONE,now=r.NOW+22,reviewed=True,output=90)
                    if not before:
                        self.assertEqual(checks.standing(db),checks.CHECKED)
                        self.assertTrue(org_knowledge.withdraw(db,source,now=r.NOW+23))
                    self.assertEqual(db.execute("SELECT count(*) FROM org_milestones WHERE kind='repair' AND member_id=%s",(r.ACTOR,)).fetchone()[0],2)
                for _ in range(2):
                    self.cold()
                    with self.read() as db:
                        self.assertEqual(checks.standing(db),checks.CHECKED)
                        self.assertFalse(org_repairs.proof(db,first,r.ACTOR))
                        self.assertEqual(r.active_repairs(db),[later])
                        self.assertNotIn(r.FACT,str(org_standing.view(db,r.ACTOR,r.NOW+24)))

    def test_stated_and_unclear_fallbacks_are_never_inferred_from_code(self):
        reports=[]
        for instruction in ("return null.", "return -1.", "use the agreed fallback."):
            with self.subTest(instruction=instruction):
                self.fresh()
                body="Return total/count for nonzero counts. If the count is zero, "+instruction
                with store.database(self.path,write=True) as db:
                    failed=r.save(db,body=body,ok=False)
                    r.save(db,failed,r.FIXED,r.ONE,body=body,output=90)
                with self.read() as db:
                    report=org_standing.view(db,r.ACTOR,r.NOW+1)
                    reports.append(store.compact(report["calculation_repairs"]))
                    card,=report["calculation_repairs"]
                    self.assertEqual(checks.standing(db),checks.BEFORE)
                    self.assertFalse(r.active_repairs(db))
                    self.assertEqual(card["status"],"unconfirmed")
                    self.assertEqual(card["cases"],[])
                    self.assertNotIn(body,str(report))
        self.assertEqual(len(set(reports)),1)

    def test_saved_owner_check_supersedes_automatic_evidence_without_rewriting_it(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed=r.save(db,ok=False)
            old=r.save(db,failed,r.FIXED)
            r.historical_check(db,old,failed)
            r.award(db,old,failed)
            original,=org_repairs.cards(db,r.ACTOR)
            self.assertEqual(original["status"],"checked")
            self.assertEqual(r.active_repairs(db),[old])
            sibling=r.save(db,old,REPLACEMENT)
            r.historical_check(db,sibling,failed,method="owner",valid=False)
            newer,prior=org_repairs.cards(db,r.ACTOR)
            self.assertEqual(newer["status"],"mismatch")
            self.assertEqual(prior["status"],"unconfirmed")
            self.assertEqual(prior["cases"],original["cases"])
            self.assertIn("superseded",prior["requirement"])
            self.assertFalse(r.active_repairs(db))
            self.assertEqual(checks.standing(db),checks.BEFORE)

    def test_cold_reader_preserves_old_receipts_without_synthesizing(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed=r.save(db,ok=False)
            old=r.save(db,failed,r.FIXED,r.ONE,output=90)
            r.historical_check(db,old,failed)
            db.execute("INSERT INTO org_calculation_replays VALUES(%s,%s,1)",(old,failed))
            org_growth._record(db,r.NOW,r.ACTOR,"repair",failed,"Earlier repair","Historical",old)
            self.assertEqual(r.active_repairs(db),[old])
            sibling=r.save(db,old,REPLACEMENT,r.ONE,output=90)
            receipts=[tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")]
            db.execute("DROP INDEX org_calculation_failure")
        for _ in range(2):
            self.cold()
            with self.read() as db:
                self.assertEqual(checks.standing(db),checks.CHECKED)
                self.assertTrue(org_repairs.proof(db,old,r.ACTOR))
                self.assertFalse(org_repairs.proof(db,sibling,r.ACTOR))
                self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")],receipts)
                self.assertEqual(r.active_repairs(db),[old])

    def test_read_only_pages_revisit_exact_older_receipt(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            oldest = checks.held(db)
            for _ in range(6):
                failed = r.save(db,ok=False)
                r.save(db,failed,r.FIXED,r.ONE,reviewed=True,output=90)
        with self.read() as db:
            page = org_repairs.cards(db,r.ACTOR)
            self.assertEqual(len(page),6)
            self.assertTrue(all(c["status"]=="checked" for c in page))
            self.assertEqual(org_repairs.cards(db,r.ACTOR,before=page[-1]["work"]), [oldest])
            self.assertEqual(org_repairs.cards(db,r.MANAGER,work=oldest["work"]), [])
        self.cold()
        with self.read() as db:
            self.assertEqual(org_repairs.cards(db,r.ACTOR,work=oldest["work"]),[oldest])

    def recheck(self, work, *, valid, seq):
        with store.database(self.path,write=True) as db:
            card,=org_repairs.cards(db,r.ACTOR,work=work)
            r.historical_check(db,work,card["failed_work"],method="owner",valid=valid,now=r.NOW+seq)
            self.assertEqual(bool(org_repairs.proof(db,work,r.ACTOR)),valid)

    def test_rechecked_original_can_replace_withdrawn_revision_after_restart(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            source,context=r.Repairs().reviewed_handoff(db)
            failed=r.save(db,ok=False)
            first=r.save(db,failed,r.FIXED,r.ONE,reviewed=True,output=90)
            second=r.save(db,first,REPLACEMENT,r.ONE,context=context,title=r.FACT,now=r.NOW+1,reviewed=True,output=90)
        self.recheck(first,valid=False,seq=2)
        with store.database(self.path,write=True) as db:
            self.assertEqual(r.active_repairs(db),[second])
            self.assertTrue(org_knowledge.withdraw(db,source,now=r.NOW+4))
            self.assertFalse(r.active_repairs(db))
        self.recheck(first,valid=True,seq=5)
        self.cold()
        with self.read() as db:
            self.assertEqual(r.active_repairs(db),[first])
            self.assertFalse(org_repairs.proof(db,second,r.ACTOR))
            self.assertNotIn(r.FACT,str(org_standing.view(db,r.ACTOR,r.NOW+7)))
            self.assertEqual(checks.standing(db),checks.CHECKED)
        self.recheck(first,valid=False,seq=9)
        with self.read() as db:
            self.assertEqual(checks.standing(db),checks.BEFORE)
        self.recheck(first,valid=True,seq=11)
        with self.read() as db:
            self.assertEqual(checks.standing(db),checks.CHECKED)
            self.assertEqual(r.active_repairs(db),[first])

    def test_repeated_owner_checks_retain_receipts_and_only_one_current_repair(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed=r.save(db,ok=False)
            first=r.save(db,failed,r.FIXED,r.ONE,reviewed=True,output=90)
            second=r.save(db,first,REPLACEMENT,r.ONE,now=r.NOW+1,reviewed=True,output=90)
            initial=[tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")]
        for index in range(1,5):
            old,new=(first,second) if index%2 else (second,first)
            self.recheck(new,valid=True,seq=3*index)
            self.recheck(old,valid=False,seq=3*index+1)
            self.cold()
            with self.read() as db:
                self.assertEqual(r.active_repairs(db),[new])
                self.assertEqual(checks.standing(db),checks.CHECKED)
                rows=[tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")]
                self.assertEqual(rows[:len(initial)],initial)
                self.assertEqual(len(rows),len(initial)+2*index)

    def test_repair_recheck_cannot_unlock_another_root_or_unsupported_credit(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed=r.save(db,ok=False)
            first=r.save(db,failed,r.FIXED,r.ONE,reviewed=True,output=90)
            other=r.save(db,ok=False)
            second=r.save(db,other,r.FIXED,r.ONE,reviewed=True,output=90)
            unsupported=org_growth._record(db,r.NOW,r.ACTOR,"repair","missing","Missing","No proof")
        self.recheck(first,valid=False,seq=1)
        with self.read() as db:
            self.assertEqual(r.active_repairs(db),[second])
        self.recheck(first,valid=True,seq=3)
        with self.read() as db:
            self.assertEqual(set(r.active_repairs(db)),{first,second})
            self.assertTrue(org_repairs.proof(db,first,r.ACTOR))
        self.recheck(second,valid=False,seq=5)
        with self.read() as db:
            self.assertEqual(r.active_repairs(db),[first])
            self.assertIsNotNone(db.execute("SELECT id FROM org_milestones WHERE id=%s",(unsupported,)).fetchone())
            self.assertEqual(checks.standing(db),checks.CHECKED)
