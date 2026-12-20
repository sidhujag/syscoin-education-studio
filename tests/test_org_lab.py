"""Offline examples and resource boundaries for the Studio analysis language."""
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import mock_open, patch

from studio import org_lab


class LabTestCase(unittest.TestCase):
    def result(self, source, data=None):
        answer = org_lab.run(source, data)
        self.assertEqual(set(answer), {"ok", "output"})
        self.assertIs(answer["ok"], True, answer)
        self.assertLessEqual(len(answer["output"]), 3000)
        return json.loads(answer["output"])

    def rejected(self, source, data=None, expected=None):
        answer = org_lab.run(source, data)
        self.assertEqual(set(answer), {"ok", "output"})
        self.assertIs(answer["ok"], False, answer)
        self.assertIsInstance(answer["output"], str)
        self.assertTrue(0 < len(answer["output"]) <= 3000)
        if expected:
            self.assertIn(expected, answer["output"])


@unittest.skipUnless(sys.platform in ("darwin", "linux"), "requires a supported child runtime")
class TestAnalysis(LabTestCase):
    def test_zero_denominator_reports_the_reason_without_echoing_the_data(self):
        reply = org_lab.run("return data['amount'] / data['count']", {"amount":7654321,"count":0})
        self.assertFalse(reply["ok"])
        self.assertIn("Division by zero",reply["output"])
        self.assertNotIn("7654321",reply["output"])

    def test_prompt_example_is_runnable_and_parsed_only_in_child(self):
        source = org_lab.LANGUAGE.split("Example:\n")[-1]
        data = {"items": [{"name": "Core", "height": 40}, {"name": "測試", "height": 42}]}
        with patch.object(org_lab.ast, "parse", side_effect=AssertionError("parent parsed program")):
            result = self.result(source, data)
        self.assertEqual(result, {"labels": ["Core", "測試"], "values": [40, 42]})

    def test_analysis_and_conditions(self):
        source = """rows = data['items']
values = [r['height'] - r['previous'] for r in rows if r['ok'] and r['previous'] is not None]
return {'mean': round(sum(values)/len(values), 2) if values else None,
        'deltas': sorted(values)[::-1], 'progress': any(x > 0 for x in values)}"""
        rows = [{"height": 20, "previous": 18, "ok": True},
                {"height": 10, "previous": 60, "ok": False},
                {"height": 25, "previous": None, "ok": True},
                {"height": 9, "previous": 6, "ok": True}]
        self.assertEqual(self.result(source, {"items": rows}),
                         {"mean": 2.5, "deltas": [3, 2], "progress": True})
        self.assertEqual(self.result(source, {"items": []}),
                         {"mean": None, "deltas": [], "progress": False})

    def test_bounded_transform_and_local_scope(self):
        source = """n = 10
cubes = [n ** 3 for n in range(1, 6, 2)]
return [n, cubes, min(cubes), max(cubes), abs(-3), int('7'), float('2.5'), 'x' + str(n),
        all(0 < x <= 125 for x in cubes), 27 in cubes, 25 // 7, 25 % 7]"""
        self.assertEqual(self.result(source),
                         [10, [1, 27, 125], 1, 125, 3, 7, 2.5, "x10", True, True, 3, 4])

    def test_group_totals_for_a_chart(self):
        source = """labels = sorted(data['groups'])
totals = [sum(r['count'] for r in data['rows'] if r['group'] == key) for key in labels]
return {'labels': labels, 'values': totals}"""
        data = {"groups": ["Engineering", "Design", "Research"],
                "rows": [{"group": "Design", "count": 4}, {"group": "Engineering", "count": 3},
                         {"group": "Design", "count": 1}]}
        self.assertEqual(self.result(source, data),
                         {"labels": ["Design", "Engineering", "Research"], "values": [5, 3, 0]})

    def test_reject_unavailable_syntax_and_bad_calculations(self):
        cases = ["return [", "x = 1", "return", "for i in data:\n    pass\nreturn 1",
                 "return data.values()", "return mean([1, 2])", "return data['missing']",
                 "return 1 / 0", "return 1e309", "return 3 ** 17", "return 'a' * 100",
                 "return sum([1, [2]])", "return 0x1" + "0" * 64, r"return '\ud800'"]
        for source in cases:
            with self.subTest(source=source):
                self.rejected(source, {})

    def test_exact_source_and_utf8_input_limits(self):
        self.assertEqual(self.result("return 2".ljust(9000)), 2)
        self.rejected("return 2".ljust(9001), expected="9000")
        self.assertEqual(self.result("return len(data)", "é" * 16383), 16383)
        self.rejected("return len(data)", "é" * 16384, "32 KiB")

    def test_large_result_rejected_instead_of_truncated(self):
        self.assertEqual(self.result("return data", "🌱" * 2998), "🌱" * 2998)
        self.rejected("return data", "a" * 2999, "3000")
        self.rejected("return [data for n in range(1000)]", "x" * 1000, "3000")

    def test_work_and_collection_limits(self):
        self.rejected("return [[v for v in range(500)] for n in range(500)]", expected="work limit")
        self.rejected("return len(range(20000))", expected="16384")
        self.rejected("return [" + "0," * 2000 + "]", expected="smaller program")

    def test_peak_memory_check(self):
        with patch("resource.getrusage") as usage:
            usage.return_value.ru_maxrss = org_lab._MEMORY + 1
            with self.assertRaisesRegex(org_lab._Invalid, "memory limit"):
                org_lab._check_memory()

    def test_linux_worker_peak_requires_a_hard_limit_and_current_process_evidence(self):
        memory = org_lab._MEMORY
        with (patch.object(sys, "platform", "linux"), patch("resource.getrusage") as usage,
              patch("resource.getrlimit", return_value=(memory, memory)) as limits):
            usage.return_value.ru_maxrss = 2 * memory // 1024
            with patch("builtins.open", mock_open(read_data=b"VmRSS: 4096 kB\nVmHWM: 8192 kB\n")):
                org_lab._check_memory()
                limits.return_value = (memory, memory * 2)
                with self.assertRaises(org_lab._Invalid):
                    org_lab._check_memory()
            limits.return_value = (memory, memory)
            for status in (b"VmHWM: 131073 kB", b"VmRSS: 8 kB", b"VmHWM: ?", b"VmHWM: 8 MB"):
                with self.subTest(status=status), patch("builtins.open", mock_open(read_data=status)):
                    with self.assertRaises(org_lab._Invalid):
                        org_lab._check_memory()
            with patch("builtins.open", side_effect=OSError), self.assertRaises(org_lab._Invalid):
                org_lab._check_memory()


class TestChildProtocol(LabTestCase):
    def test_invalid_requests_do_not_spawn(self):
        loop = []
        loop.append(loop)
        with patch.object(subprocess, "run") as launch:
            for source in ("", "  ", None, " " * 9001):
                self.rejected(source)
            for data in (loop, [float("inf")], {1: "name"}, 2 ** 256, b"text", "x" * 32769):
                self.rejected("return 1", data)
            launch.assert_not_called()

    def test_unavailable_runtime(self):
        with patch.object(sys, "platform", "unsupported"):
            self.rejected("return 1", expected="unavailable")
        with patch.object(sys, "executable", ""):
            self.rejected("return 1", expected="unavailable")
        with patch.object(subprocess, "run", side_effect=FileNotFoundError()):
            self.rejected("return 1", expected="unavailable")

    @unittest.skipUnless(sys.platform in ("darwin", "linux"), "requires a supported child runtime")
    def test_expired_worker_is_reported_and_cleaned_up(self):
        with patch.object(subprocess, "run", side_effect=subprocess.TimeoutExpired("worker", 2)) as launch:
            self.rejected("return 42", expected="timed out")
        args, options = launch.call_args
        self.assertEqual(args[0], [sys.executable, "-I", "-S", "-B", os.path.abspath(org_lab.__file__)])
        self.assertEqual(options["env"], {})
        self.assertTrue(options["close_fds"])
        self.assertFalse(options.get("shell"))
        self.assertFalse(os.path.exists(options["cwd"]))
        self.assertEqual(json.loads(options["input"]), ["return 42", None])
        self.assertLessEqual(options["timeout"], 2)

    @unittest.skipUnless(sys.platform in ("darwin", "linux"), "requires a supported child runtime")
    def test_failed_or_malformed_worker_is_not_success(self):
        for code, payload in ((-1, b""), (1, b""), (0, b"[]"), (0, b"not JSON"),
                              (0, b" " * 17000), (0, b'{"ok":1,"output":"1"}'),
                              (0, b'{"ok":true,"output":"[1,"}'),
                              (0, json.dumps({"ok": True, "output": "1" * 3001}).encode())):
            with self.subTest(code=code, size=len(payload)):
                with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], code, payload)):
                    self.rejected("return 1")


if __name__ == "__main__":
    unittest.main()
