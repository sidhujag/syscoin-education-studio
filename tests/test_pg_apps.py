"""Real portal and independent worker on cold PostgreSQL pools, no remote service."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib.util import find_spec
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_apps, agent_arrival, app_native, cloud, cloud_identity
from studio.agent import Agent
from tests import meet_fixtures, test_app_mcp, test_pg_first_claim
from tests.test_agent_arrival import PROFILE


class Apps(TestCase):
    def setUp(self):
        self.f = f = test_pg_first_claim.FirstClaim()
        self.addCleanup(f.doCleanups)
        f.setUp()
        os.environ.pop("STUDIO_APPS_FILE", None)
        f.without_model()
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.agent = Agent.create(self.home / "person", PROFILE["name"])
        self.headers = {"X-Studio-Request": "1", "Origin": f.origin}

    def claim(self):
        f = self.f
        first = f.open_service()
        code = f.api(dict(action="invite", batch=first["batch"], founder=True,
                          founder_revision=first["founder_revision"]))["invitation"]
        result = agent_arrival.join(self.agent, code, PROFILE, f.send)
        self.assertEqual(result["member"], "coordinator")
        f.api(dict(action="access", enabled=True, goal="Check builds", preview=f.api()["access"]["preview"]))
        return agent_apps.Client(self.agent, f.send)

    def owner(self, status=200, **data):
        response = self.f.portal.post("/api/studio?op=apps", headers=self.headers, json=data)
        self.assertEqual(response.status_code, status, response.text[:160])
        return response.json()

    def test_builtin_permissions_and_retired_inbox_withdrawal_survive_restart(self):
        f = self.f
        client = self.claim()
        self.assertIsNone(f.service.apps.path)
        self.assertIs(f.service.apps, f.service.swarm.org_apps)
        with patch.object(f.service.apps, "read", wraps=f.service.apps.read) as read:
            for op in ("snapshot", "messages&member=coordinator"):
                response = f.portal.get("/api/studio?op=" + op, headers=self.headers)
                self.assertEqual(response.status_code, 200)
            read.assert_not_called()
        meet = next(a for a in client.catalog()["items"] if a["id"] == "studio.meet")
        status, = client.tools(meet)["items"]
        self.assertEqual(status["name"], "voice_status")
        key = agent_apps.request_id()
        self.assertEqual(client.call(meet, status, {}, request_id=key)["data"], dict(enabled=False, meet=False))
        # The same request ID belongs to a different individual. The owner
        # must get exactly the response for a request that never arrived.
        ref = dict(app=meet["id"], revision=meet["revision"], request_id=key)
        self.assertEqual(self.owner(action="receipt", **ref)["item"],
                         dict(**ref, state="not_recorded", native=True, present=False))
        self.assertEqual(self.owner(action="cancel_pending", **ref)["item"]["state"], "cancelled")
        self.assertEqual(client.receipt(meet, key)["state"], "succeeded")

        # Transactional email identity and empty retired tables are not mail history.
        self.assertFalse(any(a["id"]=="studio.mail" for a in self.owner(action="catalog")["items"]))
        from studio import org_correspondence
        with f.workspace.org_database(write=True) as db:
            org_correspondence.install(db)
            db.execute("""CREATE TABLE org_worker_inboxes(id INTEGER PRIMARY KEY,actor TEXT,closed INTEGER)""")
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES('coordinator','email','invitation','identity','address@example.invalid','',1)""")
        self.assertFalse(any(a["id"]=="studio.mail" for a in self.owner(action="catalog")["items"]))
        self.assertFalse(any(a["kind"]=="app" and a["id"]=="studio.mail" for a in self.owner(action="discover",query="Mail history")["items"]))
        # Seed one retained historical approval, not a provider connection.
        with f.workspace.org_database(write=True) as db:
            db.execute("INSERT INTO org_worker_inboxes VALUES(1,'coordinator',NULL)")
        mail = next(a for a in self.owner(action="catalog")["items"] if a["id"] == "studio.mail")
        app = dict(app=mail["id"], revision=mail["revision"])
        tools = {t["name"]:t["version"] for t in self.owner(action="tools", **app)["items"]}
        self.assertNotIn("open_inbox", tools)
        self.assertNotIn("grant_mail", tools)
        request=dict(**app,request_id=agent_apps.request_id())
        stop=dict(action="call",**request,tool="stop_inbox",version=tools["stop_inbox"],
                  arguments=dict(id=1,confirm=True))
        with patch.object(f.service.identity, "_clock", return_value=time.time()+cloud_identity.FRESH_SECONDS+1):
            self.owner(428, **stop)
        self.owner(**stop)
        f.open_service()
        receipt=self.owner(action="receipt", **request)["item"]
        self.assertEqual(receipt["state"],"succeeded")
        self.assertNotIn("data",receipt)
        self.assertEqual(self.owner(**stop)["item"],receipt)
        with f.workspace.org_database() as db:
            self.assertIsNotNone(db.execute("SELECT closed FROM org_worker_inboxes WHERE id=1").fetchone()[0])
            self.assertFalse(db.execute("SELECT 1 FROM org_enrollment").fetchone())
        worker=agent_apps.Client(Agent(self.agent.path),f.send)
        self.assertFalse(any(a["id"]=="studio.mail" for a in worker.catalog()["items"]))

    def test_meet_picker_preserves_durable_owner_leave_receipt(self):
        from studio import org_attendance
        f = self.f
        self.claim()
        now = int(time.time())
        visit = meet_fixtures.event("coordinator", now)
        with f.workspace.org_database(write=True) as db:
            org_attendance.sync(db, {visit.actor: visit}, now)
        app = next(a for a in self.owner(action="catalog")["items"] if a["id"] == "studio.meet")
        target = dict(app=app["id"], revision=app["revision"])
        describe = app_native.Tool.describe

        def prior(tool):
            return describe(replace(tool, inputs={
                name: {k: v for k, v in field.items() if k != "x-studio-picker"}
                for name, field in tool.inputs.items()
            }))

        with patch.object(app_native.Tool, "describe", prior):
            tools = {t["name"]: t for t in self.owner(action="tools", **target)["items"]}
            row = self.owner(action="call", **target, tool="attendance", version=tools["attendance"]["version"],
                             arguments={}, request_id=agent_apps.request_id())["item"]
            leave, = row["actions"]
            key = agent_apps.request_id()
            call = dict(action="call", **target, tool="attend", version=leave["tool"]["version"],
                        arguments=leave["arguments"], request_id=key)
            self.assertEqual(self.owner(**call)["item"]["data"]["meet"]["state"], "staying out")
            receipt = self.owner(action="receipt", **target, request_id=key)["item"]
            self.assertEqual(receipt["state"], "succeeded")
        # Cold application/pool uses the annotated current schema.
        f.open_service()
        revision = f.workspace.revision()
        self.assertEqual(self.owner(action="receipt", **target, request_id=key)["item"], receipt)
        with patch.object(org_attendance, "request", side_effect=AssertionError("Duplicate dispatch")):
            self.assertEqual(self.owner(**call)["item"], receipt)
        self.assertEqual(f.workspace.revision(), revision)

    def test_native_app_original_session_survives_until_local_commit_and_private_result(self):
        f=self.f
        self.claim()
        with f.workspace.org_database(write=True) as db:
            db.execute("CREATE TABLE org_worker_inboxes(id INTEGER PRIMARY KEY,actor TEXT,closed INTEGER)")
            db.execute("INSERT INTO org_worker_inboxes VALUES(1,'coordinator',NULL)")
        mail=next(a for a in self.owner(action="catalog")["items"] if a["id"]=="studio.mail")
        target=dict(app=mail["id"],revision=mail["revision"])
        tools={t["name"]:t["version"] for t in self.owner(action="tools",**target)["items"]}
        def request(name, **args):
            return dict(action="call",**target,request_id=agent_apps.request_id(),tool=name,
                        version=tools[name],arguments=args)
        read=request("inboxes")
        stop=request("stop_inbox",id=1,confirm=True)
        view=app_native.Offered.private_view
        token=f.portal.cookies[cloud.SESSION]
        def logout_after_view(*args,**kwargs):
            result=view(*args,**kwargs)
            with ThreadPoolExecutor(1) as worker:
                worker.submit(f.service.identity.logout,token).result(timeout=5)
            return result
        # The signed-in owner still gets the same private result normally.
        self.assertIn("data",self.owner(**read)["item"])
        read=request("inboxes")
        with patch.object(app_native.Offered,"private_view",logout_after_view):
            denied=self.owner(403,**read)
        self.assertNotIn("coordinator",str(denied))
        self.assertIsNone(f.service.identity.validate(token))
        f.login()
        token=f.portal.cookies[cloud.SESSION]
        with patch.object(app_native.Offered,"private_view",logout_after_view):
            self.owner(428,**stop)
        self.assertIsNone(f.service.identity.validate(token))
        f.login()
        # The same operation was neither committed nor recorded under the
        # revoked session. A newly authorized owner can execute it once.
        ref=dict(**target,request_id=stop["request_id"])
        self.assertEqual(self.owner(action="receipt",**ref)["item"]["state"],"not_recorded")
        with f.workspace.org_database() as db:
            self.assertIsNone(db.execute("SELECT closed FROM org_worker_inboxes WHERE id=1").fetchone()[0])
        fresh=f.service.identity.validate(f.portal.cookies[cloud.SESSION],fresh=True)
        clock=[fresh.fresh_until-1]
        def expire_after_view(*args,**kwargs):
            result=view(*args,**kwargs)
            clock[0]=fresh.fresh_until
            return result
        with patch.object(f.service.identity,"_clock",side_effect=lambda:clock[0]), \
                patch.object(app_native.Offered,"private_view",expire_after_view):
            self.owner(428,**stop)
        with f.workspace.org_database() as db:
            self.assertIsNone(db.execute("SELECT closed FROM org_worker_inboxes WHERE id=1").fetchone()[0])
        self.assertEqual(self.owner(**stop)["item"]["state"],"succeeded")
        self.assertEqual(self.owner(**stop)["item"]["state"],"succeeded")

    @skipUnless(find_spec("mcp") and find_spec("httpx2"), "Install the hosted MCP dependencies")
    def test_external_lost_reply_and_disable_across_pools(self):
        # Real SDK negotiation. The existing fixture replaces the HTTP transport only.
        peer = test_app_mcp.Remote()
        self.addCleanup(peer.doCleanups)
        peer.setUp()
        principal = "agent:" + agent_arrival.public_key(self.agent)
        app = dict(id="forge", name="Forge", provider="Build team", description="Check a build.",
                   revision="1", server=peer.peer, access={principal: dict(invoke=["lookup"])})
        file = self.home / "apps.json"
        file.write_text(json.dumps(dict(installations=[app])))
        f = self.f
        f.cfg = replace(f.cfg, apps_file=str(file))
        client = self.claim()
        app = next(a for a in client.catalog()["items"] if a["id"] == "forge")
        self.assertFalse(app["enabled"])
        app = client.preferences(app, enabled=True)
        tool, = client.tools(app)["items"]
        key = agent_apps.request_id()
        self.owner(409, action="tools", app=app["id"], revision=app["revision"])

        def lose(packet):
            f.send(packet)
            raise TimeoutError("Response lost after commit")

        with self.assertRaises(TimeoutError):
            agent_apps.Client(self.agent, lose).call(app, tool, {"id": 3}, request_id=key)
        first = f.worker
        f.open_service()
        cold = agent_apps.Client(Agent(self.agent.path), f.send)
        receipt = cold.receipt(app, key)
        self.assertEqual((receipt["state"], receipt["summary"]), ("succeeded", "OK"))
        self.assertEqual(cold.call(app, tool, {"id": 3}, request_id=key), receipt)
        # The first pool has admitted a new call, but the second turns it off
        # during the SDK's contract refresh, before dispatch.
        handle = peer._handle

        def disable(request):
            response = handle(request)
            if request.method == "POST" and json.loads(request.content)["method"] == "tools/list":
                cold.preferences(app, enabled=False)
            return response

        def rejected(packet):
            response = first.post("/api/studio?op=arrival", json=packet)
            self.assertEqual(response.status_code, 409)
            raise PermissionError("Signed call rejected")

        with patch.object(peer, "_handle", disable), self.assertRaises(PermissionError):
            agent_apps.Client(self.agent, rejected).call(app, tool, {"id": 4}, request_id=agent_apps.request_id())
        f.worker = first
        self.assertEqual(client.receipt(app, key)["state"], "withheld")
        self.assertEqual([(name, args) for name, args, _ in peer.calls], [("lookup", {"id": 3})])


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
class AppFollowRanges(TestCase):
    def qualify(self, fixture, method, *, workspace=lambda f: f.p):
        from studio import pg_workspace
        from tests.pg_fixture import pg_pool
        f=fixture(method)
        self.addCleanup(f.doCleanups)
        f.setUp()
        pool=self.enterContext(pg_pool())
        p=workspace(f)
        with patch.object(pg_workspace,"_initial_image",return_value=p.path.read_bytes()):
            p.path=p.service.swarm.db_path=pg_workspace.Workspace(pool,None)
        getattr(f,method)()

    def test_uneven_follow_floor_scale(self):
        from tests.test_app_chat import AppChat
        self.qualify(AppChat,"test_updates_seek_each_follow_floor_without_scanning_old_cards")

    def test_equal_follow_floor_scale(self):
        from tests.test_app_chat import AppChat
        self.qualify(AppChat,"test_updates_equal_floors_share_one_ordered_range")

    def test_app_refresh_stamp_skips_old_installations(self):
        from tests.test_studio_apps import Apps
        self.qualify(Apps,"test_refresh_stamps_skip_removed_installations_and_revisions")

    def test_app_refresh_stamp_after_managed_reinstall(self):
        from tests.test_app_directory import SharedApps
        self.qualify(SharedApps,"test_reinstall_invalidates_card_pins_updates_and_queued_preferences")

    def test_app_refresh_candidates_keep_exact_form_authority(self):
        from tests.test_app_forms import Forms
        self.qualify(Forms,"test_presenter_disable_withdraws_even_after_reenable",workspace=lambda f:f.f.p)

    def test_form_refresh_witness_skips_obsolete_revisions(self):
        from tests.test_app_forms import Forms
        self.qualify(Forms,"test_refresh_witness_keeps_older_current_form_amid_obsolete_revisions",workspace=lambda f:f.f.p)

    def test_signed_multiple_follow_authority(self):
        from tests.test_studio_apps import Apps
        self.qualify(Apps,"test_signed_updates_multiple_follow_floors_and_current_grants")
