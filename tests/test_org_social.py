"""Pure validation of historical project accounts and native receipt URLs."""
from unittest import TestCase

from studio import org_social as social


class OrgSocialTests(TestCase):
    def test_channel_recognizes_exact_provider_identifiers(self):
        for values in (
            ("x", "42", "StudioMember", ""),
            ("x", "9" * 19, "_" * 15, ""),
            ("reddit", "acct123", "Studio-Member_1", "Syscoin"),
            ("reddit", "z" * 16, "_" * 20, "A" * 21),
        ):
            with self.subTest(values=values):
                self.assertIsNone(social.channel(*values))

    def test_channel_rejects_invalid_provider_identifiers(self):
        valid = (
            ("x", "42", "StudioMember", ""),
            ("reddit", "acct123", "Studio-Member_1", "Syscoin"),
        )
        for values, failures in (
            (valid[0], ((0, "mastodon"), (1, "0"), (1, "042"), (1, 42),
                        (1, "9" * 20), (1, "../42"), (2, "a" * 16),
                        (2, "Studio-Member"), (3, "Syscoin"))),
            (valid[1], ((0, None), (1, ""), (1, "ABC"), (1, "z" * 17),
                        (1, "a/b"), (2, "_" * 21), (2, "a/b"),
                        (3, ""), (3, "A" * 22), (3, "a/b"))),
        ):
            for index, value in failures:
                fields = list(values)
                fields[index] = value
                with self.subTest(values=fields), self.assertRaisesRegex(ValueError, "project account ID"):
                    social.channel(*fields)

    def test_permalink_preserves_the_exact_native_receipt(self):
        x = dict(provider="x", handle="StudioMember")
        reddit = dict(provider="reddit", subreddit="Syscoin")
        self.assertEqual(social.permalink(x, "42"), "https://x.com/StudioMember/status/42")
        self.assertEqual(social.permalink(reddit, "t3_post123"),
                         "https://www.reddit.com/r/Syscoin/comments/post123/")

    def test_permalink_rejects_unconfirmed_or_wrong_provider_receipts(self):
        for account, ids in (
            (dict(provider="x", handle="StudioMember"), (None, 42, "", "0", "042", "9" * 20, "../42", "t3_post")),
            (dict(provider="reddit", subreddit="Syscoin"), (None, "", "post", "t1_post", "t3_POST", "t3_../post", "t3_" + "z" * 17)),
            (dict(provider="mastodon"), ("42",)),
        ):
            for ident in ids:
                with self.subTest(account=account, ident=ident), self.assertRaisesRegex(ValueError, "provider post ID"):
                    social.permalink(account, ident)
