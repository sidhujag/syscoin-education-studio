"""Only a checked repair can influence staffing, acceptance or a study."""

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import organization, org_formation, org_growth, org_lab, org_repairs
from studio import org_signoffs, org_standing, org_store as store, org_study_evidence, org_work
from tests import test_org_repairs as repairs
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace


NOW, ACTOR, MANAGER = repairs.NOW, repairs.ACTOR, repairs.MANAGER
FIRST = "return sum(data) / len(data)"
GUARD = FIRST + " if data else None"
BEFORE = (1, 0, 0)
CHECKED = (2, 0, 1)


def standing(db):
    current = org_formation._evidence(db, NOW, [ACTOR])[ACTOR]["verified"]
    return (*repairs.standing(db), current.get("calculation_repairs", 0))


def request(card, expected=None, controls=(([1, 3, 5], 3), ([2, 4, 6], 4))):
    return dict(request_id="verify", version=1, revision=card["revision"],
                work=card["work"], failed_work=card["failed_work"], expected=store.compact(expected),
                controls=store.compact([dict(input=i, expected=o) for i, o in controls]))


def held(db, source=GUARD):
    failed = repairs.save(db, code=FIRST, fixture="[]", ok=False)
    work = repairs.save(db, failed, source, "[10,20]")
    card = org_repairs.cards(db, ACTOR)[0]
    assert (card["work"], card["failed_work"]) == (work, failed)
    return card


def archived_project_signoff(db,work,now):
    """An immutable, prior project receipt. This is not a new hosted approval."""
    row=db.execute("SELECT root,version FROM org_work WHERE id=%s",(work,)).fetchone()
    project=db.execute("""INSERT INTO org_projects
        (proposer_id,manager_id,lead_id,title,body,status,created_at,updated_at,work_id)
        VALUES(%s,%s,%s,'Latency','Review latency','done',%s,%s,%s) RETURNING id""",
        (MANAGER,MANAGER,ACTOR,now,now+2,work)).fetchone()[0]
    def update(actor,kind,status,stamp,attachment):
        return db.execute("""INSERT INTO org_project_updates
            (project_id,member_id,kind,title,body,status,manager_id,lead_id,created_at,work_id)
            VALUES(%s,%s,%s,'Latency','Review latency',%s,%s,%s,%s,%s) RETURNING id""",
            (project,actor,kind,status,MANAGER,ACTOR,stamp,attachment)).fetchone()[0]
    update(MANAGER,"create","active",now,None)
    submission=update(ACTOR,"update","active",now+1,work)
    db.execute("INSERT INTO org_attachment_pins VALUES('update',%s,%s,%s)",
               (submission,work,row["version"]))
    decision=update(MANAGER,"update","done",now+2,None)
    db.execute("UPDATE org_projects SET last_update=%s,update_count=3 WHERE id=%s",(decision,project))
    for actor,kind in ((ACTOR,"accepted"),(MANAGER,"review")):
        milestone=org_growth._record(db,now+2,actor,kind,row["root"],"Historical signoff","Exact prior receipt",work)
        db.execute("""INSERT INTO org_project_signoffs
            (milestone,method,recorded_at,through_update,issue,project,submission,decision,
             work,root,version,author,reviewer)
            VALUES(%s,'turn',%s,%s,'',%s,%s,%s,%s,%s,%s,%s,%s)""",
            (milestone,now+2,decision,project,submission,decision,work,row["root"],
             row["version"],ACTOR,MANAGER))
    return project


class Checks(TestCase):
    def fresh(self):
        self.path = seeded_roster.init(self, NOW-30)

    def cold(self):
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()

    def setUp(self):
        self.fresh()

    def act(self, payload):
        return organization.act(SimpleNamespace(db_path=self.path),
                                dict(payload, action="calculation_check"), now=NOW+1)

    def prepare(self, previous, code, fixture):
        data = org_work.prepare(repairs.example(previous, code, fixture), {})
        org_repairs.prepare(self.path, ACTOR, data)
        with store.database(self.path, write=True) as db:
            member = store.member(db, ACTOR)
            work = org_work.save(db, NOW, member, data, [])
            org_growth.capture(db, member, NOW, {}, work, None, "", None, replay=data.get("_replay"))
            return work

    def test_review_and_priority_depend_on_results_even_when_both_runs_succeeded(self):
        packets = []
        for expression, valid in ((repairs.FIXED, True), ("return 99", False),
                                  ("return 90 if data['count'] else None", False)):
            with self.subTest(expression=expression):
                self.fresh()
                failed = self.prepare(0, repairs.DIVIDE, repairs.ZERO)
                work = self.prepare(failed, expression, repairs.ONE)
                with store.database(self.path) as db:
                    card,=org_repairs.cards(db,ACTOR)
                    self.assertEqual((card["method"],card["status"]),("none","unconfirmed"))
                    self.assertNotIn("expected",card["cases"][0])
                    self.assertEqual(standing(db),BEFORE)
                self.assertEqual(self.act(request(card,controls=[(dict(total=18,count=3),6),
                    (dict(total=24,count=2),12)]))["passed"],valid)
                with store.database(self.path, write=True) as db:
                    self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                                     (work, failed, 1))
                    self.assertEqual(standing(db), CHECKED if valid else BEFORE)
                    report = org_standing.view(db,ACTOR,NOW)
                    packets.append(report)
                    self.assertEqual(bool(org_repairs.proof(db,work,ACTOR)),valid)
                    card, = report["calculation_repairs"]
                    self.assertEqual(card["status"], "checked" if valid else "mismatch")
                    self.assertNotIn("data[", str(card))
                    original, *controls = card["cases"]
                    self.assertEqual(original["input"], dict(total=90, count=0))
                    self.assertIsNone(original["expected"])
                    self.assertEqual(original["actual"], 99 if expression == "return 99" else None)
                    self.assertEqual(len(controls), 2)
                    self.assertEqual(len({c["expected"] for c in controls}), 2)
                    for c in controls:
                        self.assertNotIn(c["input"]["count"], (0, 1))
                        self.assertEqual(c["expected"], c["input"]["total"] / c["input"]["count"])
                        self.assertEqual(c["passed"], c["actual"] == c["expected"])
                self.cold()
                with store.database(self.path) as db:
                    self.assertEqual(standing(db), CHECKED if valid else BEFORE)
                    self.assertEqual(org_standing.view(db, ACTOR, NOW)["calculation_repairs"], [card])
        self.assertNotEqual(packets[0], packets[1])

    def test_ratio_names_and_descriptions_never_create_independent_expectations(self):
        source = "return data['distance'] / data['elapsed']"
        failure = self.prepare(0, source, '{"distance":-3.7,"elapsed":0}')
        self.prepare(failure, "return None if data['elapsed'] == 0 else " + source[7:],
                     '{"distance":7,"elapsed":2}')
        with store.database(self.path) as db:
            self.assertEqual(standing(db), BEFORE)
            row, = org_repairs.cards(db, ACTOR)
            self.assertEqual(row["method"], "none")
            self.assertEqual(len(row["cases"]), 1)
            self.assertNotIn("expected",row["cases"][0])
        self.assertTrue(self.act(request(row,controls=[(dict(distance=12,elapsed=3),4),
            (dict(distance=7,elapsed=4),1.75)]))["passed"])
        with store.database(self.path) as db:
            self.assertEqual(standing(db),CHECKED)
            self.assertEqual(org_repairs.cards(db,ACTOR)[0]["method"],"owner")

    def test_original_expected_value_is_required_even_when_both_controls_match(self):
        with store.database(self.path, write=True) as db:
            card = held(db, FIRST + " if data else -1")
            self.assertEqual(standing(db), BEFORE)
        self.assertFalse(self.act(request(card))["passed"])
        with store.database(self.path) as db:
            checked, = org_standing.view(db, ACTOR, NOW)["calculation_repairs"]
            self.assertEqual([c["passed"] for c in checked["cases"]], [False, True, True])
            self.assertEqual(checked["cases"][0]["actual"], -1)
            self.assertEqual(standing(db), BEFORE)
        # An independently specified sentinel need not be null.
        self.assertTrue(self.act(dict(request(checked, -1), request_id="corrected"))["passed"])
        with store.database(self.path) as db:
            self.assertEqual(standing(db), CHECKED)
            self.assertEqual(db.execute("SELECT count(*) FROM org_calculation_checks").fetchone()[0], 3)

    def test_owner_examples_are_distinct_and_typed(self):
        with store.database(self.path, write=True) as db:
            card = held(db)
        with patch.object(org_lab, "run", side_effect=AssertionError("Invalid examples ran")):
            for invalid in ([], [([1], 1)], [([], 0), ([1], 1)], [([10, 20.0], 15), ([1], 1)],
                            [([2.0], 2), ([2], 1)], [([1], 2), ([3], 2.0)],
                            [({"x": 1, "y": 2}, 1), ({"y": 2.0, "x": 1}, 2)]):
                with self.subTest(examples=invalid), self.assertRaises(ValueError):
                    self.act(request(card, controls=invalid))
            for value in ("NaN", "Infinity", '{"x":1,"x":2}', '"token"', '"secret"', '"a@b.invalid"',
                          '"\\ud800"', "[" * 200 + "null" + "]" * 200):
                with self.subTest(expected=value), self.assertRaises(ValueError):
                    self.act(dict(request(card), expected=value))
        self.assertFalse(self.act(request(card, controls=[([1], True), ([4], 4)]))["passed"])
        with store.database(self.path) as db:
            row, = org_repairs.cards(db, ACTOR)
            self.assertIs(row["cases"][1]["passed"], False)
            self.assertEqual(standing(db), BEFORE)

    def test_a_lost_response_does_not_run_another_check_or_change_budget(self):
        with store.database(self.path, write=True) as db:
            data = request(held(db))
            before = tuple(store.settings(db))
        runner = org_lab.run
        observer=reopen_workspace(self,self.path)
        def ensure_unlocked(source, payload):
            with observer.pool.connection() as pg:
                # Actual independent writer admission must be immediately available.
                self.assertTrue(pg.execute("""SELECT pg_try_advisory_xact_lock(
                    hashtext(current_schema()),hashtext('studio_workspace'))""").fetchone()[0])
            return runner(source, payload)
        with patch.object(org_lab, "run", side_effect=ensure_unlocked) as run:
            result = self.act(data)
            self.assertTrue(result["passed"])
            self.assertEqual(run.call_count, 3)
        with patch.object(org_lab, "run", side_effect=AssertionError("Repeated owner checks")):
            self.cold()
            self.assertEqual(self.act(data), result)
            for stale in (dict(data, expected="1"), dict(data, request_id="again")):
                with self.assertRaises(store.Conflict):
                    self.act(stale)
        with store.database(self.path) as db:
            self.assertEqual(standing(db), CHECKED)
            self.assertEqual(tuple(store.settings(db)), before)
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 0)

    def test_a_replaced_offer_cannot_commit_older_checks(self):
        with store.database(self.path, write=True) as db:
            data = request(held(db))
        initial = dict(data, action="calculation_check")
        replay = org_repairs.prepare_owner(self.path, initial)
        self.assertFalse(self.act(dict(data, request_id="first", expected="0"))["passed"])
        with store.database(self.path, write=True) as db:
            with self.assertRaises(store.Conflict):
                org_repairs.owner(db, NOW, initial, replay)
            self.assertEqual(standing(db), BEFORE)

    def test_actual_results_and_failed_inputs_never_copy_private_text(self):
        secret = "PERSONAL_NOTE"
        source = "return data['x']/data['n']"
        failure = self.prepare(0, source, store.compact(dict(x=7, n=0, note=secret)))
        self.prepare(failure, "return data['note']", store.compact(dict(x=7, n=2, note=secret)))
        with store.database(self.path) as db:
            for view in (org_standing.view(db, ACTOR, NOW), {"calculation_repairs": org_repairs.cards(db,ACTOR)}):
                card, = view["calculation_repairs"]
                self.assertNotIn(secret, str(view))
                self.assertNotIn("input", card["cases"][0])
                self.assertNotIn("actual", card["cases"][0])

    def test_independent_controls_work_for_a_non_arithmetic_repair(self):
        first = self.prepare(0, "return data[0]", "[]")
        self.prepare(first, "return data[0] if data else None", "[55]")
        with store.database(self.path) as db:
            card, = org_repairs.cards(db, ACTOR)
            self.assertEqual(card["method"], "none")
            self.assertEqual(standing(db), BEFORE)
        self.assertTrue(self.act(request(card, controls=[([4, 7], 4), ([9, 3], 9)]))["passed"])
        with store.database(self.path) as db:
            item = org_standing.view(db, ACTOR, NOW)
            self.assertEqual(item["calculation_repairs"][0]["status"], "checked")
            self.assertTrue(org_repairs.proof(db,item["calculation_repairs"][0]["work"],ACTOR))
            self.assertEqual(standing(db), CHECKED)

    def test_unsupported_archived_constant_cannot_gain_credit_on_reopen(self):
        with store.database(self.path,write=True) as db:
            failed=repairs.save(db,ok=False)
            work=repairs.save(db,failed,"return 99",capture=False)
            old=org_growth._record(db,NOW,ACTOR,"repair",failed,"Repaired","Historical",work)
            self.assertEqual(standing(db),BEFORE)
            self.assertIsNotNone(old)
        with patch.object(org_lab,"run",side_effect=AssertionError("Executed archived code")):
            for _ in range(2):
                self.cold()
                with store.database(self.path) as db:
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                    self.assertEqual(standing(db),BEFORE)
                    self.assertFalse(org_repairs.proof(db,work,ACTOR))
                    card,=org_repairs.cards(db,ACTOR)
                    self.assertEqual(card["cases"],[])
        controls=[(dict(total=18,count=3),6),(dict(total=24,count=2),12)]
        self.assertFalse(self.act(request(card,controls=controls))["passed"])
        with store.database(self.path,write=True) as db:
            self.assertEqual(standing(db),BEFORE)
            fixed=repairs.save(db,work,repairs.FIXED,repairs.ONE,now=NOW+10,reviewed=True)
            self.assertEqual(standing(db),CHECKED)
            self.assertEqual(repairs.active_repairs(db),[fixed])
            self.assertFalse(org_repairs.proof(db,work,ACTOR))
            self.assertEqual(db.execute("SELECT work_id FROM org_milestones WHERE id=%s",(old,)).fetchone()[0],work)

    def test_archived_project_signoff_and_study_readers_revalidate_calculation(self):
        for mode,valid in (("first",True),("repair",True),("constant",False)):
            with self.subTest(mode=mode):
                self.fresh()
                with store.database(self.path,write=True) as db:
                    if mode=="first":
                        work=repairs.save(db,fixture=repairs.ONE)
                    else:
                        failed=repairs.save(db,ok=False)
                        work=repairs.save(db,failed,repairs.FIXED if valid else "return 99",repairs.ONE,reviewed=valid)
                    project=archived_project_signoff(db,work,NOW)
                self.cold()
                with store.database(self.path) as db:
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                    self.assertEqual(db.execute(f"SELECT {org_repairs.supported_work(db)} FROM org_work w WHERE w.id=%s",(work,)).fetchone()[0],valid)
                    # Both archived signoff rows remain physically intact;
                    # read-side proof alone decides whether they still count.
                    report=[row for row in org_signoffs.report(db)["milestones"] if row["work_id"]==work]
                    self.assertEqual({(row["member_id"],row["kind"],row["usable"]) for row in report},
                                     {(ACTOR,"accepted",valid),(MANAGER,"review",valid)})
                    self.assertEqual(bool(dict(org_growth._at_work(db,MANAGER)).get("review")),valid)
                    self.assertEqual(bool(dict(org_growth._at_work(db,ACTOR)).get("accepted")),valid)
                    self.assertEqual(bool(org_formation._evidence(db,NOW+2,[ACTOR])[ACTOR]["verified"].get("accepted_work")),valid)
                    ref=f"work:{work}/v:{1 if mode=='first' else 2}"
                    for artifact in (ref,f"project:{project}/"+ref):
                        if valid:
                            self.assertTrue(org_study_evidence.work_pin(db,NOW+2,artifact,actor=ACTOR))
                        else:
                            with self.assertRaises(store.Conflict):
                                org_study_evidence.work_pin(db,NOW+2,artifact,actor=ACTOR)
                    if not valid:
                        self.assertEqual(standing(db),BEFORE)
                        self.assertFalse(org_repairs.proof(db,work,ACTOR))
                        self.assertFalse(repairs.active_repairs(db))

    def test_owner_can_define_another_ratio_fallback_but_cannot_certify_a_constant(self):
        independent = [(dict(total=30, count=5), 6), (dict(total=3, count=4), 0.75)]
        for code, valid in ((repairs.DIVIDE + " if data['count'] else 99", True), ("return 99", False)):
            with self.subTest(code=code):
                self.fresh()
                failed = self.prepare(0, repairs.DIVIDE, repairs.ZERO)
                self.prepare(failed, code, repairs.ONE)
                with store.database(self.path) as db:
                    card, = org_repairs.cards(db, ACTOR)
                    self.assertEqual(card["status"], "unconfirmed")
                    self.assertNotIn("expected",card["cases"][0])
                    self.assertEqual(card["cases"][0]["actual"], 99)
                    self.assertEqual(standing(db), BEFORE)
                with self.assertRaises(ValueError):
                    self.act(request(card, 99, [(dict(total=1, count=2), 99), (dict(total=3, count=4), 99)]))
                self.assertEqual(self.act(request(card, 99, independent))["passed"], valid)
                self.cold()
                with store.database(self.path) as db:
                    latest, = org_repairs.cards(db, ACTOR)
                    self.assertEqual(latest["method"], "owner")
                    self.assertEqual([c["passed"] for c in latest["cases"]], [True, valid, valid])
                    self.assertEqual(standing(db), CHECKED if valid else BEFORE)

    def test_withdrawal_after_examples_were_run_blocks_commit_and_hides_the_pair(self):
        from studio import org_knowledge
        with store.database(self.path, write=True) as db:
            source, context = repairs.Repairs().reviewed_handoff(db)
            failed = repairs.save(db, code=FIRST, fixture="[]", ok=False, context=context, title=repairs.FACT)
            repairs.save(db, failed, GUARD, "[10,20]")
            card, = org_repairs.cards(db, ACTOR)
            data = dict(request(card), action="calculation_check")
        replay = org_repairs.prepare_owner(self.path, data)
        with store.database(self.path, write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db, source, now=NOW+5))
            with self.assertRaises(store.Conflict):
                org_repairs.owner(db, NOW+6, data, replay)
            self.assertNotIn("calculation_repairs", org_standing.view(db, ACTOR, NOW+7))
            self.assertEqual(org_repairs.cards(db, ACTOR), [])
            self.assertEqual(standing(db), BEFORE)

    def test_changed_results_retire_an_earlier_owner_offer(self):
        with store.database(self.path,write=True) as db:
            card=held(db)
            old=request(card)
        result=self.act(old)
        self.assertTrue(result["passed"])
        with patch.object(org_lab,"run",side_effect=AssertionError("Stale owner offer executed")):
            self.assertEqual(self.act(old),result)
            with self.assertRaises(store.Conflict):
                self.act(dict(old,request_id="stale"))
        with store.database(self.path) as db:
            fresh,=org_repairs.cards(db,ACTOR)
            self.assertGreater(fresh["revision"],card["revision"])
            self.assertEqual(standing(db),CHECKED)
            self.assertEqual(repairs.active_repairs(db),[card["work"]])

    def test_later_owner_execution_can_resolve_a_timeout_without_erasing_it(self):
        failed = self.prepare(0, FIRST, "[]")
        runner = org_lab.run
        def interrupted(source, data):
            if data == []:
                return dict(ok=False, output="The check timed out.")
            return runner(source, data)
        with patch.object(org_lab, "run", side_effect=interrupted):
            work = self.prepare(failed, GUARD, "[10,20]")
        with store.database(self.path) as db:
            card, = org_repairs.cards(db, ACTOR)
            self.assertEqual(standing(db), BEFORE)
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (work, failed, 0))
        self.assertTrue(self.act(request(card))["passed"])
        self.cold()
        with store.database(self.path) as db:
            self.assertEqual(standing(db), CHECKED)
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (work, failed, 0))
            latest, = org_repairs.cards(db, ACTOR)
            self.assertTrue(all(test["passed"] for test in latest["cases"]))
            self.assertEqual(latest["revision"], card["revision"]+1)
