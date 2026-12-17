"""A reviewed recommendation and the original question have separate dependencies."""
from unittest import TestCase

from studio import cloud_briefing, org_chat, org_decisions, org_knowledge, org_store as store
from tests import test_org_quality as q, test_org_review_memory as fixture


QUESTION="Should I prepare a client comparison?"
RECOMMEND="Keep this guide internal until the sources have been checked."


class DecisionReview(TestCase):
    def setUp(self):
        t=self.t=fixture.ReviewMemory()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f=t.f
        with store.database(self.f.path,write=True) as db:
            org_decisions.configure(db,self.f.now,dict(enabled=True))

    def request(self,actor="marketing",**extra):
        self.t.turn(actor,signal="delegate",report=QUESTION,**extra)
        return self.f.one("SELECT max(id) FROM org_events WHERE kind='delegate'")[0]

    def recommend(self,event,vote,action="escalate"):
        packet=self.t.turn("coordinator",signal="owner" if action=="escalate" else "progress",
            report="Reviewed the request.",quality=vote,team_decision=dict(action=action,body=RECOMMEND))
        self.assertEqual(packet["decision_request"]["event_id"],event)
        return self.f.one("SELECT answer_id FROM org_decision_queue WHERE event_id=?",event)[0]

    def work(self):
        return [r for r in cloud_briefing.read(self.f.swarm,self.f.now)["items"] if r["category"]=="Decision"]

    def submit(self,item):
        return self.f.owner_action("decision",event_id=item["id"],revision=item["revision"],
            member_id=item["lead_id"],work_id=item["work_id"],work_version=item["work_version"],
            body="Keep this draft internal.")

    def stale(self,item):
        f=self.f
        f.restart()
        self.assertNotIn(item["id"],[x["id"] for x in self.work()])
        with store.database(f.path) as db:
            db.execute("PRAGMA query_only=ON")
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
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE member_id='owner' AND reply_to=?",item["id"]))

    def test_withdrawal_after_recommendation_rejects_a_previously_open_card(self):
        job,source=self.t.result("engineering")
        ident=self.request()
        answer=self.recommend(ident,q.vote(job))
        item,=self.work()
        self.assertEqual((item["id"],item["revision"],item["recommendation"]),(ident,answer,RECOMMEND))
        self.assertEqual(tuple(self.f.one("SELECT event,job,source FROM org_decision_reviews")),
                         (answer,job,source))
        self.t.withdraw(source)
        self.stale(item)

    def recalled_direction(self,action,*,independent=False):
        job,source=self.t.result("engineering")
        self.t.turn("coordinator",quality=q.vote(job),memory=fixture.FACT)
        ident=self.request()
        body=RECOMMEND if independent else "Use this observation. "+fixture.FACT
        packet=self.t.turn("coordinator",signal="progress",report="Reviewed the question.",
                           team_decision=dict(action=action,body=body))
        self.assertEqual(packet["decision_request"]["event_id"],ident)
        self.assertIn(fixture.FACT,str(packet["memory"]))
        return source,body

    def test_old_finding_copied_to_a_recommendation_disables_the_open_card_on_withdrawal(self):
        source,body=self.recalled_direction("escalate")
        item,=self.work()
        self.assertEqual(item["recommendation"],body)
        self.t.withdraw(source)
        self.stale(item)

    def test_old_finding_copied_to_a_private_direction_is_withheld_on_withdrawal(self):
        source,body=self.recalled_direction("resolve")
        self.t.withdraw(source)
        self.f.restart()
        self.assertNotIn(body,str(self.t.turn("marketing","Any guidance?")))

    def test_recalling_a_finding_does_not_bind_a_separate_recommendation(self):
        source,_=self.recalled_direction("escalate",independent=True)
        item,=self.work()
        self.t.withdraw(source)
        self.f.restart()
        self.assertEqual(self.work(),[item])
        self.assertTrue(self.submit(item)["ok"])

    def test_a_failed_colleague_delivery_cannot_detach_a_pending_question_from_its_evidence(self):
        from tests.test_org_runtime import mail
        job,source=self.t.result()
        self.t.turn(self.t.boss,quality=q.vote(job),messages=[mail("engineering","Check this. "+fixture.FACT)])
        packet=self.t.turn("engineering","Ask Aster about these examples.",signal="delegate",
            report=QUESTION+" "+fixture.FACT,messages=[mail(self.t.boss,v) for v in ("First.","Second.","Third.")])
        self.assertIn(fixture.FACT,str(packet["messages"]))
        self.assertTrue(self.f.rows("SELECT 1 FROM org_events WHERE title='Waiting on a reply'"))
        with store.database(self.f.path) as db:
            self.assertIsNotNone(org_decisions.pending(db,self.f.now))
        self.t.withdraw(source)
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertIsNone(org_decisions.pending(db,self.f.now))

    def paired(self):
        first,one=self.t.result()
        second,two=self.t.result("engineering")
        ident=self.request(self.t.boss,quality=q.vote(first))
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
        self.t.withdraw(one)
        self.stale(item)

    def test_current_original_cannot_rescue_superseded_recommendation(self):
        item,_,two=self.paired()
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,two,title="Later checks",body="The manual was for a different version.",
                                    source="Correction",now=self.f.now)
        self.stale(item)

    def test_deferred_vote_does_not_bind_an_independent_identical_decision(self):
        job,source=self.t.result("engineering")
        first=self.request()
        self.recommend(first,q.vote(0,outcome="",reason="",complete=False,evidence=[]))
        other=self.request()
        self.recommend(other,q.vote(job))
        cards={r["id"]:r for r in self.work()}
        self.assertEqual(set(cards),{first,other})
        self.t.withdraw(source)
        self.stale(cards[other])
        self.assertEqual(self.work(),[cards[first]])
        self.assertTrue(self.submit(cards[first])["ok"])

    def test_binding_uses_the_selected_review_not_the_first_visible_result(self):
        other,unrelated=self.t.result("engineering")
        job,source=self.t.result("community")
        ident=self.request()
        self.recommend(ident,q.vote(job))
        self.assertCountEqual([r["task_id"] for r in self.f.sent[-1]["quality_inbox"]],[other,job])
        item,=self.work()
        self.t.withdraw(unrelated)
        self.assertEqual(self.work(),[item])
        self.t.withdraw(source)
        self.stale(item)

    def test_archiving_a_project_that_supplied_the_recommendation_result(self):
        from studio import org_coordination
        job,source=self.t.result("engineering")
        self.recommend(self.request(),q.vote(job))
        item,=self.work()
        with store.database(self.f.path,write=True) as db:
            project=org_coordination.create(db,self.f.now,dict(track="engineering",title="Findings",
                                            body="Check the results."))["project_id"]
            db.execute("INSERT INTO org_brief_links VALUES('note',?,?)",(source,project))
            revision=org_coordination.brief(db,project)["revision"]
            org_coordination.owner_review(db,self.f.now,dict(project_id=project,revision=revision,decision="archive"))
        self.stale(item)

    def test_rejected_review_does_not_publish_a_recommendation_or_consume_the_question(self):
        job,_=self.t.result("engineering")
        ident=self.request()
        self.assertIsNone(self.recommend(ident,q.vote(job,evidence=q.EVIDENCE[:1])))
        self.assertFalse(self.work())
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE body=?",RECOMMEND))
        self.f.now=self.f.one("SELECT retry_at FROM org_decision_queue WHERE event_id=?",ident)[0]
        answer=self.recommend(ident,q.vote(job))
        self.assertEqual(self.work()[0]["revision"],answer)

    def test_internal_direction_has_its_own_pin_and_no_owner_decision(self):
        job,source=self.t.result("engineering")
        ident=self.request()
        answer=self.recommend(ident,q.vote(job),action="resolve")
        self.assertEqual(tuple(self.f.one("SELECT event,job,source FROM org_decision_reviews")),
                         (answer,job,source))
        self.assertFalse(self.work())
        with store.database(self.f.path) as db:
            self.assertEqual(org_decisions.snapshot(db,[],self.f.now)["history"][0]["body"],RECOMMEND)
        self.t.withdraw(source)
        with store.database(self.f.path) as db:
            self.assertFalse(org_decisions.snapshot(db,[],self.f.now)["history"])

    def test_owner_approval_forced_to_escalate_also_pins_the_recommendation(self):
        job,source=self.t.result("engineering")
        self.t.turn("marketing",signal="owner",report=QUESTION)
        ident=self.f.one("SELECT id FROM org_events WHERE kind='owner' AND attention=1")[0]
        with store.database(self.f.path,write=True) as db:
            org_decisions.queue(db,self.f.now,ident)
        answer=self.recommend(ident,q.vote(job),action="resolve")
        item,=self.work()
        self.assertEqual((item["id"],item["revision"]),(ident,answer))
        self.t.withdraw(source)
        self.stale(item)
