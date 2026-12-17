"""Private permission receipts and independent answers on the offline hosted worker."""
from unittest import TestCase

from studio import org_chat, org_store as store
from tests import test_org_access as access


PAUSE="Pause permission 1 because verification failed."
QUESTION="For 17 sessions of 4 developers each, how many seats do we need?"
ANSWER="Reserve 68 seats for the developer sessions."
CLAIM="I have paused the permission."
OTHER="What time does the review start?"


class PauseAnswers(TestCase):
    def setUp(self):
        self.case=case=access.MemberAccess()
        self.addCleanup(case.doCleanups)
        case.setUp()
        case.grant("rpc")
        case.grant("marketing","second")
        self.w=case.worker

    def history(self):
        with self.case.db() as db:
            items=org_chat.history(db,self.w.f.now,"dm:coordinator",owner=True)["items"]
        self.assertNotIn(CLAIM,str(items))
        return [(item["answers"],item["body"]) for item in items if item["answers"]]

    def send(self,*questions,answer=ANSWER,stale=False,legacy=False):
        with self.case.db() as db:
            ids=[store.event(db,self.case.now,"owner","message","Question",body,
                             peer="coordinator",notify=True) for body in questions]
        pause=next((key for key,q in zip(ids,questions) if PAUSE in q),0)
        target=next((key for key,q in zip(ids,questions) if QUESTION in q),0)
        choice=dict(access.PAUSE,revision=2 if stale else 1)
        result=dict(access.scripted.END,pause_grant=choice,report=CLAIM,other_answer=answer,follow_up="")
        if len(ids)>1:
            result["other_answer_for"]=target if answer else 0
            if not legacy:
                result["pause_question"]=pause
        self.w.replies=[access.search("@access"),access.http.response(result)]
        rows=self.w.send(urgent=False,budget=12)
        self.assertEqual([(r["status"],r["charged"]) for r in rows],[("completed",1)]*2)
        schema=self.w.wire()[-1]["text"]["format"]["schema"]
        if len(ids)>1:
            for name in ("pause_question","other_answer_for"):
                self.assertIn(name,schema["required"])
                self.assertCountEqual(schema["properties"][name]["enum"],[0,*ids])
        self.w.f.now+=30
        store.init(self.case.path,self.w.f.now)
        self.assertEqual({g["id"]:g["status"] for g in self.case.grants()},
                         {1:"active" if stale else "paused",2:"active"})
        return ids

    def split(self,*questions,stale=False,legacy=False):
        ids=self.send(*questions,stale=stale,legacy=legacy)
        items=self.history()
        self.assertEqual(len(items),2)
        self.assertIn(([ids[questions.index(QUESTION)]],ANSWER),items)
        receipt,=[body for keys,body in items if keys==[ids[questions.index(PAUSE)]]]
        self.assertIn("No permission was paused" if stale else "Permission #1 paused",receipt)
        self.assertNotIn(ANSWER,receipt)

    def test_pause_first(self):
        self.split(PAUSE,QUESTION)

    def test_pause_second(self):
        self.split(QUESTION,PAUSE)

    def test_prior_two_message_reply_with_only_answer_selector(self):
        self.split(QUESTION,PAUSE,legacy=True)

    def test_stale_pause_preserves_separate_answer(self):
        self.split(PAUSE,QUESTION,stale=True)

    def test_combined_question_keeps_one_answer(self):
        key,=self.send(PAUSE+" "+QUESTION)
        (keys,body),=self.history()
        self.assertEqual(keys,[key])
        self.assertIn("Permission #1 paused",body)
        self.assertEqual(body.count(ANSWER),1)

    def test_third_question_keeps_its_own_turn(self):
        ids=self.send(PAUSE,OTHER,QUESTION)
        self.assertEqual([m[0] for m in self.history()],[[ids[0]],[ids[2]]])
        with self.case.db() as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(ids[1],)).fetchone()[0],1)

    def test_both_selectors_can_target_the_same_question(self):
        other,key=self.send(OTHER,PAUSE+" "+QUESTION)
        (keys,body),=self.history()
        self.assertEqual(keys,[key])
        self.assertIn("Permission #1 paused",body)
        self.assertEqual(body.count(ANSWER),1)
        with self.case.db() as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(other,)).fetchone()[0],1)

    def test_independent_pause_is_not_an_answer_to_owner_mail(self):
        key,other=self.send(QUESTION,OTHER)
        self.assertEqual(self.history(),[([key],ANSWER)])
        with self.case.db() as db:
            self.assertEqual(db.execute("SELECT unread FROM org_events WHERE id=?",(other,)).fetchone()[0],1)

    def test_copied_claim_leaves_question_available_after_restart(self):
        question,pause=self.send(QUESTION,PAUSE,answer=CLAIM)
        self.assertEqual([keys for keys,_ in self.history()],[[pause]])
        self.w.f.http.reset_mock()
        self.w.replies=[access.http.response(dict(access.scripted.END,pause_grant=None,report=ANSWER))]
        rows=self.w.send(urgent=False,budget=12)
        self.assertEqual(len(rows),3)
        self.assertEqual(rows[-1]["status"],"completed")
        self.assertIn(([question],ANSWER),self.history())
        with self.case.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_grant_pauses").fetchone()[0],1)
