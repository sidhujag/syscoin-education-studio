"""Vercel HTTP contract with disposable PostgreSQL and synthetic Google sign-in."""

from dataclasses import replace
from importlib.util import find_spec
import os
import time
from tests import historical_hosted_receipts as archived
from unittest import SkipTest, TestCase
from unittest.mock import patch

if (not os.getenv("STUDIO_TEST_PG_URL")
        or not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool"))
        or not any(find_spec(name) for name in ("httpx2","httpx"))):
    raise SkipTest("Requires a disposable STUDIO_TEST_PG_URL, cloud dependencies and httpx2 or httpx.")

from fastapi.testclient import TestClient
from studio import cloud, cloud_identity, org_cases, org_coordination, org_store, sdk
from tests import independent_pg_fixture

API = "/api/studio?op="
DM = API+"messages&member=coordinator"


class VercelHTTP(TestCase):
    def setUp(self):
        # Real independently signed founder/placements on a disposable PG
        # workspace. Never enable the old hosted scheduler or a central key.
        fixture=self.fixture=independent_pg_fixture.IndependentService()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.pool=fixture.pool
        self.config=replace(fixture.config,deployment="fixture")
        self.service=cloud.Service(self.config,self.pool)
        self.engineering=fixture.members["engineering"]
        self.marketing=fixture.members["marketing"]
        with self.pool.connection() as db:
            db.execute("DELETE FROM studio_presence_workers")
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline fixtures only")))
        self.enterContext(patch.object(cloud_identity,"_verify",side_effect=self.identity))
        self.client=self.open()

    def assert_no_hosted(self):
        with org_store.database(self.service.swarm.db_path) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0],0)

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
        for raw in (b'{"body":null,"body":null,"version":1}', b'{"body":NaN,"version":1}'):
            self.assertEqual(c.post(API+"message",content=raw,headers={"Content-Type":"application/json"}).status_code,400)
        self.assertEqual(c.post(API+"message",json={"body":"a"*13000}).status_code, 413)

    def test_fresh_owner_public_media_without_historical_ledger_is_cleanly_rejected(self):
        from studio import cloud_public, cloud_resources, org_storyboard
        from tests.native_signed_checks import schema

        self.login()
        anonymous=self.open()
        viewer=self.open()
        self.login("reader",viewer)
        path=self.service.swarm.db_path
        def snapshot():
            with org_store.database(path) as db:
                for table in ("org_public_accounts","org_public_posts","org_public_media"):
                    self.assertFalse(db.table_exists(table))
                counts=tuple(db.execute("SELECT count(*) FROM "+table).fetchone()[0]
                             for table in ("org_events","org_receipts","org_turns","studio_media"))
                return schema(db),counts,path.revision()
        before=snapshot()
        file="f"*64
        fields={"media_export":{},"media_file":{"format":"svg","sha256":file,"previous":""},
                "media_confirm":{"format":"svg","sha256":file,"remote":"124"},
                "media_withdraw":{}}
        with (patch.object(org_storyboard,"export",side_effect=AssertionError("No media rendering")) as render,
              patch.object(cloud_resources,"_database",side_effect=AssertionError("No vault access")) as vault):
            for action,extra in fields.items():
                data=dict(action=action,approved=True,post_id=1,digest="a"*64,**extra)
                with self.subTest(action=action):
                    self.assertEqual(anonymous.post(API+"public",json=data).status_code,401)
                    self.assertEqual(viewer.post(API+"public",json=data).status_code,403)
                    with patch.object(org_store,"database",side_effect=AssertionError("No workspace access")) as workspace:
                        with self.assertRaisesRegex(ValueError,r"^Project accounts are managed by independent agents\.$"):
                            cloud_public.edit(self.service,data)
                        workspace.assert_not_called()
                    result=self.client.post(API+"public",json=data)
                    self.assertEqual(result.status_code,400,result.text)
                    self.assertEqual(result.json(),{"error":"Invalid Studio request. Check the fields and limits."})
                    self.assertIn("no-store",result.headers["cache-control"])
                    self.assertEqual(snapshot(),before)
            self.assertEqual(self.client.post(API+"public",json=dict(data,approved=False)).status_code,400)
            self.assertEqual(self.client.post(API+"public",json=dict(action="questions",provider="x",page=1)).status_code,400)
            render.assert_not_called()
            vault.assert_not_called()
        self.assertEqual(snapshot(),before)
        self.assert_no_hosted()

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

    def test_independent_owner_message_is_private_idempotent_and_replayed_only_to_recipient(self):
        self.login()
        viewer = self.open()
        self.login("reader",viewer)
        viewer = self.cold(viewer)
        self.assertEqual(viewer.get(API+"session").json()["role"],"viewer")
        for op in ("settings","messages&member=coordinator"):
            self.assertEqual(viewer.get(API+op).status_code,403)
        self.assertEqual(viewer.post(API+"message",json={"role":"owner"}).status_code,403)
        for op in ("save-key","reveal-key","control","reply","sessions","member-preferences"):
            self.assertEqual(viewer.post(API+op,json={"role":"owner"}).status_code,404)
            self.assertEqual(self.client.post(API+op,json={"role":"owner"}).status_code,404)
        state=viewer.get(API+"snapshot").json()
        self.assertEqual({m["id"] for m in state["members"]},set(self.fixture.members.values()))
        message=dict(member_id="coordinator",body="Private test message",version=state["version"],request_id="msg01")
        first=self.client.post(API+"message",json=message)
        self.assertEqual(first.status_code,200,first.text)
        other=self.cold(self.client)
        self.assertEqual(first.json(),other.post(API+"message",json=message).json())
        self.assertEqual(other.post(API+"message",json={**message,"body":"Changed"}).status_code,409)
        self.assertEqual([i["body"] for i in other.get(DM).json()["items"]],[message["body"]])
        self.assertNotIn(message["body"],viewer.get(API+"snapshot").text)
        self.assertNotIn(message["body"],other.get(API+"messages&member="+self.marketing).text)
        # Current recipient actually authenticates through its own SDK identity,
        # sees the stored DM once, and can acknowledge the durable cursor locally.
        recipient=sdk.Client(self.fixture.root/"coordinator",self.fixture.transport)
        page=recipient.events(after=0)
        key=first.json()["event_id"]
        self.assertEqual([event["id"] for event in page["events"]].count(key),1)
        self.assertNotIn(key,[event["id"] for event in self.fixture.agents["marketing"].events(after=0)["events"]])
        recipient.acknowledge_events(page["cursor"])
        self.assertNotIn(key,[event["id"] for event in recipient.events()["events"]])
        self.assert_no_hosted()

    def test_team_cases_show_only_public_metadata(self):
        self.login()
        viewer = self.open()
        self.login("reader",viewer)
        private = "Only the owner should see this case"
        now = int(time.time())
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            key = org_cases.act(db, now, dict(action="case_create", approved=True, title=private,
                url="https://github.com/syscoin/syscoin/issues/123", lead_id=self.engineering,
                criteria=private, next_action=private, call_budget=5, due_at=now+600))["case_id"]
            db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,due_at,
                          call_budget,remaining_calls,status,created_at,updated_at)
                          VALUES(1,%s,%s,%s,%s,1,5,5,'unanswered',%s,%s)""", (self.engineering,private,private,private,now,now))
        for c in (self.client, self.cold(viewer)):
            view = c.get(API+"snapshot")
            self.assertNotIn(private,view.text)
            self.assertNotIn("github.com",view.text)
            self.assertEqual(view.json()["cases"],[dict(id=key,title=f"Case #{key}",status="unanswered",
                                                       lead_id=self.engineering,updated_at=now)])

    def test_owner_history_and_reports_have_independent_windows(self):
        self.login()
        path = DM
        with org_store.database(self.service.swarm.db_path, write=True) as db:
            now = int(time.time())
            reports = [org_store.event(db,now,"coordinator",kind,"Report "+str(i),"Report body")
                       for i,kind in enumerate(("progress","blocked","waiting","interruption","progress","waiting"))]
            org_store.event(db,now,self.marketing,"progress","Separate report")
            ids = [org_store.event(db,now,"owner","message","Owner direction",f"Private {i}",peer="coordinator")
                   for i in range(81)]
        first = self.client.get(path).json()
        self.assertEqual(set(first), {"member","items","before","reports","role_brief","voice","meet_voice","voice_provider"})
        self.assertEqual(first["voice_provider"],"unavailable")
        self.assertFalse(first["voice"])
        self.assertEqual(first["role_brief"]["member"], "coordinator")
        self.assertEqual(first["before"], ids[-40])
        self.assertEqual([r["id"] for r in first["reports"]], reports[::-1][:5])
        self.assertEqual(first["reports"][0], dict(id=reports[-1],title="Report 5",kind="waiting",created_at=now))
        # A concurrent new message must not move the next page's boundary.
        reply = self.client.post(API+"message",json=dict(member_id="coordinator",body="New",version=self.client.get(API+"snapshot").json()["version"],request_id="new"))
        self.assertEqual(reply.status_code, 200)
        next_page = path+"&before="+str(first["before"])
        second = self.client.get(next_page).json()
        self.assertEqual(second["before"], ids[-80])
        oldest = self.client.get(path+"&before="+str(second["before"])).json()
        self.assertIsNone(oldest["before"])
        self.assertEqual([item["id"] for page in (oldest,second,first) for item in page["items"]],ids)
        self.assertEqual(first["reports"], second["reports"])
        self.assertEqual(first["reports"], oldest["reports"])
        self.assertEqual(first["role_brief"], oldest["role_brief"])
        viewer = self.open()
        self.login("reader",viewer)
        self.assertEqual(viewer.get(next_page).status_code,403)
        self.assertNotIn("Report 5",viewer.get(API+"snapshot").text)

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
        lead = API+"messages&member="+self.engineering
        url = API+"role-brief"
        read_at = int(time.time())
        clock = self.enterContext(patch.object(cloud, "time", wraps=time))
        clock.time.return_value = read_at
        first = self.client.get(DM).json()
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
        self.assertEqual(self.client.post(url, json=dict(change, member=self.engineering)).status_code, 409)
        came_back = self.cold(self.client)
        expected = dict(change, revision=1)
        self.assertEqual(self.client.post(url, json=change).json(), {"role_brief":expected})
        self.assertEqual(came_back.post(url, json=change).status_code, 409)
        clock.time.return_value = read_at + 1
        now = came_back.get(DM).json()
        self.assertEqual(now["role_brief"], expected)
        for key in ("items", "voice", "meet_voice"):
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
        latest=self.client.get(DM).json()
        self.assertEqual(page.pop("role_brief"),latest["role_brief"])
        self.assertEqual(page,
                         {"member":"coordinator","items":[],"before":None,"reports":latest["reports"],
                          "voice":False,"meet_voice":False,"voice_provider":"unavailable"})

    def test_held_report_stays_hidden_even_when_reply_is_on_an_older_page(self):
        self.login()
        path = DM
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            now = int(time.time())
            key = archived.brief(db,now,dict(track="joint",title="Original",body="Review this."))["project_id"]
            report = org_store.event(db,now,"coordinator","progress","Withheld title","Withheld body")
            db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,'dm:coordinator')", (report,))
            db.execute("INSERT INTO org_brief_links VALUES('event',%s,%s)", (report,key))
            for i in range(51):
                org_store.event(db,now,"owner","message","New direction",str(i),peer="coordinator")
        self.assertEqual(self.client.get(path).json()["reports"][0]["title"],"Withheld title")
        with org_store.database(self.service.swarm.db_path,write=True) as db:
            db.execute("UPDATE org_briefs_workflow SET phase='archived' WHERE project_id=%s", (key,))
        latest = self.client.get(path)
        earlier = self.client.get(path+"&before="+str(latest.json()["before"]))
        for page in (latest,earlier):
            self.assertNotIn("Withheld",page.text)
            self.assertEqual(page.json()["reports"][0]["title"],"Source on hold")
        self.assertTrue(earlier.json()["items"][0]["held"])

    def test_http_requests_do_not_count_as_daemon_heartbeat(self):
        self.login()
        other=self.cold(self.client)
        self.assertFalse(other.get(API+"settings").json()["worker_online"])
        self.assertFalse(other.get(API+"settings").json()["worker_online"])
        self.service.heartbeat()
        self.assertTrue(other.get(API+"settings").json()["worker_online"])
        self.assert_no_hosted()

    def test_presence_requires_matching_release_and_capacity(self):
        self.login()
        for change in ({"deployment":"previous"},{"workers":1}):
            with self.subTest(change=change):
                cloud.Service(replace(self.config,**change),self.pool).heartbeat()
                state=self.client.get(API+"settings").json()
                self.assertIsNotNone(state["last_seen"])
                self.assertFalse(state["worker_online"])
        with self.assertRaises(ValueError):
            cloud.Service(replace(self.config,model="retired-hosted"),self.pool)
        self.assert_no_hosted()

    def test_independent_reader_agrees_with_the_daemon_across_deployments(self):
        from contextlib import contextmanager
        from studio import worker_readiness
        config=replace(self.config,deployment="current")
        current=cloud.Service(config,self.pool)
        other=cloud.Service(replace(config,deployment="previous"),self.pool)
        env=dict(VERCEL_ENV="production",VERCEL_DEPLOYMENT_ID=config.deployment,
                 CLOUD_API_MODEL="obsolete-hosted-model",CLOUD_WORKERS=str(config.workers),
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
        with self.pool.connection() as db:
            db.execute("""INSERT INTO studio_presence_workers(deployment,model,capacity,seen)
                VALUES(%s,%s,%s,clock_timestamp())""", (config.deployment,env["CLOUD_API_MODEL"],config.workers))
        # A matching retired model row cannot make the current worker healthy.
        check((1,"different build"))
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
        env["CLOUD_API_MODEL"]="invalid obsolete model"
        check((0,"current"))

    def test_current_heartbeat_retains_its_age_across_cold_reopen(self):
        config=replace(self.config,deployment="rolling")
        for age in (15,300):
            with self.subTest(age=age):
                with self.pool.connection() as db:
                    db.execute("DELETE FROM studio_presence_workers")
                    seen,=db.execute("""INSERT INTO studio_presence_workers(deployment,model,capacity,seen)
                        VALUES(%s,%s,%s,clock_timestamp()-%s*interval '1 second')
                        RETURNING floor(extract(epoch FROM seen))::bigint""",
                        (config.deployment,config.model,config.workers,age)).fetchone()
                expected=(seen,age<90)
                self.assertEqual(cloud.Service(config,self.pool).presence(),expected)
                # A recently reporting different deployment cannot supply this
                # current worker's timestamp or turn its stale state healthy.
                cloud.Service(replace(config,deployment="previous"),self.pool).heartbeat()
                self.assertEqual(cloud.Service(config,self.pool).presence(),expected)

    def test_expired_daemon_does_not_discard_shared_history_or_owner_access(self):
        self.login()
        self.service.heartbeat()
        version=self.client.get(API+"snapshot").json()["version"]
        data=dict(member_id="coordinator",body="Keep the durable message.",version=version,request_id="offline-message")
        self.assertEqual(self.client.post(API+"message",json=data).status_code,200)
        with self.pool.connection() as db:
            db.execute("UPDATE studio_presence_workers SET seen=now()-interval '1 hour'")
        other=self.cold(self.client)
        self.assertFalse(other.get(API+"settings").json()["worker_online"])
        self.assertIn(data["body"],other.get(DM).text)
        self.assertEqual(other.post(API+"message",json=data).status_code,200)
        self.assertEqual(len(other.get(DM).json()["items"]),1)
        self.assert_no_hosted()

    def test_coordination_boot_requires_production_and_a_release_id(self):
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
