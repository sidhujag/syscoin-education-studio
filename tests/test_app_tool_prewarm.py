"""Signed app menu searches may warm only the authorized list of public descriptions."""
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, app_semantics as sem, org_semantic
from tests.borrowed_fixture import setup_fixture
from tests import test_app_prewarm, test_studio_apps


class ToolPrewarm(TestCase):
    def setUp(self):
        self.f = f = setup_fixture(self,test_studio_apps.Apps())
        self.local = test_app_prewarm.Local()
        f.service.swarm.org_index = org_semantic.Index(self.local)
        self.enterContext(patch.dict(sem._VECTORS, clear=True))
        self.enterContext(patch.object(sem, "_STOP", Event()))
        self.enterContext(patch.object(sem, "_WORKER", None))
        self.addCleanup(self.drain)
        rows = [dict(test_studio_apps.TOOL, name=f"seat_{i}", title=f"Seat plan {i}",
                     inputSchema={"properties": {"private_field": {"type": "string"}}})
                for i in range(35)]
        f.discovery.return_value = rows + [dict(test_studio_apps.TOOL, name="hidden", title="private_tool")]
        f.entry["access"][f.key] = dict(invoke=[row["name"] for row in rows])
        f.install()
        app, = f.client.catalog()["items"]
        self.app = f.client.preferences(app, enabled=True)

    def drain(self):
        self.local.resume.set()
        if sem._WORKER:
            sem._WORKER.join(3)
            self.assertFalse(sem._WORKER.is_alive())
        self.assertFalse(sem._PENDING)
        self.f.transport.assert_not_called()

    def test_one_list_per_request_and_only_public_text(self):
        self.local.resume.clear()
        first = self.f.client.tools(self.app, "Somewhere quiet", inputs=["private_field"])
        self.assertEqual(first, dict(items=[], next=None, warming=True))
        self.assertTrue(self.local.entered.wait(2))
        self.drain()
        self.assertEqual(self.f.discovery.call_count, 1)
        self.assertEqual(self.local.queries, [])
        self.assertEqual([len(batch) for _, batch, _ in self.local.background], [8, 8, 3])
        texts = str((self.local.foreground, self.local.background))
        self.assertNotIn("private", texts)
        self.assertNotIn("Somewhere quiet", texts)
        second = self.f.client.tools(self.app, "Somewhere quiet")
        self.assertEqual(self.f.discovery.call_count, 2)
        self.assertEqual(self.local.queries, ["Somewhere quiet"])
        self.assertTrue(second["items"])
        self.assertNotIn("warming", second)
        self.assertNotIn("private", str(second))

    def test_literal_and_continuation_keep_their_order(self):
        tools = self.f.client.tools
        self.assertEqual(tools(self.app, "seat_30")["items"][0]["name"], "seat_30")
        self.assertIsNone(sem._WORKER)
        self.local.resume.clear()
        first = tools(self.app, "Seat plan")
        self.assertEqual(first["next"], 12)
        second = tools(self.app, "Seat plan", cursor=first["next"])
        self.assertEqual(set(second), {"items", "next"})
        self.drain()
        self.assertEqual(tools(self.app, "Seat plan", cursor=first["next"]), second)
        hybrid = tools(self.app, "Seat plan")
        self.f.service.swarm.org_index = object()
        self.assertRaises(agent_apps.RestartSearch, tools, self.app, "Seat plan", cursor=hybrid["next"])

    def test_catalog_warms_listed_descriptions_without_contacting_providers(self):
        catalog = self.f.client.catalog
        public = [dict(self.f.entry, id=f"desk{i}", name=f"Office {i}") for i in range(30)]
        hidden = dict(self.f.entry, id="secret", name="Unlisted office", access={})
        self.f.install(*public, hidden)
        self.local.resume.clear()
        first = catalog("Somewhere quiet")
        self.assertTrue(first["warming"])
        self.assertTrue(self.local.entered.wait(2))
        self.drain()
        self.assertNotIn("Unlisted office", str((self.local.foreground, self.local.background)))
        self.assertFalse(self.local.queries)
        second = catalog("Somewhere quiet")
        self.assertTrue(second["items"])
        self.assertFalse(second.get("warming"))
        self.f.discovery.assert_not_called()

    def test_withdrawal_before_recheck_does_not_fetch_again(self):
        self.local.resume.clear()
        self.assertTrue(self.f.client.tools(self.app, "Somewhere quiet")["warming"])
        self.assertTrue(self.local.entered.wait(2))
        del self.f.entry["access"][self.f.key]
        self.f.install()
        self.drain()
        self.assertRaises((ValueError, PermissionError), self.f.client.tools, self.app, "Somewhere quiet")
        self.assertEqual(self.f.discovery.call_count, 1)
