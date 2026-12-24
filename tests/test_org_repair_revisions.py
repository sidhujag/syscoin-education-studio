"""Revision-specific checks, one supported calculation per root and one reviewed raise."""
from tests import seeded_roster
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch

from studio import org_growth, org_knowledge, org_lab, org_repairs, org_reviews, org_standing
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

    @contextmanager
    def read(self):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            yield db

    def save(self, code, body, previous=0):
        spec = org_work.prepare(dict(r.example(previous, code, r.ONE if previous else r.ZERO), body=body), {})
        org_repairs.prepare(self.path, r.ACTOR, spec)
        with store.database(self.path, write=True) as db:
            person = store.member(db, r.ACTOR)
            ident = org_work.save(db, r.NOW, person, spec, [])
            org_growth.capture(db, person, r.NOW, {}, ident, None, "", None, replay=spec.get("_replay"))
            return ident

    def advance(self, db, proof, reason, *, now=r.NOW):
        return org_reviews._advance(db, store.member(db,r.ACTOR), r.MANAGER, now, proof, reason)

    def test_checked_revision_remains_available_in_both_withdrawal_orders(self):
        for before in (True,False):
            with self.subTest(before=before):
                self.fresh()
                with store.database(self.path,write=True) as db:
                    failed = r.save(db, ok=False)
                    source, context = r.Repairs().reviewed_handoff(db)
                    first = r.save(db, failed, r.FIXED, r.ONE, context=context, title=r.FACT, reviewed=True)
                    original = org_reviews._proof(db,r.ACTOR)
                    self.assertTrue(self.advance(db,original,"Original"))
                    if before:
                        self.assertTrue(org_knowledge.withdraw(db,source,now=r.NOW+21))
                    later = r.save(db,first,REPLACEMENT,r.ONE,now=r.NOW+22,reviewed=True)
                    if not before:
                        self.assertEqual(checks.standing(db), checks.ADVANCED)
                        self.assertIsNone(org_reviews._proof(db,r.ACTOR))
                        self.assertTrue(org_knowledge.withdraw(db,source,now=r.NOW+23))
                    self.assertEqual(db.execute("SELECT count(*) FROM org_milestones WHERE kind='repair' "
                                                "AND member_id=?", (r.ACTOR,)).fetchone()[0], 2)
                with self.read() as db:
                    self.assertEqual(checks.standing(db), checks.CHECKED)
                    self.assertFalse(org_repairs.proof(db,first,r.ACTOR))
                    packet = org_reviews._evidence(db,r.ACTOR,r.NOW+24)
                    self.assertEqual(packet["proof"]["work_id"], later)
                    self.assertEqual(packet["reassessment"][0]["milestone"], original)
                    self.assertNotIn(r.FACT, str(packet))
                seeded_roster.init(self.path, r.NOW+25)
                with store.database(self.path,write=True) as db:
                    proof = packet["milestone"]
                    self.assertTrue(self.advance(db,proof,"Replacement",now=r.NOW+26))
                    self.assertFalse(self.advance(db,proof,"Again",now=r.NOW+27))
                seeded_roster.init(self.path,r.NOW+30)
                with self.read() as db:
                    self.assertEqual(checks.standing(db), checks.ADVANCED)
                    self.assertEqual(tuple(db.execute("SELECT count(*),reason FROM org_advances "
                                                      "WHERE actor=?",(r.ACTOR,)).fetchone()), (1,"Replacement"))
                    self.assertEqual(tuple(db.execute("SELECT milestone,reason FROM org_advance_history").fetchone()),
                                     (original,"Original"))

    def test_stated_and_unclear_fallbacks_are_never_inferred_from_code(self):
        reports = []
        for instruction, expected in (("return null.",None), ("return -1.",-1), ("use the agreed fallback.",-1)):
            with self.subTest(instruction=instruction):
                self.fresh()
                body = "Return total/count for nonzero counts. If the count is zero, "+instruction
                first = self.save(r.DIVIDE,body)
                self.save(r.FIXED,body,first)
                with self.read() as db:
                    report = org_reviews._evidence(db,r.ACTOR,r.NOW+1)
                    reports.append(report["receipt"])
                    card, = report["calculation_repairs"]
                    self.assertEqual(checks.standing(db),checks.BEFORE)
                    self.assertIsNone(report["milestone"])
                    self.assertEqual(card["status"],"unconfirmed")
                    self.assertIsNone(card["cases"][0]["actual"])
                    self.assertNotIn("expected",card["cases"][0])
                    self.assertEqual([c["passed"] for c in card["cases"]], [None])
                    self.assertNotIn(body,str(report))
                self.assertEqual(self.case.act(checks.request(card,expected,CONTROLS))["passed"], expected is None)
                seeded_roster.init(self.path,r.NOW+60)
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
            self.assertTrue(self.advance(db,org_reviews._proof(db,r.ACTOR),"Old"))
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
            self.assertTrue(self.advance(db,org_reviews._proof(db,r.ACTOR),"Corrected",now=r.NOW+2))
            self.assertEqual(checks.standing(db),checks.ADVANCED)
            self.assertEqual(db.execute("SELECT count(*) FROM org_advances").fetchone()[0],1)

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
            self.assertIsNone(org_reviews._proof(db,r.ACTOR))

    def test_first_writer_preserves_old_receipts_and_votes_without_synthesizing(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed = r.save(db,ok=False)
            old = r.save(db,failed,r.FIXED,r.ONE,capture=False)
            # Model an already executed and checked historical repair, with
            # its exact stored receipt and vote. A later unsupported sibling
            # must not acquire a proof simply because the workspace opens.
            r.historical_check(db,old,failed)
            db.execute(org_repairs._SCHEMA)
            db.execute("INSERT INTO org_calculation_replays VALUES(?,?,1)",(old,failed))
            org_growth._record(db,r.NOW,r.ACTOR,"repair",failed,"Earlier repair","Historical",old)
            original=org_reviews._proof(db,r.ACTOR)
            self.assertTrue(self.advance(db,original,"Previous vote"))
            sibling = r.save(db,old,REPLACEMENT,r.ONE)
            receipts=[tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")]
            db.execute("DROP INDEX org_calculation_failure")
        with patch.object(org_lab,"run",side_effect=AssertionError("archived program")):
            for now in (r.NOW+40,r.NOW+50):
                seeded_roster.init(self.path, now)
                with self.read() as db:
                    self.assertEqual(checks.standing(db),checks.ADVANCED)
                    self.assertTrue(org_repairs.proof(db,old,r.ACTOR))
                    self.assertFalse(org_repairs.proof(db,sibling,r.ACTOR))
                    self.assertEqual([tuple(row) for row in db.execute("SELECT * FROM org_calculation_checks ORDER BY id")],receipts)
                    self.assertEqual(db.execute("SELECT milestone FROM org_advances").fetchone()[0],original)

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
        from tests import test_org_reviews as manager
        self.fresh()
        with store.database(self.path,write=True) as db:
            source, context = r.Repairs().reviewed_handoff(db)
            failed = r.save(db,ok=False)
            first = r.save(db,failed,r.FIXED,r.ONE,reviewed=True)
            original = org_reviews._proof(db,r.ACTOR)
            self.assertTrue(self.advance(db,original,"First"))
            second = r.save(db,first,REPLACEMENT,r.ONE,context=context,title=r.FACT,now=r.NOW+1,reviewed=True)
        self.recheck(first,valid=False,seq=2)
        with store.database(self.path,write=True) as db:
            alternate = org_reviews._proof(db,r.ACTOR)
            self.assertTrue(self.advance(db,alternate,"Second",now=r.NOW+3))
            self.assertTrue(org_knowledge.withdraw(db,source,now=r.NOW+4))
            self.assertIsNone(org_reviews._proof(db,r.ACTOR))
        self.recheck(first,valid=True,seq=5)
        seeded_roster.init(self.path,r.NOW+6)
        with self.read() as db:
            pending = org_reviews._evidence(db,r.ACTOR,r.NOW+7)
            self.assertEqual(pending["milestone"],original)
            self.assertEqual(pending["reassessment"][0]["milestone"],alternate)
            self.assertFalse(org_repairs.proof(db,second,r.ACTOR))
            self.assertNotIn(r.FACT,str(pending))
            self.assertEqual(checks.standing(db),checks.CHECKED)
        with store.database(self.path,write=True) as db:
            packet = manager.packet(db,r.MANAGER,r.NOW+8)
        self.recheck(first,valid=False,seq=9)
        with store.database(self.path,write=True) as db:
            report = next(i for i in packet["review_cycle"]["reports"] if i["id"]==r.ACTOR)
            manager.submit(db,r.MANAGER,r.NOW+10,packet,[manager.assess(report,"advance")])
            self.assertEqual(checks.standing(db),checks.BEFORE)
        self.recheck(first,valid=True,seq=11)
        with store.database(self.path,write=True) as db:
            when = store.member(db,r.MANAGER)["review_at"]
            packet = manager.packet(db,r.MANAGER,when)
            report = next(i for i in packet["review_cycle"]["reports"] if i["id"]==r.ACTOR)
            self.assertEqual(report["milestone"],original)
            manager.submit(db,r.MANAGER,when,packet,[manager.assess(report,"advance")])
            self.assertEqual(checks.standing(db),checks.ADVANCED)
            self.assertIsNone(org_reviews._proof(db,r.ACTOR))
            self.assertEqual([row[0] for row in db.execute(
                "SELECT reason FROM org_advance_history ORDER BY id")],["First","Second"])

    def test_repeat_reassessment_archives_every_vote_without_another_raise(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed = r.save(db,ok=False)
            first = r.save(db,failed,r.FIXED,r.ONE,reviewed=True)
            original = org_reviews._proof(db,r.ACTOR)
            self.assertTrue(self.advance(db,original,"Vote 0"))
            second = r.save(db,first,REPLACEMENT,r.ONE,now=r.NOW+1,reviewed=True)
        for index in range(1,5):
            old, new = (first,second) if index%2 else (second,first)
            self.recheck(new,valid=True,seq=3*index)
            with self.read() as db:
                self.assertIsNone(org_reviews._proof(db,r.ACTOR))
            self.recheck(old,valid=False,seq=3*index+1)
            when = r.NOW+3*index+2
            seeded_roster.init(self.path,when)
            with store.database(self.path,write=True) as db:
                offer = org_reviews._evidence(db,r.ACTOR,when)
                self.assertEqual(offer["proof"]["work_id"],new)
                self.assertTrue(self.advance(db,offer["milestone"],f"Vote {index}",now=when))
                self.assertFalse(self.advance(db,offer["milestone"],"Duplicate",now=when))
                self.assertEqual(checks.standing(db),checks.ADVANCED)
        with self.read() as db:
            award, = db.execute("SELECT id,milestone,reason FROM org_advances WHERE actor=?",(r.ACTOR,))
            self.assertEqual(tuple(award)[1:],(original,"Vote 4"))
            history = db.execute("SELECT advance_id,reason FROM org_advance_history ORDER BY id")
            self.assertEqual(list(map(tuple,history)),[(award[0],f"Vote {i}") for i in range(4)])

    def test_repair_history_cannot_restore_another_award_or_unlock_other_credits(self):
        self.fresh()
        with store.database(self.path,write=True) as db:
            failed = r.save(db,ok=False)
            first = r.save(db,failed,r.FIXED,r.ONE,reviewed=True)
            original = org_reviews._proof(db,r.ACTOR)
            self.assertTrue(self.advance(db,original,"First"))
            other = r.save(db,ok=False)
            second = r.save(db,other,r.FIXED,r.ONE,reviewed=True)
        self.recheck(first,valid=False,seq=1)
        with store.database(self.path,write=True) as db:
            self.assertTrue(self.advance(db,org_reviews._proof(db,r.ACTOR),"Second",now=r.NOW+2))
            # An unrelated unsupported award is held at a lower level.
            unsupported = org_growth._record(db,r.NOW,r.ACTOR,"repair","missing","Missing","No proof")
            slot = db.execute("""INSERT INTO org_advances(actor,reviewer,at,level,milestone,reason)
                VALUES(?,?,?,2,?,'Earlier')""",(r.ACTOR,r.MANAGER,r.NOW,unsupported)).lastrowid
            prior = org_growth._record(db,r.NOW,r.ACTOR,"owner_accept","separate","Earlier","Archived")
            db.execute("""INSERT INTO org_advance_history(milestone,advance_id,reviewer,at,reason)
                VALUES(?,?,?,?,'Retired')""",(prior,slot,r.MANAGER,r.NOW))
        self.recheck(first,valid=True,seq=3)
        with store.database(self.path,write=True) as db:
            self.assertTrue(org_repairs.proof(db,first,r.ACTOR))
            self.assertIsNone(org_reviews._proof(db,r.ACTOR))
            self.assertFalse(self.advance(db,original,"Wrong slot",now=r.NOW+4))
            self.assertFalse(self.advance(db,prior,"Wrong kind",now=r.NOW+4))
        self.recheck(second,valid=False,seq=5)
        with store.database(self.path,write=True) as db:
            self.assertTrue(self.advance(db,original,"Return",now=r.NOW+6))
            self.assertEqual([a["id"] for a in org_reviews._reassess(db,r.ACTOR)],[slot])
            self.assertEqual(org_reviews.level(db,r.ACTOR),3)
