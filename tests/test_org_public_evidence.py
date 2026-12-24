"""Historical public draft evidence is exact, scoped and never resends itself."""
from unittest import TestCase

from studio import org_knowledge, org_public, org_reference_sources, org_review_links, org_store as store
from tests import test_org_public as social, test_org_review_memory as review


QUOTE=review.FACT+" "+social.COPY
OTHER=review.q.EVIDENCE[2]["quote"]


class PublicEvidence(TestCase):
    def setUp(self):
        self.review=r=review.ReviewMemory()
        self.addCleanup(r.doCleanups)
        r.setUp()
        self.f=r.f
        self.job,self.source=r.result()
        self.approved=r.reviewed(self.job)
        body="Prepare a public educational example. "+review.FACT
        self.event=r.handoff(self.job,"marketing",body,context=self.approved)
        self.context=r.message(self.event,body)
        self.public=p=social.Public()
        self.addCleanup(p.doCleanups)
        p.setUp()
        p.f=self.f
        p.s.swarm=self.f.swarm
        self.f.update("UPDATE org_control SET enabled=1")  # historical data only
        p.ready("x")

    def draft(self,copy=QUOTE,*,context=None,prior=0,expected="review"):
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"marketing")
            c=dict(self.context if context is None else context)
            org_public.offer(db,who,c,{"properties":{},"required":[]},self.f.now)
            result=org_public.apply(db,who,c,dict(public_post=dict(
                action="correct" if prior else "draft",post_id=prior,stage="guide",provider="x",
                source=social.SOURCE,copy=copy,digest="")),self.f.now)
            self.assertIn(expected,result)
        self.public.http.request.assert_not_called()
        return self.public.view()["posts"][0]

    def correct(self):
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,title="Correction",now=self.f.now+1,
                                    body="Red failed verification.",source="Second check")

    def test_superseded_before_review_releases_visible_copy_without_network(self):
        post=self.draft()
        self.correct()
        self.f.restart()
        with store.database(self.f.path) as db:
            db.execute("PRAGMA query_only=ON")
            current=org_public.view(db,self.f.now+2)["posts"][0]
            self.assertEqual((current["id"],current["state"]),(post["id"],"held"))
            self.assertNotIn(review.FACT,str(current))
        self.public.http.request.assert_not_called()

    def test_superseded_during_review_blocks_exact_approval(self):
        post=self.draft()
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,"coordinator")
            context={}
            org_public.offer(db,who,context,{"properties":{},"required":[]},self.f.now)
            self.assertEqual(context["post_reviews"][0]["digest"],post["digest"])
        self.correct()
        with store.database(self.f.path,write=True) as db:
            result=org_public.apply(db,who,context,dict(public_post=dict(action="approve",post_id=post["id"],
                stage="guide",provider="x",source=social.SOURCE,copy="",digest=post["digest"])),self.f.now+2)
            self.assertIn("held",result.lower())
        self.public.http.request.assert_not_called()

    def test_approved_historical_copy_is_held_but_independent_sentence_remains_current(self):
        post=self.draft()
        self.public.approve(post)
        self.assertEqual(self.public.view()["posts"][0]["state"],"queued")
        # Existing historical receipt, not an automatic resend or provider call.
        self.f.update("UPDATE org_public_posts SET state='sent' WHERE id=?",post["id"])
        self.f.now+=store.DAY*4
        extra=self.draft("Use the network guide for a separate example.",context={},prior=post["id"])
        self.public.approve(extra)
        self.correct()
        self.f.restart()
        items={p["id"]:p for p in self.public.view()["posts"]}
        self.assertEqual(items[extra["id"]]["state"],"queued")
        self.assertIn("separate example",str(items[extra["id"]]))
        self.public.http.request.assert_not_called()

    def test_clipped_handoff_uses_only_visible_words_without_merging_fields(self):
        with store.database(self.f.path) as db:
            def copied(body,title=""):
                context=dict(direct_history=[dict(id=self.event,title=title,body=body)])
                return set(org_review_links.copied(db,context,QUOTE))
            self.assertEqual(copied("«"+review.FACT.upper()+"»"),{self.job})
            self.assertFalse(copied(social.COPY))
            self.assertFalse(copied("a block hash.","Red v12 returned"))
            self.assertFalse(copied("Infra"+review.FACT))
            self.assertFalse(set(org_review_links.copied(db,self.context,OTHER)))

    def test_two_exact_findings_remain_independently_bound(self):
        other,source=self.review.result()
        context=self.review.reviewed(other)
        event=self.review.handoff(other,"marketing",OTHER,context=context)
        mixed=dict(messages=[*self.context["messages"],dict(id=event,kind="handoff",body=OTHER)])
        post=self.draft(review.FACT+" "+OTHER,context=mixed)
        with store.database(self.f.path) as db:
            self.assertEqual({r[0] for r in db.execute("SELECT job FROM org_public_excerpts WHERE post=?",
                                                      (post["id"],))},{self.job,other})
            self.assertEqual(set(org_review_links.copied(db,mixed,OTHER)),{other})

    def test_historical_unknown_receipt_cannot_authorize_new_draft_after_correction(self):
        post=self.draft()
        self.public.approve(post)
        self.f.update("UPDATE org_public_posts SET state='unknown' WHERE id=?",post["id"])
        self.correct()
        self.f.restart()
        current,=self.public.view()["posts"]
        self.assertEqual((current["state"],current["digest"]),("unknown",post["digest"]))
        self.draft("A different educational idea.",context={},expected="held")
        self.assertEqual(len(self.public.view()["posts"]),1)
        self.public.http.request.assert_not_called()

    def test_correction_retaining_original_quote_carries_exact_source(self):
        post=self.draft()
        self.public.approve(post)
        self.f.update("UPDATE org_public_posts SET state='sent' WHERE id=?",post["id"])
        self.f.now+=store.DAY*4
        revised=self.draft("Check both examples first. "+review.FACT,context={},prior=post["id"])
        self.public.approve(revised)
        with store.database(self.f.path) as db:
            self.assertEqual({r[0] for r in db.execute("SELECT job FROM org_public_excerpts WHERE post=?",
                                                      (revised["id"],))},{self.job})
        self.correct()
        items={p["id"]:p for p in self.public.view()["posts"]}
        self.assertEqual(items[revised["id"]]["state"],"held")
        self.assertNotIn(review.FACT,str(items[revised["id"]]))
        self.public.http.request.assert_not_called()

    def test_short_verified_quote_survives_mixed_copy_without_inheriting_other_task(self):
        short="Red v12 returned 0x01."
        with store.database(self.f.path,write=True) as db:
            job=self.review.tasks.launch(db,"editorial")
            source=self.review.tasks.finish(db,job,review.q.REPORT.replace(review.FACT,short))
            evidence=[dict(item) for item in review.q.EVIDENCE]
            evidence[0]["quote"]=short
            manager=store.member(db,"editorial")["parent_id"]
            ctx=self.review.tasks.offer(db,manager)[0]
            self.assertEqual(self.review.tasks.review(db,review.q.vote(job,evidence=evidence),actor=manager),"met")
            event=store.event(db,self.f.now,manager,"handoff","Reviewed evidence",short,peer="marketing")
            org_review_links.bind(db,event,org_review_links.dependencies(db,ctx,dict(to="marketing",body=short)))
        context=dict(messages=[*self.context["messages"],dict(id=event,kind="handoff",body=short)])
        post=self.draft("Another observed result. «"+short+"» "+social.COPY,context=context)
        with store.database(self.f.path) as db:
            self.assertEqual({r[0] for r in db.execute("SELECT job FROM org_public_excerpts WHERE post=?",
                                                      (post["id"],))},{job})
        self.public.approve(post)
        self.correct()
        self.assertEqual(self.public.view()["posts"][0]["state"],"queued")
        self.review.withdraw(source)
        self.assertEqual(self.public.view()["posts"][0]["state"],"held")
        self.public.http.request.assert_not_called()
