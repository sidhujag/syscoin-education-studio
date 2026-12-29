"""Offline generic public reference and retired simulation policy checks."""
from unittest import TestCase
from studio import org_cases as cases


class PublicReferences(TestCase):
    def test_public_citation_not_bound_to_a_project_domain(self):
        valid=("https://docs.python.org/3/library/pathlib.html#methods",
               "https://knowledge.example.com/research/case",
               "https://github.com/Other-Team/Project/blob/main/README.md#L17","https://docs.syscoin.org/quickstart")
        for url in valid:
            with self.subTest(url=url):
                self.assertEqual(cases._evidence(url),url)
        for url in ("https://docs.syscoin.org.invalid/","https://example.local/internal",
                    "https://localhost/private","https://127.0.0.1/private",
                    "https://docs.python.org:443/private","https://user@docs.python.org/private",
                    "https://docs.python.org/private?secret=example","https://docs.python.org/../private",
                    "file:///a","http://docs.python.org/3/"):
            with self.subTest(url=url),self.assertRaises(ValueError):
                cases._evidence(url)
        # The existing historical simulated-reader boundary uses the same
        # public-link shape, without a domain-specific allowlist.
        from studio import org_readers
        source=dict(title="An example",body="A public reference.",sources=[{"url":valid[0]}])
        self.assertEqual(org_readers._resource(source),source)
        self.assertFalse(org_readers._resource(dict(source,sources=[{"url":"https://example.local/"}])))
        self.assertFalse(org_readers._neutral("I am a real customer."))
        self.assertTrue(org_readers._neutral("I use a calculator every day."))
        self.assertEqual(org_readers._neutral("I use Syscoin every day."),
                         org_readers._neutral("I use Python every day."))
