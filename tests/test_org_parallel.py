"""Isolated worker, participant and owner-question scheduling with scripted sends."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

from studio import org_meet, org_meet_console as console, org_meet_memory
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
