"""Historical reviewed answers and exact quote visibility, without a model turn."""
from unittest import TestCase
from studio import org_chat, org_knowledge, org_review_links, org_spoken, org_store as store
from tests import test_org_review_memory as reviewed

FACT=reviewed.FACT
ANSWER="The supported conclusion was “"+FACT+"”"
OTHER="Bring the notebooks to tomorrow’s meeting."
ACTOR="engineering"


class DirectReview(TestCase):
    def setUp(self):
        self.t=reviewed.ReviewMemory()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.f=self.t.f
        self.job,self.note=self.t.result()
        self.context=self.t.reviewed(self.job)

    def seed(self,body=ANSWER,actor=ACTOR,*,linked=True):
        with store.database(self.f.path,write=True) as db:
            event=store.event(db,self.f.now,actor,"owner","Archived answer",body)
            if linked:
                org_review_links.bind(db,event,{self.job})
            return event

    def quote(self,ref,actor=ACTOR,body="Please elaborate."):
        with store.database(self.f.path,write=True) as db:
            return store.event(db,self.f.now,"owner","message","Question",body,peer=actor,reply_to=ref,notify=True)

    def item(self,ref,actor=ACTOR):
        with store.database(self.f.path) as db:
            page=org_chat.history(db,self.f.now,"dm:"+actor,owner=True)
            return next(i for i in page["items"] if i["id"]==ref)

    def test_old_bound_answer_and_explicit_quote_withdrawn_without_destroying_receipt(self):
        report=self.seed()
        for i in range(70):
            self.seed(f"Unrelated archived note {i}",linked=False)
        reply=self.quote(report)
        self.assertIn(FACT,self.item(reply)["reply"]["body"])
        self.f.restart()
        self.assertIn(FACT,self.item(reply)["reply"]["body"])
        self.t.withdraw(self.note)
        self.f.restart()
        self.assertNotIn(FACT,str(self.item(reply)))
        with store.database(self.f.path) as db:
            self.assertEqual(org_review_links.hidden(db,[report]),{report})
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=?",(report,)).fetchone()[0],ANSWER)
            self.assertNotIn(FACT,str(org_spoken.history(db,ACTOR,self.f.now)))
        self.f.request.assert_not_called()

    def test_unrelated_or_other_actor_answer_not_retired_by_an_unseen_source(self):
        original=self.seed()
        independent=self.seed(OTHER,linked=False)
        same_words=self.seed(ANSWER,actor="marketing",linked=False)
        self.t.withdraw(self.note)
        self.assertTrue(self.item(original)["held"])
        self.assertEqual(self.item(independent)["body"],OTHER)
        self.assertEqual(self.item(same_words,"marketing")["body"],ANSWER)
        self.assertFalse(self.item(same_words,"marketing").get("held"))

    def test_corrected_source_hides_the_exact_bound_result_and_not_new_text(self):
        first=self.seed()
        quote=self.quote(first)
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.note,now=self.f.now+1,title="Correction",
                body="The trial could not be repeated.",source="Replacement check")
        separate=self.seed("The new result needs verification.",linked=False)
        self.f.restart()
        self.assertTrue(self.item(first)["held"])
        self.assertNotIn(FACT,str(self.item(quote)))
        self.assertEqual(self.item(separate)["body"],"The new result needs verification.")
