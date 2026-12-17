"""Real lookup, review and worker gates. Both social transports are local fakes."""
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

import studio
from studio import cloud_learning, cloud_provider, cloud_tools, org_chat, org_grants, org_knowledge, org_public
from studio import org_review_links, org_social, org_store as store
from tests import test_org_public as social, test_org_review_memory as review
from tests.test_org_grants import payload
from tests.test_org_runtime import mail


NOTE="The previous comparison recorded that "+review.FACT
QUOTE="In this check, "+review.FACT+" "+social.COPY
OTHER=review.q.EVIDENCE[2]["quote"]
NO_POST=dict(action="",provider="",post_id=0,stage="",source="",copy="",digest="")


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

    def grant(self,platform,actor,action):
        with store.database(self.f.path,write=True) as db:
            board=cloud_learning.view(db,self.f.now)
            route=next(t for t in board["targets"] if t["action"]==action and t["target"].startswith(platform+":"))
            cloud_learning.decide(db,self.f.now,payload(actor=actor,team=False,operation=action,
                target=route["target"],scope=board["scope"],request_id=action+"-"+platform,
                limit_micros=2000000,max_micros=400000,expires_at=self.f.now+store.DAY))

    def prepare(self,platform,copy=QUOTE,*,extra=None):
        self.f.now+=4*store.DAY
        self.identity=[social.X_ME] if platform=="x" else [social.ME,social.ABOUT]
        self.public.connect(platform)
        for action in ("social_read","publish"):
            self.grant(platform,"marketing",action)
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

    def forum_draft(self,excerpt,*,during=None):
        self.prepare("x")
        self.adapt("Adapt this check for the forum. "+review.FACT,excerpt,during=during)

    def adapt(self,handoff,excerpt,*,during=None):
        self.public.connect("reddit",member_id="engineering")
        self.grant("reddit","engineering","social_read")
        self.public.tick(social.X_ME,{"meta":{"result_count":0}})
        self.assertTrue(self.public.tick(social.ME,social.ABOUT))
        self.grant("reddit","engineering","publish")
        packet=self.review.turn("coordinator","Ask Engineering to adapt the guide.",public_post=NO_POST,
            messages=[mail("engineering",handoff)])
        self.assertEqual([key for key,value in packet.items() if review.FACT in str(value)],["post_reviews"])
        self.assertNotIn("_reference_sources",packet)
        self.assertNotIn(NOTE,str(packet))
        self.reopen()
        draft=dict(NO_POST,action="draft",provider="reddit",stage="guide",source=social.SOURCE,
                   copy="First try a local example. "+excerpt)
        packet=self.review.turn("engineering",public_post=draft,during=during)
        self.assertEqual([key for key,value in packet.items() if review.FACT in str(value)],["messages"])
        self.assertIn(handoff,str(packet["messages"]))
        self.reopen()

    def test_independent_sentence_in_the_same_handoff_survives_correction(self):
        self.prepare("x")
        self.adapt("Review this for the forum. "+review.FACT+" "+social.COPY,social.COPY)
        post=self.public.view()["posts"][0]
        self.assertFalse(self.f.rows("SELECT job FROM org_public_excerpts WHERE post=?",post["id"]))
        self.public.approve(post)
        self.correct()
        self.reopen()
        self.assertTrue(self.public.tick(social.ME,social.ABOUT,{"json":{"errors":[],"data":{"name":"t3_example"}}}))
        call,=self.public.calls()
        self.assertEqual(parse_qs(call.kwargs["body"].decode())["text"],[post["text"]])

    def test_mixed_handoff_retains_the_source_of_each_individual_finding(self):
        # Both original task reports contain both observations. Each returned
        # reflection supplied only one of them.
        other,source=self.review.result("editorial")
        text="Another observation was that "+OTHER
        self.review.turn("marketing",quality=review.q.vote(other),memory=text)
        note=self.f.one("SELECT id FROM org_notes WHERE body=?",text)[0]
        self.prepare("x",review.FACT+" "+OTHER,extra=(note,text))
        self.adapt(review.FACT+" "+OTHER+" "+social.COPY,"The report said «"+OTHER+"»")
        post=self.public.view()["posts"][0]
        self.assertEqual(self.f.one("SELECT job FROM org_public_excerpts WHERE post=?",post["id"])[0],other)
        self.public.approve(post)
        self.correct()
        self.reopen()
        self.assertEqual([p["state"] for p in self.public.view()["posts"]],["queued","held"])
        self.review.withdraw(source)
        self.reopen()
        self.assertEqual([p["state"] for p in self.public.view()["posts"]],["held","held"])

    def test_short_quote_inside_mixed_handoff_stays_pinned(self):
        short="Red v12 returned 0x01."
        with store.database(self.f.path,write=True) as db:
            other=self.review.tasks.launch(db,"editorial")
            source=self.review.tasks.finish(db,other,review.q.REPORT.replace(review.FACT,short))
        evidence=[dict(item) for item in review.q.EVIDENCE]
        evidence[0]["quote"]=short
        text="An independent trial reported "+short
        self.review.turn("marketing",quality=review.q.vote(other,evidence=evidence),memory=text)
        note=self.f.one("SELECT id FROM org_notes WHERE body=?",text)[0]
        self.prepare("x",review.FACT+" "+short,extra=(note,text))
        self.adapt(review.FACT+" «"+short+"» "+social.COPY,"Second run. "+short)
        post=self.public.view()["posts"][0]
        self.assertEqual(self.f.one("SELECT job FROM org_public_excerpts WHERE post=?",post["id"])[0],other)
        self.public.approve(post)
        self.review.withdraw(source)
        self.reopen()
        self.assertEqual(self.public.view()["posts"][0]["state"],"held")

    def test_clipped_handoff_uses_only_visible_words_without_merging_fields(self):
        self.prepare("x")
        text="Read the example. "+review.FACT+" "+social.COPY
        self.review.turn("coordinator","Pass the guide to Engineering.",public_post=NO_POST,
                         messages=[mail("engineering",text)])
        event=self.f.one("SELECT id FROM org_events WHERE body=?",text)[0]
        self.reopen()
        with store.database(self.f.path) as db:
            def copied(body,title=""):
                context=dict(direct_history=[dict(id=event,title=title,body=body)])
                return set(org_review_links.copied(db,context,review.FACT+" "+social.COPY))
            self.assertEqual(copied("«"+review.FACT.upper()+"»"),{self.job})
            self.assertFalse(copied(social.COPY))
            self.assertFalse(copied("a block hash.","Red v12 returned"))
            self.assertFalse(copied("Infra"+review.FACT))

    def test_explicit_task_assignment_keeps_its_linked_direction(self):
        direction="Recheck compatibility before preparing the release."
        text=f"Use Task #{self.job}. "+review.FACT+" "+direction
        self.review.turn("marketing","Pass the task to Design.",messages=[mail("design",text)])
        event=self.f.one("SELECT id FROM org_events WHERE body=?",text)[0]
        self.reopen()
        with store.database(self.f.path) as db:
            context=dict(messages=[dict(id=event,body=text)])
            self.assertEqual(set(org_review_links.copied(db,context,direction)),{self.job})

    def test_review_handoff_retires_approved_forum_copy_after_restart(self):
        self.forum_draft(review.FACT)
        post=self.public.view()["posts"][0]
        self.assertEqual(post["provider"],"reddit")
        self.public.approve(post)
        self.assertEqual(self.public.view()["posts"][0]["state"],"queued")
        self.correct()
        self.reopen()
        self.assertEqual([p["state"] for p in self.public.view()["posts"]],["held","held"])
        self.public.tick(social.ME,social.ABOUT,{"json":{"errors":[],"data":{"name":"t3_example"}}})
        self.assertFalse(self.public.calls())

    def test_review_handoff_does_not_pin_independent_forum_copy(self):
        self.forum_draft("Check the network guide.")
        self.public.approve(self.public.view()["posts"][0])
        self.correct()
        self.reopen()
        self.assertTrue(self.public.tick(social.ME,social.ABOUT,{"json":{"errors":[],"data":{"name":"t3_example"}}}))
        self.assertEqual([p["state"] for p in self.public.view()["posts"]],["sent","held"])
        self.assertEqual(len(self.public.calls()),1)

    def test_correction_during_recipient_turn_prevents_forum_draft(self):
        self.forum_draft(review.FACT,during=self.correct)
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0],"interrupted")
        self.assertFalse(self.f.rows("SELECT id FROM org_public_posts WHERE provider='reddit'"))

    def test_review_reply_and_memory_follow_only_one_of_two_visible_citations(self):
        other,source=self.review.result("editorial")
        text="Another observation was that "+OTHER
        self.review.turn("marketing",quality=review.q.vote(other),memory=text)
        note=self.f.one("SELECT id FROM org_notes WHERE body=?",text)[0]
        self.prepare("x",review.FACT+" "+OTHER,extra=(note,text))
        answer="The guide says "+review.FACT
        self.f.owner_action("message",member_id="coordinator",body="Which check appears first?")
        self.review.turn("coordinator",public_post=NO_POST,report=answer,memory=answer)
        def visible():
            self.reopen()
            with store.database(self.f.path) as db:
                history=org_chat.history(db,self.f.now+2,"dm:coordinator")
            return answer in str(history),self.review.active(answer)
        self.assertEqual(visible(),(True,True))
        self.review.withdraw(source)
        self.assertEqual(visible(),(True,True))
        self.correct()
        self.assertEqual(visible(),(False,False))

    def test_uncited_neighboring_sentence_in_review_remains_independent(self):
        self.prepare("x")
        answer="The guide says "+social.COPY
        self.f.owner_action("message",member_id="coordinator",body="What is the last instruction?")
        self.review.turn("coordinator",public_post=NO_POST,report=answer,memory=answer)
        self.correct()
        self.reopen()
        self.assertTrue(self.review.active(answer))
        with store.database(self.f.path) as db:
            self.assertIn(answer,str(org_chat.history(db,self.f.now+2,"dm:coordinator")))

    def test_correction_during_review_stops_handoff_reply_and_memory(self):
        self.prepare("x")
        answer="The guide says "+review.FACT
        self.review.turn("coordinator","Check and forward the example.",public_post=NO_POST,
                         messages=[mail("engineering",answer)],report=answer,memory=answer,during=self.correct)
        self.reopen()
        self.assertEqual(tuple(self.f.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",1))
        self.assertFalse(self.f.rows("SELECT id FROM org_events WHERE body=?",answer))
        self.assertFalse(self.review.active(answer))

    def test_correction_before_reviewer_send_avoids_charge(self):
        self.prepare("x")
        count=len(self.f.sent)
        self.f.ask("coordinator","Please forward the example.")
        self.assertTrue(self.f.tick(after=10,before=self.correct,public_post=NO_POST,
                                    messages=[mail("engineering",review.FACT)]))
        self.assertEqual(len(self.f.sent),count)
        self.assertEqual(tuple(self.f.one("SELECT status,charged FROM org_turns ORDER BY id DESC LIMIT 1")),
                         ("interrupted",0))
        self.assertEqual(self.f.one("SELECT state FROM org_public_posts")[0],"held")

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
