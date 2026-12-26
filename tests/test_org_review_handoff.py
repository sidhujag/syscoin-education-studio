"""Only exact historical reviewed spans confer a dependency; no hosted dispatch."""
from tests import historical_delivery_fixture as historical_delivery
from unittest import TestCase
from unittest.mock import patch

from studio import org_delivery, org_evidence, org_lineage, org_review_links, org_store as store
from tests import test_org_review_memory as fixture
from tests.archived_review_fixture import ArchivedReview


AGENDA="Please schedule the next discussion."
PEER="auxpow"


class Handoffs(TestCase):
    def setUp(self):
        self.t=t=ArchivedReview()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f,self.boss=t.f,t.boss
        self.job,self.source=t.result()
        self.context=t.reviewed(self.job)
        self.key=t.handoff(self.job,PEER,"Use the approved result. "+fixture.FACT,context=self.context)
        self.other=t.handoff(self.job,PEER,AGENDA,context=self.context)

    def test_exact_approved_quote_is_linked_but_a_shared_topic_is_not(self):
        with store.database(self.f.path) as db:
            self.assertEqual({job for _,job,_ in org_review_links.links(db,[self.key])},{self.job})
            self.assertFalse(list(org_review_links.links(db,[self.other])))
        self.t.withdraw(self.source)
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertEqual(org_review_links.hidden(db,[self.key,self.other]),{self.key})
            messages,*_=historical_delivery.packet(db,PEER,now=self.f.now+2)
            self.assertEqual([m["body"] for m in messages],[AGENDA])

    def test_followup_carries_only_the_text_shown_from_each_individual_answer(self):
        shown=dict(answer=self.key,result=fixture.FACT)
        agenda=dict(answer=self.other,result=AGENDA)
        with store.database(self.f.path) as db:
            for context in (dict(team_result=dict(shown,event=self.other,request=AGENDA,other_answers=[agenda])),
                            dict(team_result=dict(agenda,event=self.other,request=AGENDA,other_answers=[shown])),
                            dict(owner_followups=[dict(shown,event=self.other,request=AGENDA)]),
                            dict(open_checks=[dict(id=self.key,body=fixture.FACT)]),
                            dict(direct_history=[dict(id=self.key,body=fixture.FACT)])):
                with self.subTest(context=context):
                    self.assertEqual(set(org_review_links.copied(db,context,fixture.FACT)),{self.job})
                    self.assertFalse(list(org_review_links.copied(db,context,AGENDA)))
            redacted=dict(team_result=dict(agenda,other_answers=[dict(shown,result="Held.")]))
            self.assertFalse(list(org_review_links.copied(db,redacted,fixture.FACT)))

    def test_unseen_portion_and_unoffered_number_cannot_control_independent_reply(self):
        hidden=fixture.q.EVIDENCE[2]["quote"]
        seen=self.t.message(self.key,fixture.FACT)
        with store.database(self.f.path,write=True) as db:
            self.assertFalse(list(org_review_links.copied(db,seen,hidden)))
            text=f"Mention Task #{self.job} at the meeting."
            context=dict(you=dict(id="marketing"),messages=[])
            related=org_review_links.dependencies(db,context,dict(to="community",body=text),prior=True)
            event=store.event(db,self.f.now,"marketing","handoff","Agenda",text,peer="community",notify=True)
            org_review_links.bind(db,event,related)
            self.assertFalse(list(org_review_links.links(db,[event])))
        self.t.withdraw(self.source)
        with store.database(self.f.path) as db, patch.object(org_evidence,"_resolve",side_effect=AssertionError("No replay")):
            self.assertFalse(org_review_links.hidden(db,[event]))
            mailbag=historical_delivery.packet(db,"community",now=self.f.now+2)
            self.assertIn(text,str(mailbag))

    def test_cancelled_archived_receipt_revalidates_without_trial_replay(self):
        inputs=org_lineage.Inputs()
        with store.database(self.f.path,write=True) as db, patch.object(org_evidence,"_resolve",
                                                                       side_effect=AssertionError("No replay")):
            self.assertFalse(inputs.filter(db,self.f.now,"event",[self.key]))
            self.assertTrue(inputs.current(db,self.f.now))
            db.execute("UPDATE org_sessions SET cancel=1 WHERE id=%s",(self.job,))
            self.assertFalse(inputs.current(db,self.f.now))
            messages,*_=historical_delivery.packet(db,PEER,now=self.f.now)
            self.assertEqual([m["body"] for m in messages],[AGENDA])
