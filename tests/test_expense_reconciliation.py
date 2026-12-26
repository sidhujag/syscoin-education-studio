"""Delayed and repeated receipts through the worker, owner desk and cold reads."""
from tests import historical_session_fixture as historical_sessions
from types import SimpleNamespace
from unittest import TestCase

from studio import cloud_learning, org_learning, org_expenses
from studio import org_outcome_costs, org_store as store, org_study_evidence
from tests import test_org_learning as studies, historical_workspace_fixture as scripted
from tests.native_pg_fixture import reopen_workspace

NOW=studies.NOW


class Reconciliation(TestCase):
    def fixture(self, kind):
        case=kind()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_partially_allocated_native_study_and_remainder_survive_restart(self):
        for share in (450_000,625_000):
            with self.subTest(share=share):
                case=self.fixture(studies.Learning)
                running=case.call(case.propose(),"start")
                from studio import org_expenses
                original=org_expenses.current(case.db)
                case.finish_write()
                payload=dict(studies.SAMPLE,action="observe",id=running["id"],revision=running["revision"],
                    request_id="once",expense_ref="Monthly invoice",cost_micros=1_250_000,allocation_micros=share)
                for step in (1,2):
                    case.path=reopen_workspace(self,case.path)
                    with store.database(case.path,write=True) as db:
                        cloud_learning.decide(db,NOW+step,payload)
                with store.database(case.path) as db:
                    owner=cloud_learning.view(db,NOW+3)
                    self.assertEqual(owner["objectives"],org_outcome_costs.oversight(db,NOW+3)["objectives"])
                    self.assertEqual(len(owner["objectives"]),2)
                    rows={row["objective"]:row for row in owner["objectives"]}
                    self.assertEqual(set(rows),{original,org_expenses.LEGACY})
                    for key,amount in ((original,share),(org_expenses.LEGACY,1_250_000-share)):
                        row=rows[key]
                        self.assertEqual((row["charges"],row["reported_micros"],row["unknown"],row["current"]),
                                         (1,amount,0,key==original))
                    self.assertEqual(sum(row["reported_micros"] for row in rows.values()),1_250_000)
                    category=owner["costs"]["studies"]
                    self.assertEqual((category["charges"],category["reported_micros"],
                                      category["unallocated_micros"],category["unknown"]),
                                     (1,1_250_000,1_250_000-share,0))
                    self.assertEqual(owner["studies"][0]["spend_micros"],share)

    def session(self, db):
        # Immutable prior completed source plus its exact original accounting
        # pin. No historical admission, hosted provider, or quality writer.
        task,_=historical_sessions.seed_completed(db,NOW,"rpc","An exact retained observation.")
        db.execute("""UPDATE org_sessions SET started=%s,spent=7,peak_cents=7,cents=20,
                    session='linked-study-fixture' WHERE id=%s""",(NOW,task))
        org_expenses.bind(db,NOW,f"session:{task}","session","rpc")
        return dict(db.execute("SELECT id,nonce,session,token FROM org_sessions WHERE id=%s",(task,)).fetchone())

    def receive(self, db, job, at, amount):
        # This is the exact terminal-receipt branch of the old collector.
        # No remote polling/host remains. Repeated high-water receipts only.
        for _ in range(2):
            historical_sessions.record_peak(db,at+1,job,job["session"],amount)

    def test_retained_session_uses_original_exact_native_pin_once(self):
        from studio import org_cost_sources
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            original=org_expenses.current(db)
            job=self.session(db)
            ref=f"session:{job['id']}"
            self.receive(db,job,NOW+1,12)
            invalid=[]
            # Retained metadata is not an accounting receipt. No inferred
            # actor, kind, charge or unstarted reservation can supply one.
            for mode in ("unpinned","wrong actor","wrong kind","wrong charge","unstarted"):
                key,_=historical_sessions.seed_completed(db,NOW,"rpc","Separate retained observation.")
                other=f"session:{key}"
                db.execute("""UPDATE org_sessions SET started=%s,spent=99,peak_cents=99,cents=100
                            WHERE id=%s""",(0 if mode=="unstarted" else NOW,key))
                if mode!="unpinned":
                    org_expenses.bind(db,NOW,other,"ordinary" if mode=="wrong kind" else "session",
                                      "marketing" if mode=="wrong actor" else "rpc")
                if mode=="wrong charge":
                    db.execute("UPDATE org_cost_usage SET charge_ref=%s WHERE usage_ref=%s",(ref,other))
                invalid.append(other)
            db.execute("UPDATE org_control SET goal=%s WHERE id=1",("Different current objective",))
            self.assertNotEqual(org_expenses.current(db),original)
        cold=reopen_workspace(self,case.path)
        with store.database(cold) as db:
            projection=org_outcome_costs.oversight(db,NOW+3)
            objective,=projection["objectives"]
            self.assertEqual((objective["objective"],objective["current"],objective["charges"],
                objective["reported_micros"],objective["unknown"],objective["outcomes"]),
                (original,False,1,120_000,1,0))
            cost=projection["categories"]["unscored"]
            self.assertEqual((cost["attempts"],cost["reported_micros"],cost["unknown"],
                              cost["held_micros"],cost["outcomes"]),(1,120_000,1,80_000,0))
            self.assertEqual(org_cost_sources.cumulative(db,ref),(120_000,True))
            for other in invalid:
                self.assertEqual(org_cost_sources.cumulative(db,other),(None,True))
            self.assertEqual(list(org_cost_sources.usage_prices(db,{"session"})),[ref])
            self.assertEqual([key for key,_,_,_ in org_cost_sources.measured(
                db,NOW+3,org_expenses.identities(db)) if key.startswith("session:")],[ref])

    def test_late_peak_on_a_descriptive_pilot_invalidates_its_pinned_comparison(self):
        case=self.fixture(scripted.History)
        with store.database(case.path,write=True) as db:
            job=self.session(db)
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
            self.receive(db,job,at,12)
        with store.database(case.path) as db:
            self.assertFalse(org_study_evidence.controls(db,at+2,"rpc"))
            self.assertEqual(org_learning.get(db,at+2,second["id"])["status"],"withdrawn")

    def linked(self, phase, *, amount=12, allocation=None, budget=80_000):
        case=self.fixture(scripted.History)
        def act(actor,action,**data):
            return org_learning.act(db,at,actor,dict(id=study["id"],revision=study["revision"],action=action,**data))

        at=NOW
        with store.database(case.path,write=True) as db:
            job=self.session(db)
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
                self.receive(db,job,at,amount)
            at=study["end"]
            org_learning.tick(db,at)
            study=org_learning.get(db,at,study["id"])
            if phase!="observed" or amount<=7:
                study=act("developers","review",decision="verify",receipt=study["receipt"],
                          reason="I checked both sets of counts.",evidence_ref="independent")
                if phase=="reviewed":
                    self.receive(db,job,at,amount)
                    at+=2
                    with self.assertRaises(store.Conflict):
                        act("coordinator","decide",**studies.LEARN)
                else:
                    study=act("coordinator","decide",**studies.LEARN)
                    self.assertEqual(study["status"],"kept")
                    if phase=="adopted":
                        self.receive(db,job,at,amount)
        at+=5
        case.path=reopen_workspace(self,case.path)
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
            self.assertEqual(db.execute("SELECT sum(cost_micros) FROM org_study_samples WHERE study=%s",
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
                self.assertEqual(db.execute("SELECT decision FROM org_studies WHERE id=%s",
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
