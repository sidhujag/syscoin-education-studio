"""Real portal and independent worker on cold PostgreSQL pools, no remote service."""
from dataclasses import replace
from importlib.util import find_spec
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_apps, agent_arrival, cloud_identity, cloud_mail, org_inboxes
from studio.agent import Agent
from tests import test_app_mcp, test_pg_first_claim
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

    def test_builtin_permissions_and_inbox_commit_survive_restart(self):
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

        # Queue local enrollment only. No provider key, inbox poller or mail delivery.
        slot = "agentmail:coordinator"
        cloud_mail.configure(f.workspace, slot, 1, True, int(time.time()))
        mail = next(a for a in self.owner(action="catalog")["items"] if a["id"] == "studio.mail")
        app = dict(app=mail["id"], revision=mail["revision"])
        tools = {t["name"]: t["version"] for t in self.owner(action="tools", **app)["items"]}
        options = self.owner(action="call", **app, tool="inboxes", version=tools["inboxes"],
                             arguments={}, request_id=agent_apps.request_id())["item"]["data"]["items"]
        choice, = options
        request = dict(**app, request_id=agent_apps.request_id())
        approve = dict(action="call", **request, tool="open_inbox", version=tools["open_inbox"],
                       arguments=dict(selection=choice["selection"], confirm=True))
        with patch.object(f.service.identity, "_clock", return_value=time.time()+cloud_identity.FRESH_SECONDS+1):
            self.owner(428, **approve)
        # A dropped request and a lost cancellation response survive different
        # pool lifetimes. The late original cannot provision a second inbox.
        retired = dict(request, request_id=agent_apps.request_id())
        self.assertEqual(self.owner(action="receipt", **retired)["item"]["state"], "not_recorded")
        with patch.object(org_inboxes, "request", wraps=org_inboxes.request) as queue:
            cancelled = self.owner(action="cancel_pending", **retired)["item"]
            f.open_service()
            self.assertEqual(cancelled["state"], "cancelled")
            self.assertEqual(self.owner(action="cancel_pending", **retired)["item"], cancelled)
            self.owner(409, **dict(approve, **retired))
            queue.assert_not_called()
        with patch.object(org_inboxes, "request", wraps=org_inboxes.request) as queue:
            self.owner(**approve)  # Drop the first response after commit.
            f.open_service()
            receipt = self.owner(action="receipt", **request)["item"]
            self.assertEqual(receipt["state"], "succeeded")
            self.assertNotIn("data", receipt)
            self.assertEqual(self.owner(action="cancel_pending", **request)["item"], receipt)
            self.assertEqual(self.owner(**approve)["item"], receipt)
            queue.assert_called_once()
        with f.workspace.org_database() as db:
            self.assertEqual(db.execute("SELECT plan FROM org_enrollment WHERE member_id='coordinator'").fetchone()[0], slot)
        worker = agent_apps.Client(Agent(self.agent.path), f.send)
        tools = {t["name"]: t for t in worker.tools(mail)["items"]}
        self.assertNotIn("open_inbox", tools)
        status = worker.call(mail, tools["mail_status"], {}, request_id=agent_apps.request_id())["data"]
        self.assertEqual((status["status"], status["permissions"]), ("checking", []))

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
