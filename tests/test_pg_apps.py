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

from studio import agent_apps, agent_arrival, app_native, cloud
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

    def test_builtin_permissions_and_no_central_mail_survive_restart(self):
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

        # Transactional email identity does not offer central mail access.
        self.assertFalse(any(a["id"]=="studio.mail" for a in self.owner(action="catalog")["items"]))
        with f.workspace.org_database(write=True) as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                VALUES('coordinator','email','invitation','identity','address@example.invalid','',1)""")
        self.assertFalse(any(a["id"]=="studio.mail" for a in self.owner(action="catalog")["items"]))
        self.assertFalse(any(a["kind"]=="app" and a["id"]=="studio.mail" for a in self.owner(action="discover",query="Mail history")["items"]))
        f.open_service()
        self.assertFalse(any(a["id"]=="studio.mail" for a in self.owner(action="catalog")["items"]))
        with f.workspace.org_database() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_enrollment").fetchone())
        worker=agent_apps.Client(Agent(self.agent.path),f.send)
        self.assertFalse(any(a["id"]=="studio.mail" for a in worker.catalog()["items"]))
        self.assertEqual(worker.receipt(meet, key)["state"], "succeeded")

    def test_meet_picker_preserves_durable_owner_read_receipt(self):
        from studio import org_attendance
        f=self.f
        self.claim()
        now=int(time.time())
        visit=meet_fixtures.event("coordinator",now)
        with f.workspace.org_database(write=True) as db:
            self.assertFalse(org_attendance.sync(db,{visit.actor:visit},now))
        app=next(a for a in self.owner(action="catalog")["items"] if a["id"]=="studio.meet")
        target=dict(app=app["id"],revision=app["revision"])
        describe=app_native.Tool.describe

        def prior(tool):
            return describe(replace(tool,inputs={
                name:{k:v for k,v in field.items() if k!="x-studio-picker"}
                for name,field in tool.inputs.items()}))

        with patch.object(app_native.Tool,"describe",prior):
            tools={t["name"]:t for t in self.owner(action="tools",**target)["items"]}
            self.assertNotIn("attend",tools)
            key=agent_apps.request_id()
            call=dict(action="call",**target,tool="attendance",version=tools["attendance"]["version"],
                      arguments={"member":"coordinator"},request_id=key)
            initial=self.owner(**call)["item"]
            self.assertNotIn("actions",initial)
            self.assertEqual(initial["data"]["items"][0]["state"],"offered")
            receipt=self.owner(action="receipt",**target,request_id=key)["item"]
            self.assertEqual(receipt["state"],"succeeded")
        f.open_service()
        revision=f.workspace.revision()
        self.assertEqual(self.owner(action="receipt",**target,request_id=key)["item"],receipt)
        self.assertEqual(self.owner(**call)["item"],receipt)
        self.assertEqual(f.workspace.revision(),revision)

    def test_native_app_original_session_survives_until_local_commit_and_private_result(self):
        # Meet is now read-only for Studio's owner. Use the real native
        # shared-resource hold action to preserve the generic transaction
        # and session-freshness regression, without reviving owner attendance.
        from studio import agent_resources
        f=self.f
        self.claim()
        client=agent_resources.Client(self.agent,f.send)
        grant=client.catalog()["resources"]["knowledge"]
        use=client.knowledge(grant=grant,purpose="Check shared references",query="Build")["use"]
        batch=f.api()["batch"]
        app=next(a for a in self.owner(action="catalog")["items"] if a["id"]=="studio.resources")
        target=dict(app=app["id"],revision=app["revision"])
        tools={t["name"]:t["version"] for t in self.owner(action="tools",**target)["items"]}
        def request(name,**args):
            return dict(action="call",**target,request_id=agent_apps.request_id(),tool=name,
                        version=tools[name],arguments=args)
        initial=self.owner(**request("inspect",batch=batch,id=use))["item"]
        stop=request("restrict",batch=batch,id=use,reason="Review exact reference.")
        view=app_native.Offered.private_view
        token=f.portal.cookies[cloud.SESSION]
        def logout_after_view(*args,**kwargs):
            result=view(*args,**kwargs)
            with ThreadPoolExecutor(1) as worker:
                worker.submit(f.service.identity.logout,token).result(timeout=5)
            return result
        self.assertIn("data",initial)
        read=request("inspect",batch=batch,id=use)
        with patch.object(app_native.Offered,"private_view",logout_after_view):
            denied=self.owner(428,**read)  # This exact sensitive resource read requires fresh confirmation.
        self.assertNotIn("Check shared references",str(denied))
        self.assertIsNone(f.service.identity.validate(token))
        f.login()
        token=f.portal.cookies[cloud.SESSION]
        with patch.object(app_native.Offered,"private_view",logout_after_view):
            self.owner(428,**stop)
        self.assertIsNone(f.service.identity.validate(token))
        f.login()
        ref=dict(**target,request_id=stop["request_id"])
        self.assertEqual(self.owner(action="receipt",**ref)["item"]["state"],"not_recorded")
        self.assertEqual(self.owner(**request("inspect",batch=batch,id=use))["item"]["data"],initial["data"])
        self.assertEqual(client.catalog()["resources"]["knowledge"],grant)
        with f.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0],0)
        result=self.owner(**stop)["item"]
        self.assertEqual((result["data"]["action"],result["data"]["event"]),("restrict",use))
        self.assertNotIn("knowledge",client.catalog()["resources"])
        receipt=self.owner(action="receipt",**ref)["item"]
        self.assertEqual(receipt["state"],"succeeded")
        self.assertEqual(self.owner(**stop)["item"],receipt)
        with f.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0],1)

    def test_fresh_native_control_logout_after_last_read_rolls_back(self):
        """The final current owner check must remain locked through the shared commit."""
        from studio import agent_resources
        f = self.f
        self.claim()
        client = agent_resources.Client(self.agent, f.send)
        grant = client.catalog()["resources"]["knowledge"]
        event = client.knowledge(grant=grant, purpose="Check shared references", query="Build")["use"]
        batch = f.api()["batch"]
        app = next(a for a in self.owner(action="catalog")["items"] if a["id"] == "studio.resources")
        target = dict(app=app["id"], revision=app["revision"])
        tools = {t["name"]:t["version"] for t in self.owner(action="tools", **target)["items"]}

        for name in ("restrict", "restore"):
            with self.subTest(operation=name):
                call = dict(action="call", **target, request_id=agent_apps.request_id(), tool=name,
                            version=tools[name], arguments=dict(batch=batch, id=event, reason="Review exact resource access."))
                ref = dict(**target, request_id=call["request_id"])
                token = f.portal.cookies[cloud.SESSION]
                identity = f.service.identity
                validate = identity.validate
                fresh_reads, staged = [], []
                prior_grant = client.catalog()["resources"].get("knowledge")
                revision = f.workspace.revision()
                with f.workspace.org_database() as db:
                    rulings = db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0]

                def logout_after_last_read(value, *, fresh=False):
                    current = validate(value, fresh=fresh)
                    if value == token and fresh:
                        fresh_reads.append(current)
                        if len(fresh_reads) == 2:
                            self.assertIsNotNone(current)
                            pg = identity._pool.local.connection
                            staged.append((pg.execute("SELECT state FROM org_app_results WHERE actor='owner' AND request=%s",
                                                      (call["request_id"],)).fetchone()[0],
                                           pg.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0]))
                            # The last ordinary validation already read the
                            # old principal. A separate committed logout
                            # wins before the original control transaction.
                            with ThreadPoolExecutor(1) as worker:
                                worker.submit(identity.logout, token).result(timeout=5)
                    return current

                with patch.object(identity, "validate", side_effect=logout_after_last_read):
                    denied = f.portal.post("/api/studio?op=apps", headers=self.headers, json=call)
                self.assertEqual(len(fresh_reads), 2)
                self.assertEqual(fresh_reads[0], fresh_reads[1])
                self.assertEqual(staged, [("succeeded", rulings+1)])
                self.assertIsNone(identity.validate(token))
                settled_revision = f.workspace.revision()
                f.login()
                receipt = self.owner(action="receipt", **ref)["item"]
                after_grant = client.catalog()["resources"].get("knowledge")
                with f.workspace.org_database() as db:
                    after_rulings = db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0]
                self.assertEqual((denied.status_code, receipt["state"], after_grant, after_rulings,
                                  settled_revision), (428, "not_recorded", prior_grant, rulings, revision))
                self.assertNotIn("Review exact resource access.", denied.text)
                # An explicit retry under a fresh login now makes exactly
                # one real local state transition and a recoverable receipt.
                result = self.owner(**call)["item"]
                self.assertEqual((result["data"]["action"], result["data"]["event"]), (name, event))
                self.assertEqual(self.owner(action="receipt", **ref)["item"]["state"], "succeeded")
                self.assertEqual(self.owner(**call)["item"], self.owner(action="receipt", **ref)["item"])
                self.assertEqual("knowledge" in client.catalog()["resources"], name == "restore")
                with f.workspace.org_database() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0], rulings+1)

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
        from tests.native_pg_fixture import reopen_workspace
        f=fixture(method)
        self.addCleanup(f.doCleanups)
        f.setUp()
        p=workspace(f)
        previous=p.path
        revision=previous.revision()
        # The source fixture already owns a native PostgreSQL workspace.
        # Simulate a cold process using the same committed authority/receipts,
        # not a second workspace or a transplanted SQLite image.
        p.path=p.service.swarm.db_path=reopen_workspace(self,previous)
        if hasattr(p.service,"pool"):
            p.service.pool=p.path.pool
        self.assertEqual(p.path.revision(),revision)
        previous.pool.close()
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
