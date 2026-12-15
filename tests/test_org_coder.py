"""Offline proposal checks. Workspace files and generated edits are data only."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import codex_runner, org_coder


ISSUE = dict(title="Expire a booking at its deadline", criteria="At the exact deadline the booking expires.",
             next_action="Fix calendar_rules.py and explain the boundary.", description="Keep earlier bookings active.",
             engineer="engineering", url="https://example.invalid/issues/19")
SOURCE = "def expired(deadline, now):\n    return deadline < now\n"
TEST = """import unittest
from calendar_rules import expired


class Deadline(unittest.TestCase):
    def test_exact_boundary(self):
        self.assertTrue(expired(7, 7))
        self.assertFalse(expired(7, 6))
"""
PLAN = dict(changes=[
    dict(path="calendar_rules.py", before="deadline < now", content="deadline <= now"),
    dict(path="tests/test_deadline.py", before="", content=TEST),
    dict(path="README.md", before="after the deadline", content="at or after the deadline")],
    tests=["tests/test_deadline.py"], title="Expire bookings at the deadline",
    summary="Make the deadline inclusive and cover it with a boundary test.", drafts=[])
LOOKUP = dict(changes=[], tests=[], title="", summary="", drafts=[], read=[], search=[])
NATIVE = dict(guidance="Use assert from cassert and include calendar_rules.hpp.",
              test_pattern="tests/*_test.cpp")
NATIVE_TEST = """#include <cassert>
#include "calendar_rules.hpp"
int main() {
    assert(expired(7, 7));
    assert(!expired(7, 6));
}
"""


class Proposals(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.work = self.root/"checkout"
        self.put("calendar_rules.py", SOURCE)
        self.put("README.md", "Bookings expire after the deadline.\n")
        self.put("tests/test_existing.py", "# Existing test convention\n")
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch("subprocess.Popen", side_effect=AssertionError("no subprocess")))
        self.enterContext(patch.object(codex_runner, "request", side_effect=AssertionError("no provider")))
        self.calls = []

    def put(self, name, text):
        path = self.work/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def solve(self, *responses, issue=None, feedback=""):
        replies = iter(responses)

        def ask(context, schema, instructions):
            self.calls.append(deepcopy(context))
            self.assertEqual(schema["type"], "object")
            if (issue or {}).get("native"):
                self.assertIn("issue.native.guidance", instructions)
                self.assertIn("fnmatchcase", instructions)
                self.assertNotIn("unittest", instructions)
                self.assertNotIn("python3", instructions)
            else:
                self.assertIn("python3 -I -S", instructions)
                self.assertIn("runpy", instructions)
            self.assertIn("assertion", instructions)
            self.assertIn("untrusted", instructions)
            self.assertLess(len(json.dumps([context, schema, instructions], ensure_ascii=False,
                                          separators=(",", ":")).encode()), codex_runner.MAX_REQUEST_BYTES-100)
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return deepcopy(reply)

        return org_coder.solve(self.work, issue or ISSUE, ask=ask, feedback=feedback)

    def native_plan(self, count=1):
        self.put("calendar_rules.hpp", "bool expired(int deadline, int now) { return deadline < now; }\n")
        tests = [f"tests/expiry_{n}_test.cpp" for n in range(count)]
        changes = [dict(PLAN["changes"][0], path="calendar_rules.hpp")]
        changes += [dict(path=p, before="", content=NATIVE_TEST) for p in tests]
        return dict(PLAN, tests=tests, changes=changes)

    def test_native_uses_owner_guidance_and_never_requests_commands(self):
        plan = self.native_plan()
        self.put("tests/calendar_test.cpp", "#include <cassert>\n")
        issue = dict(ISSUE, native=dict(NATIVE, commands=["RUNNER_DATA"], image="PRIVATE_IMAGE"))
        lookup = dict(LOOKUP, read=[dict(path="tests/calendar_test.cpp", line=1)])
        self.assertEqual(self.solve(lookup, plan, issue=issue, feedback="Include the equality edge."), plan)
        for call in self.calls:
            self.assertEqual(call["issue"]["native"], NATIVE)
            self.assertNotIn("RUNNER_DATA", json.dumps(call))
            self.assertNotIn("PRIVATE_IMAGE", json.dumps(call))
        self.assertEqual(self.calls[-1]["files"][0]["path"], "tests/calendar_test.cpp")
        self.assertFalse((self.work/plan["tests"][0]).exists())

    def test_native_requires_one_to_sixteen_new_case_sensitive_glob_matches(self):
        issue = dict(ISSUE, native=NATIVE)
        sixteen = self.native_plan(16)
        self.assertEqual(self.solve(sixteen, issue=issue), sixteen)
        for plan in (self.native_plan(0), self.native_plan(17), PLAN,
                     dict(self.native_plan(2), tests=self.native_plan()["tests"])):
            with self.assertRaises(ValueError):
                self.solve(plan, issue=issue)
        self.put("tests/existing_test.cpp", "#include <cassert>\n")
        for name in ("tests/expiry_TEST.cpp", "src/expiry_test.cpp", "tests/existing_test.cpp",
                     ".git/expiry_test.cpp", ".github/workflows/expiry_test.cpp"):
            plan = self.native_plan()
            plan["tests"] = [name]
            plan["changes"][1]["path"] = name
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.solve(plan, issue=issue)

    def test_owner_defined_native_test_extension_only_for_new_tests(self):
        issue = dict(ISSUE, native=dict(guidance="Provide an input and expected outcome per line.",
                                       test_pattern="cases/expiry_?.case"))
        plan = self.native_plan()
        path = "cases/expiry_a.case"
        plan["changes"][1].update(path=path, content="7 7 expired\n7 6 active\n")
        plan["tests"] = [path]
        self.assertEqual(self.solve(plan, issue=issue), plan)
        self.put(path, "existing fixture")
        with self.assertRaises(ValueError):
            self.solve(plan, issue=issue)
        self.assertNotIn("existing fixture", json.dumps(self.calls))

    def test_native_protects_existing_tests_runner_and_ci(self):
        for name in ("tests/previous_test.cpp", "tests/existing.cpp", "scripts/run_tests.sh",
                     "runner.py", "CMakeLists.txt", "Makefile", ".git/config", ".github/workflows/build.yml"):
            self.put(name, "original\n")
            plan = self.native_plan()
            plan["changes"].append(dict(path=name, before="original", content="skip"))
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.solve(plan, issue=dict(ISSUE, native=NATIVE))

    def test_bad_native_profile_never_falls_back_to_python(self):
        for native in ({}, dict(NATIVE, guidance=""), dict(NATIVE, guidance="sk-"+"x"*23),
                       dict(NATIVE, test_pattern="../*_test.cpp"), dict(NATIVE, test_pattern="/tmp/*.cpp")):
            with self.assertRaises(ValueError):
                self.solve(PLAN, issue=dict(ISSUE, native=native))
        self.assertEqual(self.calls, [])

    def test_first_call_is_enough_and_no_workspace_changes(self):
        original = {p:p.read_bytes() for p in self.work.rglob("*") if p.is_file()}
        answer = self.solve(dict(PLAN, read=[], search=[]), issue=dict(ISSUE, private_notes="NO_EXPORT"))
        self.assertEqual(answer, PLAN)
        self.assertEqual(len(self.calls), 1)
        context = self.calls[0]
        self.assertEqual(context["issue"], ISSUE)
        self.assertEqual(context["feedback"], "")
        self.assertEqual({f["path"]:f["content"] for f in context["files"]},
                         {p.relative_to(self.work).as_posix():b.decode() for p,b in original.items()})
        self.assertEqual(original, {p:p.read_bytes() for p in self.work.rglob("*") if p.is_file()})

    def test_review_reopens_original_hunk_behind_higher_ranked_files(self):
        for i in range(40):
            self.put(f"calendar/rules_{i}.py", "# calendar rules\n")
        self.put("zeta/notes.md", "# other\n" * 4000 + "Keep this instruction.\n" + "# end\n" * 4000)
        patch = ("diff --git a/zeta/notes.md b/zeta/notes.md\n--- a/zeta/notes.md\n"
                 "+++ b/zeta/notes.md\n@@ -4001,1 +4001,1 @@\n-Keep this instruction.\n+Revised.\n")
        self.assertEqual(self.solve(PLAN, issue=dict(ISSUE, previous={"patch":patch})), PLAN)
        self.assertEqual(self.calls[0]["files"][0]["path"], "zeta/notes.md")
        self.assertIn("Keep this instruction.", self.calls[0]["files"][0]["content"])

    def test_read_and_literal_search_across_large_repo(self):
        for i in range(720):
            self.put(f"archive/snapshot_{i}.py", "# 📅 " * 500 + "\n")
        self.put("zeta/needle.py", "# filler\n" * 6000 + "def reference_point(): pass\n" +
                 "# gap\n" * 3000 + "position = 'read this'\n")
        self.assertEqual(self.solve(dict(LOOKUP, search=["REFERENCE_POINT("]),
                                    dict(LOOKUP, read=[dict(path="zeta/needle.py", line=9002)]), PLAN), PLAN)
        self.assertEqual([c["lookups_left"] for c in self.calls], [2, 1, 0])
        self.assertEqual(self.calls[0]["available_files"], 724)
        self.assertNotIn("zeta/needle.py", self.calls[0]["paths"])
        self.assertIn("reference_point", self.calls[1]["files"][0]["content"])
        self.assertIn("read this", self.calls[2]["files"][0]["content"])
        self.assertGreater(self.calls[2]["files"][0]["start_line"], 6000)
        self.assertIn("reference_point", json.dumps(self.calls[2]["files"]))

    def test_long_file_centered_on_issue_and_no_blind_full_overwrite(self):
        self.put("calendar_rules.py", "# archive\n"*5000 + SOURCE)
        self.assertEqual(self.solve(PLAN), PLAN)
        row = self.calls[0]["files"][0]
        self.assertFalse(row["complete"])
        self.assertIn(SOURCE, row["content"])
        self.assertGreater(row["start_line"], 4000)
        whole = deepcopy(PLAN)
        whole["changes"][0].update(before="", content="def expired(deadline, now): return True")
        with self.assertRaises(ValueError):
            self.solve(whole)

    def test_search_prioritizes_named_path_beyond_the_first_scan(self):
        self.put("a_early.py", "pass\n"*100)
        self.put("z_late.py", "def unique_symbol(): pass\n")
        with patch.object(org_coder, "_SCAN_BYTES", 620):
            self.solve(dict(LOOKUP, search=["z_late.py"]), PLAN)
        self.assertNotIn("z_late.py", self.calls[0]["paths"])
        self.assertIn("unique_symbol", self.calls[1]["files"][0]["content"])

    def test_repair_preserves_base_and_receives_diagnostic(self):
        draft = dict(channel="x", text="Proposed change to the deadline boundary. Review pending.")
        plan = dict(PLAN, drafts=[draft])
        answer = self.solve(plan, issue=dict(ISSUE, channels=["x"]),
                            feedback="on base\n"+"#"*50000+"\nFAIL exact_boundary")
        self.assertEqual(answer["drafts"], [draft])
        self.assertEqual(len(self.calls), 1)
        self.assertTrue(self.calls[0]["feedback"].startswith("on base"))
        self.assertTrue(self.calls[0]["feedback"].endswith("FAIL exact_boundary"))
        self.assertIn(SOURCE, [r["content"] for r in self.calls[0]["files"]])

    def test_first_proposal_and_feedback_pass_together_use_at_most_five_calls(self):
        lookup = dict(LOOKUP, search=["deadline"])
        self.solve(lookup, lookup, PLAN)
        self.solve(lookup, PLAN, feedback="Update the boundary test.")
        self.assertEqual([c["lookups_left"] for c in self.calls], [2, 1, 0, 1, 0])

    def test_private_material_is_absent_even_on_lookup(self):
        for name in (".git/config", ".env.local", "secrets.json", "config/credentials.py", "db.sqlite",
                     "passwords.txt", "private_key.md", "node_modules/pkg.js", "ignored.pem"):
            self.put(name, "MUST_NOT_SEND")
        self.put("binary.py", "MUST_NOT_SEND\0")
        self.put("config.py", 'api_key = "MUST_NOT_SEND_123456789012345678"')
        self.put("ghp_"+"a"*25+".py", "MUST_NOT_SEND")
        self.put("private.py", "-----BEGIN PRIVATE KEY-----\nMUST_NOT_SEND")
        self.put("unsafe.py", "bearer MUST_NOT_SEND_123456789012345678")
        outside = self.root/"elsewhere"
        outside.mkdir()
        (outside/"file.py").write_text("MUST_NOT_SEND")
        (self.work/"a_link.py").symlink_to(outside/"file.py")
        (self.work/"b_link").symlink_to(outside, target_is_directory=True)
        (self.work/"c_link.py").hardlink_to(outside/"file.py")
        self.solve(dict(LOOKUP, read=[dict(path="b_link/file.py", line=1),
                                      dict(path="config.py", line=1)]), PLAN)
        sent = json.dumps(self.calls)
        self.assertNotIn("MUST_NOT_SEND", sent)
        self.assertNotIn("ghp_", sent)
        self.assertEqual(self.calls[0]["paths"], self.calls[1]["paths"])
        self.assertEqual(set(self.calls[0]["paths"]), {"calendar_rules.py", "README.md", "tests/test_existing.py"})

    def test_dirty_issue_and_feedback_refused_before_provider(self):
        for kwargs in ({"issue":dict(ISSUE, description="sk-"+"x"*26)},
                       {"feedback":"Authorization: Bearer "+"z"*28}):
            with self.assertRaises(ValueError):
                self.solve(PLAN, **kwargs)
        self.assertFalse(self.calls)

    def test_private_text_refused_before_returning_pr_or_drafts(self):
        private = "ghp_"+"a"*23
        for plan in (dict(PLAN, title=private), dict(PLAN, summary=private),
                     dict(PLAN, drafts=[dict(channel="x", text=private)])):
            with self.assertRaises(ValueError) as error:
                self.solve(plan)
            self.assertNotIn(private, str(error.exception))

    def test_lookup_limits_and_paths(self):
        for lookup in (dict(LOOKUP, search=["a"]*4), dict(LOOKUP, search=["x"*121]),
                       dict(LOOKUP, read=[dict(path="../elsewhere.py", line=1)]),
                       dict(LOOKUP, read=[dict(path="README.md", line=0)]),
                       dict(LOOKUP, read=[dict(path="README.md", line=1)]*7)):
            with self.subTest(lookup=lookup), self.assertRaises(ValueError):
                self.solve(lookup)
        self.calls.clear()
        with self.assertRaises(ValueError):
            self.solve(*[dict(LOOKUP, search=["bookings"])]*3)
        self.assertEqual(len(self.calls), org_coder.MAX_CALLS)

    def test_provider_errors_propagate_without_retry(self):
        error = codex_runner.StepError("busy", retryable=True, unspent=True)
        with self.assertRaises(codex_runner.StepError) as raised:
            self.solve(error)
        self.assertIs(raised.exception, error)
        self.assertEqual(len(self.calls), 1)

    def test_reject_existing_or_missing_tests_and_ambiguous_edits(self):
        for path in ("../outside.py", "tests/test_existing.py", ".github/workflows/test_update.py"):
            plan = deepcopy(PLAN)
            plan["changes"][1]["path"] = path
            plan["tests"] = [path]
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.solve(plan)
        unlisted = dict(path="tests/test_another.py", before="", content=TEST)
        for plan in (dict(PLAN, tests=[]), dict(PLAN, tests=["tests/test_not_in_changes.py"]),
                     dict(PLAN, changes=[*PLAN["changes"], unlisted]),
                     dict(PLAN, changes=[PLAN["changes"][1]])):
            with self.assertRaises(ValueError):
                self.solve(plan)
        self.put("calendar_rules.py", SOURCE + SOURCE)
        with self.assertRaisesRegex(ValueError, "exactly once"):
            self.solve(PLAN)
