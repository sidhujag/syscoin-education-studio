import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import postmill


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


if __name__ == "__main__":
    unittest.main()
