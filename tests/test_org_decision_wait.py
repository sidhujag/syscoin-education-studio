"""Offline direction timings on the actual hosted worker, owner reads and durable replies."""
import json
from unittest import TestCase

from studio import (cloud_briefing, cloud_view, org_chat, org_coordination, org_decisions,
                    org_store as store, org_work)
from tests import test_org_decisions as route, test_org_decision_review as review
from tests import test_org_quality as quality, test_org_runtime as turns
from tests.test_org_paired_answers import TASK


class OwnerWait(TestCase):
    def fixture(self,cls):
        test=cls()
        self.addCleanup(test.doCleanups)
        test.setUp()
        return test

    def setUp(self):
        self.route=self.fixture(route.Decisions)
        self.f=self.route.f

    def wait(self):
        return cloud_briefing.read(self.f.swarm,self.f.now)["owner_wait"]

    def question(self,actor="engineering",draft=False,body=route.QUESTION,signal="owner",**extra):
        f=self.f
        f.update("UPDATE org_minds SET next_at=? WHERE id=?",f.now,actor)
        self.assertTrue(f.tick(after=5,signal=signal,title="Private choice",report=body,
                               decision_work=-1 if draft else 0,
                               deliverable=turns.BRIEF if draft else {},**extra))
        self.assertEqual(f.sent[-1]["you"]["id"],actor)

    def _enable_task(self):
        from studio import org_sessions
        f=self.f
        f.swarm.org_cloud_engineering=True
        model=f.swarm.org_api_model
        with store.database(f.path,write=True) as db:
            org_sessions.configure(db,f.now,dict(revision=0,daily=100,model=model,key_revision=1,
                confirm_spend=True),model=model,key_revision=1)

    def _read_proactive_question(self,**extra):
        f=self.f
        self.question(**extra)
        card,=self.route.work()
        self.assertEqual((card["route"],card["question"],card["updated_at"]),("direct",route.QUESTION,f.now))
        with store.database(f.path,write=True) as db:
            org_chat.seen(db,dict(through=card["id"],thread="dm:engineering"))
        f.restart()
        self.assertEqual(self.route.work(),[card])
        self.assertEqual((self.wait()["open"],self.wait()["oldest_at"]),(1,f.now))
        inbox=self.route.inbox()
        self.assertEqual(inbox["unread"],1)
        self.assertEqual(inbox["latest"][0]["kind"],"decision")
        return card

    def test_expiring_an_independent_task_keeps_the_original_owner_clock(self):
        from studio import cloud_sessions, org_sessions
        self._enable_task()
        card=self._read_proactive_question(task=TASK)
        f=self.f
        job=f.one("SELECT * FROM org_sessions")
        f.swarm.org_parallelism=1
        self.assertEqual(job["state"],"queued")
        with store.database(f.path) as db:
            self.assertTrue(org_sessions.valid(db,job,org_sessions.deadline(job)-1,f.swarm))
        f.now=org_sessions.deadline(job)
        self.assertIsNone(cloud_sessions._claim(f.swarm,lambda:f.now))
        self.assertEqual(f.one("SELECT state FROM org_sessions")[0],"cancelled")
        f.restart()
        self.assertEqual(self.route.work(),[card])
        self.assertEqual(self.wait()["oldest_at"],card["updated_at"])
        self.route.answer(self.route.payload(card))
        self.assertEqual(self.wait()["mean_seconds_30d"],org_sessions.QUICK_WINDOW)

    def test_answer_does_not_reschedule_the_task_or_repeat_a_handoff(self):
        f=self.f
        self._enable_task()
        card=self._read_proactive_question(task=TASK,messages=[turns.mail("protocol")])
        job=dict(f.one("SELECT * FROM org_sessions"))
        f.now+=43
        self.route.answer(self.route.payload(card))
        f.restart()
        self.assertEqual([dict(row) for row in f.rows("SELECT * FROM org_sessions")],[job])
        self.assertEqual(f.one("SELECT count(*) FROM org_events WHERE kind='handoff'")[0],1)
        self.assertEqual(self.wait()["mean_seconds_30d"],43)

    def test_task_in_an_ordinary_dm_reply_is_not_a_proactive_question(self):
        self._enable_task()
        self.f.ask("engineering","Can you review the examples?")
        self.question(task=TASK)
        self.assertEqual(self.f.one("SELECT state FROM org_sessions")[0],"queued")
        self.assertFalse(self.route.work())
        self.assertFalse(self.wait()["open"])

    def test_blank_contact_slot_does_not_hide_the_owner_question(self):
        self._read_proactive_question(messages=[dict(to="protocol",subject="",body="")])
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE kind='handoff'"))

    def test_owner_answer_leaves_an_independent_handoff_pending(self):
        card=self._read_proactive_question(messages=[turns.mail("protocol")])
        payload=self.route.payload(card)
        receipt=self.route.answer(payload)
        self.f.restart()
        self.assertEqual(self.route.answer(payload),receipt)
        self.assertEqual(self.wait()["answered_30d"],1)
        self.assertFalse(self.route.work())
        self.assertEqual(self.f.one("SELECT count(*) FROM org_events WHERE kind='handoff' AND unread=1")[0],1)

    def test_failed_handoff_does_not_expose_an_ambiguous_decision(self):
        self.question(messages=[turns.mail("protocol"),turns.mail("protocol")])
        self.assertTrue(self.f.rows("SELECT id FROM org_events WHERE kind='returned' AND title='Already sent'"))
        self.assertFalse(self.route.work())
        self.assertFalse(self.wait()["open"])

    def test_rejected_task_does_not_start_a_direct_wait(self):
        self._enable_task()
        self.question(task=dict(TASK,cents=101))
        self.assertFalse(self.f.rows("SELECT id FROM org_sessions"))
        self.assertFalse(self.route.work())
        self.assertFalse(self.wait()["open"])

    def test_explicit_direct_request_shared_once_across_inbox_work_stopped_and_retry(self):
        f=self.f
        self.question(draft=True)
        card,=self.route.work()
        start=f.now
        self.assertEqual((card["route"],card["updated_at"],card["revision"],card["recommendation"]),
                         ("direct",start,card["id"],""))
        self.assertEqual(self.route.inbox()["unread"],1)
        with store.database(f.path,write=True) as db:
            org_chat.seen(db,dict(through=card["id"],thread="dm:engineering"))
        f.stop()
        f.restart()
        f.now+=7267
        self.assertEqual(self.route.inbox()["unread"],1)
        self.assertEqual(self.wait()["oldest_at"],start)
        detail=cloud_briefing.details(f.swarm,"decision:"+str(card["id"]),f.now)
        self.assertEqual(detail["work"]["title"],turns.BRIEF["title"])
        payload=self.route.payload(card)
        for field in ("revision","member_id","work_version"):
            with self.assertRaises(store.Conflict):
                self.route.answer(dict(payload,**{field:"marketing" if field=="member_id" else 99}))
        self.assertEqual(self.wait()["open"],1)
        result=self.route.answer(payload)
        f.now+=20
        f.restart()
        self.assertEqual(self.route.answer(payload),result)
        self.assertFalse(self.route.work())
        self.assertFalse(self.route.inbox()["unread"])
        self.assertEqual(f.usage()["calls"],1)
        totals=self.wait()
        self.assertEqual((totals["answered_30d"],totals["mean_seconds_30d"]),(1,7267))
        entry,=totals["history"]
        self.assertEqual((entry["status"],entry["requested_at"],entry["answered_at"],entry["wait_seconds"]),
                         ("answered",start,start+7267,7267))
        self.assertNotIn(route.DIRECTION,json.dumps(totals))
        preview=cloud_view.snapshot(f.swarm,now=f.now)
        self.assertNotIn("owner_wait",preview)
        self.assertNotIn("Private choice",json.dumps(preview))

    def test_aster_delay_not_counted_twice_rolls_off_by_exact_answer_time(self):
        f=self.f
        self.route.request()
        self.assertFalse(self.wait()["open"])
        self.assertTrue(f.tick(after=305,team_decision=dict(action="escalate",body=route.RECOMMEND)))
        first,=self.route.work()
        self.assertEqual(self.wait()["oldest_at"],f.now)
        f.now+=120
        self.route.answer(self.route.payload(first))
        first_answer=f.now
        self.assertTrue(f.tick(after=5,report="Understood."))
        self.question("marketing")
        second,=self.route.work()
        self.route.answer(self.route.payload(second))
        self.assertEqual((self.wait()["mean_seconds_30d"],self.wait()["answered_30d"]),(60,2))
        self.assertEqual([r["wait_seconds"] for r in self.wait()["history"]],[0,120])
        f.now=first_answer+30*store.DAY
        self.assertEqual((self.wait()["mean_seconds_30d"],self.wait()["answered_30d"]),(0,1))
        f.now+=10
        self.assertIsNone(self.wait()["mean_seconds_30d"])
        self.assertFalse(self.wait()["history"])

    def test_superseded_work_and_returned_brief_do_not_prove_an_answer(self):
        f=self.f
        self.question(draft=True)
        card,=self.route.work()
        with store.database(f.path,write=True) as db:
            change=org_work.prepare(dict(turns.BRIEF,revision_of=card["work_id"]),{})
            org_work.save(db,f.now,store.member(db,"engineering"),change,[])
        self.assertFalse(self.route.work())
        self.question("marketing")
        other,=self.route.work()
        with store.database(f.path,write=True) as db:
            project=org_coordination.create(db,f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('event',?,?)",(other["id"],project))
            org_coordination.owner_review(db,f.now,dict(project_id=project,revision=org_coordination.brief(db,project)["revision"],
                                                       decision="return",body="Change the scope."))
        self.assertEqual(self.wait()["superseded_30d"],2)
        self.assertEqual(self.wait()["answered_30d"],0)
        self.assertNotIn("Private choice",str(self.wait()))
        with self.assertRaises(store.Conflict):
            self.route.answer(self.route.payload(other))

    def test_answer_survives_later_revision_but_grants_no_authority(self):
        from studio import org_grants
        f=self.f
        self.question(draft=True)
        card,=self.route.work()
        with store.database(f.path,write=True) as db:
            org_grants.install(db)
        f.now+=8
        self.route.answer(dict(self.route.payload(card),body="Publish this release."))
        with store.database(f.path,write=True) as db:
            self.assertEqual(org_grants.view(db,f.now),[])
            self.assertFalse(db.execute("SELECT 1 FROM org_grant_claims").fetchone())
            change=org_work.prepare(dict(turns.BRIEF,revision_of=card["work_id"]),{})
            org_work.save(db,f.now,store.member(db,"engineering"),change,[])
        f.restart()
        self.assertEqual(self.wait()["mean_seconds_30d"],8)
        self.assertFalse(self.route.work())
        with self.assertRaises(store.Conflict):
            self.route.answer(dict(self.route.payload(card),request_id="late"))

    def test_retired_requester_is_unavailable_and_not_forwarded_to_successor(self):
        self.question()
        card,=self.route.work()
        with store.database(self.f.path,write=True) as db:
            store.retire(db,self.f.now,store.member(db,"engineering"),"Change lead.",True)
        self.assertFalse(self.route.work())
        self.assertEqual(self.wait()["history"],[dict(id=card["id"],status="unavailable")])
        self.assertIsNone(self.wait()["mean_seconds_30d"])

    def test_withdrawn_evidence_drops_answer_and_title_from_owner_timing_history(self):
        test=self.fixture(review.DecisionReview)
        self.f=test.f
        job,source=test.t.result("engineering")
        ident=test.request()
        test.recommend(ident,quality.vote(job))
        card,=test.work()
        self.f.now+=65
        test.submit(card)
        self.assertEqual(self.wait()["mean_seconds_30d"],65)
        test.t.withdraw(source)
        self.f.restart()
        after=self.wait()
        self.assertEqual((after["answered_30d"],after["unavailable"]),(0,1))
        self.assertEqual(after["history"],[dict(id=ident,status="unavailable")])

    def test_unmarked_legacy_chat_notice_and_manager_responses_stay_out(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            old=store.event(db,f.now,"engineering","owner","Earlier question",route.QUESTION,attention=True)
            store.event(db,f.now,"owner","message","Answer",route.DIRECTION,peer="engineering",reply_to=old)
        f.restart()
        self.question("coordinator",body="Could you connect an inbox provider for calendar invitations?")
        self.question("marketing",signal="progress",body="Please check the draft?")
        f.ask("protocol","Please check my note.")
        self.question("protocol",body="I have reviewed it.")
        with store.database(f.path,write=True) as db:
            store.event(db,f.now,"engineering","handoff","Manager request","Confirm this work.",
                        peer="rpc",notify=True)
        self.question("rpc",body="I checked this.")
        self.assertTrue(any(m["kind"]=="handoff" for m in f.sent[-1]["messages"]))
        self.assertFalse(self.route.work())
        self.assertFalse(any(r["kind"]=="decision" for r in self.route.inbox()["latest"]))
        self.assertFalse(self.wait()["history"])

    def test_oversight_only_contains_counts_and_seconds(self):
        from studio import org_outcome_costs
        f=self.f
        self.question()
        f.now+=90
        with store.database(f.path) as db:
            db.execute("PRAGMA query_only=ON")
            expected=org_decisions.wait_summary(db,f.now)
            self.assertEqual(org_outcome_costs.oversight(db,f.now)["progress"],{"owner_wait":expected})
            self.assertEqual(org_decisions.wait_summary(db,f.now),
                dict(open=1,oldest_seconds=90,answered_30d=0,mean_seconds_30d=None,
                     superseded_30d=0,unavailable=0))
        self.route.answer(self.route.payload(self.route.work()[0]))
        f.restart()
        with store.database(f.path) as db:
            self.assertEqual(org_outcome_costs.oversight(db,f.now)["progress"]["owner_wait"]["mean_seconds_30d"],90)
            self.assertEqual(org_decisions.wait_summary(db,f.now),
                dict(open=0,oldest_seconds=None,answered_30d=1,mean_seconds_30d=90,
                     superseded_30d=0,unavailable=0))

    def test_deliberate_second_opinion_supersedes_direct_action_without_duplicate(self):
        f=self.f
        self.question()
        direct,=self.route.work()
        with store.database(f.path,write=True) as db:
            org_decisions.queue(db,f.now,direct["id"])
        self.assertFalse(self.wait()["open"])
        self.assertTrue(f.tick(after=60,team_decision=dict(action="resolve",body=route.RECOMMEND)))
        card,=self.route.work()
        self.assertEqual(card["route"],"escalate")
        self.assertEqual(self.wait()["open"],1)
        self.assertEqual(self.wait()["oldest_at"],f.now)
        self.assertEqual(self.route.inbox()["unread"],1)
        with self.assertRaises(store.Conflict):
            self.route.answer(self.route.payload(direct))

    def test_private_owner_http_read_and_repeated_send_only(self):
        from tests import test_cloud_learning as gateway
        if getattr(gateway.OwnerRoute,"__unittest_skip__",False):
            self.skipTest("Hosted HTTP dependencies required.")
        self.question()
        f=self.f
        c=self.fixture(gateway.OwnerRoute)
        c.swarm=f.swarm
        c.restart()
        c.now=f.now+30
        data=c.http(op="briefing")
        self.assertEqual(data["owner_wait"]["open"],1)
        card,=data["items"]
        detail="briefing&item=decision:"+str(card["id"])
        self.assertEqual(c.http(op=detail),card)
        payload=self.route.payload(card)
        del payload["action"]
        for role,status in (("anonymous",401),("viewer",403)):
            for page in ("briefing",detail):
                c.http(session=role,op=page,status=status)
            c.http(payload,session=role,op="decision",status=status)
        saved=c.http(payload,op="decision")
        c.restart()
        self.assertEqual(saved,c.http(payload,op="decision"))
        self.assertEqual(c.http(op="briefing")["owner_wait"]["mean_seconds_30d"],30)
        c.http(op=detail,status=409)

    def test_more_than_one_history_page_counts_every_owner_answer_once(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            for i in range(23):
                when=f.now+i
                key=store.event(db,when,"engineering","owner","Choice",route.QUESTION,attention=True)
                org_decisions.direct(db,when,key,dict(messages=[]),dict(signal="owner",report=route.QUESTION))
                if i:
                    org_decisions.owner_answer(db,when+i,dict(event_id=key,revision=key,member_id="engineering",
                        work_id=0,work_version=0,body="Hold."))
        f.now+=60
        totals=self.wait()
        self.assertEqual((totals["open"],totals["answered_30d"],totals["mean_seconds_30d"]),(1,22,12))
        self.assertEqual(len(totals["history"]),20)
        self.assertEqual(len({r["id"] for r in totals["history"]}),20)
        f.now+=31*store.DAY
        self.assertEqual(self.wait()["open"],1)
        self.assertFalse(self.wait()["history"])

    def test_owner_ask_with_paused_evidence_is_never_answered(self):
        self.question()
        f=self.f
        card,=self.route.work()
        with store.database(f.path,write=True) as db:
            project=org_coordination.create(db,f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('event',?,?)",(card["id"],project))
            org_coordination.owner_review(db,f.now,dict(project_id=project,revision=org_coordination.brief(db,project)["revision"],
                                                       decision="archive"))
        f.restart()
        self.assertFalse(self.route.work())
        self.assertEqual(self.wait()["answered_30d"],0)
        with self.assertRaises(store.Conflict):
            self.route.answer(self.route.payload(card))
