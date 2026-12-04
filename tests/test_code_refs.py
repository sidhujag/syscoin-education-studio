import io
import json
import unittest
from unittest.mock import patch

from studio import code_refs


HEAD = "a1" * 20
BASE = "b2" * 20
OTHER = "c3" * 20


def pr(number, title, head, base, *, repo="syscoin", head_org="syscoin"):
    return {
        "number": number, "title": title, "state": "open", "updated_at": "2026-12-04T13:35:00Z",
        "head": {"sha": HEAD, "ref": head, "repo": {"full_name": f"{head_org}/{repo}"}},
        "base": {"sha": BASE, "ref": base, "repo": {"full_name": f"syscoin/{repo}"}},
    }


def responds(routes):
    def api(path, budget):
        budget.take()
        if path not in routes:
            raise code_refs._Missing("Ref absent from fixture.")
        value = routes[path]
        if isinstance(value, Exception):
            raise value
        return value
    return api


class CodeRefsTest(unittest.TestCase):
    def test_current_workstream_matching_preserves_independent_choices_and_provenance(self):
        paths = {
            "repos/syscoin/syscoin/pulls?state=open&per_page=25&sort=updated&direction=desc": [
                pr(101, "Implement post-quantum ChainLocks", "feature/pq-chainlocks", "master"),
                pr(102, "Adjust wallet buttons", "feature/ui", "main"),
            ],
            "repos/syscoin/go-ethereum/pulls?state=open&per_page=25&sort=updated&direction=desc": [
                pr(201, "Check the data membership index", "feature/membership", "integration/pq", repo="go-ethereum"),
            ],
        }
        with patch.object(code_refs, "_api", side_effect=responds(paths)) as request:
            evidence = code_refs.resolve("Is the confidential editorial brief about post-quantum ChainLocks paired with NEVM?")
        self.assertEqual(evidence["status"], "ambiguous")
        self.assertEqual([item["number"] for item in evidence["candidates"]], [101, 201])
        self.assertEqual(evidence["candidates"][1]["matched_via"], "base branch")
        first = evidence["candidates"][0]
        self.assertEqual(first["base_sha"], BASE)
        self.assertEqual(first["head_sha"], HEAD)
        self.assertEqual(first["pinned_url"], "https://github.com/syscoin/syscoin/commit/" + HEAD)
        self.assertTrue(first["observed_at"].endswith("Z"))
        self.assertNotIn("confidential", " ".join(call.args[0] for call in request.call_args_list))

    def test_pr_uses_the_supplied_link_and_closes_untrusted_fork(self):
        link = "https://github.com/syscoin/syscoin/pull/391/files"
        path = "repos/syscoin/syscoin/pulls/391"
        with patch.object(code_refs, "_api", side_effect=responds({path: pr(391, "Fix checkpoint", "feature/check", "testing")})):
            record = code_refs.resolve("Resolve the given PR", links=[link])
        found = record["candidates"][0]
        self.assertEqual(record["status"], "resolved")
        self.assertEqual(found["original_url"], link)
        self.assertEqual(found["branch"], "feature/check")
        with patch.object(code_refs, "_api", side_effect=responds({path: pr(391, "External branch", "testing", "main", head_org="unknown")})):
            record = code_refs.resolve("Resolve the given PR", links=[link])
        self.assertEqual(record["status"], "unresolved")
        self.assertIn("trusted", record["unresolved"][0]["reason"])

    def test_release_target_uses_exact_tag_not_target_commitish(self):
        link = "https://github.com/syscoin/syscoin/releases/tag/v8.1.3"
        paths = {
            "repos/syscoin/syscoin/releases/tags/v8.1.3": {
                "tag_name": "v8.1.3", "target_commitish": "moving-head", "name": "Released package",
                "published_at": "2026-12-04T12:30:00Z", "prerelease": False, "draft": False,
            },
            "repos/syscoin/syscoin/commits/refs%2Ftags%2Fv8.1.3": {"sha": HEAD},
        }
        with patch.object(code_refs, "_api", side_effect=responds(paths)) as request:
            output = code_refs.resolve("Check the release", links=link)
        self.assertEqual(output["candidates"][0]["kind"], "release")
        self.assertEqual(output["candidates"][0]["sha"], HEAD)
        self.assertIn("Deployment was not checked.", output["candidates"][0]["qualification"])
        self.assertNotIn("moving-head", " ".join(call.args[0] for call in request.call_args_list))

    def test_branch_with_slashes_and_file_verification(self):
        link = "https://github.com/syscoin/syscoin/blob/topic/pairing/src/finality.cpp"
        paths = {
            "repos/syscoin/syscoin/commits/topic%2Fpairing": {"sha": HEAD},
            "repos/syscoin/syscoin/commits/refs%2Fheads%2Ftopic%2Fpairing": {"sha": HEAD},
            "repos/syscoin/syscoin/commits/refs%2Ftags%2Ftopic%2Fpairing": {"sha": OTHER},
            f"repos/syscoin/syscoin/contents/src/finality.cpp?ref={HEAD}": {"type": "file", "content": ""},
            f"repos/syscoin/syscoin/contents/src/finality.cpp?ref={OTHER}": {"type": "file", "content": ""},
        }
        with patch.object(code_refs, "_api", side_effect=responds(paths)):
            output = code_refs.resolve("Source path", links=link)
        self.assertEqual(output["status"], "ambiguous")
        self.assertEqual([item["kind"] for item in output["candidates"]], ["branch", "tag"])
        self.assertEqual(output["candidates"][0]["path"], "src/finality.cpp")
        self.assertTrue(output["candidates"][0]["pinned_url"].endswith(f"/blob/{HEAD}/src/finality.cpp"))

    def test_full_and_short_commit_identity_contents_are_checked(self):
        short = HEAD[:9]
        with patch.object(code_refs, "_api", side_effect=responds({
            f"repos/syscoin/syscoin/commits/{short}": {"sha": HEAD},
            f"repos/syscoin/syscoin/commits/{OTHER}": {"sha": HEAD},
        })):
            by_text = code_refs.resolve(f"Look at head {short}", repo_hint="syscoin/syscoin")
            substituted = code_refs.resolve("Check this commit", links=f"https://github.com/syscoin/syscoin/commit/{OTHER}")
        self.assertEqual(by_text["candidates"][0]["sha"], HEAD)
        self.assertEqual(substituted["status"], "unresolved")

    def test_unavailable_explicit_ref_stays_unresolved_instead_of_falling_back(self):
        link = "https://github.com/syscoin/syscoin/pull/591"
        with patch.object(code_refs, "_api", side_effect=code_refs.ReferenceError("GitHub metadata was unavailable.")) as request:
            output = code_refs.resolve("The requested branch", links=[link])
        self.assertEqual(request.call_count, 1)
        self.assertEqual(output, {
            **output, "status": "unresolved", "candidates": [], "unresolved": [
                {"link": link, "reason": "GitHub metadata was unavailable."}
            ],
        })

    def test_unmatched_query_honestly_falls_back_to_verified_upstream_head(self):
        paths = {
            "repos/syscoin/sys-docs/pulls?state=open&per_page=25&sort=updated&direction=desc": [],
            "repos/syscoin/sys-docs": {"full_name": "syscoin/sys-docs", "default_branch": "main"},
            "repos/syscoin/sys-docs/commits/refs%2Fheads%2Fmain": {"sha": HEAD},
        }
        with patch.object(code_refs, "_api", side_effect=responds(paths)):
            output = code_refs.resolve("Check the formatting near https://docs.syscoin.org/sample", repo_hint="sys-docs")
        self.assertEqual(output["status"], "resolved")
        self.assertEqual(output["candidates"][0]["kind"], "default-branch")
        self.assertEqual(output["candidates"][0]["pinned_url"], "https://github.com/syscoin/sys-docs/tree/" + HEAD)

    def test_transport_exact_host_get_without_tokens_and_rejects_untrusted_input(self):
        response = io.BytesIO(json.dumps({"sha": HEAD}).encode())
        with patch.object(code_refs, "build_opener") as backend:
            backend.return_value.open.return_value = response
            got = code_refs.resolve("A source", links=f"https://github.com/syscoin/syscoin/commit/{HEAD}")
        req = backend.return_value.open.call_args.args[0]
        self.assertTrue(got["candidates"])
        self.assertEqual(req.full_url, f"https://api.github.com/repos/syscoin/syscoin/commits/{HEAD}")
        self.assertEqual(req.get_method(), "GET")
        self.assertNotIn("Authorization", req.headers)
        with patch.object(code_refs, "_api") as api:
            result = code_refs.resolve("Untrusted refs", links=[
                "https://github.com.evil.test/syscoin/syscoin/pull/9",
                "https://evil.test@github.com/syscoin/syscoin/pull/9",
                "https://github.com/syscoin/unlisted/pull/9",
                "https://github.com/syscoin/syscoin/blob/%2e%2e/src/file",
            ])
        self.assertEqual(len(result["unresolved"]), 4)
        api.assert_not_called()


if __name__ == "__main__":
    unittest.main()
