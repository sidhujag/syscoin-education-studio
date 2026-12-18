"""Delayed and repeated receipts through the worker, owner desk and cold reads."""
from types import SimpleNamespace
from unittest import TestCase

from studio import cloud_learning, cloud_sessions, org_experiments, org_learning, org_lineage
from studio import org_outcome_costs, org_store as store, org_study_evidence
from tests import test_org_learning as studies, test_org_quality as tasks, test_org_runtime as scripted

NOW=studies.NOW


class Reconciliation(TestCase):
    def fixture(self, kind):
        case=kind()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def earlier(self, phase):
        actor="coordinator"
        worker=self.fixture(scripted.OrganizationRuntime)
        with store.database(worker.path,write=True) as db:
            org_experiments.install(db)
        worker.ask("engineering","Please check the release note.")
        self.assertTrue(worker.tick(after=5))
        worker.restart()
        question=worker.ask(actor,"What was the cost of the earlier ordinary model request?")
        def settle():
            action=dict(action="cost_receipt",request_id="confirmed-once",usage_ref="turn:1",cost_micros=250_000)
            with store.database(worker.path,write=True) as db:
                receipt=cloud_learning.decide(db,worker.now,action)
                self.assertEqual(receipt,cloud_learning.decide(db,worker.now,action))
        stale="That request still has no price."
        self.assertTrue(worker.tick(after=5,report=stale,**{phase:settle}))
        worker.restart()
        self.assertEqual(tuple(worker.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",int(phase=="during")))
        self.assertFalse(worker.rows("SELECT id FROM org_events WHERE body=?",stale))
        self.assertEqual(worker.one("SELECT unread FROM org_events WHERE id=?",question)[0],1)
        self.assertTrue(worker.tick(after=10,report="It was 25 cents."))
        self.assertEqual(worker.one("SELECT unread FROM org_events WHERE id=?",question)[0],0)
        shown=worker.sent[-1]["outcome_costs"]
        self.assertEqual(shown["categories"]["ordinary"]["reported_micros"],250_000)
        self.assertNotIn("turn:1",str(shown))

    def test_new_price_before_send(self):
        self.earlier("before")

    def test_new_price_mid_answer(self):
        self.earlier("during")

    def test_reported_prices_are_private_and_only_guard_relevant_questions(self):
        case=self.fixture(scripted.OrganizationRuntime)
        case.ask("engineering")
        self.assertTrue(case.tick(after=5))
        with store.database(case.path,write=True) as db:
            org_experiments.install(db)
            def capture(body):
                actor=store.member(db,"coordinator")
                context=dict(you=dict(actor),messages=[dict(sender="owner",body=body)] if body else [])
                inputs=org_lineage.Inputs()
                org_experiments.offer(db,actor,case.now,context,dict(properties={}),inputs=inputs)
                self.assertIn("outcome_costs",context)
                return inputs
            routine=capture("")
            pilot=capture("What are the costs of our pilot?")
            voice=capture("What are the voice prices?")
            general=capture("What is our total spending?")
            model=capture("¿Cuál fue el precio del modelo?")
            cloud_learning.decide(db,case.now,dict(action="cost_receipt",request_id="zero",
                                  usage_ref="turn:1",cost_micros=0))
            for inputs in (routine,pilot,voice):
                self.assertTrue(inputs.current(db,case.now))
            for inputs in (general,model):
                self.assertFalse(inputs.current(db,case.now))

    def test_partially_allocated_legacy_study_and_remainder_share_one_objective(self):
        for share in (450_000,625_000):
            with self.subTest(share=share):
                case=self.fixture(studies.Learning)
                running=case.call(case.propose(),"start")
                # Running study predates the objective and invoice tables.
                for name in ("org_cost_usage","org_cost_receipts","org_cost_outcomes","org_study_expenses"):
                    case.db.execute("DROP TABLE "+name)
                case.db.commit()
                payload=dict(studies.SAMPLE,action="observe",id=running["id"],revision=running["revision"],
                    request_id="once",expense_ref="Monthly invoice",cost_micros=1_250_000,allocation_micros=share)
                for step in (1,2):
                    store.init(case.path,NOW+step)
                    with store.database(case.path,write=True) as db:
                        cloud_learning.decide(db,NOW+step,payload)
                with store.database(case.path) as db:
                    owner=cloud_learning.view(db,NOW+3)
                    self.assertEqual(owner["objectives"],org_outcome_costs.oversight(db,NOW+3)["objectives"])
                    objective,=owner["objectives"]
                    self.assertEqual((objective["objective"],objective["charges"],objective["reported_micros"],
                                      objective["unknown"]),("unattributed",1,1_250_000,0))
                    self.assertEqual(owner["costs"]["studies"]["unallocated_micros"],1_250_000-share)
                    self.assertEqual(owner["studies"][0]["spend_micros"],share)

    def session(self, case, db):
        task=case.launch(db)
        db.execute("UPDATE org_sessions SET started=?,spent=7,peak_cents=7 WHERE id=?",(NOW,task))
        case.finish(db,task)
        case.review(db,tasks.vote(task))
        return dict(db.execute("SELECT id,nonce,session,token FROM org_sessions WHERE id=?",(task,)).fetchone())

    def receive(self, db, case, job, at, amount):
        db.commit()
        for _ in range(2):
            cloud_sessions._record(SimpleNamespace(db_path=case.path),job,
                SimpleNamespace(session=job["session"],spent=amount),lambda:at+1)

    def test_late_peak_on_a_descriptive_pilot_invalidates_its_pinned_comparison(self):
        case=self.fixture(tasks.Quality)
        with store.database(case.path,write=True) as db:
            job=self.session(case,db)
            first=org_learning.act(db,NOW,"rpc",dict(studies.DESIGN,budget_micros=80_000,action="propose"))
            running=org_learning.act(db,NOW,"rpc",dict(action="start",id=first["id"],revision=first["revision"]))
            org_learning.act(db,NOW,"owner",dict(studies.SAMPLE,action="observe",id=first["id"],
                revision=running["revision"],cost_micros=70_000,expense_ref=f"usage:session:{job['id']}"))
            at=first["end"]
            org_learning.tick(db,at)
            control,=org_study_evidence.controls(db,at,"rpc")
            self.assertEqual(control["cost_micros"],70_000)
            second=org_learning.act(db,at,"rpc",dict(studies.DESIGN,action="propose",
                baseline_ref=control["baseline_ref"],baseline=control["baseline"]))
            self.assertEqual(second["baseline_cost_micros"],70_000)
            self.receive(db,case,job,at,12)
        with store.database(case.path) as db:
            self.assertFalse(org_study_evidence.controls(db,at+2,"rpc"))
            self.assertEqual(org_learning.get(db,at+2,second["id"])["status"],"withdrawn")

    def linked(self, phase, *, amount=12, allocation=None, budget=80_000):
        case=self.fixture(tasks.Quality)
        def act(actor,action,**data):
            return org_learning.act(db,at,actor,dict(id=study["id"],revision=study["revision"],action=action,**data))

        at=NOW
        with store.database(case.path,write=True) as db:
            job=self.session(case,db)
            design=studies.with_control(db,at,dict(studies.DESIGN,budget_micros=budget))
            study=org_learning.act(db,at,"rpc",dict(design,action="propose"))
            study=act("rpc","start")
            sample=dict(studies.SAMPLE,cost_micros=70_000,expense_ref=f"usage:session:{job['id']}")
            if allocation is not None:
                sample["allocation_micros"]=allocation
            study=act("owner","observe",**sample)
            if allocation is None:
                study=act("owner","observe",**dict(sample,source_ref="week two"))
            self.assertEqual(study["spend_micros"],allocation if allocation is not None else 70_000)
            if phase=="observed":
                self.receive(db,case,job,at,amount)
            at=study["end"]
            org_learning.tick(db,at)
            study=org_learning.get(db,at,study["id"])
            if phase!="observed" or amount<=7:
                study=act("developers","review",decision="verify",receipt=study["receipt"],
                          reason="I checked both sets of counts.",evidence_ref="independent")
                if phase=="reviewed":
                    self.receive(db,case,job,at,amount)
                    at+=2
                    with self.assertRaises(store.Conflict):
                        act("coordinator","decide",**studies.LEARN)
                else:
                    study=act("coordinator","decide",**studies.LEARN)
                    self.assertEqual(study["status"],"kept")
                    if phase=="adopted":
                        self.receive(db,case,job,at,amount)
        at+=5
        store.init(case.path,at)
        with store.database(case.path) as db:
            owner=cloud_learning.view(db,at)
            aster=org_outcome_costs.oversight(db,at)
            self.assertEqual(owner["objectives"],aster["objectives"])
            objective,=owner["objectives"]
            status=owner["studies"][0]
            category=owner["costs"]["studies"]
            peak=max(7,amount)*10_000
            for row in (objective,category,aster["categories"]["studies"]):
                self.assertEqual((row["reported_micros"],row["charges"]),(1_000_000+peak,2))
                self.assertEqual(row.get("unknown",0),int(amount>7))
            self.assertEqual(category["linked_charges"],1)
            self.assertEqual(category.get("unallocated_micros",0),peak-allocation if allocation is not None else 0)
            self.assertEqual(org_learning.summary(db,at)["known_spend_micros"],1_000_000+peak)
            self.assertEqual(db.execute("SELECT sum(cost_micros) FROM org_study_samples WHERE study=?",
                (study["id"],)).fetchone()[0],allocation if allocation is not None else 70_000)
            if amount<=7:
                self.assertEqual((status["status"],status["spend_micros"],status["verified"]),("kept",70_000,True))
                return
            self.assertIsNone(status["spend_micros"])
            self.assertIsNone(status["cost_per_success_micros"])
            self.assertIsNone(objective["per_outcome_micros"])
            self.assertIsNone(category["per_adoption_micros"])
            if budget is None:
                self.assertEqual((status["status"],status["verified"],category["adopted"]),("kept",True,1))
                self.assertEqual(org_learning.get(db,at,study["id"])["receipt"],study["receipt"])
                return
            self.assertFalse(status["verified"])
            self.assertEqual((category["outcomes"],category["adopted"]),(0,0))
            self.assertNotIn(study["id"],[item["id"] for item in org_learning.lessons(db,at)])
            self.assertNotIn(f"study:{study['id']}",[r["baseline_ref"] for r in
                             org_study_evidence.controls(db,at,"coordinator")])
            if phase=="adopted":
                self.assertEqual(db.execute("SELECT decision FROM org_studies WHERE id=?",
                    (study["id"],)).fetchone()[0],"adopt")
                self.assertEqual(status["status"],"withdrawn")
        with store.database(case.path,write=True) as db:
            org_learning.tick(db,at)
            self.assertEqual(org_learning.get(db,at,study["id"])["status"],status["status"])

    def test_late_peak_over_budget_after_observation(self):
        self.linked("observed")

    def test_late_peak_invalidates_votes(self):
        self.linked("reviewed")

    def test_late_peak_retires_adoption_without_changing_history(self):
        self.linked("adopted")

    def test_unsettled_charge_even_below_budget(self):
        self.linked("observed",budget=200_000)

    def test_allocation_stays_fixed_when_underlying_total_changes(self):
        self.linked("adopted",allocation=30_000)

    def test_unbudgeted_evidence_stays_verified_without_a_final_average(self):
        self.linked("adopted",budget=None)

    def test_equal_replayed_report_does_not_revoke_adoption(self):
        self.linked("observed",amount=7)
