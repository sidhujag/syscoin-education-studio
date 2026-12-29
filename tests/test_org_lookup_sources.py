"""Exact source-linked historical lookup projections and withdrawal, no hosted turn."""
from unittest import TestCase
from tests import archived_review_fixture

from studio import (org_knowledge, org_lineage,
                    org_review_links, org_store as store)
from tests import historical_note_lookup, test_org_review_memory as review

QUOTE=review.FACT
HIDDEN=review.q.EVIDENCE[2]["quote"]
NOTE="Cassiopeia verification recorded that "+QUOTE
ANSWER="The earlier check reported that "+QUOTE
OTHER="Another check reported that "+HIDDEN


class LookupSources(TestCase):
    def setUp(self):
        self.t=archived_review_fixture.ArchivedReview()
        self.addCleanup(self.t.doCleanups)
        self.t.setUp()
        self.f=self.t.f
        self.job,self.source=self.t.result()
        self.actor=self.t.boss

    def seed(self,body=NOTE,*,title="Review",lesson=False,job=None):
        job=self.job if job is None else job
        self.t.reviewed(job)
        with store.database(self.f.path,write=True) as db:
            author=store.member(db,self.t.boss)
            note=store.remember(db,self.f.now,author["id"],"team" if lesson else "personal",
                                author,"lesson" if lesson else "note",title,body,"Personal reflection")
            source=db.execute("SELECT note FROM org_sessions WHERE id=%s AND state='completed'",(job,)).fetchone()[0]
            org_knowledge.depends_on(db,note,[source])
            self.note=note
        self.f.now+=4*store.DAY
        return note

    def lookup(self,query,actor=None):
        self.actor=actor or self.t.boss
        self.inputs=org_lineage.Inputs()
        with store.database(self.f.path) as db:
            who=store.member(db,self.actor)
            self.prior_turns=db.execute("SELECT count(*) FROM org_turns").fetchone()[0]
            self.inputs.inference=(who["id"],who["rank"],who["sector"],who["parent_id"])
            result=historical_note_lookup.observed(db,who,query,self.inputs,self.f.now)
            self.assertTrue(self.inputs.current(db,self.f.now))
        self.context=dict(you=dict(id=self.actor),memory=result["matches"])
        self.assertNotIn("_reference_sources",str(result))
        return result["matches"]

    def save_result(self,report=ANSWER,memory=ANSWER):
        # Explicit old history using the same current source comparison and
        # note ancestry rules; never execute or reconstruct a model request.
        with store.database(self.f.path,write=True) as db:
            event=store.event(db,self.f.now,self.actor,"report","Checked",report,peer="owner")
            jobs=org_review_links.dependencies(db,self.context,dict(body=report))
            org_review_links.bind(db,event,jobs)
            note=self.t.note(db,memory,actor=self.actor)
            # Seed only the source edges evidenced by the current reader's
            # actually visible excerpts, not an obsolete hosted model turn.
            copied=set(org_review_links.copied(db,self.context,memory))
            sources=[db.execute("SELECT note FROM org_sessions WHERE id=%s",(job,)).fetchone()[0]
                     for job in sorted(copied)]
            org_knowledge.depends_on(db,note,sources)
        return event

    def visible(self,event,memory=ANSWER):
        self.f.restart()
        with store.database(self.f.path) as db:
            return event not in org_review_links.hidden(db,[event]),self.t.active(memory)

    def correct(self):
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,title="Correction",now=self.f.now+1,
                                    body="Red failed verification.",source="Repeat trial")

    def assert_bound(self,event,job=None,source=None):
        with store.database(self.f.path) as db:
            self.assertEqual([tuple(r) for r in org_review_links.links(db,[event])],
                             [(event,job or self.job,source or self.source)])

    def test_reflection_only_quote_links_chat_and_memory_to_exact_source(self):
        self.seed()
        item,=self.lookup("@reflections")
        self.assertEqual((item["id"],item["body"]),(self.note,NOTE))
        event=self.save_result()
        self.assertEqual(self.visible(event),(True,True))
        self.assert_bound(event)
        self.correct()
        self.assertEqual(self.visible(event),(False,False))

    def test_team_lookup_never_implies_every_field_was_quoted(self):
        self.seed("For the team. "+NOTE,lesson=True)
        item,=self.lookup("@team",actor="auxpow")
        self.assertIn(QUOTE,item["body"])
        self.assertNotIn(HIDDEN,str(item))
        event=self.save_result(report=OTHER)
        self.assertEqual(self.visible(event),(True,True))
        self.t.withdraw(self.source)
        self.assertEqual(self.visible(event),(True,False))

    def test_two_results_with_the_same_underlying_checks_link_only_the_repeated_one(self):
        second,other=self.t.result("auxpow")
        first=self.seed()
        note="The other observation was that "+HIDDEN
        second_note=self.seed(note,job=second)
        items=self.lookup(f"@notes:{first},{second_note}")
        self.assertEqual({i["body"] for i in items},{NOTE,note})
        event=self.save_result()
        self.assert_bound(event)
        self.t.withdraw(other)
        self.assertFalse(self.t.active(note))
        self.assertEqual(self.visible(event),(True,True))
        self.correct()
        self.assertEqual(self.visible(event),(False,False))

    def test_only_returned_excerpt_counts_even_when_stored_tail_contains_another_finding(self):
        body=NOTE.ljust(1202,".")+" "+HIDDEN
        self.seed(body)
        item,=self.lookup("Cassiopeia")
        self.assertTrue(item["truncated"])
        self.assertEqual(item["body"],body[:1200])
        event=self.save_result(memory=OTHER)
        self.assertEqual(self.visible(event,OTHER),(True,True))
        self.t.withdraw(self.source)
        self.assertEqual(self.visible(event,OTHER),(False,True))

    def test_note_id_returns_a_heading_but_does_not_join_it_to_the_body(self):
        self.seed(body="an empty block.",title=QUOTE+" Green v4 returned")
        item,=self.lookup(f"@notes:{self.note}")
        self.assertIn(QUOTE,item["title"])
        self.assertNotIn(HIDDEN,str(item))
        event=self.save_result(memory=OTHER)
        self.correct()
        self.assertEqual(self.visible(event,OTHER),(False,True))

    def test_correction_invalidates_observed_receipt_before_commit(self):
        self.seed()
        item,=self.lookup(f"@notes:{self.note}")
        self.assertEqual(item["body"],NOTE)
        self.correct()
        with store.database(self.f.path) as db:
            self.assertFalse(self.inputs.current(db,self.f.now+2))
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],self.prior_turns)

    def test_withdrawal_invalidates_observed_receipt_before_commit(self):
        self.seed()
        item,=self.lookup("@reflections")
        self.assertEqual(item["body"],NOTE)
        self.t.withdraw(self.source)
        with store.database(self.f.path) as db:
            self.assertFalse(self.inputs.current(db,self.f.now+2))
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],self.prior_turns)

    def decision(self,query):
        from tests import test_org_decision_review as decisions
        from tests import test_org_decisions as route
        from studio import org_decisions
        item,=self.lookup(query)
        self.assertEqual(item["body"],NOTE)
        question=ANSWER+" Should we include it?"
        f=self.f
        d=decisions.DecisionReview()
        d.f=f
        d.route=route.Decisions()
        d.route.f=f
        with store.database(f.path,write=True) as db:
            org_decisions.configure(db,f.now,{"enabled":True})
            jobs=org_review_links.dependencies(db,self.context,dict(body=question))
            self.assertEqual(jobs,{self.job})
        first=d.route.request(self.actor,body=question,job=self.job)
        d.route.recommend(first,decisions.RECOMMEND,job=self.job)
        card,=d.work()
        self.assertEqual((card["question"],card["recommendation"]),(question,decisions.RECOMMEND))
        self.correct()
        d.stale(card)

    def test_superseded_reflection_retires_both_sides_of_an_open_owner_decision(self):
        self.seed()
        self.decision("@reflections")

    def test_superseded_explicit_note_retires_both_sides_of_an_open_owner_decision(self):
        self.seed()
        self.decision(f"@notes:{self.note}")
