"""Hosted HTTPS contract with isolated state, no browser accounts or outbound traffic."""
from dataclasses import replace
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, SkipTest
from unittest.mock import patch
import secrets
import time

if (not all(find_spec(name) for name in ("fastapi","cryptography"))
        or not any(find_spec(name) for name in ("httpx2","httpx"))):
    raise SkipTest("Install cloud requirements and httpx2 or httpx for the hosted HTTP checks.")

from fastapi.testclient import TestClient
from studio import cloud, cloud_identity, org_coordination, org_store, org_runtime


class HostedService(TestCase):
    def setUp(self):
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("offline")))
        self.enterContext(patch.object(cloud_identity, "_verify", side_effect=self.identity))
        self.data = Path(self.enterContext(TemporaryDirectory()))
        self.config = cloud.Config(self.data, "https://studio.example.org",
                  "synthetic.apps.googleusercontent.com","owner@example.org", ("reader@example.org",),
                  secrets.token_urlsafe(32),secrets.token_urlsafe(32),"hosted-model")
        self.key = "sk-fixture-"+secrets.token_urlsafe(32)
        self.headers = {"X-Studio-Gateway":self.config.gateway,"X-Studio-Request":"1","Origin":self.config.origin}
        self.service = cloud.Service(self.config)
        # Exercise controls independently of the background scheduler. Its real
        # structured HTTPS turn and the final charge gate are in test_cloud_provider.
        self.send = self.enterContext(patch.object(org_runtime,"process_one",return_value=False))
        self.app = cloud.routes(self.service)
        self.client = self.enterContext(self.open(self.app))

    def open(self, app):
        return TestClient(app,base_url="https://worker.example.org",headers=self.headers)

    def identity(self, credential, client):
        name, nonce = credential.split("/")
        now = int(time.time())
        return dict(email=name+"@example.org", iss="accounts.google.com",aud=client,
                    nonce=nonce, sub="synthetic"+name, hd="example.org",email_verified=True,
                    iat=now-1,exp=now+3600)

    def login(self, who="owner", client=None):
        c = client or self.client
        init = c.post("/v1/nonce",json={})
        self.assertEqual(init.status_code,200)
        credential = who+"/"+init.json()["nonce"]
        reply = c.post("/v1/login", json={"credential":credential})
        self.assertEqual(reply.status_code,200)
        self.assertNotIn("credential",reply.text)
        return reply

    def save(self, value, rev):
        return self.client.post("/v1/save-key",json={"value":value,"revision":rev})

    def test_portal_permissions_and_sessions(self):
        c = self.client
        self.assertEqual(c.get("/healthz").json(), {"ready":True})
        self.assertEqual(c.get("/v1/snapshot").status_code,401)
        self.assertEqual(c.get("/v1/session",headers={"x-studio-gateway":"unknown"}).status_code,403)
        self.assertEqual(c.get("/api/private/organization").status_code,404)
        self.assertEqual(c.post("/v1/nonce",json={},headers={"Origin":"https://other.example.org"}).status_code,403)
        self.assertEqual(c.get("/v1/reveal-key").status_code,404)
        login = self.login()
        self.assertEqual(login.json()["role"],"owner")
        for line in login.headers.get_list("set-cookie"):
            for flag in ("Secure","HttpOnly","SameSite=strict","Path=/"):
                self.assertIn(flag,line)
        self.assertEqual(self.save(self.key,0).status_code,200)
        viewer = self.open(self.app)
        self.addCleanup(viewer.close)
        self.login("reader",viewer)
        self.assertEqual(viewer.get("/v1/session").json()["role"],"viewer")
        for op in ("settings","messages?member=coordinator"):
            self.assertEqual(viewer.get("/v1/"+op).status_code,403)
        for op in ("save-key","reveal-key","control","message"):
            r = viewer.post("/v1/"+op,json={"role":"owner"})
            self.assertEqual(r.status_code,403)
            self.assertNotIn(self.key,r.text)
        state = viewer.get("/v1/snapshot").json()
        self.assertEqual(c.get("/v1/snapshot").json()["members"],state["members"])
        self.assertEqual(len(state["members"]),42)
        self.assertFalse(state["enabled"])
        message = dict(member_id="coordinator",body="Private test message",version=state["version"],request_id="msg01")
        a = c.post("/v1/message",json=message)
        self.assertEqual(a.status_code,200)
        self.assertEqual(a.json(),c.post("/v1/message",json=message).json())
        self.assertEqual(len(c.get("/v1/messages?member=coordinator").json()["items"]),1)
        self.assertNotIn(message["body"],viewer.get("/v1/snapshot").text)
        self.assertEqual(c.post("/v1/logout",json={}).status_code,200)
        self.assertEqual(c.post("/v1/reveal-key",json={}).status_code,401)
        self.assertEqual(viewer.get("/v1/snapshot").status_code,200)

    def test_owner_history_and_reports_have_independent_windows(self):
        self.login()
        path = "/v1/messages?member=coordinator"
        with org_store.database(self.service.swarm.db_path, write=True) as db:
            now = int(time.time())
            reports = [org_store.event(db,now,"coordinator",kind,"Report "+str(i),"Report body")
                       for i,kind in enumerate(("progress","blocked","waiting","interruption","progress","waiting"))]
            org_store.event(db,now,"marketing","progress","Separate report")
            ids = [org_store.event(db,now,"owner","message","Owner direction",f"Private {i}",peer="coordinator")
                   for i in range(81)]
        first = self.client.get(path).json()
        self.assertEqual(set(first), {"member","items","before","reports"})
        self.assertEqual(first["before"], ids[-40])
        self.assertEqual([r["id"] for r in first["reports"]], reports[::-1][:5])
        self.assertEqual(first["reports"][0], dict(id=reports[-1],title="Report 5",kind="waiting",created_at=now))
        # A concurrent new message must not move the next page's boundary.
        reply = self.client.post("/v1/message",json=dict(member_id="coordinator",body="New",version=1,request_id="new"))
        self.assertEqual(reply.status_code, 200)
        next_page = path+"&before="+str(first["before"])
        second = self.client.get(next_page).json()
        self.assertEqual(second["before"], ids[-80])
        oldest = self.client.get(path+"&before="+str(second["before"])).json()
        self.assertIsNone(oldest["before"])
        self.assertEqual([item["id"] for page in (oldest,second,first) for item in page["items"]],ids)
        self.assertEqual(first["reports"], second["reports"])
        self.assertEqual(first["reports"], oldest["reports"])
        viewer = self.open(self.app)
        self.addCleanup(viewer.close)
        self.login("reader",viewer)
        self.assertEqual(viewer.get(next_page).status_code,403)
        self.assertNotIn("Report 5",viewer.get("/v1/snapshot").text)

    def test_history_cursor_is_one_positive_integer(self):
        self.login()
        path = "/v1/messages?member=coordinator&before="
        for bad in ("", "0", "01", "-1", "1.5", "1&before=2", "1"*19):
            with self.subTest(before=bad):
                self.assertEqual(self.client.get(path+bad).status_code,400)
        self.assertEqual(self.client.get(path+"9"*18).json(),
                         {"member":"coordinator","items":[],"before":None,"reports":[]})

    def test_held_report_stays_hidden_even_when_reply_is_on_an_older_page(self):
        self.login()
        path = "/v1/messages?member=coordinator"
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            now = int(time.time())
            key = org_coordination.create(db,now,dict(track="joint",title="Original",body="Review this."))["project_id"]
            report = org_store.event(db,now,"coordinator","progress","Withheld title","Withheld body")
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(?,'dm:coordinator')", (report,))
            db.execute("INSERT INTO org_brief_links VALUES('event',?,?)", (report,key))
            for i in range(51):
                org_store.event(db,now,"owner","message","New direction",str(i),peer="coordinator")
        self.assertEqual(self.client.get(path).json()["reports"][0]["title"],"Withheld title")
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            db.execute("UPDATE org_briefs_workflow SET phase='archived' WHERE project_id=?", (key,))
        latest = self.client.get(path)
        earlier = self.client.get(path+"&before="+str(latest.json()["before"]))
        for page in (latest,earlier):
            self.assertNotIn("Withheld",page.text)
            self.assertEqual(page.json()["reports"][0]["title"],"Source on hold")
        self.assertTrue(earlier.json()["items"][0]["held"])

    def test_owner_confirmation_and_key_lifetime(self):
        c = self.client
        self.login()
        receipt = self.save(self.key,0)
        self.assertEqual(receipt.status_code,200)
        self.assertNotIn(self.key,receipt.text)
        self.assertEqual(self.save(None,0).status_code,409)
        self.assertNotIn(self.key,c.get("/v1/settings").text)
        plain = c.post("/v1/reveal-key",json={})
        self.assertEqual(plain.json(),{"value":self.key})
        self.assertIn("no-store",plain.headers["cache-control"])
        with patch.object(self.service.identity,"_clock",return_value=int(time.time())+301):
            for op in ("save-key","reveal-key","control"):
                self.assertEqual(c.post("/v1/"+op,json={"action":"start"}).status_code,428)
            self.assertEqual(c.get("/v1/settings").status_code,200)
        for raw in (b'{"value":null,"value":null,"revision":1}',b'{"value":NaN,"revision":1}'):
            self.assertEqual(c.post("/v1/save-key",content=raw,headers={"Content-Type":"application/json"}).status_code,400)
        self.assertEqual(c.post("/v1/message",json={"body":"a"*13000}).status_code,413)
        self.assertEqual(self.save(None,1).json()["configured"],False)
        self.assertIsNone(c.post("/v1/reveal-key",json={}).json()["value"])
        for f in self.data.rglob("*"):
            if f.is_file():
                self.assertNotIn(self.key.encode(),f.read_bytes())

    def test_confirmed_calls_and_explicit_stop(self):
        self.login()
        c = self.client
        original = c.get("/v1/settings").json()
        start = dict(action="start",goal="Test one turn",version=original["version"],request_id="start01",
                     model=self.config.model,confirm_spend=True,budget=1,key_revision=1)
        post = lambda payload:c.post("/v1/control",json=payload)
        self.assertEqual(post(start).status_code,409)
        self.save(self.key,0)
        for override in ({"confirm_spend":False},{"confirm_spend":1},{"budget":0},{"model":"other"},
                         {"key_revision":0},{"version":0},{"action":"code_issue"}):
            self.assertIn(post({**start,**override}).status_code,(400,409))
        self.assertFalse(c.get("/v1/settings").json()["enabled"])
        ticket = post(start)
        self.assertEqual(ticket.status_code,200)
        self.assertTrue(c.get("/v1/settings").json()["authorized"])
        self.assertEqual(self.save(None,1).status_code,409)
        stop = dict(action="stop",version=ticket.json()["version"],request_id="stop01")
        with patch.object(self.service.identity,"_clock",return_value=int(time.time())+301):
            self.assertEqual(post(stop).status_code,200)
        self.assertEqual(post(start).json(),ticket.json())
        self.assertFalse(c.get("/v1/settings").json()["enabled"])
        self.assertEqual(self.save(None,1).status_code,200)
        with org_store.database(self.service.swarm.db_path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def test_single_scheduler_per_volume(self):
        other = cloud.Service(self.config)
        with self.assertRaises(BlockingIOError):
            other.open()

    def test_misconfiguration_does_not_start(self):
        for config in (replace(self.config,gateway=self.config.encryption),
                       replace(self.config,origin="http://localhost"),
                       replace(self.config,workers=0)):
            with self.assertRaises(ValueError):
                cloud.Service(config).open()
        with patch.dict("os.environ",{"CLOUD_DATA_DIR":str(self.data),"RAILWAY_ENVIRONMENT_ID":"fixture"}):
            with self.assertRaises(ValueError):
                cloud.Config.env()
