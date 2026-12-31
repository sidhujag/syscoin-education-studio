"""Exercise the exact server-label validator without loading service modules."""
import ast
from pathlib import Path
import re
from unittest import TestCase


def label_validator():
    path = Path(__file__).resolve().parents[1] / "studio" / "cloud_servers.py"
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    (function,) = [node for node in tree.body
                   if isinstance(node, ast.FunctionDef) and node.name == "label"]
    namespace = {"re": re}
    exec(compile(ast.Module(body=[function], type_ignores=[]), str(path), "exec"),
         namespace)
    return namespace["label"]


class ServerLabelFeedback(TestCase):
    def test_neutral_recovery_guidance(self):
        label = label_validator()
        expected = ("Use 1–47 characters starting with a letter, number or underscore. "
                    "Use letters, numbers, underscores, spaces or + · ( ) / -. "
                    "Example: Shared build server.")
        for value in ("", "  ", "A" * 48, "-shared", "a@b", "a\tb", None):
            with self.subTest(value=value):
                with self.assertRaises(ValueError) as ctx:
                    label(value)
                self.assertEqual(str(ctx.exception), expected)

    def test_existing_accepted_labels_are_unchanged(self):
        label = label_validator()
        for raw, expected in (
            ("A", "A"), ("A" * 47, "A" * 47),
            (" Shared build server ", "Shared build server"),
            ("_build 2+ · (a)/b-c", "_build 2+ · (a)/b-c"),
            ("Équipe ٣", "Équipe ٣"), ("工程", "工程"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(label(raw), expected)
