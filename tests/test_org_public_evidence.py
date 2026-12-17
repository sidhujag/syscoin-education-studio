"""Real lookup, review and worker gates. Both social transports are local fakes."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import studio
from studio import cloud_learning, cloud_provider, cloud_tools, org_grants, org_knowledge, org_public
from studio import org_social, org_store as store
from tests import test_org_public as social, test_org_review_memory as review
from tests.test_org_grants import payload


NOTE="The previous comparison recorded that "+review.FACT
QUOTE="In this check, "+review.FACT+" "+social.COPY
OTHER=review.q.EVIDENCE[2]["quote"]


class PublicEvidence(TestCase):
    def setUp(self):
        self.review=review.ReviewMemory()
        self.addCleanup(self.review.doCleanups)
        self.review.setUp()
        self.f=self.review.f
        self.job,self.source=self.review.result("design")
        self.review.turn("marketing",quality=review.q.vote(self.job),memory=NOTE)
        self.assertEqual(self.f.one("SELECT status FROM org_quality WHERE job=?",
                                    self.job)[0],"met")
        self.note=self.f.one("SELECT id FROM org_notes WHERE body=?",NOTE)[0]
        self.public=social.Public()
        self.addCleanup(self.public.doCleanups)
        self.public.setUp()
        self.public.f=self.f
        self.public.s.swarm=self.f.swarm
        self.enterContext(patch.object(studio,"org_grants",org_grants))

    def reopen(self):
        self.f.restart()
        self.public.s.swarm=self.f.swarm

    def prepare(self,platform,copy=QUOTE,*,extra=None):
        self.f.now+=4*store.DAY
        self.identity=[social.X_ME] if platform=="x" else [social.ME,social.ABOUT]
        self.public.connect(platform)
        for action in ("social_read","publish"):
            with store.database(self.f.path,write=True) as db:
                board=cloud_learning.view(db,self.f.now)
                route=next(t for t in board["targets"] if t["action"]==action)
                cloud_learning.decide(db,self.f.now,payload(actor="marketing",team=False,operation=action,
                    target=route["target"],scope=board["scope"],request_id=action,
                    limit_micros=2000000,max_micros=400000,expires_at=self.f.now+store.DAY))
            if action=="social_read":
                self.assertTrue(self.public.tick(*self.identity))

        def respond(*args,**kw):
            self.assertNotIn(review.FACT,str(args[2]))
            self.assertNotIn("_reference_sources",args[2])
            if "continuation" not in kw:
                self.assertTrue(kw["lookup"])
                kw["before_send"]()
                query="@reflections" if platform=="x" else f"@notes:{self.note}"
                return cloud_tools.Search(query,"lookup_1",[]),review.scripted.USAGE
            matches=kw["continuation"][1]["matches"]
            expected=[(self.note,NOTE)]+([extra] if extra else [])
            self.assertCountEqual([(m["id"],m["body"]) for m in matches],expected)
            return self.f.provider(*args,**kw)

        request=Mock(spec=cloud_provider.Provider,side_effect=respond)
        request.routed.return_value=request
        draft=dict(action="draft",provider=platform,post_id=0,stage="guide",source=social.SOURCE,copy=copy,digest="")
        with patch.object(self.f,"request",request):
            self.review.turn("marketing","Prepare a guide. What did we learn last week?",
                             public_post=draft,report="Drafting the guide.")
        self.assertEqual(request.call_count,2)
        self.reopen()
        self.post,=self.public.view()["posts"]
        self.assertEqual(self.post["state"],"review")
        self.assertIn(copy,self.post["text"])
        self.assertNotIn(NOTE,str(self.post))
        self.public.http.request.reset_mock()
        self.public.key.reset_mock()

    def correct(self):
        with store.database(self.f.path,write=True) as db:
            org_knowledge.supersede(db,self.source,title="Correction",now=self.f.now,
                                    body="Red failed verification.",source="Second check")

    def review_packet(self):
        with store.database(self.f.path) as db:
            context={}
            org_public.offer(db,store.member(db,"coordinator"),context,
                             dict(properties={},required=[]),self.f.now)
            return context

    def approve(self,during=None):
        action=dict(action="approve",provider="",post_id=self.post["id"],stage="",source="",
                    copy="",digest=self.post["digest"])
        packet=self.review.turn("coordinator","Check the proposed guide.",public_post=action,during=during)
        offered,=packet["post_reviews"]
        self.assertEqual(offered["text"],self.post["text"])
        self.assertNotIn(NOTE,str(offered))
        self.reopen()

    def assert_local_hold(self):
        post,=self.public.view()["posts"]
        self.assertEqual(post["state"],"held")
        self.assertNotIn(review.FACT,str(post))
        self.assertNotIn(review.FACT,str(self.review_packet()))
        self.assertTrue(self.public.tick())
        self.assertEqual(self.f.one("SELECT state FROM org_public_posts")[0],"held")
        self.assertFalse(self.f.rows("SELECT id FROM org_public_attempts WHERE operation='write'"))
        self.public.key.assert_not_called()
        self.public.http.request.assert_not_called()

    def test_superseded_before_review_releases_slot_without_showing_copy(self):
        self.prepare("reddit")
        self.correct()
        self.reopen()
        self.assert_local_hold()
        self.public.draft("reddit",body="Use a separate test environment for a first trial.")

    def test_superseded_during_review_blocks_the_exact_approval(self):
        self.prepare("x")
        self.approve(during=self.correct)
        self.assertEqual(self.f.one("SELECT state FROM org_public_posts")[0],"held")
        self.assertFalse(self.public.calls())
        self.assertNotIn(review.FACT,str(self.public.view()["posts"]))

    def test_superseded_after_x_approval_blocks_dispatch_on_reopen(self):
        self.prepare("x")
        self.approve()
        self.assertEqual(self.f.one("SELECT state FROM org_public_posts")[0],"queued")
        self.correct()
        self.reopen()
        self.assert_local_hold()

    def test_withdrawn_after_reddit_approval(self):
        self.prepare("reddit")
        self.approve()
        self.review.withdraw(self.source)
        self.reopen()
        self.assert_local_hold()

    def test_withdrawal_between_reddit_community_check_and_submit(self):
        self.prepare("reddit")
        self.approve()
        original=org_social.community
        def changed(*args):
            original(*args)
            self.review.withdraw(self.source)
        with patch.object(org_social,"community",side_effect=changed) as checked:
            self.assertTrue(self.public.tick(*self.identity))
            checked.assert_called_once()
        self.assertFalse(self.public.calls())
        self.assertEqual(self.f.one("SELECT state FROM org_public_posts")[0],"held")

    def test_unrelated_copy_from_same_lookup_survives_correction(self):
        self.prepare("reddit",social.COPY)
        self.approve()
        self.correct()
        self.reopen()
        self.assertTrue(self.public.tick(*self.identity,{"json":{"errors":[],"data":{"name":"t3_example"}}}))
        call,=self.public.calls()
        self.assertEqual(parse_qs(call.kwargs["body"].decode())["text"],[self.post["text"]])

    def test_two_reflections_pin_only_the_repeated_finding(self):
        other,source=self.review.result("editorial")
        text="A separate test recorded that "+OTHER
        self.review.turn("marketing",quality=review.q.vote(other),memory=text)
        note=self.f.one("SELECT id FROM org_notes WHERE body=?",text)[0]
        self.prepare("x",extra=(note,text))
        self.assertEqual(tuple(self.f.one("""SELECT part,job,source FROM org_reference_sources
            WHERE kind='public' AND entry=?""",self.post["id"])),("copy",self.job,self.source))
        self.review.withdraw(source)
        self.approve()
        self.assertEqual(self.public.view()["posts"][0]["state"],"queued")
        self.correct()
        self.assert_local_hold()

    def test_approved_finding_outside_the_returned_excerpt_is_not_a_dependency(self):
        self.prepare("x",OTHER+" "+social.COPY)
        self.correct()
        self.approve()
        self.assertEqual(self.public.view()["posts"][0]["state"],"queued")

    def test_valid_quote_survives_restart(self):
        self.prepare("x")
        self.approve()
        self.assertTrue(self.public.tick(*self.identity,social.Reply({"data":{"id":"111"}},201)))
        call,=self.public.calls()
        self.assertEqual(json.loads(call.kwargs["body"]),{"text":self.post["text"]})
        self.correct()
        self.assertEqual(self.public.view()["posts"][0]["state"],"sent")

    def publish_for_correction(self):
        self.prepare("x")
        self.approve()
        self.assertTrue(self.public.tick(*self.identity,social.Reply({"data":{"id":"111"}},201)))
        with store.database(self.f.path,write=True) as db:
            board=cloud_learning.view(db,self.f.now)
            route=next(t for t in board["targets"] if t["action"]=="correct")
            cloud_learning.decide(db,self.f.now,payload(actor="marketing",team=False,operation="correct",
                target=route["target"],scope=board["scope"],request_id="correct",
                limit_micros=2000000,max_micros=400000,expires_at=self.f.now+store.DAY))
        self.reopen()

    def test_reworded_correction_cannot_keep_a_retired_finding(self):
        self.publish_for_correction()
        self.correct()
        self.reopen()
        self.public.action("marketing","correct",post_id=self.post["id"],expected="held",
                           copy=review.FACT+" Refer to the current documentation.")
        self.assertEqual(len(self.public.view()["posts"]),1)
        self.assertEqual(len(self.public.calls()),1)

    def test_replacement_evidence_may_keep_the_original_independent_sentence(self):
        self.publish_for_correction()
        self.review.withdraw(self.source)
        self.reopen()
        replacement=self.public.draft(prior=self.post["id"],body="No result is confirmed. "+social.COPY)
        self.assertEqual(replacement["state"],"review")
        self.public.approve(replacement)
        self.assertEqual(self.public.view()["posts"][0]["state"],"queued")

    def test_correction_retains_quoted_evidence_across_review_and_restart(self):
        self.publish_for_correction()
        replacement=self.public.draft(prior=self.post["id"],
            body="Check both examples first. "+review.FACT)
        self.public.approve(replacement)
        self.review.withdraw(self.source)
        self.reopen()
        self.assertTrue(self.public.tick())
        self.assertEqual(len(self.public.calls()),1)
        corrected,original=self.public.view()["posts"]
        self.assertEqual((corrected["state"],original["state"]),("held","sent"))
        self.assertNotIn(review.FACT,str(corrected))

    def test_supersession_after_lost_ack_cannot_authorize_resend(self):
        self.prepare("x")
        self.approve()
        self.assertTrue(self.public.tick(*self.identity,TimeoutError("unconfirmed")))
        self.correct()
        self.reopen()
        self.public.tick(after=600)
        self.assertEqual(len(self.public.calls()),1)
        post,=self.public.view()["posts"]
        self.assertEqual((post["state"],post["digest"]),("unknown",self.post["digest"]))
        self.public.action("marketing","draft",copy="An unrelated idea.",expected="held")
