"""Exercise the OAuth readers against in-memory HTTPS replies only."""

from io import BytesIO
import json
import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from studio import org_social as social


TOKEN = "member-specific-synthetic-token"
NOW = 1796420000
X_ME = {"data": {"id": "42", "username": "StudioMember", "protected": False}}
ME = {"name": "StudioMember", "id": "acct123"}


class Reply(BytesIO):
    def __init__(self, data, status=200, **headers):
        super().__init__(data if isinstance(data, bytes) else json.dumps(data).encode())
        self.status = status
        self.getheader = headers.get


def post(number, *, at=NOW, **changes):
    return {"id": str(number), "text": "@StudioMember What does this mean?", "author_id": "77",
            "created_at": social.community._iso(at), **changes}


def mentions(*posts, authors=()):
    return {"data": posts, "includes": {"users": [
        {"username": "PublicReader", "id": "77", "protected": False}, *authors]}}


def comment(key, **changes):
    return {"id": key, "name": "t1_" + key, "link_id": "t3_post123", "subreddit": "Syscoin",
            "author": "Reader_1", "created_utc": NOW, "subreddit_type": "public",
            "body": "A question about the wallet.", **changes}


def incoming(key, **changes):
    return {**comment(key, subreddit_type=None), "was_comment": True, "dest": "studiomember",
            "body": "Discard this unverified inbox text.", **changes}


def listing(*comments, other=()):
    return {"kind": "Listing", "data": {"children": [
        *({"kind": "t1", "data": c} for c in comments), *other]}}


class OrgSocialTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {"STUDIO_REDDIT_CONTACT": "Developer_1",
            "STUDIO_X_USER_ID": "101", "STUDIO_X_READ_TOKEN": "unrelated-organization-token"}, clear=True))
        for name in ("socket.getaddrinfo", "socket.socket.connect"):
            self.enterContext(patch(name, side_effect=AssertionError("No network calls.")))
        self.https = self.enterContext(patch.object(social, "HTTPSConnection"))
        self.client = self.https.return_value

    def respond(self, *pages):
        self.client.getresponse.side_effect = [
            page if isinstance(page, (Reply, Exception)) else Reply(page) for page in pages]

    def requests(self, host, token=TOKEN):
        paths = []
        self.assertEqual(self.https.call_count, self.client.request.call_count)
        for connect, request in zip(self.https.call_args_list, self.client.request.call_args_list):
            self.assertEqual(connect.args, (host,))
            self.assertGreater(connect.kwargs["timeout"], 0)
            self.assertEqual(request.args[0], "GET")
            self.assertNotIn(token, request.args[1])
            path = urlsplit(request.args[1])
            self.assertFalse(path.netloc)
            headers = request.kwargs["headers"]
            self.assertEqual(headers["Authorization"], "Bearer " + token)
            self.assertNotIn(token, headers["User-Agent"])
            if host == "oauth.reddit.com":
                self.assertIn("(by /u/Developer_1)", headers["User-Agent"])
            paths.append((path.path, parse_qs(path.query)))
        self.client.set_debuglevel.assert_called_with(0)
        return paths

    def test_identity_comes_from_each_members_own_token(self):
        self.respond(X_ME, {"data": {**X_ME["data"], "id": "76", "username": "Other"}}, ME)
        tokens = [TOKEN, TOKEN + "2", TOKEN + "3"]
        self.assertEqual(social.identity("x", tokens[0]), {"account_id": "42", "handle": "StudioMember"})
        self.assertEqual(social.identity("x", tokens[1]), {"account_id": "76", "handle": "Other"})
        self.assertEqual(social.identity("reddit", tokens[2]), {"account_id": "acct123", "handle": "StudioMember"})
        self.assertEqual([req.kwargs["headers"]["Authorization"] for req in self.client.request.call_args_list],
                         ["Bearer " + key for key in tokens])
        self.assertEqual([urlsplit(req.args[1]).path for req in self.client.request.call_args_list],
                         ["/2/users/me", "/2/users/me", "/api/v1/me"])

    def test_x_verified_target_public_author_exclusive_cursor_and_canonical_link(self):
        page = mentions(post(111), post(111), post(112, at=NOW-1), post(113, at=NOW+4, text="@StudioMember\n" + "é"*600),
                        post(114, author_id="13"), post(115, author_id="20"), post(116, author_id="42"),
                        post(117, author_id="21"), post(118, author_id="22"), post(119, community_id="10"),
                        post(120, scopes={"followers": True}), post(121, withheld={"country_codes": ["CA"]}),
                        post(122, author_id="80"), post("../fake"), post(123, possibly_sensitive=True),
                        post(124, text="@StudioMember " + TOKEN), post(125, text="@StudioMember password=" + "secret"*9),
                        post(126, text="RT @StudioMember: Test"),
                        authors=[{"id": "13", "username": "Private", "protected": True},
                                 {"id": "20", "username": "Unknown"},
                                 {"id": "21", "username": "bad?ref", "protected": False},
                                 {"id": "22", "username": "Removed", "protected": False, "withheld": {"state": 1}},
                                 X_ME["data"]])
        self.respond(X_ME, page)
        result = social.read("x", TOKEN, since=NOW-1)
        self.assertEqual([item["id"] for item in result["items"]], ["113", "111"])
        self.assertEqual(len(result["items"][0]["text"]), 360)
        self.assertNotIn("\n", result["items"][0]["text"])
        self.assertEqual(result["items"][1], {"id": "111", "sender": "@PublicReader", "title": "X mention",
            "text": "@StudioMember What does this mean?", "url": "https://x.com/PublicReader/status/111", "at": NOW})
        me, page = self.requests("api.x.com")
        self.assertEqual((me[0], page[0]), ("/2/users/me", "/2/users/42/mentions"))
        self.assertEqual(page[1]["start_time"], [social.community._iso(NOW-1)])
        self.assertEqual(page[1]["expansions"], ["author_id"])
        self.assertIn("protected", page[1]["user.fields"][0])
        self.assertEqual(page[1]["max_results"], ["25"])

    def test_x_uses_provider_recipient_ids_before_handle_and_never_imports_a_general_feed(self):
        page = mentions(post(101, entities={"mentions": [{"id": "9", "username": "StudioMember"}]}),
                        post(102, entities={"mentions": [{"id": "42", "username": "OldName"}]}),
                        post(103, in_reply_to_user_id="42", text="A direct public reply."),
                        post(104, text="@StudioMemberExtra hello"),
                        post(105, text="Unrelated general conversation."),
                        post(106, entities={"mentions": [{"username": "studiomember"}]}),
                        post(107, author_id="12"),
                        authors=[{"id": "12", "username": "Restricted", "protected": False, "org_only": True}])
        self.respond(X_ME, page)
        items = social.read("x", TOKEN)["items"]
        self.assertEqual([item["id"] for item in items], ["102", "103", "106"])

    def test_malformed_notification_lists_are_not_treated_as_successful_empty_inboxes(self):
        for provider, owner, payload in (("x", X_ME, {"errors": [{"detail": TOKEN}]}),
                                         ("x", X_ME, {"data": {}}),
                                         ("reddit", ME, {"kind": "Listing", "data": {"children": None}})):
            self.respond(owner, payload)
            with self.subTest(provider=provider), self.assertRaises(social.SocialError) as failure:
                social.read(provider, TOKEN)
            self.assertNotIn(TOKEN, str(failure.exception))

    def test_reddit_only_filtered_lists_no_side_effects_recheck_public_content(self):
        first = listing(incoming("abcd"), incoming("other", dest="OtherPerson"), incoming("mine", author=ME["name"]),
                        incoming("private", subreddit_type="private"), incoming("old", created_utc=NOW-1),
                        incoming("ignore", was_comment=False), incoming("bad/../"),
                        other=[{"kind": "t4", "data": incoming("privatepm")}])
        second = listing(incoming("reply"), incoming("reply"), incoming("removed"), incoming("hidden"),
                         incoming("unknown"), incoming("fake"), incoming("wrongsub"), incoming("link"),
                         incoming("nsfw"), incoming("quarantine"), incoming("secret"))
        public = listing(comment("reply", created_utc=NOW+2, permalink="https://unrelated.invalid/"),
                         comment("abcd"), comment("unknown", subreddit_type=None), comment("unrelated"),
                         comment("hidden", subreddit_type="private"), comment("removed", body="[removed]"),
                         comment("fake", author="OtherPerson"), comment("wrongsub", subreddit="Other"),
                         comment("link", link_id="t3_abc/sub"), comment("nsfw", over_18=True),
                         comment("quarantine", quarantine=True), comment("secret", body="ref " + TOKEN))
        self.respond(ME, first, second, public)
        result = social.read("reddit", TOKEN, since=NOW-1)
        self.assertEqual([item["id"] for item in result["items"]], ["t1_reply", "t1_abcd"])
        self.assertEqual(result["items"][0], {"id": "t1_reply", "sender": "u/Reader_1",
            "title": "Reddit comment reply", "text": "A question about the wallet.", "at": NOW+2,
            "url": "https://www.reddit.com/r/Syscoin/comments/post123/_/reply/"})
        self.assertEqual(result["items"][1]["title"], "Reddit mention")
        me, mentions_page, comments_page, confirmation = self.requests("oauth.reddit.com")
        self.assertEqual((me[0], mentions_page[0], comments_page[0], confirmation[0]),
                         ("/api/v1/me", "/message/mentions", "/message/comments", "/api/info"))
        for params in (mentions_page[1], comments_page[1]):
            self.assertEqual(params["mark"], ["false"])
            self.assertEqual(params["limit"], ["25"])
        self.assertEqual(confirmation[1]["id"][0].split(","),
            ["t1_abcd", "t1_reply", "t1_removed", "t1_hidden", "t1_unknown", "t1_fake", "t1_wrongsub",
             "t1_link", "t1_nsfw", "t1_quarantine", "t1_secret"])

    def test_no_mixed_inbox_fallback_or_partial_results_on_failure(self):
        self.respond(ME, listing(incoming("post")), Reply({"message": TOKEN}, status=403))
        with self.assertRaises(social.SocialError) as failure:
            social.read("reddit", TOKEN)
        self.assertEqual(failure.exception.status, 403)
        self.assertNotIn(TOKEN, str(failure.exception))
        self.assertEqual([path for path, _ in self.requests("oauth.reddit.com")],
                         ["/api/v1/me", "/message/mentions", "/message/comments"])

    def test_only_dedicated_routes_and_no_lookups_when_empty(self):
        self.respond(ME, listing(), listing(), X_ME, {"meta": {"result_count": 0}})
        for provider in ("reddit", "x"):
            self.assertEqual(social.read(provider, TOKEN)["items"], [])
        self.assertEqual(self.client.request.call_count, 5)

    def test_reddit_merges_two_pages_into_one_bounded_recent_window(self):
        ids = [str(i) for i in range(50)]
        self.respond(ME, listing(*(incoming(k) for k in ids[::2])), listing(*(incoming(k) for k in ids[1::2])),
                     listing(*(comment(k, created_utc=NOW+int(k)) for k in ids)))
        items = social.read("reddit", TOKEN)["items"]
        self.assertEqual([item["id"] for item in items], ["t1_" + k for k in reversed(ids[25:])])
        self.assertEqual(len(self.requests("oauth.reddit.com")), 4)

    def test_reject_invalid_configuration_before_network(self):
        for provider, key, since in (("other", TOKEN, None), ("x", "a"*20+"\n", 0), ("reddit", None, 0),
                                     ("x", TOKEN, -1), ("reddit", TOKEN, "0"), ("x", TOKEN, True)):
            with self.subTest(provider=provider, since=since), self.assertRaises(social.SocialError):
                social.read(provider, key, since=since)
        for contact in ("", "wrong\r\ncontact", "u/invalid"):
            os.environ["STUDIO_REDDIT_CONTACT"] = contact
            with self.assertRaises(social.SocialError):
                social.identity("reddit", TOKEN)
        self.https.assert_not_called()

    def test_invalid_unverified_identity_never_triggers_an_inbox_request(self):
        for provider, account in (("x", {"data": {**X_ME["data"], "protected": True}}),
                                  ("x", {"data": {**X_ME["data"], "id": "../abc"}}),
                                  ("reddit", {**ME, "is_suspended": True}), ("reddit", {"name": "Reader"})):
            self.respond(account)
            with self.subTest(provider=provider), self.assertRaises(social.SocialError):
                social.read(provider, TOKEN)
        self.assertEqual(self.https.call_count, 4)

    def test_no_redirects_error_body_leaks_or_transport_exception_context(self):
        for response in (Reply({}, 302, Location="https://unrelated.invalid/" + TOKEN),
                         Reply({"error": TOKEN}), Reply(TOKEN.encode()), Reply(b"x"*(social.community.MAX_RESPONSE+1)),
                         OSError(TOKEN), TimeoutError(TOKEN)):
            self.respond(response)
            with self.assertRaises(social.SocialError) as failure:
                social.identity("x", TOKEN)
            self.assertNotIn(TOKEN, str(failure.exception))
            self.assertIsNone(failure.exception.__context__)
        self.assertEqual(len(self.requests("api.x.com")), 6)

    def test_rate_limit_delay_uses_each_providers_reset_units(self):
        for provider, reset in (("x", NOW+180), ("reddit", 180)):
            self.respond(Reply({"message": TOKEN}, 429, **{"Retry-After": "60", "X-RateLimit-Reset": str(reset)}))
            with patch.object(social.time, "time", return_value=NOW), self.assertRaises(social.SocialError) as failure:
                social.read(provider, TOKEN)
            self.assertEqual(failure.exception.status, 429)
            self.assertEqual(failure.exception.retry_after, 180)
