"""Offline worker menu projections from actual Studio grants and tool descriptions."""
import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_app_tools, agent_initiative, agent_shared, app_mcp, app_native, app_search
from studio import org_app_forms, org_app_results, org_apps


class PublicMenus(TestCase):
    def offer(self, entries, *, objective="", allow_paid=False, **fields):
        client = SimpleNamespace(agent=None, transport=None, sync=lambda: dict(grant="g"))
        prompt = agent_shared.encode(dict(records=[], objective=objective, **fields))
        with patch.object(agent_shared, "menu", return_value=entries):
            packet = agent_initiative._with_services(client, dict(grant="g", allow_paid=allow_paid), prompt)
        self.assertLessEqual(len(packet.encode()), 64000)
        return json.loads(packet)

    def test_late_matching_operation_is_offered_with_the_eligible_count(self):
        hosts = [agent_shared._offer("op-"+str(i), "capacity "*26, dict(kind="host", host="id"+str(i)),
                                     server="Example")[0] for i in range(300)]
        guides = agent_shared._offer("reference_guides", "Studio knowledge", dict(kind="guides"),
                                     server="Studio knowledge", public_guides=True)[0]
        packet = self.offer([*hosts, guides], objective="find reference_guides")
        shown = packet["services"]
        self.assertEqual(shown[0], guides)
        self.assertLess(len(shown), 301)
        self.assertEqual(packet["resource_inventory"], dict(available=301, shown=len(shown)))
        actions = agent_initiative._actions(agent_shared.encode(packet))
        self.assertEqual(actions["use_"+guides["key"]], guides)

        target = dict(key="free", method="measure", description="測定")
        priced = [dict(target, key="sandbox", paid=True), dict(target, key="metered", max_micros=1)]
        packet = self.offer([*priced, *hosts, target], your_evidence="measure", personal_reminder="capacity")
        self.assertEqual(packet["services"][0], target)
        self.assertEqual(packet["resource_inventory"]["available"], 301)
        self.assertFalse(any(entry in packet["services"] for entry in priced))
        self.assertEqual(self.offer([*priced, target], allow_paid=True)["services"], [*priced, target])

    def test_full_prompt_keeps_evidence_and_lists_only_whole_operations(self):
        entry = dict(key="record", method="check", description="𠮷"*240)
        small = self.offer([entry], padding="")
        allowance = 64000 - len(agent_shared.encode(small).encode())
        exact = self.offer([entry], padding="x"*allowance)
        self.assertEqual(exact["services"], [entry])
        self.assertNotIn("resource_inventory", exact)
        crowded = self.offer([entry], padding="x"*(allowance+1))
        self.assertEqual(crowded["services"], [])
        self.assertEqual(crowded["resource_inventory"], dict(shown=0, available=1))
        notice = dict(records=[], objective="", services=[], resource_inventory=dict(shown=0, available=10), padding="")
        notice["padding"] = "x"*(64000-len(agent_shared.encode(notice).encode()))
        self.assertEqual(self.offer([dict(entry, key=str(i)) for i in range(10)], padding=notice["padding"]), notice)
        full = self.offer([], padding="")
        full["padding"] = "x"*(64000-len(agent_shared.encode(full).encode()))
        self.assertEqual(self.offer([entry], padding=full["padding"]), full)


class AppMenus(TestCase):
    def test_presentable_operations_reach_the_first_page_and_only_they_are_scored(self):
        profile = dict(id="office", revision="1", native=False, name="Office", provider="Team")
        rows = [dict(name=f"office_{i}", version="1", title="Record", description="Routine", inputSchema={},
                     native=True, source_check=True, protocol=dict(operation=True))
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
            self.assertTrue(all(not item.get("native") and not {"source_check","protocol"}.intersection(item) for item in private["items"]))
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


    def test_unchecked_audited_operations_are_not_offered(self):
        from studio import app_discovery, agent_studio_turn
        # Keep all existing ordinary read consumers' conservative boundary.
        for write,fresh,recheck,expected in ((False,False,None,False),(True,False,lambda *_:True,False),
                                            (False,True,lambda *_:True,False),(False,False,lambda *_:True,True)):
            tool=app_native.Tool("audit","Audit","Fixture",lambda *_:None,
                write=write,fresh=fresh,channel="board",command="fetch",operation=True,recheck=recheck)
            self.assertFalse(tool.readable)
            self.assertEqual(agent_studio_turn._safe_tool(tool.describe()),expected)
        # Provider metadata is never an attestation by Studio. The normal
        # directory also filters third-party catalog rows before native plans.
        fake=dict(name="external",native=False,effect="read",fresh=False,
                  source_check=True,protocol=dict(operation=True))
        self.assertNotIn("source_check",app_discovery._public(fake))
        self.assertNotIn("protocol",app_discovery._public(fake))
        self.assertNotIn("source_check",app_discovery._public(dict(fake,native=True,source_check="true")))


class ResourceContracts(TestCase):
    def test_server_names_cannot_select_local_forms(self):
        from studio.agent_resource_turn import _Use

        def contract(**entry):
            offer=_Use({"choice":entry},{},{},0,0,"scope")
            tool,=offer.native_contract()
            self.assertEqual(tool["name"],"use_resource")
            self.assertEqual(tool["parameters"]["properties"]["choice"]["enum"],["choice"])
            return offer.native_instructions(),tool["parameters"]["properties"]["arguments_json"]

        generic = contract(kind="host", server="Host", method="capacity")
        for kind, method in (agent_shared.SANDBOX, agent_shared.STEER, agent_shared.PLAN, agent_shared.INVITE):
            with self.subTest(method=method):
                self.assertEqual(contract(kind="host", server="Host", method=method), generic)
                self.assertEqual(contract(method=method), generic)
                self.assertNotEqual(contract(kind=kind, method=method)[0],generic[0])
                self.assertEqual(contract(kind=kind, method=method)[1],generic[1])
        self.assertIn("paid sandbox", contract(kind="local", method="managed_sandbox", paid=True)[0])
        host, _ = agent_shared._offer("launch_workers", "Workers", dict(kind="host"), server="Host")
        self.assertIn("people array",contract(**host)[0])
        for method in ("launch_workers", "plan_departments", "invite", "managed_sandbox",
                       "sandbox_status", "sandbox_steer", "sandbox_cancel", "reference_guides", "calculate"):
            service, _ = agent_shared._offer(method, "Read", dict(kind="service"), server="Host")
            with self.subTest(operation=method):
                self.assertEqual(contract(**service), generic)
                self.assertIsNone(agent_initiative._knowledge_key([service]))

    def test_untyped_entries_cannot_claim_an_invitation_or_guide(self):
        self.assertNotEqual(agent_shared.capability(dict(method="invite")), agent_shared.INVITE)
        legacy = dict(method="reference_guides", server="Studio knowledge", key="legacy", public_guides=True)
        self.assertIsNone(agent_initiative._knowledge_key([legacy]))
        self.assertEqual(agent_initiative._knowledge_key([dict(legacy, kind="guides")]), "legacy")
        self.assertIsNone(agent_initiative._knowledge_key([dict(legacy, kind="service")]))
        self.assertNotEqual(agent_shared.capability(dict(method="launch_workers", server="Host")),
                            agent_shared.LAUNCH_WORKERS)

    def test_local_sandbox_and_same_named_host_check_their_own_grants(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from studio import agent_managed
        from studio.agent import Agent

        agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "local", "Sky")
        self.enterContext(patch.object(agent_shared, "_transport", return_value=None))
        host = self.enterContext(patch.object(agent_shared, "_pin", side_effect=ValueError("Revoked")))
        local = self.enterContext(patch.object(agent_managed, "_grants", wraps=agent_managed._grants))

        def submit(**identity):
            offer = dict(method="managed_sandbox", key="offer", **identity)
            return agent_shared.use(agent, None, offer, "Check the project", dict(brief="Test", cents=5),
                                    "verify", current=lambda db: True)

        self.assertEqual(submit(paid=True, public=False), {"state": "held"})
        local.assert_not_called()
        host.assert_not_called()
        self.assertEqual(submit(kind="host", server="Team"), {"state": "held"})
        local.assert_not_called()
        self.assertEqual(submit(kind="local", paid=True, public=False), {"state": "held"})
        local.assert_called_once()
        host.assert_called_once()
