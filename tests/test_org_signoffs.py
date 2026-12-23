"""Project evidence must survive both a worker restart and a move from older workspace layouts."""
from contextlib import redirect_stdout
from io import StringIO
import json
from unittest import TestCase

from studio import org_brain, org_coding, org_delivery, org_growth, org_projects, org_reviews
from studio import org_routes, org_signoffs, org_store as store
from tests import test_cloud_routes as routes, test_org_decisions as decisions, test_org_projects as projects
from tests import test_org_runtime as runtime, test_org_reviews as reviews, test_storyboard as boards


class Fixtures(TestCase):
    def fixture(self, case):
        item = case()
        self.addCleanup(item.doCleanups)
        item.setUp()
        return item


class IndependentReceipts(Fixtures):
    """The five existing successful paths in Studio-checks/check_evidence.py."""

    def test_legacy_escalation_has_its_own_receipt_even_without_peer_or_work(self):
        case = self.fixture(decisions.Decisions)
        first = case.escalate(draft=True)
        case.f.update("UPDATE org_events SET peer_id=NULL,work_id=NULL WHERE id=?",first["revision"])
        second = case.escalate("marketing")
        case.f.restart()
        self.assertCountEqual([item["id"] for item in case.work()],[first["id"],second["id"]])
        self.assertCountEqual([item["id"] for item in case.inbox()["latest"] if item["kind"]=="decision"],
                              [first["revision"],second["revision"]])
        request = case.payload(first)
        saved = case.answer(request)
        case.f.restart()
        self.assertEqual(case.answer(request),saved)
        self.assertEqual(case.work(),[second])
        self.assertEqual(case.inbox()["unread"],1)

    def test_storyboard_keeps_each_caption_and_source(self):
        case = self.fixture(boards.Board)
        story = boards.lesson()
        story["frames"][1]["source"] = 2
        links = [boards.SOURCE,boards.RELEASE]
        case.save(story,links)
        case.attach()
        store.init(case.swarm.db_path,boards.NOW+10)
        detail = case.details()
        self.assertFalse(detail.get("unconfirmed_work"))
        self.assertEqual(detail["work"]["sources"],links)
        saved = detail["work"]["story"]
        self.assertEqual([frame["source"] for frame in saved["frames"]],[1,2,1])
        self.assertEqual([frame["caption"] for frame in saved["frames"]],
                         [frame["caption"] for frame in story["frames"]])
        self.assertEqual(saved["subtitles"],story["subtitles"])

    def test_coach_and_other_check_keep_their_ids_across_restart(self):
        case = self.fixture(decisions.Coaching)
        case.f.restart()
        messages = [case.mail("Coaching reply",check_in=case.coach),
                    case.mail("Release answer",answering=[case.check],check_in=0)]
        self.assertTrue(case.f.tick(after=5,messages=messages))
        self.assertEqual(dict(case.f.rows("SELECT body,reply_to FROM org_events "
                                        "WHERE member_id='rpc' AND kind='handoff'")),
                         {"Coaching reply":case.coach,"Release answer":case.check})
        case.staff(False)
        case.f.restart()
        self.assertTrue(case.f.tick(after=5))
        case.staff(True)

    def test_explicit_submission_97_survives_unrelated_new_revision_99(self):
        case = self.fixture(projects.ExplicitAttachments)
        with store.database(case.f.path,write=True) as db:
            for index in range(96):
                case.save(db,f"Other draft {index}")
            chosen = case.save(db)
            other = case.save(db,"V6")
            case.start(db)
        case.turn(project=dict(case.update,body="Review Work #97.",attach_work=chosen),
                  deliverable=dict(kind="brief",title="V6",body="Debate.",revision_of=other))
        case.f.restart()
        self.assertEqual(case.f.one("SELECT max(id) FROM org_work")[0],99)
        self.assertEqual(case.details()["work"]["id"],97)
        self.assertFalse(case.details().get("unconfirmed_work"))

    def test_same_turn_work_only_reaches_explicit_recipient(self):
        case = self.fixture(projects.ExplicitAttachments)
        with store.database(case.f.path,write=True) as db:
            case.start(db)
        messages = [dict(runtime.mail(case.peer),attach_work=-1),dict(runtime.mail(case.other),attach_work=0),
                    runtime.mail("community")]
        case.turn(project=dict(case.update,attach_work=0),deliverable=runtime.BRIEF,messages=messages)
        case.f.restart()
        self.assertNotIn("work",case.details())
        with store.database(case.f.path) as db:
            for actor,work in ((case.peer,1),(case.other,None),("community",None)):
                mail,packet,_ = org_delivery.packet(db,actor,now=case.f.now)
                self.assertEqual(mail[0]["work_id"],work)
                self.assertEqual(packet.get("inspect",{}).get("id"),work)


class Signoffs(Fixtures):
    def setUp(self):
        self.case = self.fixture(projects.ExplicitAttachments)
        self.f,self.manager,self.author = self.case.f,self.case.actor,self.case.peer

    def submit(self):
        f = self.f
        f.ask(self.manager,"Start a Spanish onboarding guide.")
        self.assertTrue(f.tick(project=dict(action="create",id=0,title="Spanish onboarding",
            body="Prepare a Spanish guide.",status="active",lead_id=self.author)))
        self.assertTrue(f.tick(after=5,project=dict(self.case.update,body="Review the guide.",attach_work=-1),
                               deliverable=dict(kind="brief",title="V6 discussion",body="V6 article.")))

    def sign(self):
        self.submit()
        self.case.turn(project=dict(self.case.update,body="Guide reviewed.",status="done"))
        self.assertEqual(self.case.details()["status"],"done")
        self.assertEqual(self.case.details()["work"]["id"],1)

    def paired(self, *, reconfirm=False, comparison=False, cents=101):
        from studio import org_research, org_sessions
        from tests import test_org_quality as quality
        f = self.f
        if reconfirm:
            self.sign()
            f.update("DROP TABLE org_attachment_pins")
            f.restart()
            f.ask(self.author, self.case.details()["reconfirmation"]["draft"])
            self.assertTrue(f.tick(after=5,project=dict(self.case.update,attach_work=1)))
            f.restart()
        else:
            self.submit()
        f.swarm.org_cloud_engineering = True
        model = f.swarm.org_api_model
        with store.database(f.path, write=True) as db:
            plan = dict(revision=0,daily=100,model=model,key_revision=1,confirm_spend=True)
            org_sessions.configure(db,f.now,plan,model=model,key_revision=1)
        task = dict(quality.TASK,helpers=0) if comparison else dict(kind="review",cents=cents,helpers=0,
            title="Licensing",brief="Check the license for a different project.",verify="",targets=[])
        self.case.turn(task=task,project=dict(self.case.update,body="Reviewed the guide.",status="done"))
        f.restart()
        self.assertEqual(self.case.details()["status"],"done")
        with store.database(f.path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_sessions").fetchone()[0],
                             int(not comparison and cents<=100))
            self.assertEqual(len(org_research.board(db)),int(comparison))
            for actor in (self.manager,self.author):
                receipt = org_signoffs.receipt(db, org_reviews._proof(db,actor))
                self.assertEqual((receipt["author"],receipt["reviewer"],receipt["work"]),
                                 (self.author,self.manager,1))
                self.assertEqual(receipt["method"],"reconfirmation" if reconfirm else "turn")
        self.assertEqual(self.cli("--dry-run")["counts"]["supported"],2)
        self.assertEqual(self.cli("--dry-run")["counts"]["held"],2 if reconfirm else 0)

    def test_separate_task_rejected_above_cap_does_not_void_signoff(self):
        self.paired()

    def test_separate_task_rejected_above_cap_does_not_void_reconfirmation(self):
        self.paired(reconfirm=True)

    def test_separate_task_accepted_once(self):
        self.paired(cents=20)

    def test_new_research_scope_can_wait_for_review_alongside_a_signoff(self):
        self.paired(comparison=True)

    def test_new_research_scope_can_wait_for_review_alongside_a_reconfirmation(self):
        self.paired(comparison=True,reconfirm=True)

    def rejected_signoff(self, *, order="split", existing=False, cents=20, ordinary=False):
        from studio import cloud_briefing, org_research, org_sessions
        from tests import test_org_quality as quality
        self.sign()
        f=self.f
        f.update("DROP TABLE org_attachment_pins")
        f.restart()
        f.swarm.org_cloud_engineering=True
        model=f.swarm.org_api_model
        with store.database(f.path,write=True) as db:
            plan=dict(revision=0,daily=100,model=model,key_revision=1,confirm_spend=True)
            org_sessions.configure(db,f.now,plan,model=model,key_revision=1)
        task=dict(quality.TASK,helpers=0,cents=cents)
        names=[t["subject"] for t in task["targets"]]
        if existing:
            scope=f.owner_action("research_scope",member_id=self.manager,decision="assign",trial_rule=None,
                title=task["title"],brief=task["brief"],criterion=task["verify"],subjects=names)
            task.update(scope_id=scope["scope_id"],scope_revision=scope["scope_revision"])
        if ordinary:
            task.update(kind="review",verify="",targets=[])
        messages=["Sign off the current guide if possible.","Separately, propose a four-client comparison."]
        if order=="reverse":
            messages.reverse()
        elif order=="combined":
            messages=[" ".join(messages)]
        ids=[]
        for body in messages:
            f.owner_action("message",member_id=self.manager,body=body)
            ids.append(f.one("SELECT max(id) FROM org_events")[0])
        claim="The project is signed and the comparison is running."
        self.assertTrue(f.tick(after=5,task=task,report=claim,memory=claim,team_lesson=claim,
                               project=dict(self.case.update,body="Guide reviewed.",status="done")))
        f.restart()
        self.assertEqual(self.case.details()["reconfirmation"]["stage"],"submit")
        history=cloud_briefing.conversation(f.swarm,"dm:"+self.manager,None)["items"]
        answer,=[m for m in history if m["id"]>ids[-1] and m["member_id"]==self.manager]
        self.assertCountEqual(answer["answers"],ids)
        self.assertIn("Project change not applied",answer["body"])
        self.assertNotIn(claim,answer["body"])
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE body=?",claim))
        with store.database(f.path) as db:
            self.assertEqual(org_sessions.reserved(db,f.now),0)
            self.assertFalse(db.execute("SELECT 1 FROM org_sessions").fetchone())
            self.assertEqual(org_signoffs.report(db)["counts"]["supported"],0)
            self.assertEqual(org_signoffs.report(db)["counts"]["held"],2)
            board=org_research.board(db)
            if existing or cents>100 or ordinary:
                self.assertIn("No task started",answer["body"])
                if not ordinary:
                    self.assertIn("No research proposal was recorded",answer["body"])
                self.assertEqual([v["decision"] for v in board],["assign"] if existing else [])
            else:
                proposal,=board
                self.assertEqual((proposal["decision"],proposal["subjects"]),("propose",names))
                self.assertIn(f"Research scope #{proposal['scope_id']}",answer["body"])
                self.assertIn("No task funds were reserved",answer["body"])

    def test_unconfirmed_signoff_still_records_independent_proposal(self):
        self.rejected_signoff()

    def test_proposal_before_unconfirmed_signoff_survives_restart(self):
        self.rejected_signoff(order="reverse")

    def test_combined_signoff_and_proposal_receive_both_outcomes(self):
        self.rejected_signoff(order="combined")

    def test_unconfirmed_signoff_cannot_consume_a_preapproved_scope(self):
        self.rejected_signoff(existing=True)

    def test_unconfirmed_signoff_discloses_refused_proposal(self):
        self.rejected_signoff(cents=101)

    def test_unconfirmed_signoff_cannot_queue_a_paid_review(self):
        self.rejected_signoff(ordinary=True)

    def promote(self,db,actor):
        who = store.member(db,actor)
        proof = org_reviews._proof(db,actor,self.f.now)
        self.assertIsNotNone(proof)
        self.assertTrue(org_reviews._advance(db,who,who["parent_id"],self.f.now,proof,"Verified work."))
        return proof

    def cli(self, mode):
        output = StringIO()
        with redirect_stdout(output):
            org_signoffs.main([str(self.f.path),mode])
        return json.loads(output.getvalue())

    def test_legacy_unconfirmed_attachment_cannot_support_manager_vote(self):
        self.sign()
        f = self.f
        f.update("DROP TABLE org_attachment_pins")
        f.restart()
        self.assertTrue(self.case.details()["unconfirmed_work"])
        with store.database(f.path,write=True) as db:
            org_reviews.install(db)
            db.execute("UPDATE org_minds SET review_at=? WHERE id=?",(f.now,self.manager))
            db.execute("UPDATE org_control SET staffing=1")
            self.assertFalse(org_projects.confirmed(db,1,1))
            self.assertEqual(org_reviews.level(db,self.author),0)
            update = org_projects.board(db,self.manager)["items"][0]["updates"][0]
            self.assertIsNone(update["reviewed_work_id"])
            self.assertTrue(update["unconfirmed_work"])

        observed = []
        def approve(*args,**kwargs):
            reports = args[2]["review_cycle"]["reports"]
            report = next(r for r in reports if r["id"]==self.author)
            observed.append(report.get("proof"))
            f.answer["assessments"] = [reviews.assess(report,"advance")]
            return f.provider(*args,**kwargs)
        f.ask(self.manager,"Review your team.")
        f.request.side_effect = approve
        self.assertTrue(f.tick(after=5))
        self.assertEqual(observed,[None])
        f.restart()
        with store.database(f.path) as db:
            for actor in (self.author,self.manager):
                self.assertEqual(org_reviews.level(db,actor),0)
                self.assertIsNone(org_reviews._proof(db,actor))
                self.assertEqual(dict(org_growth._at_work(db,actor)),{})

    def test_pinned_legacy_migration_has_read_only_preview_and_no_duplicate_receipts(self):
        self.sign()
        with store.database(self.f.path,write=True) as db:
            for actor in (self.author,self.manager):
                self.promote(db,actor)
            db.execute("DROP TABLE org_project_signoffs")
        before = self.f.path.read_bytes()
        pending = self.cli("--dry-run")
        self.assertEqual(self.f.path.read_bytes(),before)
        self.assertEqual(pending["counts"]["would_bind"],2)
        self.assertFalse(any(row["usable"] for row in pending["milestones"]))
        self.assertEqual(self.cli("--apply")["added"],2)
        second = self.cli("--apply")
        self.assertEqual(second["added"],0)
        self.assertEqual(second["counts"]["supported"],2)
        self.f.restart()
        self.assertEqual(self.cli("--dry-run")["milestones"],second["milestones"])
        for item in second["milestones"]:
            receipt = item["receipt"]
            self.assertEqual(receipt["method"],"migration")
            self.assertEqual([receipt[k] for k in ("project","submission","decision","work","root","version")],
                             [1,2,3,1,1,1])
            self.assertIn("award",item)
        with store.database(self.f.path) as db:
            self.assertGreater(org_reviews.level(db,self.author),0)
            self.assertGreater(org_reviews.level(db,self.manager),0)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(),[])

    def test_missing_pin_needs_new_submission_signoff_and_independent_promotion(self):
        self.sign()
        f = self.f
        with store.database(f.path,write=True) as db:
            awards = [self.promote(db,actor) for actor in (self.author,self.manager)]
            db.execute("DROP TABLE org_project_signoffs")
            db.execute("DROP TABLE org_attachment_pins")
        before = f.rows("SELECT * FROM org_milestones")
        self.assertEqual(self.cli("--dry-run")["counts"]["would_hold"],2)
        f.restart()
        self.assertEqual(self.cli("--apply")["added"],0)
        self.assertEqual(self.cli("--dry-run")["counts"]["held"],2)
        self.assertEqual(f.rows("SELECT * FROM org_milestones"),before)
        with store.database(f.path) as db:
            for actor in (self.author,self.manager):
                self.assertEqual(org_reviews.level(db,actor),0)
                self.assertTrue(org_reviews._evidence(db,actor)["reassessment"])
        plan = self.case.details()["reconfirmation"]
        self.assertEqual((plan["stage"],plan["actor"]),("submit",self.author))
        f.ask(self.author,plan["draft"])
        self.assertTrue(f.tick(after=5,project=dict(self.case.update,attach_work=1)))
        f.restart()
        self.assertEqual(f.rows("SELECT * FROM org_milestones"),before)
        review = self.case.details()["reconfirmation"]
        self.assertEqual((review["stage"],review["actor"]),("review",self.manager))
        f.ask(self.manager,review["draft"])
        self.assertTrue(f.tick(after=5,project=dict(self.case.update,status="done")))
        f.restart()
        self.assertNotIn("reconfirmation",self.case.details())
        self.assertEqual(f.rows("SELECT * FROM org_milestones ORDER BY id LIMIT 2"),before)
        self.assertEqual([r[0] for r in f.rows("SELECT ref FROM org_attachment_pins WHERE kind='update'")],[4])
        with store.database(f.path,write=True) as db:
            for actor,old in zip((self.author,self.manager),awards):
                self.assertEqual(org_reviews.level(db,actor),0)
                data = org_reviews._evidence(db,actor)
                receipt = data["proof"]["signoff"]
                self.assertEqual((receipt["submission"],receipt["decision"],receipt["replaces"]),(4,5,old))
                self.promote(db,actor)
                self.assertGreater(org_reviews.level(db,actor),0)
                self.assertIsNone(org_reviews._proof(db,actor))
            # Recovery of the original pin cannot add a second usable milestone.
            org_projects.pin(db,"update",2,1)
        f.restart()
        self.assertEqual({r[0] for r in f.rows("SELECT milestone FROM org_advance_history")},set(awards))
        self.assertEqual(self.cli("--dry-run")["counts"]["supported"],2)
        self.assertEqual(self.cli("--dry-run")["counts"]["held"],2)
        self.assertEqual(f.one("SELECT count(*) FROM org_advances")[0],2)

    def test_same_second_duplicate_legacy_approvals_are_never_resolved_from_prose(self):
        self.sign()
        with store.database(self.f.path,write=True) as db:
            org_projects.apply(db,store.member(db,self.manager),self.f.now,
                               dict(self.case.update,status="done",body="Different wording, no work number."))
            db.execute("DROP TABLE org_project_signoffs")
        preview = self.cli("--dry-run")
        self.assertEqual(preview["counts"]["would_hold"],2)
        self.assertTrue(all(item["issue"]=="Ambiguous signoff" for item in preview["milestones"]))
        self.f.restart()
        self.assertEqual(self.cli("--dry-run")["counts"]["held"],2)

    def test_later_submitted_revision_and_different_project_cannot_substitute_for_original_pin(self):
        self.sign()
        with store.database(self.f.path,write=True) as db:
            lead = store.member(db,self.author)
            manager = store.member(db,self.manager)
            revised = self.case.save(db,previous=1,actor=self.author)
            for actor,kind in ((self.author,"accepted"),(self.manager,"review")):
                self.assertEqual(dict(org_growth._at_work(db,actor)),{kind:1})
            org_projects.apply(db,lead,self.f.now,self.case.update,revised)
            org_projects.apply(db,manager,self.f.now,dict(self.case.update,status="done"))
            other = org_projects.apply(db,manager,self.f.now,dict(self.case.update,action="create",
                id=0,title="Another brief",lead_id=self.author))
            org_projects.apply(db,lead,self.f.now,dict(self.case.update,id=other),1)
            org_projects.apply(db,manager,self.f.now,dict(self.case.update,id=other,status="done"))
            self.assertEqual(db.execute("SELECT count(*) FROM org_milestones").fetchone()[0],2)
            for actor in (self.author,self.manager):
                self.assertEqual(org_reviews._evidence(db,actor)["proof"]["signoff"]["decision"],3)
            db.execute("DELETE FROM org_attachment_pins WHERE kind='update' AND ref=2")
            self.assertTrue(org_projects.confirmed(db,1,revised))
            self.assertTrue(org_projects.confirmed(db,other,1))
        self.f.restart()
        self.assertEqual(self.cli("--dry-run")["counts"]["held"],2)

    def test_both_credits_revalidate_approval_work_and_revision(self):
        self.sign()
        with store.database(self.f.path,write=True) as db:
            for actor in (self.author,self.manager):
                self.promote(db,actor)
            for change in ("UPDATE org_project_updates SET status='active' WHERE id=3",
                           "UPDATE org_project_updates SET member_id='coordinator' WHERE id=3",
                           "UPDATE org_project_updates SET member_id='coordinator' WHERE id=2",
                           "UPDATE org_work SET ok=0 WHERE id=1",
                           "UPDATE org_work SET version=2 WHERE id=1",
                           "UPDATE org_attachment_pins SET version=2 WHERE ref=2",
                           "UPDATE org_project_signoffs SET decision=2",
                           "UPDATE org_project_signoffs SET submission=1"):
                with self.subTest(change=change):
                    db.execute("SAVEPOINT change")
                    db.execute(change)
                    for actor in (self.author,self.manager):
                        person = store.member(db,actor)
                        self.assertEqual(org_reviews.level(db,actor),0)
                        self.assertTrue(org_reviews._evidence(db,actor)["reassessment"])
                        self.assertFalse(org_growth.history(db,person)["milestones"])
                        self.assertFalse(org_brain.prepare(db,person,{},self.f.now)[0]["practice"])
                    db.execute("ROLLBACK TO change")
                    db.execute("RELEASE change")

    def test_review_packet_cannot_outlive_a_submission_pin(self):
        self.sign()
        f = self.f
        f.update("UPDATE org_minds SET review_at=? WHERE id=?",f.now,self.manager)
        with store.database(f.path,write=True) as db:
            packet = reviews.packet(db,self.manager,f.now)
            item = next(row for row in packet["review_cycle"]["reports"] if row["id"]==self.author)
            self.assertIn("signoff",item["proof"])
            db.execute("DELETE FROM org_attachment_pins")
            reviews.submit(db,self.manager,f.now,packet,[reviews.assess(item,"advance")])
            self.assertEqual(org_reviews.level(db,self.author),0)
            self.assertFalse(db.execute("SELECT 1 FROM org_assessments").fetchone())

    def test_practice_in_flight_rechecks_the_original_submission_before_commit(self):
        self.sign()
        f = self.f
        f.ask(self.author,"What have you delivered?")
        self.assertTrue(f.tick(after=5,during=lambda:f.update("DELETE FROM org_attachment_pins"),
                               report="This work was verified.",memory="A verified submission."))
        self.assertTrue(f.sent[-1]["practice"])
        self.assertEqual(tuple(f.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",1))
        self.assertFalse(f.rows("SELECT id FROM org_notes WHERE body='A verified submission.'"))

    def test_ranking_and_model_eligibility_drop_together_for_an_unsupported_award(self):
        service = self.fixture(routes.RouteTests)
        service.start(routes.PLUS)
        now = service.f.f.now
        with store.database(service.f.path,write=True) as db:
            actor = store.member(db,"rpc")
            manager = store.member(db,"engineering-team")
            self.assertEqual(org_coding._engineer(db,manager["id"]),"engineering-tools")
            project = org_projects.apply(db,manager,now,dict(self.case.update,action="create",id=0,
                title="API guide",lead_id=actor["id"]))
            work = self.case.save(db,actor=actor["id"])
            org_projects.apply(db,actor,now,dict(self.case.update,id=project),work)
            org_projects.apply(db,manager,now,dict(self.case.update,id=project,status="done"))
            org_growth.capture(db,manager,now,{},None,project,"",None)
            self.assertEqual(org_coding._engineer(db,manager["id"]),actor["id"])
            for key in (actor["id"],manager["id"]):
                proof = self.promote(db,key)
                offer = org_routes.reviewed(db,service.swarm,key,now)
                self.assertIn(routes.PLUS.model,offer.options)
                org_routes.choose(db,key,now,{"model_review":{"milestone":proof,"current":offer.model}},
                                  {"preferred_model":routes.PLUS.model})
                self.assertEqual(org_routes.reviewed(db,service.swarm,key,now).model,routes.PLUS.model)
            db.execute("DELETE FROM org_attachment_pins")
        with store.database(service.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            self.assertEqual(org_coding._engineer(db,"engineering-team"),"engineering-tools")
            for key in ("rpc","engineering-team"):
                self.assertIsNone(org_routes.reviewed(db,service.swarm,key,now))
                self.assertEqual(org_reviews.level(db,key),0)
            self.assertEqual(db.execute("SELECT count(*) FROM org_model_choices").fetchone()[0],2)

    def test_failed_migration_does_not_leave_only_one_role_bound(self):
        from unittest.mock import patch
        self.sign()
        self.f.update("DROP TABLE org_project_signoffs")
        bind = org_signoffs._bind
        def fail_second(db,key,*args,**kwargs):
            if key==2:
                raise RuntimeError("interrupted")
            return bind(db,key,*args,**kwargs)
        with patch.object(org_signoffs,"_bind",side_effect=fail_second):
            with self.assertRaisesRegex(RuntimeError,"interrupted"):
                self.cli("--apply")
        self.assertFalse(self.f.rows("SELECT 1 FROM sqlite_master WHERE name='org_project_signoffs'"))
        self.assertEqual(self.cli("--dry-run")["counts"]["would_bind"],2)
        self.assertEqual(self.cli("--apply")["counts"]["supported"],2)

    def test_missing_latest_submission_does_not_fall_back_or_commission_a_specialist(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            self.case.start(db,lead=self.author)
            ident = self.case.save(db,actor=self.author)
            lead = store.member(db,self.author)
            manager = store.member(db,self.manager)
            for _ in range(2):
                org_projects.apply(db,lead,f.now,self.case.update,ident)
            org_projects.apply(db,manager,f.now,dict(self.case.update,status="done"))
            org_growth.capture(db,manager,f.now,{},None,1,"",None)
            db.execute("DROP TABLE org_project_signoffs")
            db.execute("DELETE FROM org_attachment_pins WHERE ref=3")
        self.assertEqual(self.cli("--dry-run")["counts"]["would_hold"],2)
        f.restart()
        with store.database(f.path,write=True) as db:
            proof = org_reviews._proof(db,self.author)
            self.assertIsNone(proof)
            self.assertFalse(org_reviews._advance(db,lead,self.manager,f.now,proof,"Unsupported."))
            self.assertFalse(db.execute("SELECT 1 FROM org_advances").fetchone())

    def test_superseded_private_revision_cannot_be_resubmitted_from_an_old_link(self):
        self.sign()
        with store.database(self.f.path,write=True) as db:
            db.execute("DELETE FROM org_attachment_pins")
            self.case.save(db,title="Private changes",previous=1,actor=self.author)
        self.f.restart()
        card = self.case.details()
        self.assertEqual(card["work"]["id"],1)
        self.assertEqual(card["reconfirmation"]["stage"],"blocked")
        self.assertNotIn("draft",card["reconfirmation"])
        self.assertNotIn("Private changes",str(card))

    def test_fresh_revision_submitted_to_same_project_gets_a_distinct_review(self):
        self.sign()
        with store.database(self.f.path,write=True) as db:
            db.execute("DELETE FROM org_attachment_pins")
            updated = self.case.save(db,title="Revised guide",previous=1,actor=self.author)
        self.f.restart()
        self.f.ask(self.author,"Attach the current revision to project #1.")
        self.assertTrue(self.f.tick(after=5,project=dict(self.case.update,attach_work=updated)))
        self.f.restart()
        review = self.case.details()["reconfirmation"]
        self.assertEqual((review["stage"],review["actor"]),("review",self.manager))
        self.assertIn(f"Work #{updated} (v2)",review["draft"])
        self.f.ask(self.manager,review["draft"])
        self.assertTrue(self.f.tick(after=5,project=dict(self.case.update,status="done")))
        self.f.restart()
        self.assertNotIn("reconfirmation",self.case.details())
        report = self.cli("--dry-run")
        self.assertEqual(report["counts"]["supported"],2)
        self.assertEqual(report["counts"]["held"],2)
        self.assertEqual([m["work_id"] for m in report["milestones"] if m["usable"]],[updated,updated])

    def test_withdrawal_of_evidence_used_in_submitted_work_holds_both_awards(self):
        from tests import test_org_project_sources as sources
        case = self.fixture(sources.ProjectSources)
        case.review(sources.create(body=sources.QUOTE))
        case.t.turn(sources.LEAD,project=sources.update("Ready.",attach_work=-1),
                    deliverable=sources.work(sources.QUOTE))
        case.t.turn(case.boss,"Review Project #1.",project=sources.update("Reviewed.",status="done"))
        with store.database(case.f.path,write=True) as db:
            self.assertEqual(org_signoffs.report(db)["counts"]["supported"],2)
            self.assertTrue(db.execute("SELECT 1 FROM org_review_events l JOIN org_events e ON e.id=l.event "
                                       "WHERE e.kind='work'").fetchone())
            for actor in (sources.LEAD,case.boss):
                self.promote(db,actor)
        case.t.withdraw(case.source)
        with store.database(case.f.path) as db:
            report = org_signoffs.report(db)
            self.assertEqual(report["counts"]["held"],2)
            self.assertEqual(len(report["reassessment"]),2)
            for actor in (sources.LEAD,case.boss):
                self.assertEqual(org_reviews.level(db,actor),0)

    def test_title_source_follows_the_signed_off_title_only(self):
        from tests import test_org_project_sources as sources
        for renaming in (False,True):
            with self.subTest(renaming=renaming):
                case = self.fixture(sources.ProjectSources)
                case.review(sources.create(title=sources.FACT))
                case.t.turn(sources.LEAD,project=sources.update("Ready.",attach_work=-1),
                            deliverable=sources.work("Independent agenda."))
                title = "Independent agenda" if renaming else ""
                case.t.turn(case.boss,"Review Project #1.",project=sources.update("Reviewed.",status="done",title=title))
                case.t.withdraw(case.source)
                with store.database(case.f.path) as db:
                    report = org_signoffs.report(db)
                    self.assertEqual(report["counts"]["supported"],2 if renaming else 0)
                    for actor in (sources.LEAD,case.boss):
                        self.assertNotIn(sources.FACT,str(org_growth.history(db,store.member(db,actor))["milestones"]))
