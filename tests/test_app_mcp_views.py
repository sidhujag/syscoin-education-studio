"""Opt-in MCP Apps reads. Real stdio and Streamable HTTP with no network backend."""
import base64
import hashlib
from io import StringIO
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from studio import app_mcp, org_apps
from tests.test_app_mcp import _SDK, _tool


URI = "ui://desk/clock.html"
MIME = "text/html;profile=mcp-app"
HTML = "<!doctype html><title>Å</title><p>Ready</p>\n"
PIN = dict(uri=URI, sha256=hashlib.sha256(HTML.encode()).hexdigest())


class Config(unittest.TestCase):
    def test_parcel_planner_example_pins_its_exact_view(self):
        sample = Path(__file__).resolve().parents[1] / "ops/apps/parcel-planner"
        example = (sample / "README.md").read_text(encoding="utf-8").split("```json", 1)[1].split("```", 1)[0]
        views = app_mcp.view_map(json.loads(example)["server"])
        self.assertEqual(views["compare_parcels"], dict(uri="ui://parcel-planner/compare",
            sha256=hashlib.sha256((sample / "view.html").read_bytes()).hexdigest()))

    def test_opt_in_is_static_and_preflight_has_no_side_effects(self):
        server = dict(command=["HIDDEN"])
        self.assertEqual(app_mcp.view_map(server), {})
        server["views"] = {"read.me": PIN, "review": PIN}
        saved = app_mcp.view_map(server)
        self.assertEqual(saved, server["views"])
        saved["read.me"]["uri"] = "ui://different"
        self.assertEqual(server["views"]["read.me"]["uri"], URI)
        record = dict(id="clock", name="Clock", provider="Desk", description="Time",
                      revision="1", server=server, access={"owner": {"invoke": ["review"]}})
        def check():
            return org_apps.Hub().parse(StringIO(json.dumps(dict(installations=[record]))), preflight=True)
        self.assertIn("clock", check()[0])
        server["views"]["review"] = dict(PIN, sha256="HIDDEN")
        with self.assertRaisesRegex(app_mcp.ConfigError, r"installations\[0\].server.views\[1\].sha256") as exc:
            check()
        self.assertNotIn("HIDDEN", str(exc.exception))

    def test_reject_ambiguous_names_hashes_and_identifiers(self):
        invalid = [None, True, [], {"clock": None}, {"clock": {"uri": URI}}, {"clock": dict(PIN, origin="x")},
                   {"resource:notes": PIN}, {"": PIN}, {"with space": PIN}, {"x" * 129: PIN},
                   {"clock": PIN, "second": dict(PIN, sha256="0" * 64)}]
        for bad in ("123", PIN["sha256"].upper(), "g" * 64, None, [], True):
            invalid.append({"clock": dict(PIN, sha256=bad)})
        for bad in (None, 1, {}, "https://desk/clock", "UI://desk", "ui://", "ui:///clock", "ui://u@desk",
                    "ui://desk:80/clock", "ui://desk/../a", "ui://desk//a", "ui://desk/%2F", URI + "#x",
                    URI + "?id=x", URI + "/{id}", URI + "\n", URI + "\\x", URI + "*", URI + "x" * 1024):
            invalid.append({"clock": dict(PIN, uri=bad)})
        for views in invalid:
            with self.subTest(views=views), self.assertRaises(app_mcp.ConfigError):
                app_mcp.endpoint(dict(url="https://desk.invalid/mcp", views=views))
        self.assertRaises(app_mcp.Rejected, app_mcp.resource_map, dict(resources={"alias": URI}))


SERVER = """
import sys
from mcp.server import MCPServer
from mcp.server.apps import Apps, APP_MIME_TYPE, client_supports_apps
from mcp.server.mcpserver import Context
from mcp.server.mcpserver.resources import FunctionResource
apps = Apps()
def mark(event):
    with open(sys.argv[1], "a") as out:
        print(event, file=out)
@apps.tool(resource_uri=sys.argv[2])
def clock(ctx: Context) -> str:
    mark("call")
    return "Time with view" if client_supports_apps(ctx) else "Time"
def page():
    mark("read")
    return sys.argv[3]
apps.add_resource(FunctionResource.from_function(page, sys.argv[2], mime_type=APP_MIME_TYPE))
MCPServer("Clock", extensions=[apps]).run()
"""


@_SDK
class Local(unittest.TestCase):
    def test_real_apps_extension_keeps_call_and_read_separate(self):
        log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "events"
        plain = dict(command=[sys.executable, "-I", "-c", SERVER, str(log), URI, HTML])
        peer = dict(plain, views={"clock": PIN})
        item, = app_mcp.discovery(plain)
        self.assertEqual(app_mcp.discovery(peer), [dict(item, interactive=True)])
        self.assertNotIn(URI, str(item))
        self.assertFalse(log.exists())
        version = item["version"]
        for server, title in [(plain, "Time"), (peer, "Time with view")]:
            value = app_mcp.invoke(server, "clock", version, {}, before_call=lambda: True)
            self.assertEqual(value["summary"], title)
            self.assertNotIn(HTML, str(value))
        self.assertEqual(log.read_text().splitlines(), ["call", "call"])
        self.assertEqual(app_mcp.read_view(peer, "clock", version, before_read=lambda: None), HTML)
        self.assertEqual(log.read_text().splitlines(), ["call", "call", "read"])


@_SDK
class Wire(unittest.TestCase):
    def setUp(self):
        import httpx2

        self.peer = dict(url="https://clock.invalid/mcp", token_env="VIEW_TEST", views={"clock": PIN})
        self.tool = _tool("clock", _meta={"ui": {"resourceUri": URI}})
        self.pages = [[_tool("first")], [self.tool]]
        self.part = dict(uri=URI, text=HTML, mimeType=MIME)
        self.output = dict(contents=[self.part])
        self.caps = {"tools": {}, "resources": {}}
        self.events, self.ads = [], []
        self.enterContext(patch.dict(os.environ, VIEW_TEST="synthetic-only"))
        ctor = httpx2.AsyncClient
        self.enterContext(patch.object(httpx2, "AsyncClient", lambda **kw: ctor(
            transport=httpx2.MockTransport(self.exchange), **kw)))

    def exchange(self, request):
        import httpx2

        self.assertEqual(str(request.url), self.peer["url"])
        self.assertEqual(request.headers["authorization"], "Bearer synthetic-only")
        data = json.loads(request.content)
        method, params = data["method"], data.get("params", {})
        self.events.append(method)
        meta = params.pop("_meta", {})
        self.ads.append(meta.get("io.modelcontextprotocol/clientCapabilities", {}).get("extensions"))
        result = dict(resultType="complete", cacheScope="private", ttlMs=0)
        if method == "server/discover":
            result.update(supportedVersions=["2026-07-28"], capabilities=self.caps)
        elif method == "tools/list":
            index = int(params.get("cursor", 0))
            result.update(tools=self.pages[index])
            if index + 1 < len(self.pages):
                result.update(nextCursor=str(index + 1))
        elif method == "tools/call":
            result.update(content=[dict(type="text", text="Time")])
        elif method == "resources/read":
            self.assertEqual(params, {"uri": URI})
            if callable(self.output):
                return self.output(request)
            result.update(self.output)
        else:
            raise AssertionError(method)
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": data["id"], "result": result})

    def read(self, **changes):
        args = dict(name="clock", version=self.version,
                    before_read=lambda: self.events.append("allow"))
        args.update(changes)
        return app_mcp.read_view(self.peer, **args)

    def discover(self):
        item = app_mcp.discovery(self.peer)[-1]
        self.version = item["version"]
        self.events.clear()
        return item

    def test_no_metadata_in_results_and_one_fresh_read_after_authorization(self):
        plain = dict(self.peer, views={})
        normal = app_mcp.discovery(plain)
        self.assertFalse(any(self.ads))
        self.ads.clear()
        self.assertEqual(self.discover(), dict(normal[-1], interactive=True))
        self.assertNotIn(URI, str(normal))
        self.assertEqual(self.ads[-1], {"io.modelcontextprotocol/ui": {"mimeTypes": [MIME]}})
        self.assertEqual(self.read(), HTML)
        self.assertEqual(self.events, ["server/discover", "tools/list", "tools/list", "allow", "resources/read"])
        self.assertEqual(self.ads[-1], self.ads[-2])
        self.peer.pop("views")
        self.events.clear()
        self.assertRaises(app_mcp.Rejected, self.read)
        self.assertFalse(self.events)

    def test_form_call_rechecks_both_visibility_scopes_without_reading_html(self):
        self.assertTrue(self.discover()["interactive"])

        def run(**changes):
            args = dict(name="clock", version=self.version, arguments={"id": 1},
                        before_call=lambda: self.events.append("reserve"), from_view=True)
            args.update(changes)
            return app_mcp.invoke(self.peer, **args)

        self.assertEqual(run(), {"summary": "Time", "data": None})
        self.assertEqual(self.events, ["server/discover", "tools/list", "tools/list", "reserve", "tools/call"])
        self.events.clear()
        self.assertRaises(app_mcp.Rejected, run, name="first")
        self.assertRaises(app_mcp.Rejected, run, arguments={"invalid": 0})
        self.assertRaises(app_mcp.Rejected, run, version="0" * 64)
        self.assertRaises(app_mcp.Rejected, run, before_call=lambda: False)
        ui = self.tool["_meta"]["ui"]
        ui["resourceUri"] = "ui://other"
        self.assertRaises(app_mcp.Rejected, run)
        ui["resourceUri"] = URI
        for value in [[], ["app"], ["model"], "app", ["app", "model", "unknown"]]:
            ui["visibility"] = value
            self.assertRaises(app_mcp.Rejected, run)
            self.assertRaises(app_mcp.Rejected, self.read, form=True)
        self.assertFalse({"reserve", "tools/call", "resources/list", "resources/read"} & set(self.events))
        ui["visibility"] = ["model"]
        self.assertNotIn("interactive", self.discover())
        self.assertEqual(self.read(), HTML)
        self.assertEqual(run(from_view=False)["summary"], "Time")
        ui["visibility"] = ["app", "model"]
        self.assertEqual(self.read(form=True), HTML)
        self.assertEqual(run()["summary"], "Time")

    def test_version_metadata_visibility_and_resource_support_rechecked(self):
        self.discover()
        for change in [dict(description="Different"), dict(_meta={}), dict(_meta={"ui/resourceUri": URI}),
                       dict(_meta={"ui": {"resourceUri": URI + "/new"}}),
                       dict(_meta={"ui": {"resourceUri": URI}, "ui/resourceUri": "ui://other"}),
                       dict(_meta={"ui": {"resourceUri": URI, "visibility": ["app"]}}),
                       dict(annotations={"readOnlyHint": False}), dict(annotations={"destructiveHint": True})]:
            with self.subTest(change=change), self.assertRaises(app_mcp.Rejected):
                self.pages[1] = [dict(self.tool, **change)]
                self.read()
        self.pages[1] = [self.tool, self.tool]
        self.assertRaises(app_mcp.Rejected, self.read)
        self.pages[1] = [self.tool]
        self.assertRaises(app_mcp.Rejected, self.read, version="0" * 64)
        self.assertRaises(app_mcp.Rejected, self.read, name="first")
        del self.caps["resources"]
        self.assertRaises(app_mcp.Rejected, self.read)
        self.assertNotIn("allow", self.events)
        self.assertNotIn("resources/read", self.events)
        reply = app_mcp.invoke(self.peer, "clock", self.version, {"id": 1}, before_call=lambda: True)
        self.assertEqual(reply, {"summary": "Time", "data": None})

    def test_deny_or_interrupted_authorization_prevents_read(self):
        self.discover()

        def stop():
            raise LookupError("changed")

        self.assertRaises(app_mcp.Rejected, self.read, before_read=lambda: False)
        self.assertRaises(LookupError, self.read, before_read=stop)
        self.assertEqual(self.events, ["server/discover", "tools/list", "tools/list"] * 2)

    def test_one_exact_utf8_html_resource_or_no_view(self):
        self.discover()
        part = self.part
        encoded = base64.b64encode(HTML.encode()).decode()
        blob = dict(uri=URI, blob=encoded, mimeType=MIME)
        self.output = dict(contents=[blob])
        self.assertEqual(self.read(), HTML)
        invalid = [[], [part, part], [dict(part, uri=URI + "/other")], [dict(part, text=HTML.strip())],
                   [dict(part, mimeType="text/html")], [dict(part, mimeType=MIME + ";charset=latin1")],
                   [dict(part, blob=encoded)], [dict(blob, blob="Invalid!")], [dict(blob, blob="/w==")]]
        for parts in invalid:
            self.output = dict(contents=parts)
            with self.subTest(parts=parts), self.assertRaises(app_mcp.Rejected):
                self.read()
        self.output = dict(resultType="input_required", requestState="pending")
        self.assertRaises(app_mcp.Rejected, self.read)
        self.assertEqual(self.events.count("resources/read"), len(invalid) + 2)

    def test_external_domains_and_browser_permissions_are_unavailable(self):
        self.discover()
        for ui in [dict(csp={"resourceDomains": ["https://cdn.invalid"]}), dict(domain="site.invalid"),
                   dict(permissions={"microphone": {}}), dict(csp={"connectDomains": ["*"]})]:
            self.part["_meta"] = dict(ui=ui)
            self.assertRaises(app_mcp.Rejected, self.read)
        self.part["_meta"] = dict(ui=dict(prefersBorder=True, csp={"connectDomains": []}))
        self.assertEqual(self.read(), HTML)

    def test_approved_byte_limit_and_credential_redaction(self):
        self.discover()
        limit = HTML + "é" * ((512 * 1024 - len(HTML.encode())) // 2)
        limit += " " * (512 * 1024 - len(limit.encode()))
        for text in [limit, limit + "a", "<p>synthetic-only</p>"]:
            self.peer["views"]["clock"] = dict(PIN, sha256=hashlib.sha256(text.encode()).hexdigest())
            self.part["text"] = text
            if text == limit:
                self.assertEqual(self.read(), text)
            else:
                with self.assertRaises(app_mcp.Rejected) as exc:
                    self.read()
                self.assertNotIn("synthetic-only", str(exc.exception))

    def test_unavailable_or_redirected_read_does_not_repeat(self):
        import httpx2

        self.discover()
        for code in [307, 503]:
            self.output = lambda request: httpx2.Response(code, headers={"location": "/synthetic-only"},
                json={"jsonrpc": "2.0", "id": json.loads(request.content)["id"],
                      "result": dict(resultType="complete", contents=[self.part])})
            self.assertRaises(RuntimeError, self.read)
        self.assertEqual(self.events.count("resources/read"), 2)
