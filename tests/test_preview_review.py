from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from studio import attention, editorial, manager, preview_review, triage
from studio.__main__ import Studio
from studio.manager_dispatch import dispatch_owner_commission
from studio.swarm import SCROLL_STORY, StepError


class PreviewReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        local = Path(temporary.name)
        self.swarm = Studio(local, 1).swarm
        self.path = self.swarm.db_path
        self.deck = local / "episodes" / "one-proof"
        self.deck.mkdir(parents=True)
        self.deck.joinpath("index.html").write_text("<title>Offline fixture</title>")
        self.deck.joinpath("review.mp4").write_bytes(b"offline-video-fixture")
        root = patch.object(preview_review, "ROOT", local)
        root.start()
        self.addCleanup(root.stop)

    def queue(self, **updates):
        fields = {"preview_path": "/episodes/one-proof/", "profile": "@realSidhuJag", "request_id": "studio:proof-review",
                  "title": "Review the proof explainer", "caption": "Try tracing the same commitment in two verifier views.",
                  "video_path": "/episodes/one-proof/review.mp4"}
        return preview_review.queue_preview(self.swarm, **{**fields, **updates})

    def test_staged_review_is_once_in_inbox_with_unchanged_owner_feedback(self):
        with ThreadPoolExecutor(max_workers=4) as workers:
            records = list(workers.map(lambda _: self.queue(), range(4)))
        record = records[0]
        self.assertTrue(all(item == record for item in records))
        ident = record["attention_id"]
        self.assertTrue(record["unread"])
        self.assertEqual("open", record["inbox_status"])
        self.assertEqual(record, attention.get_item(self.path, ident)["preview_review"])
        self.assertEqual(record, attention.peek(self.path, ident)["preview_review"])
        with patch.object(self.swarm, "persona_decision", side_effect=AssertionError("Reviewed items must stay open")):
            attention.process_one(self.swarm)
        self.assertEqual("open", attention.peek(self.path, ident)["status"])
        attention.act(self.path, ident, "resolve", note="Check this claim against the chosen primary source.")
        updated = self.queue()
        self.assertEqual(ident, updated["attention_id"])
        self.assertEqual("resolved", updated["inbox_status"])
        self.assertFalse(updated["unread"])
        self.assertEqual([updated], preview_review.history(self.path))
        self.assertIn("chosen primary source", attention.get_item(self.path, ident)["actions"][0]["note"])

    def test_actual_slideshow_request_is_queued_for_review_and_replays_once(self):
        prompt = ("can you mimick the last slideshow thing one for syscoin and use my account to post it? "
                  "in Jag profile. let me review it first (https://x.com/fluxxrider/status/2125622238481371372)\n"
                  "is this a good one to do?")
        result = manager.respond(self.swarm, prompt, "test-reviewed-slideshow")
        self.assertIn("for review", result["reply"]["text"])
        self.assertEqual("queued", result["commission"]["status"])
        self.assertEqual(result["commission"]["id"], manager.respond(self.swarm, prompt, "test-reviewed-slideshow")["commission"]["id"])
        with self.swarm._connection() as db:
            rows = db.execute("SELECT * FROM manager_preview_jobs").fetchall()
        self.assertEqual(1, len(rows))
        self.assertTrue(rows[0]["reference"].startswith("https://x.com/fluxxrider/"))
        self.assertIsNone(rows[0]["attention_id"])

    def test_interrupted_intake_replays_without_overwriting_or_inventing_review(self):
        with patch.object(attention, "enqueue", side_effect=RuntimeError("interrupted before creating inbox item")):
            with self.assertRaises(RuntimeError):
                self.queue()
        pending = preview_review.history(self.path)[0]
        self.assertEqual("pending", pending["inbox_status"])
        self.assertIsNone(pending["attention_id"])
        self.assertEqual([], attention.peek(self.path))
        received = self.queue()
        with self.assertRaisesRegex(ValueError, "different preview"):
            self.queue(caption="An edited caption must have a new request.")
        self.assertEqual(received, preview_review.history(self.path)[0])
        self.assertEqual(1, len(attention.peek(self.path)))

    def test_revision_reuses_request_id_and_reaches_campaign_context(self):
        base = self.queue()
        feedback = "Make the reveal advance on a keypress. Keep the two evidence checks distinct."
        options = dict(preview_request_id=base["request_id"], feedback=feedback, request_id="owner-revision-fixture")
        receipt = preview_review.queue_revision(self.swarm, **options)
        self.assertEqual("queued", receipt["status"])
        self.assertEqual(receipt["commission_id"], preview_review.queue_revision(self.swarm, **options)["commission_id"])
        with self.assertRaisesRegex(ValueError, "different"):
            preview_review.queue_revision(self.swarm, **(options | {"feedback":"a different note"}))
        with patch.object(self.swarm,"model_available",return_value=True), patch.object(self.swarm,"model_configured",return_value=True):
            self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection() as db:
            task = db.execute("""SELECT t.* FROM tasks t JOIN runs r ON r.id=t.run_id
                                 WHERE r.owner_commission=? AND t.role='coordinator'""", (receipt["commission_id"],)).fetchone()
        self.assertEqual(feedback, self.swarm._context(task)["owner_revision_feedback"])
        self.assertEqual("in_progress", preview_review.revisions(self.path)[0]["status"])
        self.assertEqual("open", attention.peek(self.path, base["attention_id"])["status"])

    def test_prepared_replacement_keeps_review_lineage(self):
        base = self.queue()
        stage = self.path.parent / "episodes" / "proof-in-motion"
        stage.mkdir()
        stage.joinpath("index.html").write_text("<title>Second receipt fixture</title>")
        replacement = self.queue(preview_path=preview_review.PRESENTATION, video_path=None,
                                 request_id="fixture-screening", replaces=base["request_id"])
        status = preview_review.revisions(self.path)[0]
        self.assertEqual(base["request_id"], status["preview_request_id"])
        self.assertEqual(replacement["request_id"], status["replacement"])
        self.assertEqual("ready", status["status"])
        self.assertEqual(2, len(attention.peek(self.path)))

    def test_prepared_stack_keeps_the_overview_scope_on_revision(self):
        stage = self.path.parent / "episodes" / "syscoin-stack"
        stage.mkdir()
        stage.joinpath("index.html").write_text("<title>Stack overview fixture</title>")
        review = self.queue(preview_path=preview_review.STACK, video_path=None,
                            title="Review What happens after Send?", request_id="fixture-stack")
        feedback = "Give the settlement reveal more time."
        receipt = preview_review.queue_revision(self.swarm, preview_request_id=review["request_id"],
                                                feedback=feedback, request_id="fixture-stack-revision")
        with patch.object(self.swarm,"model_available",return_value=True), patch.object(self.swarm,"model_configured",return_value=True):
            self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection() as db:
            row = db.execute("""SELECT t.*, r.topic, r.research_count FROM tasks t JOIN runs r ON r.id=t.run_id
                                WHERE r.owner_commission=? AND t.role='coordinator'""", (receipt["commission_id"],)).fetchone()
        self.assertIn("wallet to settlement", row["topic"])
        self.assertEqual(8, row["research_count"])
        context = self.swarm._context(row)
        self.assertEqual(feedback, context["owner_revision_feedback"])
        self.assertTrue(context["presentation_overview"])

    def test_revision_of_a_standalone_story_retains_the_interactive_format(self):
        stage = self.path.parent / "episodes" / "syscoin-story"
        stage.mkdir()
        stage.joinpath("index.html").write_text("<title>Scroll story fixture</title>")
        stage.joinpath("screening.mp4").write_bytes(b"standalone-screening-fixture")
        review = self.queue(preview_path=preview_review.STORY, video_path=None,
                            title="Review Why build on Syscoin?", request_id="fixture-story",
                            presentation_format=SCROLL_STORY)
        self.assertEqual(review["presentation_format"],SCROLL_STORY)
        video_review = self.queue(preview_path=preview_review.STORY, video_path=preview_review.STORY+"screening.mp4",
                                  title="Review Why build on Syscoin?", request_id="fixture-story-video",
                                  presentation_format=SCROLL_STORY)
        self.assertEqual(video_review["video_path"],preview_review.STORY+"screening.mp4")
        self.assertNotIn("proposed X profile",attention.peek(self.path,review["attention_id"])["body"])
        with self.assertRaisesRegex(ValueError,"trusted scroll story"):
            self.queue(presentation_format=SCROLL_STORY)
        revision = preview_review.queue_revision(self.swarm,preview_request_id=review["request_id"],
            feedback="Give the settlement reveal more time.",request_id="fixture-story-revision")
        with patch.object(self.swarm,"model_available",return_value=True), patch.object(self.swarm,"model_configured",return_value=True):
            self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection() as db:
            row = db.execute("""SELECT t.* FROM tasks t JOIN runs r ON r.id=t.run_id
                                WHERE r.owner_commission=? AND t.role='coordinator'""",(revision["commission_id"],)).fetchone()
        context = self.swarm._context(dict(row))
        self.assertTrue(context["presentation_overview"])
        self.assertEqual(context["presentation_format"],SCROLL_STORY)

    def test_released_website_story_opens_owner_review_without_video(self):
        prompt = ("Could you create a scroll-driven Syscoin website presentation about publishing batch data on Core? "
                  "Let me review it first.")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Manager invoked inference")):
            response = manager.respond(self.swarm,prompt,"request-web-story")
            self.assertEqual(response,manager.respond(self.swarm,prompt,"request-web-story"))
        self.assertEqual(len(response["commissions"]),1)
        self.assertIn("website story for local review",response["reply"]["text"])
        self.assertNotIn("@realSidhuJag",response["reply"]["text"])
        commission = response["commission"]["id"]
        with patch.object(self.swarm,"model_available",return_value=True), patch.object(self.swarm,"model_configured",return_value=True):
            self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection(write=True) as db:
            run = db.execute("SELECT id,presentation_format FROM runs WHERE owner_commission=?",(commission,)).fetchone()
            self.assertEqual(run["presentation_format"],SCROLL_STORY)
            packet = {"presentation_format":SCROLL_STORY,"title":"Why batch data gets published"}
            encoded = json.dumps(packet)
            db.execute("UPDATE runs SET status='done',result=? WHERE id=?",(encoded,run["id"]))
        self.assertFalse(preview_review.process_pending(self.swarm))
        with self.swarm._connection(write=True) as db:
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES(?,?,'openai','delivery',?,1000,1000,'complete','release')""",
                       (run["id"],editorial.version_of(packet),encoded))
            self.assertIsNone(db.execute("SELECT 1 FROM media_jobs WHERE run_id=?",(run["id"],)).fetchone())
        self.assertTrue(preview_review.process_pending(self.swarm))
        self.assertFalse(preview_review.process_pending(self.swarm))
        review, = manager.state(self.path,include_provider=False)["preview_reviews"]
        self.assertEqual(review["presentation_format"],SCROLL_STORY)
        self.assertEqual(review["preview_path"],f"/runs/{run['id']}/episode/")
        self.assertIsNone(review["video_path"])
        self.assertIsNone(review["caption"])
        owner_item = attention.peek(self.path,review["attention_id"])
        self.assertEqual(owner_item["status"],"open")
        self.assertNotIn("proposed X profile",owner_item["body"])

    def test_only_real_prepared_local_media_for_the_intended_profile_can_be_reviewed(self):
        options = (
            {"preview_path":"https://example.test/deck"}, {"video_path":"/episodes/one-proof/../video.mp4"},
            {"video_path":"/episodes/one-proof/not-produced.mp4"}, {"profile":"@someone_else"},
            {"caption":"ghp_" + "FixtureFakeTokenAbcdefghijklmnopqrstuvwxyz"},
        )
        for option in options:
            with self.subTest(option=option), self.assertRaises(ValueError):
                self.queue(**option)
        self.assertEqual([], preview_review.history(self.path))
        self.assertEqual([], attention.peek(self.path))

    def _release_story(self, run_id, draft):
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE tasks SET status='done' WHERE run_id=?",(run_id,))
            db.execute("UPDATE runs SET status='done',result=? WHERE id=?",(json.dumps(draft),run_id))
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES(?,?,'openai','delivery',?,1000,1000,'complete','release')""",
                       (run_id,editorial.version_of(draft),json.dumps(draft)))

    def _editable_story(self):
        self.enterContext(patch.object(self.swarm,"model_available",return_value=True))
        self.enterContext(patch.object(self.swarm,"model_configured",return_value=True))
        self.enterContext(patch.object(self.swarm,"_request",side_effect=AssertionError("Unexpected inference")))
        order = manager.respond(self.swarm,"Create a scroll-driven Syscoin presentation on Core for my review.",
                                "original-story")["commission"]
        self.assertTrue(manager.process_one(self.swarm))
        run_id = manager.request_status(self.path,"commission",order["request_id"])["result"]["run_id"]
        packet = {"presentation_format":SCROLL_STORY,"title":"Comparing copies",
                  "slides":[{"headline":"A second copy","explanation":"A longer explanation. "*40+"Keep the final words.",
                             "source_ids":["data-availability"],
                             "interaction":{"kind":"sequence","prompt":"Trace the copy.",
                                            "states":[{"label":"Second","detail":"Read the second copy."}]},
                             "visual":{"hero":"Both copies","kind":"compare"}},
                            {"headline":"The commitment","explanation":"Compare the hashes.","source_ids":["auxpow-core"]}],
                  "sources":[{"excerpt":"Excluded raw source text"}],"internal_detail":"Excluded internal metadata"}
        self._release_story(run_id,packet)
        self.assertTrue(preview_review.process_pending(self.swarm))
        return run_id,packet,"commission:"+order["id"]

    def test_revision_pins_complete_editable_text_and_checks_each_access(self):
        original,packet,review = self._editable_story()
        def revise():
            return preview_review.queue_revision(self.swarm,preview_request_id=review,request_id="reverse-scenes",
                                                 feedback="Reverse the two slides and keep all the wording.")
        with ThreadPoolExecutor(max_workers=3) as pool:
            receipts = list(pool.map(lambda _:revise(),range(3)))
        self.assertEqual(len({item["commission_id"] for item in receipts}),1)
        self.assertTrue(manager.process_one(self.swarm))
        self.assertFalse(manager.process_one(self.swarm))
        with self.swarm._connection() as db:
            row = db.execute("""SELECT t.* FROM tasks t JOIN runs r ON t.run_id=r.id
                              WHERE r.owner_commission=? AND t.role='coordinator'""",(receipts[0]["commission_id"],)).fetchone()
            worker = preview_review.revision_context(db,receipts[0]["commission_id"],None,path=self.path,role="researcher")
            self.assertNotIn("original_presentation",worker)
        context = self.swarm._context(dict(row))
        self.assertIn("Reverse the two",context["owner_revision_feedback"])
        self.assertEqual(context["original_presentation"]["slides"],packet["slides"])
        self.assertNotIn("Excluded",json.dumps(context))
        self._release_story(original,{**packet,"title":"Newly approved replacement"})
        with self.assertRaises(StepError):
            self.swarm._context(dict(row))

    def test_original_holds_follow_already_revised_and_pending_edits(self):
        original,packet,review = self._editable_story()
        receipt = preview_review.queue_revision(self.swarm,preview_request_id=review,request_id="revision-one",
                                                feedback="Move the section with the copy.")
        self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection() as db:
            child = db.execute("SELECT id FROM runs WHERE owner_commission=?",(receipt["commission_id"],)).fetchone()[0]
        self._release_story(child,packet)
        self.assertTrue(editorial.can_release(self.path,child))
        self.assertTrue(preview_review.process_pending(self.swarm))
        grandchild = preview_review.queue_revision(self.swarm,preview_request_id="commission:"+receipt["commission_id"],
                                                   request_id="revision-two",feedback="Change the title again.")
        attention.enqueue(self.path,event_key="hold-original",title="Review source",body="Check the scope again.",
                          mode="openai",run_id=original,require_owner=True)
        self.assertFalse(editorial.can_release(self.path,child))
        triage.flag(self.path,"Review privately","Do not reuse this preview.",original)
        self.assertTrue(editorial._held(self.path,child))
        self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection() as db:
            self.assertIsNone(db.execute("SELECT id FROM runs WHERE owner_commission=?",(grandchild["commission_id"],)).fetchone())
        view = manager.state(self.path,include_provider=False)
        self.assertNotIn("Comparing copies",json.dumps(view))
        self.assertTrue(all(item["status"]=="withheld" for item in view["commissions"]))

    def test_oversize_edit_is_rejected_before_creating_a_partial_revision(self):
        _,_,review = self._editable_story()
        with patch.object(preview_review,"MAX_REVISION_BYTES",500),self.assertRaisesRegex(ValueError,"too long"):
            preview_review.queue_revision(self.swarm,preview_request_id=review,request_id="long-revision",
                                          feedback="Keep all of the wording.")
        self.assertFalse(manager.process_one(self.swarm))

    def test_review_keeps_a_local_owner_commission_video_available(self):
        with patch.object(self.swarm,"model_available",return_value=True), patch.object(self.swarm,"model_configured",return_value=True):
            run_id = dispatch_owner_commission(self.swarm, "core-watch", "Explain the source-backed proof boundary.", 3,
                                               "openai", "manager:proof-preview")
        version = editorial.version_of({})
        now = time.time()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status='done',result='{}' WHERE id=?", (run_id,))
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES(?,?,'openai','delivery','{}',?,?,'complete','release')""", (run_id,version,now,now))
        folder = self.path.parent / "renders"
        folder.mkdir()
        folder.joinpath(run_id+".mp4").write_bytes(b"offline-video-fixture")
        self.assertTrue(editorial.can_release(self.path, run_id))
        receipt = self.queue(preview_path=f"/runs/{run_id}/episode/", video_path=f"/runs/{run_id}/video.mp4", run_id=run_id)
        self.assertEqual(run_id, receipt["run_id"])
        self.assertTrue(editorial.can_release(self.path, run_id))
        with triage._connection(self.path) as db:
            self.assertIsNone(db.execute("SELECT run_id FROM owner_attention WHERE id=?", (receipt["attention_id"],)).fetchone()[0])

    def test_render_receipt_automatically_opens_one_owner_review(self):
        result = manager.respond(self.swarm, "Create a Syscoin slideshow and let me review it first.",
                                 "review-render-receipt")
        commission = result["commission"]["id"]
        self.assertFalse(preview_review.process_pending(self.swarm))
        with patch.object(self.swarm,"model_available",return_value=True), patch.object(self.swarm,"model_configured",return_value=True):
            self.assertTrue(manager.process_one(self.swarm))
        with self.swarm._connection(write=True) as db:
            run_id = db.execute("SELECT run_id FROM manager_commissions WHERE id=?", (commission,)).fetchone()[0]
            packet = {"title":"A finished Syscoin presentation", "social":{"x":"Check the original evidence."}}
            encoded = json.dumps(packet)
            db.execute("UPDATE runs SET status='done',result=? WHERE id=?", (encoded, run_id))
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,created_at,status,decision)
                          VALUES(?,?,'openai','delivery',?,1000,1000,'complete','release')""",
                       (run_id, editorial.version_of(packet), encoded))
            db.execute("INSERT INTO media_jobs(run_id,status,updated_at) VALUES(?,'ready',1000)", (run_id,))
        self.assertFalse(preview_review.process_pending(self.swarm))
        folder = self.path.parent / "renders"
        folder.mkdir()
        folder.joinpath(run_id+".mp4").write_bytes(b"offline-video-fixture")
        self.assertTrue(preview_review.process_pending(self.swarm))
        self.assertFalse(preview_review.process_pending(self.swarm))
        records = manager.state(self.path, include_provider=False)["preview_reviews"]
        self.assertEqual([run_id], [record["run_id"] for record in records])
        self.assertEqual("open", records[0]["inbox_status"])


if __name__ == "__main__":
    unittest.main()
