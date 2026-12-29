"""Ordinary MCP resources use the same private operation and consent path as tools."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from studio import agent_apps, app_mcp, org_apps
from tests.borrowed_fixture import setup_fixture
from tests import test_studio_apps


SDK = unittest.skipUnless(find_spec("mcp") and find_spec("httpx2"), "Install the hosted MCP dependencies")
URI = "notes://desk/guide"
NAME = "resource:guide"
PLAIN = dict(uri=URI, name="Handbook", title="Read the handbook", mimeType="text/plain",
             description="Desk hours.", _meta={"ignored": "internal"})
SERVER = """
from mcp.server import MCPServer
import sys
server = MCPServer("Desk")
def mark(event):
    with open(sys.argv[1], "a") as log:
        print(event, file=log)
@server.resource("notes://desk/guide", title="Read the handbook", mime_type="text/plain")
def guide():
    mark("guide")
    return "Open until five."
@server.resource("notes://desk/list", title="Check inventory", mime_type="application/json")
def inventory():
    mark("list")
    return '{"items":[{"label":"Chair","free":0},{"label":"Lamp","free":2}]}'
@server.resource("notes://staff")
def internal():
    mark("internal")
    return "Never list this document."
if sys.argv[2] == "mixed":
    @server.tool()
    def desk() -> str:
        mark("tool")
        return "Floor two."
server.run()
"""


@SDK
class Local(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "reads"
        self.server = dict(command=[sys.executable, "-I", "-c", SERVER, str(self.log), "resources"],
                           resources={"guide": URI, "inventory": "notes://desk/list"})

    def test_resource_only_no_input_and_explicit_read(self):
        tools = app_mcp.discovery(self.server)
        self.assertEqual({r["name"] for r in tools}, {NAME, "resource:inventory"})
        item = next(t for t in tools if t["name"] == NAME)
        self.assertEqual(item["inputSchema"], {"type": "object", "additionalProperties": False})
        self.assertNotIn("notes://", str(tools))
        self.assertFalse(self.log.exists())
        value = app_mcp.invoke(self.server, NAME, item["version"], {}, before_call=lambda: True)
        self.assertEqual(value, {"summary": "Open until five.", "data": None})
        self.assertEqual(self.log.read_text().splitlines(), ["guide"])

    def test_mixed_standard_tool_and_json_resource(self):
        self.server["command"][-1] = "mixed"
        tools = {t["name"]: t for t in app_mcp.discovery(self.server)}
        self.assertEqual(set(tools), {"desk", NAME, "resource:inventory"})
        self.assertFalse(self.log.exists())
        def run(name):
            return app_mcp.invoke(self.server, name, tools[name]["version"], {}, before_call=lambda: True)
        self.assertEqual(run("desk")["summary"], "Floor two.")
        self.assertEqual(run("resource:inventory"),
                         {"summary": "Check inventory", "data": {"items": [
                             {"label": "Chair", "free": 0}, {"label": "Lamp", "free": 2}]}})
        self.assertEqual(self.log.read_text().splitlines(), ["tool", "list"])


@SDK
class Wire(unittest.TestCase):
    """The real SDK negotiates with a local, network-free Streamable HTTP peer."""
    def setUp(self):
        import httpx2

        self.server = dict(url="https://desk.invalid/mcp", token_env="DESK_TEST", resources={"guide": URI})
        self.capabilities = {"resources": {}}
        self.pages = [[PLAIN.copy()]]
        self.methods, self.reads, self.starts = [], [], []
        self.content = {"contents": [dict(uri=URI, text="Fresh report.")]}
        self.after_list = self.during_read = None
        self.enterContext(patch.dict(os.environ, DESK_TEST="local-example"))
        ctor = httpx2.AsyncClient
        self.enterContext(patch.object(httpx2, "AsyncClient", lambda **kw: ctor(
            transport=httpx2.MockTransport(self.exchange), **kw)))

    def exchange(self, request):
        import httpx2

        self.assertEqual(str(request.url), self.server["url"])
        if request.method != "POST":
            return httpx2.Response(405)
        data = json.loads(request.content)
        method, params = data["method"], data.get("params", {})
        self.methods.append(method)
        if method == "server/discover":
            result = dict(supportedVersions=["2026-07-28"], capabilities=self.capabilities)
        elif method == "tools/list":
            result = dict(tools=[dict(name=NAME, inputSchema={"type": "object"})])
        elif method == "tools/call":
            result = dict(content=[dict(type="text", text="Original tool")])
        elif method == "resources/list":
            index = int(params.get("cursor", 0))
            result = dict(resources=self.pages[index])
            if index + 1 < len(self.pages):
                result["nextCursor"] = str(index + 1)
            if self.after_list:
                self.after_list()
        elif method == "resources/read":
            # SDK 2.3 includes negotiation metadata on every stateless POST.
            meta = params.pop("_meta", {})
            self.assertTrue(set(meta) <= {"io.modelcontextprotocol/" + key for key in
                                          ("clientInfo", "clientCapabilities", "protocolVersion")})
            self.reads.append(params)
            if self.during_read:
                self.during_read()
            if self.content is None:
                return httpx2.Response(202)
            result = self.content
        else:
            raise AssertionError(method)
        response = dict(resultType="complete", cacheScope="private", ttlMs=0)
        response.update(result)
        return httpx2.Response(200, json={"jsonrpc": "2.0", "id": data["id"], "result": response})

    def version(self):
        item, = app_mcp.discovery(self.server)
        return item["version"]

    def run_read(self, version, **inputs):
        return app_mcp.invoke(self.server, NAME, version, inputs, before_call=lambda: self.starts.append(1))

    def test_installation_rejects_nonstatic_or_duplicate_resources(self):
        profile = dict(id="desk", name="Library", provider="Desk", description="Hours", revision="1", access={})
        for invalid in [None, [], {"": URI}, {"a": URI, "b": URI}, {"guide": "*"}, {"a": "relative"},
                        {"a": "notes://desk/{id}"}, {"a": "https://user:pass@host/doc"},
                        {"a": URI + "?key=one"}, {"a": "ui://form"}, {"a": "notes://desk/one two"}]:
            with self.subTest(mapping=invalid), self.assertRaises(ValueError):
                org_apps.Installation.configured(dict(profile, server=dict(self.server, resources=invalid)))
        self.assertFalse(self.methods)

    def test_optional_capability_and_literal_tool_do_not_collide(self):
        self.capabilities = {"tools": {}}
        self.assertEqual(app_mcp.discovery(self.server), [])
        self.assertNotIn("resources/list", self.methods)
        mapping = self.server.pop("resources")
        self.capabilities["resources"] = {}
        previous = self.version()
        self.assertEqual(self.run_read(previous)["summary"], "Original tool")
        self.assertNotIn("resources/list", self.methods)
        self.server["resources"] = mapping
        self.assertRaises(app_mcp.Rejected, self.run_read, previous)
        version = self.version()
        self.assertEqual(self.run_read(version)["summary"], "Fresh report.")
        self.capabilities.pop("resources")
        self.assertRaises(app_mcp.Rejected, self.run_read, version)
        self.assertEqual(self.methods.count("tools/call"), 1)
        self.assertEqual(self.reads, [{"uri": URI}])

    def test_pagination_filters_metadata_and_rechecks_version(self):
        self.pages.insert(0, [dict(PLAIN, uri="notes://desk/other", title="Staff only")])
        item, = app_mcp.discovery(self.server)
        self.assertEqual(self.methods, ["server/discover", "resources/list", "resources/list"])
        self.assertEqual(set(item), {"title", "name", "description", "inputSchema", "version"})
        self.assertNotIn("internal", str(item))
        self.assertNotIn("Staff", str(item))
        self.assertNotIn(URI, str(item))
        self.assertRaises(app_mcp.Rejected, self.run_read, item["version"], uri="https://outside.invalid")
        self.pages[1][0]["description"] = "New terms"
        self.assertRaises(app_mcp.Rejected, self.run_read, item["version"])
        self.pages[0] = [PLAIN]
        self.assertRaises(app_mcp.Rejected, self.version)
        self.assertFalse(self.reads or self.starts)

    def test_unadvertised_type_and_unknown_uri_never_read(self):
        version = self.version()
        for changes in [dict(mimeType="text/html"), dict(mimeType="image/png"), dict(uri=URI + "/more"),
                        dict(_meta={"ui": {"visibility": ["app"]}})]:
            self.pages = [[dict(PLAIN, **changes)]]
            self.assertEqual(app_mcp.discovery(self.server), [])
            self.assertRaises(app_mcp.Rejected, self.run_read, version)
        self.assertFalse(self.starts or self.reads)

    def test_no_challenge_replay_or_mixed_private_data(self):
        version = self.version()
        text = dict(uri=URI, text="Here")
        cases = [[text, text], [], [dict(uri=URI, blob="YQ==")], [dict(text, uri=URI + "2")],
                 [dict(text, mimeType="application/json")], [dict(text, mimeType="text/html")],
                 [dict(text, text="local-example")], [dict(text, text="é" * 16385)]]
        for content in [dict(contents=parts) for parts in cases] + [dict(resultType="input_required", requestState="ask")]:
            self.content = content
            self.assertRaises(app_mcp.Rejected, self.run_read, version)
        self.assertEqual(len(self.starts), len(cases) + 1)
        self.assertEqual(self.reads, [{"uri": URI}] * len(self.starts))

    def test_json_array_false_and_malformed_json(self):
        self.pages[0][0]["mimeType"] = "application/json"
        version = self.version()
        for raw, parsed in [('["one",false,0,null]', ["one", False, 0, None]), ("false", False),
                            ('{"id":9.007199254740993e15}', {"id": 9007199254740993})]:
            self.content = dict(contents=[dict(uri=URI, text=raw, mimeType="application/json; charset=utf-8")])
            self.assertEqual(self.run_read(version)["data"], parsed)
        for raw in ("broken", "NaN", "1e500", '{"price":0.30000000000000001}', '{"price":0,"price":1}'):
            self.content = dict(contents=[dict(uri=URI, text=raw)])
            self.assertRaises(app_mcp.Rejected, self.run_read, version)

    def workspace(self):
        # Reuse real placements and auth. Restore the adapter underneath the
        # shared workspace fixture so only the remote HTTP endpoint is fake.
        discovery, invoke = app_mcp.discovery, app_mcp.invoke
        app = setup_fixture(self,test_studio_apps.Apps())
        self.enterContext(patch.object(app_mcp, "discovery", discovery))
        self.enterContext(patch.object(app_mcp, "invoke", invoke))
        app.entry.update(server=self.server, access={"owner": dict(invoke=[NAME], present=[NAME]),
                                                    app.key: dict(invoke=[NAME]), app.room.actor: {}})
        app.install()
        return app

    def test_owner_and_signed_caller_distinct_grants_and_receipts(self):
        app = self.workspace()
        owner = app.open()
        guest = app.open("guest")
        key = test_studio_apps.REQ
        client = app.client
        profile, = client.catalog(NAME)["items"]
        self.assertRaises(ValueError, client.tools, profile)
        self.assertRaises(ValueError, app.api, dict(action="tools", **guest), "guest")
        self.assertFalse(self.methods)
        client.preferences(profile, enabled=True)
        item, = client.tools(profile)["items"]
        detail = client.describe(profile, item)
        self.assertFalse(detail["present"])
        self.assertIn("additionalProperties", detail["inputSchema"])
        self.assertFalse(self.reads)
        result = client.call(profile, item, {}, request_id=key)
        self.assertFalse(result["present"])
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["summary"], "Fresh report.")
        self.assertRaises(ValueError, client.preview, result, app.dest)
        self.assertRaises(ValueError, app.api, dict(action="receipt", **owner, request_id=key))
        call = dict(action="call", **owner, tool=NAME, version=item["version"], arguments={}, request_id=key)
        answer = app.api(call)["item"]
        self.assertTrue(answer["present"])
        self.assertTrue(app.api(dict(action="preview", **owner, source=key, destination=app.dest))["audience"])
        app.service.apps = app.service.swarm.org_apps = org_apps.Hub(app.config)
        before = self.methods.copy()
        self.assertEqual(app.api(call)["item"], answer)
        reopened = agent_apps.Client(app.agent, app.p.exchange)
        self.assertEqual(reopened.receipt(profile, key), result)
        self.assertEqual(reopened.call(profile, item, {}, request_id=key), result)
        self.assertEqual(self.methods, before)
        self.assertEqual(self.reads, [{"uri": URI}] * 2)
        client.preferences(profile, enabled=False)
        self.assertEqual(client.receipt(profile, key)["state"], "withheld")
        self.assertNotIn("summary", client.receipt(profile, key))
        self.assertRaises(ValueError, client.call, profile, item, {}, request_id=agent_apps.request_id())
        self.assertEqual(app.api(call)["item"], answer)
        self.assertEqual(self.methods, before)

    def test_completed_unavailable_resource_keeps_original_receipt_after_reopen(self):
        from tests.native_pg_fixture import reopen_workspace

        app = self.workspace()
        client = app.client
        profile, = client.catalog(NAME)["items"]
        client.preferences(profile, enabled=True)
        tool, = client.tools(profile)["items"]
        saved = []

        def check(content, state):
            self.content = content
            key = agent_apps.request_id()
            result = client.call(profile, tool, {}, request_id=key)
            self.assertEqual(result["state"], state)
            if state != "succeeded":
                self.assertNotIn("summary", result)
                self.assertNotIn("data", result)
            saved.append((key, tool, result))

        check(dict(contents=[dict(uri=URI, text="Open")]), "succeeded")
        # The first exceeds the encoded result limit, the second the raw limit.
        for length in (32768, 32769):
            check(dict(contents=[dict(uri=URI, text="a"*length)]), "withheld")
        check(dict(contents=[]), "withheld")
        check(dict(contents=[dict(uri=URI, blob="YQ==")]), "withheld")
        check(dict(contents=[dict(uri=URI+"/other", text="Private")]), "withheld")
        check(dict(contents=[dict(uri=URI, mimeType="text/html", text="Private")]), "withheld")
        check(dict(resultType="input_required", requestState="ask"), "failed")
        check(None, "unconfirmed")
        self.pages[0][0]["mimeType"] = "application/json"
        tool, = client.tools(profile)["items"]
        check(dict(contents=[dict(uri=URI, text="not valid JSON")]), "withheld")
        self.assertEqual(self.reads, [{"uri": URI}]*len(saved))

        previous = app.p.path
        app.p.path = app.service.swarm.db_path = reopen_workspace(self, previous)
        if hasattr(app.service, "pool"):
            app.service.pool = app.p.path.pool
        previous.pool.close()
        reopened = agent_apps.Client(app.agent, app.p.exchange)
        before = self.methods.copy()
        for key, item, result in saved:
            self.assertEqual(reopened.receipt(profile, key), result)
            self.assertEqual(reopened.call(profile, item, {}, request_id=key), result)
        self.assertEqual(self.methods, before)

    def test_loss_and_grant_reissue_never_trigger_another_read(self):
        app = self.workspace()
        target = app.open()
        self.content = None
        call = dict(action="call", **target, tool=NAME, version=self.version(), arguments={},
                    request_id=test_studio_apps.REQ)
        result = app.api(call)["item"]
        self.assertEqual(result["state"], "unconfirmed")
        self.assertEqual(app.api(call)["item"], result)
        app.entry["access"]["owner"]["revision"] = "2"
        app.install()
        app.open()
        self.assertRaises(ValueError, app.api, call)
        self.assertEqual(self.reads, [{"uri": URI}])

    def test_another_allowed_alias_cannot_authorize_read_or_share(self):
        app = self.workspace()
        self.server["resources"]["hours"] = "notes://desk/hours"
        self.pages[0].append(dict(PLAIN, uri="notes://desk/hours", title="Internal times"))
        app.entry["access"]["owner"] = dict(invoke=[NAME])
        app.install()
        target = app.open()
        item, = app.api(dict(action="tools", **target))["items"]
        self.assertEqual(item["name"], NAME)
        self.assertFalse(item["present"])
        call = dict(action="call", **target, tool=NAME, version=item["version"], arguments={},
                    request_id=test_studio_apps.REQ)
        self.assertRaises(ValueError, app.api, dict(call, tool="resource:hours"))
        self.assertFalse(self.reads)
        answer = app.api(call)["item"]
        self.assertFalse(answer["present"])
        self.assertRaises(ValueError, app.api, dict(action="preview", **target, source=call["request_id"],
                                                    destination=app.dest))
        self.assertEqual(self.reads, [{"uri": URI}])

    def test_revoked_after_list_or_before_receipt(self):
        app = self.workspace()
        target = app.open()
        call = dict(action="call", **target, tool=NAME, version=self.version(), arguments={},
                    request_id=test_studio_apps.REQ)
        def pause():
            app.api(test_studio_apps.reviewed_preference(app.api,target,enabled=False))
        self.after_list = pause
        self.assertRaises(ValueError, app.api, call)
        self.assertFalse(self.reads)
        self.after_list, self.during_read = None, pause
        app.open()
        self.assertRaises(ValueError, app.api, call)
        app.open()
        result = app.api(call)["item"]
        self.assertEqual(result["state"], "withheld")
        self.assertNotIn("summary", result)
        self.assertEqual(self.reads, [{"uri": URI}])
