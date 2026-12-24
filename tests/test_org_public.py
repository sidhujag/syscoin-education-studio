"""Private SQLite, scripted grants and in-memory HTTPS transport only."""
import json
import os
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs

import studio
from studio import cloud_public as worker, org_grants, org_public as ledger, org_store as store, org_social
from tests import historical_workspace_fixture as scripted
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
        f=self.f=scripted.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.g=Permissions()
        self.enterContext(patch.object(studio,"org_grants",self.g,create=True))
        self.enterContext(patch.dict(os.environ,{"STUDIO_REDDIT_CONTACT":"StudioMember"}))
        self.http=self.enterContext(patch.object(org_social,"HTTPSConnection")).return_value
        f.update("UPDATE org_control SET enabled=1") # Prior historical record; never admits central execution.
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

    def record_mentions(self,page,*,since=0):
        """Explicit confirmed prior public sample. Actual parser, no provider I/O."""
        with store.database(self.f.path,write=True) as db:
            account=ledger.account(db,"x")
            with patch.object(org_social,"_get",return_value=json.loads(json.dumps(page))):
                rows=list(org_social._x_items(TOKEN,account,since))
            return ledger.collect(db,account,rows,self.f.now)

    def calls(self):
        return [c for c in self.http.request.call_args_list if c.args[0]=="POST"]

    def ready(self,p="x",**kw):
        # Account verification is a recorded historical fact, not a new check.
        self.f.now-=1
        self.connect(p,**kw)
        self.f.now+=1
        self.f.update("UPDATE org_public_accounts SET state='ready',checked=? WHERE provider=?",self.f.now,p)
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
        self.f.update("UPDATE org_public_accounts SET state='ready',checked=? WHERE provider='x'",self.f.now)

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


    def test_exhausted_review_cannot_be_approved(self):
        self.budgets()
        p=self.draft()
        self.prior_charge(self.f.now)
        self.action("coordinator","approve",post_id=p["id"],digest=p["digest"],expected="held")
        self.assertEqual(self.view()["posts"][0]["state"],"review")
        self.assertFalse(worker.tick(self.s,lambda:self.f.now))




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



    def test_operator_cannot_publish_on_read_only_connection(self):
        self.ready(writable=False)
        self.action("marketing","draft",expected="held")
        self.assertFalse(self.view()["posts"])
        self.assertFalse(self.calls())
