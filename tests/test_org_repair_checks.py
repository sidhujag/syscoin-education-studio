"""Only a checked repair can influence staffing, acceptance or a study."""

from types import SimpleNamespace
from unittest import TestCase

from studio import organization, org_formation, org_growth, org_repairs
from studio import org_signoffs, org_standing, org_store as store, org_study_evidence
from tests import test_org_repairs as repairs
from tests import seeded_roster
from tests.historical_calculation_fixture import receipt
from tests.native_pg_fixture import reopen_workspace


NOW, ACTOR, MANAGER = repairs.NOW, repairs.ACTOR, repairs.MANAGER
FIRST = "return sum(data) / len(data)"
GUARD = FIRST + " if data else None"
BEFORE = (1, 0, 0)
CHECKED = (2, 0, 1)


def standing(db):
    current = org_formation._evidence(db, NOW, [ACTOR])[ACTOR]["verified"]
    return (*repairs.standing(db), current.get("calculation_repairs", 0))


def held(db, *, replayed=True):
    failed = repairs.save(db, code=FIRST, fixture="[]", ok=False)
    work = repairs.save(db, failed, GUARD, "[10,20]",output=15)
    db.execute("INSERT INTO org_calculation_replays VALUES(%s,%s,%s)",(work,failed,int(replayed)))
    receipt(db,work,failed,NOW,[dict(origin="failure",input=[],passed=None)],
            method="none",status="unconfirmed")
    card,=org_repairs.cards(db,ACTOR,work=work)
    assert (card["work"], card["failed_work"]) == (work, failed)
    return card


def mean_receipt(db,card,*,valid=True):
    work,failed=card["work"],card["failed_work"]
    cases=[dict(origin="failure",input=[],actual=None,expected=None if valid else 0,passed=valid),
           dict(origin="control",input=[1,3,5],actual=3,expected=3,passed=True),
           dict(origin="control",input=[2,4,6],actual=4,expected=4,passed=True)]
    receipt(db,work,failed,NOW,cases,status="checked" if valid else "mismatch")
    if valid:
        repairs.award(db,work,failed)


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

    def test_retired_owner_action_cannot_change_the_stored_receipt_or_budget(self):
        with store.database(self.path,write=True) as db:
            card=held(db)
            settings=store.settings(db)
            before=tuple(settings)
        payload=dict(action="calculation_check",request_id="historical-offer",version=settings["version"],
                     revision=card["revision"],work=card["work"],failed_work=card["failed_work"],
                     expected="null",controls='[{"input":[1,3,5],"expected":3},{"input":[2,4,6],"expected":4}]')
        with self.assertRaisesRegex(ValueError,"Unknown owner action"):
            organization.act(SimpleNamespace(db_path=self.path),payload,now=NOW+1)
        with store.database(self.path) as db:
            self.assertEqual(org_repairs.cards(db,ACTOR),[card])
            self.assertEqual(tuple(store.settings(db)),before)
            self.assertEqual(standing(db),BEFORE)
            self.assertFalse(db.execute("SELECT 1 FROM org_receipts WHERE request_id=%s",
                                        (payload["request_id"],)).fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def test_review_and_priority_depend_on_saved_results_even_when_both_runs_succeeded(self):
        with store.database(self.path,write=True) as db:
            card=held(db)
            self.assertEqual((card["method"],card["status"]),("none","unconfirmed"))
            self.assertNotIn("expected",card["cases"][0])
            self.assertEqual(standing(db),BEFORE)
            mean_receipt(db,card,valid=False)
            mismatch,=org_repairs.cards(db,ACTOR)
            self.assertEqual(mismatch["status"],"mismatch")
            self.assertEqual([c["passed"] for c in mismatch["cases"]],[False,True,True])
            self.assertEqual(standing(db),BEFORE)
            mean_receipt(db,card)
            success,=org_repairs.cards(db,ACTOR)
            self.assertEqual(success["status"],"checked")
            self.assertEqual(standing(db),CHECKED)
        self.cold()
        with store.database(self.path) as db:
            self.assertEqual(standing(db),CHECKED)
            self.assertEqual(org_standing.view(db,ACTOR,NOW)["calculation_repairs"],[success])
            self.assertEqual(db.execute("SELECT count(*) FROM org_calculation_checks").fetchone()[0],3)

    def test_actual_results_and_failed_inputs_never_copy_private_text(self):
        secret="PERSONAL_NOTE"
        with store.database(self.path,write=True) as db:
            failed=repairs.save(db,code="return data['x']/data['n']",fixture=store.compact(dict(x=7,n=0,note=secret)),ok=False)
            work=repairs.save(db,failed,"return data['note']",store.compact(dict(x=7,n=2,note=secret)),output=secret)
            receipt(db,work,failed,NOW,[dict(origin="failure",passed=None)],method="none",status="unconfirmed")
        with store.database(self.path) as db:
            for view in (org_standing.view(db,ACTOR,NOW), {"calculation_repairs":org_repairs.cards(db,ACTOR)}):
                card,=view["calculation_repairs"]
                self.assertNotIn(secret,str(view))
                self.assertNotIn("input",card["cases"][0])
                self.assertNotIn("actual",card["cases"][0])
                self.assertNotIn("data[",str(card))

    def test_unsupported_archived_constant_cannot_gain_credit_on_reopen(self):
        with store.database(self.path,write=True) as db:
            failed=repairs.save(db,ok=False)
            work=repairs.save(db,failed,"return 99",output=99)
            old=org_growth._record(db,NOW,ACTOR,"repair",failed,"Repaired","Historical",work)
            self.assertEqual(standing(db),BEFORE)
            self.assertIsNotNone(old)
        for _ in range(2):
            self.cold()
            with store.database(self.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                self.assertEqual(standing(db),BEFORE)
                self.assertFalse(org_repairs.proof(db,work,ACTOR))
                card,=org_repairs.cards(db,ACTOR)
                self.assertEqual(card["cases"],[])
        with store.database(self.path,write=True) as db:
            self.assertEqual(standing(db),BEFORE)
            fixed=repairs.save(db,work,repairs.FIXED,repairs.ONE,now=NOW+10,reviewed=True,output=90)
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
                        work=repairs.save(db,fixture=repairs.ONE,output=90)
                    else:
                        failed=repairs.save(db,ok=False)
                        work=repairs.save(db,failed,repairs.FIXED if valid else "return 99",repairs.ONE,reviewed=valid,output=90 if valid else 99)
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

    def test_withdrawing_either_source_hides_the_entire_report(self):
        from studio import org_knowledge
        with store.database(self.path,write=True) as db:
            source,context=repairs.Repairs().reviewed_handoff(db)
            failed=repairs.save(db,code=FIRST,fixture="[]",ok=False,context=context,title=repairs.FACT)
            repairs.save(db,failed,GUARD,"[10,20]",output=15)
            self.assertEqual(len(org_repairs.cards(db,ACTOR)),1)
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            self.assertNotIn("calculation_repairs",org_standing.view(db,ACTOR,NOW+7))
            self.assertEqual(org_repairs.cards(db,ACTOR),[])
            self.assertEqual(standing(db),BEFORE)

    def test_existing_owner_evidence_preserves_an_earlier_timeout(self):
        with store.database(self.path,write=True) as db:
            card=held(db,replayed=False)
            self.assertEqual(standing(db),BEFORE)
            mean_receipt(db,card)
        self.cold()
        with store.database(self.path) as db:
            self.assertEqual(standing(db),CHECKED)
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (card["work"],card["failed_work"],0))
            latest,=org_repairs.cards(db,ACTOR)
            self.assertTrue(all(test["passed"] for test in latest["cases"]))
            self.assertEqual(latest["revision"],card["revision"]+1)
