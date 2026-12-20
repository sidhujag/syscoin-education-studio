"""The local Apps preflight validates only a proposed file."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
import subprocess
import tempfile
from unittest import TestCase
from unittest.mock import patch

from scripts import check_apps
from studio import app_mcp, app_native, org_apps


class CheckApps(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "HIDDEN-file"
        self.record = dict(id="HIDDEN-app", name="HIDDEN-title", description="HIDDEN-public",
                           provider="HIDDEN-service", revision="1", server={"command": ["HIDDEN-program"]},
                           access={"agent:" + "a" * 64: dict(invoke=["HIDDEN-op"])})
        self.enterContext(patch.object(subprocess, "Popen", side_effect=AssertionError("Process started")))
        self.enterContext(patch.object(app_mcp, "discovery", side_effect=AssertionError("Provider contacted")))
        self.enterContext(patch.object(app_mcp, "invoke", side_effect=AssertionError("Tool invoked")))

    def check(self, data, expected, code=1):
        if data is not None:
            self.path.write_text(data if isinstance(data, str) else json.dumps({"installations": data}))
        before = {p: p.read_bytes() for p in self.path.parent.iterdir()}
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            actual = check_apps.main([str(self.path)])
        self.assertEqual(actual, code)
        text = err.getvalue() if code else out.getvalue()
        self.assertEqual((out if code else err).getvalue(), "")
        self.assertNotIn("HIDDEN", text)
        self.assertNotIn("a" * 64, text)
        self.assertIn(expected, text)
        self.assertEqual(before, {p: p.read_bytes() for p in self.path.parent.iterdir()})

    def test_existing_and_curated_without_a_provider_or_local_credential(self):
        remote = dict(self.record, id="desk", managed=True, coordinator=True, access={},
                      server=dict(url="https://HIDDEN.invalid/mcp", token_env="HIDDEN_UNSET",
                                  resources={"notes": "notes://HIDDEN/guide"}))
        self.check([self.record, remote], "Installations 2, managed 1", 0)
        self.check([], "Installations 0", 0)

    def test_rejected_grant_points_to_the_entry_without_naming_the_principal(self):
        second = dict(self.record, id="second", access={"owner": {}, "agent:" + "a" * 64:
                      dict(invoke=["stock"], present=["HIDDEN-op"])})
        self.check([self.record, second], "installations[1].access[1].present")
        self.assertTrue(org_apps.Hub(self.path).read().unavailable)
        self.check([dict(second, access={"HIDDEN-owner": {}})], "access[0]")

    def test_bad_fields_and_builtin_collisions(self):
        self.check([dict(self.record, name="")], "installations[0].name")
        self.check([dict(self.record, coordinator=True)], "managed")
        self.check([dict(self.record, id=app_native.registry()[0].id)], "built-in")
        self.check([self.record, self.record], "installations[1].id")
        self.check([dict(self.record, server={"resources": {"notes": "notes://HIDDEN/{id}"}})], ".resources")

    def test_transport_shape_does_not_attempt_a_connection(self):
        for server, field in [({"command": ["HIDDEN", 42]}, "command"),
                              ({"url": "https://HIDDEN:bad-port"}, "url"),
                              ({"url": "https://HIDDEN.invalid/mcp\n"}, "url"),
                              ({"url": "https://HID\tDEN.invalid/mcp"}, "url"),
                              ({"url": " https://HIDDEN.invalid"}, "url"),
                              ({"url": "https://HIDDEN.invalid/a path"}, "url"),
                              ({"url": "https://HIDDEN@host/mcp"}, "url"),
                              ({"url": "http://HIDDEN.invalid/mcp"}, "url"),
                              ({"url": "https://HIDDEN.invalid", "token_env": ""}, "token_env"),
                              ({"url": "HIDDEN", "command": ["HIDDEN"]}, "one transport")]:
            with self.subTest(field=field):
                self.check([dict(self.record, server=server)], field)

    def test_file_errors_do_not_print_paths_or_raw_json(self):
        self.check(None, "readable file")
        self.check('{"HIDDEN":\n}', "line 2, column 1")
        self.check('{"HIDDEN":[],"HIDDEN":[]}', "repeated keys")
        self.check('{"HIDDEN":[]}', "installations array")

    def test_each_entry_is_checked_once_and_stops_on_first_bad_grant(self):
        valid = [self.record, dict(self.record, id="second"), dict(self.record, id="third")]
        for index in (None, 0, 1, 2):
            rows = valid.copy()
            if index is not None:
                rows[index] = dict(rows[index], access={"owner": {"present": ["HIDDEN-op"]}})
            with self.subTest(index=index), patch.object(json, "load", wraps=json.load) as load, \
                    patch.object(org_apps.Installation, "configured", wraps=org_apps.Installation.configured) as parse:
                if index is None:
                    self.check(rows, "Installations 3", 0)
                else:
                    self.check(rows, f"installations[{index}].access[0].present")
                self.assertEqual(load.call_count, 1)
                self.assertEqual(parse.call_count, len(rows) if index is None else index + 1)

    def test_current_file_replaces_cached_directory_without_diagnostics_or_stale_access(self):
        hub = org_apps.Hub(self.path)

        def replace(first):
            staged = self.path.with_suffix(".new")
            staged.write_text(json.dumps({"installations": [first, dict(self.record, id="second")]}))
            staged.replace(self.path)
            return hub.read()

        with patch.object(hub, "parse", wraps=hub.parse) as parse:
            old = replace(self.record)
            self.assertEqual(len(old.items), 2)
            self.assertEqual(hub.read().items, old.items)
            self.assertEqual(parse.call_count, 1)
            bad = replace(dict(self.record, name=""))
            self.assertTrue(bad.unavailable)
            self.assertEqual((bad.items, bad.visible), ({}, {}))
            self.check(None, "installations[0].name")
            updated = replace(dict(self.record, revision="2"))
            self.assertFalse(updated.unavailable)
            self.assertNotEqual(updated.items, old.items)
            self.assertEqual(updated.visible, old.visible)
            self.assertEqual(parse.call_count, 3)

    def test_endpoint_checks_do_not_change_runtime_directory_admission(self):
        for server in ({"command": []}, {"command": [""]}, {"command": ["a", "HIDDEN\0"]},
                       {"url": "https://[HIDDEN]"}, {"url": {}}, {"url": 42},
                       {"url": "https://desk.invalid", "token_env": "HIDDEN=bad"}):
            self.check([dict(self.record, server=server)], "installations[0].server")
            self.assertFalse(org_apps.Hub(self.path).read().unavailable)

    def test_unexpected_errors_are_not_displayed(self):
        with patch.object(org_apps.Installation, "configured", side_effect=ValueError("HIDDEN")):
            self.check([self.record], "Check file encoding")
