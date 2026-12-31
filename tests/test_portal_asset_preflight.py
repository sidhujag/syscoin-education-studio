"""Check the public packaging path preflight without running a build."""
import ast
from pathlib import Path, PurePosixPath
import stat
from types import SimpleNamespace
from unittest import TestCase

ROOT = Path(__file__).resolve().parents[1]


def source(path):
    return ast.parse((ROOT / path).read_text(encoding="utf-8"), filename=path)


def function(tree, name):
    return next(node for node in tree.body
                if isinstance(node, ast.FunctionDef) and node.name == name)


def calls(node):
    result = {}
    for call in ast.walk(node):
        if isinstance(call, ast.Call):
            result.setdefault(ast.unparse(call.func), []).append(call.lineno)
    return result


class MetadataPath:
    """Only metadata; an attempted byte read is not implemented."""
    def __init__(self, name, entries, checks):
        self.name, self.entries, self.checks = PurePosixPath(name), entries, checks

    def __truediv__(self, name):
        return MetadataPath(self.name / name, self.entries, self.checks)

    @property
    def parent(self):
        return MetadataPath(self.name.parent, self.entries, self.checks)

    def is_symlink(self):
        return self.entries.get(str(self.name), (0, 0))[0] == stat.S_IFLNK

    def lstat(self):
        self.checks.append(str(self.name))
        if str(self.name) not in self.entries:
            raise FileNotFoundError(str(self.name))
        mode, links = self.entries[str(self.name)]
        return SimpleNamespace(st_mode=mode, st_nlink=links)


def preflight(selection):
    tree = source("scripts/stage_call_assets.py")
    names = ("plain_file", "selected_names", "checked_source", "preflight")
    selected = []

    def clips(*, strict):
        selected.append(strict)
        if isinstance(selection, ValueError):
            raise selection
        return selection

    namespace = {"stat": stat, "call_assets": SimpleNamespace(clips=clips)}
    isolated = ast.Module(body=[function(tree, name) for name in names], type_ignores=[])
    exec(compile(isolated, "metadata-only-preflight", "exec"), namespace)
    return namespace["preflight"], selected


class PortalAssetPreflight(TestCase):
    def test_preflight_precedes_output_and_setup(self):
        build = calls(function(source("scripts/build_portal.py"), "build"))
        self.assertIn("stage_call_assets.preflight", build)
        first, = build["stage_call_assets.preflight"]
        for later in ("output.mkdir", "setup_org_models.main", "copy_asset",
                      "stage_call_assets.stage"):
            self.assertLess(first, min(build[later]), later)
        tree = source("scripts/stage_call_assets.py")
        pre = calls(function(tree, "preflight"))
        stage = calls(function(tree, "stage"))
        self.assertIn("selected_names", pre)
        self.assertIn("selected_names", stage)
        self.assertIn("checked_source", pre)
        self.assertLess(stage["checked_source"][0], stage["source.open"][0])

    def test_missing_or_linked_selection_fails_metadata_preflight(self):
        good = (stat.S_IFREG, 1)
        path = "portal/clips/example.webm"
        for entries in ({}, {path: (stat.S_IFLNK, 1)}, {path: (stat.S_IFREG, 2)},
                        {"portal": (stat.S_IFLNK, 1), path: good},
                        {"portal/clips": (stat.S_IFLNK, 1), path: good}):
            with self.subTest(entries=entries):
                check, selected = preflight(("example",))
                with self.assertRaisesRegex(SystemExit, "Missing or linked call asset"):
                    check(MetadataPath("portal", entries, []))
                self.assertEqual(selected, [True])

    def test_regular_empty_and_invalid_selection(self):
        checks = []
        entries = {"portal/clips/one.webm": (stat.S_IFREG, 1),
                   "portal/clips/two.webm": (stat.S_IFREG, 1)}
        portal = MetadataPath("portal", entries, checks)
        check, selected = preflight(("one", "two"))
        check(portal)
        self.assertEqual(selected, [True])
        self.assertEqual(checks, list(entries))
        checks.clear()
        check, selected = preflight(())
        check(portal)
        self.assertEqual(selected, [True])
        self.assertEqual(checks, [])
        check, selected = preflight(ValueError("Invalid selection"))
        with self.assertRaisesRegex(SystemExit, "Invalid selection"):
            check(portal)
        self.assertEqual(selected, [True])
        self.assertEqual(checks, [])
