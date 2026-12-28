"""A repair must work on the saved failure before it can influence staffing or effort."""
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace

from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from tests import historical_session_fixture
from studio import org_growth, org_knowledge, org_lab, org_lineage
from studio import organization, org_repairs, org_review_links, org_store as store, org_work



NOW = 1_800_000_000
ACTOR = "rpc"
MANAGER = "engineering-team"
ZERO = '{"count":0,"total":90}'
ONE = '{"count":1,"total":90}'
DIVIDE = "return data['total'] / data['count']"
FIXED = DIVIDE + " if data['count'] else None"
FACT = "Red v12 returned a block hash."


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
        VALUES(%s,%s,%s,'arithmetic','checked',%s)""",(work,failed,now,store.compact(cases)))


def standing(db):
    from studio import org_reviews
    return (org_growth.baseline(db,store.member(db,ACTOR))[0],
            org_reviews.level(db,ACTOR))


def active_repairs(db):
    return [work for work, in db.execute(f"""SELECT work_id FROM org_milestones
        WHERE member_id=%s AND kind='repair' AND {org_growth.current(db)} ORDER BY id""",(ACTOR,))]


def milestone(db,work):
    return db.execute("SELECT id FROM org_milestones WHERE member_id=%s AND kind='repair' AND work_id=%s",
                      (ACTOR,work)).fetchone()[0]


class Repairs(TestCase):
    def setUp(self):
        self.path=seeded_roster.init(self,NOW-30)

    def cold(self):
        previous=self.path
        self.path=reopen_workspace(self,previous)
        previous.pool.close()

    def reviewed_handoff(self,db):
        # Existing reviewed/source evidence, not a new hosted turn or review.
        job,source=historical_session_fixture.seed_completed(db,NOW,"engineering-tools",FACT)
        event=store.event(db,NOW,MANAGER,"handoff","Review the result",FACT,peer=ACTOR,notify=True)
        org_review_links.bind(db,event,{job})
        actual=db.execute("SELECT body FROM org_events WHERE id=%s",(event,)).fetchone()[0]
        packet=dict(you=dict(id=ACTOR),messages=[dict(id=event,kind="handoff",body=actual)])
        self.assertIn(FACT,str(packet["messages"]))
        return source,packet

    def test_withdrawal_between_owner_offer_and_commit_rejects_the_offered_repair(self):
        with store.database(self.path,write=True) as db:
            first=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            fixed=save(db,first,FIXED,ONE,context=context,title=FACT)
            card,=org_repairs.cards(db,ACTOR)
            data=dict(action="calculation_check",request_id="withdrawn",version=store.settings(db)["version"],
                      revision=card["revision"],work=fixed,failed_work=first,expected="null",
                      controls=store.compact([dict(input=dict(total=8,count=2),expected=4),
                                              dict(input=dict(total=15,count=3),expected=5)]))
        replay=org_repairs.prepare_owner(self.path,data)
        with store.database(self.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            with self.assertRaises(store.Conflict):org_repairs.owner(db,NOW+6,data,replay)
            self.assertFalse(active_repairs(db))
            self.assertFalse(org_repairs.proof(db,fixed,ACTOR))
            self.assertEqual(standing(db),(1,0))

    def test_reviewed_repair_with_source_pin_survives_nested_standing_query(self):
        from studio import org_standing, org_study_evidence
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            fixed=save(db,failed,FIXED,ONE,context=context,title=FACT,reviewed=True)
            self.assertEqual(standing(db),(2,0))
            self.assertTrue(org_repairs.proof(db,fixed,ACTOR))
        with store.database(self.path) as db:
            self.assertTrue(org_study_evidence.work_pin(db,NOW,f"work:{fixed}/v:2",actor=ACTOR))
            self.assertEqual(org_standing.view(db,ACTOR,NOW)["calculation_repairs"][0]["status"],"checked")
        with store.database(self.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            self.assertEqual(standing(db),(1,0))
            with self.assertRaises(store.Conflict):
                org_study_evidence.work_pin(db,NOW+5,f"work:{fixed}/v:2",actor=ACTOR)

    def test_withdrawn_repair_loses_standing_but_preserves_the_original_audit(self):
        from studio import org_standing
        with store.database(self.path,write=True) as db:
            first=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            fixed=save(db,first,FIXED,ONE,context=context,title=FACT,reviewed=True)
            prior=milestone(db,fixed)
            self.assertEqual(active_repairs(db),[fixed])
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
        self.cold()
        with store.database(self.path,write=True) as db:
            self.assertEqual(standing(db),(1,0))
            self.assertFalse(active_repairs(db))
            self.assertNotIn(FACT,str(org_standing.view(db,ACTOR,NOW+10)))
            self.assertIn(FACT,db.execute("SELECT detail FROM org_milestones WHERE id=%s",(prior,)).fetchone()[0])
            fresh=save(db,fixed,FIXED,now=NOW+11,reviewed=True)
            self.assertEqual(active_repairs(db),[fresh])
            self.assertEqual(db.execute("SELECT work_id FROM org_milestones WHERE id=%s",(prior,)).fetchone()[0],fixed)
            self.assertEqual(standing(db),(2,0))

    def test_original_failed_work_is_a_required_source_too(self):
        with store.database(self.path,write=True) as db:
            source,context=self.reviewed_handoff(db)
            first=save(db,ok=False,context=context,title=FACT)
            fixed=save(db,first,FIXED,reviewed=True)
            self.assertTrue(org_repairs.proof(db,fixed,ACTOR))
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            self.assertEqual(standing(db),(1,0))
        spec=org_work.prepare(example(fixed,FIXED,ONE),{})
        with patch.object(org_lab,"run",side_effect=AssertionError("Replayed a withdrawn fixture")):
            org_repairs.prepare(self.path,ACTOR,spec)
        self.assertNotIn("_replay",spec)

    def test_withdrawn_input_correction_keeps_independent_third_revision(self):
        from studio import org_standing
        with store.database(self.path,write=True) as db:
            first=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            corrected=save(db,first,DIVIDE,ONE,context=context,title=FACT)
            self.assertFalse(active_repairs(db))
            fixed=save(db,corrected,FIXED,reviewed=True)
            self.assertEqual(active_repairs(db),[fixed])
            correction=db.execute("SELECT id FROM org_milestones WHERE work_id=%s",(corrected,)).fetchone()[0]
            inputs=org_lineage.Inputs()
            inputs._practice(db,dict(you=dict(id=ACTOR),practice=[dict(id=correction)]))
            self.assertTrue(inputs.current(db,NOW))
            self.assertTrue(org_knowledge.withdraw(db,source,now=NOW+5))
            self.assertFalse(inputs.current(db,NOW+5))
            self.assertEqual(active_repairs(db),[fixed])
            self.assertNotIn(FACT,str(org_standing.view(db,ACTOR,NOW+5)))
            self.assertEqual(standing(db),(2,0))

    def test_input_correction_cannot_combine_with_a_handoff_or_establish_repair(self):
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
            self.assertFalse(active_repairs(db))
            self.assertFalse(org_repairs.proof(db,corrected,ACTOR))
            self.assertEqual(standing(db),before)
        self.cold()
        with store.database(self.path) as db:
            self.assertEqual(standing(db),before)
            self.assertFalse(active_repairs(db))

    def test_first_failure_survives_changed_code_input_and_intervening_failure(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            other=save(db,failed,"return data['missing']",ONE,ok=False)
            missed=save(db,other,DIVIDE+" + 1",ONE)
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"unconfirmed":1})
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (missed,failed,0))
            self.assertEqual(standing(db),(1,0))
            self.assertFalse(active_repairs(db))
            fixed=save(db,missed,FIXED,ONE,reviewed=True)
            self.assertEqual(org_repairs.proof(db,fixed,ACTOR),
                             dict(failed_work=failed,failed_version=1,repaired_version=4,separate_replay=1))
            self.assertEqual(standing(db),(2,0))
            self.assertEqual(active_repairs(db),[fixed])
            later=save(db,fixed,FIXED,ZERO,reviewed=True)
            self.assertEqual(active_repairs(db),[later])
            self.assertEqual(dict(org_growth._at_work(db,ACTOR))["repair"],1)
        with patch.object(org_lab,"run",side_effect=AssertionError("Reopened old code")):
            self.cold()
            with store.database(self.path) as db:
                self.assertEqual(standing(db),(2,0))

    def test_held_chart_cannot_pass_by_changing_format_or_breaking_old_shape(self):
        code="return {'labels':['count'],'values':[1] if data['count'] else []}"
        with store.database(self.path,write=True) as db:
            failed=save(db,kind="chart",code=code,ok=False)
            program=save(db,failed,"return 1",ZERO)
            invalid=save(db,program,code.replace("[1]","[2]"),ONE,kind="chart")
            self.assertFalse(active_repairs(db))
            fixed=save(db,invalid,"return {'labels':['count'],'values':[data['count']]}",ONE,kind="chart")
            self.assertFalse(active_repairs(db))
            check = org_repairs.cards(db,ACTOR)[0]
        # Shape alone cannot establish the intended heights of the bars.
        def chart(value):
            return dict(labels=["count"],values=[value])
        owner = dict(action="calculation_check",request_id="chart",version=1,revision=check["revision"],
                     work=fixed,failed_work=failed,expected=store.compact(chart(0)),
                     controls=store.compact([dict(input=dict(count=i,total=90),expected=chart(i)) for i in (2,3)]))
        self.assertTrue(organization.act(SimpleNamespace(db_path=self.path),owner,now=NOW+1)["passed"])
        with store.database(self.path) as db:
            self.assertEqual(active_repairs(db),[fixed])

    def test_malformed_initial_input_cannot_prove_a_repair(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,fixture="{bad",ok=False)
            corrected=save(db,failed,FIXED,ONE)
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"input_correction":1})
            self.assertFalse(active_repairs(db))
            first_run=save(db,corrected,ok=False)
            verified=save(db,first_run,FIXED,reviewed=True)
            self.assertEqual(org_repairs.proof(db,verified,ACTOR)["failed_work"],first_run)

    def test_unsupported_repair_label_or_unrelated_success_is_never_proof(self):
        with store.database(self.path,write=True) as db:
            before=standing(db)
            success=save(db,fixture=ONE)
            for ref,work in (("unsupported",None),(success,success)):
                org_growth._record(db,NOW,ACTOR,"repair",ref,"Repaired a calculation","Claim",work)
            self.assertEqual(standing(db),before)
            self.assertFalse(active_repairs(db))

    def test_independent_experiment_and_handoff_still_count(self):
        with store.database(self.path,write=True) as db:
            save(db,fixture=ONE)
            org_growth._record(db,NOW,ACTOR,"handoff","old","Prior handoff","A colleague used it.")
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"handoff":1,"experiment":1})
            self.assertEqual(standing(db),(2,0))
            self.assertFalse(active_repairs(db))

    def test_missing_replay_holds_inflight_practice_and_restores_only_one(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            fixed=save(db,failed,FIXED,ONE,reviewed=True)
            prior=milestone(db,fixed)
            inputs=org_lineage.Inputs()
            inputs._practice(db,dict(you=dict(id=ACTOR),practice=[dict(id=prior)]))
            self.assertTrue(inputs.current(db,NOW))
            db.execute("DELETE FROM org_calculation_replays")
            self.assertFalse(inputs.current(db,NOW))
            self.assertEqual(standing(db),(1,0))
            fresh=save(db,fixed,FIXED,reviewed=True)
            self.assertEqual(active_repairs(db),[fresh])
            self.assertFalse(org_repairs.proof(db,fixed,ACTOR))
            db.execute("INSERT INTO org_calculation_replays VALUES(%s,%s,1)",(fixed,failed))
            self.assertTrue(org_repairs.proof(db,fixed,ACTOR))
            self.assertEqual(active_repairs(db),[fresh])
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"repair":1})

    def test_archived_repair_holds_without_proof_and_new_check_restores_once(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            unsupported=save(db,failed,DIVIDE+" + 1",ONE,capture=False)
            old=org_growth._record(db,NOW,ACTOR,"repair",failed,"Repaired a calculation","Historical",unsupported)
        with patch.object(org_lab,"run",side_effect=AssertionError("Reopened old code")):
            for _ in range(2):
                self.cold()
                with store.database(self.path) as db:
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                    self.assertEqual(standing(db),(1,0))
                    self.assertFalse(active_repairs(db))
        with store.database(self.path,write=True) as db:
            verified=save(db,unsupported,FIXED,reviewed=True)
            self.assertEqual(active_repairs(db),[verified])
            self.assertEqual(standing(db),(2,0))
            self.assertEqual(db.execute("SELECT work_id FROM org_milestones WHERE id=%s",(old,)).fetchone()[0],unsupported)
            newer=save(db,verified,FIXED,ONE,reviewed=True)
            self.assertEqual(active_repairs(db),[newer])
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"repair":1})

    def test_historical_run_on_same_input_keeps_its_credit_on_read_only_workspace(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            verified=save(db,failed,FIXED,capture=False)
            proof=org_growth._record(db,NOW,ACTOR,"repair",failed,"Repaired a calculation","Legacy",verified)
            # The historical receipt was already stored, never synthesized on opening.
            historical_check(db,verified,failed)
            self.assertEqual(active_repairs(db),[verified])
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(standing(db),(2,0))
            self.assertFalse(db.execute("SELECT 1 FROM org_calculation_replays").fetchone())

    def test_repair_cards_resolve_the_current_workspace_tables_on_each_read(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            work=save(db,failed,FIXED,capture=False)
            historical_check(db,work,failed)
            def cards():
                return org_repairs.cards(db,ACTOR)
            original=cards()
            self.assertEqual([(c["work"],c["status"]) for c in original],[(work,"checked")])
            with db.transaction(force_rollback=True):
                db.execute("ALTER TABLE org_calculation_replays RENAME TO parked_replays")
                self.assertEqual(cards(),original)
                db.execute("ALTER TABLE org_calculation_checks RENAME TO parked_checks")
                db.execute("CREATE TEMP TABLE org_calculation_checks (id bigint) ON COMMIT DROP")
                card,=cards()
                self.assertEqual((card["work"],card["status"],card["can_check"]),(work,"unconfirmed",False))
                self.assertFalse(org_repairs.proof(db,work,ACTOR))
                db.execute("ALTER TABLE org_simulated_work RENAME TO parked_simulated")
                self.assertEqual(cards(),[])
            self.assertEqual(cards(),original)

    def test_stale_preflight_cannot_certify_a_different_revision(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
        spec=org_work.prepare(example(failed,FIXED,ONE),{})
        org_repairs.prepare(self.path,ACTOR,spec)
        with store.database(self.path,write=True) as db:
            work=save(db,failed,DIVIDE+" + 1",ONE,capture=False)
            org_growth.capture(db,store.member(db,ACTOR),NOW,{},work,None,"",None,replay=spec["_replay"])
            self.assertFalse(active_repairs(db))

    def test_preflight_replays_saved_data_outside_the_workspace_writer(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
        calls=[]
        run=org_lab.run
        observer=reopen_workspace(self,self.path)
        def runner(source,data):
            self.assertEqual(source,FIXED)
            with observer.pool.connection() as pg:
                # Actual independent writer admission must be immediately available.
                self.assertTrue(pg.execute("""SELECT pg_try_advisory_xact_lock(
                    hashtext(current_schema()),hashtext('studio_workspace'))""").fetchone()[0])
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
        self.cold()
        with store.database(self.path) as db:
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (work,failed,1))
            self.assertEqual(standing(db),(1,0))
            self.assertEqual(org_repairs.cards(db,ACTOR)[0]["method"],"none")
