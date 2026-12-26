"""Revision-specific checks, one supported calculation per root and one reviewed raise."""
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import org_growth, org_knowledge, org_lab, org_repairs, org_standing
from studio import org_store as store, org_work
from tests import test_org_repair_checks as checks, test_org_repairs as r

CONTROLS = [(dict(total=8,count=2),4), (dict(total=12,count=2),6)]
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

    def save(self, code, body, previous=0):
        spec = org_work.prepare(dict(r.example(previous, code, r.ONE if previous else r.ZERO), body=body), {})
        org_repairs.prepare(self.path, r.ACTOR, spec)
        with store.database(self.path, write=True) as db:
            person = store.member(db, r.ACTOR)
            ident = org_work.save(db, r.NOW, person, spec, [])
            org_growth.capture(db, person, r.NOW, {}, ident, None, "", None, replay=spec.get("_replay"))
            return ident

    def test_checked_revision_remains_available_in_both_withdrawal_orders(self):
        for before in (True,False):
            with self.subTest(before=before):
                self.fresh()
                with store.database(self.path,write=True) as db:
                    failed=r.save(db,ok=False)
                    source,context=r.Repairs().reviewed_handoff(db)
                    first=r.save(db,failed,r.FIXED,r.ONE,context=context,title=r.FACT,reviewed=True)
                    self.assertEqual(r.active_repairs(db),[first])
                    if before:
                        self.assertTrue(org_knowledge.withdraw(db,source,now=r.NOW+21))
                    later=r.save(db,first,REPLACEMENT,r.ONE,now=r.NOW+22,reviewed=True)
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
        reports = []
        for instruction, expected in (("return null.",None), ("return -1.",-1), ("use the agreed fallback.",-1)):
            with self.subTest(instruction=instruction):
                self.fresh()
                body = "Return total/count for nonzero counts. If the count is zero, "+instruction
                first = self.save(r.DIVIDE,body)
                self.save(r.FIXED,body,first)
                with self.read() as db:
                    report = org_standing.view(db,r.ACTOR,r.NOW+1)
                    reports.append(store.compact(report["calculation_repairs"]))
                    card, = report["calculation_repairs"]
                    self.assertEqual(checks.standing(db),checks.BEFORE)
                    self.assertFalse(r.active_repairs(db))
                    self.assertEqual(card["status"],"unconfirmed")
                    self.assertIsNone(card["cases"][0]["actual"])
                    self.assertNotIn("expected",card["cases"][0])
                    self.assertEqual([c["passed"] for c in card["cases"]], [None])
                    self.assertNotIn(body,str(report))
                self.assertEqual(self.case.act(checks.request(card,expected,CONTROLS))["passed"], expected is None)
                self.cold()
                with self.read() as db:
                    self.assertEqual(checks.standing(db),checks.CHECKED if expected is None else checks.BEFORE)
        # Wording cannot create distinct independent calculation evidence.
        self.assertEqual(len(set(reports)), 1)

    def test_superseding_check_removes_priority_and_cannot_be_bypassed_by_a_later_guard(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed = r.save(db,ok=False)
            old = r.save(db,failed,r.FIXED,r.ONE,reviewed=True)
            card, = org_repairs.cards(db,r.ACTOR)
            self.assertIn("Owner examples",card["requirement"])
            self.assertTrue(card["can_recheck"])
            self.assertEqual(r.active_repairs(db),[old])
        update = checks.request(card,-1,CONTROLS)
        result = self.case.act(update)
        self.assertFalse(result["passed"])
        with patch.object(org_lab,"run",side_effect=AssertionError("replay")):
            self.assertEqual(self.case.act(update),result)
            with self.assertRaises(store.Conflict):
                self.case.act(dict(update,request_id="stale"))
        with store.database(self.path,write=True) as db:
            self.assertEqual(checks.standing(db),checks.BEFORE)
            sibling = r.save(db,old,REPLACEMENT,r.ONE)
            self.assertFalse(org_repairs.proof(db,sibling,r.ACTOR))
            self.assertEqual(checks.standing(db),checks.BEFORE)
            fixed = r.save(db,sibling,r.DIVIDE+" if data['count'] else -1",r.ONE)
            new = org_repairs.cards(db,r.ACTOR,work=fixed)[0]
            self.assertEqual(new["status"],"unconfirmed")
            self.assertEqual([c["passed"] for c in new["cases"]], [None])
        correction = dict(checks.request(new,-1,CONTROLS),request_id="reviewed")
        self.assertTrue(self.case.act(correction)["passed"])
        with store.database(self.path,write=True) as db:
            self.assertEqual(checks.standing(db),checks.CHECKED)
            self.assertEqual(r.active_repairs(db),[fixed])
            self.assertTrue(org_repairs.proof(db,fixed,r.ACTOR))

    def test_stale_preflight_cannot_change_only_the_required_result(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed = r.save(db,ok=False)
        data = org_work.prepare(r.example(failed,r.FIXED,r.ONE), {})
        org_repairs.prepare(self.path,r.ACTOR,data)
        data["body"] = "For a zero divisor, return -1."
        with store.database(self.path,write=True) as db:
            who = store.member(db,r.ACTOR)
            work = org_work.save(db,r.NOW,who,data,[])
            org_growth.capture(db,who,r.NOW,{},work,None,"",None,replay=data["_replay"])
            self.assertEqual(checks.standing(db),checks.BEFORE)
            self.assertFalse(r.active_repairs(db))

    def test_cold_reader_preserves_old_receipts_without_synthesizing(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed=r.save(db,ok=False)
            old=r.save(db,failed,r.FIXED,r.ONE,capture=False)
            r.historical_check(db,old,failed)
            db.execute("INSERT INTO org_calculation_replays VALUES(%s,%s,1)",(old,failed))
            org_growth._record(db,r.NOW,r.ACTOR,"repair",failed,"Earlier repair","Historical",old)
            self.assertEqual(r.active_repairs(db),[old])
            sibling=r.save(db,old,REPLACEMENT,r.ONE)
            receipts=[tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")]
            db.execute("DROP INDEX org_calculation_failure")
        with patch.object(org_lab,"run",side_effect=AssertionError("archived program")):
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
                r.save(db,failed,r.FIXED,r.ONE,reviewed=True)
        with self.read() as db:
            page = org_repairs.cards(db,r.ACTOR)
            self.assertEqual(len(page),6)
            self.assertTrue(all(c["can_recheck"] for c in page))
            self.assertEqual(org_repairs.cards(db,r.ACTOR,before=page[-1]["work"]), [oldest])
            self.assertEqual(org_repairs.cards(db,r.MANAGER,work=oldest["work"]), [])
        self.assertTrue(self.case.act(checks.request(oldest))["passed"])
        with self.read() as db:
            new, = org_repairs.cards(db,r.ACTOR,work=oldest["work"])
            self.assertEqual(new["status"],"checked")
            self.assertGreater(new["revision"],oldest["revision"])

    def recheck(self, work, *, valid, seq):
        from types import SimpleNamespace
        from studio import organization
        with self.read() as db:
            card, = org_repairs.cards(db,r.ACTOR,work=work)
            version = store.settings(db)["version"]
        controls = [(dict(total=8,count=2),4), (dict(total=12,count=2),6 if valid else 7)]
        request = dict(checks.request(card,None,controls),action="calculation_check",
                       request_id=f"example-{seq}",version=version)
        host = SimpleNamespace(db_path=self.path)
        result = organization.act(host,request,now=r.NOW+seq)
        self.assertEqual(result["passed"],valid)
        self.assertEqual(organization.act(host,request,now=r.NOW+seq),result)

    def test_rechecked_original_can_replace_withdrawn_revision_after_restart(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            source,context=r.Repairs().reviewed_handoff(db)
            failed=r.save(db,ok=False)
            first=r.save(db,failed,r.FIXED,r.ONE,reviewed=True)
            second=r.save(db,first,REPLACEMENT,r.ONE,context=context,title=r.FACT,now=r.NOW+1,reviewed=True)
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
            first=r.save(db,failed,r.FIXED,r.ONE,reviewed=True)
            second=r.save(db,first,REPLACEMENT,r.ONE,now=r.NOW+1,reviewed=True)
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
            first=r.save(db,failed,r.FIXED,r.ONE,reviewed=True)
            other=r.save(db,ok=False)
            second=r.save(db,other,r.FIXED,r.ONE,reviewed=True)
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
