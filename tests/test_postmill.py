from contextlib import closing, redirect_stderr, redirect_stdout
from io import StringIO
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from studio import attention, credentials, editorial, manager, media, motion, postmill
from studio.__main__ import Studio


PACKET = {
    "id": "episode-1", "mode": "openai", "status": "done",
    "editorial": {"decision": "release"},
    "result": {"social": {"x": "Hello from Syscoin", "instagram": "A mining walkthrough"}},
}


class PostmillTests(unittest.TestCase):
    def setUp(self):
        self.setenv = patch.dict("os.environ", {
            "POSTMILL_URL": "https://postmill.example",
            "POSTMILL_API_KEY": "demo-secret",
        })
        self.setenv.start()
        self.addCleanup(self.setenv.stop)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.ledger = Path(self.tmp.name) / "postmill.sqlite3"

    def test_closed_url_policy(self):
        for bad in (
            "http://external.example",
            "https://name:password@external.example",
            "https://external.example?query=one",
            "https://external.example/sneak/%2e%2e",
            "https://external.example/a\\b",
        ):
            with self.subTest(bad=bad), self.assertRaises(postmill.PostmillError):
                postmill._origin(bad)
        self.assertEqual(postmill._origin("http://127.0.0.1:3100/"), "http://127.0.0.1:3100")
        self.assertEqual(postmill._origin("http://[::1]:3100"), "http://[::1]:3100")
        self.assertIsNone(postmill._NoRedirect().redirect_request(
            None, None, 307, "", None, "https://unrelated.example"
        ))

    def test_analytics_summarizes_only_numeric_public_fields(self):
        raw = {
            "kpis": [{"metric": "views", "label": "Views", "total": 78, "previousTotal": 53,
                      "accessToken": "unexpected-secret", "sparkline": [{"value": 10}]},
                     {"metric": "broken", "total": float("nan")}],
            "byChannel": [{"integrationId": "int_x", "name": "Studio", "identifier": "x", "kpis": []}],
        }
        with patch("studio.postmill._request", return_value=raw) as call:
            result = postmill.analytics(days=7)
        self.assertIn("/public/v1/analytics/overview?from=", call.call_args.args[0])
        self.assertEqual(call.call_args.kwargs["key"], "demo-secret")
        self.assertEqual(result["provider"], "postmill")
        self.assertEqual(result["kpis"], [
            {"metric": "views", "label": "Views", "total": 78, "previousTotal": 53}
        ])
        self.assertEqual(result["channels"][0]["id"], "int_x")
        self.assertNotIn("unexpected-secret", json.dumps(result))

    def test_draft_creation_uses_both_draft_fields_and_persists_idempotency(self):
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_x", "identifier": "x"}], [{"postId": "draft-1"}],
        ]) as call:
            created = postmill.export_draft(PACKET, account="int_x", channel="x", ledger=self.ledger)
            again = postmill.export_draft(PACKET, account="int_x", channel="x", ledger=self.ledger)
        self.assertEqual(call.call_count, 2)
        self.assertFalse(created["reused"])
        self.assertTrue(again["reused"])
        self.assertEqual(again["ids"], ["draft-1"])
        request = call.call_args_list[1]
        self.assertTrue(request.args[0].endswith("/public/v1/posts"))
        self.assertTrue(request.kwargs["idempotency_key"].startswith("studio-draft-"))
        body = json.loads(request.kwargs["data"])
        self.assertEqual(body["type"], "draft")
        self.assertEqual(body["posts"][0]["type"], "draft")
        self.assertEqual(body["posts"][0]["integration"], {"id": "int_x"})
        self.assertEqual(body["posts"][0]["value"], [{"content": "Hello from Syscoin", "image": []}])

    def test_uploads_only_local_media_and_attach_to_matching_instagram_draft(self):
        mp4 = Path(self.tmp.name) / "episode.mp4"
        mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16)
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_ig", "identifier": "instagram-standalone"}],
            {"id": "media-1", "path": "/uploads/episode.mp4"},
            {"id": "draft-2"},
        ]) as call:
            result = postmill.export_draft(PACKET, account="int_ig", channel="instagram", media=mp4,
                                           ledger=self.ledger)
        upload = call.call_args_list[1]
        self.assertTrue(upload.args[0].endswith("/public/v1/upload"))
        self.assertIn(b'filename="episode.mp4"', upload.kwargs["data"])
        body = json.loads(call.call_args_list[2].kwargs["data"])
        self.assertEqual(body["posts"][0]["value"][0]["image"], [{"id": "media-1", "path": "/uploads/episode.mp4"}])
        self.assertTrue(result["media_attached"])

    def test_network_timeout_blocks_second_mutation(self):
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_x", "identifier": "x"}], postmill.PostmillError("Unavailable"),
        ]) as call:
            with self.assertRaisesRegex(postmill.PostmillError, "Unavailable"):
                postmill.export_draft(PACKET, account="int_x", channel="x", ledger=self.ledger)
            with self.assertRaisesRegex(postmill.PostmillError, "prior draft request"):
                postmill.export_draft(PACKET, account="int_x", channel="x", ledger=self.ledger)
        self.assertEqual(call.call_count, 2)

    def test_validation_failure_clears_reservation_without_writing_mismatched_draft(self):
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_x", "identifier": "instagram"}],
            [{"id": "int_x", "identifier": "x"}], [{"id": "new-draft"}],
        ]) as call:
            with self.assertRaisesRegex(postmill.PostmillError, "does not match"):
                postmill.export_draft(PACKET, account="int_x", channel="x", ledger=self.ledger)
            out = postmill.export_draft(PACKET, account="int_x", channel="x", ledger=self.ledger)
        self.assertEqual(out["ids"], ["new-draft"])
        self.assertEqual(call.call_count, 3)

    def test_export_rejects_demo_and_non_release_packets_before_network(self):
        for change in (
            {"mode": "demo"}, {"editorial": {"decision": "revise"}},
            {"editorial": {"decision": "salvage"}}, {"editorial": {"decision": "discard"}},
            {"editorial": None},
        ):
            with self.subTest(change=change):
                with patch("studio.postmill._request") as call:
                    with self.assertRaisesRegex(postmill.PostmillError, "release decision"):
                        postmill.export_draft({**PACKET, **change}, account="int_x", channel="x", ledger=self.ledger)
                    self.assertFalse(call.called)

    def _publish(self, channel="x", gate=lambda: True, **overrides):
        path = Path(self.tmp.name) / "publication.mp4"
        path.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 16)
        options = {
            "account": "int_" + channel, "channel": channel, "media": path,
            "ledger": self.ledger, "authorized": True, "before_submit": gate,
        }
        return postmill.publish_release(PACKET, **{**options, **overrides})

    def test_authorized_x_release_sets_verified_ai_label_and_is_idempotent(self):
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_x", "identifier": "x"}],
            {"output": {"settings": {"properties": {"made_with_ai": {"type": "boolean"}}}}},
            {"id": "media-1", "path": "/uploads/episode.mp4"},
            [{"postId": "postmill-1"}],
        ]) as request:
            receipt = self._publish()
            cached = self._publish()
        self.assertEqual(receipt["status"], "submitted")
        self.assertEqual(receipt["ids"], ["postmill-1"])
        self.assertTrue(cached["reused"])
        self.assertEqual(request.call_count, 4)
        self.assertTrue(request.call_args_list[1].args[0].endswith("/integration-settings/int_x"))
        self.assertTrue(request.call_args.kwargs["idempotency_key"].startswith("studio-release-"))
        body = json.loads(request.call_args.kwargs["data"])
        self.assertEqual(body["type"], "now")
        self.assertEqual(body["posts"][0]["type"], "now")
        self.assertEqual(body["posts"][0]["settings"], {"who_can_reply_post": "everyone", "made_with_ai": True})

    def test_release_requires_explicit_grant_and_surviving_recheck(self):
        with patch("studio.postmill._request") as request:
            with self.assertRaisesRegex(postmill.PostmillError, "explicit account grant"):
                self._publish(authorized=False)
            with self.assertRaisesRegex(postmill.PostmillError, "grant or release decision changed"):
                self._publish(gate=lambda: False)
            request.assert_not_called()

    def test_revoked_after_render_upload_does_not_submit_post(self):
        checks = iter([True, True, False])
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_x", "identifier": "x"}],
            {"output": {"settings": {"properties": {"made_with_ai": {"type": "boolean"}}}}},
            {"id": "media-1", "path": "/uploads/episode.mp4"},
        ]) as request:
            with self.assertRaisesRegex(postmill.PostmillError, "grant or release decision changed"):
                self._publish(gate=lambda: next(checks))
        self.assertEqual(request.call_count, 3)
        self.assertTrue(request.call_args.args[0].endswith("/upload"))

    def test_instagram_release_falls_back_to_one_draft(self):
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_instagram", "identifier": "instagram-standalone"}],
            {"id": "media-1", "path": "/uploads/episode.mp4"},
            [{"postId": "draft-ig"}],
        ]) as request:
            receipt = self._publish("instagram")
        self.assertEqual(receipt["status"], "draft")
        self.assertIn("manual labeling", receipt["detail"])
        body = json.loads(request.call_args.kwargs["data"])
        self.assertEqual(body["type"], "draft")
        self.assertEqual(body["posts"][0]["type"], "draft")
        self.assertNotIn("settings", body["posts"][0])

    def test_x_without_declared_disclosure_falls_back_to_draft(self):
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_x", "identifier": "x"}],
            {"output": {"settings": {"properties": {}}}},
            {"id": "media-1", "path": "/uploads/episode.mp4"},
            [{"postId": "draft-older-x"}],
        ]) as request:
            receipt = self._publish()
        self.assertEqual(receipt["status"], "draft")
        self.assertIn("did not advertise", receipt["detail"])
        body = json.loads(request.call_args.kwargs["data"])
        self.assertEqual(body["type"], "draft")

    def test_existing_draft_is_not_duplicated_by_grant_upgrade(self):
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_x", "identifier": "x"}], [{"postId": "existing-draft"}],
        ]) as request:
            postmill.export_draft(PACKET, account="int_x", channel="x", ledger=self.ledger)
            receipt = self._publish()
        self.assertEqual(request.call_count, 2)
        self.assertEqual(receipt["status"], "draft")
        self.assertTrue(receipt["reused"])

    def test_unknown_now_outcome_prevents_draft_or_release_retry(self):
        with patch("studio.postmill._request", side_effect=[
            [{"id": "int_x", "identifier": "x"}],
            {"output": {"settings": {"properties": {"made_with_ai": {"type": "boolean"}}}}},
            {"id": "media-1", "path": "/uploads/episode.mp4"}, postmill.PostmillError("Timeout"),
        ]) as request:
            with self.assertRaisesRegex(postmill.PostmillError, "Timeout"):
                self._publish()
            with self.assertRaisesRegex(postmill.PostmillError, "outcome is unknown"):
                postmill.export_draft(PACKET, account="int_x", channel="x", ledger=self.ledger)
            with self.assertRaisesRegex(postmill.PostmillError, "outcome is unknown"):
                self._publish()
        self.assertEqual(request.call_count, 4)

    def test_studio_packet_fetch_has_no_postmill_token(self):
        with patch("studio.postmill._request", return_value=PACKET) as call:
            self.assertEqual(postmill.packet_from_run("episode-1", "http://127.0.0.1:8765"), PACKET)
        self.assertEqual(call.call_args.kwargs, {})
        self.assertTrue(call.call_args.args[0].endswith("/api/runs/episode-1/packet"))


class AutomaticDraftTests(unittest.TestCase):
    def setUp(self):
        self.data = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"HOME": str(self.data), "STUDIO_MODEL_PROVIDER": "api",
                                "POSTMILL_URL": "https://postmill.invalid", "POSTMILL_API_KEY": "fixture"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline test")))
        self.enterContext(patch.object(media, "binaries", return_value=("node", "chrome", "ffmpeg")))
        self.enterContext(patch.object(motion, "produce", side_effect=self.make_video))
        self.enterContext(patch.object(postmill, "_request", side_effect=self.transport))
        self.app = Studio(self.data, 1)
        self.ident = uuid4().hex
        self.route = self.data / "draft-routes.json"
        self.route.write_text(json.dumps({"core-watch": {"x": "owned"}}))
        self.route.chmod(0o600)
        self.uploads, self.posts = 0, []
        self.after_lookup = self.after_upload = lambda: None
        result = PACKET["result"]
        with self.app.swarm._connection(write=True) as db:
            db.execute("""INSERT INTO runs(id,topic,mode,status,research_count,catalog,models,
                created_at,updated_at,result,persona)
                VALUES(?,'Mining targets','openai','done',1,'{}','{}',1,1,?,?)""",
                       (self.ident, json.dumps(result), json.dumps({"id": "core-watch"})))
            db.execute("""INSERT INTO editorial_rounds(run_id,version,mode,origin,draft,run_updated,
                created_at,status,decision) VALUES(?,?,'openai','delivery',?,1,1,'complete','release')""",
                       (self.ident, editorial.version_of(result), json.dumps(result)))

    @staticmethod
    def make_video(swarm, ident, path, *args, content=b"example"):
        path.write_bytes(bytes(4) + b"ftypmp42" + content)
        review = path.with_suffix(".motion") / "review.json"
        review.parent.mkdir(exist_ok=True)
        review.write_text(json.dumps({"passed": True, "sha256": motion.digest(path)}))

    def transport(self, url, **kwargs):
        if url.endswith("/integrations"):
            self.after_lookup()
            return [{"id": "owned", "identifier": "x"}]
        if url.endswith("/upload"):
            self.uploads += 1
            self.after_upload()
            return {"id": "asset", "path": "/file.mp4"}
        if url.endswith("/posts"):
            self.posts.append(json.loads(kwargs["data"])["type"])
            return {"postId": "first"}
        self.fail("Unexpected distribution request")

    def assert_withheld(self, uploads=1):
        self.assertTrue(media.process_one(self.app, 8765))
        self.assertEqual(self.uploads, uploads)
        self.assertEqual(self.posts, [])
        # A failed check happens before /posts, so no ambiguous creation to reserve.
        with closing(sqlite3.connect(postmill.ledger_for(self.data))) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM postmill_drafts").fetchone()[0], 0)

    def test_draft_route_revoked_during_lookup_stops_upload(self):
        self.after_lookup = lambda: self.route.write_text("{}")
        self.assert_withheld(uploads=0)

    def test_draft_route_revoked_during_upload_stops_post(self):
        self.after_upload = lambda: self.route.write_text("{}")
        self.assert_withheld()

    def test_owner_hold_during_upload_stops_draft(self):
        self.after_upload = lambda: attention.enqueue(
            self.app.swarm.db_path, event_key="pause", title="Stop", body="Please hold this episode.",
            run_id=self.ident, mode="openai", require_owner=True)
        self.assert_withheld()

    def test_even_a_newly_reviewed_replacement_is_not_the_uploaded_cut(self):
        cut = self.data / "renders" / (self.ident + "-social.mp4")
        self.after_upload = lambda: self.make_video(None, self.ident, cut, content=b"replacement")
        self.assert_withheld()

    def cli(self, *options):
        packet = self.data / "run.json"
        packet.write_text(json.dumps(self.app.packet(self.ident)))
        with patch.object(credentials, "default_data", return_value=self.data), \
                redirect_stdout(StringIO()), redirect_stderr(StringIO()):
            return postmill.main(["draft", "--packet", str(packet), "--account", "owned", "--channel", "x", *options])

    def test_explicit_cli_ledger_overrides_service_default(self):
        ledger = self.data / "custom.sqlite"
        self.assertEqual(self.cli("--ledger", str(ledger)), 0)
        self.assertTrue(ledger.is_file())
        self.assertFalse(postmill.ledger_for(self.data).exists())

    def test_uncertain_cli_outcome_still_blocks_the_service(self):
        with patch.object(postmill, "_request", side_effect=[
                [{"id": "owned", "identifier": "x"}], postmill.PostmillError("Timeout")]):
            self.assertEqual(self.cli(), 1)
        self.assertTrue(media.process_one(self.app, 8765))
        self.assertIn("outcome is unknown", media.receipts(self.app.swarm.db_path)[self.ident]["detail"])
        self.assertEqual((self.posts, self.uploads), ([], 0))

    def test_default_cli_and_service_ledger_deduplicate_across_route_upgrade(self):
        self.assertEqual(self.cli(), 0)
        with patch.object(credentials, "default_data", return_value=self.data):
            self.assertTrue(postmill.export_draft(self.app.packet(self.ident), account="owned", channel="x")["reused"])
        self.route.write_text(json.dumps({"core-watch": {"x": {"action": "publish", "account": "owned"}}}))
        self.assertTrue(media.process_one(self.app, 8765))
        self.assertEqual(self.posts, ["draft"])
        self.assertEqual(self.uploads, 0)

    def test_local_video_readiness_keeps_each_unconfirmed_channel_visible_across_recovery(self):
        self.route.write_text(json.dumps({"core-watch":{"x":"owned","instagram":"owned-ig"}}))
        with patch.object(postmill,"export_draft",side_effect=[
                postmill.PostmillError("No receipt. "+"Long diagnostic. "*80),
                postmill.PostmillError("No confirmation.")]) as submit:
            self.assertTrue(media.process_one(self.app,8765))
            path = self.app.swarm.db_path
            with self.app.swarm._connection(write=True) as db:
                # A retry of local rendering must not re-submit under an updated route.
                db.execute("UPDATE media_jobs SET status='waiting',updated_at=0 WHERE run_id=?",(self.ident,))
            self.route.write_text(json.dumps({"core-watch":{"x":"another","instagram":"another-ig"}}))
            self.assertTrue(media.process_one(self.app,8765))
            self.assertEqual(submit.call_count,2)
        run = manager.run_details(path,self.ident)
        self.assertEqual(run["media"]["status"],"ready")
        self.assertEqual(run["media"]["delivery_issues"],["x","instagram"])
        self.assertEqual(run["submissions"],[])
        for answer in (manager._run_text(run),manager._run_text(run,detailed=True),
                       manager.state(path,include_provider=False)["standup"]["text"],
                       manager.respond(self.app.swarm,"What do you need from me?","delivery-attention")["reply"]["text"]):
            self.assertIn("X and Instagram",answer)
            self.assertIn("unconfirmed",answer)
            self.assertIn("Check Postmill",answer)
            self.assertNotIn("Long diagnostic",answer)

    def test_manager_reads_pre_migration_delivery_notice_without_a_network_call(self):
        path = self.app.swarm.db_path
        with self.app.swarm._connection(write=True) as db:
            db.execute("ALTER TABLE media_jobs DROP COLUMN delivery_issues")
            db.execute("INSERT INTO media_jobs(run_id,status,detail,updated_at) VALUES(?,'ready',?,1)",
                       (self.ident,"Local render ready. x needs attention: No confirmation."))
        for _ in range(2):
            run = manager.run_details(path,self.ident)
            self.assertIn("Delivery to X is unconfirmed",manager._run_text(run,detailed=True))
            media.init(path)
        self.assertEqual((self.posts,self.uploads),([],0))


if __name__ == "__main__":
    unittest.main()
