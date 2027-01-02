"""Current decision routing and independent owner approval receipts."""
from unittest import TestCase
from studio import cloud_briefing, org_chat, org_decisions, org_store as store, org_work
from tests import shared_receipt_fixture as archived, test_org_decisions as route
from tests.historical_workspace_fixture import BRIEF

QUESTION="Should I prepare a client comparison?"
RECOMMEND="Keep this guide internal until the sources have been checked."


class DecisionReview(TestCase):
    def setUp(self):
        self.route=route.Decisions()
        self.addCleanup(self.route.doCleanups)
        self.route.setUp()
        self.f=self.route.f

    def recommend(self,event,action="escalate"):
        return self.route.recommend(event,RECOMMEND,action=action)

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
        with self.assertRaises(store.Conflict):
            cloud_briefing.details(f.swarm,"decision:"+str(item["id"]),f.now)
        with self.assertRaises(store.Conflict):
            self.submit(item)
        self.assertFalse(f.rows("SELECT id FROM org_events WHERE member_id='owner' AND reply_to=%s",item["id"]))

    def test_current_recommendation_can_be_answered_once_after_restart(self):
        ident=self.route.request("marketing",body=QUESTION)
        answer=self.recommend(ident)
        item,=self.work()
        self.assertEqual((item["id"],item["revision"],item["recommendation"]),(ident,answer,RECOMMEND))
        self.f.restart()
        self.assertEqual(self.work(),[item])
        self.assertTrue(self.submit(item)["ok"])
        self.assertFalse(self.work())
        with self.assertRaises(store.Conflict):
            self.submit(item)

    def test_linked_question_newer_work_is_unavailable_in_bulk(self):
        ident=self.route.request("marketing",draft=True,body=QUESTION)
        answer=self.recommend(ident)
        item,=self.work()
        self.assertEqual((item["id"],item["revision"],item["work_version"]),(ident,answer,1))
        self.assertTrue(item["work_id"])
        plain=self.route.request("engineering",direct=True)
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SHOW transaction_isolation").fetchone()[0],"repeatable read")
            rows=list(org_decisions._routed(db,self.f.now))
            visible=org_decisions._visible(db,self.f.now,rows,{})
            scalar=[org_decisions._card(db,row) for row in rows if row["id"] in visible]
            self.assertEqual(list(org_decisions.owner_requests(db,self.f.now)),scalar)
            self.assertEqual({card["id"] for card in scalar},{ident,plain})
        with store.database(self.f.path,write=True) as db:
            change=org_work.prepare(dict(BRIEF,revision_of=item["work_id"]),{})
            org_work.save(db,self.f.now,store.member(db,"marketing"),change,[])
        self.stale(item)
        self.assertEqual([card["id"] for card in self.work()],[plain])

    def test_simulated_recommendation_does_not_bind_independent_identical_question(self):
        first=self.route.request("marketing",body=QUESTION)
        self.recommend(first)
        other=self.route.request("marketing",body=QUESTION)
        answer=self.recommend(other)
        cards={r["id"]:r for r in self.work()}
        self.assertEqual(set(cards),{first,other})
        self.f.update("INSERT INTO org_simulated_events VALUES(%s)",answer)
        self.stale(cards[other])
        self.assertEqual(self.work(),[cards[first]])
        self.assertTrue(self.submit(cards[first])["ok"])

    def test_internal_direction_has_no_owner_decision(self):
        ident=self.route.request("marketing",body=QUESTION)
        answer=self.recommend(ident,action="resolve")
        self.assertFalse(self.work())
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=%s",(answer,)).fetchone()[0],RECOMMEND)
            self.assertEqual(org_decisions.owner_board(db,self.f.now)[1]["history"],[])
        self.f.update("INSERT INTO org_simulated_events VALUES(%s)",answer)
        with store.database(self.f.path) as db:
            self.assertEqual(org_decisions.owner_board(db,self.f.now)[1]["history"],[])

    def test_historical_owner_recommendation_remains_owner_decision(self):
        ident=self.route.request("marketing",direct=True,body=QUESTION)
        with store.database(self.f.path,write=True) as db:
            archived.queued(db,self.f.now,ident)
        answer=self.recommend(ident,action="escalate")
        item,=self.work()
        self.assertEqual((item["id"],item["revision"]),(ident,answer))
        self.assertEqual(item["route"],"escalate")
        self.assertTrue(self.submit(item)["ok"])
        self.assertFalse(self.work())
