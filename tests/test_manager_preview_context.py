import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from studio import editorial, manager, preview_review, triage
from studio.__main__ import Studio


class ManagerPreviewContextTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        environment = patch.dict("os.environ",{"STUDIO_MODEL_PROVIDER":"api","OPENAI_API_KEY":"test-placeholder"})
        environment.start()
        self.addCleanup(environment.stop)
        self.swarm = Studio(root,1).swarm
        self.path = self.swarm.db_path
        deck = root / "episodes" / "one-proof"
        deck.mkdir(parents=True)
        (deck / "index.html").write_text("<title>Proof preview</title>",encoding="utf-8")
        fake_root = patch.object(preview_review,"ROOT",root)
        fake_root.start()
        self.addCleanup(fake_root.stop)

    def ask(self,text,key):
        return manager.respond(self.swarm,text,"preview-context-"+key)

    def prepared(self,key="standalone:proof:original",title="Review the one-proof short"):
        return preview_review.queue_preview(self.swarm,preview_path="/episodes/one-proof/",profile=preview_review.PROFILE,
                                            request_id=key,title=title)

    def historical(self, prompt, reply, key, links=()):
        request_id = "preview-context-"+key
        token,_ = manager._reserve_turn(self.path,prompt,request_id)
        return manager._complete_turn(self.path,request_id,token,text=reply,links=links)

    def test_actual_external_followup_uses_the_verified_mirror_and_keeps_old_turn(self):
        older = self.historical("Tell me about the AuxPoW assignment.","Tanenbaum Lab is checking AuxPoW.","old-auxpow",
                                [{"kind":"desk","id":"tanenbaum-lab","label":"View desk"}])
        first = self.historical("Can you mimic that slideshow for Syscoin? " + manager.VERIFIED_REFERENCE,
                                "The local slideshow brief is available.","initial-ref")
        self.historical("Did you watch it?","I haven’t watched the Twitter presentation.","not-watched")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Reference reply invoked model")):
            reply = self.ask("yea go check it and tell me","go-check")
        text = reply["reply"]["text"]
        self.assertIn("Any questions?",text)
        self.assertIn("presenter drives",text)
        self.assertIn("X recording itself is still unverified",text)
        self.assertNotIn("Tanenbaum",text)
        self.assertNotIn("AuxPoW",text)
        links = {link["kind"]:link["id"] for link in reply["reply"]["links"]}
        self.assertEqual((links["reference"],links["mirror"]),(manager.VERIFIED_REFERENCE,manager.VERIFIED_MIRROR))
        self.assertEqual(reply["commissions"],[])
        self.assertEqual(manager.request_status(self.path,"message",older["request_id"])["result"],older)
        self.assertEqual(manager.request_status(self.path,"message",first["request_id"])["result"],first)

    def test_rechecking_same_reference_keeps_the_link_without_retelling_the_deck(self):
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Reference reply invoked model")):
            first = self.ask("Check " + manager.VERIFIED_REFERENCE,"reference-first")["reply"]
            again = self.ask("Can you watch it again?","reference-again")["reply"]
        self.assertIn("typing reveal",first["text"])
        self.assertEqual(again["text"],"No change since the last check.")
        self.assertEqual(again["links"],first["links"])

    def test_different_x_post_does_not_borrow_original_verified_observations(self):
        other = "https://x.com/other_reference/status/2125622238481371372"
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Unknown remote reference needs evidence")):
            response = self.ask("Could you watch " + other + " and tell me?","unknown-ref")
        text = response["reply"]["text"]
        self.assertIn("playback is unverified",text)
        self.assertIn("key frames",text)
        self.assertNotIn("Any questions?",text)
        self.assertEqual(response["commissions"],[])

    def test_natural_redo_records_exact_pending_preview_and_is_replay_safe(self):
        original = self.prepared()
        self.historical("Use this presentation as a creative reference: " + manager.VERIFIED_REFERENCE,
                        "Your local preview is ready for review.","ready",[
                            {"kind":"preview","id":original["request_id"],"label":"Open review"},
                            {"kind":"reference","id":manager.VERIFIED_REFERENCE,"label":"X reference"},
                        ])
        prompt = "the video isn't compelling, redo it like the Twitter presentation"
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Local feedback invoked model")):
            response = self.ask(prompt,"redo-it")
            self.assertEqual(response,self.ask(prompt,"redo-it"))
            status = self.ask("Is it ready?","revision-status")
        self.assertEqual(response["commission"]["status"],"queued")
        self.assertIn("revision is queued",response["reply"]["text"])
        self.assertIn("The revision is queued",status["reply"]["text"])
        self.assertNotIn("is available",status["reply"]["text"])
        history = manager.state(self.path,include_provider=False)["preview_revisions"]
        self.assertEqual(len(history),1)
        self.assertEqual((history[0]["preview_request_id"],history[0]["feedback"],history[0]["commission_id"]),
                         (original["request_id"],prompt,response["commission"]["id"]))
        self.assertEqual(preview_review.history(self.path)[0]["inbox_status"],"open")
        with self.swarm._connection() as db:
            row = db.execute("SELECT reference FROM manager_preview_jobs WHERE commission_id=?",(response["commission"]["id"],)).fetchone()
        self.assertEqual(row[0],manager.VERIFIED_REFERENCE)

    def test_multiple_previews_need_an_explicit_target_before_writing(self):
        first = self.prepared("standalone:cut-a","Review opening cut A")
        self.prepared("standalone:cut-b","Review opening cut B")
        response = self.ask("Please redo the video with fewer transitions.","unclear")
        self.assertIn("Which preview",response["reply"]["text"])
        self.assertEqual(preview_review.revisions(self.path),[])
        direction = "Make the title appear only after the first observable check."
        received = self.ask(f"Revise preview [{first['request_id']}]: {direction}","exact")
        self.assertEqual(received["commission"]["status"],"queued")
        self.assertEqual(preview_review.revisions(self.path)[0]["feedback"],direction)
        self.assertEqual(preview_review.revisions(self.path)[0]["preview_request_id"],first["request_id"])

    def test_progress_and_eta_follow_the_revised_cut_from_queue_through_render(self):
        original = self.prepared(title="Review The Second Receipt")
        order = self.ask(f"Revise preview [{original['request_id']}]: Give the audience a decision.","commissioned")
        self.historical("where we at","In the past 24 hours, the live swarm started a campaign.","old-standup")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Progress invoked a model")):
            queued = self.ask("where we at","queued")["reply"]
            self.assertIn("The Second Receipt",queued["text"])
            self.assertIn("queued",queued["text"])
            self.assertEqual(queued["commission_id"],order["commission"]["id"])
            self.assertTrue(manager.process_one(self.swarm))
            parent = self.ask("where are we at?","launched")["reply"]["links"][0]["id"]
            self.swarm.create_run("A different active research campaign",1,"openai")
            with self.swarm._connection(write=True) as db:
                db.execute("UPDATE runs SET status='done',result='{}' WHERE id=?",(parent,))
            child = self.swarm.create_run("Revise the owner’s cut",1,"openai",editorial_revision={
                "parent_id":parent,"version":"source-version","brief":"Clarify the visual decision."})
            with self.swarm._connection(write=True) as db:
                db.execute("UPDATE runs SET status='running' WHERE id=?",(child,))
                db.execute("UPDATE tasks SET status='running',role='revision' WHERE run_id=?",(child,))
            current = self.ask("where we at","current")["reply"]
            wait = self.ask("how much longer","remaining")["reply"]
            self.assertIn("revising the script",current["text"])
            self.assertIn("approval and a video render",wait["text"])
            self.assertIn("no reliable time estimate",wait["text"])
            self.assertNotEqual(current["text"],wait["text"])
            self.assertEqual([current["links"][0]["id"],wait["links"][0]["id"]],[child,child])
            self.assertNotIn("past 24 hours",wait["text"])
            packet = {"title":"The Second Receipt, revised","social":{"x":"Look at the commitment."}}
            with self.swarm._connection(write=True) as db:
                db.execute("UPDATE runs SET status='done',result=? WHERE id=?",(json.dumps(packet),child))
                db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                              VALUES(?,?,'openai','delivery',?,1000,1000,'complete','release')""",
                           (child,editorial.version_of(packet),json.dumps(packet)))
                db.execute("INSERT INTO media_jobs(run_id,status,updated_at) VALUES(?,'rendering',1100)",(child,))
            final_stage = self.ask("eta?","rendering")["reply"]
            self.assertIn("video is rendering",final_stage["text"])
            self.assertNotIn("needs editorial approval",final_stage["text"])
            with self.swarm._connection(write=True) as db:
                db.execute("UPDATE media_jobs SET status='ready' WHERE run_id=?",(child,))
            self.assertIn("review card still needs to open",self.ask("how much longer?","waiting-for-card")["reply"]["text"])
            renders = self.path.parent / "renders"
            renders.mkdir()
            (renders / (child+".mp4")).write_bytes(b"local test fixture")
            self.assertTrue(preview_review.process_pending(self.swarm))
            ready = self.ask("how much longer","card-open")["reply"]
            self.assertIn("The Second Receipt, revised",ready["text"])
            self.assertIn("ready to open",ready["text"])
            self.assertEqual({link["kind"] for link in ready["links"]},{"run","preview"})
            triage.flag(self.path,"Private owner review","A private review for this fixture.",child)
            held = self.ask("how much longer","held")["reply"]
            self.assertIn("private hold",held["text"])
            self.assertEqual(held["links"],[])

    def test_done_and_updates_are_local_and_only_repeat_when_work_changes(self):
        ident = self.swarm.create_run("Teach the verification path",1,"openai")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Status invoked a model")):
            queued = self.ask("done?","brief-queued")["reply"]
            again = self.ask("Any updates?","brief-unchanged")["reply"]
            with self.swarm._connection(write=True) as db:
                db.execute("UPDATE runs SET status='running' WHERE id=?",(ident,))
                db.execute("UPDATE tasks SET status='running',role='synthesis' WHERE run_id=?",(ident,))
            started = self.ask("where we at","brief-started")["reply"]
            unchanged = self.ask("is it done yet?","brief-repeat-started")["reply"]
        self.assertIn("queued",queued["text"])
        self.assertIn("writing the episode",started["text"])
        self.assertEqual(again["text"],"No change since the last check.")
        self.assertEqual(unchanged["text"],again["text"])
        for message in (queued,again,started,unchanged):
            self.assertNotIn(ident,message["text"])
            self.assertNotIn("task",message["text"])
            self.assertEqual(message["links"][0]["id"],ident)

    def test_latest_opens_newest_preview_even_after_an_unrelated_failed_campaign(self):
        old = self.prepared(title="Review old explainer")
        ident = self.swarm.create_run("Old revision that failed",1,"openai")
        self.historical("What happened to the old revision?","The campaign stopped.","old-failure",
                        [{"kind":"run","id":ident,"label":"View campaign"}])
        new = self.prepared("standalone:proof:new-stack",title="Review Syscoin’s two-layer stack")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Status invoked a model")):
            latest = self.ask("where is the latest the 4 slides? wtf is that","latest-link")["reply"]
            repeat = self.ask("where’s the latest presentation?","repeat-latest-link")["reply"]
            done = self.ask("done?","latest-done")["reply"]
        self.assertIn("Syscoin’s two-layer stack",latest["text"])
        self.assertNotIn(old["request_id"],json.dumps(latest))
        self.assertEqual(latest["links"][0]["id"],new["request_id"])
        for message in (repeat,done):
            self.assertEqual(message["text"],"No change since the last check.")
            self.assertEqual(message["links"],latest["links"])

    def test_two_unrelated_campaigns_prompt_for_a_name_and_explicit_standup_still_works(self):
        self.swarm.create_run("Research one Syscoin question",1,"openai")
        self.swarm.create_run("Research another Syscoin question",1,"openai")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Status invoked a model")):
            ambiguous = self.ask("how much longer?","ambiguous-jobs")["reply"]
            standup = self.ask("daily standup","explicit-report")["reply"]
        self.assertIn("Which campaign or preview",ambiguous["text"])
        self.assertEqual(ambiguous["links"],[])
        self.assertIn("past 24 hours",standup["text"])

    def test_unanswered_prompt_does_not_inject_a_standup(self):
        with patch.object(self.swarm,"model_available",return_value=False):
            reply = self.ask("Could we talk this through?","unavailable")["reply"]
        self.assertIn("I couldn’t answer that just now",reply["text"])
        self.assertNotIn("past 24 hours",reply["text"])

    def test_status_does_not_jump_over_an_unrelated_recent_turn(self):
        self.historical("What is Core Watch working on?","Background desk status.","old-desk",
                        [{"kind":"desk","id":"core-watch","label":"Open desk"}])
        self.historical("What tools do you have?","I can read local studio records.","unlinked-turn")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Ambiguous followup invoked model")):
            reply = self.ask("Why did that stall?","unbound-status")
        self.assertIn("Which campaign or preview",reply["reply"]["text"])
        self.assertEqual(reply["reply"]["links"],[])
        self.assertEqual(reply["commissions"],[])

    def test_run_status_hides_working_detail_until_requested(self):
        ident = self.swarm.create_run("Show the evidence behind a commitment",1,"openai")
        brief = self.ask(f"What’s the status of {ident}?","brief-status")
        full = self.ask(f"Show the model tiers and task breakdown for {ident}","full-status")
        self.assertIn("is queued",brief["reply"]["text"])
        self.assertNotIn("Models:",brief["reply"]["text"])
        self.assertIn("Models:",full["reply"]["text"])
        self.assertIn("Task states:",full["reply"]["text"])
        self.assertEqual(brief["reply"]["links"][0]["id"],ident)

    def test_ready_replacement_is_selected_even_when_original_inbox_stays_open(self):
        original = self.prepared()
        self.ask("What preview needs my review?","original-status")
        replacement = preview_review.queue_preview(self.swarm,preview_path="/episodes/one-proof/",profile=preview_review.PROFILE,
            request_id="standalone:proof:revised",title="Review the stronger opening cut",replaces=original["request_id"])
        followed = self.ask("Is it ready?","superseded-status")
        self.assertIn("stronger opening cut",followed["reply"]["text"])
        self.assertEqual(followed["reply"]["links"][0]["id"],replacement["request_id"])
        self.ask("Redo it with a simpler opening.","superseded-revise")
        changes = [item for item in preview_review.revisions(self.path) if item["feedback"]]
        self.assertEqual([item["preview_request_id"] for item in changes],[replacement["request_id"]])
        self.assertEqual({item["inbox_status"] for item in preview_review.history(self.path)},{"open"})

    def test_held_run_preview_disappears_from_manager_and_prior_reply(self):
        manager.dispatch(self.swarm,desk_id="core-watch",topic="Explain a chain commitment",count=1,mode="openai",
                         request_id="proof-commission-hold")
        manager.process_one(self.swarm)
        run_id = manager.state(self.path,include_provider=False)["commissions"][0]["run_id"]
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status='done',result='{}' WHERE id=?",(run_id,))
        preview_review.queue_preview(self.swarm,preview_path=f"/runs/{run_id}/episode/",profile=preview_review.PROFILE,
                                      request_id="campaign:withheld-preview",run_id=run_id,title="Review the private fixture")
        looked = self.ask("What preview is ready?","preview-before-hold")
        triage.flag(self.path,"Owner review","The owner should examine this example privately.",run_id)
        self.assertEqual(manager.state(self.path,include_provider=False)["preview_reviews"],[])
        old = manager.request_status(self.path,"message",looked["request_id"])["result"]
        self.assertEqual(old["reply"]["links"],[])
        self.assertIn("private hold",old["reply"]["text"])
