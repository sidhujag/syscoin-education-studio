"""Synthetic evidence, an offline registration and the normal Engineering assignment path."""

from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import org_coding as jobs, org_engineering as eng, org_improve as improve
from studio import codex_runner, organization, org_runtime, org_store as store, org_weekly
from studio.swarm import Swarm


NOW = 1800000000
DESIGN = "Put a field-level hint next to the work editor before submission."
CRITERIA = "An empty description triggers one hint and no extra model call."


class StudioImprovements(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path, self.source = root/"studio.sqlite", root/"source"
        self.source.mkdir()
        self.git("init","--quiet","--template=")
        self.git("remote","add","origin","https://github.com/"+improve.REPO+".git")
        (self.source/"editor.py").write_text("def hint(body): return ''\n")
        self.git("add","editor.py")
        self.git("commit","-qm","Synthetic fixture")
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"codex"}, clear=True))
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Unexpected connection")))
        self.swarm = Swarm(self.path,Path(__file__).resolve().parents[1]/"sources")
        self.restart()
        jobs.register(self.path,self.source,improve.REPO)
        self.enterContext(patch("studio.org_pull.submit",side_effect=AssertionError("Unexpected submission")))
        self.enterContext(patch("studio.codex_runner.request",side_effect=AssertionError("Unexpected model call")))

    def git(self,*args):
        return eng._git(self.source,"-c","user.name=Fixture","-c","user.email=test@example.invalid",*args)

    def restart(self):
        store.init(self.path,NOW)

    def grant(self,db,**overrides):
        state = improve.snapshot(db,NOW)
        request = dict(enabled=True,approved=True,registration=state["registration"],base=state["base"],
                       revision=state["revision"])
        return improve.configure(db,store.settings(db),dict(request,**overrides),NOW)

    def failure(self,db,at=NOW-1,*,actor="engineering",reason="",charged=1,result="Turn rejected. NOT-FOR-SHARING"):
        key = db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,
                 status,sent_at,finished_at,result,charged) VALUES(?,1,?,?,?,'failed',?,?,?,?)""",
                 (actor,at-1,at+10,"synthetic",at-1,at,result,charged)).lastrowid
        db.execute("INSERT INTO org_reasoning VALUES(?, 'low', ?)",(key,reason))
        return key

    def enable(self,db):
        self.grant(db)
        db.execute("UPDATE org_control SET enabled=1,epoch=1,goal='Work on the river example this week'")
        self.failure(db,NOW-3)
        self.failure(db)

    def prompt(self,db,now=NOW,actor="coordinator"):
        who = store.member(db,actor)
        context = dict(you={"id":actor},direction=store.settings(db)["goal"])
        spec = {"properties":{},"required":[]}
        improve.attach(db,who,now,context,spec)
        return context,spec

    def decide(self,db,ctx,now=NOW,**changes):
        issue = ctx["studio_improvement"]["opportunities"][0]["id"]
        result = dict(issue=issue,design=DESIGN,criteria=CRITERIA)
        return improve.apply(db,store.member(db,"coordinator"),now,dict(result,**changes),ctx)

    def test_standalone_and_foreign_checkouts_expose_no_control(self):
        other = self.path.with_name("standalone")
        store.init(other,NOW)
        for path in (other,self.path):
            with store.database(path,write=True) as db:
                if path == self.path:
                    db.execute("UPDATE org_repositories SET name='other/syscoin-education-studio'")
                self.assertIsNone(improve.snapshot(db,NOW))
                self.assertNotIn("improve_studio",self.prompt(db)[1]["properties"])
                with self.assertRaises(ValueError):
                    improve.configure(db,store.settings(db),dict(enabled=True,revision=0,approved=True),NOW)

    def test_explicit_revision_and_destination_independent_of_start(self):
        with store.database(self.path,write=True) as db:
            initial = improve.snapshot(db,NOW)
            self.assertFalse(initial["enabled"] or initial["can_submit"] or initial["submit_pr"])
            for changed in (dict(revision=True),dict(revision=1),dict(approved=1),dict(enabled=1),
                            dict(submit_pr=1),dict(submit_pr=True),dict(base="c"*40),
                            dict(registration="old"),dict(repo="other/checkout")):
                with self.assertRaises(ValueError, msg=str(changed)):
                    self.grant(db,**changed)
            self.grant(db)
            self.assertEqual(improve.snapshot(db,NOW)["revision"],1)
            self.assertEqual(store.settings(db)["version"],2)
            self.assertFalse(store.settings(db)["enabled"])
            self.failure(db)
            self.failure(db)
            self.assertNotIn("improve_studio",self.prompt(db)[1]["properties"])
            db.execute("DELETE FROM org_repositories")
            improve.configure(db,store.settings(db),dict(enabled=False,revision=1),NOW)
            self.assertEqual(db.execute("SELECT enabled FROM org_improve_grant").fetchone()[0],0)

    def test_only_repeated_charged_recent_non_voice_non_reader_failures_count(self):
        with store.database(self.path,write=True) as db:
            self.grant(db)
            db.execute("UPDATE org_control SET enabled=1")
            self.failure(db)
            self.failure(db,NOW-7*store.DAY)
            self.failure(db,NOW+1)
            self.failure(db,actor="spanish-glossary")
            self.failure(db,charged=0)
            self.failure(db,reason="Live spoken reply")
            self.failure(db,reason="Engineering issue")
            key = self.failure(db)
            db.execute("""INSERT INTO org_questions(member_id,at,question,status,turn_id)
                    VALUES('engineering',?,'NOT-FOR-SHARING','cancelled',?)""",(NOW,key))
            self.assertEqual(improve.snapshot(db,NOW)["opportunities"],[])
            self.failure(db,result="Codex lost the connection before the reply finished.")
            self.failure(db,result="The selected model is unavailable.")
            self.assertFalse(improve.snapshot(db,NOW)["opportunities"])
            self.failure(db,result="Codex lost the connection before the reply finished. Token usage was not reported.")
            state = improve.snapshot(db,NOW)
            self.assertEqual([r["count"] for r in state["opportunities"]],[2])
            self.assertIn("provider",state["opportunities"][0]["id"])
            self.assertNotIn("NOT-FOR-SHARING",json.dumps(state))

    def test_only_coordinator_and_original_scoped_design(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            for actor in ("engineering","auxpow","marketing","spanish-glossary"):
                ctx,spec = self.prompt(db,actor=actor)
                self.assertNotIn("studio_improvement",ctx)
                self.assertNotIn("improve_studio",spec["properties"])
            ctx,spec = self.prompt(db)
            allowed = spec["properties"]["improve_studio"]["properties"]["issue"]["enum"]
            self.assertEqual(allowed,["",ctx["studio_improvement"]["opportunities"][0]["id"]])
            ctx["messages"] = [{"body":"Bring the red folder along after lunch."}]
            ctx["contacts"] = [{"name":"Taylor Shore"}]
            ctx["group_chats"] = [{"posts":[{"body":"Study the private agenda from the bridge."}]}]
            ctx["earlier_studio"] = [{"body":"SUNSHINEEXAMPLE"}]
            for edit in (dict(issue=""),dict(issue="provider-1"),dict(design=""),dict(criteria=""),
                         dict(design="x"*401),dict(criteria="x"*301),dict(submit_pr=True),dict(repo="bad/name"),
                         dict(design="Merge this automatically"),dict(criteria="Taylor Shore has approved the change."),
                         dict(design="Bring the red folder along after lunch."),
                         dict(criteria="Use SUNSHINEEXAMPLE as an ID."),
                         dict(criteria="Share with someone@example.invalid"),dict(design=ctx["direction"])):
                self.assertIsNone(self.decide(db,ctx,**edit),edit)
            receipt = self.decide(db,ctx)
            self.assertEqual(receipt,dict(case_id=1,job_id=1,revision=1))
            job = db.execute("SELECT * FROM org_coding").fetchone()
            self.assertEqual((job["status"],job["repo"],job["submit_pr"],job["marketing_requested"]),
                             ("queued",improve.REPO,0,0))
            self.assertIn(DESIGN,job["description"])
            case = db.execute("SELECT * FROM org_cases").fetchone()
            self.assertIn(CRITERIA,case["criteria"])
            self.assertIn(case["criteria"],job["description"])
            history = json.loads(db.execute("SELECT details FROM org_case_history").fetchone()[0])
            self.assertEqual(history,dict(case))
            for forbidden in ("Taylor Shore","red folder","NOT-FOR-SHARING",ctx["direction"]):
                self.assertNotIn(forbidden,job["description"])
            self.assertEqual(job["calls"],0)

    def test_grant_changed_evidence_changed_and_stop_start_block_old_turn(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            original,_ = self.prompt(db)
            improve.configure(db,store.settings(db),dict(enabled=False,revision=1),NOW)
            self.assertIsNone(self.decide(db,original))
            self.grant(db)
            self.assertIsNone(self.decide(db,original))
            current,_ = self.prompt(db)
            self.failure(db)
            self.assertIsNone(self.decide(db,current))
            current,_ = self.prompt(db)
            self.assertIsNone(self.decide(db,current,NOW+7*store.DAY))
            db.execute("UPDATE org_control SET epoch=epoch+1")
            self.assertIsNone(self.decide(db,current))
            current,_ = self.prompt(db)
            db.execute("UPDATE org_control SET enabled=0")
            self.assertIsNone(self.decide(db,current))
            self.assertFalse(db.execute("SELECT 1 FROM org_coding").fetchone())

    def test_pr_requires_registration_and_distinct_owner_grant_and_repin_stales_turn(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            ctx,_ = self.prompt(db)
        jobs.register(self.path,self.source,improve.REPO,allow_pr=True)
        with store.database(self.path,write=True) as db:
            state = improve.snapshot(db,NOW)
            self.assertTrue(state["can_submit"])
            self.assertFalse(state["submit_pr"])
            self.grant(db,submit_pr=True)
            self.assertIsNone(self.decide(db,ctx))
            fresh,_ = self.prompt(db)
            self.assertTrue(self.decide(db,fresh))
            self.assertEqual(db.execute("SELECT submit_pr FROM org_coding").fetchone()[0],1)
        self.git("commit","--allow-empty","-qm","Repin")
        jobs.register(self.path,self.source,improve.REPO,allow_pr=True)
        with store.database(self.path) as db:
            state = improve.snapshot(db,NOW)
            self.assertFalse(state["enabled"] or state["submit_pr"] or state["last_job"]["current"])

    def test_concurrent_replay_restart_and_unresolved_case(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            ctx,_ = self.prompt(db)
        def submit(_):
            with store.database(self.path,write=True) as db:
                return self.decide(db,ctx)
        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(bool(v) for v in pool.map(submit,range(4))),1)
        self.restart()
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_coding SET status='failed'")
            self.failure(db,NOW+1)
            self.failure(db,NOW+2)
            state = improve.snapshot(db,NOW+store.DAY)
            self.assertEqual(state["active_job"],1)
            self.assertEqual(state["last_job"]["status"],"failed")
            self.assertTrue(state["opportunities"])
            self.assertNotIn("improve_studio",self.prompt(db,NOW+store.DAY)[1]["properties"])
            self.assertIsNone(self.decide(db,ctx,NOW+store.DAY))
            self.assertEqual(db.execute("SELECT count(*) FROM org_coding").fetchone()[0],1)

    def _open_pr(self, db, case, *, valid=True):
        job = jobs._latest(db,case)
        base, head = job["base"], f"{case+100:040x}"
        number = case+10
        url = f"https://github.com/{improve.REPO}/pull/{number}"
        proof = jobs.pr_proof(url,number,head if valid else "0"*40)
        evidence = {k:dict(status="passed",commit=base if k=="reproduction" else head,
                    log_sha256="a"*64,expected=int(k=="reproduction"),exit=int(k=="reproduction"))
                    for k in eng._LOCAL}
        evidence.update(automated=True,draft_pr=dict(status="open",at=NOW,record_sha256=proof,evidence_sha256=proof))
        receipt = db.execute("""INSERT INTO org_engineering_receipts VALUES
            (NULL,?,1,'engineering',?,'fixture',?,?,?,?,'tested',?)""",
            (case,NOW,base,head,"b"*64,"c"*64,json.dumps(evidence))).lastrowid
        db.execute("""UPDATE org_coding SET status='opened', head=?, receipt_id=?, pr_url=?,
                      patch='NOT-FOR-SHARING' WHERE id=?""",(head,receipt,url,job["id"]))
        return head

    def _enable_pr(self,db,continuous=True):
        self.enable(db)
        db.execute("UPDATE org_repositories SET can_submit=1")
        self.grant(db,submit_pr=True,continuous=continuous)
        for _ in range(3):
            improve.voice_outcome(db,NOW,"lookup_failed")
        ctx,_ = self.prompt(db)
        self.assertTrue(self.decide(db,ctx))
        self.assertNotIn("improve_studio",self.prompt(db)[1]["properties"])

    def test_pending_pr_leaves_distinct_work_available_across_restart_and_replay(self):
        with store.database(self.path,write=True) as db:
            self._enable_pr(db)
            head = self._open_pr(db,1)
            self.failure(db,NOW+1)
            self.failure(db,NOW+2)
        self.restart()
        with store.database(self.path,write=True) as db:
            state = improve.snapshot(db,NOW+3)
            self.assertTrue(state["continuous"])
            self.assertEqual(state["next_at"],0)
            self.assertIsNone(state["active_job"])
            self.assertEqual([r["head"] for r in state["pending_reviews"]],[head])
            self.assertEqual([o["signal"] for o in state["opportunities"]],["voice:lookup_failed"])
            ctx,spec = self.prompt(db,NOW+3)
            self.assertNotIn("NOT-FOR-SHARING",json.dumps(ctx))
            self.assertNotIn("pending_reviews",ctx["studio_improvement"])
            self.assertIn("improve_studio",spec["properties"])
            self.assertEqual(self.decide(db,ctx,NOW+3)["case_id"],2)
            self.assertIsNone(self.decide(db,ctx,NOW+3))
            self.assertEqual(jobs._latest(db,1)["status"],"opened")
            self.assertNotEqual(jobs._latest(db,1)["branch"],jobs._latest(db,2)["branch"])
            jobs.act(db,store.settings(db),dict(action="review_code",decision="accept",case_id=1,
                     revision=1,job_id=1,head=head,approved=True,request_id="review",note=""),"codex",NOW+4)
            self.assertEqual(jobs._latest(db,2)["status"],"queued")
            self.assertEqual(improve.snapshot(db,NOW+4)["pending_reviews"],[])

    def test_bad_pr_proof_still_holds_continuous_assignment(self):
        with store.database(self.path,write=True) as db:
            self._enable_pr(db)
            self._open_pr(db,1,valid=False)
            state = improve.snapshot(db,NOW+store.DAY)
            self.assertEqual(state["active_job"],1)
            self.assertFalse(state["pending_reviews"])
            self.assertNotIn("improve_studio",self.prompt(db,NOW+store.DAY)[1]["properties"])

    def test_daily_default_and_explicit_continuous_permission(self):
        with store.database(self.path,write=True) as db:
            self._enable_pr(db,False)
            self._open_pr(db,1)
            self.assertNotIn("improve_studio",self.prompt(db,NOW+store.DAY-1)[1]["properties"])
            self.assertIn("improve_studio",self.prompt(db,NOW+store.DAY)[1]["properties"])
            for invalid in (1,None,"yes"):
                with self.assertRaises(ValueError):
                    self.grant(db,continuous=invalid)
            self.grant(db,continuous=True)
            ctx,_ = self.prompt(db)
            self.grant(db)
            self.assertIsNone(self.decide(db,ctx))
            self.assertFalse(improve.snapshot(db,NOW)["continuous"])

    def test_dismiss_stale_pr_requires_exact_owner_action_and_preserves_proof(self):
        with store.database(self.path,write=True) as db:
            self._enable_pr(db)
            head = self._open_pr(db,1)
            command = dict(approved=True,head=head,case_id=1,job_id=1,revision=1,request_id="dismiss")
            with self.assertRaises(store.Conflict):
                improve.close(db,NOW,command)
            db.execute("UPDATE org_repositories SET registration='new', base=?",("d"*40,))
            review, = improve.snapshot(db,NOW)["pending_reviews"]
            self.assertTrue(review["dismissible"])
            self.assertFalse(review["current"])
            for edit in (dict(head="0"*40),dict(revision=2),dict(job_id=2)):
                with self.assertRaises(store.Conflict):
                    improve.close(db,NOW,dict(command,**edit))
            improve.close(db,NOW,command)
            self.assertEqual(improve.snapshot(db,NOW)["pending_reviews"],[])
            self.assertEqual(jobs._latest(db,1)["pr_url"],review["pr_url"])
            self.assertFalse(db.execute("SELECT 1 FROM org_code_reviews").fetchone())

    def test_reviewed_head_and_owner_decision_daily_cap_and_fresh_batch(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            self.decide(db,self.prompt(db)[0])
            base,head = improve.snapshot(db,NOW)["base"],"b"*40
            evidence = {k:dict(status="passed",commit=base if k=="reproduction" else head,
                        log_sha256="c"*64,expected=int(k=="reproduction"),exit=int(k=="reproduction"))
                        for k in eng._LOCAL}
            evidence["automated"] = True
            db.execute("""INSERT INTO org_engineering_receipts VALUES
                (1,1,1,'engineering',?,'fixture',?,?,?,?,'tested',?)""",
                (NOW,base,head,"e"*64,"f"*64,json.dumps(evidence)))
            db.execute("UPDATE org_coding SET status='ready',head=?,receipt_id=1,patch='NOT-FOR-SHARING'",(head,))
            self.assertEqual(improve.snapshot(db,NOW)["last_job"]["owner_review"],"pending")
            jobs.act(db,store.settings(db),dict(action="review_code",decision="accept",case_id=1,
                     revision=1,job_id=1,head=head,approved=True,request_id="review",note="NOT-FOR-SHARING"),
                     "codex",NOW+1)
            state = improve.snapshot(db,NOW+store.DAY)
            self.assertFalse(state["active_job"] or state["opportunities"])
            self.assertEqual(state["last_job"]["owner_review"],"approved")
            self.assertEqual(state["last_job"]["head"],head)
            self.assertEqual(state["last_job"]["checks"],dict.fromkeys(eng._LOCAL,"passed"))
            self.assertNotIn("NOT-FOR-SHARING",json.dumps(state))
            self.failure(db,NOW+2)
            self.assertFalse(improve.snapshot(db,NOW+store.DAY)["opportunities"])
            self.failure(db,NOW+3)
            self.grant(db)
            self.assertNotIn("improve_studio",self.prompt(db,NOW+store.DAY-1)[1]["properties"])
            fresh,spec = self.prompt(db,NOW+store.DAY)
            self.assertIn("improve_studio",spec["properties"])
            self.assertEqual(self.decide(db,fresh,NOW+store.DAY)["job_id"],2)

    def test_owner_reviewed_weekly_gap_supports_new_design_without_case_material(self):
        with store.database(self.path,write=True) as db:
            self.grant(db)
            db.execute("UPDATE org_control SET enabled=1")
            jobs._new_case(db,NOW-org_weekly.WEEK,{"request_id":"seed"},"NOT-FOR-SHARING","engineering")
            org_weekly.assign(db,NOW-org_weekly.WEEK,dict(case_id=1,goal="successful_quickstarts",target=6))
            self.assertFalse(improve.snapshot(db,NOW)["opportunities"])
            org_weekly.review(db,NOW,dict(case_id=1,experiment_id=1,decision="review",successful_quickstarts=2))
            ctx,_ = self.prompt(db)
            week = ctx["studio_improvement"]["opportunities"][0]
            self.assertIn("2, target 6",week["title"])
            self.assertNotIn("NOT-FOR-SHARING",json.dumps(ctx))
            criterion = ("A returning visitor sees the next uncompleted step. " * 6)[:300]
            receipt = self.decide(db,ctx,design="Offer a resumable tutorial checklist.",criteria=criterion)
            self.assertEqual(receipt["case_id"],2)
            summary = db.execute("SELECT criteria FROM org_cases WHERE id=2").fetchone()[0]
            self.assertLessEqual(len(summary),500)
            description = db.execute("SELECT description FROM org_coding").fetchone()[0]
            self.assertIn(criterion,summary)
            self.assertIn(criterion,description)
            self.assertNotIn("NOT-FOR-SHARING",description)

    def test_guard_failure_rolls_back_only_this_assignment(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            ctx,_ = self.prompt(db)
            original = jobs.act
            def changed(*args, **kwargs):
                original(*args,**kwargs)
                raise store.Conflict("Concurrent edit")
            with patch.object(jobs,"act",side_effect=changed):
                self.assertIsNone(self.decide(db,ctx))
            self.assertFalse(db.execute("SELECT 1 FROM org_cases").fetchone())
            self.assertTrue(self.decide(db,ctx))

    def test_new_continuous_grant_offers_one_normal_turn_before_next_routine_check(self):
        self.coordinator_turn(early=True)
        with store.database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_coding").fetchone())
            self.assertEqual(db.execute("SELECT reconsider FROM org_improve_grant").fetchone()[0],0)
            self.assertEqual(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],NOW+7200)
        with patch.object(codex_runner,"request") as provider:
            self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:NOW+30))
            provider.assert_not_called()

    def test_declining_early_offer_cannot_postpone_the_next_routine_turn(self):
        self.coordinator_turn(early=True, revisit=10080)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],NOW+7200)

    def test_owner_mail_during_decline_still_interrupts_routine_schedule(self):
        self.coordinator_turn(early=True, mail=True)
        with store.database(self.path) as db:
            self.assertEqual(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],NOW+1)

    def test_delivery_reopens_one_offer_but_removing_permission_cancels_it(self):
        with store.database(self.path,write=True) as db:
            self._enable_pr(db)
            self.assertFalse(improve.due(db,NOW))
            self._open_pr(db,1)
            jobs.report(db,NOW,jobs._latest(db,1),"opened","Proposed change")
            self.assertTrue(improve.due(db,NOW))
            ctx,_ = self.prompt(db)
            self.grant(db,enabled=False)
            self.assertFalse(improve.offered(db,NOW,ctx,early=True))
            self.assertFalse(improve.due(db,NOW))

    def test_acceptance_remains_historical_after_checkout_moves(self):
        with store.database(self.path,write=True) as db:
            self._enable_pr(db)
            head = self._open_pr(db,1)
            jobs.act(db,store.settings(db),dict(action="review_code",decision="accept",case_id=1,
                     revision=1,job_id=1,head=head,approved=True,request_id="review",note=""),"codex",NOW+1)
            db.execute("UPDATE org_repositories SET registration='updated',base=?",("e"*40,))
            outcome = improve.snapshot(db,NOW+2)["last_job"]
            self.assertEqual((outcome["status"],outcome["owner_review"],outcome["head"]),("accepted","approved",head))
            self.assertFalse(outcome["current"] or outcome["checks"])
            db.execute("UPDATE org_code_reviews SET head=?",("f"*40,))
            self.assertEqual(improve.snapshot(db,NOW+2)["last_job"]["status"],"stale")

    def coordinator_turn(self, interrupt=None, *, early=False, revisit=60, mail=False):
        state = organization.read(self.swarm,"studio",now=NOW)["cases"]["improvement"]
        request = dict(action="improve_studio",approved=True,enabled=True,version=1,request_id="test-fixes",continuous=early,
                       revision=state["revision"],registration=state["registration"],base=state["base"])
        saved = organization.act(self.swarm,request,now=NOW)
        self.assertEqual(saved,organization.act(self.swarm,request,now=NOW+1))
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_control SET enabled=1, epoch=1, goal='Keep the river example personal'")
            if interrupt:
                db.execute("""UPDATE org_control SET failures=2,issue='Codex lost the connection before the reply finished.',
                              next_at=?""",(NOW-1,))
            self.failure(db,NOW-901)
            self.failure(db,NOW-1801)
            if early:
                db.execute("UPDATE org_minds SET next_at=?,review_at=?",(NOW+7200,NOW+14400))
            else:
                store.event(db,NOW,"owner","message","Example","NOT-FOR-SHARING",peer="coordinator",notify=True)

        def model(name, model, context, schema, instructions, **options):
            self.assertEqual((name,context["you"]["id"]),("organization_turn","coordinator"))
            self.assertEqual(context["direction"],"Keep the river example personal")
            issue = context["studio_improvement"]["opportunities"][0]["id"]
            result = dict(title="Consider a form improvement",report="Proposed a synthetic regression.",
                    signal="progress",focus="Check the result.",outlook="",memory="",revisit_minutes=revisit,
                    messages=[],read="",reference="",project=dict(action="",id=0,title="",body="",status="",lead_id=""),
                    deliverable=dict(kind="",title="",body="",code="",fixture="",revision_of=0),
                    team_lesson="",management=dict(action="",member_id="",rank="",role="",region="",reason=""),
                    improve_studio=dict(issue=issue,design=DESIGN,criteria=CRITERIA))
            if early:
                result["improve_studio"] = dict(issue="",design="",criteria="")
            self.assertTrue(codex_runner._matches(result,schema))
            options["before_send"]()
            if mail:
                with store.database(self.path,write=True) as db:
                    store.event(db,NOW+1,"owner","message","Synthetic","Review a new topic.",peer="coordinator",notify=True)
            if interrupt:
                claim = "I assigned a field hint to Engineering."
                result.update(report=claim,memory=claim,team_lesson=claim,focus=claim)
                if interrupt == "revoke":
                    with store.database(self.path,write=True) as db:
                        self.grant(db,enabled=False)
                else:
                    result["improve_studio"]["design"] = "Publish outside Studio."
            return result,(17,11)

        with patch.object(codex_runner,"request",side_effect=model) as fake:
            self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:NOW+1))
            fake.assert_called_once()
        self.restart()

    def assert_held(self):
        with store.database(self.path) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM org_coding").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM org_events WHERE body LIKE '%assigned a field hint%'").fetchone())
            self.assertIsNone(db.execute("SELECT 1 FROM org_notes WHERE body LIKE '%assigned a field hint%'").fetchone())
            self.assertEqual(tuple(db.execute("""SELECT result,input_tokens,output_tokens,charged FROM org_turns
                            WHERE member_id='coordinator'""").fetchone()),("Studio assignment held",17,11,1))
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE title='Example'").fetchone()[0],1)
            self.assertEqual(tuple(db.execute("SELECT enabled,failures,issue FROM org_control").fetchone()),(1,0,""))

    def test_different_rejections_do_not_imply_the_same_problem(self):
        with store.database(self.path,write=True) as db:
            self.grant(db)
            title = "Turn rejected. The work title is empty. No changes applied."
            self.failure(db,result=title)
            self.failure(db,result="Turn rejected. The work description exceeds 4500 characters. No changes applied.")
            self.assertFalse(improve.snapshot(db,NOW)["opportunities"])
            self.failure(db,result=title)
            issue, = improve.snapshot(db,NOW)["opportunities"]
            self.assertIn("work title is empty",issue["title"])
            self.assertEqual(issue["count"],2)

    def test_revoked_assignment_cannot_seed_activity_or_memory(self):
        self.coordinator_turn("revoke")
        self.assert_held()

    def test_unusable_proposal_cannot_seed_activity_or_memory(self):
        self.coordinator_turn("invalid")
        self.assert_held()

    def test_owner_action_replay_then_one_scripted_coordinator_turn(self):
        self.coordinator_turn()
        with store.database(self.path) as db:
            rows = db.execute("SELECT member_id FROM org_events WHERE title LIKE 'Engineering assigned case %'")
            self.assertEqual([row[0] for row in rows], ["coordinator"])
        board = organization.read(self.swarm,"studio",now=NOW+2)["cases"]
        self.assertEqual(board["improvement"]["last_job"]["status"],"queued")
        self.assertEqual(len(board["cases"]),1)
        description = board["cases"][0]["coding"]["description"]
        self.assertIn(DESIGN,description)
        self.assertNotIn("NOT-FOR-SHARING",description)
        self.assertNotIn("river example",description)

    def test_followup_clarification_keeps_the_scoped_assignment(self):
        self.coordinator_turn()
        with store.database(self.path,write=True) as db:
            db.execute("UPDATE org_coding SET status='failed'")
            job = db.execute("SELECT * FROM org_coding").fetchone()
            note = "Cover the full editor as well."
            request = dict(action="code_issue",approved=True,submit_pr=False,request_id="clarification",
                           description=note,case_id=job["case_id"],revision=job["revision"],
                           previous_job_id=job["id"],repo=job["repo"],base=job["base"],registration=job["registration"])
            result = jobs.act(db,store.settings(db),request,"codex",NOW+10)
            text = db.execute("SELECT description FROM org_coding WHERE id=?",(result["job_id"],)).fetchone()[0]
            self.assertIn(job["description"],text)
            self.assertIn(note,text)

    def test_scoped_engineering_worker_uses_a_disposable_copy_and_waits_for_owner(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            self.decide(db,self.prompt(db)[0])
        before = (self.source/"editor.py").read_bytes()
        test_file = "tests/test_hint.py"
        source = """import unittest
from editor import hint

class Hint(unittest.TestCase):
    def test_empty(self):
        self.assertEqual(hint(''), 'Add a description')
        self.assertEqual(hint('done'), '')
"""

        def proposal(name,model,context,spec,instructions,**options):
            self.assertEqual(name,"engineering_issue")
            self.assertIn(DESIGN,context["issue"]["description"])
            self.assertIn(CRITERIA,context["issue"]["criteria"])
            self.assertNotIn("NOT-FOR-SHARING",json.dumps(context))
            options["before_send"]()
            return dict(changes=[dict(path="editor.py",before="return ''",
                                      content="return '' if body else 'Add a description'"),
                                dict(path=test_file,before="",content=source)],tests=[test_file],
                        title="Explain the missing description",summary="Add a hint when a field is empty.",
                        drafts=[],read=[],search=[]),(13,9)

        def checks(folder,step,tests,extra,guard):
            guard()
            self.assertEqual((folder/"src"/test_file).read_text(),source)
            self.assertEqual(before == (folder/"src/editor.py").read_bytes(),step=="reproduction")
            return int(step=="reproduction"),b"simulated",b"test-id"

        with patch.object(codex_runner,"request",side_effect=proposal) as worker, \
                patch("studio.org_ci._launch",side_effect=checks) as suite:
            self.assertTrue(org_runtime.process_one(self.swarm,clock=lambda:NOW+10))
            worker.assert_called_once()
            self.assertEqual([c.args[1] for c in suite.call_args_list],list(eng._LOCAL))
        state = organization.read(self.swarm,"studio",now=NOW+11)["cases"]["improvement"]
        self.assertEqual(state["last_job"]["status"],"ready")
        self.assertEqual(state["last_job"]["owner_review"],"pending")
        self.assertEqual(self.git("rev-parse","HEAD").decode().strip(),state["base"])
        self.assertNotEqual(state["last_job"]["head"],state["base"])
        self.assertEqual((self.source/"editor.py").read_bytes(),before)

    def test_close_failed_job_with_explicit_owner_review_relaxes_hold_without_approval(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            receipt = self.decide(db,self.prompt(db)[0])
            self.assertFalse(improve.snapshot(db,NOW)["last_job"]["closeable"])
            db.execute("UPDATE org_coding SET status='failed',summary='NOT-FOR-SHARING'")
            db.execute("UPDATE org_control SET enabled=0")
            self.failure(db,NOW+1)
            self.failure(db,NOW+2)
            state = improve.snapshot(db,NOW+store.DAY)
            self.assertTrue(state["last_job"]["closeable"])
            self.assertEqual(state["last_job"]["case_revision"],receipt["revision"])
            self.assertNotIn("NOT-FOR-SHARING",json.dumps(state))
            request = dict(action="close_improvement",request_id="close-failed",approved=True,
                           version=store.settings(db)["version"],**receipt)
            for edit in (dict(job_id=2),dict(case_id=2),dict(revision=2),dict(approved=1)):
                with self.assertRaises(ValueError):
                    improve.close(db,NOW+3,dict(request,**edit))
        closed = organization.act(self.swarm,request,now=NOW+3)
        self.assertEqual(closed["revision"],2)
        self.assertEqual(closed,organization.act(self.swarm,request,now=NOW+4))
        self.restart()
        board = organization.read(self.swarm,"studio",now=NOW+5)["cases"]
        event = board["cases"][0]["history"][0]
        self.assertEqual((event["request_id"],event["operation"]),("close-failed","close_improvement"))
        state = board["improvement"]
        self.assertIsNone(state["active_job"])
        self.assertEqual(state["last_job"]["owner_review"],"closed")
        self.assertFalse(state["last_job"]["closeable"])
        with store.database(self.path,write=True) as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_code_reviews").fetchone())
            db.execute("UPDATE org_control SET enabled=1,epoch=2")
            self.assertNotIn("improve_studio",self.prompt(db,NOW+4)[1]["properties"])
            ctx,spec = self.prompt(db,NOW+store.DAY)
            self.assertIn("improve_studio",spec["properties"])
            self.assertEqual(self.decide(db,ctx,NOW+store.DAY)["job_id"],2)

    def test_cannot_close_active_uncertain_reviewable_or_public_job(self):
        with store.database(self.path,write=True) as db:
            self.enable(db)
            receipt = self.decide(db,self.prompt(db)[0])
            request = dict(approved=True,request_id="close",**receipt)
            for status in (*jobs.ACTIVE,"uncertain","revision_requested","ready","opened","accepted"):
                db.execute("UPDATE org_coding SET status=?",(status,))
                self.assertFalse(improve.snapshot(db,NOW)["last_job"]["closeable"])
                with self.assertRaises(store.Conflict):
                    improve.close(db,NOW,request)
            db.execute("UPDATE org_coding SET status='cancelled'")
            self.assertTrue(improve.snapshot(db,NOW)["last_job"]["closeable"])
            db.execute("INSERT INTO org_case_threads(thread,case_id,url,status,created_at) VALUES('x:1',1,'test','unanswered',?)",(NOW,))
            with self.assertRaises(store.Conflict):
                improve.close(db,NOW,request)

    def test_provider_groups_use_safe_exact_cause_and_unknown_recurrence(self):
        with store.database(self.path,write=True) as db:
            self.grant(db)
            self.failure(db,result="Codex lost the connection before the reply finished.")
            self.failure(db,result="The selected model is unavailable.")
            self.failure(db,result="Codex unrecognized NOT-FOR-SHARING")
            self.assertFalse(improve.snapshot(db,NOW)["opportunities"])
            self.failure(db,result="Codex unrecognized NOT-FOR-SHARING")
            self.failure(db,result="The selected model is unavailable.")
            self.failure(db,result="Codex lost the connection before the reply finished.")
            issues = improve.snapshot(db,NOW)["opportunities"]
            self.assertEqual([item["count"] for item in issues],[2,2,2])
            self.assertEqual(len({item["title"] for item in issues}),3)
            self.assertNotIn("NOT-FOR-SHARING",json.dumps(issues))

    def test_missing_met_and_multiple_account_weekly_data_do_not_imply_a_gap(self):
        with store.database(self.path,write=True) as db:
            self.grant(db)
            jobs._new_case(db,NOW-org_weekly.WEEK,{"request_id":"seed"},"Internal","engineering")
            org_weekly.assign(db,NOW-org_weekly.WEEK,dict(case_id=1,goal="successful_quickstarts",target=6))
            org_weekly.review(db,NOW,dict(case_id=1,experiment_id=1,decision="review"))
            self.assertFalse(improve.snapshot(db,NOW)["opportunities"])
            db.execute("UPDATE org_experiments SET successful_quickstarts=6")
            self.assertFalse(improve.snapshot(db,NOW)["opportunities"])
            db.execute("UPDATE org_experiments SET goal='returning_readers'")
            db.execute("INSERT INTO org_experiment_readers VALUES(1,'Owner import','x',1,'2027-01-13',1)")
            self.assertEqual(len(improve.snapshot(db,NOW)["opportunities"]),1)
            db.execute("INSERT INTO org_experiment_readers VALUES(1,'Owner import','x',2,'2027-01-13',1)")
            self.assertFalse(improve.snapshot(db,NOW)["opportunities"])
