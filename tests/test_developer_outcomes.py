"""Synthetic identities and dates. Every build and diagnosis runs a real offline zipapp."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts import developer_pilot as pilot, developer_sample as sample
from studio import cloud_learning, developer_evidence as proof, org_community, org_developers as developer
from studio import org_experiments, org_learning as studies, org_store as store
from tests import test_org_learning


DAY, WEEK = store.DAY, org_community.WEEK


class CommunityGuard(TestCase):
    def test_five_community_followups_with_zero_setup_cannot_approve_the_guide(self):
        # Companion check_mission.py, with the corrected expectation. Preserve the
        # observed community count even when the setup guard blocks promotion.
        f = test_org_learning.Onboarding()
        self.addCleanup(f.doCleanups)
        f.setUp()
        human = f.f
        old, new = human.viewers[:6], human.viewers[6:]
        control = human.invite(old[0])
        f.period(old, control, completions=2, resolved=2, returns=2)
        human.now += WEEK
        subject = human.invite(new[0], baseline=control)
        running = f.begin(subject, "return_7d")
        f.period(new, subject, completions=0, resolved=2, returns=5)
        human.now += WEEK
        store.init(human.path, human.now)
        with store.database(human.path, write=True) as db:
            self.assertEqual(studies.tick(db,human.now),1)
            self.assertEqual(studies.tick(db,human.now),0)
            report = studies.get(db,human.now,running["id"])
            self.assertEqual(report["status"],"inconclusive")
            self.assertFalse(report["verified"] or report["shared"] or report["decision"] or report["receipt"])
            self.assertIsNone(report["meets_threshold"])
            panel = studies.comparison(db,human.now,report,"owner")
            for side,setup,returns in (("baseline",2,2),("observed",0,5)):
                for metric,n in (("onboarding_completion",setup),("return_7d",returns)):
                    self.assertEqual(panel[side][metric],dict(numerator=n,denominator=6,missing=0))
            self.assertNotIn(developer.METRIC, report["measures"])
            self.assertEqual(studies.lessons(db,human.now),[])
        for actor in report["assigned_reviewers"]:
            with self.assertRaises(store.Conflict):
                f.action(actor,"review",report,decision="verify",reason="Counting only follow-ups.",
                         receipt=report["receipt"],evidence_ref="incorrect-check-"+actor)
        with self.assertRaises(store.Conflict):
            f.action("coordinator","decide",report,decision="adopt",share=True,
                     lesson="Keep the guide.",reason="Five returned.")


class SampleProtocol(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.key = self.folder/"observer.key"
        self.app = self.folder/"reader.pyz"
        self.first = "zk1."+"1"*64
        self.public = self.command("keygen","--private",self.key).strip()

    def command(self,*args):
        out = StringIO()
        with redirect_stdout(out):
            sample.main(list(map(str,args)))
        return out.getvalue()

    def test_build_return_and_separate_verification(self):
        self.assertEqual(self.key.stat().st_mode & 0o777,0o600)
        args = ["--app",self.app,"--challenge",self.first]
        initial = json.loads(self.command("build",*args,"--chain-id","57057"))
        self.assertEqual(initial["result"]["results"][0]["status"],"head")
        for i, issue in enumerate(("",*proof.LABELS)):
            challenge = self.first + (f".{i-1:064x}" if i else "")
            step = ["--app",self.app,"--challenge",challenge]
            result = json.loads(self.command("run",*step))
            extra = ["--diagnosis",issue] if issue else []
            if issue:
                self.assertEqual(result["result"]["results"][-1]["status"],issue)
                with self.assertRaises(ValueError):
                    self.command("witness",*step,"--private",self.key,"--human-present")
            record = self.command("witness",*step,"--private",self.key,"--human-present",*extra)
            saved = self.folder/"signed.json"
            saved.write_text(record)
            checked = json.loads(self.command("verify","--public",self.public,"--receipt",saved,
                                             "--challenge",challenge))
            self.assertTrue(checked["passed"])
            self.assertEqual(checked["artifact"],initial["artifact"])
            self.assertEqual(checked["action"],"diagnose" if issue else "build")

    def test_altered_artifact_and_unattended_submission_are_never_executed(self):
        sample.build(self.app,self.first,57057)
        with patch("subprocess.run",side_effect=AssertionError("Unexpected process")):
            with self.assertRaises(ValueError):
                sample.witness(None,self.app,self.first,human_present=False)
            bad_data = self.app.read_bytes()+b"changed"
            self.app.write_bytes(bad_data)
            with self.assertRaises(ValueError):
                sample.execute(self.app,self.first)


class Cohorts(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline test only")))
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.p = pilot.Pilot(self.folder)
        self.start = self.p.now
        self.old, self.new = self.p.people[:6], self.p.people[6:12]
        self.alice, self.bob = self.old[:2]

    def control(self, *, builds=5):
        p = self.p
        base = p.enroll(self.old)
        p.exercise(p.now,self.old,[57057]*builds+[5700]*(6-builds),self.old[:2])
        return base

    def submit(self, person, chain=57057):
        self.p.send(person,"developer_result",receipt=self.p.execute(person,chain))

    def measure(self, project=None):
        groups = self.p.projects(self.p.owner)
        return next(g["evidence"][0] for g in groups if project is None or g["id"]==project)

    def change(self, actor, action, row=None, **fields):
        if row:
            fields.update(id=row["id"],revision=row["revision"])
        with store.database(self.p.path, write=True) as db:
            return studies.act(db,self.p.now,actor,dict(fields,action=action))

    def propose(self, target, actor="rpc", **fields):
        design = dict(subject=target,source="community",metric=developer.METRIC,artifact="activity",
                      method="Only change the network label.",title="Compare the label",
                      hypothesis="Explicit labels improve returns.",minimum=1,threshold=10,
                      stop_rule="Stop if the source changes.",consequential=False)
        return self.change(actor,"propose",**dict(design,**fields))

    def trial(self, *, builds=5, members=None):
        base = self.control(builds=builds)
        key = self.p.enroll(members or self.new,pilot.GUIDE,base)
        row = self.propose(key)
        return self.change("coordinator","start",row,reviewers=["auxpow","protocol-research"])

    def test_explicit_consent_one_viewer_per_version_and_withdrawal(self):
        p = self.p
        project = p.enroll([self.alice])
        p.send(p.owner,"invite",project=project,approved=True,email=self.bob.email)
        for data in (dict(consent=True),dict(consent=False,developer_consent=True),
                     dict(consent=True,developer_consent=True,automated=True)):
            with self.assertRaises(ValueError):
                p.send(self.bob,"join",**data)
        p.send(self.bob,"decline")
        self.assertEqual(p.projects(self.bob),[])
        self.assertEqual(self.measure()["enrolled"],1)
        p.now += 1
        with self.assertRaises(store.Conflict):
            p.enroll([self.alice])
        self.assertEqual(self.measure(project)["enrolled"],1)
        p.now += DAY
        # The duplicate invitation can be declined. Exercise only the accepted one.
        duplicate = next(group for group in p.projects(self.alice) if group["id"]!=project)
        pending = duplicate["members"][0]
        p.send(self.alice,"decline",member=pending["id"],revision=pending["revision"])
        self.submit(self.alice)
        p.send(self.alice,"withdraw")
        p.restart()
        self.assertEqual(p.projects(self.alice),[])
        with store.database(p.path) as db:
            for table in ("org_developer_receipts","org_developer_consent"):
                self.assertEqual(db.execute(f"SELECT count(*) FROM {table}").fetchone()[0],0)
        with self.assertRaises(store.Conflict):
            p.enroll([self.alice])

    def test_wrong_observer_wrong_viewer_replay_and_automated_attempt(self):
        p = self.p
        p.enroll(self.old[:2])
        p.now += DAY
        a, b = p.member(self.alice), p.member(self.bob)
        self.assertNotEqual(a["developer"]["challenge"],b["developer"]["challenge"])
        receipt = p.execute(self.alice)
        def signed(secret, **changes):
            body = {k:v for k,v in dict(receipt,**changes).items() if k!="signature"}
            return dict(body,signature=secret.sign(proof.PREFIX+proof.canonical(body)).hex())
        for bad in (signed(Ed25519PrivateKey.generate()), signed(p.secret,participant="automated"),
                    signed(p.secret,source="0"*64),signed(p.secret,output="0"*64),
                    signed(p.secret,artifact="0"*64), signed(p.secret,version="future"),
                    signed(p.secret,at=p.now-1),signed(p.secret,at=p.now+1),dict(receipt,chain=5700)):
            with self.assertRaises(ValueError):
                p.send(self.alice,"developer_result",receipt=bad)
        with self.assertRaises(ValueError):
            p.send(self.bob,"developer_result",receipt=receipt)
        with self.assertRaises(PermissionError):
            p.send(p.owner,"developer_result",member=a["id"],revision=a["revision"],receipt=receipt)
        request = dict(request_id="same-submission",member=a["id"],revision=a["revision"],receipt=receipt)
        sent = p.send(self.alice,"developer_result",**request)
        p.restart()
        self.assertEqual(sent,p.send(self.alice,"developer_result",**request))
        with self.assertRaises(store.Conflict):
            p.send(self.alice,"developer_result",receipt=receipt)
        for action in ("return","attempt","outcome"):
            with self.assertRaises(ValueError):
                p.send(self.alice,action)
        self.assertEqual((self.measure()["attempts"],self.measure()["builds"]),(1,1))
        for sensitive in (receipt["challenge"],receipt["signature"],self.alice.email):
            self.assertNotIn(sensitive,str(p.projects(p.owner)))

    def test_rolling_window_from_actual_build_and_inclusive_exclusive_edges(self):
        p = self.p
        project = p.enroll(self.old)
        p.now += DAY-1
        self.assertNotIn("challenge",p.member(self.alice)["developer"])
        p.now += 1
        with self.assertRaises(store.Conflict):
            p.send(p.owner,"invite",project=project,approved=True,email=self.new[0].email)
        self.submit(self.alice)
        self.submit(self.bob)
        self.submit(self.old[2],5700)
        self.assertEqual(p.member(self.old[2])["developer"]["state"],"wrong-network")
        p.now += DAY-1
        self.assertNotIn("challenge",p.member(self.alice)["developer"])
        p.now += 1
        p.restart()
        self.submit(self.alice)
        self.assertEqual(self.measure()["recorded"],1)
        self.assertNotIn("challenge",p.member(self.old[2])["developer"])
        self.assertEqual(p.member(self.alice)["developer"]["state"],"returned")
        p.now = self.start+WEEK-1
        self.submit(self.old[3])
        p.now += 1
        self.assertNotIn("challenge",p.member(self.old[4])["developer"])
        p.now = self.start+DAY+WEEK-1
        late = p.execute(self.bob)
        p.now += 1
        with self.assertRaises(store.Conflict):
            p.send(self.bob,"developer_result",receipt=late)
        p.now = self.start+2*WEEK-2
        self.submit(self.old[3])
        self.assertEqual(self.measure()["recorded"],2)

    def test_minimum_coverage_and_completion_floor_are_separate(self):
        p = self.p
        people = p.people[:9]
        start = p.now
        p.enroll(people)
        p.exercise(start,people,[57057]*5+[5700]*4,people[:3])
        sample_row = self.measure()
        self.assertEqual((sample_row["builds"],sample_row["missing"]),(5,0))
        self.assertIsNone(sample_row["value"])
        self.assertIn("floor",sample_row["reason"])

    def test_a_decline_after_close_cannot_change_the_control(self):
        p = self.p
        base = p.enroll(self.old)
        p.send(p.owner,"invite",project=base,approved=True,email=self.new[0].email)
        p.exercise(p.now,self.old,[57057]*6,self.old[:2])
        original = self.measure()
        p.now += 25
        p.send(self.new[0],"decline")
        p.restart()
        self.assertEqual(original,self.measure())

    def test_owner_revocation_and_changed_observer(self):
        p = self.p
        base = self.control()
        with self.assertRaises(store.Conflict):
            p.send(p.owner,"invite",approved=True,email=self.new[0].email,baseline=base,
                   label="Comparison",kind=developer.KIND,brief=pilot.GUIDE,
                   observer=sample.public_key(Ed25519PrivateKey.generate()))
        row = p.member(self.alice)
        p.send(p.owner,"revoke",member=row["id"],revision=row["revision"])
        p.restart()
        self.assertEqual(p.projects(self.alice),[])
        self.assertEqual(self.measure()["status"],"inconclusive")
        self.assertEqual((self.measure()["builds"],self.measure()["recorded"]),(4,1))
        with store.database(p.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_developer_receipts WHERE member=?",
                                         (row["id"],)).fetchone())

    def test_version_change_closes_old_work_but_preserves_withdrawal(self):
        p = self.p
        running = self.trial()
        p.now = running["start"] + DAY
        unsent = p.execute(self.new[0])
        with patch.dict(developer.RULES,sample="future"):
            p.restart()
            self.assertTrue(all(group["archived"] for group in p.projects(p.owner)))
            self.assertEqual(p.member(self.new[0])["developer"]["state"],"closed")
            self.assertEqual(p.study(1)["status"],"withdrawn")
            with self.assertRaises(store.Conflict):
                p.send(self.new[0],"developer_result",receipt=unsent)
            p.send(self.new[0],"withdraw")
            self.assertEqual(p.projects(self.new[0]),[])
            p.send(p.owner,"invite",approved=True,email=self.new[0].email,
                   label="Other project",kind="general",brief="Separate community question.")
            p.send(self.new[0],"join",consent=True)
            self.assertEqual(p.member(self.new[0])["state"],"active")

    def test_changed_receipt_cannot_survive_a_reread(self):
        p = self.p
        running = self.trial()
        p.exercise(running["start"],self.new,[57057]*6,self.new[:5])
        old = p.study(1)
        self.assertEqual(old["status"],"review")
        # Simulate a damaged local workspace, with the previous digest still present.
        with store.database(p.path,write=True) as db:
            self.assertEqual(studies.tick(db,p.now),1)
            db.execute("""UPDATE org_developer_receipts SET envelope=json_set(envelope,'$.at',1)
                          WHERE member=(SELECT max(member) FROM org_developer_receipts)""")
        p.restart()
        revised = p.study(1)
        self.assertEqual(revised["status"],"withdrawn")
        self.assertFalse(revised["receipt"] or revised["verified"])
        self.assertNotIn("developer",revised)

    def test_zero_real_builders_give_no_retention_denominator(self):
        p = self.p
        p.enroll(self.old)
        p.exercise(p.now,self.old,[5700]*6,[])
        receipt = self.measure()
        self.assertEqual((receipt["denominator"],receipt["numerator"],receipt["attempts"]),(0,0,6))
        self.assertIsNone(receipt["value"])
        self.assertEqual(receipt["status"],"inconclusive")

    def test_predeclared_minimum_and_independent_review(self):
        p = self.p
        base = self.control()
        p.approved_brief()
        target = p.enroll(self.new,pilot.GUIDE,base)
        for changes in (dict(metric="return_7d"),dict(source="owner"),dict(source="simulation"),
                        dict(artifact="unapproved-guide"),dict(minimum=6)):
            with self.assertRaises(ValueError):
                self.propose(target,**changes)
        with self.assertRaises(store.Conflict):
            self.propose(target,actor="rpc",artifact=p.artifact)
        row = self.propose(target,actor=pilot.MANAGER,artifact=p.artifact)
        self.assertTrue(row["consequential"])
        self.assertEqual((row["minimum"],row["required_reviews"]),(5,2))
        for actor in ("coordinator",pilot.MANAGER,pilot.AUTHOR):
            with self.assertRaises(store.Conflict):
                self.change("coordinator","start",row,reviewers=[actor,"operations"])
        with self.assertRaisesRegex(ValueError,"distinct reviewers"):
            self.change("coordinator","start",row,reviewers=["operations","operations"])
        p.now += DAY
        self.assertEqual(p.study(1)["status"],"inconclusive")
        self.assertNotIn("challenge",p.member(self.new[0])["developer"])
        with self.assertRaises(store.Conflict):
            self.change("coordinator","start",row,reviewers=["auxpow","operations"])

    def test_missing_first_attempt_prevents_verification_even_at_five_returns(self):
        p = self.p
        running = self.trial()
        p.exercise(running["start"],self.new[:5],[57057]*5,self.new[:5])
        report = p.study(1)
        self.assertEqual(report["observed"]["missing"],1)
        self.assertEqual(report["status"],"inconclusive")
        self.assertFalse(report["verified"] or report["shared"])
        self.assertIn("Every consenting participant",report["reason"])

    def test_higher_return_rate_from_fewer_builders_fails_and_window_must_close(self):
        p = self.p
        running = self.trial(builds=6)
        p.exercise(running["start"],self.new,[57057]*5+[5700],self.new[:5])
        p.now -= 1
        early = p.study(1)
        self.assertEqual(early["status"],"running")
        self.assertFalse(early["receipt"] or early["verified"])
        self.assertIsNone(early["meets_threshold"])
        p.now += 1
        final = p.study(1)
        self.assertGreater(final["change_pp"],60)
        self.assertTrue(final["completion_regressed"])
        self.assertFalse(final["meets_threshold"])
        for actor in final["assigned_reviewers"]:
            final = self.change(actor,"review",final,receipt=final["receipt"],decision="verify",
                                reason="Checked both rates.",evidence_ref="check-"+actor)
        with self.assertRaises(store.Conflict):
            self.change("coordinator","decide",final,decision="adopt",share=True,
                        lesson="More repeat diagnoses.",reason="Ignored the build decline.")

    def test_smaller_group_cannot_hide_a_loss_of_builders(self):
        p = self.p
        running = self.trial(builds=6,members=self.new[:5])
        p.exercise(running["start"],self.new[:5],[57057]*5,self.new[:5])
        result = p.study(1)
        self.assertTrue(result["completion_regressed"])
        self.assertFalse(result["meets_threshold"])

    def test_approval_withdrawal_invalidates_pending_worker_decision(self):
        p = self.p
        running = self.trial()
        p.exercise(running["start"],self.new,[57057]*6,self.new[:5])
        final = p.study(1)
        for actor in final["assigned_reviewers"]:
            self.assertFalse(final["verified"])
            final = self.change(actor,"review",final,receipt=final["receipt"],decision="verify",
                                reason="Checked the exercise.",evidence_ref="check-"+actor)
        self.assertTrue(final["verified"])
        with store.database(p.path) as db:
            context = dict(you=dict(id="coordinator"),messages=[])
            org_experiments.offer(db,store.member(db,"coordinator"),p.now,context,dict(properties={}))
            self.assertEqual(context["experiments"]["task"]["step"],"decide")
        p.send(self.old[0],"withdraw")
        p.restart()
        with store.database(p.path) as db:
            self.assertFalse(org_experiments.current(db,p.now,context))
            self.assertNotIn("developer",cloud_learning._study(studies.get(db,p.now,1),db))
            self.assertEqual(studies.lessons(db,p.now),[])

    def test_aster_adopts_then_rejects_a_failed_independent_repeat(self):
        summary = pilot.run(self.folder)
        self.assertEqual(summary["local_executions"],52)
        self.assertEqual(summary["baseline"]["denominator"],5)
        self.assertEqual([d["actor"] for d in summary["decisions"]],["coordinator","coordinator"])
        first, repeat = summary["trial"], summary["repeat"]
        for case, n, choice in ((first,5,"adopt"),(repeat,1,"reject")):
            self.assertTrue(case["verified"] and case["shared"])
            self.assertEqual(case["decision"],choice)
            self.assertEqual(case["observed"],dict(numerator=n,denominator=6,missing=0))
            self.assertEqual(len(set(case["reviewers_checked"])),2)
            self.assertTrue(set(case["reviewers_checked"]).isdisjoint(
                {"coordinator",pilot.AUTHOR,pilot.MANAGER,"community-spanish"}))
        self.assertEqual(repeat["reused_from"],first["id"])
        self.assertEqual(summary["prior_lesson"]["lesson"],first["lesson"])
        self.assertEqual(summary["retired_after_repeat"],[first["id"]])
        self.assertEqual([r["id"] for r in summary["recommendations_after_repeat"]],[repeat["id"]])
        self.assertEqual(summary["after_withdrawal"],["withdrawn","withdrawn"])
        directory = Path(summary["output"])
        self.assertEqual(json.loads((directory/"summary.json").read_text()),summary)
        self.assertEqual(len(list(directory.glob("*.pyz"))),18)
        self.assertEqual(len((directory/"synthetic-runs.jsonl").read_text().splitlines()),26)
