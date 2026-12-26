"""Prior explicit owner questions preserve wall-clock wait and authority scope."""
from tests import historical_hosted_receipts as archived
from unittest import TestCase
from studio import cloud_briefing, org_coordination, org_decisions, org_store as store, org_work
from tests import test_org_decisions as route
from tests.historical_workspace_fixture import BRIEF


class OwnerWait(TestCase):
    def setUp(self):
        self.route=route.Decisions()
        self.addCleanup(self.route.doCleanups)
        self.route.setUp()
        self.f=self.route.f

    def wait(self):
        return cloud_briefing.read(self.f.swarm,self.f.now)["owner_wait"]

    def question(self,actor="engineering",draft=False,body=route.QUESTION):
        return self.route.request(actor,draft=draft,direct=True,body=body)

    def test_reading_a_question_does_not_close_or_reset_its_clock(self):
        from studio import org_chat
        self.question(draft=True)
        item,=self.route.work()
        f=self.f
        at=f.now
        with store.database(f.path,write=True) as db:
            org_chat.seen(db,dict(through=item["id"],thread="dm:engineering"))
        f.restart()
        f.now+=7267
        self.assertEqual(self.wait()["oldest_at"],at)
        payload=self.route.payload(item)
        result=self.route.answer(payload)
        f.now+=20
        f.restart()
        self.assertEqual(self.route.answer(payload),result)
        totals=self.wait()
        self.assertEqual((totals["answered_30d"],totals["mean_seconds_30d"]),(1,7267))
        self.assertFalse(self.route.work())

    def test_coordinator_time_not_counted_as_owner_wait(self):
        event=self.route.request()
        f=self.f
        self.assertFalse(self.wait()["open"])
        f.now+=300
        self.route.recommend(event)
        first,=self.route.work()
        f.now+=120
        self.route.answer(self.route.payload(first))
        first_answer=f.now
        self.question("marketing")
        second,=self.route.work()
        self.route.answer(self.route.payload(second))
        self.assertEqual((self.wait()["mean_seconds_30d"],self.wait()["answered_30d"]),(60,2))
        f.now=first_answer+30*store.DAY
        self.assertEqual(self.wait()["answered_30d"],1)

    def test_superseded_work_and_returned_brief_do_not_prove_an_answer(self):
        f=self.f
        self.question(draft=True)
        card,=self.route.work()
        with store.database(f.path,write=True) as db:
            change=org_work.prepare(dict(BRIEF,revision_of=card["work_id"]),{})
            org_work.save(db,f.now,store.member(db,"engineering"),change,[])
        self.assertFalse(self.route.work())
        self.question("marketing")
        other,=self.route.work()
        with store.database(f.path,write=True) as db:
            project=archived.brief(db,f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('event',%s,%s)",(other["id"],project))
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
            change=org_work.prepare(dict(BRIEF,revision_of=card["work_id"]),{})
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


    def test_oversight_only_contains_counts_and_seconds(self):
        from studio import org_outcome_costs
        f=self.f
        self.question()
        f.now+=90
        with store.database(f.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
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


    def test_more_than_one_history_page_counts_every_owner_answer_once(self):
        f=self.f
        with store.database(f.path,write=True) as db:
            for i in range(23):
                when=f.now+i
                key=store.event(db,when,"engineering","owner","Choice",route.QUESTION,attention=True)
                archived.direct(db,when,key)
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
            project=archived.brief(db,f.now,dict(track="engineering",title="Release",body="Check."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('event',%s,%s)",(card["id"],project))
            org_coordination.owner_review(db,f.now,dict(project_id=project,revision=org_coordination.brief(db,project)["revision"],
                                                       decision="archive"))
        f.restart()
        self.assertFalse(self.route.work())
        self.assertEqual(self.wait()["answered_30d"],0)
        with self.assertRaises(store.Conflict):
            self.route.answer(self.route.payload(card))
