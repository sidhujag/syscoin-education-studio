"""Exercise actual MCP transports. The HTTP peer has no network backend."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests.borrowed_fixture import setup_fixture
from studio import app_mcp, client_json, org_store


_SDK = unittest.skipUnless(find_spec("mcp") and find_spec("httpx2"), "Install the hosted MCP dependencies")
_EXAMPLE = Path(__file__).resolve().parents[1] / "ops/apps/build-status/server.py"


class WireValues(unittest.TestCase):
    def test_ambiguous_json_poisoned_before_or_after_sdk_normalization(self):
        valid = '{"result":{"price":1,"other":{"price":2}}}'
        for raw in ('{"result":{},"result":{}}',
                    '{"result":{"price":99,"price":1}}',
                    '{"result":[{"price":1,"\\u0070rice":1}]}'):
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "Repeated JSON field"):
                json.loads(raw, object_pairs_hook=client_json.unique)
            for normalize in (False, True):
                provider = app_mcp._Provider()
                # Both stdio and HTTP must reject the whole exchange even
                # if the SDK can parse and validate the surviving value.
                wire = provider.numbers
                data = json.loads(wire.normalize(raw)) if normalize else wire.decode(raw)
                with self.assertRaisesRegex(app_mcp.Rejected, "repeated JSON fields"):
                    provider.public(data)
                # A later ordinary frame cannot recover an ambiguous exchange.
                with self.assertRaises(app_mcp.Rejected):
                    provider.public(wire.decode(valid))
        provider = app_mcp._Provider()
        self.assertEqual(provider.public(provider.numbers.decode(valid)), json.loads(valid))


@_SDK
class Example(unittest.TestCase):
    def test_stdio_keeps_exact_decimal_ids_and_refuses_lossy_schema_steps(self):
        code = """
import json, sys
for line in sys.stdin:
    request = json.loads(line)
    method = request["method"]
    result = {"resultType": "complete"}
    if method == "server/discover":
        result.update(capabilities={"tools": {}}, supportedVersions=["2026-07-28"])
    elif method == "tools/list":
        result.update(cacheScope="private", ttlMs=0, tools=[
            dict(name="read", inputSchema={"type": "object"},
                 outputSchema={"type": "number", "multipleOf": "step"})])
    elif method == "tools/call":
        result.update(content=[], structuredContent="value")
    else:
        raise ValueError(method)
    raw = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result})
    print(raw.replace('"step"', sys.argv[1]).replace('"value"', sys.argv[2]), flush=True)
"""
        command = [sys.executable, "-I", "-c", code]
        for step, value in (("3", "9007199254740993.0"), ("2", "9.007199254740993e15")):
            server = {"command": [*command, step, value]}
            item, = app_mcp.discovery(server)
            calls = []
            args = (server, "read", item["version"], {})
            if step == "3":
                reply = app_mcp.invoke(*args, before_call=lambda: calls.append(1))
                self.assertEqual(reply["data"], 9007199254740993)
            else:
                self.assertRaises(app_mcp.Rejected, app_mcp.invoke, *args, before_call=lambda: calls.append(1))
            self.assertEqual(calls, [1])
        for raw in ("0.30000000000000001", '3,"multipleOf":2'):
            self.assertRaises(app_mcp.Rejected, app_mcp.discovery, {"command": [*command, raw, "0"]})
        item, = app_mcp.discovery({"command": [*command, "3", "0"]})
        calls = []
        server = {"command": [*command, '3,"multipleOf":3', "0"]}
        with self.assertRaises(app_mcp.Rejected):
            app_mcp.invoke(server, "read", item["version"], {}, before_call=lambda: calls.append(1))
        self.assertEqual(calls, [])

    def test_only_server_file_needed_across_restarts(self):
        with tempfile.TemporaryDirectory() as folder:
            script = shutil.copy(_EXAMPLE, folder)
            stdio = {"command": [sys.executable, "-I", script]}
            tool, = app_mcp.discovery(stdio)
            self.assertEqual(tool["name"], "build_status")
            self.assertEqual(tool["inputSchema"]["properties"]["days"]["enum"], [7, 30])
            self.assertIn("release_windows", tool["outputSchema"]["properties"])
            calls = []
            for days, checks in ((7, 24), (30, 96)):
                args = {"build": "735"}
                if days != 7:
                    args["days"] = days
                value = app_mcp.invoke(stdio, tool["name"], tool["version"], args,
                                       before_call=lambda: calls.append(days))
                self.assertEqual(value["summary"], f"Build 735 passed all {checks} checks in the last {days} days.")
                self.assertEqual(value["data"]["checks"], checks)
                self.assertEqual(len(value["data"]["release_windows"]), 3)
            self.assertEqual(calls, [7, 30])

    def test_process_gets_no_app_secret_and_lost_result_is_not_retried(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "calls"
            code = """
import os, sys
from mcp.server import MCPServer
server = MCPServer("Local")
@server.tool()
def read() -> str:
    with open(sys.argv[1], "a") as out:
        out.write("extra" if "TEST_APP_ACCESS" in os.environ or "STUDIO_APPS_FILE" in os.environ else "one")
    os._exit(3)
server.run()
"""
            stdio = {"command": [sys.executable, "-I", "-c", code, str(path)]}
            item, = app_mcp.discovery(stdio)
            with patch.dict(os.environ, TEST_APP_ACCESS="example-only", STUDIO_APPS_FILE="example"):
                with self.assertRaises(RuntimeError):
                    app_mcp.invoke(stdio, "read", item["version"], {},
                                   before_call=lambda: path.write_text("started:"))
            self.assertEqual(path.read_text(), "started:one")


def _tool(name, **fields):
    return dict(name=name, inputSchema={"type": "object", "properties": {"id": {"type": "integer"}},
                                        "required": ["id"], "additionalProperties": False}, **fields)


@_SDK
class Remote(unittest.TestCase):
    """Use the SDK's Streamable HTTP, including negotiation, pagination and response parsing."""

    def setUp(self):
        import httpx2

        self.peer = {"url": "https://builds.invalid/mcp", "token_env": "TEST_APP_ACCESS"}
        self.enterContext(patch.dict(os.environ, TEST_APP_ACCESS="example-only"))
        self.methods = []
        self.calls = []
        self.authorization = []
        self.starts = []
        self.pages = [[_tool("lookup")]]
        self.message = {"result": {"content": [{"type": "text", "text": "OK"}]}}
        self.legacy = False
        client = httpx2.AsyncClient
        self.enterContext(patch.object(httpx2, "AsyncClient", lambda **kw: client(
            transport=httpx2.MockTransport(self._handle), **kw)))

    def _handle(self, request):
        import httpx2

        if request.method != "POST":
            return httpx2.Response(405)
        data = json.loads(request.content)
        self.authorization.append(request.headers.get("authorization"))
        method = data["method"]
        self.methods.append(method)
        params = data.get("params", {})
        caps = {"capabilities": {"tools": {}}}
        if method == "server/discover":
            if self.legacy:
                reply = {"error": {"code": -32601, "message": "Unknown method"}}
            else:
                reply = {"result": {**caps, "supportedVersions": ["2026-07-28"]}}
        elif method == "initialize":
            reply = {"result": {**caps, "protocolVersion": "2025-11-25",
                                "serverInfo": {"name": "Older example", "version": "1"}}}
        elif method == "notifications/initialized":
            return httpx2.Response(202)
        elif method == "tools/list":
            index = int(params.get("cursor", 0))
            page = {"tools": self.pages[index]}
            if index + 1 < len(self.pages):
                page["nextCursor"] = str(index + 1)
            reply = {"result": page}
        elif method == "tools/call":
            self.calls.append((params["name"], params["arguments"], len(self.starts)))
            if callable(self.message):
                return self.message(request)
            reply = self.message
        else:
            raise AssertionError(method)
        if not self.legacy and "result" in reply:
            expiry = {"cacheScope": "private", "ttlMs": 0} if method != "tools/call" else {}
            reply = {"result": {"resultType": "complete", **expiry, **reply["result"]}}
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": data["id"], **reply})

    def _version(self):
        return app_mcp.discovery(self.peer)[-1]["version"]

    def _invoke(self, version, args=None, hook=None):
        return app_mcp.invoke(self.peer, "lookup", version, {"id": 3} if args is None else args,
                              before_call=hook or (lambda: self.starts.append("reserved")))

    def test_page_two_and_visibility_rechecked_before_dispatch(self):
        self.pages = [[_tool("internal", _meta={"ui": {"visibility": ["app"]}}),
                       _tool("reset", annotations={"destructiveHint": True}),
                       _tool("write", annotations={"readOnlyHint": False})],
                      [_tool("lookup", _meta={"ui": {"resourceUri": "ui://card", "visibility": ["model", "app"]}})]]
        item, = app_mcp.discovery(self.peer)
        self.assertEqual(set(item), {"name", "version", "title", "inputSchema", "description"})
        self.assertEqual(self._invoke(item["version"]), {"summary": "OK", "data": None})
        self.assertEqual(self.methods, ["server/discover", "tools/list", "tools/list"] * 2 + ["tools/call"])
        self.assertEqual(set(self.authorization), {"Bearer example-only"})
        self.pages[1][0]["_meta"]["ui"]["visibility"] = ["app"]
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(item["version"])
        self.assertEqual(self.calls, [("lookup", {"id": 3}, 1)])
        self.assertEqual(len(self.starts), 1)

    def test_handshake_and_unauthenticated_server(self):
        self.legacy = True
        self.peer.pop("token_env")
        self.assertEqual(self._invoke(self._version())["summary"], "OK")
        self.assertEqual(set(self.authorization), {None})
        self.assertEqual(self.methods.count("initialize"), 2)
        self.assertEqual(len(self.calls), 1)

    def test_credentials_and_target_require_trusted_configuration(self):
        os.environ.pop("TEST_APP_UNUSED", None)
        for server in ({"url": "http://builds.invalid/mcp"}, {"url": self.peer["url"], "command": ["invalid"]},
                       {"url": self.peer["url"], "token_env": "TEST_APP_UNUSED"}):
            with self.subTest(server=server), self.assertRaises(app_mcp.Rejected):
                app_mcp.discovery(server)
        self.assertFalse(self.methods)

    def test_duplicate_or_changed_contract(self):
        version = self._version()
        self.pages[0][0]["inputSchema"]["properties"]["id"]["minimum"] = 1
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(version)
        self.pages.append([_tool("lookup")])
        with self.assertRaises(app_mcp.Rejected):
            app_mcp.discovery(self.peer)
        self.assertFalse(self.calls or self.starts)

    def test_inputs_checked_locally_before_reservation(self):
        version = self._version()
        for args in ({}, {"id": "3"}, {"id": True}, {"id": 3, "chat": "private"}, {"id": float("nan")}):
            with self.subTest(args=args), self.assertRaises(app_mcp.Rejected):
                self._invoke(version, args)
        schema = self.pages[0][0]["inputSchema"]
        schema["properties"]["id"] = {"$ref": "https://outside.invalid/schema"}
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(self._version())
        self.assertFalse(self.calls or self.starts)
        schema["properties"]["id"] = {"$ref": "#/$defs/key"}
        schema["$defs"] = {"key": {"type": "integer"}}
        self.assertEqual(self._invoke(self._version())["summary"], "OK")

    def test_composed_modern_inputs_remain_available_to_exact_sdk(self):
        for shape in ("root allOf", "root ref", "root anyOf", "root oneOf", "root nested ref", "root dynamic ref",
                      "root conditional", "root dependent schema", "root dependent required", "root legacy dependency", "draft03 dependency", "root negation",
                      "field allOf", "field ref", "field nested allOf", "field nested ref", "field nested dynamic ref", "field recursive ref"):
            with self.subTest(shape=shape):
                schema = {"type": "object", "properties": {"stage": {"type": "string", "enum": ["Test", "Release"]}}}
                build = {"type": "string", "enum": ["735"]}
                required = {"type": "object", "properties": {"build": build}, "required": ["build"]}
                if shape == "root allOf":
                    schema["allOf"] = [required]
                elif shape == "root ref":
                    schema.update({"$defs": {"build": required}, "$ref": "#/$defs/build"})
                elif shape in ("root anyOf", "root oneOf"):
                    schema[shape.split()[1]] = [required, {"type": "object", "properties": {"commit": {"type": "string"}}, "required": ["commit"]}]
                elif shape == "root nested ref":
                    schema.update({"$defs": {"build": required}, "anyOf": [{"oneOf": [{"$ref": "#/$defs/build"}]}]})
                elif shape == "root dynamic ref":
                    schema.update({"$schema": "https://json-schema.org/draft/2020-12/schema",
                                   "$defs": {"build": {"$dynamicAnchor": "build", **required}}, "$dynamicRef": "#build"})
                elif shape == "root conditional":
                    schema.update({"if": {"properties": {"stage": {"const": "Test"}}, "required": ["stage"]}, "then": required})
                elif shape == "root dependent schema":
                    schema["dependentSchemas"] = {"stage": required}
                elif shape == "root dependent required":
                    schema["dependentRequired"] = {"stage": ["build"]}
                elif shape == "root legacy dependency":
                    schema.update({"$schema": "http://json-schema.org/draft-07/schema#", "dependencies": {"stage": required}})
                elif shape == "draft03 dependency":
                    schema.update({"$schema": "http://json-schema.org/draft-03/schema", "dependencies": {
                        "stage": {"type": "object", "properties": {"build": {**build, "required": True}}}}})
                elif shape == "root negation":
                    schema["not"] = {"not": {"required": ["build"]}}
                else:
                    schema["required"] = ["build"]
                    field = schema["properties"]["build"] = {"type": "string"}
                    if shape == "field allOf":
                        field["allOf"] = [build]
                    elif shape == "field nested allOf":
                        field["anyOf"] = [{"allOf": [build]}, {"allOf": [{"enum": ["736"]}]}]
                    elif shape == "field nested ref":
                        schema["$defs"] = {"build": build}
                        field["oneOf"] = [{"type": "null"}, {"$ref": "#/$defs/build"}]
                    elif shape == "field nested dynamic ref":
                        schema.update({"$schema": "https://json-schema.org/draft/2020-12/schema",
                                       "$defs": {"build": {"$dynamicAnchor": "build", **build}}})
                        field["oneOf"] = [{"type": "null"}, {"$dynamicRef": "#build"}]
                    elif shape == "field recursive ref":
                        schema.update({"$schema": "https://json-schema.org/draft/2019-09/schema", "$recursiveAnchor": True})
                        field["anyOf"] = [build, {"$recursiveRef": "#"}]
                    else:
                        schema["$defs"] = {"build": build}
                        field["$ref"] = "#/$defs/build"
                self.pages[0][0]["inputSchema"] = schema
                version = self._version()
                prior = len(self.calls), len(self.starts)
                invalid = [{"stage": "Test"}]
                if shape not in ("root conditional", "root dependent schema", "root dependent required", "root legacy dependency", "draft03 dependency"):
                    invalid.append({})
                if shape not in ("root dependent required", "root negation"):
                    invalid.append({"build": "other", "stage": "Test"})
                for args in invalid:
                    with self.assertRaises(app_mcp.Rejected):
                        self._invoke(version, args)
                self.assertEqual((len(self.calls), len(self.starts)), prior)
                wanted = {"build": "735", "stage": "Test"}
                self.assertEqual(self._invoke(version, wanted)["summary"], "OK")
                self.assertEqual(self.calls[-1], ("lookup", wanted, prior[0] + 1))
                if shape in ("root anyOf", "root oneOf"):
                    other = {"commit": "abc", "stage": "Test"}
                    self.assertEqual(self._invoke(version, other)["summary"], "OK")
                    self.assertEqual(self.calls[-1], ("lookup", other, prior[0] + 2))
                if shape == "field nested allOf":
                    other = {"build": "736", "stage": "Test"}
                    self.assertEqual(self._invoke(version, other)["summary"], "OK")
                    self.assertEqual(self.calls[-1], ("lookup", other, prior[0] + 2))

    def test_named_object_beyond_browser_editor_remains_available_to_exact_sdk(self):
        for shape in ("property names", "overlapping patterns", "enum", "const", "draft03 enum", "draft03 patterns"):
            with self.subTest(shape=shape):
                schema = {"type": "object", "properties": {"stage": {"type": "string", "enum": ["Test", "Release"]}}}
                if shape == "property names":
                    schema.update({"minProperties": 1, "propertyNames": {"pattern": "^build$"}})
                elif shape == "overlapping patterns":
                    schema.update({"minProperties": 1, "patternProperties": {
                        "^stage$": {"type": "integer"}, "^build$": {"type": "string"}}})
                elif shape in ("enum", "const", "draft03 enum"):
                    key = "const" if shape == "const" else "enum"
                    schema[key] = {"build": "735"} if key == "const" else [{"build": "735"}]
                    if shape == "draft03 enum":
                        schema["$schema"] = "http://json-schema.org/draft-03/schema"
                else:
                    schema.update({"$schema": "http://json-schema.org/draft-03/schema",
                                   "patternProperties": {"^stage$": {"enum": ["Other"]}}})
                self.pages[0][0]["inputSchema"] = schema
                version = self._version()
                prior = len(self.calls), len(self.starts)
                invalid = [{"stage": "Test"}, {"stage": "Release"}]
                if shape != "draft03 patterns":
                    invalid.append({})
                for args in invalid:
                    with self.assertRaises(app_mcp.Rejected):
                        self._invoke(version, args)
                self.assertEqual((len(self.calls), len(self.starts)), prior)
                wanted = {"build": "735"}
                self.assertEqual(self._invoke(version, wanted)["summary"], "OK")
                self.assertEqual(self.calls[-1], ("lookup", wanted, prior[0] + 1))

    def test_dynamic_minimum_keys_remain_available_to_exact_sdk(self):
        self.pages[0][0]["inputSchema"] = {"type": "object", "minProperties": 1,
            "patternProperties": {"^sku_[0-9]+$": {"type": "integer"}}, "additionalProperties": False}
        version = self._version()
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(version, {})
        self.assertFalse(self.calls or self.starts)
        self.assertEqual(self._invoke(version, {"sku_1": 3})["summary"], "OK")
        self.assertEqual(self.calls, [("lookup", {"sku_1": 3}, 1)])

    def test_extensible_contract_preserves_optional_fields_without_auth_context(self):
        del self.pages[0][0]["inputSchema"]["additionalProperties"]
        args = {"id": 3, "flags": ["a", "b"], "optional": {"day": 1}}
        self._invoke(self._version(), args)
        self.assertEqual(self.calls, [("lookup", args, 1)])

    def test_draft3_browser_required_flags_match_discovery_and_dispatch(self):
        for uri in ("http://json-schema.org/draft-03/schema#", "http://json-schema.org/draft-03/schema"):
            for root_required in (True, False):
                with self.subTest(uri=uri, required=root_required):
                    schema = {"$schema": uri, "type": "object", "required": root_required,
                        "additionalProperties": False, "properties": {
                            "build": {"type": "string", "title": "Build", "minLength": 1, "required": True},
                            "days": {"type": "integer", "title": "Days", "enum": [7, 30], "required": False}}}
                    self.pages[0][0]["inputSchema"] = schema
                    item, = app_mcp.discovery(self.peer)
                    self.assertEqual(item["inputSchema"], schema)
                    earlier = len(self.calls), len(self.starts)
                    for bad in ({}, {"days": 30}, {"build": "735", "days": False}, {"build": "735", "other": 1}):
                        with self.assertRaises(app_mcp.Rejected):
                            self._invoke(item["version"], bad)
                    self.assertEqual((len(self.calls), len(self.starts)), earlier)
                    for args in ({"build": "735"}, {"build": "735", "days": 30}):
                        self.assertEqual(self._invoke(item["version"], args)["summary"], "OK")
                        self.assertEqual(self.calls[-1][1], args)
                    self.assertEqual((len(self.calls), len(self.starts)), (earlier[0]+2, earlier[1]+2))

    def test_draft3_unresolved_browser_inheritance_keeps_exact_service_contract(self):
        base = {"$schema": "http://json-schema.org/draft-03/schema#", "type": "object", "required": True,
                "properties": {"stage": {"type": "string", "enum": ["Test", "Release"], "required": False}}}
        root = dict(base, extends={"type": "object", "properties": {
            "build": {"type": "string", "minLength": 1, "required": True}}})
        field = dict(base, properties=dict(base["properties"], build={
            "type": "string", "required": True, "extends": [{"enum": ["735"]}]}))
        for schema,bad in ((root,[{"stage": "Test"}]),(field,[{}, {"build": "bad"}])):
            self.pages[0][0]["inputSchema"] = schema
            item, = app_mcp.discovery(self.peer)
            self.assertEqual(item["inputSchema"], schema)
            earlier = len(self.calls),len(self.starts)
            for args in bad:
                with self.assertRaises(app_mcp.Rejected):
                    self._invoke(item["version"], args)
            self.assertEqual((len(self.calls),len(self.starts)),earlier)
            args = {"build": "735", "stage": "Release"}
            self.assertEqual(self._invoke(item["version"], args)["summary"], "OK")
            self.assertEqual(self.calls[-1][1],args)

    def test_revoked_at_last_check_or_inputs_edited(self):
        def revoke():
            raise PermissionError("No longer authorized")

        version = self._version()
        with self.assertRaises(PermissionError):
            self._invoke(version, hook=revoke)
        self.assertFalse(self.calls)
        args = {"id": 3}
        self._invoke(version, args, hook=lambda: args.update(id=4))
        self.assertEqual(self.calls, [("lookup", {"id": 3}, 0)])

    def test_no_automatic_relist_resend_or_input_callbacks(self):
        version = self._version()
        for msg in ({"error": {"code": -32020, "message": "Header mismatch"}},
                    {"result": {"content": [], "isError": True}},
                    {"result": {"resultType": "input_required", "requestState": "ask"}}):
            self.message = msg
            with self.subTest(reply=msg), self.assertRaises(app_mcp.Rejected):
                self._invoke(version)
        self.assertEqual(len(self.calls), 3)
        self.assertEqual(len(self.starts), 3)
        self.assertEqual(self.methods.count("tools/list"), 4)

    def test_unknown_delivery_and_redirect_do_not_reissue(self):
        import httpx2

        version = self._version()
        for status in (202, 307):
            self.message = lambda request: httpx2.Response(status, headers={"Location": "/elsewhere"})
            with self.subTest(status=status), self.assertRaises(RuntimeError):
                self._invoke(version)
        self.assertEqual(len(self.starts), 2)
        self.assertEqual(len(self.calls), 2)

    def test_no_rendering_or_private_metadata_and_utf8_bound(self):
        version = self._version()
        self.message = {"result": {"content": [{"type": "image", "mimeType": "image/png", "data": "AQID"}],
                                   "structuredContent": {"field": 1}, "_meta": {"private": "detail"}}}
        self.assertEqual(self._invoke(version), {"summary": "This result has no text preview.", "data": {"field": 1}})
        self.message = {"result": {"content": [{"type": "text", "text": "é" * 16384}]}}
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(version)

    def test_invalid_contract_and_malformed_structured_answer(self):
        tool = self.pages[0][0]
        tool["outputSchema"] = {"type": "wrong"}
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(self._version())
        self.assertFalse(self.starts)
        tool["outputSchema"] = {"type": "object", "required": ["part"]}
        version = self._version()
        for reply in ({"content": []}, {"content": [], "structuredContent": {"other": "example-only"}}):
            self.message = {"result": reply}
            with self.subTest(reply=reply):
                with self.assertRaises(app_mcp.Rejected) as refusal:
                    self._invoke(version)
                self.assertNotIn("example-only", str(refusal.exception))
        self.assertEqual(len(self.calls), 2)

    def test_http_denial_ambiguous_transport_and_credential_echo(self):
        import httpx2

        version = self._version()
        self.message = lambda req: httpx2.Response(403)
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(version)
        self.message = {"error": {"code": -32603, "message": "example-only"}}
        with self.assertRaises(RuntimeError) as exc:
            self._invoke(version)
        self.assertNotIn("example-only", str(exc.exception))
        self.message = {"result": {"content": [{"type": "text", "text": "Bearer example-only"}]}}
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(version)
        self.assertEqual(len(self.calls), 3)

    def test_decimal_input_and_output_checks_use_the_same_exact_step(self):
        step = {"type": "number", "multipleOf": 0.1}
        ref = {"$ref": "#/$defs/volume"}
        tool = self.pages[0][0]
        tool["inputSchema"] = {"type": "object", "patternProperties": {"^sku_[0-9]+$": ref},
                               "$defs": {"volume": step}, "additionalProperties": False}
        tool["outputSchema"] = {"type": "array", "items": ref, "$defs": {"volume": step}}
        version = self._version()
        for args in ({"sku_9": 0.35}, {"sku_9": 0.30000000000000004}, {"other": 0.3},
                     {"sku_9": False}):
            with self.subTest(args=args), self.assertRaises(app_mcp.Rejected):
                self._invoke(version, args)
        self.assertFalse(self.starts or self.calls)
        args = {"sku_735": 0.3}
        values = [-0.7, 0.0, 0.3, 0.6, 1.0, 939126185500000001]
        self.message = {"result": {"content": [], "structuredContent": values}}
        self.assertEqual(json.dumps(self._invoke(version, args)["data"]), json.dumps(values))
        self.assertEqual(self.calls, [("lookup", args, 1)])
        for data in ([0.35], [0.30000000000000004], ["0.3"]):
            self.message = {"result": {"content": [], "structuredContent": data}}
            with self.subTest(data=data), self.assertRaises(app_mcp.Rejected):
                self._invoke(version, args)
        self.assertEqual((len(self.starts), len(self.calls)), (4, 4))

    def test_exponential_json_obeys_the_same_input_and_output_step_as_its_integer(self):
        tool = self.pages[0][0]
        for divisor, valid, invalid, exact in ((0.3, 3e24, 1e24, 3 * 10**24), (10, 1e23, 11, 10**23)):
            contract = {"type": "object", "properties": {"size": {"type": "integer", "multipleOf": divisor}}}
            tool["inputSchema"] = tool["outputSchema"] = contract
            version = self._version()
            before = len(self.calls)
            for value in (invalid, 10**24 if divisor == 0.3 else 11.0):
                with self.assertRaises(app_mcp.Rejected):
                    self._invoke(version, {"size": value})
            self.assertEqual(len(self.calls), before)
            self.message = {"result": {"content": [], "structuredContent": {"size": valid}}}
            self.assertEqual(self._invoke(version, {"size": valid})["data"], {"size": exact})
            self.message["result"]["structuredContent"]["size"] = invalid
            with self.assertRaises(app_mcp.Rejected):
                self._invoke(version, {"size": valid})
            self.assertEqual(len(self.calls), before + 2)

    def test_raw_decimal_responses_checked_before_the_sdk_can_round_them(self):
        import httpx2

        class Chunks(httpx2.AsyncByteStream):
            async def __aiter__(self):
                yield b"id: 7\r\ndata:\r\n\r\nretry: 1000\r\nevent: message\r\ndata: "
                yield body[:body.index(b'"result"')] + b"\r\ndata: "
                for char in body[body.index(b'"result"'):]:
                    yield bytes([char])
                yield b"\r\n\r\n"

        def response(request):
            nonlocal body
            body = json.dumps({"jsonrpc": "2.0", "id": json.loads(request.content)["id"],
                               "result": {"resultType": "complete", "content": [],
                                          "structuredContent": {"n": "value"}}}).replace('"value"', raw).encode()
            if events:
                return httpx2.Response(200, headers={"content-type": "text/event-stream"}, stream=Chunks())
            return httpx2.Response(200, headers={"content-type": "application/json"}, content=body)

        body = b""
        self.message = response
        for events in (False, True):
            for raw, step, expected, refusal in [
                    ("9007199254740993.0", 2, None, app_mcp.ResultUnavailable),
                    ("9.007199254740993e15", 2, None, app_mcp.ResultUnavailable),
                    ("9007199254740993.0", 3, 9007199254740993, None),
                    ("0.30000000000000001", 0.1, None, RuntimeError),
                    ("0.3", 0.1, 0.3, None),
                    ('3,"n":6', 3, None, RuntimeError), ('6,"n":6', 3, None, RuntimeError)]:
                with self.subTest(raw=raw, step=step, events=events):
                    self.pages[0][0]["outputSchema"] = {
                        "type": "object", "properties": {"n": {"type": "number", "multipleOf": step}}}
                    before, version = len(self.calls), self._version()
                    if refusal:
                        self.assertRaises(refusal, self._invoke, version)
                    else:
                        self.assertEqual(self._invoke(version)["data"], {"n": expected})
                    self.assertEqual(len(self.calls), before + 1)

    def test_output_validation_resolves_only_local_definitions_and_distinguishes_null(self):
        tool = self.pages[0][0]
        tool["outputSchema"] = {"$ref": "https://outside.invalid/schema"}
        self.message = {"result": {"content": [], "structuredContent": None}}
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(self._version())
        tool["outputSchema"] = {"type": "null"}
        version = self._version()
        self.assertIsNone(self._invoke(version)["data"])
        self.message = {"result": {"content": [{"type": "text", "text": "OK"}]}}
        with self.assertRaises(app_mcp.Rejected):
            self._invoke(version)
        self.assertEqual(len(self.calls), 3)

    def test_structured_json_values_with_matching_output_schema(self):
        for kind, data in (("array", [735, 736]), ("array", []), ("object", {}),
                           ("boolean", False), ("boolean", True), ("integer", 0), ("number", 2.5),
                           ("string", "yellow"), ("string", ""), ("null", None)):
            with self.subTest(data=data):
                self.pages = [[_tool("lookup", outputSchema={"type": kind})]]
                self.message = {"result": {"content": [], "structuredContent": data}}
                result = self._invoke(self._version())
                self.assertEqual(json.dumps(result["data"]), json.dumps(data))
                if data is None:
                    self.assertEqual(result["summary"], "The app returned JSON null.")

    def test_no_supported_output_and_unsafe_or_oversized_values(self):
        version = self._version()
        image = {"type": "image", "mimeType": "image/png", "data": "AQID"}
        results = ({"content": [image]}, {"content": []}, {"content": [{"type": "text", "text": " "}]},
                   {"content": [], "structuredContent": ["example-only"]},
                   {"content": [], "structuredContent": "é" * 16384})
        for index, result in enumerate(results):
            with self.subTest(index=index), self.assertRaises(app_mcp.Rejected):
                self.message = {"result": result}
                self._invoke(version)

    def reopen(self, ui):
        from tests.native_pg_fixture import reopen_workspace
        previous=ui.p.path
        ui.p.path=ui.service.swarm.db_path=reopen_workspace(self,previous)
        if hasattr(ui.service,"pool"):
            ui.service.pool=ui.p.path.pool
        previous.pool.close()

    def _app(self):
        from tests.test_studio_apps import Apps, CALL

        invoke, discovery = app_mcp.invoke, app_mcp.discovery
        ui = setup_fixture(self,Apps())
        ui.entry["server"] = self.peer
        ui.install()
        ui.transport.side_effect, ui.discovery.side_effect = invoke, discovery
        self.pages = [[_tool(CALL["tool"])]]
        target = ui.open()
        app, = ui.client.catalog()["items"]
        ui.client.preferences(app, enabled=True)
        tool, = ui.client.tools(app)["items"]
        return ui, target, app, tool

    def test_unusable_result_and_interrupted_transport_have_distinct_durable_receipts(self):
        import httpx2

        ui, _, app, tool = self._app()
        image = {"type": "image", "mimeType": "image/png", "data": "AQID"}
        count = 0

        def check(name, state, response, args=None, dispatched=True):
            nonlocal count
            self.message = response
            request = "lab_result_request_" + name
            inputs = {"id": 3} if args is None else args
            answer = ui.client.call(app, tool, inputs, request_id=request)
            self.assertEqual(answer["state"], state)
            self.assertNotIn("data", answer)
            self.assertNotIn("summary", answer)
            count += int(dispatched)
            self.assertEqual(len(self.calls), count)
            self.reopen(ui)
            self.assertEqual(ui.client.receipt(app, request), answer)
            self.assertEqual(ui.client.call(app, tool, inputs, request_id=request), answer)
            self.assertEqual(len(self.calls), count)

        check("image_only", "withheld", {"result": {"content": [image]}})
        check("too_large", "withheld", {"result": {"content": [{"type":"text","text":"é"*16384}]}})
        check("private", "withheld", {"result": {"content": [{"type":"text","text":"Bearer example-only"}]}})
        check("explicit_error", "failed", {"result":{"isError":True,"content":[]}})
        check("http_refusal", "failed", lambda req: httpx2.Response(403))
        check("transport_loss", "unconfirmed", lambda req: httpx2.Response(503))
        check("invalid_input", "failed", {}, args={"id":"not an integer"}, dispatched=False)
        self.pages[0][0]["outputSchema"] = {"type":"object","required":["part"]}
        tool, = ui.client.tools(app)["items"]
        check("invalid_output","withheld",{"result":{"content":[],"structuredContent":{"other":"example-only"}}})

        self.pages[0][0]["outputSchema"] = {
            "type":"object","properties":{"part":{"type":"number"}},"required":["part"]}
        tool, = ui.client.tools(app)["items"]

        def wire(body):
            def response(request):
                envelope = {"jsonrpc":"2.0","id":json.loads(request.content)["id"]}
                raw = json.dumps(envelope)[:-1] + ',"result":' + body + '}'
                return httpx2.Response(200,headers={"content-type":"application/json"},content=raw.encode())
            return response

        complete = '{"resultType":"complete","content":[],"structuredContent":'
        check("poisoned_number","unconfirmed",wire(complete+'{"part":0.30000000000000001}}'))
        check("poisoned_field","unconfirmed",wire(complete+'{"part":1,"part":2}}'))
        check("poisoned_disposition","unconfirmed",wire(
            '{"resultType":"complete","isError":true,"isError":false,"content":[],"structuredContent":{"part":2}}'))

    def test_json_receipts_and_snapshot_survive_reopen_without_reissuing(self):
        ui, target, app, tool = self._app()
        samples = (("Unavailable", False), ("None left", 0), ("Blank", ""), ("No rows", []),
                   ("No fields", {}), ("Directions", ["East", "West"]), ("Missing", None), ("", None))
        for index, (text, data) in enumerate(samples):
            with self.subTest(text=text):
                summary = text or "The app returned JSON null."
                content = [{"type": "text", "text": text}] if text else []
                self.message = {"result": {"content": content, "structuredContent": data}}
                request = f"lab_value_request_{index}"
                args = {"id": 3}
                call = dict(action="call", **target, tool=tool["name"], request_id=request,
                            arguments=args, version=tool["version"])
                worker = ui.client.call(app, tool, args, request_id=request)
                owner = ui.api(call)["item"]
                self.reopen(ui)
                self.assertEqual(ui.client.receipt(app, request), worker)
                self.assertEqual(ui.client.call(app, tool, args, request_id=request), worker)
                self.assertEqual(ui.api(call)["item"], owner)
                for item in (owner, worker):
                    self.assertEqual((item["state"], item["summary"]), ("succeeded", summary))
                    self.assertEqual(json.dumps(item["data"]), json.dumps(data))
                fields = dict(source=request, destination=ui.dest, **target)
                preview = ui.api(dict(action="preview", **fields))
                self.assertEqual(preview["choices"], [])
                share = dict(action="share", request_id=request + "_share", stamp=preview["stamp"], **fields)
                self.assertRaises(ValueError, ui.api, dict(share, mode="live"))
                card = ui.api(dict(share, mode="snapshot"))["item"]
                self.assertEqual(card["summary"], summary)
                if data is not None:
                    self.assertEqual(json.dumps(card["data"]), json.dumps(data))
                    copies = ui.client.shared(ui.dest, events=[card["event"]])["items"]
                    self.assertEqual(json.dumps(copies[0]["data"]), json.dumps(data))
                self.assertEqual(len(self.calls), 2 * (index + 1))
