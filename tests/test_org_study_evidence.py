"""Offline lifecycle checks using fresh Studio workspaces, synthetic clocks and roles."""
from unittest import TestCase

from studio import org_briefs, org_experiments as experiments, org_learning as studies
from studio import org_store as store, org_work
from tests import test_org_experiments as agents, test_org_learning as fixtures, test_storyboard
from tests import seeded_roster


class Controls(TestCase):
    def setUp(self):
        self.f=f=fixtures.Learning()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.db=f.db
        experiments.install(self.db)
        self.db.execute("UPDATE org_control SET enabled=1,budget=96")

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
        self.db.commit()
        with store.database(f.path) as cold:
            self.assertTrue(all(r["withdrawn"] for r in studies.view(cold,f.now)))
            self.assertEqual(studies.lessons(cold,f.now),[])
            self.assertEqual(pins.controls(cold,f.now,"rpc"),[])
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
        self.assertFalse(experiments.due(self.db,f.now))
        with self.assertRaises(store.Conflict):
            f.verify(pilot)
        packet=agents.packet(self.db,f.now,"rpc")[0]
        control,=packet["experiments"]["owner_controls"]
        self.assertNotIn(fixtures.SAMPLE["source_ref"],str(packet))
        self.assertEqual(control["baseline"],dict(numerator=6,denominator=10))
        self.assertEqual(control["baseline_ref"],f"study:{trial['id']}")
        self.assertNotIn("owner_controls",agents.packet(self.db,f.now,"marketing")[0]["experiments"])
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
        self.assertFalse(experiments.current(self.db,f.now,packet))
        self.assertEqual(f.read(paired)["status"],"withdrawn")
        self.assertFalse(experiments.due(self.db,f.now))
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
        ctx=agents.packet(self.db,f.now,"coordinator")[0]
        self.assertIn("held",experiments.apply(self.db,store.member(self.db,"coordinator"),f.now,ctx,
                                                  dict(study=agents.ADOPT)))
        self.assertFalse(studies.lessons(self.db,f.now))

    def test_owner_cannot_change_the_predeclared_threshold_on_an_exact_repeat(self):
        f=self.f
        retained=f.call(f.verify(f.due(artifact="activity")),"decide",**fixtures.LEARN)
        repeat=dict(prior_id=retained["id"],artifact="activity",baseline_ref="study:1")
        with self.assertRaises(store.Conflict):
            f.propose(**repeat,threshold=1)
        self.assertEqual(f.propose(**repeat)["reused_from"],retained["id"])

    def test_checked_program_without_project_then_private_revision(self):
        f=self.f
        def calculate(previous=0):
            data=org_work.prepare(dict(kind="program",title="Compare sample sizes",body="Internal fixture",
                code="return sum(data['counts'])",fixture='{"counts":[2,3]}',revision_of=previous),{})
            self.assertTrue(data["ok"])
            return org_work.save(self.db,f.now,store.member(self.db,"rpc"),data,[])
        ident=calculate()
        ref=f"work:{ident}/v:1"
        for artifact,author in ((ref,"marketing"),(f"work:{ident}/v:2","rpc"),("work:999/v:1","rpc")):
            with self.assertRaises(store.Conflict):
                f.propose(author,artifact=artifact)
        retained=f.call(f.verify(f.due(artifact=ref)),"decide",**fixtures.LEARN)
        self.assertTrue(retained["artifact_verified"] and retained["shared"])
        packet=agents.packet(self.db,f.now,"community")[0]
        self.assertNotIn("Internal fixture",str(packet))
        calculate(ident)
        self.assertFalse(experiments.current(self.db,f.now,packet))
        self.assertEqual(f.read(retained)["status"],"withdrawn")
        self.assertFalse(studies.lessons(self.db,f.now))
        self.assertEqual(studies.tick(self.db,f.now),1)

    def test_signed_project_then_owner_hold_never_resurrects_earlier_receipt(self):
        board=test_storyboard.Board()
        self.addCleanup(board.doCleanups)
        board.setUp()
        board.save(links=org_briefs.marketing(None,test_storyboard.NOW)["sources"])
        board.attach()
        now=test_storyboard.NOW+20
        ref=f"project:{board.project}/work:{board.work}/v:1"
        with board.db() as db:
            data=dict(fixtures.DESIGN,action="propose",artifact=ref)
            with self.assertRaises(store.Conflict):
                studies.act(db,now,"marketing",data)
        board.manager()
        with board.db() as db:
            row=studies.act(db,now,"marketing",data)
            self.assertTrue(row["artifact_verified"])
            self.assertNotIn("PRIVATE_",str(row))
        board.action(board.args(),"hold")
        board.action(board.args(),"release")
        board.approve(board.args())
        with board.db() as db:
            self.assertEqual(studies.get(db,now,row["id"])["status"],"withdrawn")
            new=studies.act(db,now,"marketing",data)
            self.assertNotEqual(new["work_pin"],row["work_pin"])
            self.assertTrue(new["artifact_verified"])


class Succession(TestCase):
    def setUp(self):
        self.trial=trial=fixtures.Onboarding()
        self.addCleanup(trial.doCleanups)
        trial.setUp()
        self.f=f=trial.f
        with store.database(f.path,write=True) as db:
            experiments.install(db)
            db.execute("UPDATE org_control SET enabled=1,budget=96")
        control,self.treatment=f.viewers[:6],f.viewers[6:]
        self.control=f.invite(control[0])
        trial.period(control,self.control,completions=2,resolved=2,returns=1)
        f.now+=7*store.DAY
        group=f.invite(self.treatment[0],baseline=self.control)
        designs=[trial.begin(group,metric) for metric in studies.METRICS]
        trial.period(self.treatment,group,completions=5,resolved=5,returns=5)
        f.now+=7*store.DAY
        with store.database(f.path,write=True) as db:
            studies.tick(db,f.now)
            # Three newer studies displace the useful one from general recall.
            self.original,self.other,*_=[self.keep(db,design["id"]) for design in designs]
            self.successor=store.retire(db,f.now,store.member(db,"community-spanish"),"Role rotation",True)
            self.assertNotIn(self.original["id"],[x["id"] for x in studies.lessons(db,f.now,limit=2)])
        seeded_roster.init(f.path,f.now)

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
            who=store.member(db,self.successor)
            ctx=agents.packet(db,f.now,self.successor)[0]
            option=next(it for it in ctx["experiments"]["methods"] if it["metric"]=="onboarding_completion")
            self.assertEqual(option["id"],earlier["id"])
            self.assertNotIn("Private name",str(ctx))
            reuse=dict(action="reuse",prior_id=option["id"],subject=project,budget_micros=None)
            self.assertIn("held",experiments.apply(db,who,f.now,ctx,dict(study=dict(reuse,threshold=1))))
            self.assertIn("proposed",experiments.apply(db,who,f.now,ctx,dict(study=reuse)))
            self.assertIn("held",experiments.apply(db,who,f.now,ctx,dict(study=reuse)))
            item=studies.view(db,f.now)[0]
            self.assertEqual((item["method_use"],item["reused_from"]),("planned",earlier["id"]))
            self.assertEqual(item["method_digest"],earlier["method_digest"])
            self.assertEqual(item["method_version"],earlier["method_version"])
            self.assertEqual((item["lead_id"],item["collaborators"]), (self.successor,[]))
            self.assertFalse(item["verified"] or item["reviewers"] or item["assigned_reviewers"])
            admin=store.member(db,"coordinator")
            ctx=agents.packet(db,f.now,"coordinator")[0]
            task=ctx["experiments"]["task"]
            self.assertEqual(task["id"],item["id"])
            self.assertEqual(task["required_reviews"],2)
            start=dict(action="start",reviewers=task["candidates"][:2])
            self.assertIn("recorded",experiments.apply(db,admin,f.now,ctx,dict(study=start)))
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
            f.submit(person,"attempt")
            f.submit(person,"outcome",step="completed")
        seeded_roster.init(f.path,f.now)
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
        seeded_roster.init(f.path,f.now)
        with store.database(f.path,write=True) as db:
            for item in (adopted,successor):
                report=studies.get(db,f.now,item["id"])
                self.assertEqual((report["status"],report["method_use"]),("withdrawn","withdrawn"))
                self.assertFalse(report["verified"] or report["shared"] or report["lesson"])
            self.assertEqual(studies.lessons(db,f.now),[])
            self.assertEqual(studies.tick(db,f.now),6)
            self.assertEqual(studies.tick(db,f.now),0)

    def test_challenge_during_proposal_invalidates_packet_and_retains_fresh_choices(self):
        f=self.f
        project=f.invite(f.b,baseline=self.control)
        with store.database(f.path,write=True) as db:
            ctx=agents.packet(db,f.now,self.successor)[0]
            studies.act(db,f.now,"rpc",dict(action="challenge",id=self.original["id"],
                revision=self.original["revision"],reason="Check whether the counting rules changed."))
            self.assertFalse(experiments.current(db,f.now,ctx))
            action=dict(action="reuse",prior_id=self.original["id"],subject=project,budget_micros=None)
            self.assertIn("held",experiments.apply(db,store.member(db,self.successor),f.now,ctx,dict(study=action)))
            methods=agents.packet(db,f.now,self.successor)[0]["experiments"]["methods"]
            self.assertNotIn(self.original["id"],[item["id"] for item in methods])
            self.assertIn(self.other["id"],[item["id"] for item in methods])

    def failed_repeat(self,*,baseline=None):
        f=self.f
        row=self.repeat(self.original,f.b,baseline=baseline)
        for n,person in enumerate(f.viewers[:6]):
            if n:
                f.invite(person,row["subject"])
            f.submit(person,"join",consent=True)
            f.submit(person,"attempt")
            f.submit(person,"outcome",step="network")
        f.now+=14*store.DAY
        return row

    def test_verified_negative_repetition_retires_suggestion_without_erasing_prior_results(self):
        f=self.f
        row=self.failed_repeat()
        with store.database(f.path,write=True) as db:
            decision=dict(decision="reject",reason="No one completed setup in this trial.",
                          lesson="Reproduce the new network issue before retrying.",share=True)
            failed=self.keep(db,row["id"],decision)
            self.assertTrue(failed["verified"])
            self.assertTrue(studies.get(db,f.now,self.original["id"])["verified"])
            self.assertEqual(failed["method_use"],"observed")
            self.assertFalse(failed["meets_threshold"])
        f.invite(f.b,baseline=self.control)
        with store.database(f.path) as db:
            packet=agents.packet(db,f.now,self.successor)[0]["experiments"]
            self.assertEqual(packet["lessons"][0]["decision"],"reject")
            self.assertNotIn("onboarding_completion",[m["metric"] for m in packet["methods"]])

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
        seeded_roster.init(f.path,f.now)
        with store.database(f.path) as db:
            for subject in (original,changed):
                with self.subTest(subject=subject):
                    messages=[dict(body=f"Which study of onboarding_completion applies to {subject}?")]
                    info=agents.packet(db,f.now,"marketing",messages=messages)[0]["experiments"]
                    offered=[item["id"] for item in info["methods"]]
                    lessons=[item["id"] for item in info.get("lessons",())]
                    self.assertNotIn(self.original["id"],offered)
                    self.assertNotIn(self.original["id"],lessons)
                    self.assertIn(self.other["id"],offered)
                    self.assertEqual(failed["id"] in lessons,subject==changed)

    def test_private_negative_retires_offer_until_withdrawn_without_publishing_the_review(self):
        self.check_private_negative(self.control)

    def test_private_chained_negative_retires_original_offer_and_holds_inflight_repeat(self):
        self.check_private_negative(self.original["subject"])

    def check_private_negative(self,baseline):
        f=self.f
        row=self.failed_repeat(baseline=baseline)
        project=f.invite(f.b,baseline=self.control)
        actor="marketing"
        def ask(db,subject):
            messages=[dict(body=f"Which study of onboarding_completion applies to {subject}?")]
            return agents.packet(db,f.now,actor,messages=messages,shared_outcome=dict(priority="Test one quickstart"))[0]
        with store.database(f.path,write=True) as db:
            earlier=ask(db,project)
            self.assertIn(self.original["id"],[m["id"] for m in earlier["experiments"]["methods"]])
            self.assertEqual(earlier["experiments"]["lessons"][0]["id"],self.original["id"])
            decision=dict(decision="reject",reason="Private review of setup failures.",
                          lesson="Private follow-up on the label.",share=False)
            failed=self.keep(db,row["id"],decision)
            self.assertTrue(failed["verified"])
            self.assertFalse(failed["shared"] or failed["meets_threshold"])
        seeded_roster.init(f.path,f.now)
        with store.database(f.path,write=True) as db:
            self.assertFalse(experiments.current(db,f.now,earlier))
            reuse=dict(action="reuse",prior_id=self.original["id"],subject=project,budget_micros=None)
            result=experiments.apply(db,store.member(db,actor),f.now,earlier,dict(study=reuse))
            self.assertIsInstance(result,store.Held)
            for subject in (project,self.original["subject"]):
                packet=ask(db,subject)
                info=packet["experiments"]
                offered=[m["id"] for m in info["methods"]]
                self.assertNotIn(self.original["id"],offered)
                self.assertIn(self.other["id"],offered)
                self.assertNotIn(self.original["id"],[m["id"] for m in info.get("lessons",())])
                self.assertNotIn(f"Study #{self.original['id']} ·",packet["shared_outcome"]["priority"])
                self.assertNotIn(decision["lesson"],str(packet))
                self.assertNotIn(decision["reason"],str(packet))
            self.assertNotIn(row["id"],[m["id"] for m in studies.lessons(db,f.now)])
            self.assertTrue(studies.get(db,f.now,self.original["id"])["shared"])
            studies.act(db,f.now,"owner",dict(action="stop_study",id=row["id"],
                        revision=failed["revision"],reason="Withdraw the repeat."))
            restored=ask(db,project)["experiments"]
            self.assertIn(self.original["id"],[m["id"] for m in restored["methods"]])
            self.assertEqual(restored["lessons"][0]["id"],self.original["id"])
