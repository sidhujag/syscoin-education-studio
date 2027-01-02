"""Offline lifecycle checks using fresh Studio workspaces, synthetic clocks and roles."""
from unittest import TestCase

from tests import historical_work_receipts
from studio import org_experiments as experiments, org_learning as studies
from studio import org_projects, org_store as store, org_work, org_study_evidence as pins
from tests import test_org_learning as fixtures
from tests.native_pg_fixture import reopen_workspace, restart_community


def brief(f,title,previous=0):
    spec=org_work.prepare(dict(kind="brief",title=title,body="Internal fixture",code="",
                               revision_of=previous,fixture=""),None)
    return org_work.save(f.db,f.now,store.member(f.db,"rpc"),spec,[])


def approve(f,work):
    manager=store.member(f.db,"engineering-team")
    lead=store.member(f.db,"rpc")
    project=historical_work_receipts.seed_project_update(f.db,manager,f.now,dict(action="create",id=0,title=f"Study report {work}",
        body="Review the sample counts.",status="active",lead_id=lead["id"]))
    update=dict(action="update",id=project,title="",lead_id="",status="active",body="For review.")
    historical_work_receipts.seed_project_update(f.db,lead,f.now,update,work)
    historical_work_receipts.seed_project_update(f.db,manager,f.now,dict(update,status="done",body="Accepted the report."))
    return project


def repeat_design(origin,subject,**changes):
    """A fresh exact community repeat uses current explicit design fields."""
    fields=("method","minimum","threshold","stop_rule","stop_loss","tools","cases",
            "title","hypothesis","source","artifact","consequential","metric","direction")
    return dict({k:origin[k] for k in fields},action="propose",prior_id=origin["id"],
                subject=subject,budget_micros=None,**changes)


class Controls(TestCase):
    def setUp(self):
        self.f=f=fixtures.Learning()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.db=f.db

    def test_disputed_pilot_invalidates_every_later_comparison_before_tick(self):
        from studio import org_study_evidence as pins
        f=self.f
        seed=f.call(f.verify(f.due(artifact="activity")),"decide",**fixtures.LEARN)
        for count in (8,10):
            prior="study:"+str(seed["id"])
            baseline=dict(numerator=count-2,denominator=10,cost_micros=1_200_000)
            running=f.call(f.propose(artifact="activity",baseline=baseline,baseline_ref=prior),"start")
            f.observe(running,numerator=count,source_ref=f"fresh group {count}")
            f.now=running["end"]
            seed=f.call(f.verify(f.read(running)),"decide",**fixtures.LEARN)
        self.assertEqual(len(studies.lessons(self.db,f.now)),3)
        pilot=studies.get(self.db,f.now,1)
        f.call(pilot,"stop_study","owner",reason="Disputed comparison.")
        f.finish_write()
        f.path=reopen_workspace(self,f.path)
        with store.database(f.path) as cold:
            self.assertTrue(all(r["withdrawn"] for r in studies.view(cold,f.now)))
            self.assertEqual(studies.lessons(cold,f.now),[])
            self.assertEqual(pins.controls(cold,f.now,"rpc"),[])
        self.db=f.start_write()
        with self.assertRaises(store.Conflict):
            f.propose(artifact="activity",baseline=baseline,baseline_ref=prior)
        studies.tick(self.db,f.now)
        self.assertTrue(all(row["withdrawn"] for row in studies.view(self.db,f.now)))

    def test_proposed_control_only_establishes_a_descriptive_pilot(self):
        f=self.f
        trial=f.call(f.propose(baseline_ref="looks verified",artifact="activity"),"start")
        f.observe(trial)
        f.now=trial["end"]
        studies.tick(self.db,f.now)
        pilot=f.read(trial)
        self.assertEqual((pilot["status"],pilot["baseline_source"]),("inconclusive","proposal"))
        self.assertFalse(pilot["verified"] or pilot["receipt"] or pilot["meets_threshold"])
        with self.assertRaises(store.Conflict):
            f.verify(pilot)
        controls=pins.controls(self.db,f.now,"rpc")
        control,=controls
        self.assertNotIn(fixtures.SAMPLE["source_ref"],str(controls))
        self.assertEqual(control["baseline"],dict(numerator=6,denominator=10))
        self.assertEqual(control["baseline_ref"],f"study:{trial['id']}")
        self.assertEqual(pins.controls(self.db,f.now,"marketing"),[])
        for changes in (dict(subject="Another audience"),dict(metric="another_metric"),dict(direction="down"),
                        dict(baseline=dict(numerator=5,denominator=10)),
                        dict(baseline=dict(numerator=6,denominator=10,cost_micros=1)),
                        dict(baseline_ref="study:42")):
            with self.subTest(changes=changes),self.assertRaises(store.Conflict):
                f.propose(**dict(dict(baseline_ref=control["baseline_ref"],baseline=control["baseline"]),**changes))
        paired=f.propose(baseline=control["baseline"],baseline_ref=control["baseline_ref"])
        self.assertEqual(paired["baseline_source"],"owner_attested")
        self.assertEqual(paired["baseline_cost_micros"],fixtures.SAMPLE["cost_micros"])
        self.assertEqual(paired["baseline"]["ended_at"],pilot["end"])
        f.call(pilot,"stop_study","owner",reason="The source report was corrected.")
        self.assertEqual(pins.controls(self.db,f.now,"rpc"),[])
        self.assertEqual(f.read(paired)["status"],"withdrawn")
        self.assertEqual(studies.tick(self.db,f.now),1)
        self.assertEqual(studies.tick(self.db,f.now),0)

    def test_unverified_artifact_label_cannot_win_consequential_adoption(self):
        f=self.f
        design=fixtures.with_control(self.db,f.now,dict(fixtures.DESIGN,consequential=True,artifact="guide v2"))
        started=f.call(f.propose(**design),"start","coordinator",reviewers=["developers","community"])
        f.observe(started)
        f.now=started["end"]
        row=f.verify(f.verify(f.read(started)),"community")
        self.assertTrue(row["review_complete"])
        self.assertFalse(row["verified"] or row["artifact_verified"])
        with self.assertRaises(store.Conflict):
            f.call(row,"decide",**fixtures.LEARN)
        with self.assertRaises(store.Conflict):
            f.call(row,"decide","coordinator",**fixtures.LEARN)
        self.assertFalse(studies.lessons(self.db,f.now))

    def test_owner_cannot_change_the_predeclared_threshold_on_an_exact_repeat(self):
        f=self.f
        retained=f.call(f.verify(f.due(artifact="activity")),"decide",**fixtures.LEARN)
        repeat=dict(prior_id=retained["id"],artifact="activity",baseline_ref="study:1")
        with self.assertRaises(store.Conflict):
            f.propose(**repeat,threshold=1)
        self.assertEqual(f.propose(**repeat)["reused_from"],retained["id"])

    def test_accepted_submission_then_private_revision(self):
        f=self.f
        ident=brief(f,"Compare sample sizes")
        bare=f"work:{ident}/v:1"
        project=approve(f,ident)
        ref=f"project:{project}/{bare}"
        for artifact,author in ((bare,"rpc"),(ref,"marketing"),(f"project:{project}/work:{ident}/v:2","rpc"),
                                (f"project:{project}/work:999/v:1","rpc")):
            with self.assertRaises(store.Conflict):
                f.propose(author,artifact=artifact)
        retained=f.call(f.verify(f.due(artifact=ref)),"decide",**fixtures.LEARN)
        self.assertTrue(retained["artifact_verified"] and retained["shared"])
        current=studies.lessons(self.db,f.now,actor="community")
        self.assertIn(retained["id"],[r["id"] for r in current])
        self.assertNotIn("Internal fixture",str(current))
        brief(f,"Updated counts",ident)
        self.assertFalse(studies.lessons(self.db,f.now,actor="community"))
        self.assertEqual(f.read(retained)["status"],"withdrawn")
        self.assertFalse(studies.lessons(self.db,f.now))
        self.assertEqual(studies.tick(self.db,f.now),1)

    def test_signed_project_then_manager_reassessment_never_resurrects_earlier_receipt(self):
        f=self.f
        work=brief(f,"Compare retained samples")
        manager=store.member(f.db,"engineering-team")
        lead=store.member(f.db,"rpc")
        project=historical_work_receipts.seed_project_update(f.db,manager,f.now,dict(action="create",id=0,title="Local study evidence",
            body="Review exact sample counts.",status="active",lead_id=lead["id"]))
        update=dict(action="update",id=project,title="",lead_id="",status="active",body="For review.")
        historical_work_receipts.seed_project_update(f.db,lead,f.now,update,work)
        ref=f"project:{project}/work:{work}/v:1"
        data=dict(fixtures.DESIGN,action="propose",artifact=ref)
        for actor in ("rpc","marketing"):
            with self.assertRaises(store.Conflict):
                studies.act(f.db,f.now,actor,data)
        historical_work_receipts.seed_project_update(f.db,manager,f.now,dict(update,status="done",body="Accepted the report."))
        with self.assertRaises(store.Conflict):
            studies.act(f.db,f.now,"marketing",data)
        row=studies.act(f.db,f.now,"rpc",data)
        self.assertTrue(row["artifact_verified"])
        self.assertNotIn("Internal fixture",str(row))
        # Reopen the accepted project, then independently accept it again.
        # The new approval is a new exact pin, even for unchanged work bytes.
        historical_work_receipts.seed_project_update(f.db,manager,f.now+1,dict(update,status="active",body="Recheck the report."))
        self.assertEqual(studies.get(f.db,f.now+1,row["id"])["status"],"withdrawn")
        historical_work_receipts.seed_project_update(f.db,manager,f.now+2,dict(update,status="done",body="Accepted after recheck."))
        self.assertEqual(studies.get(f.db,f.now+2,row["id"])["status"],"withdrawn")
        new=studies.act(f.db,f.now+2,"rpc",data)
        self.assertNotEqual(new["work_pin"],row["work_pin"])
        self.assertTrue(new["artifact_verified"])


class Succession(TestCase):
    def setUp(self):
        self.trial=trial=fixtures.Onboarding()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        self.f=f=trial.f
        control,self.treatment=f.viewers[:6],f.viewers[6:]
        self.control=f.invite(control[0])
        trial.period(control,self.control,resolved=2,returns=1)
        f.now+=7*store.DAY
        group=f.invite(self.treatment[0],baseline=self.control)
        designs=[trial.begin(group,metric) for metric in studies.METRICS]
        trial.period(self.treatment,group,resolved=5,returns=5)
        f.now+=7*store.DAY
        with store.database(f.path,write=True) as db:
            studies.tick(db,f.now)
            # Three newer studies displace the useful one from general recall.
            self.original,self.other,*_=[self.keep(db,design["id"]) for design in designs]
            self.successor=store.retire(db,f.now,store.member(db,"community-spanish"),"Role rotation",True)
            self.assertNotIn(self.original["id"],[x["id"] for x in studies.lessons(db,f.now,limit=2)])
        restart_community(self,f)

    def keep(self,db,ident,decision=fixtures.LEARN):
        row=studies.get(db,self.f.now,ident)
        for actor in row["assigned_reviewers"]:
            row=studies.act(db,self.f.now,actor,dict(action="review",decision="verify",receipt=row["receipt"],
                id=ident,revision=row["revision"],evidence_ref=f"{actor}-{ident}",reason="Recounted the events."))
        return studies.act(db,self.f.now,"coordinator",dict(decision,action="decide",
                                                             id=ident,revision=row["revision"]))

    def repeat(self,earlier,user,*,baseline=None):
        f=self.f
        project=f.invite(user,baseline=baseline or self.control)
        with store.database(f.path,write=True) as db:
            current=studies.get(db,f.now,earlier["id"],self.successor)
            self.assertEqual(current["receipt"],earlier["receipt"])
            self.assertFalse(experiments._retired(db,f.now,current))
            self.assertNotIn("Private name",str(studies.lessons(db,f.now,actor=self.successor,limit=20)))
            design=repeat_design(current,project)
            with self.assertRaises(store.Conflict):
                studies.act(db,f.now,self.successor,dict(design,threshold=1))
            item=studies.act(db,f.now,self.successor,design)
            self.assertEqual((item["method_use"],item["reused_from"]),("planned",earlier["id"]))
            self.assertEqual(item["method_digest"],earlier["method_digest"])
            self.assertEqual(item["method_version"],earlier["method_version"])
            self.assertEqual((item["lead_id"],item["collaborators"]), (self.successor,[]))
            self.assertFalse(item["verified"] or item["reviewers"] or item["assigned_reviewers"])
            self.assertEqual(item["required_reviews"],2)
            # A wrong role may not start; the coordinator selects independent reviewers.
            with self.assertRaises(PermissionError):
                studies.act(db,f.now,"rpc",dict(action="start",id=item["id"],revision=item["revision"],
                                               reviewers=["protocol-research","engineering-tools"]))
            studies.act(db,f.now,"coordinator",dict(action="start",id=item["id"],revision=item["revision"],
                                                    reviewers=["protocol-research","engineering-tools"]))
            row=studies.get(db,f.now,item["id"])
            self.assertEqual(row["method_use"],"registered")
            self.assertEqual(studies.history(db,f.now,row["id"])[-1]["evidence_ref"],"method:"+row["method_digest"])
            return row

    def test_successor_repeats_across_restarts_then_ancestor_withdrawal_removes_both_descendants(self):
        f=self.f
        new=self.repeat(self.original,f.b)
        for n,person in enumerate(f.viewers[:6]):
            if n:
                f.invite(person,new["subject"])
            f.submit(person,"join",consent=True)
            f.submit(person,"question",body="Where is the guide?")
            member=f.member(person)
            post=member["posts"][0]["id"]
            f.act(f.a,"answer",member,post=post,body="Try the introduction.",approved=True)
            f.submit(person,"resolve",post=post)
        restart_community(self,f)
        with store.database(f.path) as db:
            counted=studies.get(db,f.now,new["id"])
            self.assertEqual(counted["method_use"],"observed")
            self.assertEqual(counted["observed"]["numerator"],6)
            self.assertFalse(counted["verified"])
        f.now+=14*store.DAY
        with store.database(f.path,write=True) as db:
            adopted=self.keep(db,new["id"])
            self.assertTrue(adopted["shared"])
            self.assertNotEqual(adopted["receipt"],self.original["receipt"])
        successor=self.repeat(adopted,f.b)
        # The third and fourth groups use the original control. Only the saved
        # method links them to a participant in the second group.
        f.submit(self.treatment[0],"withdraw")
        restart_community(self,f)
        with store.database(f.path,write=True) as db:
            for item in (adopted,successor):
                report=studies.get(db,f.now,item["id"])
                self.assertEqual((report["status"],report["method_use"]),("withdrawn","withdrawn"))
                self.assertFalse(report["verified"] or report["shared"] or report["lesson"])
            self.assertEqual(studies.lessons(db,f.now),[])
            self.assertEqual(studies.tick(db,f.now),5)
            self.assertEqual(studies.tick(db,f.now),0)

    def test_challenge_during_proposal_invalidates_packet_and_retains_fresh_choices(self):
        f=self.f
        project=f.invite(f.b,baseline=self.control)
        with store.database(f.path,write=True) as db:
            origin=studies.get(db,f.now,self.original["id"],self.successor)
            design=repeat_design(origin,project)
            studies.act(db,f.now,"rpc",dict(action="challenge",id=self.original["id"],
                revision=self.original["revision"],reason="Check whether the counting rules changed."))
            with self.assertRaises((store.Conflict,ValueError)):
                studies.act(db,f.now,self.successor,design)
            lessons=studies.lessons(db,f.now,actor=self.successor,limit=20)
            self.assertNotIn(self.original["id"],[item["id"] for item in lessons])
            self.assertIn(self.other["id"],[item["id"] for item in lessons])

    def failed_repeat(self,*,baseline=None):
        f=self.f
        row=self.repeat(self.original,f.b,baseline=baseline)
        for n,person in enumerate(f.viewers[:6]):
            if n:
                f.invite(person,row["subject"])
            f.submit(person,"join",consent=True)
            f.submit(person,"question",body="Where is the guide?")
            member=f.member(person)
            post=member["posts"][0]["id"]
            f.act(f.a,"answer",member,post=post,body="Try the introduction.",approved=True)
            f.submit(person,"reopen",post=post)
        f.now+=14*store.DAY
        return row

    def test_verified_negative_repetition_retires_suggestion_without_erasing_prior_results(self):
        f=self.f
        row=self.failed_repeat()
        with store.database(f.path,write=True) as db:
            decision=dict(decision="reject",reason="No one confirmed resolution in this trial.",
                          lesson="Reproduce the unresolved issue before retrying.",share=True)
            failed=self.keep(db,row["id"],decision)
            self.assertTrue(failed["verified"])
            self.assertTrue(studies.get(db,f.now,self.original["id"])["verified"])
            self.assertEqual(failed["method_use"],"observed")
            self.assertFalse(failed["meets_threshold"])
        f.invite(f.b,baseline=self.control)
        with store.database(f.path) as db:
            lessons=studies.lessons(db,f.now,actor=self.successor,limit=20)
            self.assertEqual(lessons[0]["decision"],"reject")
            self.assertNotIn(self.original["id"],[m["id"] for m in lessons])
            self.assertTrue(experiments._retired(db,f.now,studies.get(db,f.now,self.original["id"])))

    def test_repeat_against_the_winner_also_retires_it_for_its_original_control(self):
        f=self.f
        row=self.failed_repeat(baseline=self.original["subject"])
        with store.database(f.path,write=True) as db:
            failed=self.keep(db,row["id"],dict(decision="reject",reason="No completed setups.",
                             lesson="Check the changed baseline before retrying.",share=True))
            self.assertEqual(failed["reused_from"],self.original["id"])
        original=f.invite(f.b,baseline=self.control)
        f.now+=1  # invite() returns the newest cohort by start time.
        changed=f.invite(f.b,baseline=self.original["subject"])
        self.assertNotEqual(original,changed)
        restart_community(self,f)
        with store.database(f.path) as db:
            for subject in (original,changed):
                with self.subTest(subject=subject):
                    with self.assertRaises(store.Conflict):
                        studies.act(db,f.now,"marketing",repeat_design(self.original,subject))
                    lessons=studies.lessons(db,f.now,actor="marketing",limit=20)
                    self.assertNotIn(self.original["id"],[m["id"] for m in lessons])
                    self.assertIn(self.other["id"],[m["id"] for m in lessons])
                    self.assertIn(failed["id"],[m["id"] for m in lessons])

    def test_private_negative_retires_offer_until_withdrawn_without_publishing_the_review(self):
        self.check_private_negative(self.control)

    def test_private_chained_negative_retires_original_offer_and_holds_inflight_repeat(self):
        self.check_private_negative(self.original["subject"])

    def check_private_negative(self,baseline):
        f=self.f
        row=self.failed_repeat(baseline=baseline)
        project=f.invite(f.b,baseline=self.control)
        actor="marketing"
        with store.database(f.path,write=True) as db:
            earlier=studies.get(db,f.now,self.original["id"],actor)
            self.assertIn(self.original["id"],[m["id"] for m in studies.lessons(db,f.now,actor=actor,limit=20)])
            self.assertFalse(experiments._retired(db,f.now,earlier))
            decision=dict(decision="reject",reason="Private review of setup failures.",
                          lesson="Private follow-up on the label.",share=False)
            failed=self.keep(db,row["id"],decision)
            self.assertTrue(failed["verified"])
            self.assertFalse(failed["shared"] or failed["meets_threshold"])
        restart_community(self,f)
        with store.database(f.path,write=True) as db:
            self.assertTrue(experiments._retired(db,f.now,earlier))
            with self.assertRaises(store.Conflict):
                studies.act(db,f.now,actor,repeat_design(earlier,project))
            lessons=studies.lessons(db,f.now,actor=actor,limit=20)
            self.assertNotIn(self.original["id"],[m["id"] for m in lessons])
            self.assertIn(self.other["id"],[m["id"] for m in lessons])
            self.assertNotIn(decision["lesson"],str(lessons))
            self.assertNotIn(decision["reason"],str(lessons))
            self.assertNotIn(row["id"],[m["id"] for m in lessons])
            self.assertTrue(studies.get(db,f.now,self.original["id"])["shared"])
            studies.act(db,f.now,"owner",dict(action="stop_study",id=row["id"],
                        revision=failed["revision"],reason="Withdraw the repeat."))
            restored=studies.lessons(db,f.now,actor=actor,limit=20)
            self.assertIn(self.original["id"],[m["id"] for m in restored])
            self.assertFalse(experiments._retired(db,f.now,studies.get(db,f.now,self.original["id"])))
