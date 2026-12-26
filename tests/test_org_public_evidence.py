"""Exact retained source excerpt identity, independent of the retired public account writer."""
from unittest import TestCase

from studio import org_knowledge, org_review_links, org_store as store
from tests import test_org_review_memory as review
from tests.archived_review_fixture import ArchivedReview
from tests import historical_session_fixture as receipts


COPY="Try a local example before connecting to a test network."
QUOTE=review.FACT+" "+COPY
OTHER=review.q.EVIDENCE[2]["quote"]


class PublicEvidence(TestCase):
    def setUp(self):
        self.review=r=ArchivedReview()
        self.addCleanup(r.doCleanups)
        r.setUp()
        self.f=r.f
        self.job,self.source=r.result()
        self.approved=r.reviewed(self.job)
        body="Prepare a public educational example. "+review.FACT
        self.event=r.handoff(self.job,"marketing",body,context=self.approved)
        self.context=r.message(self.event,body)

    def test_clipped_handoff_uses_only_visible_words_without_merging_fields(self):
        with store.database(self.f.path) as db:
            def copied(body,title=""):
                context=dict(direct_history=[dict(id=self.event,title=title,body=body)])
                return set(org_review_links.copied(db,context,QUOTE))
            self.assertEqual(copied("«"+review.FACT.upper()+"»"),{self.job})
            self.assertFalse(copied(COPY))
            self.assertFalse(copied("a block hash.","Red v12 returned"))
            self.assertFalse(copied("Infra"+review.FACT))
            self.assertFalse(set(org_review_links.copied(db,self.context,OTHER)))

    def test_two_exact_findings_remain_independently_bound(self):
        other,source=self.review.result("auxpow")
        context=self.review.reviewed(other)
        event=self.review.handoff(other,"marketing",OTHER,context=context)
        mixed=dict(messages=[*self.context["messages"],dict(id=event,kind="handoff",body=OTHER)])
        with store.database(self.f.path,write=True) as db:
            found=set(org_review_links.copied(db,mixed,review.FACT+" "+OTHER))
            self.assertEqual(found,{self.job,other})
            self.assertEqual(set(org_review_links.copied(db,mixed,OTHER)),{other})
            copied=store.event(db,self.f.now,"marketing","handoff","Exact excerpts",review.FACT+" "+OTHER,peer="community")
            org_review_links.bind(db,copied,found)
        self.review.withdraw(source)
        self.f.restart()
        with store.database(self.f.path) as db:
            self.assertEqual(org_review_links.hidden(db,[self.event,event,copied]),{event,copied})
            self.assertFalse(db.table_exists("org_public_accounts"))

    def test_short_verified_quote_survives_mixed_copy_without_inheriting_other_task(self):
        short="Red v12 returned 0x01."
        with store.database(self.f.path,write=True) as db:
            job,source=receipts.seed_completed(db,self.f.now,review.q.AUTHOR,short)
            db.execute("""INSERT INTO org_quality(job,reviewer,status,created,reviewed,reason)
                VALUES(%s,%s,'met',%s,%s,'Exact recorded result')""",
                (job,self.review.boss,self.f.now,self.f.now))
            db.execute("INSERT INTO org_task_tests VALUES(%s,%s,%s)",
                (job,store.compact(review.q.TARGETS[:1]),
                 store.compact([dict(target=1,disposition="yes",start=0,end=len(short))])))
            event=store.event(db,self.f.now,self.review.boss,"handoff","Reviewed evidence",short,peer="marketing")
            org_review_links.bind(db,event,{job})
            context=dict(messages=[*self.context["messages"],dict(id=event,kind="handoff",body=short)])
            found=set(org_review_links.copied(db,context,"Another observed result. «"+short+"» "+COPY))
            self.assertEqual(found,{job})
            copy=store.event(db,self.f.now,"marketing","handoff","Exact short quote",short,peer="community")
            org_review_links.bind(db,copy,found)
        self.review.withdraw(self.source)
        with store.database(self.f.path) as db:
            self.assertFalse(org_review_links.hidden(db,[copy]))
        self.review.withdraw(source)
        with store.database(self.f.path) as db:
            self.assertEqual(org_review_links.hidden(db,[copy]),{copy})
            self.assertFalse(db.table_exists("org_public_accounts"))
