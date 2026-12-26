"""Historical reviewed answers and exact quote visibility, without a model turn."""
from unittest import TestCase
from studio import org_chat, org_knowledge, org_review_links, org_spoken, org_store as store
from tests import historical_workspace_fixture as historical, historical_session_fixture as receipts

FACT="Red v12 returned a block hash."
ANSWER="The supported conclusion was “"+FACT+"”"
OTHER="Bring the notebooks to tomorrow’s meeting."
ACTOR="engineering"


class DirectReview(TestCase):
    def setUp(self):
        self.f=f=historical.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        # This reader consumes one already completed archived session and
        # its exact source note. Never configure hosted quality or steering,
        # start a scheduler, dispatch a turn, or infer a historical review.
        with store.database(f.path,write=True) as db:
            receipts.install(db,include_workflow=False)
            who=store.member(db,ACTOR)
            self.note=store.remember(db,f.now,ACTOR,"personal",who,"note",
                "Reviewed result",FACT,"Historical exact reviewed receipt")
            turn=db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,finished_at)
                VALUES(%s,0,%s,%s,'historical-fixture','completed',%s) RETURNING id""",
                (ACTOR,f.now,f.now,f.now)).fetchone()[0]
            event=store.event(db,f.now,ACTOR,"session","Archived reviewed result","Completed historical check.")
            self.job=db.execute("""INSERT INTO org_sessions(turn,actor,sector,model,nonce,epoch,revision,
                title,kind,brief,helpers,cents,created,updated,state,event_id,answer,note)
                VALUES(%s,%s,%s,'historical-fixture','review-fixture',0,1,'Reviewed result','check',
                'Exact archived check',0,0,%s,%s,'completed',%s,%s,%s) RETURNING id""",
                (turn,ACTOR,who["sector"],f.now,f.now,event,FACT,self.note)).fetchone()[0]

    def withdraw(self):
        with store.database(self.f.path,write=True) as db:
            self.assertTrue(org_knowledge.withdraw(db,self.note,now=self.f.now+1))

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
        self.withdraw()
        self.f.restart()
        self.assertNotIn(FACT,str(self.item(reply)))
        with store.database(self.f.path) as db:
            self.assertEqual(org_review_links.hidden(db,[report]),{report})
            self.assertEqual(db.execute("SELECT body FROM org_events WHERE id=%s",(report,)).fetchone()[0],ANSWER)
            self.assertNotIn(FACT,str(org_spoken.history(db,ACTOR,self.f.now)))
        self.f.request.assert_not_called()

    def test_unrelated_or_other_actor_answer_not_retired_by_an_unseen_source(self):
        original=self.seed()
        independent=self.seed(OTHER,linked=False)
        same_words=self.seed(ANSWER,actor="marketing",linked=False)
        self.withdraw()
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
