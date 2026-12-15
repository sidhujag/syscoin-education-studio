"""Isolated worker, participant and owner-question scheduling with scripted sends."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import sqlite3
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

from studio import organization, org_meet, org_meet_console as console, org_meet_memory
from studio import org_runtime as runtime, org_store as store
from studio.swarm import StepError
from tests import test_org_runtime as scripted


class OrganizationParallel(TestCase):
    def setUp(self):
        self.f = scripted.OrganizationRuntime()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()  # Isolated database, no sockets or subprocesses.
        self.f.swarm.org_parallelism = 3
        self.f.answer, self.f.before, self.f.during = {}, None, None
        self.enterContext(patch("studio.org_transcribe.available", return_value=False))
        self.f.request.side_effect = self.provider
        self.voice = []
        self.on_voice = None
        self.epoch = self.f.one("SELECT epoch FROM org_control")[0]

    def provider(self, name, *args, **kw):
        if name == "organization_turn":
            return self.f.provider(name,*args,**kw)
        self.assertIn(name, ("organization_reply","standup_conversation"))
        kw["before_send"]()
        self.voice.append(name)
        if self.on_voice:
            self.on_voice()
        if name == "organization_reply":
            return {"answer":"The date needs review."}, scripted.USAGE
        return {"action":"listen","line":""}, scripted.USAGE

    def joined(self):
        f = self.f
        ctl = f.swarm.meet = console.Controller(f.swarm,clock=lambda:f.now)
        permission = console.Permission(self.epoch,True,f.now+300,"abc-defg-hij",False,
                                        org_meet_memory.Snapshot(()))
        ctl.active = console.Session(ctl,permission)
        ctl.active.progress("joined")
        f.update("INSERT INTO org_voice_presence VALUES ('participant',?,'joined',?)",self.epoch,f.now)
        return ctl.active

    def decide(self, approval):
        return org_meet.decide(self.f.path,self.epoch,{},lambda:self.f.now,
                               meeting_end=self.f.now+300,approved=approval)

    def test_three_distinct_workers_and_controlled_meet_with_single_voice_slot(self):
        f = self.f
        session = self.joined()
        f.ask("coordinator")  # Still reserved for speech between captions.
        waiting, release = Barrier(4,timeout=8), Event()
        f.during = lambda: (waiting.wait(),release.wait(10))
        with ThreadPoolExecutor(max_workers=3) as pool:
            workers = [pool.submit(f.process) for _ in range(3)]
            try:
                waiting.wait()
                self.assertFalse(f.process())
                self.assertIs(self.decide(None),org_meet._BUSY)
                def inspect():
                    active = dict(f.rows("SELECT result,member_id FROM org_turns WHERE status='working'"))
                    self.assertEqual(set(active),{*runtime.WORKER_SLOTS,runtime.VOICE_SLOT})
                    self.assertEqual(len(set(active.values())),4)
                    self.assertEqual(active[runtime.VOICE_SLOT],"coordinator")
                    self.assertIs(self.decide(session),org_meet._BUSY)
                self.on_voice = inspect
                self.assertIsNone(self.decide(session))
                self.assertEqual(self.voice,["standup_conversation"])
            finally:
                release.set()
            self.assertTrue(all(job.result() for job in workers))
        self.assertEqual(f.usage()["calls"],4)
        self.assertEqual(f.one("SELECT count(*) FROM org_turns WHERE status='completed'")[0],4)
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE peer_id='coordinator'")[0],1)

    def test_standup_reservation_allows_other_actors_and_stop_fences_every_result(self):
        f = self.f
        f.owner_action("ask",member_id="coordinator",body="What needs review?")
        ready, release = Event(), Event()
        self.on_voice = lambda: (ready.set(),release.wait(10))
        waiting = Barrier(4,timeout=8)
        f.during = lambda: (waiting.wait(),release.wait(10))
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = [pool.submit(f.process)]
            try:
                self.assertTrue(ready.wait(5))
                jobs.extend(pool.submit(f.process) for _ in range(3))
                waiting.wait()
                self.assertFalse(f.process())
                self.assertEqual(len({c["you"]["id"] for c in f.sent} | {"coordinator"}),4)
                f.owner_action("stop")
            finally:
                release.set()
            self.assertTrue(all(job.result() for job in jobs))
        self.assertEqual(self.voice,["organization_reply"])
        self.assertEqual(f.usage()["input_tokens"],4*scripted.USAGE[0])
        self.assertEqual(f.one("SELECT count(*) FROM org_turns WHERE status='interrupted'")[0],4)
        self.assertEqual(f.one("SELECT status FROM org_questions")[0],"cancelled")
        self.assertFalse(f.process())
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='progress'"))

    def test_question_for_a_busy_member_does_not_freeze_other_teams(self):
        f = self.f
        def during_first_turn():
            f.during = None
            actor = f.sent[0]["you"]["id"]
            f.owner_action("ask",member_id=actor,body="What needs review?")
            self.assertTrue(f.process())
            self.assertNotEqual(f.sent[-1]["you"]["id"],actor)
            self.assertIsNone(f.one("SELECT turn_id FROM org_questions")[0])
        self.assertTrue(f.tick(during=during_first_turn))
        self.assertTrue(f.process())
        self.assertEqual(self.voice,["organization_reply"])
        self.assertEqual(f.usage()["calls"],3)

    def test_waiting_speaker_keeps_the_last_call(self):
        f = self.f
        f.update("UPDATE org_control SET budget=2")
        def during_first_turn():
            f.during = None
            f.owner_action("ask",member_id=f.sent[0]["you"]["id"],body="Can you give an update?")
            self.assertFalse(f.process())
        self.assertTrue(f.tick(during=during_first_turn))
        self.assertTrue(f.process())
        self.assertEqual(len(f.sent),1)
        self.assertEqual(self.voice,["organization_reply"])
        self.assertEqual(f.usage()["calls"],2)

    def test_stopped_question_cannot_start_background_work(self):
        f = self.f
        f.stop()
        f.owner_action("ask",member_id="auxpow",body="What needs review?")
        self.on_voice = lambda: self.assertFalse(f.process())
        self.assertTrue(f.process())
        self.assertFalse(f.process())
        self.assertEqual(self.voice,["organization_reply"])
        self.assertEqual(f.usage()["calls"],1)

    def test_studio_run_still_holds_work_and_cli_but_not_the_dedicated_voice_slot(self):
        f = self.f
        with patch.object(f.swarm,"model_configured",return_value=True):
            f.swarm.create_run("Compare the proof and the source",2,"openai")
        self.assertFalse(f.process())
        self.assertIs(self.decide(None),org_meet._BUSY)
        f.owner_action("ask",member_id="auxpow",body="What needs review?")
        self.assertTrue(f.process())
        self.assertEqual(f.one("SELECT status FROM org_questions")[0],"answered")
        self.assertIsNone(self.decide(self.joined()))
        self.assertEqual(self.voice,["organization_reply","standup_conversation"])
        self.assertFalse(f.sent)

    def test_shutdown_before_send_and_after_send_preserves_only_actual_usage(self):
        f = self.f
        shutdown = f.swarm.org_shutdown = Event()
        self.assertTrue(f.tick(before=shutdown.set))
        self.assertFalse(f.process())
        self.assertEqual(f.usage()["calls"],0)
        shutdown.clear()
        self.assertTrue(f.tick(during=shutdown.set))
        self.assertFalse(f.process())
        self.assertEqual(f.usage()["calls"],1)
        self.assertEqual(f.usage()["input_tokens"],scripted.USAGE[0])
        self.assertEqual(f.one("SELECT count(*) FROM org_turns WHERE status='interrupted'")[0],2)
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE kind='progress'"))

    def test_standup_shutdown_while_acquiring_receipt_lock_discards_only_the_answer(self):
        f = self.f
        f.stop()
        f.owner_action("ask",member_id="auxpow",body="Which label changed?")
        shutdown = f.swarm.org_shutdown = Event()

        @contextmanager
        def on_lock(path,write=False):
            with store.database(path,write=write) as db:
                if write and self.voice:
                    shutdown.set()
                yield db

        with patch.object(runtime,"database",on_lock):
            self.assertTrue(f.tick())
        self.assertEqual(tuple(f.one("SELECT status,answer FROM org_questions")),("cancelled",""))
        self.assertEqual(tuple(f.one("SELECT status,input_tokens,output_tokens FROM org_turns")),
                         ("interrupted",*scripted.USAGE))

    def test_expired_before_send_is_checked_after_acquiring_writer_lock(self):
        f = self.f
        @contextmanager
        def on_lock(path,write=False):
            with store.database(path,write=write) as db:
                if write and db.execute("SELECT 1 FROM org_turns WHERE status='preparing'").fetchone():
                    f.now = scripted.NOW + runtime.LEASE
                yield db
        with patch.object(runtime,"database",on_lock):
            self.assertTrue(f.tick())
        self.assertFalse(f.sent)
        self.assertEqual(f.usage()["calls"],0)

    def _assignment(self):
        f = self.f
        f.update("UPDATE org_minds SET next_at=?,review_at=?",f.now+store.DAY,f.now+store.DAY)
        f.ask("protocol")
        project = dict(action="create",id=0,lead_id="auxpow",status="active",
                       title="Doors open",body="Verify the time.")
        self.assertTrue(f.tick(project=project))
        update = dict(action="update",id=1,title="",body="Check 09:30.",status="",lead_id="")
        self.assertTrue(f.tick(after=6,project=update,deliverable={**scripted.BRIEF,"body":"09:30"}))
        f.now += 6
        return update

    def _stale_review(self,hook):
        f = self.f
        update = self._assignment()
        owner = f.ask("protocol","Please review version 1.")
        def revise():
            f.ask("auxpow","The venue has confirmed a later time.")
            self.assertTrue(f.tick(project={**update,"body":"Use 11:00."},
                                   deliverable={**scripted.BRIEF,"body":"11:00","revision_of":1}))
        self.assertTrue(f.tick(project={**update,"status":"done"},**{hook:revise}))
        self.assertEqual(tuple(f.one("SELECT status,work_id FROM org_projects")),("active",2))
        self.assertFalse(f.rows("SELECT 1 FROM org_milestones WHERE kind='accepted'"))
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",owner)[0],1)
        self.assertEqual(tuple(f.one("SELECT status,charged FROM org_turns WHERE status='interrupted'")),
                         ("interrupted",int(hook=="during")))
        self.assertTrue(f.tick(after=6,project={**update,"body":"Reviewed 11:00.","status":"done"}))
        self.assertEqual(f.sent[-1]["my_work"]["inspect"]["id"],2)
        self.assertEqual(f.one("SELECT work_id FROM org_milestones WHERE kind='accepted'")[0],2)

    def test_revision_before_send_preserves_unread_request_for_new_review(self):
        self._stale_review("before")

    def test_revision_after_send_cannot_receive_an_unseen_signoff(self):
        self._stale_review("during")

    def test_card_without_reviewable_attachment_cannot_receive_signoff(self):
        f = self.f
        update = self._assignment()
        f.ask("protocol","Review this project.")
        prepare = runtime.brain.prepare
        def without_work(*args,**kwargs):
            context,schema,instructions = prepare(*args,**kwargs)
            context["my_work"].pop("inspect")
            return context,schema,instructions
        with patch.object(runtime.brain,"prepare",without_work):
            self.assertTrue(f.tick(project={**update,"status":"done"}))
        self.assertEqual(tuple(f.one("SELECT status,work_id FROM org_projects")),("active",1))
        self.assertFalse(f.rows("SELECT 1 FROM org_milestones WHERE kind='accepted'"))

    def _reassigned(self,hook):
        f = self.f
        update = self._assignment()
        f.ask("auxpow","Please check the time.")
        def reassign():
            f.ask("protocol","Transfer this project.")
            self.assertTrue(f.tick(project={**update,"lead_id":"protocol-research"}))
        self.assertTrue(f.tick(project=update,messages=[scripted.mail("protocol")],
                               deliverable={**scripted.BRIEF,"body":"11:00","revision_of":1},**{hook:reassign}))
        self.assertEqual(tuple(f.one("SELECT lead_id,work_id FROM org_projects")),("protocol-research",1))
        self.assertEqual(f.one("SELECT body FROM org_work")[0],"09:30")
        self.assertFalse(f.rows("SELECT 1 FROM org_events WHERE member_id='auxpow' AND kind='handoff'"))
        self.assertEqual(f.one("SELECT charged FROM org_turns WHERE status='interrupted'")[0],int(hook=="during"))

    def test_reassigned_lead_cannot_send_prepared_turn(self):
        self._reassigned("before")

    def test_reassigned_lead_cannot_save_superseded_work(self):
        self._reassigned("during")

    def test_daily_and_hourly_last_slot_checked_inside_send(self):
        f = self.f
        for budget, previous in ((1,0),(48,5)):
            with self.subTest(budget=budget):
                f.now += store.DAY+1
                f.update("UPDATE org_control SET budget=?",budget)
                for _ in range(previous):
                    self.assertTrue(f.tick(after=5))
                f.now += 5
                gate = Barrier(3,timeout=8)
                f.before = gate.wait
                with ThreadPoolExecutor(max_workers=3) as pool:
                    jobs = [pool.submit(f.process) for _ in range(3)]
                    self.assertTrue(all(job.result() for job in jobs))
                self.assertEqual(f.usage()["calls"],previous+1)
                self.assertEqual(f.one("""SELECT count(*) FROM org_turns WHERE started_at=?
                       AND status='interrupted' AND charged=0""",f.now)[0],2)
                f.before = None

    def test_unclaimed_question_takes_priority_for_last_call(self):
        f = self.f
        f.update("UPDATE org_control SET budget=1")
        f.before = lambda: f.owner_action("ask",member_id="auxpow",body="What needs review?")
        self.assertTrue(f.process())
        self.assertFalse(f.sent)
        self.assertTrue(f.process())
        self.assertEqual(self.voice,["organization_reply"])
        self.assertEqual(f.usage()["calls"],1)

    def test_concurrent_success_cannot_clear_failure_hold_even_when_late(self):
        f = self.f
        def fail():
            raise StepError("Unavailable.",wait=60,usage=scripted.USAGE)
        def nested():
            f.during = fail
            self.assertTrue(f.process())
            f.now += 65
        f.during = nested
        self.assertTrue(f.process())
        ctl = f.one("SELECT * FROM org_control")
        self.assertEqual(ctl["failures"],1)
        self.assertEqual(ctl["next_at"],scripted.NOW+60)
        self.assertIn("Codex",ctl["issue"])
        self.assertTrue(f.tick())
        self.assertEqual(tuple(f.one("SELECT failures,issue FROM org_control")),(0,""))

    def test_rejection_banner_expires_without_changing_receipts_or_other_warnings(self):
        f = self.f
        f.ask("engineering")
        with self.assertLogs(runtime.LOG, "WARNING"):
            self.assertTrue(f.tick(messages=[{**scripted.mail("protocol"),"subject":"unpublished "*20}]))
        saved = f.one("SELECT issue,next_at FROM org_control")
        name = f.one("SELECT name FROM org_members WHERE id='engineering'")[0]
        active = organization.read(f.swarm, now=saved["next_at"]-1)
        self.assertIn(name,active["config"]["issue"])
        self.assertIn("subject field",active["config"]["issue"])
        self.assertNotIn("unpublished",active["config"]["issue"])
        expired = organization.read(f.swarm, now=saved["next_at"])
        self.assertEqual(expired["config"]["issue"],"")
        self.assertEqual(expired["activity"][0]["name"],name)
        self.assertEqual(expired["activity"][0]["body"],saved["issue"])
        self.assertEqual(f.one("SELECT issue,next_at FROM org_control"),saved)
        self.assertEqual(f.one("SELECT result FROM org_turns")[0],saved["issue"])
        for status in (runtime._HOURLY, runtime._PROVIDER_WAIT):
            f.update("UPDATE org_control SET issue=?",status)
            self.assertEqual(organization.read(f.swarm,now=saved["next_at"])["config"]["issue"],status)

    def test_auto_stop_attributes_final_rejection_in_commit_order_with_tied_timestamps(self):
        f = self.f
        actors = ("engineering","marketing","protocol")
        with store.database(f.path,write=True) as db:
            keys = [runtime._reserve(db,store.settings(db),actor,f.now,slot=slot)[0]
                    for actor,slot in zip(actors,runtime.WORKER_SLOTS)]
            db.execute("UPDATE org_turns SET status='working',charged=1,sent_at=?",(f.now,))
        # The oldest reservation finishes last. Two members fail the same check.
        for key, field in zip(reversed(keys), ("work title","work description","work description")):
            limit = 125 if field=="work title" else 4500
            reason = runtime._REJECTIONS[f"Use up to {limit} characters for {field}."]
            runtime._fail(f.path,key,f.now+1,f"Turn rejected. {reason} No changes applied.",
                          usage=scripted.USAGE,member_only=True)
        f.restart()
        result = organization.read(f.swarm,now=f.now+1000)
        self.assertFalse(result["config"]["enabled"])
        self.assertEqual(result["activity"][0]["member_id"],actors[0])
        issue = result["config"]["issue"]
        self.assertIn(result["activity"][0]["name"]+" · Turn rejected. The work description exceeds 4500 characters.",issue)
        self.assertIn("Queued work is saved",issue)

    def test_legacy_failure_never_guesses_an_actor_or_rejected_field(self):
        f = self.f
        old = "Turn rejected. No decisions were applied."
        with store.database(f.path,write=True) as db:
            store.event(db,f.now,"protocol","interruption","Turn needs another look",old)
            db.execute("UPDATE org_control SET epoch=epoch+1,issue=?,failures=1,next_at=?",(old,f.now+30))
        issue = organization.read(f.swarm,now=f.now)["config"]["issue"]
        self.assertIn("did not record the rejected field",issue)
        self.assertNotIn(f.one("SELECT name FROM org_members WHERE id='protocol'")[0],issue)
        self.assertNotIn("work description",issue)

    def test_failure_before_second_send_pauses_unspent_siblings(self):
        f = self.f
        def sibling_failed():
            def fail():
                raise StepError("Unavailable.",wait=60,usage=scripted.USAGE)
            f.before, f.during = None, fail
            self.assertTrue(f.process())
        f.before = sibling_failed
        self.assertTrue(f.process())
        self.assertEqual(f.usage()["calls"],1)
        self.assertEqual(tuple(f.one("SELECT failures,next_at FROM org_control")),(1,f.now+60))
        self.assertEqual(f.one("SELECT charged FROM org_turns WHERE status='interrupted'")[0],0)

    def test_busy_cooldown_survives_owner_requests_and_blocks_an_unsent_sibling(self):
        f = self.f
        def busy():
            raise StepError("Busy",unspent=True,wait=75)
        def sibling():
            self.assertTrue(f.tick(before=busy))
            f.owner_action("message",member_id="protocol",body="Review the latest example.")
            f.owner_action("brief",track="engineering",title="Example",body="Check the description.")
        self.assertTrue(f.tick(before=sibling))
        self.assertEqual(f.usage()["calls"],0)
        self.assertEqual(tuple(f.one("SELECT next_at,failures FROM org_control")),(f.now+75,0))
        self.assertFalse(f.tick(after=74))
        self.assertTrue(f.tick(after=1))
        self.assertEqual(f.usage()["calls"],1)

    def test_hourly_exception_requires_an_owner_request_in_the_prepared_packet(self):
        f = self.f
        f.update("UPDATE org_control SET budget=48")
        for _ in range(5):
            self.assertTrue(f.tick(after=6))
        def consume_last_then_request():
            actor = f.one("SELECT member_id FROM org_turns WHERE status='preparing'")[0]
            self.assertTrue(f.tick())
            f.owner_action("message",member_id=actor,body="Is the time correct?")
        self.assertTrue(f.tick(after=6,before=consume_last_then_request))
        self.assertEqual(f.usage()["calls"],6)
        self.assertTrue(f.tick(after=6))
        self.assertEqual(f.sent[-1]["messages"][0]["body"],"Is the time correct?")
        self.assertEqual(f.usage()["calls"],7)

    def test_filtered_owner_mail_cannot_trigger_hourly_retries_or_hide_a_real_question(self):
        f = self.f
        f.update("UPDATE org_control SET budget=48")
        for _ in range(6):
            self.assertTrue(f.tick(after=6))
        f.ask("spanish-glossary","Tell us about this marketing campaign.")
        self.assertFalse(f.tick(after=6))
        self.assertFalse(f.tick(after=6))
        f.ask("protocol","Check the date again.")
        self.assertTrue(f.tick(after=6))
        self.assertEqual(f.sent[-1]["you"]["id"],"protocol")
        self.assertEqual(f.one("SELECT count(*) FROM org_turns")[0],7)

    def test_late_failure_after_automatic_stop_and_restart_cannot_pause_new_plan(self):
        f = self.f
        f.update("UPDATE org_control SET failures=2")
        def fail():
            raise StepError("Unavailable.",wait=60,usage=scripted.USAGE)
        def nested():
            f.during = fail
            self.assertTrue(f.process())
            self.assertEqual(tuple(f.one("SELECT failures,enabled FROM org_control")),(3,0))
            f.owner_action("start",goal="Continue after the review.")
            fail()
        f.during = nested
        self.assertTrue(f.process())
        self.assertEqual(tuple(f.one("SELECT failures,issue,next_at,enabled FROM org_control")),(0,"",0,1))
        self.assertEqual(f.usage()["calls"],2)
        self.assertEqual(f.usage()["input_tokens"],2*scripted.USAGE[0])

    def test_hourly_spacing_does_not_strand_owner_mail_arriving_midturn(self):
        f = self.f
        f.update("UPDATE org_control SET budget=48")
        for _ in range(5):
            self.assertTrue(f.tick(after=5))
        def owner_message():
            f.owner_action("message",member_id=f.sent[-1]["you"]["id"],body="Can you clarify that?")
            self.assertFalse(f.process())
        self.assertTrue(f.tick(after=5,during=owner_message))
        self.assertTrue(f.tick(after=5))
        self.assertEqual(f.sent[-1]["you"]["id"],f.sent[-2]["you"]["id"])
        self.assertFalse(f.tick(after=5))

    def test_reserve_keeps_ordinary_work_out_and_both_voice_modes_can_spend_to_limit(self):
        f = self.f
        f.owner_action("stop")
        f.owner_action("start",budget=3,reserve=2)
        self.epoch = f.one("SELECT epoch FROM org_control")[0]
        self.assertTrue(f.tick())
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.one("SELECT next_at FROM org_control")[0],scripted.NOW+store.DAY)
        f.owner_action("ask",member_id="auxpow",body="Which row should change?")
        self.assertTrue(f.process())
        session = self.joined()
        self.assertIsNone(self.decide(session))
        self.assertIsNone(self.decide(session))
        self.assertEqual(self.voice,["organization_reply","standup_conversation"])
        f.ask("engineering")
        self.assertFalse(f.process())
        self.assertEqual(f.usage()["calls"],3)

    def test_reserving_every_call_excludes_old_controls_and_prioritizes_visible_direct_mail(self):
        f = self.f
        f.owner_action("stop")
        f.owner_action("start",budget=3,reserve=3)
        with store.database(f.path,write=True) as db:
            for n in range(7):
                store.event(db,f.now,"owner","review","Review",str(n),peer="coordinator",notify=True)
        self.assertFalse(f.process())
        self.assertEqual(f.usage()["calls"],0)
        item = f.ask("coordinator","Should we change the heading?")
        self.assertTrue(f.process())
        self.assertEqual(f.sent[0]["messages"][0]["id"],item)
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.usage()["calls"],1)
        self.assertTrue(f.rows("SELECT 1 FROM org_events WHERE kind='review' AND unread=1"))
        f.owner_action("stop")
        f.ask("coordinator")
        self.assertFalse(f.process())

    def test_reserve_paces_twelve_ordinary_calls_across_day_and_survives_restart(self):
        f = self.f
        f.update("UPDATE org_control SET budget=16,reserve=4")
        self.assertTrue(f.process())
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.one("SELECT next_at FROM org_control")[0],scripted.NOW+7200)
        f.restart()
        f.swarm.org_parallelism = 3
        self.assertFalse(f.tick(after=7194))
        self.assertTrue(f.tick(after=1))
        self.assertEqual(f.usage()["calls"],2)

    def test_filtered_invitation_cannot_preempt_private_requests_or_churn_reservations(self):
        f = self.f
        f.update("UPDATE org_control SET budget=3,reserve=3")
        item = f.ask("spanish-glossary","Tell us about this marketing campaign.")
        self.assertFalse(f.process())
        self.assertFalse(f.tick(after=5))
        f.ask("protocol","Which section needs a correction?")
        self.assertTrue(f.process())
        self.assertFalse(f.tick(after=5))
        self.assertEqual(f.one("SELECT member_id FROM org_turns")[0],"protocol")
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE id=?",item)[0],1)

    def test_reserve_last_ordinary_slot_race_and_late_owner_message(self):
        f = self.f
        f.update("UPDATE org_control SET budget=4,reserve=3")
        gate = Barrier(3,timeout=8)
        f.before = gate.wait
        with ThreadPoolExecutor(max_workers=3) as pool:
            jobs = [pool.submit(f.process) for _ in range(3)]
            self.assertTrue(all(job.result() for job in jobs))
        self.assertEqual(f.usage()["calls"],1)
        self.assertFalse(f.tick(after=5))
        item = f.ask("protocol")
        def change_mail():
            f.update("UPDATE org_events SET unread=0 WHERE id=?",item)
            f.ask("protocol","A newer question not supplied to this worker.")
        self.assertTrue(f.tick(before=change_mail))
        self.assertEqual(f.usage()["calls"],1)
        self.assertTrue(f.tick())
        self.assertEqual(f.usage()["calls"],2)
        self.assertEqual(f.sent[-1]["messages"][0]["body"],"A newer question not supplied to this worker.")

    def test_reserve_stale_control_cannot_spend_a_slot_claimed_by_voice_midprep(self):
        f = self.f
        f.update("UPDATE org_control SET budget=2,reserve=1")
        with store.database(f.path,write=True) as db:
            store.event(db,f.now,"owner","control","Old instruction","Previous plan",peer="coordinator",notify=True)
        def voice():
            f.owner_action("ask",member_id="auxpow",body="What needs review?")
            self.assertTrue(f.process())
        self.assertTrue(f.tick(before=voice))
        self.assertFalse(f.sent)
        self.assertEqual(self.voice,["organization_reply"])
        self.assertEqual(f.usage()["calls"],1)
        self.assertEqual(f.one("SELECT unread FROM org_events WHERE kind='control'")[0],1)
        self.assertFalse(f.tick(after=5))

    def test_legacy_active_turn_migrates_exclusively_and_slot_and_member_are_unique(self):
        f = self.f
        with store.database(f.path,write=True) as db:
            db.execute("DROP INDEX org_active_member")
            db.execute("DROP INDEX org_active_slot")
            db.execute("""CREATE UNIQUE INDEX org_single_turn ON org_turns((1))
                          WHERE status IN ('preparing','working')""")
            runtime._claim(db,None,f.now)
        store.init(f.path,f.now)
        self.assertFalse(f.process())
        f.now += runtime.LEASE
        with store.database(f.path,write=True) as db:
            _, member, _ = runtime._claim(db,None,f.now,swarm=f.swarm)
            with self.assertRaises(sqlite3.IntegrityError):
                runtime._reserve(db,store.settings(db),member,f.now,slot=runtime.VOICE_SLOT)
            with self.assertRaises(sqlite3.IntegrityError):
                runtime._reserve(db,store.settings(db),"auxpow",f.now,slot=runtime.WORKER_SLOTS[0])
            self.assertIsNone(runtime._claim(db,None,f.now))
            self.assertIsNotNone(runtime._claim(db,None,f.now,swarm=f.swarm))
