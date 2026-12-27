"""Signed ASGI discovery and portal calls against disposable workspaces."""
from unittest import TestCase
from unittest.mock import patch

from fastapi.testclient import TestClient

from studio import agent_apps, agent_history, agent_store, app_native, app_search, cloud
from studio import org_apps, org_arrival_context, org_knowledge, org_peer_resources, org_store as store
from tests.borrowed_fixture import setup_fixture
from tests import test_studio_apps
from tests.native_pg_fixture import reopen_workspace


def _offer(ctx):
    def forbidden(*args):
        raise AssertionError("Search must not call a tool")
    if ctx.owner or ctx.agent:
        yield app_native.Tool("look_up", "Shipping route", "Find the Falcon flight.", forbidden,
                              inputs={"never_exposed": {"type": "string"}}, scope="unpublished")
    if ctx.owner:
        yield app_native.Tool("owner_only", "Administrator", "Owner records.", forbidden)


APP = app_native.App("studio.flight", "Flights", "Flight timetable", _offer)


class Routes(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self,test_studio_apps.Apps())
        self.p, self.service = f.p, f.service
        self.service.config.origin = "https://studio.example.invalid"
        self.service.config.alias = ""
        self.service.apps = self.service.swarm.org_apps = org_apps.Hub(f.config, native=(APP,))
        # Keep these protocol checks deterministic, with no model files.
        self.service.swarm.org_index = object()
        self.enterContext(patch.object(org_arrival_context, "history", side_effect=AssertionError("No history")))
        self.http = self.enterContext(TestClient(cloud.routes(self.service),base_url=self.service.config.origin))
        self.sent = []
        self.client = agent_apps.Client(f.agent, self.wire)
        with self.p.db() as db:
            self.note = org_knowledge.remember(db, sector="engineering", title="Falcon freight",
                kind="note", body="Check the booking window.", source="Crew", shared=True, now=self.p.now)
            org_knowledge.remember(db, sector="engineering", title="Falcon secret",
                kind="note", body="Unpublished draft.", source="Crew", shared=False, now=self.p.now)

    def tearDown(self):
        self.f.discovery.assert_not_called()
        self.f.transport.assert_not_called()

    def post(self, packet):
        return self.http.post("/api/studio?op=arrival", json=packet)

    def wire(self, packet):
        self.sent.append(packet)
        reply = self.post(packet)
        self.assertEqual(reply.status_code, 200, reply.text)
        return reply.json()

    def test_signed_placement_one_request_one_serial_private_audit_and_no_replay(self):
        page = self.client.discover("Falcon")
        self.assertEqual(len(self.sent), 1)
        self.assertNotIn("never_exposed", str(page))
        self.assertNotIn("Unpublished", str(page))
        self.assertNotIn("unpublished", str(page))
        self.assertIn(f"knowledge:{self.note}", [r["id"] for r in page["items"]])
        self.assertIn("studio.flight:look_up", [r["id"] for r in page["items"]])
        packet, = self.sent
        data, intent = agent_history.verify_intent(packet)
        self.assertEqual(data, dict(action="discover", query="Falcon", cursor=0))
        self.assertEqual(intent["data"]["selector"], agent_store.digest(data))
        with self.p.db() as db:
            self.assertEqual(packet["serial"], org_apps.placement(db, self.client.member)["serial"])
            audit, = db.execute("SELECT request FROM org_peer_use WHERE resource='knowledge'").fetchall()
            self.assertEqual(audit["request"],agent_store.encode(intent))
            self.assertNotIn("Falcon", audit["request"])
        from studio import agent_arrival
        stale = self.post(packet)
        self.assertEqual(stale.status_code,409)
        self.assertEqual(stale.json()["code"],agent_arrival.STALE_SEQUENCE)
        forged = self.post(dict(packet,signature="0"*128))
        self.assertEqual(forged.status_code,403)
        self.assertNotIn("code",forged.json())
        previous=self.p.path
        self.p.path=self.service.swarm.db_path=reopen_workspace(self,previous)
        if hasattr(self.service,"pool"):
            self.service.pool=self.p.path.pool
        previous.pool.close()
        self.assertEqual(self.client.discover("Falcon"),page)
        with self.p.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use WHERE resource='knowledge'").fetchone()[0],1)

    def test_portal_owner_guest_and_agent_see_distinct_sources(self):
        data = dict(action="discover", query="Falcon")
        owner, guest = self.f.api(data), self.f.api(data,"guest")
        self.assertIn(f"knowledge:{self.note}", [r["id"] for r in owner["items"]])
        self.assertFalse(guest["items"])
        data["query"] = "owner_only"
        self.assertIn("studio.flight:owner_only", [r["id"] for r in self.f.api(data)["items"]])
        self.assertFalse(self.client.discover("owner_only")["items"])
        app, = self.client.discover("Flights", kinds=["app"])["items"]
        self.assertTrue(app["native"])
        self.client.preferences(app, enabled=False)
        self.assertFalse(self.client.discover("look_up", kinds=["operation"])["items"])
        self.assertTrue(self.f.api(dict(action="discover",query="look_up",kinds=["operation"]))["items"])

    def test_knowledge_withdrawal_leaves_apps_and_app_disable_leaves_knowledge(self):
        note = f"knowledge:{self.note}"
        self.assertEqual(self.client.discover(note)["items"][0]["id"],note)
        with self.p.db() as db:
            event = db.execute("SELECT id FROM org_peer_use WHERE resource='knowledge'").fetchone()[0]
            org_peer_resources.restrict(db,None,self.p.now,event,"block","Check facts.")
        self.assertFalse(self.client.discover(note)["items"])
        self.assertTrue(self.client.discover("look_up", kinds=["operation"])["items"])
        with self.p.db() as db:
            org_peer_resources.restrict(db,None,self.p.now,event,"allow","Verified.",restore=True)
        app, = self.client.discover("Flights", kinds=["app"])["items"]
        self.client.preferences(app, enabled=False)
        page = self.client.discover("Falcon")
        self.assertEqual([r["id"] for r in page["items"]],[note])

    def test_open_explicit_native_operation_takes_one_signed_request_and_runs_nothing(self):
        hit, = self.client.discover("look_up", kinds=["operation"])["items"]
        self.assertNotIn("never_exposed", str(hit))
        before = len(self.sent)
        app, detail = self.client.resolve(hit)
        self.assertEqual(len(self.sent), before + 1)
        self.assertEqual((app["id"], detail["name"], detail["version"]),
                         (hit["app"], hit["operation"], hit["version"]))
        self.assertIn("never_exposed", detail["inputSchema"]["properties"])
        self.assertEqual([], self.client.results(app)["items"])
        with self.assertRaises(ValueError):
            self.client.resolve(dict(hit, kind="method"))
        self.assertEqual(len(self.sent), before + 2)

    def test_native_reference_cannot_change_version_or_cross_to_another_viewer(self):
        hit = next(r for r in self.f.api(dict(action="discover", query="look_up"))["items"]
                   if r["kind"] == "operation")
        data = dict(action="resolve", app=hit["app"], revision=hit["revision"],
                    tool=hit["operation"], reference=hit["id"], version=hit["version"])
        self.assertEqual("look_up", self.f.api(data)["item"]["name"])
        with self.assertRaises(store.Conflict):
            self.f.api(data, "guest")
        for other in (dict(version="changed"), dict(revision="old"), dict(reference="another:look_up"),
                      dict(tool="owner_only")):
            with self.subTest(other=other), self.assertRaises(store.Conflict):
                self.f.api(dict(data, **other))
        for other in (dict(arguments={}), dict(request_id="fixed-alternate-01")):
            with self.subTest(other=other), self.assertRaises(ValueError):
                self.f.api(dict(data, **other))
        data.pop("version")
        with self.assertRaises(store.Conflict):
            self.f.api(data)

    def test_resolve_one_remote_schema_only_at_explicit_selection(self):
        app, = self.client.discover("availability", kinds=["app"])["items"]
        self.client.preferences(app, enabled=True)
        hit, = self.client.discover("availability", kinds=["operation"])["items"]
        self.f.discovery.assert_not_called()
        n = len(self.sent)
        app, schema = self.client.resolve(hit)
        self.assertEqual(len(self.sent), n + 1)
        self.f.discovery.assert_called_once_with(self.f.entry["server"])
        self.f.discovery.reset_mock()
        self.assertEqual(schema, dict(test_studio_apps.TOOL, present=True))
        self.assertEqual(app["id"], hit["app"])
        self.assertFalse(self.f.calls)

    def test_resolve_external_rechecks_the_current_grant_before_and_after_metadata(self):
        actor = self.f.room.actor
        app, = self.f.api(dict(action="discover", query="availability", kinds=["app"]), "guest")["items"]
        target = dict(app=app["app"], revision=app["revision"])
        self.f.api(dict(target, action="preferences", enabled=True, preference_stamp=app["preference_stamp"]), "guest")
        hit, = self.f.api(dict(action="discover", query="availability", kinds=["operation"]), "guest")["items"]
        req = dict(target, action="resolve", tool=hit["operation"], reference=hit["id"])
        for changes in (dict(reference="different:availability"), dict(tool="hidden", reference="resources:hidden"),
                        dict(revision="older"), dict(version="")):
            with self.subTest(changes=changes), self.assertRaises(store.Conflict):
                self.f.api(dict(req, **changes), "guest")
        self.f.discovery.assert_not_called()
        def revoke(server):
            del self.f.entry["access"][actor]
            self.f.install()
            return [test_studio_apps.TOOL]
        self.f.discovery.side_effect = revoke
        with self.assertRaises(store.Conflict):
            self.f.api(req, "guest")
        self.f.discovery.assert_called_once()
        self.f.discovery.reset_mock()
        with self.assertRaises(store.Conflict):
            self.f.api(req, "guest")

    def test_external_requires_personal_enable_and_current_services_grant_only(self):
        app, = self.client.discover("availability",kinds=["app"])["items"]
        self.assertFalse(app["enabled"])
        self.assertFalse(self.client.discover("availability",kinds=["operation"])["items"])
        self.client.preferences(app, enabled=True)
        operation, = self.client.discover("availability",kinds=["operation"])["items"]
        self.assertFalse(operation["native"])
        self.assertNotIn("version",operation)
        with self.p.db() as db:
            # Seed a service-only hold without dispatching an external service.
            db.execute("INSERT INTO org_peer_limits VALUES(%s,'services',1,1,0)",(self.client.member,))
        self.assertFalse(self.client.discover("availability",kinds=["operation"])["items"])
        self.assertTrue(self.client.discover(f"knowledge:{self.note}")["items"])
        self.assertTrue(self.client.discover("look_up",kinds=["operation"])["items"])

    def test_disappearing_external_permission_rechecked_after_ranking(self):
        app, = self.client.discover("availability",kinds=["app"])["items"]
        self.client.preferences(app, enabled=True)
        def after(plan,index,*,progress):
            del self.f.entry["access"][self.f.key]
            self.f.install()
        with patch.object(app_search.Search, "score", after):
            self.assertFalse(self.client.discover("avail",kinds=["operation"])["items"])
        self.assertTrue(self.client.discover(f"knowledge:{self.note}")["items"])

    def test_portal_session_ends_while_scoring(self):
        def after(plan,index,*,progress):
            self.f.show.pop("owner")
        with patch.object(app_search.Search, "score", after):
            self.assertRaises(PermissionError,self.f.api,dict(action="discover",query="Falcon"))

    def test_sdk_and_portal_with_no_external_installation(self):
        self.service.apps = self.service.swarm.org_apps = org_apps.Hub(native=(APP,))
        for page in (self.client.discover("Falcon"),self.f.api(dict(action="discover",query="Falcon"))):
            self.assertIn(f"knowledge:{self.note}",[r["id"] for r in page["items"]])
            self.assertIn("studio.flight:look_up",[r["id"] for r in page["items"]])
