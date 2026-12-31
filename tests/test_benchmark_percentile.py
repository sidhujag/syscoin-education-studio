"""Pure timing report arithmetic; never imports or runs a benchmark."""
import ast
from fractions import Fraction
from math import ceil
from pathlib import Path
import statistics
import unittest


def shared_stats():
    path = Path(__file__).resolve().parents[1] / "scripts" / "bench_native_shared.py"
    module = ast.parse(path.read_text())
    function = next(node for node in module.body if isinstance(node, ast.FunctionDef) and node.name == "stats")
    scope = {"statistics": statistics}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"), scope)
    return scope["stats"]


class BenchmarkPercentile(unittest.TestCase):
    def test_shared_p95_uses_nearest_rank(self):
        stats = shared_stats()
        for n in range(1, 101):
            with self.subTest(n=n):
                # Use distinct, reversed timings so the rank is observable.
                samples = [i / 1000 for i in range(n, 0, -1)]
                result = stats(samples)
                self.assertEqual(result["p95_ms"], ceil(Fraction(95, 100) * n))
                self.assertEqual(result["median_ms"], (n + 1) / 2)
                self.assertEqual(result["n"], n)

    def test_ties_and_singleton(self):
        stats = shared_stats()
        self.assertEqual(stats([.001] * 19 + [.1])["p95_ms"], 1)
        self.assertEqual(stats([.007])["p95_ms"], 7)


if __name__ == "__main__":
    unittest.main()
