"""Full owner routes under real database transactions, no real hosts or identities."""
from dataclasses import replace
from types import SimpleNamespace
from threading import Event
from unittest import TestCase
from unittest.mock import patch

from tests import test_vercel_http as web
from studio import cloud_meet_host as meet, cloud_resources, org_store

API = web.API


class Hosting(TestCase):
    open = web.VercelHTTP.open
    identity = web.VercelHTTP.identity
    login = web.VercelHTTP.login

    def setUp(self):
        web.VercelHTTP.setUp(self)
        self.service.config = replace(self.config, deployment="prod-one")
        self.service.calendar_reader = SimpleNamespace(reader="calendar", provider="workload",
                                                      status=lambda db, now: None)

    def pair(self, version=1):
        value = dict(label="Faucet", private="fixture-only", username="operator", host="example.invalid",
                     host_key="pinned", fingerprint="print", jobs=True, unit="")
        with cloud_resources._database(self.service) as (pg, cipher):
            nonce, sealed = cloud_resources._seal(cipher, "faucet", version, 100, org_store.compact(value).encode())
            pg.execute("""UPDATE studio_resources SET revision=%s,updated_at=100,nonce=%s,sealed=%s
                          WHERE slot='faucet'""", (version, nonce, sealed))

    def select(self):
        r = self.client.get(API+"meet-host")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn("fixture-only", r.text)
        self.assertNotIn("operator", r.text)
        data = r.json()
        entry, = data["options"]
        return dict(action="auto", revision=data["revision"], slot=entry["slot"], proof=entry["proof"])

    def post(self, data):
        return self.client.post(API+"set-meet-host", json=data)

    def test_read_only_and_viewer(self):
        for op in ("meet-host","personal-profiles"):
            self.assertEqual(self.client.get(API+op).status_code, 401)
        self.login("reader")
        for op in ("meet-host","personal-profiles"):
            self.assertEqual(self.client.get(API+op).status_code, 403)
        for op in ("set-meet-host","prepare-profiles"):
            self.assertEqual(self.client.post(API+op, json={}).status_code, 403)

    def test_paused_profiles_and_cold_receipt(self):
        self.login()
        url=API+"personal-profiles"
        before=self.client.get(url).json()
        self.assertEqual(before["missing"],42)
        request={"preview":before["preview"]}
        reply=self.client.post(API+"prepare-profiles",json=request)
        self.assertEqual(reply.status_code,200)
        self.assertEqual(reply.json()["created"],42)
        self.assertEqual(self.client.post(API+"prepare-profiles",json=request).status_code,409)
        cold=self.open(web.cloud.Service(self.service.config,self.pool),self.client.cookies)
        status=cold.get(url).json()
        self.assertEqual((status["paused"],status["missing"],status["preview"]),(42,0,""))
        self.assertFalse(cold.get(API+"settings").json()["enabled"])
        self.assertIsNone(meet.current(self.service))

    def test_stopped_host_and_revocation(self):
        self.login()
        self.pair()
        req=self.select()
        self.assertIsNone(meet.current(self.service))
        r=self.post(req)
        self.assertEqual(r.status_code,200)
        self.assertEqual(r.json()["state"],"waiting")
        self.assertEqual(self.post(req).status_code,409)
        binding, info = meet.current(self.service)
        self.assertEqual(info["label"],"Faucet")
        meet.observed(self.service,binding,"connected")
        meet.observed(self.service,binding,"busy")
        self.assertEqual(self.client.get(API+"meet-host").json()["state"],"connected")
        settings=self.client.get(API+"settings").json()
        self.assertEqual((settings["calendar"]["state"],settings["enabled"],settings["active"]),("checked",False,0))
        with patch.object(self.service.identity,"_clock",return_value=web.time.time()+360):
            self.assertEqual(self.post(dict(action="disable",revision=1)).status_code,200)
            self.assertEqual(self.post(self.select()).status_code,428)
        meet.observed(self.service,binding,"connected")
        self.assertIsNone(meet.current(self.service))
        self.assertEqual(self.client.get(API+"settings").json()["calendar"]["state"],"stopped")

    def test_changed_enrollment_before_and_after(self):
        self.login()
        self.pair()
        req=self.select()
        self.assertEqual(self.post(dict(req,host="arbitrary")).status_code,400)
        self.assertEqual(self.post(dict(req,proof="wrong")).status_code,409)
        self.pair(2)
        self.assertEqual(self.post(req).status_code,409)
        self.assertEqual(self.post(self.select()).status_code,200)
        binding,_=meet.current(self.service)
        self.pair(3)
        meet.observed(self.service,binding,"connected")
        self.assertIsNone(meet.current(self.service))
        self.assertEqual(self.client.get(API+"meet-host").json()["state"],"changed")
        self.assertEqual(self.client.get(API+"settings").json()["calendar"]["state"],"stopped")

    def test_reader_and_preview_change(self):
        self.login()
        self.pair()
        first=self.select()
        self.service.config=replace(self.service.config,deployment="prod-two")
        self.assertEqual(self.post(first).status_code,409)
        self.assertEqual(self.post(self.select()).status_code,200)
        self.service.calendar_reader.reader="another-calendar"
        self.assertIsNone(meet.current(self.service))
        self.service.calendar_reader=None
        self.assertEqual(self.client.get(API+"meet-host").json()["state"],"changed")
        self.assertIsNone(meet.current(self.service))
        self.assertEqual(self.post(dict(action="disable",revision=1)).status_code,200)
        self.assertEqual(self.post(self.select()).status_code,409)

    def test_expiry_at_commit(self):
        self.login()
        self.pair()
        req=self.select()
        with self.assertRaises(PermissionError):
            meet.change(self.service,req,authorize=lambda:False)
        self.assertIsNone(meet.current(self.service))
        self.assertEqual(self.post(req).status_code,200)

    def test_released_lease_and_concurrent_rollover(self):
        self.login()
        self.pair()
        self.assertEqual(self.post(self.select()).status_code,200)
        binding,_=meet.current(self.service)
        closed=Event()
        def publish(attempt,state,**opts):
            meet.observed(self.service,binding,state,attempt=attempt,**opts)
        for terminal,expected in [("transport","failed"),("stopped","stopped")]:
            closed.clear()
            publish("a","connected",released=closed)
            closed.set()
            publish("a",terminal)
            publish("a","connected",released=closed)
            self.assertEqual(meet.status(self.service)["state"],terminal)
            self.assertEqual(self.service.settings()["calendar"]["state"],expected)
        for build in ("prod-one","prod-two"):
            publish("a","connected")
            new=replace(self.service.config,deployment=build)
            with patch.object(self.service,"config",new):
                publish("b","connected")
            for state in ("stopped","transport","busy","connecting","calendar"):
                publish("a",state)
            with patch.object(self.service,"config",new):
                self.assertEqual(meet.status(self.service)["state"],"connected")
                self.assertEqual(self.service.settings()["calendar"]["state"],"checked")
        publish("c","calendar",released=Event())
        self.assertEqual(meet.status(self.service)["state"],"calendar")
        self.assertEqual(self.service.settings()["calendar"]["state"],"failed")
