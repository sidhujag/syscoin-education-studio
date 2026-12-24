"""A repair must work on the saved failure before it can influence staffing or effort."""
from tests import seeded_roster

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests import historical_brain_fixture as org_brain
from studio import org_capacity, org_growth, org_knowledge, org_lab, org_lineage
from studio import organization, org_projects, org_repairs, org_review_links, org_reviews, org_store as store, org_work
from tests import test_org_quality as quality, test_org_reviews as reviews


NOW = reviews.NOW
ACTOR = "rpc"
MANAGER = "engineering-team"
ZERO = '{"count":0,"total":90}'
ONE = '{"count":1,"total":90}'
DIVIDE = "return data['total'] / data['count']"
FIXED = DIVIDE + " if data['count'] else None"
FACT = quality.EVIDENCE[0]["quote"]


def example(previous=0, code=DIVIDE, fixture=ZERO, kind="program"):
    return dict(kind=kind,title="Mean latency",body="Handle a zero count.",code=code,
                fixture=fixture,revision_of=previous)


def save(db, previous=0, code=DIVIDE, fixture=ZERO, *, kind="program", ok=True, capture=True,
         context=None, title="Mean latency", now=NOW, reviewed=False):
    author=store.member(db,ACTOR)
    spec=org_work.prepare(dict(example(previous,code,fixture,kind),title=title),{})
    if spec["ok"] is not ok:
        raise AssertionError(spec["output"])
    ident=org_work.save(db,now,author,spec,[])
    if capture:
        org_growth.capture(db,author,now,context or {},ident,None,"",None)
    if context:
        org_review_links.bind_work(db,context,ident,spec)
    if reviewed:
        check(db,ident,now=now)
    return ident


def check(db, work, *, now=NOW, expected=None, controls=None):
    """Test fixture: independently specified ratio expectations, never production defaults."""
    from studio import org_repair_cases
    card,=org_repairs.cards(db,ACTOR,work=work)
    examples=controls or [dict(input=dict(total=8,count=2),expected=4),
                          dict(input=dict(total=15,count=3),expected=5)]
    request=dict(action="calculation_check",request_id=f"fixture-{work}",version=store.settings(db)["version"],
                 work=work,failed_work=card["failed_work"],revision=card["revision"],
                 expected=store.compact(expected),controls=store.compact(examples))
    row, failure=org_repairs._selection(db,request)
    replay=org_repair_cases.evaluate(failure,row,owner=org_repair_cases.owner_examples(
        request["expected"],request["controls"],failure,row))
    assert org_repairs.owner(db,now,request,replay)["passed"]


def historical_check(db, work, failed, *, now=NOW):
    """A previously stored automatic receipt, fabricated only inside tests."""
    cases=[dict(origin="failure",input=dict(total=90,count=0),actual=None,expected=None,passed=True),
           dict(origin="control",input=dict(total=8,count=2),actual=4,expected=4,passed=True),
           dict(origin="control",input=dict(total=15,count=3),actual=5,expected=5,passed=True)]
    db.execute("""INSERT INTO org_calculation_checks(work,failed,at,method,status,cases)
        VALUES(?,?,?,'arithmetic','checked',?)""",(work,failed,now,store.compact(cases)))


def standing(db):
    return (org_growth.baseline(db,store.member(db,ACTOR))[0],
            org_reviews.level(db,ACTOR))


class Repairs(TestCase):
    def setUp(self):
        case=reviews.Reviews()
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.path=case.path

    def reviewed_handoff(self,db):
        org_capacity.start(db,2,NOW,deployment="",ceiling=2)
        tasks=quality.Quality()
        tasks.configure(db,quality.ASTRA)
        job=tasks.launch(db,"engineering-tools")
        source=tasks.finish(db,job)
        self.assertEqual(tasks.review(db,quality.vote(job),actor=MANAGER),"met")
        event=store.event(db,NOW,MANAGER,"handoff","Review the result",FACT,peer=ACTOR,notify=True)
        org_review_links.bind(db,event,{job})
        packet=org_brain.prepare(db,store.member(db,ACTOR),{},NOW)[0]
        self.assertIn(FACT,str(packet["messages"]))
        return source,packet

    def test_withdrawal_between_offer_and_vote_rejects_the_offered_repair(self):
        with store.database(self.path,write=True) as db:
            first=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            fixed=save(db,first,FIXED,context=context,title=FACT,reviewed=True)
            packet=reviews.packet(db,MANAGER,NOW)
            offered=next(r for r in packet["review_cycle"]["reports"] if r["id"]==ACTOR)
            self.assertEqual(offered["proof"]["work_id"],fixed)
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            reviews.submit(db,MANAGER,NOW+6,packet,[reviews.assess(offered,"advance")])
            self.assertFalse(db.execute("SELECT 1 FROM org_assessments WHERE actor=?",(ACTOR,)).fetchone())
            self.assertEqual(standing(db),(1,0))

    def test_reviewed_repair_with_project_pin_survives_nested_standing_query(self):
        # Exercise the complete standing query, including lazily installed source and
        # project receipts. Each predicate worked separately on SQLite 3.40.
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            fixed=save(db,failed,FIXED,ONE,context=context,title=FACT,reviewed=True)
            person=store.member(db,ACTOR)
            project=org_projects.apply(db,store.member(db,MANAGER),NOW,dict(
                action="create",id=0,title="Latency",body="Verify latency.",status="active",lead_id=ACTOR))
            org_projects.apply(db,person,NOW,dict(
                action="update",id=project,title="",body="Review this calculation.",lead_id="",status=""),fixed)
            # The engineer who produced the reviewed source has one award too.
            self.assertEqual(standing(db),(2,0))
            self.assertTrue(org_reviews._advance(db,person,MANAGER,NOW,org_reviews._proof(db,ACTOR),"Checked"))
        with store.database(self.path,write=True) as db:
            self.assertEqual(standing(db),(3,3))
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            self.assertEqual(standing(db),(1,0))

    def test_withdrawn_repair_loses_standing_but_preserves_the_original_audit(self):
        with store.database(self.path,write=True) as db:
            first=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            fixed=save(db,first,FIXED,ONE,context=context,title=FACT,reviewed=True)
            author=store.member(db,ACTOR)
            proof=org_reviews._proof(db,ACTOR)
            self.assertTrue(org_reviews._advance(db,author,MANAGER,NOW,proof,"Reviewed"))
            self.assertIn(FACT,str(org_growth.history(db,author)["milestones"]))
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
        seeded_roster.init(self.path,NOW+10)
        with store.database(self.path,write=True) as db:
            self.assertEqual(standing(db),(1,0))
            author=store.member(db,ACTOR)
            self.assertFalse(org_growth.history(db,author)["milestones"])
            self.assertFalse(org_brain.prepare(db,author,{},NOW+10)[0]["practice"])
            self.assertEqual(org_reviews._reassess(db,ACTOR)[0]["milestone"],proof)
            self.assertIn(FACT,db.execute("SELECT detail FROM org_milestones WHERE id=?",(proof,)).fetchone()[0])
            self.assertEqual(db.execute("SELECT milestone FROM org_advances").fetchone()[0],proof)
            fresh=save(db,fixed,FIXED,now=NOW+11,reviewed=True)
            self.assertEqual(org_reviews._evidence(db,ACTOR)["proof"]["work_id"],fresh)
            self.assertTrue(org_reviews._advance(db,author,MANAGER,NOW+12,org_reviews._proof(db,ACTOR),"Rechecked"))
            self.assertEqual(db.execute("SELECT milestone FROM org_advance_history").fetchone()[0],proof)
            self.assertEqual(standing(db),(3,3))

    def test_original_failed_work_is_a_required_source_too(self):
        with store.database(self.path,write=True) as db:
            source,context=self.reviewed_handoff(db)
            first=save(db,ok=False,context=context,title=FACT)
            fixed=save(db,first,FIXED,reviewed=True)
            self.assertTrue(org_reviews._proof(db,ACTOR))
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            self.assertEqual(standing(db),(1,0))
        spec=org_work.prepare(example(fixed,FIXED,ONE),{})
        with patch.object(org_lab,"run",side_effect=AssertionError("Replayed a withdrawn fixture")):
            org_repairs.prepare(self.path,ACTOR,spec)
        self.assertNotIn("_replay",spec)

    def test_withdrawn_input_correction_keeps_independent_third_revision(self):
        with store.database(self.path,write=True) as db:
            first=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            corrected=save(db,first,DIVIDE,ONE,context=context,title=FACT)
            self.assertIsNone(org_reviews._proof(db,ACTOR))
            fixed=save(db,corrected,FIXED,reviewed=True)
            self.assertEqual(org_reviews._evidence(db,ACTOR)["proof"]["work_id"],fixed)
            shown=org_brain.prepare(db,store.member(db,ACTOR),{},NOW)[0]
            inputs=org_lineage.Inputs()
            inputs._practice(db,shown)
            self.assertTrue(inputs.current(db,NOW))
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            self.assertFalse(inputs.current(db,NOW+5))
            active=org_growth.history(db,store.member(db,ACTOR))["milestones"]
            self.assertEqual([item["work_id"] for item in active],[fixed])
            self.assertNotIn(FACT,str(active))
            self.assertEqual(standing(db),(2,0))

    def test_input_correction_cannot_combine_with_a_handoff_or_enable_a_vote(self):
        with store.database(self.path,write=True) as db:
            org_growth._record(db,NOW,ACTOR,"handoff","old","Prior handoff","A colleague used it.")
            before=standing(db)
            failed=save(db,ok=False)
            corrected=save(db,failed,fixture=ONE)
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (corrected,failed,0))
            with patch.object(org_lab,"run",side_effect=AssertionError("Repeated replay")):
                org_growth.capture(db,store.member(db,ACTOR),NOW,{},corrected,None,"",None)
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"handoff":1,"input_correction":1})
            packet=reviews.packet(db,MANAGER,NOW)
            report=next(item for item in packet["review_cycle"]["reports"] if item["id"]==ACTOR)
            self.assertNotIn("proof",report)
            reviews.submit(db,MANAGER,NOW,packet,[reviews.assess(report,"advance")])
            self.assertEqual(standing(db),before)
        seeded_roster.init(self.path,NOW+30)
        with store.database(self.path) as db:
            self.assertEqual(standing(db),before)
            self.assertFalse(db.execute("SELECT 1 FROM org_advances").fetchone())

    def test_first_failure_survives_changed_code_input_and_intervening_failure(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            other=save(db,failed,"return data['missing']",ONE,ok=False)
            missed=save(db,other,DIVIDE+" + 1",ONE)
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"unconfirmed":1})
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (missed,failed,0))
            self.assertEqual(standing(db),(1,0))
            self.assertIsNone(org_reviews._proof(db,ACTOR))
            fixed=save(db,missed,FIXED,ONE,reviewed=True)
            evidence=org_reviews._evidence(db,ACTOR,NOW)
            self.assertEqual(evidence["proof"]["calculation"],
                             dict(failed_work=failed,failed_version=1,repaired_version=4,separate_replay=1))
            self.assertEqual(standing(db),(2,0))
            self.assertTrue(org_reviews._advance(db,store.member(db,ACTOR),MANAGER,NOW,
                                                evidence["milestone"],"Checked both runs."))
            save(db,fixed,FIXED,ZERO,reviewed=True)
            self.assertIsNone(org_reviews._proof(db,ACTOR))
            self.assertEqual(dict(org_growth._at_work(db,ACTOR))["repair"],1)
        with patch.object(org_lab,"run",side_effect=AssertionError("Reopened old code")):
            seeded_roster.init(self.path,NOW+60)
            with store.database(self.path) as db:
                self.assertEqual(standing(db),(3,3))

    def test_held_chart_cannot_pass_by_changing_format_or_breaking_old_shape(self):
        code="return {'labels':['count'],'values':[1] if data['count'] else []}"
        with store.database(self.path,write=True) as db:
            failed=save(db,kind="chart",code=code,ok=False)
            program=save(db,failed,"return 1",ZERO)
            invalid=save(db,program,code.replace("[1]","[2]"),ONE,kind="chart")
            self.assertIsNone(org_reviews._proof(db,ACTOR))
            fixed=save(db,invalid,"return {'labels':['count'],'values':[data['count']]}",ONE,kind="chart")
            self.assertIsNone(org_reviews._proof(db,ACTOR))
            check = org_repairs.cards(db,ACTOR)[0]
        # Shape alone cannot establish the intended heights of the bars.
        def chart(value):
            return dict(labels=["count"],values=[value])
        owner = dict(action="calculation_check",request_id="chart",version=1,revision=check["revision"],
                     work=fixed,failed_work=failed,expected=store.compact(chart(0)),
                     controls=store.compact([dict(input=dict(count=i,total=90),expected=chart(i)) for i in (2,3)]))
        self.assertTrue(organization.act(SimpleNamespace(db_path=self.path),owner,now=NOW+1)["passed"])
        with store.database(self.path) as db:
            self.assertEqual(org_reviews._evidence(db,ACTOR)["proof"]["work_id"],fixed)

    def test_malformed_initial_input_cannot_prove_a_repair(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,fixture="{bad",ok=False)
            corrected=save(db,failed,FIXED,ONE)
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"input_correction":1})
            self.assertIsNone(org_reviews._proof(db,ACTOR))
            first_run=save(db,corrected,ok=False)
            save(db,first_run,FIXED,reviewed=True)
            self.assertEqual(org_reviews._evidence(db,ACTOR)["proof"]["calculation"]["failed_work"],first_run)

    def test_unsupported_repair_label_or_unrelated_success_is_never_proof(self):
        with store.database(self.path,write=True) as db:
            before=standing(db)
            success=save(db,fixture=ONE)
            for ref,work in (("unsupported",None),(success,success)):
                org_growth._record(db,NOW,ACTOR,"repair",ref,"Repaired a calculation","Claim",work)
            self.assertEqual(standing(db),before)
            self.assertIsNone(org_reviews._proof(db,ACTOR))
            self.assertFalse(org_reviews._advance(db,store.member(db,ACTOR),MANAGER,NOW,2,"Unsupported"))

    def test_independent_experiment_and_handoff_still_count(self):
        with store.database(self.path,write=True) as db:
            save(db,fixture=ONE)
            org_growth._record(db,NOW,ACTOR,"handoff","old","Prior handoff","A colleague used it.")
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"handoff":1,"experiment":1})
            self.assertEqual(standing(db),(2,0))
            self.assertIsNone(org_reviews._proof(db,ACTOR))

    def test_missing_replay_holds_inflight_practice_and_vote_then_restores_only_one(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            fixed=save(db,failed,FIXED,ONE,reviewed=True)
            original=org_reviews._proof(db,ACTOR)
            packet=reviews.packet(db,MANAGER,NOW)
            report=next(r for r in packet["review_cycle"]["reports"] if r["id"]==ACTOR)
            inputs=org_lineage.Inputs()
            inputs._practice(db,dict(you=dict(id=ACTOR),practice=[dict(id=original)]))
            self.assertTrue(inputs.current(db,NOW))
            db.execute("DELETE FROM org_calculation_replays")
            self.assertFalse(inputs.current(db,NOW))
            reviews.submit(db,MANAGER,NOW,packet,[reviews.assess(report,"advance")])
            self.assertEqual(standing(db),(1,0))
            self.assertFalse(db.execute("SELECT 1 FROM org_assessments").fetchone())
            save(db,fixed,FIXED,reviewed=True)
            current=org_reviews._proof(db,ACTOR)
            self.assertNotEqual(original,current)
            db.execute("INSERT INTO org_calculation_replays VALUES(?,?,1)",(fixed,failed))
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"repair":1})
            self.assertIsNone(org_reviews._proof(db,ACTOR,NOW,original))
            self.assertEqual(org_reviews._proof(db,ACTOR),current)

    def test_legacy_repair_holds_without_replay_and_new_proof_restores_once(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            unsupported=save(db,failed,DIVIDE+" + 1",ONE,capture=False)
            old=org_growth._record(db,NOW,ACTOR,"repair",failed,"Repaired a calculation","Legacy",unsupported)
            db.execute("""INSERT INTO org_advances(actor,reviewer,at,level,milestone,reason)
                VALUES(?,?,?,3,?,'Original vote')""",(ACTOR,MANAGER,NOW,old))
        with patch.object(org_lab,"run",side_effect=AssertionError("Reopened old code")):
            for now in (NOW+1,NOW+2):
                seeded_roster.init(self.path,now)
                with store.database(self.path) as db:
                    db.execute("PRAGMA query_only=ON")
                    self.assertEqual(standing(db),(1,0))
                    review=org_reviews._evidence(db,ACTOR)
                    self.assertIn("repair",review["reassessment"][0]["reason"])
                    self.assertIsNone(review["milestone"])
        with store.database(self.path,write=True) as db:
            verified=save(db,unsupported,FIXED,reviewed=True)
            receipt=org_reviews._evidence(db,ACTOR)
            self.assertEqual(receipt["proof"]["work_id"],verified)
            self.assertEqual(standing(db),(2,0))
            self.assertTrue(org_reviews._advance(db,store.member(db,ACTOR),MANAGER,NOW+3,
                                                 receipt["milestone"],"Verified replay"))
            self.assertEqual(standing(db),(3,3))
            self.assertEqual(tuple(db.execute("SELECT milestone,reason FROM org_advance_history").fetchone()),
                             (old,"Original vote"))
            save(db,verified,FIXED,ONE,reviewed=True)
            self.assertIsNone(org_reviews._proof(db,ACTOR))
            self.assertEqual(db.execute("SELECT count(*) FROM org_advances").fetchone()[0],1)
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"repair":1})

    def test_historical_run_on_same_input_keeps_its_credit_on_read_only_workspace(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            verified=save(db,failed,FIXED,capture=False)
            proof=org_growth._record(db,NOW,ACTOR,"repair",failed,"Repaired a calculation","Legacy",verified)
            # The historical receipt was already stored, never synthesized on opening.
            historical_check(db,verified,failed)
            org_repairs.install(db)
            self.assertTrue(org_reviews._advance(db,store.member(db,ACTOR),MANAGER,NOW,proof,"Verified"))
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(standing(db),(3,3))
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calculation_replays'").fetchone())

    def test_stale_preflight_cannot_certify_a_different_revision(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
        spec=org_work.prepare(example(failed,FIXED,ONE),{})
        org_repairs.prepare(self.path,ACTOR,spec)
        with store.database(self.path,write=True) as db:
            work=save(db,failed,DIVIDE+" + 1",ONE,capture=False)
            org_growth.capture(db,store.member(db,ACTOR),NOW,{},work,None,"",None,replay=spec["_replay"])
            self.assertIsNone(org_reviews._proof(db,ACTOR))

    def test_preflight_replays_saved_data_outside_the_workspace_writer(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
        calls=[]
        run=org_lab.run
        def runner(source,data):
            self.assertEqual(source,FIXED)
            with store.database(self.path) as db:
                db.execute("PRAGMA busy_timeout=0")
                db.execute("UPDATE org_control SET id=id WHERE 0")
            calls.append(data["count"])
            return run(source,data)
        with patch.object(org_lab,"run",side_effect=runner):
            spec=org_work.prepare(example(failed,FIXED,ONE),{})
            org_repairs.prepare(self.path,ACTOR,spec)
            with store.database(self.path,write=True) as db:
                person=store.member(db,ACTOR)
                work=org_work.save(db,NOW,person,spec,[])
                org_growth.capture(db,person,NOW,{},work,None,"",None,replay=spec["_replay"])
        self.assertEqual(calls[:2],[1,0])
        self.assertEqual(calls,[1,0])  # No generated control cases or inferred expectations.
        seeded_roster.init(self.path,NOW+30)
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (work,failed,1))
            self.assertEqual(standing(db),(1,0))
            self.assertEqual(org_repairs.cards(db,ACTOR)[0]["method"],"none")
