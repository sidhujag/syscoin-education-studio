"""Historical reviewed questions and their recommendations preserve exact source pins."""
from tests import historical_hosted_receipts as archived, historical_session_fixture as receipts
from types import SimpleNamespace
from unittest import TestCase
from studio import cloud_briefing, org_chat, org_decisions, org_knowledge, org_store as store
from tests import org_quality_fixture as q, test_org_decisions as route

QUESTION="Should I prepare a client comparison?"
RECOMMEND="Keep this guide internal until the sources have been checked."


class DecisionReview(TestCase):
    def setUp(self):
        self.route=route.Decisions()
        self.addCleanup(self.route.doCleanups)
        self.route.setUp()
        self.f=self.route.f
        with store.database(self.f.path) as db:
            self.tasks=SimpleNamespace(boss=store.member(db,q.AUTHOR)["parent_id"])

    def result(self,actor=q.AUTHOR):
        with store.database(self.f.path,write=True) as db:
            return receipts.seed_completed(db,self.f.now,actor,q.REPORT)

    def withdraw(self,source):
        with store.database(self.f.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,source,now=self.f.now+1))

    def request(self,actor="marketing",*,quality=None):
        return self.route.request(actor,body=QUESTION,job=quality.get("task_id") if quality else None)

    def recommend(self,event,vote,action="escalate"):
        # Reconstruct prior persisted review and recommendation together.
        # No model-call or scheduling fixture is used.
        job=vote.get("task_id") or None
        return self.route.recommend(event,RECOMMEND,action=action,job=job)

    def work(self):
        return self.route.work()

    def submit(self,item):
        return self.f.owner_action("decision",event_id=item["id"],revision=item["revision"],
            member_id=item["lead_id"],work_id=item["work_id"],work_version=item["work_version"],
            body="Keep this draft internal.")

    def stale(self,item):
        f=self.f
        f.restart()
        self.assertNotIn(item["id"],[x["id"] for x in self.work()])
        with store.database(f.path) as db:
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertNotIn(item["revision"],[i["id"] for i in org_chat.inbox(db,f.now)["latest"]
                                              if i["kind"]=="decision"])
            rows=[{"id":item["id"]}]
            snapshot=org_decisions.snapshot(db,rows,f.now)
            self.assertNotIn("escalation",rows[0])
            self.assertNotIn(item["id"],[r["id"] for r in snapshot["history"]])
        with self.assertRaises(store.Conflict):
            cloud_briefing.details(f.swarm,"decision:"+str(item["id"]),f.now)
        with self.assertRaises(store.Conflict):
            self.submit(item)
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE member_id='owner' AND reply_to=%s",item["id"]))


    def test_withdrawal_after_recommendation_rejects_a_previously_open_card(self):
        job,source=self.result("engineering")
        ident=self.request()
        answer=self.recommend(ident,q.vote(job))
        item,=self.work()
        self.assertEqual((item["id"],item["revision"],item["recommendation"]),(ident,answer,RECOMMEND))
        self.assertEqual(tuple(self.f.one("SELECT event,job,source FROM org_decision_reviews")),
                         (answer,job,source))
        self.withdraw(source)
        self.stale(item)


    def test_linked_question_review_withdrawal_in_bulk(self):
        job,source=self.result("engineering")
        ident=self.route.request("marketing",draft=True,body=QUESTION)
        answer=self.recommend(ident,q.vote(job))
        item,=self.work()
        self.assertEqual((item["id"],item["revision"],item["work_version"]),(ident,answer,1))
        self.assertTrue(item["work_id"])
        self.assertEqual(tuple(self.f.one("SELECT event,job,source FROM org_decision_reviews")),(answer,job,source))
        plain=self.route.request("engineering",direct=True)
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
            rows=list(org_decisions._routed(db,self.f.now))
            visible=org_decisions._visible(db,self.f.now,rows,{})
            scalar=[org_decisions._card(db,row) for row in rows if row["id"] in visible]
            self.assertEqual(list(org_decisions.owner_requests(db,self.f.now)),scalar)
            self.assertEqual({card["id"] for card in scalar},{ident,plain})
        self.withdraw(source)
        self.stale(item)
        self.assertEqual([card["id"] for card in self.work()],[plain])


    def paired(self):
        first,one=self.result()
        second,two=self.result("engineering")
        ident=self.request(self.tasks.boss,quality=q.vote(first))
        answer=self.recommend(ident,q.vote(second))
        self.assertCountEqual([tuple(r) for r in self.f.rows("SELECT event,job,source FROM org_decision_reviews")],
                              [(ident,first,one),(answer,second,two)])
        item,=self.work()
        return item,one,two


    def test_current_pair_can_be_answered_once_after_restart(self):
        item,_,_=self.paired()
        self.f.restart()
        self.assertEqual(self.work(),[item])
        self.assertTrue(self.submit(item)["ok"])
        self.assertFalse(self.work())
        with self.assertRaises(store.Conflict):
            self.submit(item)


    def test_withdrawn_original_cannot_be_rescued_by_current_recommendation(self):
        item,one,_=self.paired()
        self.withdraw(one)
        self.stale(item)


    def test_current_original_cannot_rescue_superseded_recommendation(self):
        item,_,two=self.paired()
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,two,title="Later checks",body="The manual was for a different version.",
                                    source="Correction",now=self.f.now)
        self.stale(item)


    def test_deferred_vote_does_not_bind_an_independent_identical_decision(self):
        job,source=self.result("engineering")
        first=self.request()
        self.recommend(first,q.vote(0,outcome="",reason="",complete=False,evidence=[]))
        other=self.request()
        self.recommend(other,q.vote(job))
        cards={r["id"]:r for r in self.work()}
        self.assertEqual(set(cards),{first,other})
        self.withdraw(source)
        self.stale(cards[other])
        self.assertEqual(self.work(),[cards[first]])
        self.assertTrue(self.submit(cards[first])["ok"])


    def test_binding_uses_the_selected_review_not_the_first_visible_result(self):
        other,unrelated=self.result("engineering")
        job,source=self.result("community")
        ident=self.request()
        self.recommend(ident,q.vote(job))
        self.assertNotEqual(other,job)
        item,=self.work()
        self.withdraw(unrelated)
        self.assertEqual(self.work(),[item])
        self.withdraw(source)
        self.stale(item)


    def test_archiving_a_project_that_supplied_the_recommendation_result(self):
        from studio import org_coordination
        job,source=self.result("engineering")
        self.recommend(self.request(),q.vote(job))
        item,=self.work()
        with store.database(self.f.path,write=True) as db:
            project=archived.brief(db,self.f.now,dict(track="engineering",title="Findings",
                                            body="Check the results."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('note',%s,%s)",(source,project))
            revision=org_coordination.brief(db,project)["revision"]
            org_coordination.owner_review(db,self.f.now,dict(project_id=project,revision=revision,decision="archive"))
        self.stale(item)


    def test_internal_direction_has_its_own_pin_and_no_owner_decision(self):
        job,source=self.result("engineering")
        ident=self.request()
        answer=self.recommend(ident,q.vote(job),action="resolve")
        self.assertEqual(tuple(self.f.one("SELECT event,job,source FROM org_decision_reviews")),
                         (answer,job,source))
        self.assertFalse(self.work())
        with store.database(self.f.path) as db:
            self.assertEqual(org_decisions.snapshot(db,[],self.f.now)["history"][0]["body"],RECOMMEND)
        self.withdraw(source)
        with store.database(self.f.path) as db:
            self.assertFalse(org_decisions.snapshot(db,[],self.f.now)["history"])


    def test_owner_approval_forced_to_escalate_also_pins_the_recommendation(self):
        job,source=self.result("engineering")
        ident=self.route.request("marketing",direct=True,body=QUESTION)
        with store.database(self.f.path,write=True) as db:
            org_decisions.queue(db,self.f.now,ident)
        answer=self.recommend(ident,q.vote(job),action="resolve")
        item,=self.work()
        self.assertEqual((item["id"],item["revision"]),(ident,answer))
        self.withdraw(source)
        self.stale(item)
