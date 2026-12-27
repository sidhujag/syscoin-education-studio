"""The native demo CLIs explain prerequisites without requiring a database."""
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]


class DemoCLI(TestCase):
    def invoke(self, module, *args):
        env = dict(os.environ)
        env.pop("STUDIO_TEST_PG_URL", None)
        return subprocess.run(
            [sys.executable, "-B", "-m", module, *args],
            cwd=ROOT, env=env, capture_output=True, text=True, timeout=30,
        )

    def test_help_without_database(self):
        for module in ("scripts.peer_build", "scripts.peer_choice", "scripts.autonomous_build"):
            with self.subTest(module=module):
                result = self.invoke(module, "--help")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("usage:", result.stdout)
                self.assertNotIn("--offline", result.stdout)
                self.assertNotIn("Traceback", result.stderr)

    def test_missing_database_is_actionable_without_starting_work(self):
        with TemporaryDirectory() as root:
            trial = Path(root) / "new-trial"
            commands = (
                ("scripts.peer_build", ()),
                ("scripts.peer_choice", ("--model", "unused", "--port", "1")),
                ("scripts.autonomous_build", (str(trial),)),
            )
            for module, args in commands:
                with self.subTest(module=module):
                    result = self.invoke(module, *args)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn("STUDIO_TEST_PG_URL", result.stderr)
                    self.assertNotIn("Traceback", result.stderr)
            self.assertFalse(trial.exists())
