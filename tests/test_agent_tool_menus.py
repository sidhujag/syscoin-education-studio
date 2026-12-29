"""Offline worker menu projections from actual Studio grants and tool descriptions."""
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_app_tools, app_mcp, app_native, app_search, org_app_forms, org_app_results, org_apps


class AppMenus(TestCase):
    def test_presentable_operations_reach_the_first_page_and_only_they_are_scored(self):
        profile = dict(id="office", revision="1", native=False, name="Office", provider="Team")
        rows = [dict(name=f"office_{i}", version="1", title="Record", description="Routine", inputSchema={})
                for i in range(49)]
        names = [r["name"] for r in rows]
        access = org_apps.Access(org_apps.Installation(profile, {}, {}), "agent", (),
                                 dict(invoke=names, present=names[-1:]), dict(enabled=True, epoch=0))
        hub = SimpleNamespace(access=lambda *_: access)
        session = SimpleNamespace(question=None, transaction=lambda: nullcontext((None, 0, hub)),
                                  scores=Mock(return_value=None))
        request = org_app_results.Remote(access, dict(action="tools", app="office", query="office"))
        self.enterContext(patch.object(org_app_forms, "signer", return_value=None))
        with patch.object(app_mcp, "discovery", return_value=rows):
            private = request.resolve(session)
            self.assertEqual(len(private["items"]), 12)
            self.assertTrue(all(not item["present"] for item in private["items"]))
            session.question = dict(event=1)
            guided = request.resolve(session)
        self.assertEqual([row["name"] for row in session.scores.call_args.args[0]], names[-1:])
        self.assertIsNone(guided["next"])
        shown, offer = agent_app_tools.menu(guided, {}, app=profile)
        self.assertEqual(shown["choices"]["inspect:1"]["operation"], names[-1])
        self.assertEqual(list(offer.methods), ["inspect:1"])

    def test_native_directory_keeps_reads_and_follows_without_offering_changes(self):
        ctx = app_native.Context(None, 0, "agent")
        choices = [app_native.Tool(name, name, "Detail", None, **options) for name, options in (
            ("write", dict(write=True)), ("approve", dict(fresh=True)),
            ("fetch", dict(channel="board", operation=True)), ("status", {}))]

        def directory(guided, tools=choices, follow=False):
            app = app_native.App("local", "Local", "Operations", lambda _: tools, changes=follow)
            hub = org_apps.Hub().read()
            hub.context, hub.native, hub._subject = ctx, {app.id: app}, ("agent",)
            hub.principal = lambda *_: (None, {})
            listings = hub.listings(None, 0, ctx.actor, dict(action="catalog"), describe=True, guided=guided)
            return list(app_search._directory(ctx, listings, {"operation", "app"}))

        self.assertEqual(len(directory(False)), 5)
        self.assertEqual([r.get("operation") for r in directory(True)], [None, "status"])
        self.assertEqual(directory(True, choices[:-1]), [])
        self.assertEqual([r["kind"] for r in directory(True, choices[:-1], follow=True)], ["app"])


class ResourceContracts(TestCase):
    def test_server_names_cannot_select_local_forms(self):
        from studio.agent_resource_turn import _Use

        def contract(**entry):
            guide, schema = _Use({"choice": entry}, {}, {}, 0, 0, "scope").contract()
            return guide, schema["properties"]["arguments"]

        generic = contract(server="Host", method="capacity")
        for method in ("managed_sandbox", "sandbox_steer", "plan_departments", "invite"):
            with self.subTest(method=method):
                self.assertEqual(contract(server="Host", method=method), generic)
                self.assertIn("anyOf", contract(method=method)[1])
        self.assertIn("paid sandbox", contract(method="managed_sandbox", paid=True)[0])
        self.assertIn("people", contract(method="launch_workers", server="Host")[1]["anyOf"][1]["properties"])

    def test_local_sandbox_and_same_named_host_check_their_own_grants(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio import agent_managed, agent_shared
        from studio.agent import Agent

        agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "local", "Sky")
        self.enterContext(patch.object(agent_shared, "_transport", return_value=None))
        host = self.enterContext(patch.object(agent_shared, "_pin", side_effect=ValueError("Revoked")))
        local = self.enterContext(patch.object(agent_managed, "_grants", wraps=agent_managed._grants))

        def submit(**identity):
            offer = dict(method="managed_sandbox", key="offer", **identity)
            return agent_shared.use(agent, None, offer, "Check the project", dict(brief="Test", cents=5),
                                    "verify", current=lambda db: True)

        self.assertEqual(submit(server="Team"), {"state": "held"})
        local.assert_not_called()
        self.assertEqual(submit(paid=True, public=False), {"state": "held"})
        local.assert_called_once()
        host.assert_called_once()
