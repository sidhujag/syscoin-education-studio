"""Owner-only navigation through the real Apps routes on a disposable team."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_peer_compute, agent_resources, app_native, app_resources, cloud_apps, org_apps
from tests import test_app_resources, test_peer_compute as cpu, test_peer_resources


class ResourceActions(TestCase):
    read = test_peer_resources.Resources.read
    tearDown = test_peer_resources.Resources.tearDown

    def setUp(self):
        test_peer_resources.Resources.setUp(self)
        self.f.service.apps = org_apps.Hub(native=app_resources.APPS)
        self.f.user.expires_at = self.f.now + 200
        self.enterContext(patch.object(cloud_apps, "time", SimpleNamespace(time=lambda: self.f.now)))

    def test_app_request_keeps_the_decimal_identifier_before_routing(self):
        headers = {"X-Studio-Request": "1", "Origin": self.f.service.config.origin, "content-type": "application/json"}
        with patch.object(cloud_apps, "portal", return_value={}) as route:
            for token, status in (("939126185500000128.0", 200), ("9.39126185500000128e17", 200),
                                  ("735.00000000000001", 400), ("1e1000", 400)):
                route.reset_mock()
                raw = '{"action":"call","arguments":{"id":' + token + '}}'
                response = self.f.http.post("/api/studio?op=apps", headers=headers, content=raw)
                self.assertEqual(response.status_code, status)
                if status == 200:
                    self.assertIs(type(route.call_args.args[-1]["arguments"]["id"]), int)
                    self.assertEqual(route.call_args.args[-1]["arguments"]["id"], 939126185500000128)
                else:
                    route.assert_not_called()

    def api(self, action, *, expected=200, **data):
        headers = {"X-Studio-Request": "1", "Origin": self.f.service.config.origin}
        reply = self.f.http.post("/api/studio?op=apps", headers=headers, json=dict(action=action, **data))
        self.assertEqual(reply.status_code, expected, reply.text)
        self.assertIn("no-store", reply.headers["cache-control"])
        return reply.json()

    def open(self, name, tool):
        app = next(a for a in self.api("catalog")["items"] if a["id"] == "studio." + name)
        self.target = dict(app=app["id"], revision=app["revision"])
        spec = next(t for t in self.api("tools", **self.target)["items"] if t["name"] == tool)
        return self.follow(dict(tool=spec, arguments={}))

    def follow(self, choice, *, expected=200, **extra):
        tool = choice["tool"]
        result = self.api("call", **self.target, tool=tool["name"], version=tool["version"],
                          arguments=dict(choice["arguments"], **extra), request_id=agent_apps.request_id(),
                          expected=expected)
        return result.get("item")

    def test_paging_and_selection_survive_new_activity_without_recording_private_actions(self):
        self.assertNotIn("actions", self.open("resources", "uses"))
        ids = [self.read()["use"] for _ in range(17)]
        page = self.open("resources", "uses")
        self.assertEqual(page["data"], test_peer_resources.Resources.board(self))
        self.assertIn("at", page["timestamps"])
        *choices, older = page["actions"]
        self.assertEqual(len(choices), 16)
        for i, choice in enumerate(choices):
            receipt = ids[-1 - i]
            self.assertEqual((choice["group"], choice["row"]), ("events", i))
            self.assertEqual(choice["arguments"], dict(batch=self.batch, id=receipt))
            self.assertEqual(choice["tool"]["name"], "inspect")
            self.assertTrue(choice["tool"]["fresh"])
            self.assertIn(f"#{receipt}", choice["target"])
            self.assertIn("Lin", choice["target"])
            self.assertNotIn(self.batch, choice["target"])
        self.assertEqual((older["label"], older["arguments"]), ("Next page", dict(before=ids[1])))
        self.read()
        last, = self.follow(older)["actions"]
        self.assertEqual(last["arguments"]["id"], ids[0])
        selected = self.follow(choices[5])
        agent_resources.verify(selected["data"], workspace=self.reader.workspace, event=ids[-6])
        saved = self.api("receipt", **self.target, request_id=selected["request_id"])["item"]
        self.assertTrue({"actions", "timestamps", "data"}.isdisjoint(saved))
        self.assertIn("knowledge", self.reader.catalog()["resources"])

    def test_review_requires_fresh_owner_and_reason_and_tracks_exact_hold(self):
        self.read()
        event = self.read()["use"]
        current, other = self.open("resources", "uses")["actions"]

        def expired(token, fresh=False):
            return None if fresh else self.f.user

        with patch.object(self.f.service.identity, "validate", side_effect=expired):
            self.follow(current, expected=428)
        restrict, = self.follow(current)["actions"]
        self.assertEqual((restrict["tool"]["name"], restrict["tool"]["effect"]), ("restrict", "change"))
        self.assertEqual(restrict["arguments"], dict(batch=self.batch, id=event))
        self.follow(restrict, expected=400)
        with patch.object(self.f.service.identity, "validate", side_effect=expired):
            self.follow(restrict, expected=428, reason="Check stale sources")
        self.assertIn("knowledge", self.reader.catalog()["resources"])
        self.follow(restrict, reason="Check stale sources")
        self.assertNotIn("knowledge", self.reader.catalog()["resources"])
        self.assertIn("tools", self.reader.catalog()["resources"])
        self.assertNotIn("actions", self.follow(other))
        restore, = self.follow(current)["actions"]
        self.assertEqual((restore["tool"]["name"], restore["tool"]["effect"]), ("restore", "change"))
        self.assertEqual(restore["arguments"], restrict["arguments"])
        self.follow(restore, expected=400)
        self.follow(restore, reason="Sources checked")
        self.assertIn("knowledge", self.reader.catalog()["resources"])
        self.assertNotIn("actions", self.follow(current))
        self.follow(restrict, expected=409, reason="Stale hold")
        self.follow(restore, expected=409, reason="Stale release")
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0], 2)

    def test_owner_freshness_remains_required_until_local_resource_commit(self):
        self.read()
        choice,=self.open("resources","uses")["actions"]
        restrict,=self.follow(choice)["actions"]
        tool=restrict["tool"]
        ref=dict(**self.target,request_id=agent_apps.request_id())
        call=dict(**ref,tool=tool["name"],version=tool["version"],
                  arguments=dict(restrict["arguments"],reason="Check stale sources"))
        current=app_native.Offered.private_view
        elapsed=False
        def session(token, fresh=False):
            return None if fresh and elapsed else self.f.user
        def expire_after_view(*args,**kwargs):
            nonlocal elapsed
            result=current(*args,**kwargs)
            elapsed=True
            return result
        with patch.object(self.f.service.identity,"validate",side_effect=session), \
                patch.object(app_native.Offered,"private_view",expire_after_view):
            self.api("call",**call,expected=428)
        self.assertEqual(self.api("receipt",**ref)["item"]["state"],"not_recorded")
        self.assertIn("knowledge",self.reader.catalog()["resources"])
        self.api("call",**call)
        self.assertNotIn("knowledge",self.reader.catalog()["resources"])
        self.assertEqual(self.api("receipt",**ref)["item"]["state"],"succeeded")
        self.assertEqual(self.api("call",**call)["item"]["state"],"succeeded")
        with self.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_rulings").fetchone()[0],1)

    def test_disabled_app_and_paused_sharing_recheck_current_authority(self):
        self.read()
        inspect, = self.open("resources", "uses")["actions"]
        restrict, = self.follow(inspect)["actions"]
        self.api("preferences", **self.target, enabled=False)
        self.follow(inspect, expected=409)
        self.api("preferences", **self.target, enabled=True)
        self.f.api(dict(action="access", enabled=False, goal="Read a build log",
                        preview=self.f.api()["access"]["preview"]))
        self.assertNotIn("actions", self.follow(inspect))
        self.follow(restrict, expected=409, reason="Outdated approval")

    def test_signed_supervisor_still_uses_the_original_signed_protocol(self):
        event = self.read()["use"]
        client = agent_apps.Client(self.f.agent, self.f.send)
        app, tools = test_app_resources.tools(client, "resources")
        for name, args in (("uses", {}), ("inspect", dict(id=event))):
            result = client.call(app, tools[name], args, request_id=agent_apps.request_id())
            self.assertNotIn("actions", result)
        self.assertEqual(result["data"], self.manager.inspect(event))

    def test_cpu_jobs_are_inspection_only_and_reopen_current_signed_state(self):
        with self.f.db(True) as db:
            cpu.sample(db, self.f.now)
        seat = next(a for a in self.f.api()["compute"]["actors"] if a["actor"] == self.member)
        self.f.api(dict(action="compute_grant", batch=self.batch, actor=self.member, scope=seat["scope"],
                        slot=cpu.SLOT, revision=1, limit=2, minutes=20, operation="allow"))
        self.assertNotIn("actions", self.open("compute", "overview"))
        client = agent_peer_compute.Client(self.agent, self.f.send)
        grant, = client.status()["grants"]
        for operation in ("first", "second"):
            client.submit(grant=grant["grant"], purpose=cpu.PURPOSE, program=cpu.PROGRAM, operation=operation)
        report = self.open("compute", "overview")
        self.assertNotIn(grant["grant"], str(report))
        self.assertNotIn(cpu.PROGRAM, str(report))
        self.assertIn("expires", report["timestamps"])
        self.assertNotIn("started", report["timestamps"])
        self.assertEqual(len(report["actions"]), 2)
        for i, choice in enumerate(report["actions"]):
            job = report["data"]["jobs"][i]
            self.assertEqual(job["state"], "queued")
            self.assertEqual((choice["group"], choice["row"]), ("jobs", i))
            self.assertEqual(choice["arguments"], dict(batch=self.batch, id=job["id"]))
            self.assertEqual((choice["tool"]["name"], choice["tool"]["effect"]), ("inspect", "read"))
            self.assertTrue(choice["tool"]["fresh"])
            self.assertIn(f"#{job['id']}", choice["target"])
        self.f.api(dict(action="compute_revoke", batch=self.batch, id=grant["id"], operation="cancel"))
        inspected = self.follow(report["actions"][0])
        self.assertNotIn("actions", inspected)
        facts = agent_peer_compute.verify(inspected["data"], workspace=client.workspace,
                                           job=report["data"]["jobs"][0]["id"])
        self.assertEqual((facts["operation"], facts["state"]), ("second", "cancelled"))
        self.assertIn("finished", inspected["timestamps"])
