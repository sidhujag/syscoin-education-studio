"""Repeated public samples and owner corrections, with synthetic provider pages only."""
import unittest

from studio import cloud_public, org_public, org_social, org_store as store
from tests import test_org_public_support as support
from tests.test_org_social import Reply, TOKEN, X_ME, comment, listing, mentions, post


QUESTION="Which NEVM chain ID should I use?"
CORRECTION="Use chain ID 5700 on Tanenbaum."
REPLY="https://www.reddit.com/r/syscoin/comments/example/_/reply/"


class Refresh(unittest.TestCase):
    def setUp(self):
        self.project=support.Support()
        self.addCleanup(self.project.doCleanups)
        self.project.setUp()
        self.f=self.project.f

    def poll(self,since,*items):
        article=listing(other=[dict(kind="t3",data=dict(name="t3_example",author_fullname="t2_acct123",
            subreddit_type="public",is_self=True,subreddit="Syscoin"))])
        self.project.http.getresponse.side_effect=[Reply([article,listing(*items)])]
        with store.database(self.f.path,write=True) as db:
            account=org_public.account(db,"reddit")
            rows=org_social.discussion(account,TOKEN,"t3_example",since)
            return org_public.collect(db,account,rows,self.f.now)

    def reddit(self):
        self.project.grant("reddit")
        self.project.ready("reddit",writable=False,purpose="support")
        self.f.now+=1
        self.first=comment("abc",created_utc=self.f.now,parent_id="t3_example",link_id="t3_example",body=QUESTION)
        self.assertEqual(self.poll(self.f.now-1,self.first),1)
        self.since=self.f.now
        self.f.now+=21600

    def test_opt_out_during_correction_survives_restart_and_stale_page(self):
        self.reddit()
        human=self.project.human
        human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        human("verify_answer",approved=True,observed=support.ANSWER,reply_url=REPLY)
        human("draft_answer",draft=CORRECTION,evidence=support.SOURCE,correcting=True)
        self.project.restart()
        edited=dict(self.first,edited=self.f.now-1,body="Please do not reply to me again.")
        self.assertEqual(self.poll(self.since,edited),0)
        self.assertEqual(self.poll(self.since,self.first),0)
        self.project.restart()
        view=self.project.view()
        question,=view["questions"]
        self.assertTrue(question["held"])
        self.assertEqual(question["original_reply"],REPLY)
        with self.assertRaises(store.Conflict):
            human("verify_answer",approved=True,observed=CORRECTION,reply_url=REPLY)
        self.assertEqual(view["accounts"][0]["outcomes"]["answered"],0)

    def test_visible_change_without_edit_timestamp_invalidates_offered_draft(self):
        self.reddit()
        packet=self.project.packet()
        self.assertIn("support_questions",packet)
        self.assertEqual(self.poll(self.since,dict(self.first,body="How do ChainLocks work?")),0)
        self.project.restart()
        self.assertNotIn("support_questions",self.project.packet())
        self.assertIsInstance(self.project.answer(packet),store.Held)

    def test_recheck_never_backfills_or_treats_unchanged_text_as_withdrawn(self):
        self.reddit()
        old=dict(self.first,id="def",name="t1_def",edited=self.f.now-1)
        new=dict(self.first,id="ghi",name="t1_ghi",created_utc=self.f.now)
        self.assertEqual(self.poll(self.since,dict(self.first,edited=self.f.now-1),old,new),1)
        self.project.restart()
        questions=self.project.view()["questions"]
        self.assertEqual({q["url"].split("/")[-2] for q in questions},{"abc","ghi"})
        self.assertFalse(any(q["held"] for q in questions))
        self.assertEqual(len(self.project.packet()["support_questions"]),2)

    def test_unresolved_correction_and_verification_survive_full_newer_page(self):
        self.project.intake()
        human=self.project.human
        human("draft_answer",draft=support.ANSWER,evidence=support.SOURCE)
        human("verify_answer",approved=True,observed=support.ANSWER,reply_url=support.LINK)
        human("draft_answer",draft=CORRECTION,evidence=support.SOURCE,correcting=True)
        self.f.now+=21600
        page=mentions(*(post(1001+i,at=self.f.now-i,text=support.QUESTION) for i in range(25)))
        self.assertTrue(self.project.record_mentions(page))
        self.project.restart()
        questions=self.project.view()["questions"]
        self.assertEqual(len(questions),17)
        q=questions[0]
        self.assertEqual((q["case_id"],q["original_reply"]),(1,support.LINK.lower()))
        result=cloud_public.edit(self.project.s,dict(action="verify_answer",case_id=1,revision=q["revision"],
            approved=True,observed=CORRECTION,reply_url=support.LINK))
        self.assertEqual(result["questions"][0]["status"],"answered")
        self.project.restart()
        q=self.project.view()["questions"][0]
        self.assertEqual((q["case_id"],q["reply_url"]),(1,support.LINK.lower()))
        result=cloud_public.edit(self.project.s,dict(action="confirm",case_id=1,revision=q["revision"],
            approved=True,evidence=support.FEEDBACK))
        self.assertTrue(result["questions"][0]["confirmed"])

    def test_another_uncertain_reply_does_not_displace_earlier_checks(self):
        self.project.intake(*([support.QUESTION]*16))
        def mismatch(q):
            case=q["case_id"]
            link=support.LINK.replace("812",str(8000+case))
            cloud_public.edit(self.project.s,dict(action="draft_answer",case_id=case,revision=q["revision"],
                draft=support.ANSWER,evidence=support.SOURCE))
            cloud_public.edit(self.project.s,dict(action="verify_answer",case_id=case,revision=q["revision"]+1,
                approved=True,observed="An unexpected answer.",reply_url=link))
        for q in self.project.view()["questions"]:
            mismatch(q)
        self.f.now+=21600
        self.assertTrue(self.project.record_mentions(mentions(post(1001,at=self.f.now,text=support.QUESTION))))
        mismatch(next(q for q in self.project.view()["questions"] if q["case_id"]==17))
        self.project.restart()
        questions=self.project.view()["questions"]
        self.assertEqual({q["case_id"] for q in questions},set(range(1,18)))
        self.assertTrue(all(q["status"]=="uncertain" and q["original_reply"] for q in questions))
