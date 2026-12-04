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

    def test_studio_packet_fetch_has_no_postmill_token(self):
        with patch("studio.postmill._request", return_value=PACKET) as call:
            self.assertEqual(postmill.packet_from_run("episode-1", "http://127.0.0.1:8765"), PACKET)
        self.assertEqual(call.call_args.kwargs, {})
        self.assertTrue(call.call_args.args[0].endswith("/api/runs/episode-1/packet"))


if __name__ == "__main__":
    unittest.main()
