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


def historical_post(db,now,*,provider="x",prior=0,body=COPY,stage="guide",source=SOURCE,
                    publication=None,state="review",binding=None,citations=None):
    """Seed a previously saved publication receipt; no current authoring or approval."""
    from studio import org_public_media, org_reference_sources
    account=ledger.account(db,provider)
    author=account["member_id"]
    reviewer=store.member(db,author)["parent_id"]
    # Saved grant identity is an archival fact, even if now unavailable.
    permission=ledger._permission(db,now,account,"correct" if prior else "publish")
    grant,revision=(permission["id"],permission["revision"]) if permission else (21,1)
    label=ledger.STAGES[stage]
    header=("Correction to "+db.execute("SELECT url FROM org_public_posts WHERE id=?",(prior,)).fetchone()[0]+"\n" if prior else "")
    header+=label+" · Syscoin automated project update"
    title=("Correction · " if prior else "")+label+" · "+body[:95]
    text=header+"\n"+body+"\n"+source
    parts=[ledger.target(account),account["revision"],author,reviewer,stage,title,text,prior,grant,revision,now]
    digest=ledger.digest(parts+(publication or [])+([binding] if binding else []))
    key=db.execute("""INSERT INTO org_public_posts(provider,account_id,subreddit,revision,author,reviewer,
        stage,source,title,text,copy,prior,digest,state,created,reviewed,grant_id,grant_revision)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",(provider,account["account_id"],account["subreddit"].lower(),
        account["revision"],author,reviewer,stage,source,title,text,body,prior or None,digest,state,now,
        now if state!="review" else None,grant,revision)).lastrowid
    if binding is not None:
        db.execute(org_public_media._SCHEMA)
        db.execute("INSERT INTO org_public_media(post,binding) VALUES(?,?)",(key,store.compact(binding)))
    if citations is not None:
        org_reference_sources.bind_public(db,key,account["revision"],citations)
    return key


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

    def calls(self):
        return [c for c in self.http.request.call_args_list if c.args[0]=="POST"]

    def ready(self,p="x",**kw):
        # Account verification is a recorded historical fact, not a new check.
        self.f.now-=1
        self.connect(p,**kw)
        self.f.now+=1
        self.f.update("UPDATE org_public_accounts SET state='ready',checked=? WHERE provider=?",self.f.now,p)
        self.assertEqual(self.view()["accounts"][0]["state"],"ready")

    def draft(self,p="x",prior=0,body=COPY,*,stage="guide",source=SOURCE,publication=None,state="review",binding=None,citations=None):
        with store.database(self.f.path,write=True) as db:
            ident=historical_post(db,self.f.now,provider=p,prior=prior,body=body,stage=stage,source=source,
                                  publication=publication,state=state,binding=binding,citations=citations)
        return next(post for post in self.view()["posts"] if post["id"]==ident)

    def approve(self,row):
        # Restore an already reviewed record, not a new approval action.
        self.f.update("UPDATE org_public_posts SET state='queued',reviewed=? WHERE id=?",self.f.now,row["id"])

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

    def prior_charge(self,at):
        # Recreate a queue or review saved before drafts checked the remaining allowance.
        with store.database(self.f.path,write=True) as db:
            key=org_grants.claim(db,at,"marketing","publish","x:42","older",evidence="earlier",max_micros=400000)
            self.assertTrue(org_grants.finish(db,at,key,"succeeded",receipt="older"))


    def authorized(self,row):
        with store.database(self.f.path) as db:
            post=db.execute("SELECT * FROM org_public_posts WHERE id=?",(row["id"],)).fetchone()
            return ledger.authorization(db,self.f.now,ledger.account(db,post["provider"]),post)

    def test_exhausted_historical_review_cannot_authorize_a_write(self):
        self.budgets()
        p=self.draft()
        self.assertIsNotNone(self.authorized(p))
        self.prior_charge(self.f.now)
        self.assertIsNone(self.authorized(p))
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

    def test_release_historical_digest_needs_current_published_source_and_stable_publication(self):
        self.ready()
        self.enterContext(patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"1"}))
        url=self.release_sample(preview=True)
        def checked():
            with store.database(self.f.path) as db:
                return ledger._publication(db,self.f.now,"release",url)
        self.assertIsNone(checked())
        self.release_sample(tag="v5.0.2")
        self.assertIsNone(checked())
        self.release_sample(issue="stale")
        self.assertIsNone(checked())
        self.release_sample()
        self.f.now+=7200
        self.assertIsNone(checked())
        self.release_sample()
        self.assertEqual(checked(),[url,self.f.now-90])
        row=self.draft(stage="release",source=url,publication=checked())
        self.assertIsNotNone(self.authorized(row))
        self.release_sample(age=45)
        self.assertIsNone(self.authorized(row))
        result=worker.edit(self.s,dict(action="cancel",post_id=row["id"],digest=row["digest"],approved=True,remote=""))
        self.assertEqual(result["posts"][0]["state"],"declined")
        self.assertFalse(self.calls())

    def test_release_links_in_historical_guide_preserve_exact_version_and_publication(self):
        self.ready()
        url=self.release_sample()
        with patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"0"}):
            with store.database(self.f.path) as db:
                self.assertIsNone(ledger._publication(db,self.f.now,"guide",url))
        self.enterContext(patch.dict(os.environ,{"STUDIO_PUBLIC_READINGS":"1"}))
        for copy in ("Version 5.0.2 is out.","Lee las notas de la versión 5.0.2.",
                     "Core v5.0.2 ships with the new instructions.","v5.0.1 is deployed on mainnet."):
            with self.assertRaises(ValueError): ledger._check_version(url,copy)
        post=self.draft(stage="guide",source=url,body="See the v5.0.1 notes.",publication=[url,self.f.now-90])
        self.assertIsNotNone(self.authorized(post))
        self.release_sample(preview=True)
        self.assertIsNone(self.authorized(post))

    def test_historical_authorization_validates_disclosure_source_and_current_account(self):
        for fields in (dict(approved=False),dict(fee=0),dict(custodian=""),dict(member_id="inactive")):
            with self.assertRaises(ValueError):self.connect(**fields)
        self.ready()
        for copy in ("@PublicReader Click now.","This fix shipped.","Sponsored offer","https://syscoin.org/","We need u/Reader to try this"):
            with self.assertRaises(ValueError): ledger._copy("guide",copy)
        for stage,source in (("guide","https://other.example/path"),("release",SOURCE)):
            with self.assertRaises(ValueError): ledger.source_url(stage,source)
        row=self.draft()
        self.assertIsNotNone(self.authorized(row))
        self.connect(rev=2)
        self.assertIsNone(self.authorized(row))
        self.assertFalse(self.calls())

    def test_read_only_connection_cannot_authorize_historical_write(self):
        self.ready(writable=False)
        row=self.draft()
        self.assertIsNone(self.authorized(row))
        self.assertFalse(self.calls())
