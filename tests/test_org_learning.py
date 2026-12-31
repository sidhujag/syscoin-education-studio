"""Reproducible studies with synthetic clocks, role IDs and aggregate observations."""
from contextlib import ExitStack
from unittest import TestCase

from studio import org_learning as studies, org_store as store
from tests import seeded_roster
from tests.native_pg_fixture import reopen_workspace, restart_community


NOW=1800000000
DESIGN=dict(title="Test a short network-selection guide",
    hypothesis="A labeled network switch increases successful testnet onboarding.",
    subject="Spanish zkSYS onboarding",metric="onboarding_completion",source="owner",
    method="Show guide v2 to the new cohort. Count one confirmed outcome per participant.",
    baseline=dict(numerator=4,denominator=10,cost_micros=1_000_000),baseline_ref="control week",
    minimum=10,threshold=10,stop_rule="Stop if the testnet endpoint is unavailable.",
    tools=["fixture"],cases=["First-time user","Browser restart"],artifact="tutorial-v2")
SAMPLE=dict(numerator=6,denominator=10,cost_micros=1_200_000,source_ref="week one")
LEARN=dict(decision="adopt",reason="The new cohort cleared the stated threshold.",
           lesson="Keep the network label in Spanish testnet examples.",share=True)


def with_control(db,now,design,actor="rpc"):
    """Supply a real prior aggregate through the ordinary owner action."""
    at=now-store.DAY
    pilot=dict(DESIGN,action="propose",metric=design["metric"],subject=design["subject"],
               end=now,minimum=1,baseline_ref="unpaired",baseline=dict(numerator=0,denominator=1))
    record=studies.act(db,at,actor,pilot)
    running=studies.act(db,at,actor,dict(action="start",id=record["id"],revision=record["revision"]))
    studies.act(db,at+1,"owner",dict(action="observe",id=running["id"],revision=running["revision"],
                source_ref="prior owner report",**design["baseline"]))
    studies.tick(db,now)
    return dict(design,baseline_ref=f"study:{record['id']}")


class Learning(TestCase):
    def setUp(self):
        self.now=NOW
        self.path=seeded_roster.init(self,NOW)
        self.scope=self.enterContext(ExitStack())
        self.db=self.scope.enter_context(store.database(self.path,write=True))

    def finish_write(self):
        # Commit the production native boundary, not a cursor-level commit.
        self.scope.close()

    def start_write(self):
        self.db=self.scope.enter_context(store.database(self.path,write=True))
        return self.db

    def propose(self,actor="rpc",**extra):
        return studies.act(self.db,self.now,actor,dict(DESIGN,action="propose",**extra))

    def call(self,study,action,actor="rpc",**extra):
        data=dict(action=action,id=study["id"],revision=study["revision"],**extra)
        return studies.act(self.db,self.now,actor,data)

    def read(self,study):
        return studies.get(self.db,self.now,study["id"])

    def observe(self,study,actor="owner",**extra):
        return self.call(study,"observe",actor,**dict(SAMPLE,**extra))

    def due(self,*,source="owner",sample=None,**extra):
        design=dict(DESIGN,source=source,**extra)
        if source=="owner":
            design=with_control(self.db,self.now,design)
        row=self.call(self.propose(**design),"start")
        self.observe(row,"rpc" if source=="simulation" else "owner",**(sample or {}))
        self.now=row["end"]
        return self.read(row)

    def verify(self,row,actor="developers",**extra):
        fields=dict(decision="verify",reason="I checked the control, event counts and eligibility window.",
                    receipt=row["receipt"],evidence_ref="replay-"+actor)
        return self.call(row,"review",actor,**dict(fields,**extra))

    def test_read_snapshot_reuses_direct_control_ancestors_without_hiding_withdrawal(self):
        from unittest.mock import patch
        ids=[]
        for i in range(12):
            options=dict(minimum=20,end=self.now+10)
            if ids:
                options.update(baseline_ref=f"study:{ids[-1]}",
                    baseline=dict(numerator=6,denominator=10,cost_micros=1_200_000))
            running=self.call(self.propose(**options),"start")
            self.now+=1
            self.observe(running,source_ref=f"retained owner sample {i}")
            self.now=running["end"]
            studies.tick(self.db,self.now)
            item=self.read(running)
            self.assertEqual(item["status"],"inconclusive")
            self.assertFalse(item["withdrawn"])
            ids.append(item["id"])
        self.finish_write()

        def read(withdrawn):
            with store.database(self.path) as db:
                self.assertTrue(db.repeatable_snapshot)
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                original=studies._report
                calls=[]
                def counted(*args,**kwargs):
                    if kwargs.get("ancestors",True) is False:
                        calls.append(args[2]["id"])
                    return original(*args,**kwargs)
                # Exact independent single-study reads do not share lineage
                # facts. They serve as the full projection oracle.
                expected={key:studies.get(db,self.now,key) for key in ids}
                with patch.object(studies,"_report",counted),patch.object(
                        studies.org_roster,"coordinator",wraps=studies.org_roster.coordinator) as roots:
                    rows=studies.view(db,self.now)
                self.assertLessEqual(roots.call_count,len(calls))
                self.assertEqual({r["id"]:r for r in rows},expected)
                self.assertEqual(len(calls),len(set(calls)))
                self.assertLessEqual(len(calls),len(ids)-1)
                if not withdrawn:
                    self.assertEqual(set(calls),set(ids[:-1]))
                self.assertTrue(all(r["withdrawn"]==withdrawn for r in rows))
                calls.clear()
                reports=[]
                with patch.object(studies,"_report",counted),patch.object(
                        studies.org_roster,"coordinator",wraps=studies.org_roster.coordinator) as roots:
                    summary=studies.summary(db,self.now,on_started=reports.append)
                self.assertLessEqual(roots.call_count,len(calls))
                self.assertEqual(len(calls),len(set(calls)))
                self.assertLessEqual(len(calls),len(ids)-1)
                self.assertEqual({r["id"]:r for r in reports},expected)
                self.assertEqual(summary,studies.summary(db,self.now,owner_page=expected.values()))
        read(False)
        self.start_write()
        # Each writer ancestor still resolves the live native reporting root.
        with patch.object(studies.org_roster,"coordinator",wraps=studies.org_roster.coordinator) as roots:
            self.assertFalse(studies.get(self.db,self.now,ids[-1])["withdrawn"])
        self.assertEqual(roots.call_count,len(ids)-1)
        # A missing reporting root must not turn internal lineage validation
        # into an implicit owner projection. Keep the fixture edit rolled back.
        with self.assertRaisesRegex(ValueError,"reporting root needs review"),self.db.transaction():
            self.db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE active=1 AND rank='coordinator'",(self.now,))
            studies.get(self.db,self.now,ids[-1])
        self.assertEqual(studies.org_roster.coordinator(self.db),"coordinator")
        first=studies.get(self.db,self.now,ids[0])
        self.call(first,"stop_study","owner",reason="The initial owner control is withdrawn.")
        self.finish_write()
        read(True)

    def test_selected_review_history_is_batched_without_changing_receipts(self):
        from studio import cloud_learning
        from tests.native_pg_metrics import trace_statements

        self.now+=10
        disputed=self.verify(self.due(subject="First retained comparison",end=self.now+20))
        disputed=self.call(disputed,"challenge","protocol",reason="Review the earlier control.")
        disputed=self.call(disputed,"resolve","coordinator",reason="Repeat the independent check.")
        disputed=self.verify(disputed,evidence_ref="second independent check")
        self.now+=10
        kept=self.call(self.verify(self.due(subject="Second retained comparison",end=self.now+20)),
                       "decide",**LEARN)
        self.assertTrue(kept["verified"])
        first_control=int(disputed["baseline_ref"].split(":")[1])
        self.now+=10
        for i in range(102):
            self.propose(subject=f"Current proposal {i}",end=self.now+store.DAY)
        self.finish_write()

        def queries(statements):
            return [q for q in statements if "FROM org_study_history h LEFT JOIN org_members" in q]

        def check(*,withdrawn=False):
            with store.database(self.path) as db:
                self.assertTrue(db.repeatable_snapshot)
                wanted=[r[0] for r in db.execute("""SELECT id FROM org_studies
                    ORDER BY status IN ('proposed','running','review') DESC,updated DESC,id DESC""")]
                # Single-reference reads remain the exact projection oracle,
                # including derived transitions and the retained review history.
                expected={key:studies.get(db,self.now,key) for key in wanted}
                with trace_statements() as statements:
                    first,cursor=studies.owner_page(db,self.now)
                self.assertEqual(len(first),100)
                self.assertTrue(cursor)
                self.assertEqual(first,[expected[k] for k in wanted[:100]])
                self.assertEqual(len(queries(statements)),1)
                self.assertIn("h.study=ANY",queries(statements)[0])
                with trace_statements() as statements:
                    older,end=studies.owner_page(db,self.now,before=cursor)
                self.assertFalse(end)
                self.assertEqual(older,[expected[k] for k in wanted[100:]])
                self.assertEqual(sum("h.study=ANY" in q for q in queries(statements)),1)
                self.assertLessEqual(len(queries(statements)),3)
                started=[]
                with trace_statements() as statements:
                    summary=studies.summary(db,self.now,on_started=started.append)
                self.assertEqual(sum("h.study=ANY" in q for q in queries(statements)),2)
                self.assertLessEqual(len(queries(statements)),4)
                self.assertEqual({r["id"]:r for r in started},
                                 {k:r for k,r in expected.items() if r["started"] is not None})
                self.assertEqual(summary,studies.summary(db,self.now,owner_page=expected.values()))
                with trace_statements() as statements:
                    desk=cloud_learning.view(db,self.now)
                self.assertLessEqual(len(queries(statements)),5)
                self.assertEqual(desk["studies"],[cloud_learning._study(r,db) for r in first])
                self.assertEqual(desk["older_studies"],cursor)
                for actor in ("rpc","marketing"):
                    allowed=[]
                    for key in wanted[:100]:
                        try:
                            allowed.append(studies.get(db,self.now,key,actor))
                        except store.Conflict:
                            pass
                    self.assertEqual(studies.view(db,self.now,actor),allowed)
                trial=expected[disputed["id"]]
                if withdrawn:
                    self.assertTrue(trial["withdrawn"])
                    self.assertTrue(all(not r["current"] and not r["reason"] and not r["evidence_ref"]
                                        for r in trial["reviewers"]))
                    reviewed=expected[kept["id"]]
                    self.assertFalse(reviewed["verified"])
                    self.assertFalse(reviewed["shared"])
                    self.assertFalse(any(r["current"] for r in reviewed["reviewers"]))
                    with self.assertRaises(PermissionError):
                        studies.view(db,self.now,"developers")
                else:
                    self.assertFalse(trial["withdrawn"])
                    self.assertEqual([r["decision"] for r in trial["reviewers"]],
                                     ["verify","challenge","resolve","verify"])
                    self.assertEqual([r["current"] for r in trial["reviewers"]],
                                     [False,False,True,True])
                    self.assertTrue(expected[kept["id"]]["verified"])

        check()
        self.start_write()
        with trace_statements() as statements:
            rows=studies.view(self.db,self.now)
        self.assertEqual(len(rows),100)
        self.assertEqual(len(queries(statements)),100)
        self.assertTrue(all("h.study=%s" in q for q in queries(statements)))
        first=studies.get(self.db,self.now,first_control)
        self.call(first,"stop_study","owner",reason="The original comparison was withdrawn.")
        self.db.execute("INSERT INTO org_reading(member_id) VALUES('developers')")
        self.finish_write()
        check(withdrawn=True)

    def test_read_snapshot_reuses_shared_control_pins_without_hiding_withdrawal(self):
        from copy import deepcopy
        import json
        from studio import cloud_learning, org_study_evidence as pins
        from tests.native_pg_metrics import trace_statements

        designs=[with_control(self.db,self.now,design) for design in (
            DESIGN,dict(DESIGN,subject="French zkSYS onboarding",
                   baseline=dict(numerator=2,denominator=10,cost_micros=1_000_000)))]
        control_ids=[pins.control_id(design) for design in designs]
        groups=[[ident] for ident in control_ids]
        for i in range(12):
            running=self.call(self.propose(**dict(designs[i%2],minimum=20,end=self.now+10)),"start")
            self.now+=1
            self.observe(running,source_ref=f"retained owner sibling {i}")
            self.now=running["end"]
            studies.tick(self.db,self.now)
            item=self.read(running)
            self.assertEqual(item["status"],"inconclusive")
            self.assertFalse(item["withdrawn"])
            groups[i%2].append(item["id"])
        self.finish_write()
        ids=[key for group in groups for key in group]

        def counts(statements):
            return (sum("SELECT sum(numerator),sum(denominator),sum(missing)" in q for q in statements),
                    sum("SELECT * FROM org_study_samples WHERE study=%s ORDER BY observed,ref" in q for q in statements))

        def read(withdrawn,expected_count):
            with store.database(self.path) as db:
                self.assertTrue(db.repeatable_snapshot)
                expected={key:studies.get(db,self.now,key) for key in ids}
                with trace_statements() as query:
                    rows=studies.view(db,self.now)
                self.assertEqual(counts(query),(expected_count,expected_count))
                self.assertEqual({r["id"]:r for r in rows},expected)
                self.assertEqual({r["id"] for r in rows if r["withdrawn"]},set(withdrawn))
                reports=[]
                with trace_statements() as query:
                    summary=studies.summary(db,self.now,on_started=reports.append)
                self.assertEqual(counts(query),(expected_count,expected_count))
                self.assertEqual({r["id"]:r for r in reports},expected)
                self.assertEqual(summary,studies.summary(db,self.now,owner_page=rows))
                with trace_statements() as query:
                    desk=cloud_learning.view(db,self.now)
                self.assertEqual(counts(query),(expected_count,expected_count))
                self.assertEqual(desk["studies"],[cloud_learning._study(r,db) for r in rows])
                for actor in ("rpc","developers"):
                    visible={}
                    for ident in ids:
                        try:
                            visible[ident]=studies.get(db,self.now,ident,actor)
                        except store.Conflict:
                            pass
                    self.assertEqual({r["id"]:r for r in studies.view(db,self.now,actor)},visible)
                if not withdrawn:
                    # A valid control's cached facts never authorize a different
                    # design, or a caller who cannot select the private control.
                    row=db.execute("SELECT * FROM org_studies WHERE id=%s",(groups[0][1],)).fetchone()
                    design=json.loads(row["design"])
                    memo={}
                    evidence=studies._evidence(db,self.now)
                    self.assertTrue(pins.current(db,self.now,row,design,evidence,controls=memo))
                    for field,value in (("subject","Different"),("direction","bogus"),("baseline_cost_micros",1)):
                        self.assertFalse(pins.current(db,self.now,row,{**design,field:value},evidence,controls=memo))
                    for field in ("numerator","denominator","missing","started_at","ended_at"):
                        invalid=deepcopy(design)
                        invalid["baseline"][field]=invalid["baseline"].get(field,0)+1
                        self.assertFalse(pins.current(db,self.now,row,invalid,evidence,controls=memo))
                    with self.assertRaises(store.Conflict):
                        pins.owner_pin(db,self.now,deepcopy(design),row["metric"],actor="developers",
                                       ancestors=False,controls=memo)
                    self.assertTrue(pins.current(db,self.now,row,design,evidence,controls=memo))
        read([],2)
        self.start_write()
        self.assertFalse(self.db.repeatable_snapshot)
        with trace_statements() as query:
            studies.view(self.db,self.now)
        self.assertEqual(counts(query),(12,12))
        first=studies.get(self.db,self.now,control_ids[0])
        self.call(first,"stop_study","owner",reason="The first owner control is withdrawn.")
        self.finish_write()
        read(groups[0],1)

    def test_empty_get_and_replay_never_write_or_award(self):
        self.assertEqual(studies.view(self.db,NOW),[])
        self.assertTrue(studies.installed(self.db))
        due=self.due()
        self.assertEqual((due["status"],due["change_pp"],due["meets_threshold"]),("review",20,True))
        self.assertFalse(due["verified"])
        self.assertEqual(self.db.execute("SELECT status FROM org_studies WHERE id=%s",(due["id"],)).fetchone()[0],"running")
        self.assertEqual(studies.tick(self.db,self.now),1)
        self.assertEqual(studies.tick(self.db,self.now+1),0)
        self.assertEqual(due["revision"],self.read(due)["revision"])
        self.assertEqual(studies.summary(self.db,self.now)["verified"],0)
        with self.assertRaises(store.Conflict):
            self.call(due,"decide",**LEARN)
        verified=self.verify(due)
        self.assertEqual(verified["cost_per_success_micros"],200_000)
        self.assertEqual(verified["baseline_cost_per_success_micros"],250_000)
        kept=self.call(verified,"decide",**LEARN)
        self.assertEqual((kept["status"],kept["shared"]),("kept",True))
        self.assertEqual(studies.lessons(self.db,self.now)[0]["lesson"],LEARN["lesson"])
        for table in ("org_notes","org_milestones","org_events","org_turns"):
            self.assertEqual(self.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)

    def test_all_42_members_can_initiate_and_only_authorized_role_can_start(self):
        for actor, in self.db.execute("SELECT id FROM org_members WHERE active=1 ORDER BY id").fetchall():
            proposal=self.propose(actor,subject="Study "+actor)
            self.assertEqual(proposal["proposer_id"],actor)
        self.assertEqual(len(studies.view(self.db,NOW)),42)
        row=self.propose("rpc",lead_id="developers")
        with self.assertRaises(PermissionError):
            self.call(row,"start")
        self.assertEqual(self.call(row,"start","developers")["status"],"running")
        with self.assertRaises(PermissionError):
            self.propose("owner")

    def test_simultaneous_distinct_metrics_conflict_requires_aster(self):
        first=self.propose()
        second=self.propose("operations",subject=" Spanish    ZKSYS ONBOARDING ")
        self.assertEqual(second["conflicts"],[first["id"]])
        with self.assertRaises(store.Conflict):
            self.call(first,"start")
        chosen=self.call(first,"start","coordinator")
        with self.assertRaises(store.Conflict):
            self.call(second,"start","coordinator")
        self.call(self.propose(metric="return_7d"),"start")
        self.call(self.propose(subject="French onboarding"),"start")
        self.call(self.propose(source="simulation"),"start")
        rows=studies.view(self.db,NOW)
        self.assertEqual(sum(r["status"]=="running" for r in rows),4)
        self.assertEqual(studies.summary(self.db,NOW)["counts"],{"running":3,"proposed":1})
        with self.assertRaises(PermissionError):
            self.call(chosen,"stop_study","marketing",reason="No active answer.")
        self.call(chosen,"stop_study","owner",reason="The endpoint is unavailable.")
        self.assertEqual(self.call(second,"start","operations")["status"],"running")

    def test_independent_reviews_rejection_and_challenge_preserve_history(self):
        proposed=self.propose(**with_control(self.db,self.now,dict(DESIGN,collaborators=["operations"],
                                                                   consequential=True,artifact="activity")))
        reviewers=["community","developers"]
        with self.assertRaises(store.Conflict):
            self.call(proposed,"start",reviewers=reviewers)
        for refused in (["community"],["rpc","community"],["operations","community"],["community"]*2):
            with self.assertRaises(ValueError):
                self.call(proposed,"start","coordinator",reviewers=refused)
        row=self.call(proposed,"start","coordinator",reviewers=reviewers)
        self.observe(row)
        self.now=row["end"]
        row=self.read(row)
        for actor in ("rpc","operations","marketing","owner"):
            with self.assertRaises(PermissionError):
                self.verify(row,actor)
        with self.assertRaises(store.Conflict):
            self.verify(row,receipt="unrelated")
        for ref in (SAMPLE["source_ref"],row["receipt"],row["artifact"]):
            with self.assertRaises(store.Conflict):
                self.verify(row,evidence_ref=ref)
        one=self.verify(row)
        with self.assertRaises(store.Conflict):
            self.verify(one)
        with self.assertRaises(store.Conflict):
            self.verify(one,"community",evidence_ref="REPLAY-Developers")
        with self.assertRaises(store.Conflict):
            self.call(one,"decide",**LEARN)
        veto=self.verify(one,"community",decision="reject",reason="I found a missing device type.")
        self.assertTrue(veto["contested"])
        with self.assertRaises(store.Conflict):
            self.call(veto,"decide",**LEARN)
        with self.assertRaises(PermissionError):
            self.call(veto,"resolve","marketing",reason="Recheck both device types.")
        fresh=self.call(veto,"resolve","coordinator",reason="Separate devices and repeat both checks.")
        with self.assertRaises(store.Conflict):
            self.verify(fresh)
        fresh=self.verify(fresh,evidence_ref="fresh-device-check-one")
        two=self.verify(fresh,"community",evidence_ref="fresh-device-check-two")
        self.assertEqual(len(two["reviewers"]),5)
        self.assertTrue(two["verified"])
        kept=self.call(two,"decide",**LEARN)
        disputed=self.call(kept,"challenge","protocol",reason="The control used a different endpoint.")
        self.assertEqual((disputed["status"],disputed["shared"]),("review",False))
        self.assertEqual(studies.lessons(self.db,self.now),[])
        history=studies.history(self.db,self.now,row["id"])
        self.assertEqual([e["revision"] for e in history],list(range(1,disputed["revision"]+1)))
        self.assertIn("reject",[e["decision"] for e in history])
        self.assertIn(LEARN["lesson"],[e["lesson"] for e in history])

    def test_reviewers_retiring_before_adoption_require_a_fresh_check(self):
        checked=self.verify(self.due(),"auxpow")
        self.db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='auxpow'",(self.now,))
        self.assertFalse(self.read(checked)["verified"])
        with self.assertRaises(store.Conflict):
            self.call(checked,"decide",**LEARN)
        self.assertTrue(self.verify(checked,"operations")["verified"])

    def test_owner_source_dedup_missing_cost_and_controls(self):
        row=self.call(self.propose(),"start")
        with self.assertRaises(PermissionError):
            self.observe(row,"rpc")
        for invalid in (dict(numerator=11),dict(denominator=-1),dict(cost_micros=True),
                        dict(source_ref="control week"),dict(source_ref="person@example.invalid")):
            with self.assertRaises(ValueError):
                self.observe(row,**invalid)
        measured=self.observe(row,cost_micros=0)
        self.assertEqual(measured["cost_per_success_micros"],0)
        with self.assertRaises(store.Conflict):
            self.observe(row,source_ref="another week")
        with self.assertRaises(store.Conflict):
            self.observe(measured,source_ref=" Week    ONE ")
        measured=self.observe(measured,source_ref="second",cost_micros=None)
        self.assertEqual(measured["observed"],dict(numerator=12,denominator=20,missing=0))
        self.assertIsNone(measured["spend_micros"])
        self.assertIsNone(measured["cost_per_success_micros"])
        self.assertEqual(measured["unknown_costs"],1)
        self.assertIsNone(studies.summary(self.db,self.now)["spend_micros"])
        self.now=measured["end"]
        with self.assertRaises(store.Conflict):
            self.observe(self.read(measured),source_ref="late measure")

    def test_negative_result_disproves_hypothesis_and_can_inform_next_method(self):
        before=self.verify(self.due(sample={"numerator":2}))
        self.assertEqual(before["change_pp"],-20)
        self.assertFalse(before["meets_threshold"])
        with self.assertRaises(store.Conflict):
            self.call(before,"decide",**LEARN)
        negative=self.call(before,"decide",decision="reject",reason="Completion fell by twenty points.",
                           lesson="Do not hide the network step in this guide.")
        self.assertEqual(negative["status"],"stopped")
        shared=self.call(negative,"share")
        self.assertEqual(studies.lessons(self.db,self.now)[0]["decision"],"reject")
        trial=self.propose(prior_id=shared["id"],method="Keep the network step visible.",artifact="guide-v3")
        self.assertEqual(trial["method_version"],2)
        self.assertNotEqual(trial["method_digest"],shared["method_digest"])
        trial=self.call(trial,"start")
        with self.assertRaises(store.Conflict):
            self.observe(trial)
        self.assertEqual(self.read(shared)["status"],"stopped")
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_milestones").fetchone()[0],0)

    def test_simulations_are_rehearsals_only(self):
        row=self.call(self.propose(source="simulation"),"start")
        with self.assertRaises(PermissionError):
            self.observe(row,"owner")
        self.observe(row,"rpc")
        self.now=row["end"]
        evidence=self.verify(self.read(row))
        self.assertFalse(evidence["verified"])
        with self.assertRaises(store.Conflict):
            self.call(evidence,"decide",**LEARN)
        local=self.call(evidence,"decide",decision="revise",reason="Try real opt-in data next.",lesson="A rehearsal")
        with self.assertRaises(store.Conflict):
            self.call(local,"share")
        self.assertEqual(studies.summary(self.db,self.now)["counts"],{})
        self.assertEqual(studies.lessons(self.db,self.now),[])
        self.assertEqual(self.db.execute("SELECT count(*) FROM org_milestones").fetchone()[0],0)

    def test_both_periods_need_known_denominators_and_a_complete_window(self):
        for n,(base,seen,missing) in enumerate(((4,10,0),(10,7,0),(10,10,1))):
            row=self.propose(subject="trial "+str(n),baseline={"numerator":2,"denominator":base})
            active=self.call(row,"start")
            self.observe(active,denominator=seen,missing=missing)
        self.now+=14*store.DAY-1
        self.assertTrue(all(r["status"]=="running" for r in studies.view(self.db,self.now)))
        self.now+=1
        for r in studies.view(self.db,self.now):
            self.assertEqual(r["status"],"inconclusive")
            self.assertIsNone(r["meets_threshold"])
            with self.assertRaises(store.Conflict):
                self.verify(r)

    def test_boundaries_direction_and_hard_stops(self):
        for i,extra in enumerate((dict(budget_micros=100_000),dict(stop_loss=15))):
            running=self.call(self.propose(subject="stress"+str(i),**extra),"start")
            end=self.observe(running,numerator=2)
            self.assertEqual(end["status"],"stopped")
            self.assertEqual(end["decision"],"stop")
            self.assertEqual(end["spend_micros"],1_200_000)
            if "budget_micros" in extra:
                self.assertEqual(end["reason"],"Recorded cost exceeded the experiment budget.")
            with self.assertRaises(store.Conflict):
                self.observe(end,source_ref="another")
        row=self.due(metric="repeat_questions",sample=dict(numerator=3))
        self.assertTrue(row["meets_threshold"])
        self.assertEqual(row["cost_per_success_micros"],171429)
        self.assertEqual(row["change_pp"],-10)

    def test_validation_and_failed_actions_are_atomic(self):
        for fields in (dict(threshold=False),dict(threshold=0.001),dict(threshold=float("nan")),
                       dict(budget_micros=-1),dict(minimum=True),dict(start=NOW-1),dict(end=NOW),
                       dict(lead_id="owner"),dict(artifact="x"*241),dict(source="community"),
                       dict(simulated=False),dict(direction="sideways"),dict(status="kept")):
            with self.subTest(fields=fields),self.assertRaises((ValueError,PermissionError)):
                self.propose(**fields)
        self.assertTrue(studies.installed(self.db))

    def test_stopping_an_open_review_prevents_stale_verification(self):
        verified=self.verify(self.due())
        stopped=self.call(verified,"stop_study","owner",reason="Pause before adopting the revised method.")
        self.assertEqual(stopped["status"],"stopped")
        self.assertFalse(stopped["verified"])
        self.assertFalse(stopped["review_complete"])
        self.assertEqual(stopped["receipt"],"")
        self.assertEqual(studies.summary(self.db,self.now)["verified"],0)
        with self.assertRaises(store.Conflict):
            self.call(stopped,"decide",**LEARN)

    def test_no_lesson_distribution_by_default_and_no_bounded_budget_claim_on_missing_cost(self):
        verified=self.verify(self.due(sample={"cost_micros":None},budget_micros=100))
        with self.assertRaises(store.Conflict):
            self.call(verified,"decide",**LEARN)
        revised=self.call(verified,"decide",decision="revise",reason="The cost is unknown.",
                          lesson="Bind actual costs to the next report.")
        self.assertFalse(revised["shared"])
        self.assertEqual(studies.get(self.db,self.now,revised["id"],"marketing")["lesson"],"")
        self.assertEqual(studies.lessons(self.db,self.now),[])
        self.call(revised,"share")
        self.assertEqual(studies.get(self.db,self.now,revised["id"],"marketing")["lesson"],revised["lesson"])

    def test_prior_window_and_method_are_fixed_by_version(self):
        for start,end in ((NOW,None),(NOW-1,NOW-1),(NOW-10,NOW+1)):
            with self.assertRaises(ValueError):
                self.propose(baseline=dict(numerator=5,denominator=10,start=start,end=end))
        control=dict(numerator=5,denominator=10,start=NOW-14*store.DAY,end=NOW)
        proposal=self.propose(baseline=control)
        self.assertEqual(proposal["baseline_source"],"proposal")
        self.assertEqual(proposal["baseline"]["started_at"],control["start"])
        self.assertEqual(proposal["baseline"]["ended_at"],control["end"])
        stopped=self.call(proposal,"stop_study",reason="Retry in a fresh group.")
        repeated=self.propose(prior_id=stopped["id"],subject="Fresh audience")
        self.assertEqual(repeated["method_version"],1)
        self.assertEqual(repeated["method_digest"],stopped["method_digest"])

    def test_threshold_uses_exact_counts_even_when_display_rounds_up(self):
        due=self.due(threshold=10,baseline=dict(numerator=0,denominator=10),
                     sample=dict(numerator=99_999_999,denominator=1_000_000_000))
        self.assertEqual(due["change_pp"],10)
        self.assertFalse(due["meets_threshold"])
        with self.assertRaises(store.Conflict):
            self.call(self.verify(due),"decide",**LEARN)

    def test_cannot_reroute_evidence_or_override_identity_by_payload(self):
        row=self.call(self.propose(),"start")
        for field in ("actor","author","verified","source","receipt","share","old_revision"):
            with self.assertRaises(ValueError):
                data=dict(SAMPLE,action="observe",id=row["id"],revision=row["revision"])
                data[field]=True
                studies.act(self.db,self.now,"owner",data)
        self.assertEqual(self.read(row)["reports"],0)

class Onboarding(TestCase):
    """Simulated participants exercise the real consent and withdrawal handlers offline."""

    def setUp(self):
        from tests import test_org_community
        from studio.cloud_identity import Principal
        self.f=f=test_org_community.Community()
        self.addCleanup(f.doCleanups)
        f.setUp()
        f.viewers.extend(Principal(f"v{i}@example.invalid","viewer",NOW+40*store.DAY,NOW+300) for i in range(8,12))
        f.s.config.viewers=tuple(p.email for p in f.viewers)

    def action(self,actor,op,study=None,**fields):
        data=dict(action=op,**fields)
        if study:
            data.update(id=study["id"],revision=study["revision"])
        with store.database(self.f.path,write=True) as db:
            return studies.act(db,self.f.now,actor,data)

    def begin(self,project,metric="question_resolution"):
        proposal=self.action("spanish-examples","propose",title="Community response guide",
            hypothesis="Clearer instructions help resolve questions.",
            source="community",subject=project,metric=metric,method="Only change the answer guidance.",
            lead_id="community-spanish",collaborators=["developers","marketing","operations"],
            tools=["review guide"],cases=["First question"],
            minimum=5,threshold=10,consequential=True,artifact="activity",
            stop_rule="Stop if guidance is unavailable.")
        return self.action("coordinator","start",proposal,reviewers=["protocol-research","engineering-tools"])

    def period(self,people,project,*,resolved,returns):
        f=self.f
        for index,user in enumerate(people):
            if index:
                f.invite(user,project)
            f.submit(user,"join",consent=True,credit=f"Private name {index}")
            f.submit(user,"question",body="Private question about the menu.")
            member=f.member(user)
            question=member["posts"][0]["id"]
            f.act(f.a,"answer",member,body="Private guidance",post=question,approved=True)
            f.submit(user,"resolve" if index<resolved else "reopen",post=question)
        f.now+=7*store.DAY
        for user in people[:returns]:
            f.submit(user,"return",confirmed=True)

    def test_two_week_improvement_and_trial_withdrawal(self):
        self._verify_improvement_and_withdraw("trial")

    def test_two_week_improvement_and_control_withdrawal(self):
        self._verify_improvement_and_withdraw("control")

    def _verify_improvement_and_withdraw(self,which):
        f=self.f
        control,trial=f.viewers[:6],f.viewers[6:]
        previous=f.invite(control[0])
        self.period(control,previous,resolved=3,returns=1)
        f.now+=7*store.DAY
        project=f.invite(trial[0],baseline=previous)
        rows=[self.begin(project,metric) for metric in studies.METRICS]
        for actor in ("owner","community-spanish"):
            with self.assertRaises(PermissionError):
                self.action(actor,"observe",rows[0],**SAMPLE)
        self.period(trial,project,resolved=5,returns=4)
        with store.database(f.path) as db:
            early=studies.get(db,f.now,rows[0]["id"])
            self.assertEqual(early["status"],"running")
            self.assertIsNone(early["meets_threshold"])
            self.assertEqual(early["observed"]["numerator"],5)
            self.assertEqual(early["observed"]["denominator"],6)
            self.assertEqual(early["baseline"]["numerator"],3)
        f.now+=7*store.DAY
        restart_community(self,f)
        with store.database(f.path,write=True) as db:
            self.assertEqual(studies.tick(db,f.now),3)
            self.assertEqual(studies.tick(db,f.now),0)
            complete={r["metric"]:r for r in studies.view(db,f.now)}
            self.assertEqual(len(complete),3)
            self.assertTrue(all(r["status"]=="review" and r["meets_threshold"] for r in complete.values()))
            row=complete["question_resolution"]
            self.assertEqual(row["change_pp"],33.3333)
            self.assertEqual(row["start"],NOW+14*store.DAY)
            self.assertEqual(row["end"],NOW+28*store.DAY)
            self.assertIsNone(row["spend_micros"])
            self.assertIsNone(row["cost_per_success_micros"])
            self.assertEqual(complete["return_7d"]["change_pp"],50)
            self.assertEqual(complete["repeat_questions"]["change_pp"],-33.3333)
            self.assertEqual(complete["question_resolution"]["change_pp"],33.3333)
            for text in ("Private name","Private guidance","Private question","@example.invalid"):
                self.assertNotIn(text,str(complete))
            self.assertEqual(studies.summary(db,f.now)["unknown_costs"],3)
            self.assertEqual(studies.lessons(db,f.now),[])
        for reviewer,reference in (("protocol-research","trial-window-check"),("engineering-tools","guide-v2-replay")):
            row=self.action(reviewer,"review",row,decision="verify",reason="Rechecked the two enrollment windows.",
                            receipt=row["receipt"],evidence_ref=reference)
        retained=self.action("community-spanish","decide",row,**LEARN)
        self.assertTrue(retained["shared"])
        with store.database(f.path) as db:
            lessons=studies.lessons(db,f.now)
            self.assertEqual(lessons[0]["decision"],"adopt")
            self.assertEqual(len(lessons),1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_milestones").fetchone()[0],0)
        # A withdrawal in either cohort independently invalidates every related claim.
        # Both controls independently prepare all actual signed cohort receipts
        # in their own fresh native schema; no serialized SQLite image clone.
        user=trial[0] if which=="trial" else control[0]
        f.now+=1
        f.submit(user,"withdraw")
        with store.database(f.path) as db:
            self.assertEqual(studies.lessons(db,f.now),[])
            withdrawn=studies.view(db,f.now)
            self.assertTrue(all(r["status"]=="withdrawn" and not r["lesson"] and not r["verified"]
                                for r in withdrawn))
            self.assertTrue(all(not r["reason"] for r in studies.history(db,f.now,row["id"])))
        with store.database(f.path,write=True) as db:
            self.assertEqual(studies.tick(db,f.now),3)
            self.assertEqual(studies.tick(db,f.now+1),0)
        restart_community(self,f)
        with store.database(f.path) as db:
            self.assertEqual(studies.summary(db,f.now)["counts"],{"withdrawn":3})

    def test_small_unpaired_cohort_has_no_claim_and_cannot_be_backdated(self):
        f=self.f
        project=f.invite(f.b)
        row=self.begin(project)
        f.submit(f.b,"join",consent=True)
        f.submit(f.b,"question",body="Where is the guide?")
        member=f.member(f.b)
        post=member["posts"][0]["id"]
        f.act(f.a,"answer",member,body="Try the introduction.",post=post,approved=True)
        f.submit(f.b,"resolve",post=post)
        with store.database(f.path) as db:
            info=studies.get(db,f.now,row["id"],"marketing")
            self.assertTrue(info["observed"]["suppressed"])
            self.assertIsNone(info["change_pp"])
        f.now+=14*store.DAY
        with self.assertRaises(ValueError):
            self.begin(project,"repeat_questions")
        with store.database(f.path) as db:
            observed=studies.get(db,f.now,row["id"])
            self.assertEqual(observed["status"],"inconclusive")
            self.assertEqual(observed["observed"]["denominator"],1)
            self.assertIsNone(observed["meets_threshold"])
            self.assertFalse(observed["verified"])

    def test_after_the_fact_registration_is_descriptive_only(self):
        f=self.f
        project=f.invite(f.b)
        f.submit(f.b,"join",consent=True)
        f.submit(f.b,"question",body="Where is the guide?")
        member=f.member(f.b)
        post=member["posts"][0]["id"]
        f.act(f.a,"answer",member,body="Try the introduction.",post=post,approved=True)
        f.submit(f.b,"resolve",post=post)
        running=self.begin(project)
        self.assertFalse(running["predeclared"])
        f.now+=14*store.DAY
        with store.database(f.path) as db:
            final=studies.get(db,f.now,running["id"])
            self.assertEqual(final["status"],"inconclusive")
            self.assertIn("before registration",final["reason"])
            self.assertFalse(final["verified"])


class ConcurrentStudies(TestCase):
    def test_simultaneous_aster_choices_and_aggregate_uploads_have_one_winner(self):
        from concurrent.futures import ThreadPoolExecutor
        from threading import Barrier
        path=seeded_roster.init(self,NOW)

        def act(actor,data):
            with store.database(path,write=True) as db:
                return studies.act(db,NOW,actor,data)

        def race(actor,commands):
            barrier=Barrier(2)
            def apply(cmd):
                barrier.wait(5)
                try:
                    return act(actor,cmd)
                except store.Conflict:
                    return None
            with ThreadPoolExecutor(2) as pool:
                results=list(pool.map(apply,commands))
            self.assertEqual(results.count(None),1)
            return next(item for item in results if item is not None)

        proposals=[act(actor,dict(DESIGN,action="propose")) for actor in ("rpc","operations")]
        running=race("coordinator",[dict(action="start",id=p["id"],revision=p["revision"]) for p in proposals])
        data=dict(action="observe",id=running["id"],revision=running["revision"])
        observed=race("owner",[dict(data,**SAMPLE),dict(data,**dict(SAMPLE,source_ref="alternate"))])
        self.assertEqual(observed["reports"],1)
        self.assertEqual(observed["observed"]["denominator"],10)
        path=reopen_workspace(self,path)
        with store.database(path) as db:
            self.assertEqual(studies.summary(db,NOW)["counts"],{"proposed":1,"running":1})
            self.assertEqual(studies.get(db,NOW,running["id"])["spend_micros"],1_200_000)
