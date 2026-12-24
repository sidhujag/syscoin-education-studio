"""Real storyboard reviews, role checks, grants and cold SQLite handoffs. No social traffic."""
from hashlib import sha256
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import (cloud_public as worker, org_briefs, org_grants as grants,
                    org_public as ledger, org_social, org_store as store)
from tests import historical_workspace_fixture as scripted, test_storyboard as scenes
from tests.test_org_grants import payload


COPY="Check the evidence for each step before relying on the result."


class Handoff(TestCase):
    def setUp(self):
        f=self.f=scripted.History()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.board=scenes.Board()
        self.board.swarm=f.swarm
        self.board.project=None
        self.board.work=0
        self.enterContext(patch("time.time",side_effect=lambda:f.now))
        f.update("UPDATE org_control SET enabled=1") # Explicit prior historical account/receipt only.
        self.key=self.enterContext(patch("studio.cloud_resources._database",side_effect=AssertionError("No credentials")))
        self.post=self.enterContext(patch.object(org_social,"submit",side_effect=AssertionError("No sends")))
        self.connect()

    def tearDown(self):
        self.key.assert_not_called()
        self.post.assert_not_called()

    def connect(self,provider="x"):
        uid,forum=("42","") if provider=="x" else ("acct123","syscoin")
        self.provider=provider
        with self.board.db() as db:
            ledger.configure(db,self.f.now,provider,1,dict(account_id=uid,handle="StudioSample",
                purpose="education",subreddit=forum,member_id="marketing",custodian="Example custodian",
                approved=True,writable=True,fee=400000))
            db.execute("UPDATE org_public_accounts SET state='ready' WHERE provider=?",(provider,))
            for action in ("publish","correct"):
                target=provider+":"+uid
                grant=payload(actor="marketing",team=False,target=target,operation=action,
                              max_micros=400000,limit_micros=800000)
                grants.manage(db,self.f.now,grant,[dict(action=action,target=target)])

    def offer(self,actor="marketing",**ctx):
        schema=dict(required=[],properties={})
        with self.board.db() as db:
            ledger.offer(db,store.member(db,actor),ctx,schema,self.f.now)
        return ctx

    def submit(self,actor,ctx,d):
        with self.board.db() as db:
            return ledger.apply(db,store.member(db,actor),ctx,{"public_post":d},self.f.now)

    def view(self):
        with self.board.db() as db:
            return ledger.view(db,self.f.now)

    def edit(self,p,action="media_export",**extra):
        data=dict(post_id=p["id"],digest=p["digest"],approved=True,action=action)
        if action=="media_file":
            data["previous"]=p["media"]["file_sha256"] or ""
        data.update(extra)
        return worker.edit(SimpleNamespace(swarm=self.f.swarm),data)

    def approved(self,story=None,links=None):
        self.board.save(story,links)
        self.board.approve(self.board.args())

    def draft(self,prior=0,body=COPY):
        ctx=self.offer()
        offer=ctx["media_revisions"][0]
        track=next(t for t in offer["tracks"] if t["language"]=="es")
        return ctx,dict(action="media_correct" if prior else "media_draft",provider=self.provider,
            stage=offer["stage"],source=offer["source"],copy=body,digest=track["digest"],post_id=prior)

    def handoff(self,prior=0,body=COPY):
        self.assertIn("awaits independent review",self.submit("marketing",*self.draft(prior,body)))
        ctx=self.offer("coordinator")
        reviewed=ctx["post_reviews"][0]
        p=self.view()["posts"][0]
        self.assertEqual(p["digest"],reviewed["digest"])
        self.assertRaises(store.Conflict,self.edit,p)
        d=dict(action="approve",post_id=p["id"],digest=p["digest"])
        self.assertIn("handoff",self.submit("coordinator",ctx,d))
        return self.view()["posts"][0]

    def file(self,p):
        return dict(format="svg",sha256=p["media"]["svg_sha256"])

    def test_handoff_rechecks_every_release_in_the_storyboard(self):
        from studio import cloud_readings, research_feed
        self.enterContext(patch.object(cloud_readings,"enabled",return_value=True))
        first=scenes.RELEASE["url"]
        second=first.replace("v0.0.1","v0.0.2")
        story=scenes.lesson()
        for source,frame in enumerate(story["frames"][:2],1):
            frame.update(stage="released",source=source)
        self.approved(story,[scenes.RELEASE,dict(title="Second version",url=second)])
        def publish(links):
            entries=[dict(kind="release",at=self.f.now-60,title=link.split("/")[-1],url=link) for link in links]
            with self.board.db() as db:
                db.execute(research_feed.SCHEMA)
                cloud_readings._save(db,("syscoin/syscoin","releases"),self.f.now,entries,"",0)
        publish([first])
        self.assertFalse(self.offer().get("media_revisions"))
        publish([first,second])
        post=self.handoff()
        publish([first])
        self.assertRaises(store.Conflict,self.edit,post)

    def test_autonomous_worker_to_captioned_custodian_handoff(self):
        self.board.save(links=org_briefs.marketing(None,self.f.now)["sources"])
        self.board.attach()
        self.board.manager()
        ctx,d=self.draft()
        self.f.ask("marketing","Prepare this reviewed Spanish lesson for the custodian.")
        self.assertIn("awaits independent review",self.submit("marketing",ctx,d))
        p=self.view()["posts"][0]
        self.assertEqual(p["state"],"review")
        review=self.offer("coordinator")
        decision=dict(action="approve",post_id=p["id"],digest=p["digest"],provider="",stage="",copy="",source="")
        reviewed=review["post_reviews"][0]["media"]
        self.assertIn("handoff",self.submit("coordinator",review,decision))
        self.assertEqual(reviewed["review"],"manager")
        self.assertEqual([f["caption"] for f in reviewed["frames"]],scenes.lesson()["subtitles"]["es"])
        self.f.restart()
        self.assertFalse(worker.tick(SimpleNamespace(swarm=self.f.swarm),lambda:self.f.now))
        p=self.view()["posts"][0]
        self.assertEqual(p["state"],"handoff")
        self.assertIn("Syscoin automated project update",p["text"])
        packet=self.edit(p)
        self.assertEqual(set(packet),{"svg","vtt","pin","frames","duration_ms","language"})
        self.assertEqual(packet["language"],"es")
        self.assertNotIn("PRIVATE_",str(packet))
        self.assertNotIn("member_ids",str(packet))
        self.assertNotIn("proposal is a plan",str(packet))
        for key in ("svg","vtt"):
            self.assertIn("propuesta",packet[key])
            self.assertEqual(sha256(packet[key].encode()).hexdigest(),reviewed[key+"_sha256"])
        self.assertEqual(ledger.digest(packet["frames"]),reviewed["panels_sha256"])
        self.assertEqual(self.f.one("SELECT count(*) FROM org_grant_claims")[0],0)

    def test_offer_and_review_scope_never_fall_back_to_text(self):
        self.board.save()
        self.assertNotIn("media_revisions",self.offer())
        self.board.approve(self.board.args())
        ctx,d=self.draft()
        for special in ("group_request","huddle","simulation","voice_request","reading_project"):
            self.assertNotIn("media_revisions",self.offer(**{special:{}}))
        self.assertNotIn("media_revisions",self.offer("engineering"))
        for change in [dict(action="draft"),dict(digest="wrong"),dict(stage="guide"),
                       dict(source="https://syscoin.org/other"),dict(provider="reddit")]:
            self.assertIsInstance(self.submit("marketing",ctx,dict(d,**change)),store.Held)
        self.assertIsInstance(self.submit("marketing",{},d),store.Held)
        self.assertIsInstance(self.submit("engineering",ctx,d),store.Held)
        self.assertFalse(self.view()["posts"])
        self.board.action(self.board.args(),"hold")
        self.assertIsInstance(self.submit("marketing",ctx,d),store.Held)

    def test_review_lost_when_held_cleared_or_reapproved_with_identical_pin(self):
        self.approved()
        self.submit("marketing",*self.draft())
        p=self.view()["posts"][0]
        ctx=self.offer("coordinator")
        self.board.action(self.board.args(),"hold")
        self.assertFalse(self.offer("coordinator").get("post_reviews"))
        self.board.action(self.board.args(),"release")
        self.board.approve(self.board.args())
        self.assertEqual(self.board.args()["pin"],p["media"]["pin"])
        self.assertNotEqual(self.board.args()["review_id"],p["media"]["review_id"])
        self.assertIsInstance(self.submit("coordinator",ctx,
            dict(action="approve",post_id=p["id"],digest=p["digest"])),store.Held)
        self.assertRaises(store.Conflict,self.edit,p)
        self.assertFalse(worker.tick(SimpleNamespace(swarm=self.f.swarm),lambda:self.f.now))
        self.assertRaises(store.Conflict,self.edit,p)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_public_attempts")[0],0)

    def test_licensed_reddit_and_unverified_webm_receipt(self):
        self.connect("reddit")
        link="https://example.org/license"
        self.approved(dict(scenes.lesson(),rights="licensed",license_source=2),
                      [scenes.SOURCE,dict(title="License",url=link)])
        p=self.handoff()
        self.assertEqual((p["media"]["rights"],p["media"]["license"]),("licensed",link))
        digest=dict(format="webm",sha256="f"*64)
        self.assertRaises(store.Conflict,self.edit,p,"media_confirm",remote="t3_example",**digest)
        self.edit(p)
        self.edit(p,"media_file",**digest)
        self.assertRaises(ValueError,self.edit,p,"media_confirm",remote="wrong",**digest)
        self.assertRaises(store.Conflict,self.edit,p,"media_confirm",remote="t3_example",**self.file(p))
        for _ in range(2):
            self.f.restart()
            result=self.edit(p,"media_confirm",remote="t3_example",**digest)
            claim=result["posts"][0]
            self.assertEqual(claim["state"],"attested")
            self.assertEqual(claim["url"],"https://www.reddit.com/r/syscoin/comments/example/")
            self.assertIsNone(claim["sent"])
            self.assertEqual(claim["media"]["file_sha256"],digest["sha256"])
            self.assertTrue(all(a["outcomes"]["accepted"]==0 for a in result["accounts"]))
        self.assertRaises(store.Conflict,self.edit,p,"media_confirm",remote="t3_other",**digest)
        self.assertRaises(store.Conflict,self.edit,p)
        self.assertFalse(worker.tick(SimpleNamespace(swarm=self.f.swarm),lambda:self.f.now))
        self.assertEqual(self.f.one("SELECT count(*) FROM org_public_attempts")[0],0)

    def test_revision_change_during_encoding_or_before_confirmation(self):
        self.approved()
        p=self.handoff()
        self.edit(p)
        self.edit(p,"media_file",**self.file(p))
        self.board.save(attach=False)
        self.assertRaises(store.Conflict,self.edit,p,"media_file",format="webm",sha256="f"*64)
        self.assertRaises(store.Conflict,self.edit,p,"media_confirm",remote="112",**self.file(p))
        self.assertFalse(self.view()["posts"][0]["media"]["current"])

    def test_media_attestation_and_support_never_claim_the_same_native_post(self):
        self.approved()
        p=self.handoff()
        self.edit(p)
        self.edit(p,"media_file",**self.file(p))
        self.f.now+=1
        def collect(ident):
            with self.board.db() as db:
                item=dict(id=ident,at=self.f.now,text="@StudioSample Which testnet should I select?")
                return ledger.collect(db,ledger.account(db,"x"),[item],self.f.now)
        self.assertEqual(collect("811"),1)
        with self.assertRaisesRegex(ValueError,"receipt"):
            self.edit(p,"media_confirm",remote="811",**self.file(p))
        self.edit(p,"media_confirm",remote="812",**self.file(p))
        self.assertEqual(collect("812"),0)
        self.assertEqual(self.view()["posts"][0]["state"],"attested")
        self.assertEqual(len(self.view()["questions"]),1)

    def test_lost_receipts_withdrawal_and_independent_correction(self):
        self.approved()
        p=self.handoff()
        self.edit(p)
        for _ in range(2):
            self.edit(p,"media_file",**self.file(p))
        self.edit(p,"media_confirm",remote="112",**self.file(p))
        self.board.action(self.board.args(),"hold")
        self.assertFalse(self.view()["posts"][0]["media"]["current"])
        for _ in range(2):
            old=self.edit(p,"media_withdraw")["posts"][0]
            self.assertEqual((old["state"],old["remote"]),("attested","112"))
            self.assertTrue(old["media"]["withdrawn"])
        self.f.now+=5
        self.approved()
        body="The example is a proposal. Check the revised scope."
        ctx,d=self.draft(p["id"],body)
        self.assertIsInstance(self.submit("marketing",ctx,dict(d,action="correct",digest="")),store.Held)
        fixed=self.handoff(p["id"],body)
        self.assertIn("Correction to "+old["url"],fixed["text"])
        self.assertNotEqual(fixed["media"]["pin"],old["media"]["pin"])
        self.assertNotEqual(fixed["digest"],old["digest"])
        self.edit(fixed)
        self.f.update("UPDATE org_grants SET status='revoked' WHERE action='correct'")
        self.assertRaises(store.Conflict,self.edit,fixed)
        self.assertFalse(self.view()["posts"][0]["media"]["available"])

    def test_stop_and_changed_grants_do_not_revive_export(self):
        self.approved()
        p=self.handoff()
        self.edit(p)
        for statement,reverse in [
                ("UPDATE org_grants SET revision=2","UPDATE org_grants SET revision=1"),
                ("UPDATE org_members SET parent_id='engineering' WHERE id='marketing'",
                 "UPDATE org_members SET parent_id='coordinator' WHERE id='marketing'"),
                ("UPDATE org_public_accounts SET writable=0","UPDATE org_public_accounts SET writable=1")]:
            self.f.update(statement)
            self.assertRaises(store.Conflict,self.edit,p)
            self.f.update(reverse)
            self.edit(p)
        self.f.stop()
        self.assertRaises(store.Conflict,self.edit,p)
        self.f.update("UPDATE org_control SET enabled=1")
        self.f.restart()
        self.assertRaises(store.Conflict,self.edit,p)
        self.edit(p,"media_withdraw")

    def test_file_and_review_tampering_are_held(self):
        self.approved()
        p=self.handoff()
        for change in [dict(approved=False),dict(post_id=True),dict(digest="changed"),dict(extra=True)]:
            self.assertRaises(ValueError,self.edit,p,**change)
        self.assertRaises(ValueError,self.edit,p,"media_file",format="svg",sha256="a"*64)
        self.assertRaises(ValueError,self.edit,p,"media_file",format="webm",sha256="not-a-digest")
        self.f.update("UPDATE org_story_renders SET output_digest='changed' WHERE language='es'")
        self.assertRaises(store.Conflict,self.edit,p)
        self.f.update("DELETE FROM org_story_renders")
        self.edit(p)
        self.f.update("UPDATE org_public_posts SET state='queued'")
        self.assertFalse(worker.tick(SimpleNamespace(swarm=self.f.swarm),lambda:self.f.now))
        self.assertRaises(store.Conflict,self.edit,p)
        self.assertEqual(self.f.one("SELECT count(*) FROM org_public_attempts")[0],0)

    def test_daily_slots_include_custodian_files_and_expire_reviews(self):
        self.approved()
        p=self.handoff()
        self.edit(p)
        self.edit(p,"media_file",**self.file(p))
        self.edit(p,"media_withdraw")
        self.f.now+=50
        second=self.handoff(body="Try a different worked example to compare the outcome.")
        self.assertFalse(second["media"]["available"])
        self.assertRaises(store.Conflict,self.edit,second)
        self.f.now+=store.DAY-50
        self.edit(second)
        self.f.now+=50
        self.assertRaises(store.Conflict,self.edit,second)

    def test_two_tabs_do_not_change_the_selected_file_by_replaying_an_old_response(self):
        self.approved()
        p=self.handoff()
        self.assertRaises(store.Conflict,self.edit,p,"media_file",**self.file(p))
        self.edit(p)
        selected=self.edit(p,"media_file",**self.file(p))["posts"][0]
        self.edit(selected,"media_file",format="webm",sha256="a"*64)
        self.assertRaises(store.Conflict,self.edit,p,"media_file",**self.file(p))
        self.assertRaises(store.Conflict,self.edit,p,"media_confirm",remote="122",**self.file(p))
        self.assertEqual(self.view()["posts"][0]["media"]["file_sha256"],"a"*64)

    def test_missing_caption_evidence_or_revocation_prevents_manager_approval(self):
        self.approved()
        self.submit("marketing",*self.draft())
        ctx=self.offer("coordinator")
        row=ctx["post_reviews"][0]
        d=dict(action="approve",post_id=row["id"],digest=row["digest"])
        row["media"]["frames"].pop()
        self.assertIsInstance(self.submit("coordinator",ctx,d),store.Held)
        ctx=self.offer("coordinator")
        self.f.update("UPDATE org_grants SET status='revoked' WHERE action='publish'")
        self.assertFalse(self.offer("coordinator").get("post_reviews"))
        self.assertIsInstance(self.submit("coordinator",ctx,d),store.Held)
        self.assertEqual(self.view()["posts"][0]["state"],"review")

    def test_media_only_correction_can_keep_copy_but_never_repeat_identical_panels(self):
        self.approved()
        p=self.handoff()
        self.edit(p)
        self.edit(p,"media_file",**self.file(p))
        self.edit(p,"media_confirm",remote="112",**self.file(p))
        self.assertIsInstance(self.submit("marketing",*self.draft(p["id"])),store.Held)
        revised=scenes.lesson()
        revised["subtitles"]["es"][0]="Una propuesta describe un posible cambio."
        self.approved(revised)
        new=self.handoff(prior=p["id"])
        self.assertIn("Correction to https://x.com/StudioSample/status/112",new["text"])
        self.assertNotEqual(p["media"]["panels_sha256"],new["media"]["panels_sha256"])
