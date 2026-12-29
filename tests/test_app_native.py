"""Private, opt-in work through the same portal and signed Apps requests."""
from contextlib import closing
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, app_native, org_apps, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_studio_apps


class NativeApps(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self,test_studio_apps.Apps())
        self.service, self.p = f.service, f.p
        self.service.swarm.org_index = object()
        self.source = "Private version at enrollment"
        self.scope = "original"
        self.exposed = True
        self.checks = []
        self.effects = []
        self.app = app_native.App("studio.preview", "Preview", "Check a revision.", self.offer,
                                  changes=self.changed)
        self.install()
        self.client = f.client
        self.profile = self.client.catalog()["items"][0]
        self.assertEqual(self.profile["id"], self.app.id)
        self.tool, = self.client.tools(self.profile)["items"]

    def install(self, *extra, path=""):
        self.service.apps = org_apps.Hub(path, owner="owner", native=(self.app, *extra))

    def tearDown(self):
        self.f.discovery.assert_not_called()
        self.f.transport.assert_not_called()

    def changed(self, ctx):
        self.checks.append(ctx.actor)
        return self.source

    def offer(self, ctx):
        if self.exposed and not ctx.human:
            yield app_native.Tool("check", "Check the source", "Read this version.", self.execute,
                                  scope=self.scope, inputs={"detail": {"type": "boolean"}})

    def execute(self, ctx, args):
        self.effects.append((ctx.actor, ctx.request_id))
        return app_native.Reply(self.source, {"source": self.source, "actor": ctx.actor})

    def change(self, **settings):
        self.profile = self.client.preferences(self.profile, **settings)
        return self.profile

    def owner(self, action, **args):
        item = self.app.profile()
        return self.f.api(dict(action=action, app=item["id"], revision=item["revision"], **args))

    def test_new_install_does_not_subscribe_or_read_and_no_app_wakes_on_pin(self):
        self.assertTrue(self.profile["enabled"])
        self.assertFalse(self.profile["subscribed"])
        self.assertFalse(self.profile["pinned"])
        self.change(pinned=True)
        self.assertFalse(self.client.updates().get("following"))
        self.assertFalse(self.client.changes())
        self.assertEqual(self.f.api(dict(action="catalog"), "guest")["items"], [])
        self.assertEqual((self.checks, self.effects), ([], []))

    def test_personal_pins_and_notices_leave_the_background_grant_alone(self):
        def epoch():
            with self.p.db() as db:
                return org_apps.availability(db, "owner", self.app.id)

        self.assertEqual(epoch(), 0)
        self.owner("preferences", pinned=True)
        self.owner("preferences", subscribed=True)
        self.owner("preferences", pinned=False, subscribed=False)
        self.change(enabled=False)
        self.assertEqual(epoch(), 0)
        self.owner("preferences", enabled=False)
        self.assertIsNone(epoch())
        self.owner("preferences", enabled=True)
        self.assertGreater(epoch(), 0)

    def test_only_confirmed_current_notices_advance_and_only_for_one_subscriber(self):
        self.change(subscribed=True)
        self.owner("preferences", subscribed=True)
        self.assertFalse(self.client.changes())
        self.source = "Private change one"
        first, = self.client.changes()
        self.assertEqual(set(first), {"app", "name", "revision", "stamp"})
        self.assertNotIn("Private", str(first))
        reopened = agent_apps.Client(self.f.agent, self.p.exchange)
        self.assertEqual(reopened.changes(), [first])
        self.source = "Private change two"
        with self.assertRaises(ValueError):
            reopened.acknowledge(first)
        second, = reopened.changes()
        self.assertNotEqual(first["stamp"], second["stamp"])
        for _ in range(2):
            self.assertTrue(reopened.acknowledge(second)["acknowledged"])
        self.assertFalse(self.client.changes())
        owner, = self.f.api(dict(action="changes"))["items"]
        self.assertNotEqual(owner["stamp"], second["stamp"])
        self.assertRaises(ValueError, self.client.acknowledge, owner)
        self.assertFalse(self.effects)

    def test_reconnecting_after_unfollow_cannot_accept_an_older_ack(self):
        self.change(subscribed=True)
        self.source = "Build complete"
        old, = self.client.changes()
        self.change(subscribed=False)
        self.source = "Build queued"
        self.change(subscribed=True)
        self.assertFalse(self.client.changes())
        self.source = "Build complete"
        new, = self.client.changes()
        self.assertRaises(ValueError, self.client.acknowledge, old)
        self.assertNotEqual(old, new)
        self.assertEqual([new], self.client.changes())

    def test_pause_and_revision_keep_individual_opt_out_without_delivering_older_events(self):
        self.change(subscribed=True, pinned=True)
        self.source = "New record"
        old, = self.client.changes()
        state = self.change(enabled=False)
        self.assertFalse(any(state[key] for key in ("enabled", "pinned", "subscribed")))
        self.checks.clear()
        self.assertFalse(self.client.changes())
        self.assertRaises(ValueError, self.client.acknowledge, old)
        self.assertRaises(ValueError, self.client.call, state, self.tool, {}, request_id=agent_apps.request_id())
        self.app = replace(self.app, revision="2")
        self.install()
        item, = self.client.catalog()["items"]
        self.assertFalse(item["enabled"])
        self.assertTrue(self.f.api(dict(action="catalog"))["items"][0]["enabled"])
        self.assertEqual((self.checks, self.effects), ([], []))

    def test_silent_during_loss_of_scope_and_no_previous_contact_for_a_new_app_version(self):
        self.change(subscribed=True)
        self.source = "Only for current users"
        first, = self.client.changes()
        self.exposed = False
        self.assertFalse(self.client.changes())
        self.assertFalse(self.client.catalog()["items"])
        self.assertRaises(ValueError, self.client.acknowledge, first)
        self.exposed = True
        self.app = replace(self.app, revision="2")
        self.install()
        self.assertFalse(self.client.catalog()["items"][0]["subscribed"])
        self.assertFalse(self.client.changes())
        self.assertRaises(ValueError, self.client.acknowledge, first)


    def test_missing_native_receipt_is_a_snapshot_until_exact_request_commits(self):
        key = agent_apps.request_id()
        item = self.client.receipt(self.profile, key)
        self.assertEqual(item, dict(app=self.app.id, revision=self.profile["revision"], request_id=key,
                                    native=True, present=False, state="not_recorded"))
        self.assertEqual(self.owner("receipt", request_id=key)["item"], item)
        self.assertFalse(self.effects)
        self.assertFalse(self.client.results(self.profile)["items"])
        self.client.call(self.profile, self.tool, {}, request_id=key)
        saved = self.client.receipt(self.profile, key)
        self.assertEqual(saved["state"], "succeeded")
        self.assertEqual(self.client.call(self.profile, self.tool, {}, request_id=key), saved)
        self.assertEqual(len(self.effects), 1)
        self.assertEqual(self.owner("receipt", request_id=key)["item"], item)

    def test_wrong_app_stale_or_disabled_receipt_cannot_offer_recovery(self):
        key = agent_apps.request_id()
        self.client.call(self.profile, self.tool, {}, request_id=key)
        self.install(replace(self.app, id="studio.separate"))
        other = next(a for a in self.client.catalog()["items"] if a["id"] != self.app.id)
        self.assertRaises(ValueError, self.client.receipt, other, key)
        fresh = agent_apps.request_id()
        self.assertRaises(ValueError, self.client.receipt, dict(self.profile, revision="old"), fresh)
        self.change(enabled=False)
        self.assertRaises(ValueError, self.client.receipt, self.profile, fresh)
        self.assertEqual(self.client.receipt(self.profile, key)["state"], "withheld")

    def test_closing_a_missing_request_prevents_a_late_effect_after_reenable(self):
        key = agent_apps.request_id()
        self.assertEqual(self.client.receipt(self.profile, key)["state"], "not_recorded")
        self.change(enabled=False)
        self.assertRaises(ValueError, self.client.cancel_pending, self.profile, key)
        self.change(enabled=True)
        result = self.client.cancel_pending(self.profile, key)
        self.assertEqual(result["state"], "cancelled")
        reopened = agent_apps.Client(self.f.agent, self.p.exchange)
        self.assertEqual(reopened.cancel_pending(self.profile, key), result)
        self.assertEqual(reopened.receipt(self.profile, key), result)
        self.assertRaises(ValueError, reopened.call, self.profile, self.tool, {}, request_id=key)
        self.assertFalse(self.effects)
        # A different caller can use its own key. The first caller can start a new operation.
        self.assertEqual(self.owner("receipt", request_id=key)["item"]["state"], "not_recorded")
        self.assertEqual(self.owner("cancel_pending", request_id=key)["item"]["state"], "cancelled")
        self.assertEqual(reopened.call(self.profile, self.tool, {},
                                       request_id=agent_apps.request_id())["state"], "succeeded")
        self.assertEqual(len(self.effects), 1)

    def test_cancel_after_late_commit_recovers_the_disposition_without_undo(self):
        key = agent_apps.request_id()
        self.assertEqual(self.client.receipt(self.profile, key)["state"], "not_recorded")
        self.client.call(self.profile, self.tool, {}, request_id=key)
        saved = self.client.receipt(self.profile, key)
        self.assertEqual(saved["state"], "succeeded")
        self.assertEqual(self.client.cancel_pending(self.profile, key), saved)
        self.assertEqual(self.client.call(self.profile, self.tool, {}, request_id=key), saved)
        self.assertEqual(len(self.effects), 1)

    def test_a_retired_change_is_not_relabelled_as_a_read_in_receipts(self):
        enabled = True
        def offer(ctx):
            yield from self.offer(ctx)
            if enabled:
                yield app_native.Tool("submit", "Publish", "Request publication.", self.execute, write=True)
        self.app = replace(self.app, offer=offer)
        self.install()
        op = next(t for t in self.client.tools(self.profile)["items"] if t["name"] == "submit")
        key = agent_apps.request_id()
        self.assertEqual(self.client.call(self.profile, op, {}, request_id=key)["effect"], "change")
        enabled = False
        receipt = self.client.receipt(self.profile, key)
        self.assertEqual(receipt["state"], "withheld")
        self.assertTrue({"data", "effect"}.isdisjoint(receipt))

    def test_app_actions_are_private_hints_only_for_current_tools(self):
        key = agent_apps.request_id()
        answer = app_native.Reply("Choose a record", {"items": [{"at": 123, "name": "A"}]},
            timestamps=("at",), actions=(
                app_native.Action("check", "Open", "Record A", {"detail": True}, row=0),
                app_native.Action("check", "Broken", "Record B", {}, row=1),
                app_native.Action("removed", "No access", "Former", {}),
                app_native.Action("check", "Skip", "No implicit consent", {"confirm": True})))
        with patch.object(self, "execute", return_value=answer) as run:
            result = self.client.call(self.profile, self.tool, {}, request_id=key)
            choice, = result["actions"]
            run.assert_called_once()
        self.assertEqual((choice["target"], choice["row"], choice["group"]), ("Record A", 0, "items"))
        self.assertEqual(result["timestamps"], ["at"])
        saved = self.client.receipt(self.profile, key)
        self.assertTrue({"actions", "timestamps", "data"}.isdisjoint(saved))
        self.assertEqual(self.client.call(self.profile, self.tool, {}, request_id=key), saved)
        self.assertFalse(self.effects)
        tool = self.client.describe(self.profile, choice["tool"])
        self.assertEqual(tool["name"], self.tool["name"])
        self.scope = "changed"
        self.assertRaises(ValueError, self.client.call, self.profile, choice["tool"], choice["arguments"],
                          request_id=agent_apps.request_id())
        self.assertFalse(self.effects)

    def test_read_receipt_retains_no_private_result_and_cannot_redispatch(self):
        key = agent_apps.request_id()
        args = dict(detail=True)
        item = self.client.call(self.profile, self.tool, args, request_id=key)
        self.assertEqual(item["data"]["source"], self.source)
        saved = self.client.receipt(self.profile, key)
        self.assertEqual(saved["state"], "succeeded")
        self.assertNotIn("data", saved)
        self.assertNotIn(self.source, str(saved))
        self.assertEqual(self.client.call(self.profile, self.tool, args, request_id=key), saved)
        self.assertRaises(ValueError, self.client.call, self.profile, self.tool, {}, request_id=key)
        self.scope = "different"
        self.assertEqual(self.client.receipt(self.profile, key)["state"], "withheld")
        self.assertRaises(ValueError, self.client.call, self.profile, self.tool, {}, request_id=agent_apps.request_id())
        with self.p.db() as db:
            row, = db.execute("SELECT summary,data FROM org_app_results")
            self.assertEqual(tuple(row), (self.tool["title"], "null"))
        self.assertEqual(self.effects, [(self.client.member, key)])

    def test_reserved_id_and_malformed_file_do_not_redirect_built_in_reads(self):
        self.f.entry["id"] = self.app.id
        self.f.install()
        self.install(path=self.f.config)
        for attempt in range(2):
            if attempt:
                self.f.config.write_text("not-json")
            self.assertTrue(self.service.apps.read().unavailable)
            self.assertEqual(self.client.catalog()["items"], [self.profile])
            result = self.client.call(self.profile, self.tool, {}, request_id=agent_apps.request_id())
            self.assertEqual(result["summary"], self.source)
        self.assertEqual(len(self.effects), 2)

    def test_one_current_placement_lookup_for_all_native_profiles(self):
        self.install(*(replace(self.app, id=f"studio.test{n}") for n in range(10)))
        with patch.object(org_apps, "_identity", wraps=org_apps._identity) as lookup:
            self.assertEqual(len(self.client.catalog()["items"]), 11)
        self.assertEqual(sum(c.kwargs.get("local", False) for c in lookup.call_args_list), 1)

    def test_direct_native_operations_skip_unrelated_external_installations(self):
        from contextlib import contextmanager
        from tests.native_signed_checks import measured
        self.f.install(*(dict(self.f.entry, id=f"other-{i}") for i in range(199)))
        self.install(path=self.f.config)
        key = agent_apps.request_id()
        original = store.database
        statements = []

        @contextmanager
        def counted(path, **kwargs):
            with original(path, **kwargs) as db:
                with measured(db, sql=statements):
                    yield db

        with patch.object(store, "database", counted):
            self.assertEqual(self.client.tools(self.profile)["items"], [self.tool])
            self.assertTrue(self.change(pinned=True)["pinned"])
            self.assertTrue(self.owner("preferences", pinned=True)["item"]["pinned"])
            call = self.client.call(self.profile, self.tool, {}, request_id=key)
            self.assertEqual(call["state"], "succeeded")
            self.assertEqual(self.client.receipt(self.profile, key)["state"], "succeeded")
            self.assertEqual(self.owner("receipt", request_id=key)["item"]["state"], "not_recorded")
            self.assertEqual(self.client.call(self.profile, self.tool, {}, request_id=key)["state"], "succeeded")
            self.assertFalse(self.change(enabled=False)["enabled"])
            self.assertEqual(self.client.receipt(self.profile, key)["state"], "withheld")
        self.assertEqual(self.effects, [(self.client.member, key)])
        self.assertTrue(any("SELECT * FROM org_app_preferences WHERE actor=" in q for q in statements))
        self.assertEqual(sum("FROM org_app_installations" in q for q in statements), 0)

        # External catalog access still consults the exact current journal.
        statements.clear()
        with patch.object(store, "database", counted):
            external = self.client.catalog("resources")["items"]
        self.assertTrue(any(row["id"] == "resources" for row in external))
        self.assertTrue(any("FROM org_app_installations" in q for q in statements))

    def test_external_and_native_catalog_share_only_this_requests_placement(self):
        self.install(*app_native.registry(), path=self.f.config)
        with patch.object(org_apps, "placement", wraps=org_apps.placement) as lookup:
            for count in (1, 2):
                catalog = self.client.catalog()["items"]
                self.assertTrue({"resources", "studio.hosts", "studio.resources"} <= {p["id"] for p in catalog})
                self.assertEqual(lookup.call_count, count)
        self.assertFalse(self.effects)
