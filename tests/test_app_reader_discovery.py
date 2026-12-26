"""Explicit MCP discovery through signed Studio calls, including a real stdio child."""
from importlib.util import find_spec
import json
import os
from pathlib import Path
import runpy
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from studio import agent_apps, agent_arrival, app_native, org_apps, org_knowledge, org_peer_resources
from tests import test_app_reader


_ORIGIN = "https://studio.example.invalid"


def _offer(ctx):
    def forbidden(*args):
        raise AssertionError("Reads cannot invoke operations.")
    yield app_native.Tool("lookup", "Parcel arrival", "Check the estimated arrival.", forbidden,
                          inputs={"hidden": {"type":"string"}}, scope="hidden")


_APP = app_native.App("studio.parcel", "Parcels", "Find a shipment.", _offer)


@unittest.skipUnless(find_spec("mcp"), "Install the optional MCP SDK")
class Discovery(unittest.IsolatedAsyncioTestCase):
    connect = test_app_reader.StudioReader.connect
    read = test_app_reader.StudioReader.read
    denied = test_app_reader.StudioReader.denied

    def setUp(self):
        # Register the fixture cleanups on this running async test case.
        test_app_reader.StudioReader.setUp(self)
        f = self.f
        f.service.swarm.org_index = object()
        f.service.apps = f.service.swarm.org_apps = org_apps.Hub(f.config, native=(_APP,))
        with f.p.db() as db:
            self.note = org_knowledge.remember(db, now=f.p.now, kind="note", sector="engineering",
                title="Parcel booking", body="Use the scheduled shipment.", source="Crew notes", shared=True)
            org_knowledge.remember(db, now=f.p.now, kind="note", sector="engineering",
                title="Parcel shipment", body="Confidential allocation", source="Private", shared=False)

    def tearDown(self):
        self.f.discovery.assert_not_called()
        self.f.transport.assert_not_called()

    async def test_explicit_launch_only_and_no_extra_authority(self):
        for options in ({}, {"receipts":True, "thread":"owner"}, {"discover":"true"}):
            async with self.connect(**options) as client:
                self.assertNotIn("studio_discover", {t.name for t in (await client.list_tools()).tools})
                await self.denied(client, "studio_discover", query="Parcel")
        async with self.connect(discover=True) as client:
            tools = {t.name:t for t in (await client.list_tools()).tools}
            self.assertEqual(set(tools), {"studio_apps", "studio_discover"})
            tool = tools["studio_discover"]
            self.assertTrue(tool.annotations.read_only_hint)
            self.assertFalse(tool.input_schema["additionalProperties"])
            self.assertEqual(set(tool.input_schema["properties"]), {"query", "cursor", "kinds"})
            for extra in ({"actor":"owner"}, {"private":True}, {"thread":"owner"}, {"grant":"other"},
                          {"query":"   "}, {"query":"join1_sensitive"}, {"query":"q"*161}, {"kinds":[]},
                          {"cursor":True}, {"cursor":2**53}, {"kinds":["tool","tool"]}, {"kinds":["history"]}):
                await self.denied(client,"studio_discover",**dict({"query":"Parcel"}, **extra))
            await self.denied(client,"studio_shared")
            await self.denied(client,"studio_receipt")
        self.assertFalse(self.f.p.sent)

    async def test_library_and_authorized_operations_without_private_fields(self):
        f = self.f
        async with self.connect(discover=True) as client:
            page = await self.read(client, "studio_discover", query="Parcel", kinds=["note","operation"])
            self.assertEqual({r["kind"] for r in page["items"]},{"note","operation"})
            for private in ("hidden","inputSchema","source","Crew notes","allocation","intent","signature"):
                self.assertNotIn(private,str(page))
            self.assertEqual(len(f.p.sent), 1)
            sent = f.p.sent[0]
            self.assertEqual((sent["action"],sent["data"]["action"]),("apps","discover"))
            self.assertEqual(sent["data"]["intent"]["action"],"reference-search")
            with f.p.db() as db:
                use = db.execute("SELECT id FROM org_peer_use WHERE resource='knowledge'").fetchone()[0]
                org_peer_resources.restrict(db,None,f.p.now,use,"hold","Verify source.")
            key = f"knowledge:{self.note}"
            self.assertFalse((await self.read(client,"studio_discover",query=key))["items"])
            action, = (await self.read(client,"studio_discover",query="lookup",kinds=["operation"]))["items"]
            self.assertTrue(action["native"])
            self.assertEqual(action["operation"],"lookup")
            self.assertNotIn("permissions",action)
            self.assertEqual(len(f.p.sent),3)
            f.agent.pause()
            await self.denied(client,"studio_discover",query="lookup")
            self.assertEqual(len(f.p.sent),3)

    async def test_enabled_external_operation_is_a_name_only_for_the_approved_app(self):
        f = self.f
        app, = f.client.catalog("Room finder")["items"]
        async with self.connect(discover=True, thread="owner", receipts=True) as client:
            tools = {tool.name for tool in (await client.list_tools()).tools}
            self.assertEqual(tools, {"studio_apps", "studio_discover", "studio_receipt", "studio_shared"})
            fields = dict(query="availability", kinds=["operation"])
            self.assertFalse((await self.read(client,"studio_discover",**fields))["items"])
            f.client.preferences(app,enabled=True)
            item, = (await self.read(client,"studio_discover",**fields))["items"]
            self.assertEqual((item["app"],item["operation"],item["native"]),("resources","availability",False))
            self.assertNotIn("version",item)
            self.assertNotIn("inputSchema",item)
            del f.entry["access"][f.key]
            f.install()
            self.assertFalse((await self.read(client,"studio_discover",**fields))["items"])

    async def test_reader_omits_address_like_operations_without_hiding_siblings(self):
        f = self.f
        names = ["inventory@local", "inventory_count", "inventory://sensitive"]
        f.entry["access"][f.key] = dict(invoke=names)
        f.install()
        app, = f.client.catalog("Room finder")["items"]
        f.client.preferences(app, enabled=True)
        fields = dict(query="inventory", kinds=["operation"])
        signed = f.client.discover(**fields)
        self.assertCountEqual([r["operation"] for r in signed["items"]], names)
        async with self.connect(discover=True) as client:
            page = await self.read(client, "studio_discover", **fields)
            item, = page["items"]
            self.assertEqual(item["id"], "resources:inventory_count")
            self.assertNotIn("@local", str(page))
            self.assertNotIn("sensitive", str(page))
            self.assertEqual((page["next"], page["truncated"]), (signed["next"], signed["truncated"]))

    async def test_empty_filtered_page_preserves_cursor_and_other_checks(self):
        hidden = dict(kind="operation", id="room:item@local", operation="item@local", app="room",
                      revision="1", enabled=True, native=False, title="sensitive", description="Inventory")
        visible = dict(hidden, operation="item_count", id="op@"+"a"*32, title="Count")
        cursor = 2**52 + 12
        fields = dict(query="item", kinds=["operation"])
        async with self.connect(discover=True) as client:
            with patch.object(self.f.client, "discover") as search:
                search.return_value = dict(items=[hidden], next=cursor, truncated=True)
                page = await self.read(client, "studio_discover", **fields)
                self.assertEqual(page, dict(items=[], next=cursor, truncated=True))
                search.assert_called_once_with("item", kinds=["operation"], cursor=0)
                search.return_value = dict(items=[visible], next=None, truncated=False)
                last = await self.read(client, "studio_discover", **fields, cursor=page["next"])
                self.assertEqual(last["items"], [visible])
                search.assert_called_with("item", kinds=["operation"], cursor=cursor)
                for bad in (dict(hidden, native=1), dict(hidden, description=[]), dict(hidden, enabled=False),
                            dict(hidden, revision="join1_sensitive"), dict(hidden, id="sensitive@local"),
                            dict(hidden, operation=["sensitive"]), dict(visible, id="sensitive@local")):
                    search.return_value = dict(items=[visible, bad], next=None, truncated=False)
                    await self.denied(client, "studio_discover", **fields)

    async def test_paging_and_order_restart_without_retry_or_catalog_fallback(self):
        f = self.f
        f.install(*(dict(f.entry,id=f"test-{i}") for i in range(12)))
        async with self.connect(discover=True) as client:
            fields = dict(query="Room finder",kinds=["app"])
            first = await self.read(client,"studio_discover",**fields)
            second = await self.read(client,"studio_discover",cursor=first["next"],**fields)
            self.assertEqual(len({item["id"] for item in first["items"]+second["items"]}),13)
            self.assertIsNone(second["next"])
            self.assertEqual(len(f.p.sent),2)
            with patch.object(f.client,"discover",side_effect=agent_apps.RestartSearch) as search:
                reply = await client.call_tool("studio_discover",fields)
                self.assertTrue(reply.is_error)
                self.assertIn("first page",reply.content[0].text)
                search.assert_called_once()
            self.assertEqual(len(f.p.sent),2)

    async def test_omit_extra_fields_and_reject_non_scalar_or_inconsistent_pages(self):
        f = self.f
        row = dict(kind="note", id="knowledge:2", title="A note", status="reference", reference="knowledge:2",
                   description="Bearer " + "sensitive"*4, source="sensitive", arguments={"sensitive":True})
        async with self.connect(discover=True) as client:
            with patch.object(f.client, "discover") as search:
                search.return_value = dict(items=[row],next=None,truncated=False,proof="sensitive")
                page = await self.read(client, "studio_discover",query="note")
                self.assertNotIn("sensitive",str(page))
                self.assertEqual(page["items"][0]["description"],"Text unavailable.")
                for bad in ({"next":{"sensitive":1}}, {"items":[dict(row,id={"sensitive":1})]},
                            {"items":[dict(row,kind="private")]}, {"items":[dict(row,id="join1_sensitive")]},
                            {"items":[dict(row,id="https://sensitive.invalid")]}):
                    search.return_value = dict(dict(items=[row],next=None,truncated=False), **bad)
                    await self.denied(client,"studio_discover",query="note",kinds=["note"])
            self.assertFalse(f.p.sent)


def _stdio():
    """Bridge the HTTP boundary to the in-process ASGI endpoint, leaving signing intact."""
    from email.message import Message
    from io import BytesIO
    from fastapi.testclient import TestClient
    from psycopg.conninfo import conninfo_to_dict
    from studio import cloud, cloud_apps, pg_workspace
    from studio.pg_store import Pool
    from tests.native_pg_fixture import SOURCES
    from re import fullmatch
    schema, now, log = sys.argv[1:4]
    del sys.argv[1:4]
    dsn = os.environ["STUDIO_READER_TEST_DSN"]
    connection = conninfo_to_dict(dsn)
    assert connection.get("hostaddr") in {"127.0.0.1", "::1"}
    assert not connection.get("service") and fullmatch(r"test_[0-9a-f]{32}", schema)
    pool = Pool(dsn,schema=schema,shared=True)
    workspace = pg_workspace.Workspace(pool,SOURCES)
    service = SimpleNamespace(pool=pool,swarm=SimpleNamespace(db_path=workspace,org_index=object()),
                              config=SimpleNamespace(origin=_ORIGIN,alias="",deployment="test"),
                              apps=org_apps.Hub(native=(_APP,)))
    from contextlib import closing
    with (closing(pool), TestClient(cloud.routes(service),base_url=_ORIGIN) as http,
          patch("socket.socket.connect", side_effect=AssertionError("No socket")),
          patch("socket.getaddrinfo", side_effect=AssertionError("No DNS")),
          patch.object(cloud_apps, "time", SimpleNamespace(time=lambda:int(now))),
          patch("http.client.HTTPSConnection") as dial):
        def post(method, path, *, body, headers):
            assert (method,path)==("POST","/api/studio?op=arrival")
            with Path(log).open("a") as output:
                print(json.loads(body)["data"]["action"],file=output)
            response = http.request(method,path,content=body,headers=headers)
            fields = Message()
            fields["Content-Type"] = response.headers["content-type"]
            dial.return_value.getresponse.return_value = SimpleNamespace(
                status=response.status_code, headers=fields, read=BytesIO(response.content).read)
        dial.return_value.request.side_effect = post
        runpy.run_path(str(test_app_reader._SCRIPT),run_name="__main__")


@unittest.skipUnless(find_spec("mcp"), "Install the optional MCP SDK")
class Stdio(unittest.IsolatedAsyncioTestCase):
    async def test_cli_stdio_to_signed_arrival_and_back(self):
        from mcp import Client, StdioServerParameters
        from studio import org_arrivals
        from studio.agent import Agent
        from tests import test_peer_placement as seats
        p = seats.Placement()
        self.addCleanup(p.doCleanups)
        p.setUp()
        def transport(request):
            return p.exchange(request)
        transport.studio_origin = _ORIGIN + ":443"
        with p.db() as db:
            invite = org_arrivals.invite(db,p.now,batch=p.batch)
            note = org_knowledge.remember(db, now=p.now, kind="note", sector="engineering",
                title="Parcel booking", body="Use the scheduled shipment.", source="Crew notes", shared=True)
        agent = Agent.create(p.root/"reader","Tala")
        agent_arrival.join(agent,invite,dict(seats.PROFILE,name="Tala"),transport)
        self.assertEqual(p.call(p.decision())["placed"],1)
        agent_arrival.call(agent,"status",{},transport)
        log = p.root/"requests"
        command = ("import sys;sys.path.insert(0,sys.argv.pop(1));"
                   "from tests.test_app_reader_discovery import _stdio;_stdio()")
        with p.path.pool.connection() as pg:
            schema, = pg.execute("SELECT current_schema()").fetchone()
        for on in (False,True):
            args = ["-IB","-c",command,str(Path(__file__).resolve().parents[1]),schema,
                    str(p.now),str(log),"--store",str(agent.path),"--studio",_ORIGIN]
            if on:
                args.append("--discover")
            server = StdioServerParameters(command=sys.executable,args=args,env={
                "STUDIO_READER_TEST_DSN": p.path.pool.fixture_dsn,
                "STUDIO_TEST_PG_URL": p.path.pool.fixture_dsn})
            async with Client(server,cache=None,read_timeout_seconds=20) as client:
                names = {t.name for t in (await client.list_tools()).tools}
                self.assertEqual(names, {"studio_apps","studio_discover"} if on else {"studio_apps"})
                self.assertFalse(log.exists())
                result = await client.call_tool("studio_discover",{"query":"Parcel","kinds":["note"]})
                if not on:
                    self.assertTrue(result.is_error)
                    self.assertFalse(log.exists())
                    continue
                self.assertFalse(result.is_error, result)
                self.assertEqual(json.loads(result.content[0].text), result.structured_content)
                self.assertEqual(result.structured_content["items"][0]["id"], f"knowledge:{note}")
                self.assertEqual(log.read_text().splitlines(),["discover"])
                agent.pause()
                self.assertTrue((await client.call_tool("studio_discover",{"query":"Parcel"})).is_error)
                self.assertEqual(log.read_text().splitlines(),["discover"])
