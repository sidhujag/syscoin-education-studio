"""Real storyboard reviews, role checks, grants and cold SQLite handoffs. No social traffic."""
from hashlib import sha256
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import (cloud_public as worker, org_briefs, org_grants as grants,
                    org_public as ledger, org_social, org_store as store)
from tests import historical_workspace_fixture as scripted, test_storyboard as scenes, test_org_public as historical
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

    def historical_media(self,prior=0,body=COPY,*,state="handoff"):
        # Restore the exact prior delegated media receipt. The current runtime
        # rechecks every render, but has no authoring/approval path.
        from studio import org_public_media as media
        with self.board.db() as db:
            binding,_,_=media._render(db,self.f.now,"marketing",self.board.project,self.board.work,"es")
            publication=ledger._publication(db,self.f.now,binding["stage"],binding["source"])
            ident=historical.historical_post(db,self.f.now,provider=self.provider,prior=prior,body=body,
                    stage=binding["stage"],source=binding["source"],publication=publication,state=state,binding=binding)
        return next(p for p in self.view()["posts"] if p["id"]==ident)

    def handoff(self,prior=0,body=COPY):
        return self.historical_media(prior,body)

    def authorized(self,row):
        with self.board.db() as db:
            post=db.execute("SELECT * FROM org_public_posts WHERE id=?",(row["id"],)).fetchone()
            return ledger.authorization(db,self.f.now,ledger.account(db,post["provider"]),post)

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
        from studio import org_public_media as media
        with self.board.db() as db,self.assertRaises(store.Conflict):
            media._render(db,self.f.now,"marketing",self.board.project,self.board.work,"es")
        publish([first,second])
        post=self.handoff()
        publish([first])
        self.assertRaises(store.Conflict,self.edit,post)

    def test_historical_reviewed_captioned_custodian_handoff(self):
        self.board.save(links=org_briefs.marketing(None,self.f.now)["sources"])
        self.board.attach()
        self.board.manager()
        p=self.handoff()
        reviewed=self.authorized(p)["media"]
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

    def test_media_render_needs_exact_author_and_review_no_new_central_authoring(self):
        from studio import org_public_media as media
        self.board.save()
        with self.board.db() as db,self.assertRaises(store.Conflict):
            media._render(db,self.f.now,"marketing",self.board.project,self.board.work,"es")
        self.board.approve(self.board.args())
        with self.board.db() as db:
            for actor,language in (("engineering","es"),("marketing","unavailable")):
                with self.assertRaises(store.Conflict):
                    media._render(db,self.f.now,actor,self.board.project,self.board.work,language)
        with self.assertRaises(ValueError):
            worker.edit(SimpleNamespace(swarm=self.f.swarm),dict(action="draft",provider=self.provider,copy=COPY))
        self.assertFalse(self.view()["posts"])

    def test_review_lost_when_held_cleared_or_reapproved_with_identical_pin(self):
        self.approved()
        p=self.historical_media(state="review")
        self.assertIsNotNone(self.authorized(p))
        self.board.action(self.board.args(),"hold")
        self.assertIsNone(self.authorized(p))
        self.board.action(self.board.args(),"release")
        self.board.approve(self.board.args())
        self.assertEqual(self.board.args()["pin"],p["media"]["pin"])
        self.assertNotEqual(self.board.args()["review_id"],p["media"]["review_id"])
        self.assertIsNone(self.authorized(p))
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
        # Previously observed support question, not a new ingestion path.
        from studio import org_cases
        with self.board.db() as db:
            question=org_cases.act(db,self.f.now,dict(action="case_create",approved=True,lead_id="community",
                url="https://x.com/i/web/status/811",title="Historical question",criteria="Independent confirmation",
                next_action="Review manually.",due_at=self.f.now+60,call_budget=0))
            db.execute("INSERT INTO org_public_questions(provider,account_id,source,at,case_id,topic) VALUES('x','42','x:811',?,?,'old-topic')",
                       (self.f.now,question["case_id"]))
        with self.assertRaisesRegex(ValueError,"receipt"):
            self.edit(p,"media_confirm",remote="811",**self.file(p))
        self.edit(p,"media_confirm",remote="812",**self.file(p))
        with self.board.db() as db:
            self.assertTrue(ledger.reserved(db,"x","812"))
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

    def test_missing_caption_evidence_or_revocation_prevents_historical_authorization(self):
        self.approved()
        row=self.historical_media(state="review")
        self.assertIsNotNone(self.authorized(row))
        self.f.update("UPDATE org_public_media SET binding=json_set(binding,'$.panels_sha256','changed') WHERE post=?",row["id"])
        self.assertIsNone(self.authorized(row))
        self.f.update("UPDATE org_grants SET status='revoked' WHERE action='publish'")
        self.assertIsNone(self.authorized(row))
        self.assertEqual(self.view()["posts"][0]["state"],"review")

    def test_historical_media_only_correction_preserves_copy_and_exact_changed_panels(self):
        self.approved()
        p=self.handoff()
        self.edit(p)
        self.edit(p,"media_file",**self.file(p))
        self.edit(p,"media_confirm",remote="112",**self.file(p))
        revised=scenes.lesson()
        revised["subtitles"]["es"][0]="Una propuesta describe un posible cambio."
        self.approved(revised)
        new=self.handoff(prior=p["id"])
        self.assertIn("Correction to https://x.com/StudioSample/status/112",new["text"])
        self.assertNotEqual(p["media"]["panels_sha256"],new["media"]["panels_sha256"])
