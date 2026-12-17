"""Withdraw only replies that carried a reviewed finding through a hosted lookup."""
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_provider, cloud_tools, org_chat, org_knowledge, org_review_links, org_store as store
from tests import test_org_decision_review as decisions, test_org_review_memory as review

QUOTE=review.FACT
HIDDEN=review.q.EVIDENCE[2]["quote"]
NOTE="Cassiopeia verification recorded that "+QUOTE
ANSWER="The earlier check reported that "+QUOTE
OTHER="Another check reported that "+HIDDEN


class LookupSources(TestCase):
    def setUp(self):
        self.d=decisions.DecisionReview()
        self.addCleanup(self.d.doCleanups)
        self.d.setUp()
        self.f,self.t=self.d.f,self.d.t
        self.job,self.source=self.t.result()

    def seed(self,body=NOTE,**fields):
        self.t.turn(self.t.boss,quality=review.q.vote(self.job),memory=body,**fields)
        self.assertEqual(self.f.one("SELECT status FROM org_quality WHERE job=?",self.job)[0],"met")
        self.note=self.f.one("SELECT id FROM org_notes WHERE body=?",body)[0]
        self.f.now+=4*store.DAY

    def lookup(self,query,*,actor=None,report=ANSWER,memory=ANSWER,during=None,signal="progress"):
        self.actor=actor or self.t.boss
        matches=[]
        def provider(*args,**kwargs):
            self.assertNotIn("_reference_sources",args[2])
            self.assertNotIn(QUOTE,str(args[2]))
            self.assertNotIn(HIDDEN,str(args[2]))
            if "continuation" not in kwargs:
                self.assertTrue(kwargs["lookup"])
                kwargs["before_send"]()
                return cloud_tools.Search(query,"search_1",[]),review.scripted.USAGE
            output=kwargs["continuation"][1]
            self.assertNotIn("_reference_sources",str(output))
            matches.extend(output["matches"])
            return self.f.provider(*args,**kwargs)
        request=Mock(spec=cloud_provider.Provider,side_effect=provider)
        request.routed.return_value=request
        with patch.object(self.f,"request",request):
            self.t.turn(self.actor,"What did we learn last week?",report=report,memory=memory,during=during,signal=signal)
        self.assertEqual(request.call_count,2)
        self.assertEqual([tuple(r) for r in self.f.rows(
            "SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 2")],
            [("interrupted" if during else "completed",1),("completed",1)])
        return matches

    def visible(self,report=ANSWER,memory=ANSWER):
        self.f.restart()
        with store.database(self.f.path) as db:
            rows=org_chat.history(db,self.f.now+2,"dm:"+self.actor)["items"]
        return any(not r.get("held") and r["body"]==report for r in rows),self.t.active(memory)

    def correct(self):
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,title="Correction",now=self.f.now,
                                    body="Red failed verification.",source="Repeat trial")

    def assert_bound(self,*events):
        with store.database(self.f.path) as db:
            self.assertCountEqual([tuple(r) for r in org_review_links.links(db,events)],
                                  [(event,self.job,self.source) for event in events])

    def test_reflection_only_quote_links_chat_and_memory_to_exact_source(self):
        self.seed()
        item,=self.lookup("@reflections")
        self.assertEqual((item["id"],item["body"]),(self.note,NOTE))
        self.assertEqual(self.visible(),(True,True))
        self.assert_bound(self.f.one("SELECT id FROM org_events WHERE body=?",ANSWER)[0])
        self.correct()
        self.assertEqual(self.visible(),(False,False))

    def test_team_lookup_never_implies_every_field_was_quoted(self):
        self.seed(team_lesson="For the team. "+NOTE)
        item,=self.lookup("@team",actor="auxpow",report=OTHER)
        self.assertIn(QUOTE,item["body"])
        self.assertNotIn(HIDDEN,str(item))
        self.assertEqual(self.visible(OTHER),(True,True))
        self.t.withdraw(self.source)
        self.assertEqual(self.visible(OTHER),(True,False))

    def test_two_results_with_the_same_underlying_checks_link_only_the_repeated_one(self):
        second,other=self.t.result("auxpow")
        self.seed()
        note="The other observation was that "+HIDDEN
        self.t.turn(self.t.boss,quality=review.q.vote(second),memory=note)
        ref=self.f.one("SELECT id FROM org_notes WHERE body=?",note)[0]
        self.f.now+=4*store.DAY
        items=self.lookup(f"@notes:{self.note},{ref}")
        self.assertEqual({i["body"] for i in items},{NOTE,note})
        self.t.withdraw(other)
        self.assertFalse(self.t.active(note))
        self.assertEqual(self.visible(),(True,True))
        self.correct()
        self.assertEqual(self.visible(),(False,False))

    def test_only_returned_excerpt_counts_even_when_stored_tail_contains_another_finding(self):
        body=NOTE.ljust(1202,".")+" "+HIDDEN
        self.seed(body)
        item,=self.lookup("Cassiopeia",memory=OTHER)
        self.assertTrue(item["truncated"])
        self.assertEqual(item["body"],body[:1200])
        self.assertEqual(self.visible(memory=OTHER),(True,True))
        self.t.withdraw(self.source)
        self.assertEqual(self.visible(memory=OTHER),(False,True))

    def test_note_id_returns_a_heading_but_does_not_join_it_to_the_body(self):
        self.seed(body="an empty block.",title=QUOTE+" Green v4 returned")
        item,=self.lookup(f"@notes:{self.note}",memory=OTHER)
        self.assertIn(QUOTE,item["title"])
        self.assertNotIn(HIDDEN,str(item))
        self.correct()
        self.assertEqual(self.visible(memory=OTHER),(False,True))

    def test_correction_during_the_continuation_interrupts_without_saving_a_copy(self):
        self.seed()
        item,=self.lookup(f"@notes:{self.note}",during=self.correct)
        self.assertEqual(item["body"],NOTE)
        self.assertEqual(self.visible(),(False,False))

    def test_withdrawal_during_the_continuation_keeps_usage_without_a_stale_reply(self):
        self.seed()
        item,=self.lookup("@reflections",during=lambda:self.t.withdraw(self.source))
        self.assertEqual(item["body"],NOTE)
        self.assertEqual(self.visible(),(False,False))

    def escalation(self,query):
        question=ANSWER+" Should we include it?"
        item,=self.lookup(query,signal="delegate",report=question,memory="")
        self.assertEqual(item["body"],NOTE)
        self.t.turn("coordinator",team_decision=dict(action="escalate",body=decisions.RECOMMEND))
        card,=self.d.work()
        self.assertEqual((card["question"],card["recommendation"]),(question,decisions.RECOMMEND))
        self.assert_bound(card["id"],card["revision"])
        self.correct()
        self.d.stale(card)

    def test_superseded_reflection_retires_both_sides_of_an_open_owner_decision(self):
        self.seed()
        self.escalation("@reflections")

    def test_superseded_explicit_note_retires_both_sides_of_an_open_owner_decision(self):
        self.seed()
        self.escalation(f"@notes:{self.note}")
