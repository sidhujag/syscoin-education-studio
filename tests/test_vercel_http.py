"""Vercel HTTP contract with disposable PostgreSQL and synthetic Google sign-in."""

from dataclasses import replace
from importlib.util import find_spec
import os
import time
from unittest import SkipTest, TestCase
from unittest.mock import patch

if (not os.getenv("STUDIO_TEST_PG_URL")
        or not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool"))
        or not any(find_spec(name) for name in ("httpx2","httpx"))):
    raise SkipTest("Requires a disposable STUDIO_TEST_PG_URL, cloud dependencies and httpx2 or httpx.")

from fastapi.testclient import TestClient
from studio import cloud, cloud_identity, org_cases, org_store, sdk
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
            self.assertFalse(db.table_exists("org_turns"))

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

    def test_retired_public_operation_is_not_registered(self):
        from studio import cloud_resources
        from tests.native_signed_checks import schema

        self.login()
        anonymous=self.open()
        viewer=self.open()
        self.login("reader",viewer)
        path=self.service.swarm.db_path
        def snapshot():
            with org_store.database(path) as db:
                for table in ("org_public_accounts","org_public_posts","org_public_media",
                              "org_story_reviews","org_story_renders"):
                    self.assertFalse(db.table_exists(table))
                self.assertIsNone(db.execute("""SELECT 1 FROM information_schema.columns
                    WHERE table_schema=current_schema() AND table_name='org_work' AND column_name='story'""").fetchone())
                counts=tuple(db.execute("SELECT count(*) FROM "+table).fetchone()[0]
                             for table in ("org_events","org_receipts","studio_media"))
                return schema(db),counts,path.revision()
        before=snapshot()
        inventory=self.client.get(API+"resources")
        self.assertEqual(inventory.status_code,200,inventory.text)
        self.assertNotIn("public",inventory.json())
        self.assertTrue({"servers","providers"} <= inventory.json().keys())
        # The first real resource read may initialize only the current inventory.
        initialized=snapshot()
        allowed={("studio_resources","r"),("studio_resources_pkey","i")}
        self.assertEqual(set(initialized[0])-set(before[0]),allowed-set(before[0]))
        self.assertEqual(set(before[0])-set(initialized[0]),set())
        self.assertEqual(initialized[1:],before[1:])
        before=initialized
        self.assertEqual(self.client.get(API+"resources").json(),inventory.json())
        self.assertEqual(snapshot(),before)
        file="f"*64
        fields={"media_export":{},"media_file":{"format":"svg","sha256":file,"previous":""},
                "media_confirm":{"format":"svg","sha256":file,"remote":"124"},
                "media_withdraw":{}}
        with patch.object(cloud_resources,"_database",side_effect=AssertionError("No vault access")) as vault:
            for action,extra in fields.items():
                data=dict(action=action,approved=True,post_id=1,digest="a"*64,**extra)
                with self.subTest(action=action):
                    with patch.object(org_store,"database",side_effect=AssertionError("No workspace access")) as workspace:
                        for client in (anonymous,viewer,self.client):
                            result=client.post(API+"public",json=data)
                            self.assertEqual(result.status_code,404,result.text)
                            self.assertEqual(result.json(),{"error":"Unknown operation."})
                        workspace.assert_not_called()
                    self.assertIn("no-store",result.headers["cache-control"])
                    self.assertEqual(snapshot(),before)
            self.assertEqual(self.client.post(API+"public",json=dict(data,approved=False)).status_code,404)
            self.assertEqual(self.client.post(API+"public",json=dict(action="questions",provider="x",page=1)).status_code,404)
            with patch.object(org_store,"database",side_effect=AssertionError("No workspace access")) as workspace:
                for client in (anonymous,viewer,self.client):
                    result=client.post(API+"storyboard",json=dict(action="export"))
                    self.assertEqual(result.status_code,404,result.text)
                    self.assertEqual(result.json(),{"error":"Unknown operation."})
                workspace.assert_not_called()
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

    def _owner_upload_commit_current_session(self, part):
        from base64 import b64encode
        from concurrent.futures import ThreadPoolExecutor
        from io import BytesIO
        from uuid import UUID
        from wave import open as wave_open
        from studio import cloud_media
        from psycopg.pq import TransactionStatus

        self.login()
        alternate=self.open()
        self.login(client=alternate)
        token=self.client.cookies[cloud.SESSION]
        other_token=alternate.cookies[cloud.SESSION]
        self.assertNotEqual(token,other_token)
        identity=self.service.identity
        validate=identity.validate
        principal,alternative=validate(token),validate(other_token)
        self.assertEqual((principal.email,principal.role),(alternative.email,alternative.role))
        clock=max(principal.fresh_until,alternative.fresh_until)+1
        path=self.service.swarm.db_path
        key=UUID("95d357a0-d5bf-42d8-a4ac-76aca0377bd3")
        buffer=BytesIO()
        with wave_open(buffer,"wb") as audio:
            audio.setnchannels(1)
            audio.setsampwidth(1)
            audio.setframerate(8000)
            audio.writeframes(b"\x80"*(cloud_media.CHUNK+100))
        data=buffer.getvalue()
        cut=cloud_media.CHUNK
        payloads=[dict(id=str(key),part=0,data=b64encode(data[:cut]).decode("ascii"),
                       mime="audio/wav",size=len(data),preview=""),
                  dict(id=str(key),part=1,data=b64encode(data[cut:]).decode("ascii"))]
        payload=payloads[part]
        def state(pg):
            return dict(media=list(map(tuple,pg.execute("SELECT id,mime,size,preview,event_id,position FROM studio_media ORDER BY id"))),
                        chunks=list(map(tuple,pg.execute("SELECT id,part,data FROM studio_media_chunk ORDER BY id,part"))),
                        usage=cloud_media.usage(pg),
                        events=list(map(tuple,pg.execute("SELECT * FROM org_events ORDER BY id"))),
                        log=list(map(tuple,pg.execute("SELECT * FROM org_chat_log ORDER BY event_id"))),
                        receipts=list(map(tuple,pg.execute("SELECT * FROM org_receipts ORDER BY request_id"))))
        def saved():
            with self.pool.connection() as pg:
                return state(pg)
        cold_service=self.fixture.cold(self.config)
        cold=self.open(service=cold_service,cookies=self.client.cookies)
        original=cloud_media.transfer
        def ok(reply):
            self.assertEqual(reply.status_code,200,reply.text)
            self.assertEqual(reply.json(),{"ok":True})
        if part:
            ok(alternate.post(API+"upload",json=payloads[0]))
        before=saved()
        revision=path.revision()
        expected=dict(before,chunks=sorted([*before["chunks"],(key,part,data[cut:] if part else data[:cut])]))
        if not part:
            expected["media"]=sorted([*before["media"],(key,"audio/wav",len(data),b"",None,None)])
            expected["usage"]=dict(before["usage"],bytes=before["usage"]["bytes"]+len(data))
        observed=[]
        def stage(service,pg,fields,*,upload):
            result=original(service,pg,fields,upload=upload)
            if upload and fields==payload:
                self.assertFalse(observed)
                self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
                self.assertEqual(state(pg),expected)
                observed.append(True)
                with ThreadPoolExecutor(1) as worker:
                    reply=worker.submit(cold.post,API+"logout",json={}).result(timeout=5)
                self.assertEqual(reply.status_code,200,reply.text)
                self.assertIsNone(validate(token))
                self.assertIsNotNone(validate(other_token))
            return result
        with patch.object(identity,"_clock",return_value=clock):
            self.assertEqual(validate(token),principal)
            self.assertEqual(validate(other_token),alternative)
            self.assertIsNone(validate(token,fresh=True))
            self.assertIsNone(validate(other_token,fresh=True))
            with patch.object(cloud_media,"transfer",side_effect=stage):
                reply=self.client.post(API+"upload",json=payload)
            self.assertEqual(observed,[True])
            if reply.status_code==200:
                self.assertEqual(reply.json(),{"ok":True})
                self.assertEqual(saved(),expected)
                self.assertEqual(path.revision(),revision)
                self.fail("Ordinary owner upload committed after its exact cookie was revoked.")
            self.assertEqual(reply.status_code,401,reply.text)
            self.assertEqual(saved(),before)
            self.assertEqual(path.revision(),revision)
            self.assertEqual(self.client.post(API+"upload",json=payload).status_code,401)
            ok(alternate.post(API+"upload",json=payload))
            self.assertEqual(saved(),expected)
            self.assertEqual(path.revision(),revision)
            ok(alternate.post(API+"upload",json=payload))
            self.assertEqual(saved(),expected)
            self.assertEqual(path.revision(),revision)

    def test_owner_upload_part0_cannot_commit_after_exact_ordinary_cookie_logout(self):
        self._owner_upload_commit_current_session(0)

    def test_owner_upload_part1_cannot_commit_after_exact_ordinary_cookie_logout(self):
        self._owner_upload_commit_current_session(1)

    def test_owner_seen_cannot_commit_after_exact_ordinary_cookie_logout(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from psycopg.pq import TransactionStatus
        from studio import org_chat

        self.login()
        alternate=self.open()
        self.login(client=alternate)
        token=self.client.cookies[cloud.SESSION]
        other_token=alternate.cookies[cloud.SESSION]
        self.assertNotEqual(token,other_token)
        principal=self.service.identity.validate(token)
        other=self.service.identity.validate(other_token)
        self.assertEqual((principal.email,principal.role),(other.email,other.role))
        path=self.service.swarm.db_path
        agent=self.fixture.agents["engineering"]
        thread="dm:"+self.engineering

        def ok(reply):
            self.assertEqual(reply.status_code,200,reply.text)
            return reply.json()
        def inbox(client=alternate):
            return ok(client.get(API+"inbox"))
        def head(page):
            row,=[r for r in page["latest"] if r["thread"]==thread]
            return row
        def post_reply(number):
            version=ok(self.client.get(API+"settings"))["version"]
            event=ok(self.client.post(API+"message",json=dict(member_id=self.engineering,
                body=f"Fictional question {number}.",version=version,
                request_id=f"seen-cookie-question-{number}")))["event_id"]
            msg=next(m for m in agent.inbox()["result"]["messages"] if m["id"]==event)
            return agent.reply(event,f"Fictional answer {number}.",source=msg["source"])["result"]["event"]

        first=post_reply(1)
        earlier=inbox()
        self.assertEqual(head(earlier),dict(thread=thread,id=first,sender=self.engineering,kind="dm",count=1))
        second=post_reply(2)
        self.assertGreater(second,first)
        before_inbox=inbox()
        self.assertEqual(head(before_inbox),dict(thread=thread,id=second,sender=self.engineering,kind="dm",count=2))
        self.assertEqual(before_inbox["unread"],earlier["unread"]+1)
        data=dict(thread=thread,through=first)
        original=org_store.database
        cold=self.fixture.cold(self.config)
        def state(db):
            return dict(seen=[tuple(r) for r in db.execute("SELECT thread,through FROM org_chat_seen ORDER BY thread")],
                        inbox=org_chat.inbox(db,int(time.time())),
                        events=[tuple(r) for r in db.execute("SELECT * FROM org_events ORDER BY id")],
                        log=[tuple(r) for r in db.execute("SELECT * FROM org_chat_log ORDER BY event_id")],
                        decisions=[tuple(r) for r in db.execute("SELECT * FROM org_decision_queue ORDER BY event_id")],
                        receipts=[tuple(r) for r in db.execute("SELECT * FROM org_receipts ORDER BY request_id")])
        def saved(workspace=path):
            with original(workspace) as db:
                return state(db)
        before=saved()
        revision=path.revision()
        self.assertEqual(before["inbox"],before_inbox)
        self.assertFalse(any(t==thread for t,_ in before["seen"]))
        expected=dict(before,seen=sorted([*before["seen"],(thread,first)]),
                      inbox=dict(before_inbox,unread=before_inbox["unread"]-1,
                                 latest=[dict(r,count=1) if r["thread"]==thread else r for r in before_inbox["latest"]]))
        staged=[]
        observed=[]
        validate=self.service.identity.validate
        def revoke():
            self.assertFalse(observed)
            def logout():
                self.assertEqual(saved(cold.swarm.db_path),before)
                self.assertEqual(cold.swarm.db_path.revision(),revision)
                cold.identity.logout(token)
            with ThreadPoolExecutor(1) as worker:
                worker.submit(logout).result(timeout=5)
            observed.append(True)
            self.assertIsNone(validate(token))
            self.assertIsNotNone(validate(other_token))
        @contextmanager
        def stage_before_commit(location,write=False,**kwargs):
            borrowed=getattr(self.pool.local,"connection",None) is not None
            with original(location,write=write,**kwargs) as db:
                yield db
                if write and location is path:
                    self.assertIs(db._pg,self.pool.local.connection)
                    self.assertEqual(db._pg.info.transaction_status,TransactionStatus.INTRANS)
                    self.assertEqual(state(db),expected)
                    self.assertEqual(db.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0],revision)
                    staged.append(borrowed)
                    # The unguarded parent has no later session check and
                    # commits when this outer workspace writer exits.
                    if not borrowed:
                        revoke()
        def revoke_after_last_read(session,**kwargs):
            user=validate(session,**kwargs)
            if session==token and user==principal and staged and staged[-1] and not observed:
                pg=self.pool.local.connection
                self.assertEqual(pg.info.transaction_status,TransactionStatus.INTRANS)
                self.assertEqual(list(map(tuple,pg.execute("SELECT thread,through FROM org_chat_seen ORDER BY thread"))),expected["seen"])
                self.assertEqual(pg.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0],revision)
                # Return the original successful check after exact cold
                # logout. Only the committing auth-row fence can win now.
                revoke()
            return user
        with patch.object(self.service.identity,"_clock",return_value=principal.fresh_until):
            self.assertIsNone(validate(token,fresh=True))
            self.assertEqual(validate(token),principal)
            with patch.object(org_store,"database",side_effect=stage_before_commit),patch.object(
                    self.service.identity,"validate",side_effect=revoke_after_last_read):
                reply=self.client.post(API+"seen",json=data)
        self.assertEqual(len(staged),1)
        self.assertEqual(observed,[True])
        self.assertIsNone(validate(token))
        self.assertIsNotNone(validate(other_token))
        if reply.status_code==200:
            self.assertEqual(reply.json(),{"through":first})
            self.assertEqual(saved(cold.swarm.db_path),expected)
            self.assertEqual(path.revision(),revision+1)
            self.fail("Ordinary owner unread cursor committed after its exact cookie was revoked.")
        self.assertEqual(reply.status_code,401,reply.text)
        self.assertEqual(staged,[True])
        self.assertEqual(saved(cold.swarm.db_path),before)
        self.assertEqual(path.revision(),revision)
        self.assertEqual(self.client.post(API+"seen",json=data).status_code,401)
        self.assertEqual(inbox(),before_inbox)
        with patch.object(self.service.identity,"_clock",return_value=other.fresh_until):
            self.assertIsNone(validate(other_token,fresh=True))
            self.assertEqual(validate(other_token),other)
            self.assertEqual(ok(alternate.post(API+"seen",json=data)),{"through":first})
            self.assertEqual(saved(),expected)
            self.assertEqual(path.revision(),revision+1)
            # The same exact replay is ordinary and cannot change revision.
            self.assertEqual(ok(alternate.post(API+"seen",json=data)),{"through":first})
            self.assertEqual(saved(),expected)
            self.assertEqual(path.revision(),revision+1)
            self.assertEqual(inbox(),expected["inbox"])
            self.assertEqual(ok(alternate.post(API+"seen",json=dict(data,through=second))),{"through":second})
            advanced=saved()
            self.assertEqual(advanced["seen"],sorted([*before["seen"],(thread,second)]))
            self.assertEqual(advanced["inbox"],dict(before_inbox,unread=before_inbox["unread"]-2,
                latest=[r for r in before_inbox["latest"] if r["thread"]!=thread]))
            self.assertEqual({k:v for k,v in advanced.items() if k not in ("seen","inbox")},
                             {k:v for k,v in before.items() if k not in ("seen","inbox")})
            self.assertEqual(path.revision(),revision+2)
            self.assertEqual(ok(alternate.post(API+"seen",json=data)),{"through":first})
            self.assertEqual(saved(),advanced)
            self.assertEqual(path.revision(),revision+2)
        self.assert_no_hosted()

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
