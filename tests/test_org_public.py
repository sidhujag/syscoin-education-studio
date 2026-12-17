"""Private SQLite, scripted grants and in-memory HTTPS transport only."""
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import studio
from studio import cloud_public as worker, org_grants, org_public as ledger, org_store as store, org_social
from tests import test_org_runtime as scripted
from tests.test_org_social import (Reply, TOKEN, X_ME, ME, post, mentions, comment, listing, incoming)


ABOUT={"kind":"t5","data":{"subreddit_type":"public","display_name":"Syscoin"}}
SOURCE="https://syscoin.org/learn"
COPY="Try a local example before connecting to a test network."


class Permissions:
    def __init__(self):
        self.allowed={"social_read","publish","correct"}
        self.claims={}
        self.finished={}
        self.rev=1
        self.limit=400000

    def find(self,db,now,actor,action,target):
        if actor=="marketing" and action in self.allowed and target in ("x:42","reddit:acct123"):
            return dict(id=21,revision=self.rev,day_limit=10,max_micros=self.limit)

    def claim(self,db,now,actor,action,target,request_id,*,max_micros,evidence,grant_id):
        if (not self.find(db,now,actor,action,target) or grant_id!=21 or max_micros>self.limit or
                any(c[0]==request_id for c in self.claims.values())):
            return None
        n=len(self.claims)+1
        self.claims[n]=(request_id,action,target,max_micros,evidence,self.rev)
        return n

    def current(self,db,now,claim):
        req,action,_,_,_,rev=self.claims[claim]
        return claim not in self.finished and action in self.allowed and self.rev==rev

    def finish(self,db,now,claim,outcome,*,spent_micros=None,receipt=""):
        if claim in self.finished:
            assert self.finished[claim][0]=="unknown" and outcome=="succeeded" and receipt
        self.finished[claim]=(outcome,spent_micros,receipt)


class Public(unittest.TestCase):
    def setUp(self):
        f=self.f=scripted.OrganizationRuntime()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.g=Permissions()
        self.enterContext(patch.object(studio,"org_grants",self.g,create=True))
        self.enterContext(patch.dict(os.environ,{"STUDIO_REDDIT_CONTACT":"StudioMember"}))
        self.http=self.enterContext(patch.object(org_social,"HTTPSConnection")).return_value
        self.key=self.enterContext(patch.object(worker,"_key",return_value=TOKEN))
        self.enterContext(patch("time.time",side_effect=lambda:self.f.now))
        self.s=SimpleNamespace(swarm=f.swarm)

    def connect(self,p="x",rev=1,**kw):
        a=dict(account_id="42" if p=="x" else "acct123",handle="StudioMember",purpose="education",
               subreddit="" if p=="x" else "syscoin",member_id="marketing",custodian="Sample Custodian",
               approved=True,writable=True,fee=400000 if p=="x" else 0)
        a.update(kw)
        with store.database(self.f.path,write=True) as db:ledger.configure(db,self.f.now,p,rev,a)

    def view(self):
        with store.database(self.f.path) as db:return ledger.view(db,self.f.now)

    def tick(self,*responses,after=1):
        self.f.now+=after
        self.http.getresponse.side_effect=[r if isinstance(r,(Reply,Exception)) else Reply(r) for r in responses]
        return worker.tick(self.s,lambda:self.f.now)

    def calls(self):
        return [c for c in self.http.request.call_args_list if c.args[0]=="POST"]

    def ready(self,p="x",**kw):
        self.connect(p,**kw)
        self.assertTrue(self.tick(X_ME) if p=="x" else self.tick(ME,ABOUT))
        self.assertEqual(self.view()["accounts"][0]["state"],"ready")

    def action(self,actor,op,*,expected=None,**kw):
        with store.database(self.f.path,write=True) as db:
            who=store.member(db,actor)
            c={}
            s={"required":[],"properties":{}}
            ledger.offer(db,who,c,s,self.f.now)
            d=dict(action=op,post_id=0,stage="guide",provider="x",source=SOURCE,copy=COPY,digest="")
            d.update(kw)
            result=ledger.apply(db,who,c,{"public_post":d},self.f.now)
            if expected:self.assertIn(expected,result)
            return result

    def draft(self,p="x",prior=0,body=COPY):
        self.action("marketing","correct" if prior else "draft",expected="review",provider=p,post_id=prior,copy=body)
        return self.view()["posts"][0]

    def approve(self,row):
        self.action("coordinator","approve",expected="queued",post_id=row["id"],digest=row["digest"])

    def budgets(self,*,total=400000,daily=5,reads=5):
        from tests.test_org_grants import TARGETS, payload
        self.enterContext(patch.object(studio,"org_grants",org_grants))
        self.connect()
        with store.database(self.f.path,write=True) as db:
            for op,limit,count in (("publish",total,daily),("correct",400000,1),("social_read",2000000,reads)):
                grant=payload(actor="marketing",team=False,target="x:42",operation=op,day_limit=count,
                              limit_micros=limit,max_micros=400000,expires_at=self.f.now+7*store.DAY)
                org_grants.manage(db,self.f.now,grant,TARGETS)
        self.assertTrue(self.tick(X_ME))

    def permissions(self):
        with store.database(self.f.path) as db:
            c={}
            ledger.offer(db,store.member(db,"marketing"),c,dict(properties={},required=[]),self.f.now)
            return c["project_accounts"][0]["permissions"]

    def prior_charge(self,at):
        # Recreate a queue or review saved before drafts checked the remaining allowance.
        with store.database(self.f.path,write=True) as db:
            key=org_grants.claim(db,at,"marketing","publish","x:42","older",evidence="earlier",max_micros=400000)
            self.assertTrue(org_grants.finish(db,at,key,"succeeded",receipt="older"))

    def test_last_paid_write_retains_receipt_and_independent_correction(self):
        self.budgets(daily=1,reads=1)
        p=self.draft()
        self.approve(p)
        self.assertTrue(self.tick(X_ME,Reply({"data":{"id":"111"}},201)))
        self.assertEqual(self.view()["posts"][0]["state"],"sent")
        self.assertFalse(self.tick())
        self.f.now+=store.DAY
        self.assertEqual(self.permissions(),["correct"])
        self.action("marketing","draft",copy="Read the updated network guide before setup.",expected="held")
        self.approve(self.draft(prior=p["id"],body="Choose the corrected network for the example."))
        self.assertTrue(self.tick(X_ME,Reply({"data":{"id":"112"}},201)))
        self.assertEqual([p["state"] for p in self.view()["posts"]],["sent","sent"])
        self.assertEqual(len(self.calls()),2)

    def test_exhausted_review_cannot_be_approved(self):
        self.budgets()
        p=self.draft()
        self.prior_charge(self.f.now)
        self.action("coordinator","approve",post_id=p["id"],digest=p["digest"],expected="held")
        self.assertEqual(self.view()["posts"][0]["state"],"review")
        self.assertTrue(self.tick(X_ME,mentions()))
        self.assertFalse(self.tick())

    def test_old_unfunded_queue_releases_reads_after_restart(self):
        self.budgets()
        self.approve(self.draft())
        self.prior_charge(self.f.now)
        self.f.restart()
        self.s.swarm=self.f.swarm
        self.assertTrue(self.tick())
        self.assertEqual(self.view()["posts"][0]["state"],"held")
        self.assertTrue(self.tick(X_ME,mentions()))
        self.assertFalse(self.tick())
        self.assertFalse(self.calls())
        self.assertEqual([r[0] for r in self.f.rows("SELECT operation FROM org_public_attempts ORDER BY id")],
                         ["verify","poll"])

    def test_daily_wait_keeps_review_and_funded_reads_until_capacity_returns(self):
        self.budgets(total=800000,daily=1)
        prior=self.f.now
        self.f.now+=20
        self.approve(self.draft())
        self.prior_charge(prior)
        self.assertEqual(self.permissions(),["correct"])
        self.assertTrue(self.tick(X_ME,mentions()))
        self.assertFalse(self.tick())
        self.assertEqual(self.view()["posts"][0]["state"],"queued")
        self.f.now=prior+store.DAY-1
        self.assertTrue(self.tick(X_ME,Reply({"data":{"id":"111"}},201)))
        self.assertEqual(self.view()["posts"][0]["state"],"sent")
        self.assertEqual(len(self.calls()),1)

    def test_disabled_then_permission_and_identity_checks(self):
        self.assertFalse(self.tick())
        self.g.allowed.clear()
        self.connect()
        self.assertFalse(self.tick())
        self.g.allowed.add("social_read")
        self.g.limit=300000
        self.assertFalse(self.tick())
        self.key.assert_not_called()
        self.g.limit=400000
        self.assertTrue(self.tick({"data":{**X_ME["data"],"id":"43"}}))
        self.assertEqual(self.view()["accounts"][0]["state"],"blocked")
        self.assertFalse(self.tick(after=90000))
        self.assertFalse(self.calls())
        self.assertNotIn(TOKEN,str(self.view()))

    def release_sample(self,*,age=90,tag="v5.0.1",preview=False,issue=""):
        from datetime import datetime,timezone
        from studio import cloud_readings, research_feed
        repo="syscoin/syscoin"
        link=f"https://github.com/{repo}/releases/tag/{tag}"
        stamp=datetime.fromtimestamp(self.f.now-age,timezone.utc).isoformat()
        entries=cloud_readings._changes(repo,"releases",[dict(tag_name=tag,html_url=link,
            draft=False,prerelease=preview,published_at=stamp)],self.f.now)
        with store.database(self.f.path,write=True) as db:
            db.execute(research_feed.SCHEMA)
            cloud_readings._save(db,(repo,"releases"),self.f.now,entries,issue,0)
        return link

    def test_release_draft_needs_a_current_published_source_and_stable_publication(self):
        self.ready()
        self.enterContext(patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"1"}))
        url=self.release_sample(preview=True)
        def attempt(expect):
            self.action("marketing","draft",stage="release",source=url,expected=expect)
        attempt("held")
        self.release_sample(tag="v5.0.2")
        attempt("held")
        self.release_sample(issue="stale")
        attempt("held")
        self.release_sample()
        self.f.now+=7200
        attempt("held")
        self.release_sample()
        attempt("review")
        post=self.view()["posts"][0]
        self.release_sample(age=45)  # Same tag, different published revision.
        self.action("coordinator","approve",post_id=post["id"],digest=post["digest"],expected="held")
        self.assertFalse(self.calls())
        self.action("coordinator","decline",post_id=post["id"],digest=post["digest"],expected="declined")

    def test_release_link_in_guide_needs_evidence_and_an_exact_version(self):
        self.ready()
        url=self.release_sample()
        with patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"0"}):
            self.action("marketing","draft",stage="guide",source=url,expected="held")
        self.enterContext(patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"1"}))
        for copy in ("Version 5.0.2 is out.","Lee las notas de la versión 5.0.2.",
                     "Core v5.0.2 ships with the new instructions.","v5.0.1 is deployed on mainnet."):
            self.action("marketing","draft",stage="release",source=url,copy=copy,expected="held")
        self.action("marketing","draft",stage="guide",source=url,copy="See the v5.0.1 notes.",expected="review")
        def details():
            with store.database(self.f.path) as db:
                ctx={}
                ledger.offer(db,store.member(db,"coordinator"),ctx,dict(properties={},required=[]),self.f.now)
                return ctx["post_reviews"][0]["release_reading"]
        self.assertEqual(details(),dict(tag="v5.0.1",published_at=self.f.now-90,checked_at=self.f.now))
        self.release_sample(preview=True)
        self.assertEqual(details(),dict(unavailable=True))

    def test_correct_only_the_verified_tag_of_a_sent_release(self):
        self.ready()
        self.enterContext(patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"1"}))
        url=self.release_sample()
        self.action("marketing","draft",stage="release",source=url,expected="review")
        post=self.view()["posts"][0]
        self.approve(post)
        self.assertTrue(self.tick(X_ME,Reply({"data":{"id":"111"}},201)))
        self.action("marketing","correct",post_id=post["id"],stage="release",source=url,expected="held")
        newer=self.release_sample(tag="v5.0.2")
        self.action("marketing","correct",post_id=post["id"],stage="release",source=newer,expected="review")
        self.approve(self.view()["posts"][0])
        self.assertTrue(self.tick(X_ME,Reply({"data":{"id":"112"}},201)))
        self.assertEqual(len(self.calls()),2)

    def test_older_queue_cannot_send_a_mismatched_release_version(self):
        self.ready()
        self.enterContext(patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"1"}))
        url=self.release_sample()
        # Simulate a decision made before version validation was introduced.
        with patch.object(ledger,"_check_version",return_value=None):
            self.action("marketing","draft",stage="release",source=url,
                        copy="Read the notes for v5.0.2.",expected="review")
            self.approve(self.view()["posts"][0])
        self.tick()
        self.assertFalse(self.calls())
        self.assertEqual(self.view()["posts"][0]["state"],"held")

    def test_unchanged_release_survives_refresh_and_ordinary_review(self):
        self.ready()
        self.enterContext(patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"1"}))
        url=self.release_sample()
        self.action("marketing","draft",stage="release",source=url,expected="review")
        self.f.now+=2
        self.release_sample(age=92)
        self.approve(self.view()["posts"][0])
        self.assertTrue(self.tick(X_ME,Reply({"data":{"id":"111"}},201)))
        self.assertEqual(len(self.calls()),1)

    def test_missing_release_between_identity_read_and_write_cancels_send(self):
        self.ready()
        self.enterContext(patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"1"}))
        url=self.release_sample()
        self.action("marketing","draft",stage="release",source=url,expected="review")
        self.approve(self.view()["posts"][0])
        def changed(*args):
            self.release_sample(preview=True)
            return dict(handle="StudioMember",account_id="42")
        with patch.object(org_social,"identity",side_effect=changed):
            self.tick()
        self.assertFalse(self.calls())
        self.assertEqual(self.view()["posts"][0]["state"],"held")

    def test_happy_path_and_linked_correction(self):
        self.ready()
        p=self.draft()
        self.action("marketing","approve",post_id=p["id"],digest=p["digest"],expected="held")
        self.action("coordinator","approve",post_id=p["id"],digest="other",expected="held")
        self.assertEqual(self.view()["posts"][0]["state"],"review")
        self.approve(p)
        self.tick(X_ME,Reply({"data":{"id":"111"}},201))
        self.assertEqual(len(self.calls()),1)
        self.assertEqual(self.calls()[0].args,("POST","/2/tweets"))
        self.assertEqual(json.loads(self.calls()[0].kwargs["body"]),{"text":p["text"]})
        self.assertEqual(self.view()["posts"][0]["url"],"https://x.com/StudioMember/status/111")
        self.assertEqual(self.g.finished[2],("succeeded",None,"111"))
        self.assertEqual(self.g.claims[2][4],p["digest"])
        self.action("marketing","draft",expected="held")
        c=self.draft(prior=p["id"],body="Use the new testnet guide to choose the correct network.")
        self.assertIn("Correction to https://x.com/StudioMember/status/111",c["text"])
        self.approve(c)
        self.tick(X_ME,Reply({"data":{"id":"112"}},201))
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["corrections"],1)
        self.assertEqual(self.g.claims[3][1],"correct")
        self.tick(X_ME,{"data":dict(id="111",author_id="42",text=p["text"],
                  public_metrics={"reply_count":0,"impression_count":82,"private":"not saved"})},after=21601)
        sample=self.view()["posts"][1]["samples"][0]
        self.assertEqual(sample["counters"],{"impression_count":82,"reply_count":0})
        self.assertNotIn(TOKEN,str(self.view()))

    def test_timeout_never_reposts_owner_reconciles_exact_native_copy(self):
        self.ready()
        p=self.draft()
        self.approve(p)
        self.tick(X_ME,TimeoutError("uncertain"))
        self.assertEqual(self.view()["posts"][0]["state"],"unknown")
        self.assertEqual(self.g.finished[2][0],"unknown")
        self.f.restart()
        self.s.swarm=self.f.swarm
        self.tick(X_ME,mentions(),after=86401)
        self.assertEqual(len(self.calls()),1)
        self.action("marketing","draft",copy="A separate guide",expected="held")
        command=dict(action="reconcile",post_id=p["id"],digest=p["digest"],approved=True,remote="456")
        worker.edit(self.s,command)
        self.tick(X_ME,{"data":{"id":"456","author_id":"777","text":p["text"]}})
        self.assertEqual(self.view()["posts"][0]["state"],"unknown")
        worker.edit(self.s,command)
        self.tick(X_ME,{"data":{"id":"456","author_id":"42","text":"Different"}})
        self.assertEqual(self.view()["posts"][0]["state"],"unknown")
        self.assertEqual(self.g.finished[2][0],"unknown")
        worker.edit(self.s,command)
        self.tick(X_ME,{"data":{"id":"456","author_id":"42","text":p["text"].replace(SOURCE,"https://t.co/abcd"),
            "entities":{"urls":[dict(url="https://t.co/abcd",expanded_url=SOURCE)]}}})
        self.assertEqual(self.view()["posts"][0]["state"],"sent")
        self.assertEqual(self.g.finished[2],("succeeded",None,"456"))
        self.assertEqual(self.g.finished[6][0],"succeeded")
        with store.database(self.f.path) as db:
            self.assertEqual(tuple(db.execute("""SELECT claim,status,receipt FROM org_public_attempts
                WHERE job=? AND operation='write'""",(p["id"],)).fetchone()),(2,"succeeded","456"))
        self.assertEqual(len(self.calls()),1)
        self.assertNotIn("uncertain",str(self.view()["posts"]))

    def test_stale_worker_after_an_interrupted_send_is_unknown(self):
        self.ready()
        self.approve(self.draft())
        with patch.object(org_social,"submit",side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):self.tick(X_ME)
        self.assertEqual(self.view()["posts"][0]["state"],"sending")
        self.f.restart()
        self.s.swarm=self.f.swarm
        self.tick(X_ME,mentions(),after=worker.TIMEOUT)
        self.assertEqual(self.view()["posts"][0]["state"],"unknown")
        self.assertEqual(self.g.finished[2][0],"unknown")
        self.assertFalse(self.calls())

    def test_stop_or_revoke_at_identity_boundary(self):
        self.ready()
        self.approve(self.draft())
        def revoke(*args):
            self.g.allowed.remove("publish")
            return dict(handle="StudioMember",account_id="42")
        with patch.object(org_social,"identity",side_effect=revoke):
            self.tick()
        self.assertFalse(self.calls())
        self.assertEqual(self.view()["posts"][0]["state"],"held")
        self.g.allowed.add("publish")
        self.f.now+=5
        self.approve(self.draft())
        def stop(*args):
            self.f.stop()
            return dict(handle="StudioMember",account_id="42")
        with patch.object(org_social,"identity",side_effect=stop):self.tick()
        self.assertFalse(self.calls())
        self.assertFalse(self.tick())
        self.assertEqual(self.view()["posts"][0]["state"],"held")

    def test_rate_refusal_not_replayed(self):
        self.ready()
        self.approve(self.draft())
        self.tick(X_ME,Reply({},429,**{"Retry-After":"120"}))
        self.assertEqual(self.view()["posts"][0]["state"],"rejected")
        self.assertFalse(self.tick(after=119))
        self.tick(X_ME,mentions(),after=1)
        self.assertEqual(len(self.calls()),1)

    def test_reddit_with_public_recheck_and_custodian_evidence(self):
        self.ready("reddit")
        p=self.draft("reddit")
        self.approve(p)
        self.tick(ME,ABOUT,{"json":{"errors":[],"data":{"name":"t3_example"}}})
        request,=self.calls()
        self.assertEqual(request.args,("POST","/api/submit"))
        form=parse_qs(request.kwargs["body"].decode())
        self.assertEqual((form["sr"],form["kind"],form["resubmit"]),(["syscoin"],["self"],["false"]))
        self.assertEqual(self.g.finished[2],("succeeded",0,"t3_example"))
        self.f.now+=3
        at=self.f.now
        first=dict(name="t3_example",author_fullname="t2_acct123",subreddit_type="public",is_self=True,subreddit="Syscoin")
        article=listing(other=[{"kind":"t3","data":first}])
        base=dict(created_utc=at,parent_id="t3_example",link_id="t3_example")
        visible=listing(comment("abc",**base,body="What network?"),
                        comment("def",**base,subreddit_type="private",body="Private?"),
                        comment("xyz",**base,author="StudioMember",body="Self talk?"))
        self.tick(ME,ABOUT,[article,visible])
        self.assertFalse(any("/message/" in c.args[1] for c in self.http.request.call_args_list))
        question,=self.view()["questions"]
        self.assertEqual(question["url"],"https://www.reddit.com/r/syscoin/comments/example/_/abc/")
        self.assertFalse(self.f.rows("SELECT 1 FROM org_events WHERE member_id='owner' AND kind='case'"))
        self.assertEqual(self.f.one("SELECT peer_id FROM org_events WHERE kind='case'")[0],"community")
        self.assertNotIn("Private?",str(self.view()))
        k=question["case_id"]
        body="Use testnet for the example."
        worker.edit(self.s,dict(action="draft_answer",case_id=k,revision=1,draft=body,evidence=SOURCE))
        base="https://www.reddit.com/r/syscoin/comments/example/_/"
        verify=dict(action="verify_answer",case_id=k,revision=2,observed=body,reply_url=base+"other/",approved=True)
        with self.assertRaises(ValueError):worker.edit(self.s,dict(verify,reply_url=base.replace("example","post124")+"other/"))
        worker.edit(self.s,verify)
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["answered"],1)
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],0)
        confirm=dict(action="confirm",case_id=k,revision=3,approved=True,evidence=base+"thanks/")
        with self.assertRaises(ValueError):worker.edit(self.s,dict(confirm,evidence=base+"other/"))
        worker.edit(self.s,confirm)
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],1)
        self.assertEqual(len(self.calls()),1)

    def test_one_requester_confirmation_per_native_id_across_restarts(self):
        self.ready()
        self.tick(X_ME,mentions(post(501,at=self.f.now),post(502,at=self.f.now)))
        a,b=[q["case_id"] for q in self.view()["questions"]]
        answer="Check the settings in the testnet guide."
        for case,reply in ((a,601),(b,602)):
            worker.edit(self.s,dict(action="draft_answer",case_id=case,revision=1,draft=answer,evidence=SOURCE))
            worker.edit(self.s,dict(action="verify_answer",case_id=case,revision=2,approved=True,
                reply_url=f"https://x.com/StudioMember/status/{reply}",observed=answer))
        confirm=dict(action="confirm",revision=3,approved=True)
        worker.edit(self.s,dict(confirm,case_id=a,evidence="https://twitter.com/Reader/status/701"))
        self.f.restart()
        self.s.swarm=self.f.swarm
        for link in ("i/web/status/701","Other/status/701","StudioMember/status/703","i/web/status/601"):
            with self.subTest(link=link),self.assertRaises(ValueError):
                worker.edit(self.s,dict(confirm,case_id=b,evidence="https://x.com/"+link))
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],1)
        self.assertNotIn("Reader",str(self.view()))
        worker.edit(self.s,dict(confirm,case_id=b,evidence="https://x.com/i/web/status/702"))
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],2)

    def test_no_post_is_also_a_support_answer_or_feedback_in_either_order(self):
        self.ready()
        self.tick(X_ME,mentions(post(501,at=self.f.now)))
        question,=self.view()["questions"]
        p=self.draft()
        self.approve(p)
        self.tick(X_ME,Reply({"data":{"id":"701"}},201))
        self.f.restart()
        self.s.swarm=self.f.swarm
        item=dict(case_id=question["case_id"],approved=True)
        answer="Use the current guide to select the network."
        worker.edit(self.s,dict(action="draft_answer",case_id=item["case_id"],revision=1,
                                draft=answer,evidence=SOURCE))
        verify=dict(item,action="verify_answer",revision=2,observed=answer)
        for link in ("https://x.com/StudioMember/status/701","https://twitter.com/i/web/status/701"):
            with self.assertRaises(store.Conflict):
                worker.edit(self.s,dict(verify,reply_url=link))
        worker.edit(self.s,dict(verify,reply_url="https://x.com/StudioMember/status/601"))
        confirm=dict(item,action="confirm",revision=3)
        with self.assertRaises(ValueError):
            worker.edit(self.s,dict(confirm,evidence="https://x.com/i/web/status/701"))
        corrected=self.draft(prior=p["id"],body="Read the updated section about testnet settings.")
        self.approve(corrected)
        self.tick(X_ME,TimeoutError())
        cmd=dict(action="reconcile",post_id=corrected["id"],digest=corrected["digest"],approved=True)
        for remote in ("501","601","701"):
            with self.assertRaises(ValueError):
                worker.edit(self.s,dict(cmd,remote=remote))
        worker.edit(self.s,dict(cmd,remote="702"))
        with self.assertRaises(ValueError):
            worker.edit(self.s,dict(confirm,evidence="https://x.com/i/web/status/702"))
        worker.edit(self.s,dict(confirm,evidence="https://x.com/i/web/status/703"))
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["requester_confirmed"],1)
        self.assertEqual(len(self.calls()),2)

    def test_reddit_lost_receipt_stays_bound_to_approved_subreddit(self):
        self.connect("reddit",subreddit="Sys_coin")
        first=dict(ABOUT,data=dict(ABOUT["data"],display_name="Sys_Coin"))
        self.tick(ME,first)
        p=self.draft("reddit")
        self.approve(p)
        self.tick(ME,first,TimeoutError())
        candidate=dict(action="reconcile",post_id=p["id"],digest=p["digest"],approved=True,remote="t3_story")
        self.assertEqual(self.view()["posts"][0]["state"],"unknown")
        worker.edit(self.s,candidate)
        self.f.restart()
        self.s.swarm=self.f.swarm
        self.connect("reddit",rev=2,subreddit="SysXcoin")
        self.tick(ME,dict(ABOUT,data=dict(ABOUT["data"],display_name="SysXcoin")))
        with self.assertRaisesRegex(ValueError,"original subreddit"):
            worker.edit(self.s,candidate)
        self.assertFalse(self.tick())
        self.assertEqual(self.view()["posts"][0]["state"],"unknown")
        self.assertFalse(self.view()["posts"][0]["candidate"])
        self.connect("reddit",rev=3,subreddit="sys_coin")
        self.tick(ME,dict(ABOUT,data=dict(ABOUT["data"],display_name="Sys_Coin")))
        worker.edit(self.s,candidate)
        row=dict(name="t3_story",author_fullname="t2_acct123",subreddit_type="public",is_self=True,
                 subreddit="Sys_Coin",title=p["title"],selftext=p["text"],score=6)
        self.tick(ME,listing(other=[dict(kind="t3",data=row)]))
        self.assertEqual(self.view()["posts"][0]["state"],"sent")
        self.assertEqual(len(self.calls()),1)

    def test_daily_original_and_correction_each_have_one_slot_in_either_order(self):
        self.ready()
        p=self.draft()
        self.approve(p)
        self.tick(X_ME,Reply({"data":{"id":"721"}},201))
        self.f.now+=store.DAY+20
        self.approve(self.draft(prior=p["id"],body="Correct the network entry before trying the second example."))
        self.tick(X_ME,Reply({"data":{"id":"722"}},201))
        self.f.restart()
        self.s.swarm=self.f.swarm
        self.approve(self.draft(body="Check the current sync panel on your node."))
        self.tick(X_ME,Reply({"data":{"id":"723"}},201))
        self.assertEqual(len(self.calls()),3)
        newest=self.view()["posts"][0]
        self.assertEqual(newest["remote"],"723")
        self.approve(self.draft(prior=newest["id"],body="Choose a public archive for complete historical results."))
        with store.database(self.f.path) as db:
            self.assertNotEqual(worker._candidate(db,ledger.account(db,"x"),self.f.now)[0],"write")

    def test_private_or_repeated_x_content_cannot_start_a_send(self):
        self.ready()
        items=mentions(post(501,at=self.f.now),post(502,at=self.f.now),post(503,at=self.f.now,possibly_sensitive=True),
                       post(504,at=self.f.now,text="@StudioMember thanks."))
        self.tick(X_ME,items)
        self.assertEqual(len(self.view()["questions"]),2)
        self.assertEqual(self.view()["accounts"][0]["outcomes"]["repeated_text"],1)
        self.tick(X_ME,items,after=21601)
        self.assertEqual(len(self.view()["questions"]),2)
        self.assertFalse(self.calls())
        with store.database(self.f.path) as db:
            for actor in ("marketing","coordinator","engineering"):
                c={}
                ledger.offer(db,store.member(db,actor),c,{"properties":{},"required":[]},self.f.now)
                if actor=="engineering":
                    self.assertNotIn("public_outcomes",c)
                else:
                    counts,=c["public_outcomes"]
                    self.assertEqual((counts["questions"],counts["repeated_text"],counts["fee_ceiling"]),(2,1,1200000))
                    self.assertNotIn("Custodian",str(c))
        self.assertNotIn("PublicReader",str(self.view()))
        self.assertNotIn("What does this mean",str(self.view()))

    def test_simulations_missing_disclosure_unsupported_claims_and_reassignment(self):
        for fields in (dict(approved=False),dict(fee=0),dict(custodian=""),dict(member_id="inactive")):
            with self.assertRaises(ValueError):self.connect(**fields)
        self.ready()
        with store.database(self.f.path) as db:
            for ctx in (dict(huddle={}),dict(voice_request={}),dict(simulation=True),dict(group_request={})):
                schema={"properties":{},"required":[]}
                self.assertFalse(ledger.offer(db,store.member(db,"marketing"),ctx,schema,self.f.now))
                self.assertEqual(schema["properties"],{})
        for invalid in (dict(copy="@PublicReader Click now."),dict(copy="This fix shipped."),
                        dict(source="https://other.example/path"),dict(stage="release"),dict(copy="Sponsored offer"),
                        dict(copy="https://syscoin.org/"),dict(copy="We need u/Reader to try this")):
            self.action("marketing","draft",expected="held",**invalid)
        p=self.draft()
        self.connect(rev=2)
        self.action("coordinator","approve",expected="held",digest=p["digest"],post_id=p["id"])
        self.assertFalse(self.calls())

    def test_grant_revision_and_snapshot_changes_invalidate_review(self):
        self.ready()
        p=self.draft()
        self.g.rev+=1
        self.action("coordinator","approve",post_id=p["id"],digest=p["digest"],expected="held")
        self.g.rev-=1
        self.approve(p)
        self.f.update("UPDATE org_public_posts SET text='Stale revision' WHERE id=1")
        self.tick(X_ME,mentions())
        self.assertFalse(self.calls())
        self.assertEqual(self.view()["posts"][0]["state"],"held")

    def test_key_denial_stops_read_traffic(self):
        self.connect()
        self.assertTrue(self.tick(Reply({},401)))
        self.assertEqual(self.view()["accounts"][0]["state"],"blocked")
        self.assertFalse(self.tick(after=86400))
        self.assertEqual(self.http.request.call_count,1)

    def test_operator_cannot_publish_on_read_only_connection(self):
        self.ready(writable=False)
        self.action("marketing","draft",expected="held")
        self.assertFalse(self.view()["posts"])
        self.assertFalse(self.calls())

    def test_same_provider_lease_prevents_nested_dispatch(self):
        self.ready()
        self.approve(self.draft())
        def sent(*args):
            self.assertFalse(worker.tick(self.s,lambda:self.f.now))
            return "333"
        with patch.object(org_social,"submit",side_effect=sent) as send:
            self.tick(X_ME)
            send.assert_called_once()
        self.assertEqual(self.view()["posts"][0]["remote"],"333")

    def test_resource_sealing_with_in_memory_row_no_key_reveal_or_provider_access(self):
        from contextlib import contextmanager
        try:
            from cryptography.hazmat.primitives.ciphers.aead import AESGCM
            from studio import cloud_resources as resources
        except ImportError:
            self.skipTest("Hosted resource libraries required")
        cipher=AESGCM(b"z"*32)
        rows={}
        class Local:
            def execute(self,sql,args):
                if sql.startswith("INSERT"):
                    rows.setdefault(args[0],(args[0],0,0,*args[1:]))
                elif sql.startswith("UPDATE"):
                    now,nonce,blob,slot=args
                    rows[slot]=(slot,rows[slot][1]+1,now,nonce,blob)
                else:
                    raise AssertionError("Unexpected database operation")
        @contextmanager
        def local(_):
            yield Local(),cipher
        action=dict(provider="x",action="save",revision=0,account_id="42",handle="StudioMember",
            custodian="Sample Custodian",value=TOKEN,member_id="marketing",approved=True,writable=True,
            purpose="education",subreddit="",fee=400000)
        with patch.object(resources,"_database",local),patch.object(resources,"_locked",lambda db,name:rows[name]):
            a=worker.edit(self.s,action)["accounts"][0]
            self.assertNotIn(TOKEN,str(a))
            self.assertNotIn(TOKEN.encode(),rows["project:x"][4])
            self.assertEqual(resources._open(cipher,rows["project:x"]),TOKEN.encode())
            self.assertFalse(self.http.request.called)
            with self.assertRaises(store.Conflict):worker.edit(self.s,action)
            with self.assertRaises(ValueError):resources.edit(self.s,dict(slot="project:x",revision=1,action="reveal"))
            result=worker.edit(self.s,dict(provider="x",revision=1,action="remove"))
            self.assertEqual(result["accounts"][0]["state"],"disconnected")
            self.assertEqual(resources._open(cipher,rows["project:x"]),b"")
            self.assertFalse(self.tick())

    def test_private_subreddit_or_wrong_project_prevents_reddit_dispatch(self):
        self.ready("reddit")
        self.approve(self.draft("reddit"))
        self.tick(ME,{"kind":"t5","data":{"display_name":"Syscoin","subreddit_type":"private"}})
        self.assertEqual(self.view()["posts"][0]["state"],"held")
        self.assertFalse(self.calls())
        self.f.now+=5
        self.approve(self.draft("reddit"))
        self.tick(dict(ME,id="different"))
        self.assertEqual(self.view()["accounts"][0]["state"],"blocked")
        self.assertFalse(self.calls())

    def test_reddit_observation_requires_original_author_exact_post_and_title(self):
        self.ready("reddit")
        p=self.draft("reddit")
        self.approve(p)
        self.tick(ME,ABOUT,{"json":{"errors":[],"data":{"name":"t3_example"}}})
        row=dict(name="t3_example",author_fullname="t2_other",title=p["title"],selftext=p["text"],
                 is_self=True,subreddit="syscoin",subreddit_type="public",num_comments=6,score=10)
        self.tick(ME,listing(other=[{"kind":"t3","data":row}]),after=21600)
        self.assertEqual(self.view()["posts"][0]["samples"],[])
        row["author_fullname"]="t2_acct123"
        self.http.getresponse.side_effect=[Reply(listing(other=[{"kind":"t3","data":row}]))]
        self.assertEqual(org_social.observe(self.view()["accounts"][0],TOKEN,"t3_example",p["title"],p["text"]),
                         {"num_comments":6,"score":10})

    def test_cancel_preflight_cannot_begin_a_send(self):
        self.ready()
        p=self.draft()
        self.approve(p)
        def cancel(*args):
            worker.edit(self.s,dict(action="cancel",post_id=p["id"],digest=p["digest"],approved=True,remote=""))
            return dict(handle="StudioMember",account_id="42")
        with patch.object(org_social,"identity",side_effect=cancel):
            self.tick()
        self.assertFalse(self.calls())
        self.assertEqual(self.view()["posts"][0]["state"],"declined")
