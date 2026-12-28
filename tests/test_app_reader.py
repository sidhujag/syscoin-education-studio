"""Ordinary MCP reads against a real signed placement and disposable Studio store."""
from importlib.util import find_spec
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

from studio import agent_apps, agent_arrival, agent_models
from tests.borrowed_fixture import setup_fixture
from tests import test_studio_apps as fixture


_SCRIPT = Path(__file__).resolve().parents[1] / "ops/apps/studio-reader/server.py"


@unittest.skipUnless(find_spec("mcp"), "Install the optional MCP SDK")
class StudioReader(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.make = runpy.run_path(str(_SCRIPT))["make_server"]
        self.f = f = setup_fixture(self,fixture.Apps())
        self.enterContext(patch.object(agent_models, "complete", side_effect=AssertionError("No inference")))
        f.p.sent.clear()

    def connect(self, reader=None, **options):
        from mcp import Client
        server = self.make(reader or self.f.client, **options)
        return Client(server, cache=None)

    async def read(self, client, tool, **args):
        reply = await client.call_tool(tool, args)
        self.assertFalse(reply.is_error, reply)
        text, = reply.content
        self.assertEqual(json.loads(text.text), reply.structured_content)
        return reply.structured_content

    async def denied(self, client, tool, **args):
        reply = await client.call_tool(tool, args)
        self.assertTrue(reply.is_error)
        self.assertIsNone(reply.structured_content)
        self.assertNotIn("sensitive", str(reply))

    def publish(self, *destinations):
        target = self.f.open()
        self.f.api(dict(fixture.CALL, **target))
        events = []
        for destination in destinations:
            fields = dict(source=fixture.REQ, destination=destination, **target)
            review = self.f.api(dict(action="preview", **fields))
            data = dict(action="share", mode="live", request_id=agent_apps.request_id(),
                        stamp=review["stamp"], **fields)
            events.append(self.f.api(data)["item"]["event"])
        return events

    async def test_discovery_idle_and_default_view_limited_to_filtered_metadata(self):
        f = self.f
        f.install(*(dict(f.entry, id=f"other-{i}") for i in range(12)))
        async with self.connect() as client:
            tool, = (await client.list_tools()).tools
            self.assertEqual(tool.name, "studio_apps")
            self.assertTrue(tool.annotations.read_only_hint)
            self.assertFalse(tool.input_schema["additionalProperties"])
            self.assertEqual(set(tool.input_schema["properties"]), {"query", "cursor", "filter"})
            self.assertFalse(f.p.sent)
            self.assertFalse((await self.read(client, tool.name, filter="enabled"))["items"])
            first = await self.read(client, tool.name, query="Room finder")
            second = await self.read(client, tool.name, query="Room finder", cursor=first["next"])
            rows = first["items"] + second["items"]
            self.assertEqual(len({item["id"] for item in rows}), 13)
            self.assertEqual(set(rows[0]), {"id", "name", "provider", "revision", "enabled", "pinned", "subscribed"})
            self.assertEqual([m["data"]["action"] for m in f.p.sent], ["catalog"] * 3)
            f.discovery.assert_not_called()
            f.transport.assert_not_called()

    async def test_no_authority_or_target_in_tool_arguments_and_no_fallback(self):
        f = self.f
        async with self.connect(thread="owner", receipts=True) as client:
            names = {t.name for t in (await client.list_tools()).tools}
            self.assertEqual(names, {"studio_apps", "studio_receipt", "studio_shared"})
            for name, args in (("studio_apps", {"actor": "sensitive"}), ("studio_apps", {"store": "sensitive"}),
                               ("studio_shared", {"thread": f.room.thread}), ("studio_shared", {"root": 7}),
                               ("studio_shared", {"cursor": True}), ("studio_receipt", {"request_id": "sensitive"})):
                await self.denied(client, name, **args)
            self.assertFalse(f.p.sent)
            with patch.object(f.client, "catalog", side_effect=OSError("sensitive path")) as failed:
                await self.denied(client, "studio_apps")
                failed.assert_called_once()
            for thread, root in (("owner", 2), ("owner:other", 0), (None, 2), ("group:1", -1)):
                self.assertRaises(ValueError, self.make, f.client, thread=thread, root=root)

    async def test_exact_thread_only_rechecks_shared_source_and_permissions(self):
        f = self.f
        root = f.room.post()["event_id"]
        target = dict(f.dest, root=root)
        _, event = self.publish(f.dest, target)
        async with self.connect(**target) as client:
            for enabled in (False, True, False):
                app, = f.client.catalog()["items"]
                f.client.preferences(app, enabled=enabled)
                item, = (await self.read(client, "studio_shared"))["items"]
                self.assertEqual((item["event"], item["summary"]), (event, fixture.ANSWER["summary"]))
                self.assertEqual(set(item), {"event", "app", "name", "provider", "author", "mode", "summary"})
            f.entry["access"]["owner"] = dict(fixture.GRANT, present=[])
            f.install()
            self.assertFalse((await self.read(client, "studio_shared"))["items"])
            f.p.share(False)
            await self.denied(client, "studio_shared")
            self.assertEqual(len(f.calls), 1)

    async def test_receipt_state_only_even_when_private_data_is_available(self):
        f = self.f
        app, = f.client.catalog()["items"]
        f.client.preferences(app, enabled=True)
        op, = f.client.tools(app)["items"]
        f.client.call(app, op, fixture.CALL["arguments"], request_id=fixture.REQ)
        fields = dict(app=app["id"], revision=app["revision"], request_id=fixture.REQ)
        async with self.connect(receipts=True) as client:
            self.assertEqual(await self.read(client, "studio_receipt", **fields), {"state": "succeeded"})
            f.client.preferences(app, enabled=False)
            self.assertEqual(await self.read(client, "studio_receipt", **fields), {"state": "withheld"})
            del f.entry["access"][f.key]
            f.install()
            await self.denied(client, "studio_receipt", **fields)
            self.assertFalse((await self.read(client, "studio_apps"))["items"])
            self.assertEqual(len(f.calls), 1)

    async def test_native_receipt_can_be_missing_then_cancelled_without_invoking(self):
        from studio import app_knowledge, org_apps
        f = self.f
        f.service.apps = f.service.swarm.org_apps = org_apps.Hub(native=(app_knowledge.APP,))
        app, = f.client.catalog()["items"]
        key = agent_apps.request_id()
        fields = dict(app=app["id"], revision=app["revision"], request_id=key)
        async with self.connect(receipts=True) as client:
            self.assertEqual(await self.read(client, "studio_receipt", **fields), {"state": "not_recorded"})
            self.assertEqual(f.client.cancel_pending(app, key)["state"], "cancelled")
            self.assertEqual(await self.read(client, "studio_receipt", **fields), {"state": "cancelled"})
            self.assertEqual({t.name for t in (await client.list_tools()).tools}, {"studio_apps", "studio_receipt"})
            f.p.share(False)
            await self.denied(client, "studio_receipt", **fields)
        f.transport.assert_not_called()

    async def test_unconfirmed_receipt_stays_uncertain_and_unknown_states_are_refused(self):
        f = self.f
        app, = f.client.catalog()["items"]
        f.client.preferences(app, enabled=True)
        op, = f.client.tools(app)["items"]

        def lose(*args, before_call):
            f.invoke(*args, before_call=before_call)
            raise TimeoutError()

        f.transport.side_effect = lose
        f.client.call(app, op, fixture.CALL["arguments"], request_id=fixture.REQ)
        fields = dict(app=app["id"], revision=app["revision"], request_id=fixture.REQ)
        async with self.connect(receipts=True) as client:
            self.assertEqual(await self.read(client, "studio_receipt", **fields), {"state": "unconfirmed"})
            with patch.object(f.client, "receipt", return_value={"state": "sensitive"}):
                await self.denied(client, "studio_receipt", **fields)
        self.assertEqual(len(f.calls), 1)

    async def test_new_placement_needs_its_own_grant_and_group_membership(self):
        f, p = self.f, self.f.p
        self.publish(f.dest)
        new = p.submit("Rin Morgan")
        self.assertRaises(ValueError, agent_apps.Client, new, p.exchange)
        p.call(p.decision("additional-placement"))
        agent_arrival.call(new, "status", {}, p.exchange)
        async with self.connect(agent_apps.Client(new, p.exchange), **f.dest) as client:
            self.assertFalse((await self.read(client, "studio_apps"))["items"])
            f.entry["access"]["agent:" + agent_arrival.public_key(new)] = {}
            f.install()
            meta, = (await self.read(client, "studio_apps"))["items"]
            self.assertFalse(meta["enabled"])
            await self.denied(client, "studio_shared")
            new.pause()
            before = len(p.sent)
            await self.denied(client, "studio_apps")
            new.resume()
            await self.denied(client, "studio_apps")
            self.assertEqual(len(p.sent), before)

    async def test_owner_fallback_omits_credentials_and_hidden_structured_data(self):
        f = self.f
        fake = dict(summary="Bearer " + "sensitive" * 4, data=dict(private="sensitive", days=["A", "B"]))
        with patch.object(fixture, "ANSWER", fake):
            self.publish(dict(thread="owner:" + f.client.member, root=0))
        async with self.connect(thread="owner") as client:
            page = await self.read(client, "studio_shared")
            self.assertNotIn("sensitive", str(page))
            self.assertEqual(page["items"][0]["summary"], "Summary unavailable.")

    async def test_interrupted_hybrid_catalog_advises_restart_instead_of_an_empty_page(self):
        from studio import app_semantics
        f = self.f
        f.install(*(dict(f.entry, id=f"other-{i}") for i in range(12)))
        query = "Find room"
        items = f.client.catalog()["items"]
        scores = {app_semantics.key(items[-1], query): .9}
        lookup = self.enterContext(patch("studio.cloud_apps._Session.scores", return_value=scores))
        async with self.connect() as client:
            first = await self.read(client, "studio_apps", query=query)
            self.assertEqual(first["items"][0]["id"], items[-1]["id"])
            lookup.return_value = {}
            stale = await client.call_tool("studio_apps", dict(query=query, cursor=first["next"]))
            self.assertTrue(stale.is_error)
            self.assertIsNone(stale.structured_content)
            self.assertIn("first page", stale.content[0].text)
            new = await self.read(client, "studio_apps", query=query)
            self.assertEqual(new["next"], 12)
            self.assertEqual(new["items"][0]["id"], items[0]["id"])
