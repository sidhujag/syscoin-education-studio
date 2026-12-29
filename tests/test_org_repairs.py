"""A repair must work on the saved failure before it can influence staffing or effort."""
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace

from unittest import TestCase

from tests import historical_session_fixture
from tests.historical_calculation_fixture import receipt, snapshot
from studio import org_growth, org_knowledge, org_lineage
from studio import org_repairs, org_review_links, org_store as store, org_work



NOW = 1_800_000_000
ACTOR = "rpc"
MANAGER = "engineering-team"
ZERO = '{"count":0,"total":90}'
ONE = '{"count":1,"total":90}'
DIVIDE = "return data['total'] / data['count']"
FIXED = DIVIDE + " if data['count'] else None"
FACT = "Red v12 returned a block hash."


def save(db, previous=0, code=DIVIDE, fixture=ZERO, *, kind="program", ok=True, output=None,
         context=None, title="Mean latency", body="Handle a zero count.", now=NOW, reviewed=False):
    """Store an archived revision. Only explicitly seeded receipts establish evidence."""
    spec=snapshot(code,fixture,output,title=title,body=body,revision_of=previous,ok=ok,kind=kind)
    ident=org_work.save(db,now,store.member(db,ACTOR),spec,[])
    if context:
        org_review_links.bind_work(db,context,ident,spec)
    if reviewed:
        # The archived ratio repair fixtures use the root as their first failure.
        root=db.execute("SELECT root FROM org_work WHERE id=%s",(ident,)).fetchone()[0]
        historical_check(db,ident,root,now=now,method="owner")
        if fixture!=ZERO:
            db.execute("INSERT INTO org_calculation_replays VALUES(%s,%s,1)",(ident,root))
        award(db,ident,root,title,now)
    return ident


def award(db,work,root,title="Mean latency",now=NOW):
    return org_growth._record(db,now,ACTOR,"repair",f"{root}/repair/{work}",
                              "Repaired a calculation",title,work)


def historical_check(db, work, failed, *, now=NOW, method="arithmetic", valid=True):
    cases=[dict(origin="failure",input=dict(total=90,count=0),actual=None,expected=None,passed=True),
           dict(origin="control",input=dict(total=8,count=2),actual=4,expected=4,passed=True),
           dict(origin="control",input=dict(total=15,count=3),actual=5,expected=5 if valid else 7,passed=valid)]
    receipt(db,work,failed,now,cases,method=method,status="checked" if valid else "mismatch")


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

    def test_reviewed_repair_with_source_pin_survives_nested_standing_query(self):
        from studio import org_standing, org_study_evidence
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            fixed=save(db,failed,FIXED,ONE,context=context,title=FACT,reviewed=True,output=90)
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
            fixed=save(db,first,FIXED,ONE,context=context,title=FACT,reviewed=True,output=90)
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
            self.assertEqual(org_repairs.cards(db,ACTOR),[])

    def test_withdrawn_input_correction_keeps_independent_third_revision(self):
        from studio import org_standing
        with store.database(self.path,write=True) as db:
            first=save(db,ok=False)
            source,context=self.reviewed_handoff(db)
            corrected=save(db,first,DIVIDE,ONE,context=context,title=FACT,output=90)
            self.assertFalse(active_repairs(db))
            fixed=save(db,corrected,FIXED,reviewed=True)
            self.assertEqual(active_repairs(db),[fixed])
            org_growth._record(db,NOW,ACTOR,"input_correction",first,"Corrected input",FACT,corrected)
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
            corrected=save(db,failed,fixture=ONE,output=90)
            org_growth._record(db,NOW,ACTOR,"input_correction",failed,"Corrected input","Historical",corrected)
            db.execute("INSERT INTO org_calculation_replays VALUES(%s,%s,0)",(corrected,failed))
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (corrected,failed,0))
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
            other=save(db,failed,"return data['missing']",ONE,ok=False,output=90)
            missed=save(db,other,DIVIDE+" + 1",ONE,output=91)
            org_growth._record(db,NOW,ACTOR,"unconfirmed",failed,"Unconfirmed","Historical",missed)
            db.execute("INSERT INTO org_calculation_replays VALUES(%s,%s,0)",(missed,failed))
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"unconfirmed":1})
            self.assertEqual(tuple(db.execute("SELECT * FROM org_calculation_replays").fetchone()),
                             (missed,failed,0))
            self.assertEqual(standing(db),(1,0))
            self.assertFalse(active_repairs(db))
            fixed=save(db,missed,FIXED,ONE,reviewed=True,output=90)
            self.assertEqual(org_repairs.proof(db,fixed,ACTOR),
                             dict(failed_work=failed,failed_version=1,repaired_version=4,separate_replay=1))
            self.assertEqual(standing(db),(2,0))
            self.assertEqual(active_repairs(db),[fixed])
            later=save(db,fixed,FIXED,ZERO,reviewed=True)
            self.assertEqual(active_repairs(db),[later])
            self.assertEqual(dict(org_growth._at_work(db,ACTOR))["repair"],1)
        self.cold()
        with store.database(self.path) as db:
            self.assertEqual(standing(db),(2,0))

    def test_held_chart_cannot_pass_by_changing_format_or_breaking_old_shape(self):
        code="return {'labels':['count'],'values':[1] if data['count'] else []}"
        with store.database(self.path,write=True) as db:
            failed=save(db,kind="chart",code=code,ok=False)
            program=save(db,failed,"return 1",ZERO,output=1)
            def chart(value):
                return dict(labels=["count"],values=[value])
            invalid=save(db,program,code.replace("[1]","[2]"),ONE,kind="chart",output=chart(2))
            self.assertFalse(active_repairs(db))
            fixed=save(db,invalid,"return {'labels':['count'],'values':[data['count']]}",ONE,
                       kind="chart",output=chart(1))
            self.assertFalse(active_repairs(db))
            self.assertEqual([row["work"] for row in org_repairs.cards(db,ACTOR)],[fixed,invalid])
            receipt(db,fixed,failed,NOW,[dict(origin="control" if i else "failure",input=dict(count=i),
                actual=chart(i),expected=chart(i),passed=True) for i in (0,2,3)])
            db.execute("INSERT INTO org_calculation_replays VALUES(%s,%s,1)",(fixed,failed))
            award(db,fixed,failed)
            self.assertEqual(active_repairs(db),[fixed])
            self.assertEqual(org_repairs.cards(db,ACTOR)[0]["cases"][2]["actual"],chart(3))

    def test_malformed_initial_input_cannot_prove_a_repair(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,fixture="",ok=False)
            corrected=save(db,failed,FIXED,ONE,output=90)
            org_growth._record(db,NOW,ACTOR,"input_correction",failed,"Input corrected","Historical",corrected)
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"input_correction":1})
            self.assertFalse(active_repairs(db))
            first_run=save(db,corrected,ok=False)
            verified=save(db,first_run,FIXED)
            historical_check(db,verified,first_run,method="owner")
            award(db,verified,failed)
            self.assertEqual(org_repairs.proof(db,verified,ACTOR)["failed_work"],first_run)

    def test_unsupported_repair_label_or_unrelated_success_is_never_proof(self):
        with store.database(self.path,write=True) as db:
            before=standing(db)
            success=save(db,fixture=ONE,output=90)
            for ref,work in (("unsupported",None),(success,success)):
                org_growth._record(db,NOW,ACTOR,"repair",ref,"Repaired a calculation","Claim",work)
            self.assertEqual(standing(db),before)
            self.assertFalse(active_repairs(db))

    def test_independent_experiment_and_handoff_still_count(self):
        with store.database(self.path,write=True) as db:
            experiment=save(db,fixture=ONE,output=90)
            org_growth._record(db,NOW,ACTOR,"experiment",experiment,"Earlier run","Historical",experiment)
            org_growth._record(db,NOW,ACTOR,"handoff","old","Prior handoff","A colleague used it.")
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"handoff":1,"experiment":1})
            self.assertEqual(standing(db),(2,0))
            self.assertFalse(active_repairs(db))

    def test_missing_replay_holds_inflight_practice_and_restores_only_one(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            fixed=save(db,failed,FIXED,ONE,reviewed=True,output=90)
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
            unsupported=save(db,failed,DIVIDE+" + 1",ONE,output=91)
            old=org_growth._record(db,NOW,ACTOR,"repair",failed,"Repaired a calculation","Historical",unsupported)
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
            newer=save(db,verified,FIXED,ONE,reviewed=True,output=90)
            self.assertEqual(active_repairs(db),[newer])
            self.assertEqual(dict(org_growth._at_work(db,ACTOR)),{"repair":1})

    def test_historical_run_on_same_input_keeps_its_credit_on_read_only_workspace(self):
        with store.database(self.path,write=True) as db:
            failed=save(db,ok=False)
            verified=save(db,failed,FIXED)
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
            work=save(db,failed,FIXED)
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
                self.assertEqual((card["work"],card["status"]),(work,"unconfirmed"))
                self.assertFalse(org_repairs.proof(db,work,ACTOR))
                db.execute("ALTER TABLE org_simulated_work RENAME TO parked_simulated")
                self.assertEqual(cards(),[])
            self.assertEqual(cards(),original)
