import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from studio import community


NOW = 1_796_420_000
GITHUB = community.Feed("github:syscoin/syscoin:discussion", "github", "syscoin/syscoin",
                        "issues/comments", "syscoin/syscoin discussion", community.GITHUB_INTERVAL)
REVIEW = community.Feed("github:syscoin/syscoin:review", "github", "syscoin/syscoin",
                        "pulls/comments", "syscoin/syscoin review", community.GITHUB_INTERVAL)
X = community.Feed("x:42", "x", "42", "/2/users/42/mentions", "Owned X account mentions", community.X_INTERVAL)


def comment(identifier=101, *, created=NOW - 600, updated=NOW - 600, body="Could you explain the assumption for this release?",
            user="casey", account_type="User", review=False):
    fragment = "discussion_r" if review else "issuecomment-"
    return {
        "id": identifier, "created_at": community._iso(created), "updated_at": community._iso(updated),
        "user": {"login": user, "type": account_type},
        "html_url": "https://github.com/syscoin/syscoin/pull/200#" + fragment + str(identifier),
        "body": body,
    }


class CommunityFeedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "studio.sqlite"
        self.swarm = SimpleNamespace(db_path=self.path)
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def github_feed(self, *feeds):
        self.feed_patch = patch("studio.community._configured_feeds", return_value=list(feeds or (GITHUB,)))
        self.feed_patch.start()
        self.addCleanup(self.feed_patch.stop)

    def test_keyless_initial_baseline_skips_archive_bots_unsafe_links_and_credential_text(self):
        self.github_feed()
        fixtures = [
            comment(),
            comment(102, created=NOW-4000, updated=NOW-4000),
            comment(103, user="dependabot", account_type="Bot"),
            comment(104, body="Repository credential sk-proj-" + "f"*43),
            {**comment(105), "html_url": "https://unrelated.example/syscoin/syscoin/pull/200#issuecomment-105"},
        ]
        with patch("studio.community._request", return_value=(fixtures, False)) as request:
            with patch("studio.community.attention.enqueue", return_value=4) as push:
                self.assertEqual(community.poll_due(self.swarm, now=NOW), 1)
                self.assertEqual(community.poll_due(self.swarm, now=NOW + 1), 0)
        request.assert_called_once()
        self.assertEqual(request.call_args.kwargs, {"github": True})
        query = parse_qs(urlsplit(request.call_args.args[0]).query)
        self.assertEqual(query["since"], [community._iso(NOW-community.INITIAL_LOOKBACK-1)])
        self.assertEqual(query["sort"], ["updated"])
        push.assert_called_once()
        event = push.call_args.kwargs
        self.assertEqual(event["mode"], "openai")
        self.assertIn("casey", event["title"])
        self.assertIn(community._iso(NOW-600), event["body"])
        self.assertEqual(event["refs"], (fixtures[0]["html_url"], "https://github.com/casey"))
        summary = community.state(self.path)
        self.assertEqual(summary["feeds"][0]["status"], "ready")
        self.assertEqual(summary["feeds"][0]["imported"], 1)
        self.assertNotIn("assumption", json.dumps(summary))

    def test_real_attention_inbox_receives_unverified_public_attribution(self):
        self.github_feed()
        with patch("studio.community._request", return_value=([comment()], False)):
            self.assertEqual(community.poll_due(self.swarm, now=NOW), 1)
        with community.triage._connection(self.path) as db:
            row = db.execute("SELECT origin,speaker,speaker_role,refs,mode FROM owner_attention").fetchone()
        self.assertEqual(row["origin"], "community:github")
        self.assertEqual(row["speaker"], "@casey")
        self.assertEqual(row["speaker_role"], "unverified")
        self.assertIn("https://github.com/casey", json.loads(row["refs"]))
        self.assertEqual(row["mode"], "openai")

    def test_secret_in_benign_code_excerpt_never_reaches_the_private_inbox(self):
        self.github_feed()
        credential = "A9fhD8sD0" * 4
        evidence = 'This example lines up with our documentation.\\n' + 'APP_ACCESS_TOKEN = "' + credential + '"'
        with patch("studio.community._request", return_value=([comment(body=evidence)], False)):
            self.assertEqual(community.poll_due(self.swarm, now=NOW), 0)
        community.attention.init(self.path)
        with community.triage._connection(self.path) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM owner_attention").fetchone()[0], 0)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM private_triage").fetchone()[0], 0)
        self.assertNotIn(credential, json.dumps(community.state(self.path)))

    def test_sensitive_public_observation_is_referred_using_only_its_reference(self):
        self.github_feed()
        source = comment(body="A security advisory compares our documented release check.")
        with patch("studio.community._request", return_value=([source], False)):
            self.assertEqual(community.poll_due(self.swarm, now=NOW), 1)
        with community.triage._connection(self.path) as db:
            item = db.execute("SELECT category,triage_id FROM owner_attention").fetchone()
        self.assertEqual(item["category"], "security")
        report = community.triage.get_item(self.path, item["triage_id"])
        self.assertIn(source["html_url"], report["evidence"])
        self.assertNotIn(source["body"], report["evidence"])

    def test_existing_updated_comment_is_enqueued_once_per_changed_version(self):
        self.github_feed()
        initial = comment()
        newer = comment(updated=NOW+community.GITHUB_INTERVAL-30, body="What reproduces the observation on the test network?")
        with patch("studio.community._request", side_effect=[([initial], False), ([newer], False), ([newer], False)]):
            with patch("studio.community.attention.enqueue", return_value=4) as push:
                self.assertEqual(community.poll_due(self.swarm, now=NOW), 1)
                self.assertEqual(community.poll_due(self.swarm, now=NOW + community.GITHUB_INTERVAL), 1)
                self.assertEqual(community.poll_due(self.swarm, now=NOW + 2 * community.GITHUB_INTERVAL), 0)
        self.assertEqual(push.call_count, 2)
        self.assertNotEqual(push.call_args_list[0].kwargs["event_key"], push.call_args_list[1].kwargs["event_key"])
        self.assertIn("test network", push.call_args.kwargs["body"])

    def test_page_budget_resumes_same_page_without_duplicate_intake(self):
        self.github_feed()
        first_page = [comment(120+i) for i in range(community.PAGE_SIZE)]
        second_page = [comment(501)]
        expected_pages = []
        def fetch(url, **kwargs):
            page = parse_qs(urlsplit(url).query)["page"][0]
            expected_pages.append(page)
            return (first_page, True) if page == "1" else (second_page, False)
        with patch("studio.community._request", side_effect=fetch), patch("studio.community.attention.enqueue") as push:
            self.assertEqual(community.poll_due(self.swarm, now=NOW), community.INTAKE_BUDGET)
            self.assertEqual(community.state(self.path)["feeds"][0]["status"], "paging")
            self.assertEqual(community.poll_due(self.swarm, now=NOW + community.BACKLOG_INTERVAL), community.INTAKE_BUDGET)
            self.assertEqual(community.poll_due(self.swarm, now=NOW + 2 * community.BACKLOG_INTERVAL), 2)
        self.assertEqual(expected_pages, ["1", "1", "1", "2"])
        ids = [call.kwargs["event_key"] for call in push.call_args_list]
        self.assertEqual(len(ids), 26)
        self.assertEqual(len(set(ids)), 26)

    def test_inline_review_comments_use_exact_discussion_url(self):
        self.github_feed(REVIEW)
        c = comment(157, review=True)
        with patch("studio.community._request", return_value=([c], False)) as request, patch("studio.community.attention.enqueue") as push:
            self.assertEqual(community.poll_due(self.swarm, now=NOW), 1)
        self.assertIn("/pulls/comments?", request.call_args.args[0])
        self.assertIn(":review:157:", push.call_args.kwargs["event_key"])
        self.assertEqual(push.call_args.kwargs["refs"][0], c["html_url"])

    def test_rate_limiting_marks_the_whole_provider_in_backoff(self):
        self.github_feed(GITHUB, REVIEW)
        failure = community.FeedError("Official rate limit reached.", retry_after=1900, platform_wide=True)
        with patch("studio.community._request", side_effect=failure) as request, patch("studio.community.attention.enqueue") as push:
            self.assertEqual(community.poll_due(self.swarm, now=NOW), 0)
            self.assertEqual(community.poll_due(self.swarm, now=NOW+100), 0)
        request.assert_called_once()
        push.assert_not_called()
        states = community.state(self.path)["feeds"]
        self.assertEqual({f["next_due"] for f in states}, {NOW+1900})
        self.assertEqual(states[0]["status"], "backoff")

    def test_x_requires_id_bound_to_owner_oauth_credential(self):
        self.github_feed(X)
        with patch.dict(os.environ, {"STUDIO_X_READ_TOKEN": "read-only-fixture", "STUDIO_X_USER_ID": "42"}):
            with patch("studio.community._request", return_value=({"data": {"id":"41"}}, False)) as req:
                with patch("studio.community.attention.enqueue") as push:
                    self.assertEqual(community.poll_due(self.swarm, now=NOW), 0)
            req.assert_called_once_with(community.X_API+"/2/users/me", token="read-only-fixture")
            push.assert_not_called()
            report = json.dumps(community.state(self.path))
        self.assertIn("does not belong", report)
        self.assertNotIn("read-only-fixture", report)

    def test_x_routes_only_public_mentions_to_private_inbox_and_records_watermark(self):
        self.github_feed(X)
        payload = {
            "data": [
                {"id":"105","author_id":"51","created_at":community._iso(NOW-100),"text":"What changed after the merge?"},
                {"id":"106","author_id":"42","created_at":community._iso(NOW-110),"text":"A response from the owned account itself"},
                {"id":"107","author_id":"52","created_at":community._iso(NOW-120),"text":"A confidential question"},
            ],
            "includes":{"users":[{"id":"51","username":"reader","protected":False},
                                 {"id":"42","username":"studio","protected":False},
                                 {"id":"52","username":"private_account","protected":True}]},
            "meta": {},
        }
        with patch.dict(os.environ, {"STUDIO_X_READ_TOKEN": "read-only-fixture", "STUDIO_X_USER_ID": "42"}):
            with patch("studio.community._request", side_effect=[
                ({"data":{"id":"42"}},False), (payload,False),
                ({"data":{"id":"42"}},False), ({"meta":{"result_count":0}},False)
            ]) as req, patch("studio.community.attention.enqueue") as push:
                self.assertEqual(community.poll_due(self.swarm, now=NOW), 1)
                self.assertEqual(community.poll_due(self.swarm, now=NOW+community.X_INTERVAL), 0)
        self.assertTrue(req.call_args_list[1].args[0].startswith(community.X_API+"/2/users/42/mentions?"))
        self.assertEqual(parse_qs(urlsplit(req.call_args.args[0]).query)["since_id"], ["107"])
        push.assert_called_once()
        self.assertEqual(push.call_args.kwargs["refs"], ("https://x.com/reader/status/105", "https://x.com/reader"))
        self.assertEqual(push.call_args.kwargs["speaker"], "@reader")
        self.assertEqual(push.call_args.kwargs["speaker_role"], "unverified")

    def test_environment_scope_is_first_party_and_can_be_disabled(self):
        self.assertEqual(community._repos(), (
            "syscoin/syscoin", "syscoin/go-ethereum", "syscoin/pali-wallet", "syscoin/sys-docs",
        ))
        go_feeds = [feed for feed in community._configured_feeds() if feed.target == "syscoin/go-ethereum"]
        self.assertEqual({feed.route for feed in go_feeds}, {"issues/comments", "pulls/comments"})
        with patch.dict(os.environ, {"STUDIO_GITHUB_COMMUNITY_REPOS": "octocat/anything, Syscoin/SYSCOIN, syscoin/syscoin"}):
            self.assertEqual(community._repos(), ("syscoin/syscoin",))
        with patch.dict(os.environ, {"STUDIO_GITHUB_COMMUNITY_REPOS": "off"}):
            with patch("studio.community._request") as request:
                self.assertEqual(community.poll_due(self.swarm, now=NOW), 0)
            request.assert_not_called()


if __name__ == "__main__":
    unittest.main()
