"""Vercel HTTP contract with disposable PostgreSQL and synthetic Google sign-in."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib.util import find_spec
import os
import secrets
from threading import Barrier
import time
from unittest import SkipTest, TestCase
from unittest.mock import patch

if (not os.getenv("STUDIO_TEST_PG_URL")
        or not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool"))
        or not any(find_spec(name) for name in ("httpx2","httpx"))):
    raise SkipTest("Requires a disposable STUDIO_TEST_PG_URL, cloud dependencies and httpx2 or httpx.")

from fastapi.testclient import TestClient
from studio import cloud, cloud_identity, org_cases, org_coordination, org_runtime, org_store
from tests.pg_fixture import pg_pool

API = "/api/studio?op="
DM = API+"messages&member=coordinator"


class VercelHTTP(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())
        self.enterContext(patch.dict(os.environ, {"STUDIO_MODEL_PROVIDER":"api",
                                                 "STUDIO_INITIAL_ROSTER":"demo"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("offline")))
        self.enterContext(patch.object(cloud_identity, "_verify", side_effect=self.identity))
        # Only the separate daemon should claim work, even after a successful Start.
        scheduler = self.enterContext(patch.object(org_runtime, "process_one", return_value=False))
        self.addCleanup(scheduler.assert_not_called)
        self.config = cloud.Config("https://studio.example.org", "synthetic.apps.googleusercontent.com",
                                   "owner@example.org", ("reader@example.org",),
                                   secrets.token_urlsafe(32), "hosted-model", workers=2)
        self.key = "sk-fixture-"+secrets.token_urlsafe(32)
        self.service = cloud.Service(self.config, self.pool)
        self.client = self.open()

    def open(self, service=None, cookies=None):
        return self.enterContext(TestClient(cloud.routes(service or self.service),
            base_url=self.config.origin, cookies=cookies,
            headers={"X-Studio-Request":"1", "Origin":self.config.origin}))

    def cold(self, client):
        return self.open(cloud.Service(self.config, self.pool), client.cookies)

    def identity(self, credential, client):
        name, nonce = credential.split("/")
        now = int(time.time())
        return dict(email=name+"@example.org", iss="accounts.google.com", aud=client,
                    nonce=nonce, sub="synthetic"+name, hd="example.org", email_verified=True,
                    iat=now-1, exp=now+3600)

    def login(self, who="owner", client=None):
        c = client or self.client
        init = c.post(API+"nonce", json={})
        self.assertEqual(init.status_code, 200)
        self.assertEqual(init.json()["client_id"], self.config.google_id)
        credential = who+"/"+init.json()["nonce"]
        reply = c.post(API+"login", json={"credential":credential})
        self.assertEqual(reply.status_code, 200)
        self.assertNotIn("credential", reply.text)
        self.assertEqual(reply.json()["role"], "owner" if who=="owner" else "viewer")
        return reply

    def save(self, value, revision):
        return self.client.post(API+"save-key", json={"value":value, "revision":revision})

    def start(self):
        return dict(action="start", goal="Private owner goal", version=1, request_id="start01",
                    model=self.config.model, confirm_spend=True, budget=1, key_revision=1)

    def test_surface_and_request_validation(self):
        c = self.client
        self.assertEqual(c.get(API+"snapshot").status_code, 401)
        self.assertEqual(c.get(API+"session",headers={"X-Studio-Request":"0"}).status_code, 403)
        self.assertEqual(c.get(API+"session",headers={"Host":"other.example.org"}).status_code, 403)
        self.assertEqual(c.post(API+"nonce",json={},headers={"Origin":"https://other.example.org"}).status_code, 403)
        for url in ("/api/private/organization", "/v1/snapshot", API+"reveal-key", API+"organization"):
            self.assertEqual(c.get(url).status_code, 404)
        self.login()
        self.assertEqual(c.get(API+"session&op=snapshot").status_code, 400)
        self.assertEqual(c.get(DM+"&member=marketing").status_code, 400)
        self.assertEqual(c.get(API+"settings&member=coordinator").status_code, 400)
        for raw in (b'{"value":null,"value":null,"revision":1}', b'{"value":NaN,"revision":1}'):
            self.assertEqual(c.post(API+"save-key",content=raw,headers={"Content-Type":"application/json"}).status_code,400)
        self.assertEqual(c.post(API+"message",json={"body":"a"*13000}).status_code, 413)

    def test_alias_has_its_own_sign_in_and_same_origin_requests(self):
        alias = "https://team.example.org"
        config = replace(self.config, alias=alias)
        portal = cloud.routes(cloud.Service(config, self.pool))
        def browser(origin):
            return self.enterContext(TestClient(portal, base_url=origin,
                headers={"X-Studio-Request": "1", "Origin": origin}))

        original, custom = browser(config.origin), browser(alias)
        self.login(client=original)
        self.assertEqual(custom.get(API+"session").status_code, 401)
        self.login(client=custom)
        for client, other in ((custom, config.origin), (original, alias)):
            self.assertEqual(client.get(API+"session").json()["role"], "owner")
            self.assertEqual(client.get(API+"snapshot", headers={"Origin": other}).status_code, 403)
            self.assertEqual(client.post(API+"nonce", json={}, headers={"Origin": other}).status_code, 403)
        self.assertEqual(custom.get(API+"snapshot").json()["members"], original.get(API+"snapshot").json()["members"])
        self.assertEqual(browser(alias+".invalid").get(API+"session").status_code, 403)
        self.assertEqual(self.client.get(API+"session", headers={"Host":"team.example.org","Origin":alias}).status_code, 403)

    def test_rejects_ambiguous_cookies_and_unsupported_requests(self):
        c = self.client
        duplicate = f"{cloud.SESSION}=one; {cloud.SESSION}=two"
        self.assertEqual(c.get(API+"session",headers={"Cookie":duplicate}).status_code,400)
        self.assertEqual(c.put(API+"control",json={}).status_code,405)
        self.assertEqual(c.post(API+"nonce",json={},headers={"Content-Encoding":"gzip"}).status_code,415)
        self.assertEqual(c.post(API+"nonce",content=b"{}").status_code,415)

    def test_challenge_session_and_logout_cross_cold_starts(self):
        challenge = self.client.post(API+"nonce", json={}).json()["nonce"]
        c = self.cold(self.client)
        login = c.post(API+"login", json={"credential":"owner/"+challenge})
        self.assertEqual(login.status_code, 200)
        self.assertIn(cloud.SESSION, c.cookies)
        for line in login.headers.get_list("set-cookie"):
            for flag in ("Secure","HttpOnly","SameSite=strict","Path=/"):
                self.assertIn(flag,line)
        other = self.cold(c)
        self.assertEqual(other.get(API+"session").json()["role"], "owner")
        self.assertEqual(other.post(API+"logout", json={}).status_code, 200)
        self.assertIn(cloud.SESSION, c.cookies)
        self.assertEqual(c.get(API+"session").status_code, 401)

    def test_policy_changes_require_new_sign_in(self):
        self.login("reader")
        changed = replace(self.config, owner="reader@example.org", viewers=(self.config.owner,))
        other = self.open(cloud.Service(changed, self.pool), self.client.cookies)
        self.assertEqual(other.get(API+"session").status_code, 401)
        self.assertEqual(other.get(API+"settings").status_code, 401)
        self.assertEqual(self.client.get(API+"session").json()["role"], "viewer")

    def test_stopped_owner_message_is_private_and_idempotent(self):
        self.login()
        self.assertEqual(self.save(self.key,0).status_code,200)
        viewer = self.open()
        self.login("reader",viewer)
        viewer = self.cold(viewer)
        self.assertEqual(viewer.get(API+"session").json()["role"],"viewer")
        for op in ("settings","messages&member=coordinator"):
            self.assertEqual(viewer.get(API+op).status_code,403)
        for op in ("save-key","reveal-key","control","message"):
            r = viewer.post(API+op,json={"role":"owner"})
            self.assertEqual(r.status_code,403)
            self.assertNotIn(self.key,r.text)
        state = viewer.get(API+"snapshot").json()
        self.assertEqual(self.client.get(API+"snapshot").json()["members"],state["members"])
        self.assertEqual(len(state["members"]),42)
        self.assertFalse(state["enabled"])
        message = dict(member_id="coordinator",body="Private test message",version=state["version"],request_id="msg01")
        first = self.client.post(API+"message",json=message)
        self.assertEqual(first.status_code,200)
        other = self.cold(self.client)
        self.assertEqual(first.json(),other.post(API+"message",json=message).json())
        self.assertEqual(other.post(API+"message",json={**message,"body":"Changed"}).status_code,409)
        self.assertEqual([i["body"] for i in other.get(DM).json()["items"]],[message["body"]])
        view = viewer.get(API+"snapshot")
        self.assertNotIn(message["body"],view.text)
        self.assertNotIn(self.key,view.text)
        self.assertEqual(view.json()["usage"]["calls"],0)
        self.assertFalse(view.json()["enabled"])

    def test_team_cases_show_only_public_metadata(self):
        self.login()
        viewer = self.open()
        self.login("reader",viewer)
        private = "Only the owner should see this case"
        now = int(time.time())
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            key = org_cases.act(db, now, dict(action="case_create", approved=True, title=private,
                url="https://github.com/syscoin/syscoin/issues/123", lead_id="engineering",
                criteria=private, next_action=private, call_budget=5, due_at=now+600))["case_id"]
            db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,due_at,
                          call_budget,remaining_calls,status,created_at,updated_at)
                          VALUES(1,'engineering',?,?,?,1,5,5,'unanswered',?,?)""", (private,private,private,now,now))
        for c in (self.client, self.cold(viewer)):
            view = c.get(API+"snapshot")
            self.assertNotIn(private,view.text)
            self.assertNotIn("github.com",view.text)
            self.assertEqual(view.json()["cases"],[dict(id=key,title=f"Case #{key}",status="unanswered",
                                                       lead_id="engineering",updated_at=now)])

    def test_owner_history_and_reports_have_independent_windows(self):
        self.login()
        path = DM
        with org_store.database(self.service.swarm.db_path, write=True) as db:
            now = int(time.time())
            reports = [org_store.event(db,now,"coordinator",kind,"Report "+str(i),"Report body")
                       for i,kind in enumerate(("progress","blocked","waiting","interruption","progress","waiting"))]
            org_store.event(db,now,"marketing","progress","Separate report")
            ids = [org_store.event(db,now,"owner","message","Owner direction",f"Private {i}",peer="coordinator")
                   for i in range(81)]
        first = self.client.get(path).json()
        self.assertEqual(set(first), {"member","items","before","reports","preferences","schedule","role_brief"})
        self.assertEqual(first["role_brief"]["member"], "coordinator")
        self.assertEqual(first["schedule"]["member"], "coordinator")
        self.assertEqual(first["preferences"]["member"],"coordinator")
        self.assertEqual(first["before"], ids[-40])
        self.assertEqual([r["id"] for r in first["reports"]], reports[::-1][:5])
        self.assertEqual(first["reports"][0], dict(id=reports[-1],title="Report 5",kind="waiting",created_at=now))
        # A concurrent new message must not move the next page's boundary.
        reply = self.client.post(API+"message",json=dict(member_id="coordinator",body="New",version=1,request_id="new"))
        self.assertEqual(reply.status_code, 200)
        next_page = path+"&before="+str(first["before"])
        second = self.client.get(next_page).json()
        self.assertEqual(second["before"], ids[-80])
        oldest = self.client.get(path+"&before="+str(second["before"])).json()
        self.assertIsNone(oldest["before"])
        self.assertEqual([item["id"] for page in (oldest,second,first) for item in page["items"]],ids)
        self.assertEqual(first["reports"], second["reports"])
        self.assertEqual(first["reports"], oldest["reports"])
        self.assertEqual(first["preferences"], second["preferences"])
        self.assertEqual(first["preferences"], oldest["preferences"])
        self.assertEqual(first["role_brief"], oldest["role_brief"])
        change=dict(member="coordinator",revision=0,voice="cedar",recall=3)
        saved=self.client.post(API+"member-preferences",json=change).json()["preferences"]
        self.assertEqual(saved["revision"],1)
        self.assertEqual(self.client.get(next_page).json()["preferences"],saved)
        viewer = self.open()
        self.login("reader",viewer)
        self.assertEqual(viewer.get(next_page).status_code,403)
        self.assertNotIn("Report 5",viewer.get(API+"snapshot").text)

    def test_owner_changes_only_one_member_across_cold_instances(self):
        self.login()
        lead=API+"messages&member=engineering"
        url=API+"member-preferences"
        initial=self.client.get(DM).json()["preferences"]
        other=self.client.get(lead).json()["preferences"]
        voice=next(v for v in initial["voices"] if v!=initial["default_voice"])
        change=dict(member="coordinator",voice=voice,recall=3,revision=0)
        viewer=self.open()
        self.login("reader",viewer)
        self.assertEqual(viewer.post(url,json=change).status_code,403)
        for extra in ({"recall":4},{"voice":"none"},{"revision":False},{"model":"other"},{"actor":"marketing"}):
            self.assertEqual(self.client.post(url,json=change|extra).status_code,400)
        client=self.cold(self.client)
        result=self.client.post(url,json=change)
        self.assertEqual(result.status_code,200)
        expected=initial|change|{"revision":1}
        self.assertEqual(result.json(),{"preferences":expected})
        self.assertEqual(client.post(url,json=change).status_code,409)
        self.assertEqual(client.get(DM).json()["preferences"],expected)
        self.assertEqual(client.get(lead).json()["preferences"],other)
        self.assertEqual(client.post(url,json=change|dict(revision=1,voice="",recall=6)).status_code,200)
        self.assertEqual(self.client.get(DM).json()["preferences"],initial|{"revision":2})

    def test_signed_out_owner_does_not_finish_a_waiting_guidance_edit(self):
        self.login()
        form = self.client.get(DM).json()["role_brief"]
        auth = self.service.identity
        check = auth.validate
        def leave_after_read(token, **kw):
            user = check(token, **kw)
            if user:
                auth.logout(token)
            return user
        with patch.object(auth, "validate", side_effect=leave_after_read):
            response = self.client.post(API+"role-brief", json=dict(form, text="New priorities."))
        self.assertEqual(response.status_code, 401)
        self.login()
        self.assertEqual(self.client.get(DM).json()["role_brief"], form)

    def test_only_owner_can_set_guidance_for_the_same_current_role(self):
        self.login()
        lead = API+"messages&member=engineering"
        url = API+"role-brief"
        # The schedule includes the read time. Deliberately cross a second
        # while checking that the edit leaves every schedule field intact.
        read_at = int(time.time())
        clock = self.enterContext(patch.object(cloud, "time", wraps=time))
        clock.time.return_value = read_at
        first = self.client.get(DM).json()
        self.assertEqual(first["schedule"]["at"], read_at)
        old = first["role_brief"]
        self.assertEqual(old, dict(member="coordinator", revision=0, assignment=old["assignment"], text=""))
        self.assertTrue(old["assignment"])
        other = self.client.get(lead).json()["role_brief"]
        change = dict(old, text="Notice who is waiting. Follow through once.")
        reader = self.open()
        self.login("reader", reader)
        self.assertEqual(reader.get(DM).status_code, 403)
        self.assertEqual(reader.post(url, json=change).status_code, 403)
        for extra in (dict(revision=False), dict(actor="engineering"), dict(text="t"*801), dict(text=["go"])):
            with self.subTest(extra=extra):
                self.assertEqual(self.client.post(url, json=change|extra).status_code, 400)
        self.assertEqual(self.client.post(url, json=dict(change, member="engineering")).status_code, 409)
        came_back = self.cold(self.client)
        expected = dict(change, revision=1)
        self.assertEqual(self.client.post(url, json=change).json(), {"role_brief":expected})
        self.assertEqual(came_back.post(url, json=change).status_code, 409)
        clock.time.return_value = read_at + 1
        now = came_back.get(DM).json()
        self.assertEqual(now["role_brief"], expected)
        self.assertEqual(now["schedule"], dict(first["schedule"], at=read_at + 1))
        for key in ("preferences", "items"):
            self.assertEqual(now[key], first[key])
        self.assertEqual(came_back.get(lead).json()["role_brief"], other)
        self.assertEqual(came_back.post(url, json=expected).json(), {"role_brief":expected})
        self.assertEqual(came_back.post(url, json=dict(expected,text="")).status_code, 200)
        self.assertEqual(self.client.get(DM).json()["role_brief"], dict(old,revision=2))

    def test_history_cursor_is_one_positive_integer(self):
        self.login()
        path = DM+"&before="
        for bad in ("", "0", "01", "-1", "1.5", "1&before=2", "1"*19):
            with self.subTest(before=bad):
                self.assertEqual(self.client.get(path+bad).status_code,400)
        page = self.client.get(path+"9"*18).json()
        self.assertEqual(page.pop("schedule")["member"], "coordinator")
        self.assertEqual(page.pop("role_brief"), self.client.get(DM).json()["role_brief"])
        self.assertEqual(page,
                         {"member":"coordinator","items":[],"before":None,"reports":[],
                          "preferences":self.client.get(DM).json()["preferences"]})

    def test_held_report_stays_hidden_even_when_reply_is_on_an_older_page(self):
        self.login()
        path = DM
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
        self.login()
        receipt = self.save(self.key,0)
        self.assertEqual(receipt.status_code,200)
        self.assertNotIn(self.key,receipt.text)
        self.assertEqual(self.save(None,0).status_code,409)
        other = self.cold(self.client)
        self.assertNotIn(self.key,other.get(API+"settings").text)
        plain = other.post(API+"reveal-key",json={})
        self.assertEqual(plain.json(),{"value":self.key})
        self.assertIn("no-store",plain.headers["cache-control"])
        with patch.object(self.service.identity,"_clock",return_value=int(time.time())+301):
            for op in ("save-key","reveal-key","control"):
                self.assertEqual(self.client.post(API+op,json={"action":"start"}).status_code,428)
            self.assertEqual(self.client.get(API+"settings").status_code,200)
        self.assertFalse(self.save(None,1).json()["configured"])
        self.assertIsNone(other.post(API+"reveal-key",json={}).json()["value"])

    def test_http_requests_do_not_count_as_daemon_heartbeat(self):
        self.login()
        self.assertEqual(self.save(self.key,0).status_code,200)
        other = self.cold(self.client)
        self.assertFalse(other.get(API+"settings").json()["worker_online"])
        self.assertEqual(other.post(API+"control",json=self.start()).status_code,409)
        self.assertFalse(self.client.get(API+"snapshot").json()["enabled"])
        self.service.heartbeat()
        self.assertTrue(other.get(API+"settings").json()["worker_online"])
        self.assertEqual(other.post(API+"control",json=self.start()).status_code,200)
        self.assertEqual(other.get(API+"snapshot").json()["usage"]["calls"],0)

    def test_start_requires_matching_daemon_deployment_model_and_capacity(self):
        self.login()
        self.assertEqual(self.save(self.key,0).status_code,200)
        for change in ({"deployment":"previous"}, {"model":"other"}, {"workers":1}):
            with self.subTest(change=change):
                cloud.Service(replace(self.config, **change), self.pool).heartbeat()
                state = self.client.get(API+"settings").json()
                self.assertIsNotNone(state["last_seen"])
                self.assertFalse(state["worker_online"])
                self.assertEqual(self.client.post(API+"control",json=self.start()).status_code,409)
                self.assertFalse(self.client.get(API+"snapshot").json()["enabled"])

    def test_independent_reader_agrees_with_the_daemon_across_deployments(self):
        from contextlib import contextmanager
        from studio import worker_readiness
        config=replace(self.config,deployment="current")
        current=cloud.Service(config,self.pool)
        other=cloud.Service(replace(config,deployment="previous"),self.pool)
        env=dict(VERCEL_ENV="production",VERCEL_DEPLOYMENT_ID=config.deployment,
                 CLOUD_API_MODEL=config.model,CLOUD_WORKERS=str(config.workers),
                 DATABASE_URL="postgresql://localhost/example?sslmode=require")

        @contextmanager
        def local_only(url,**kwargs):
            self.assertEqual(url,env["DATABASE_URL"])
            with self.pool.connection() as db:
                try:
                    yield db
                    self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
                    self.assertEqual(db.execute("SHOW statement_timeout").fetchone()[0],"4s")
                finally:
                    db.rollback()
                    db.read_only=None

        def check(expected):
            with patch("psycopg.connect",local_only):
                self.assertEqual(worker_readiness._database(env),expected)
            self.assertEqual(current.presence()[1],expected[0]==0)

        check((2,"unknown"))
        other.heartbeat()
        check((1,"different build"))
        current.heartbeat()
        other.heartbeat()
        check((0,"current"))
        with self.pool.connection() as db:
            db.execute("UPDATE studio_presence_workers SET seen=now()-interval '95 seconds' WHERE deployment='current'")
        check((1,"stale"))
        current.heartbeat()
        check((0,"current"))

    def test_legacy_heartbeat_retains_its_age_across_cold_upgrade(self):
        config=replace(self.config,deployment="rolling")
        for age in (15,300):
            with self.subTest(age=age):
                with self.pool.connection() as db:
                    db.execute("DROP TABLE studio_presence_workers")
                    db.execute("DELETE FROM studio_presence")
                    seen,=db.execute("""INSERT INTO studio_presence VALUES
                        (1,clock_timestamp()-%s*interval '1 second',%s,%s,%s)
                        RETURNING floor(extract(epoch FROM seen))::bigint""",
                        (age,config.model,config.deployment,config.workers)).fetchone()
                expected=(seen,age<90)
                self.assertEqual(cloud.Service(config,self.pool).presence(),expected)
                # A legacy daemon continues to write the original singleton.
                with self.pool.connection() as db:
                    db.execute("UPDATE studio_presence SET seen=clock_timestamp(), deployment='previous'")
                self.assertEqual(cloud.Service(config,self.pool).presence(),expected)

    def test_stop_available_after_worker_heartbeat_expires(self):
        self.login()
        self.service.heartbeat()
        self.assertEqual(self.save(self.key,0).status_code,200)
        start = self.client.post(API+"control",json=self.start())
        self.assertEqual(start.status_code,200)
        with self.pool.connection() as db:
            db.execute("UPDATE studio_presence_workers SET seen=now()-interval '1 hour'")
        other = self.cold(self.client)
        status = other.get(API+"settings").json()
        self.assertFalse(status["worker_online"])
        self.assertTrue(status["enabled"])
        stop = dict(action="stop",version=start.json()["version"],request_id="offline-stop")
        self.assertEqual(other.post(API+"control",json=stop).status_code,200)
        self.assertFalse(self.client.get(API+"snapshot").json()["enabled"])

    def test_confirmed_start_and_explicit_stop_across_services(self):
        self.login()
        self.service.heartbeat()
        c = self.client
        start = self.start()
        self.assertEqual(c.post(API+"control",json=start).status_code,409)
        self.assertEqual(self.save(self.key,0).status_code,200)
        for override in ({"confirm_spend":False},{"confirm_spend":1},{"budget":0},{"model":"other"},
                         {"key_revision":0},{"version":0},{"action":"code_issue"}):
            with self.subTest(override=override):
                self.assertIn(c.post(API+"control",json={**start,**override}).status_code,(400,409))
        self.assertFalse(c.get(API+"settings").json()["enabled"])
        ticket = c.post(API+"control",json=start)
        self.assertEqual(ticket.status_code,200)
        other = self.cold(c)
        self.assertTrue(other.get(API+"settings").json()["authorized"])
        self.assertEqual(self.save(None,1).status_code,409)
        stop = dict(action="stop",version=ticket.json()["version"],request_id="stop01")
        with patch.object(self.service.identity,"_clock",return_value=int(time.time())+301):
            receipt = c.post(API+"control",json=stop)
        self.assertEqual(receipt.status_code,200)
        self.assertEqual(other.post(API+"control",json=stop).json(),receipt.json())
        self.assertEqual(other.post(API+"control",json=start).json(),ticket.json())
        self.assertFalse(other.get(API+"settings").json()["enabled"])
        self.assertEqual(self.save(None,1).status_code,200)
        with org_store.database(self.service.swarm.db_path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

    def test_resume_needs_a_fresh_owner_and_a_real_held_turn(self):
        self.login()
        self.service.heartbeat()
        self.assertEqual(self.save(self.key,0).status_code,200)
        c = self.client
        start=c.post(API+"control",json=self.start()).json()
        retry=dict(action="resume_turn",turn_id=1,version=start["version"],request_id="resume",confirm_spend=True)
        viewer=self.open()
        self.login("reader",viewer)
        self.assertEqual(viewer.post(API+"control",json=retry).status_code,403)
        self.assertNotIn("held_turns",viewer.get(API+"snapshot").json())
        with patch.object(self.service.identity,"_clock",return_value=int(time.time())+301):
            self.assertEqual(c.post(API+"control",json=retry).status_code,428)
        for invalid in (dict(turn_id=True),dict(confirm_spend=1),dict(budget=999)):
            self.assertEqual(c.post(API+"control",json=dict(retry,**invalid)).status_code,400)
        self.assertEqual(c.post(API+"control",json=retry).status_code,409)

    def test_concurrent_start_and_key_change_have_one_winner(self):
        self.login()
        self.service.heartbeat()
        self.assertEqual(self.save(self.key,0).status_code,200)
        other = self.cold(self.client)
        replacement = "sk-fixture-"+secrets.token_urlsafe(32)
        ready = Barrier(2, timeout=5)

        def submit(client, op, body):
            ready.wait()
            return client.post(API+op, json=body).status_code

        with ThreadPoolExecutor(max_workers=2) as executor:
            start = executor.submit(submit, self.client, "control", self.start())
            save = executor.submit(submit, other, "save-key", dict(value=replacement, revision=1))
        self.assertCountEqual((start.result(),save.result()), (200,409))
        started = start.result() == 200
        # Both instances must see the same authorization and credential revision.
        for c in (self.client,other):
            state = c.get(API+"settings").json()
            self.assertEqual(state["enabled"],started)
            self.assertEqual(state["authorized"],started)
            self.assertEqual(state["key"]["revision"],1 if started else 2)
            self.assertEqual(c.post(API+"reveal-key",json={}).json()["value"],
                             self.key if started else replacement)
            self.assertEqual(c.get(API+"snapshot").json()["usage"]["calls"],0)

    def test_hosted_boot_requires_production_and_a_release_id(self):
        variables = dict(STUDIO_PORTAL_ORIGIN=self.config.origin, CLOUD_GOOGLE_CLIENT_ID=self.config.google_id,
                         CLOUD_OWNER_EMAIL=self.config.owner, CLOUD_VAULT_KEY=self.config.encryption,
                         CLOUD_API_MODEL=self.config.model)
        for platform in ({}, {"VERCEL_ENV":"preview","VERCEL_DEPLOYMENT_ID":"dpl_preview"},
                         {"VERCEL_ENV":"production"}, {"VERCEL_ENV":"production","VERCEL_DEPLOYMENT_ID":" "}):
            with self.subTest(platform=platform), patch.dict(os.environ, variables | platform, clear=True):
                with self.assertRaises(ValueError):
                    cloud.Config.env()
        with patch.dict(os.environ, variables, VERCEL_ENV="production", VERCEL_DEPLOYMENT_ID="dpl_live"):
            self.assertEqual(cloud.Config.env().deployment, "dpl_live")
            with patch.dict(os.environ, STUDIO_PORTAL_ALIAS="https://team.example.org"):
                self.assertEqual(cloud.Config.env().alias, "https://team.example.org")

    def test_misconfiguration_does_not_start(self):
        for config in (replace(self.config,origin="http://localhost"), replace(self.config,workers=0),
                       replace(self.config,alias="http://team.example.org"),
                       replace(self.config,alias="https://*.example.org"),
                       replace(self.config,alias="https://team.example.org/")):
            with self.assertRaises(ValueError):
                cloud.Service(config,self.pool)
