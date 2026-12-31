"""Full Studio HTTP, disposable Postgres and synthetic verified Google accounts."""
from hashlib import sha256
from itertools import count
from unittest import TestCase
from unittest.mock import patch

from studio import cloud, org_store
from tests import test_vercel_http as web


API = web.API
GRANTS = API + "channel-people"
POST = API + "channel-post"
CHANNEL = API + "channel-read&member=group:"
EMAIL = "sam@example.org"
NAME = "Sam Miller"


class Channels(TestCase):
    open, cold, identity, login = (web.VercelHTTP.open, web.VercelHTTP.cold,
                                   web.VercelHTTP.identity, web.VercelHTTP.login)

    def setUp(self):
        web.VercelHTTP.setUp(self)
        self.ids = count()
        self.owner = self.login().json()
        self.room = self.create("Workshop")

    def ok(self, reply):
        self.assertEqual(reply.status_code, 200, reply.text)
        self.assertIn("no-store", reply.headers["cache-control"])
        return reply.json()

    def owner_post(self, operation, **data):
        version = self.ok(self.client.get(API + "settings"))["version"]
        data.update(version=version, request_id=f"change-{next(self.ids)}")
        return self.ok(self.client.post(API + operation, json=data))

    def create(self, title):
        return self.owner_post("group", action="create_group", title=title,
                               members=[self.engineering, self.marketing], teams=[])["group_id"]

    def owner_page(self):
        return self.ok(self.client.get(API + f"conversation&member=group:{self.room}"))

    def grant(self, revision=1, room=None, email=EMAIL, name=NAME):
        return dict(action="add", group_id=room or self.room, revision=revision, email=email, name=name)

    def add(self, *args, **kwargs):
        data = self.grant(*args, **kwargs)
        reply = self.ok(self.client.post(GRANTS, json=data))
        self.assertRegex(reply["id"], r"^human-[0-9a-f]{32}$")
        self.assertEqual(reply, dict(id=reply["id"], group_id=data["group_id"], revision=data["revision"]+1))
        return reply["id"]

    def remove(self, actor, revision=2, room=None):
        data = dict(action="remove", group_id=room or self.room, revision=revision, id=actor)
        return self.ok(self.client.post(GRANTS, json=data))

    def sign_in(self, name="sam", expected=200):
        client = self.open()
        nonce = self.ok(client.post(API + "nonce", json={}))["nonce"]
        reply = client.post(API + "login", json={"credential": name + "/" + nonce})
        self.assertEqual(reply.status_code, expected, reply.text)
        self.assertNotIn(EMAIL, reply.text)
        if expected == 200:
            self.assertEqual(reply.json()["role"], "participant")
            self.assertIn(cloud.SESSION, client.cookies)
        else:
            self.assertNotIn(cloud.SESSION, client.cookies)
        return client

    def post(self, **updates):
        return dict(dict(group_id=self.room, revision=2, request_id="sam-first", body="A useful reference."), **updates)

    def test_only_the_fresh_owner_can_grant_and_revoke_verified_access(self):
        data = self.grant()
        anonymous = self.open()
        self.assertEqual(anonymous.post(GRANTS, json=data).status_code, 401)
        self.sign_in(expected=403)
        for fields in (dict(email="OWNER@example.org"), dict(name="Coordinator Lead"), dict(role="owner")):
            self.assertEqual(self.client.post(GRANTS, json={**data, **fields}).status_code, 400)
        with patch.object(self.service.identity, "_clock", return_value=self.owner["fresh_until"]):
            self.assertEqual(self.client.post(GRANTS, json=data).status_code, 428)
        self.sign_in(expected=403)
        actor = self.add(email=EMAIL.upper())
        self.assertEqual(self.client.post(GRANTS, json=data).status_code, 409)
        self.sign_in("sam+other", expected=403)
        client = self.sign_in()
        remove = dict(action="remove", group_id=self.room, revision=2, id=actor)
        with patch.object(self.service.identity, "_clock", return_value=self.owner["fresh_until"]):
            self.assertEqual(self.client.post(GRANTS, json=remove).status_code, 428)
        self.assertEqual(self.ok(client.get(API + "channel-list"))["id"], actor)
        self.assertEqual(client.post(GRANTS, json=remove).status_code, 403)
        self.remove(actor)
        self.assertEqual(client.get(API + "channel-list").status_code, 401)

    def test_participant_session_only_has_channels_even_after_cold_start(self):
        actor = self.add()
        guest = self.sign_in()
        for client in (guest, self.cold(guest)):
            session = self.ok(client.get(API + "session"))
            self.assertEqual(session["role"], "participant")
            self.assertEqual(session["email"], actor)
            self.assertTrue(session["channels"] and session["realtime"])
            self.assertFalse(set(session) & {"community", "engineering_enabled", "direct_model", "voice", "briefing"})
            for op in ("snapshot", "settings", "briefing", "inbox", "cleanup", "community", "resources",
                       "peers", "worklog", "thread_files&member=coordinator", "member-inspection&member=engineering",
                       "conversation&member=dm:coordinator", f"conversation&member=group:{self.room}",
                       "messages&member=coordinator"):
                with self.subTest(op=op):
                    self.assertEqual(client.get(API + op).status_code, 403)
            for op in ("message", "group", "group-message", "voice", "seen", "contribute"):
                with self.subTest(op=op):
                    self.assertEqual(client.post(API + op, json={}).status_code, 403)
            for op in ("control", "assignment"):
                # Retired centrally hosted routes do not exist for any role.
                self.assertEqual(client.post(API + op, json={}).status_code, 404)
            self.assertEqual(client.get(API + "channel-read&member=dm:coordinator").status_code, 400)
            self.assertEqual(client.post(POST, json=self.post(actor="owner")).status_code, 400)
            self.assertEqual(client.post(POST, json=self.post(), headers={"Origin":"https://other.example.org"}).status_code, 403)

    def test_session_expiry_after_http_auth_fences_list_and_post_transaction(self):
        from types import SimpleNamespace
        from studio import cloud_people,org_people_chat,org_people_view
        self.add()
        guest=self.sign_in()
        route=cloud_people.route
        clock=SimpleNamespace(now=0)
        cell=SimpleNamespace(time=lambda:clock.now)
        # The actual HTTP authentication and signed membership lookup have
        # succeeded before the workspace transaction obtains its writer.
        def delayed(service,user,op,data,member,**kwargs):
            clock.now=user.expires_at
            with patch.object(cloud_people,"time",cell):
                return route(service,user,op,data,member,**kwargs)
        payload=self.post(body="Uncommitted expired post.")
        with patch.object(cloud_people,"route",side_effect=delayed):
            self.assertEqual(guest.get(API+"channel-list").status_code,403)
            self.assertEqual(guest.post(POST,json=payload).status_code,403)
        self.assertFalse(any(row["body"]==payload["body"] for row in self.owner_page()["items"]))

        # Expiry during projection cannot return a list, and expiry in an
        # open writer rolls back the post rather than losing its receipt.
        view,post=org_people_view.overview,org_people_chat.post
        def crossing(service,user,op,data,member,**kwargs):
            clock.now=user.expires_at-1
            def cross(fn):
                def call(*a,**kw):
                    result=fn(*a,**kw)
                    clock.now=user.expires_at
                    return result
                return call
            with patch.object(cloud_people,"time",cell), \
                    patch.object(org_people_view,"overview",side_effect=cross(view)), \
                    patch.object(org_people_chat,"post",side_effect=cross(post)):
                return route(service,user,op,data,member,**kwargs)
        with patch.object(cloud_people,"route",side_effect=crossing):
            self.assertEqual(guest.get(API+"channel-list").status_code,403)
            self.assertEqual(guest.post(POST,json=payload).status_code,403)
        self.assertFalse(any(row["body"]==payload["body"] for row in self.owner_page()["items"]))
        # The operation was never committed; a genuinely current request can
        # use the same idempotency ID and the normal exact receipt.
        first=self.ok(guest.post(POST,json=payload))
        self.assertEqual(self.ok(guest.post(POST,json=payload)),first)
        self.assertEqual(sum(row["body"]==payload["body"] for row in self.owner_page()["items"]),1)

    def test_post_cannot_commit_after_last_ordinary_session_read(self):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from psycopg.pq import TransactionStatus
        from studio.agent_store import digest

        actor=self.add()
        guest=self.sign_in()
        other=self.sign_in()
        token=guest.cookies[cloud.SESSION]
        other_token=other.cookies[cloud.SESSION]
        self.assertNotEqual(token,other_token)
        payload=self.post(body="Independent pending participant message.")
        path=self.service.swarm.db_path
        original=org_store.database
        def state(db):
            entries=tuple(map(tuple,db.execute("""SELECT id,member_id,body FROM org_events
                WHERE member_id=%s AND body=%s ORDER BY id""",(actor,payload["body"]))))
            logs=tuple(map(tuple,db.execute("""SELECT event_id,thread FROM org_chat_log
                WHERE event_id IN (SELECT id FROM org_events WHERE member_id=%s AND body=%s)
                ORDER BY event_id""",(actor,payload["body"]))))
            receipts=tuple(map(tuple,db.execute("""SELECT actor,request,checksum,event FROM org_people_posts
                WHERE actor=%s AND request=%s""",(actor,payload["request_id"]))))
            return entries,logs,receipts
        def saved():
            with original(path) as db:
                return state(db)
        prior=path.revision()
        before=saved()
        self.assertEqual(before,((),(),()))
        observed=[]
        @contextmanager
        def revoke_after_last_read(location,write=False,**kwargs):
            with original(location,write=write,**kwargs) as db:
                yield db
                if write and location is path:
                    staged=state(db)
                    entry,=staged[0]
                    self.assertEqual(entry[1:],(actor,payload["body"]))
                    self.assertEqual(staged[1],((entry[0],f"group:{self.room}"),))
                    self.assertEqual(staged[2],((actor,payload["request_id"],digest(payload),entry[0]),))
                    self.assertIs(db._pg,self.pool.local.connection)
                    self.assertEqual(db._pg.info.transaction_status,TransactionStatus.INTRANS)
                    observed.append(staged)
                    with ThreadPoolExecutor(1) as worker:
                        worker.submit(self.service.identity.logout,token).result(timeout=5)
                    self.assertIsNone(self.service.identity.validate(token))

        with patch.object(org_store,"database",side_effect=revoke_after_last_read):
            reply=guest.post(POST,json=payload)
        self.assertEqual(len(observed),1)
        self.assertIsNone(self.service.identity.validate(token))
        self.assertIsNotNone(self.service.identity.validate(other_token))
        if reply.status_code==200:
            self.assertEqual(saved(),observed[0])
            self.assertGreater(path.revision(),prior)
            self.fail("Participant post committed after its exact ordinary session was revoked.")
        self.assertEqual(reply.status_code,403,reply.text)
        self.assertEqual(saved(),before)
        self.assertEqual(path.revision(),prior)
        self.assertEqual(guest.post(POST,json=payload).status_code,401)
        first=self.ok(other.post(POST,json=payload))
        self.assertEqual(self.ok(other.post(POST,json=payload)),first)
        entries,logs,receipts=saved()
        self.assertEqual(entries,((first["event_id"],actor,payload["body"]),))
        self.assertEqual(logs,((first["event_id"],f"group:{self.room}"),))
        self.assertEqual(receipts,((actor,payload["request_id"],digest(payload),first["event_id"]),))

    def _interactive_response_logout(self, who, *, direct=False, response_first=False):
        from concurrent.futures import ThreadPoolExecutor
        from psycopg.pq import TransactionStatus
        from studio.agent_store import digest
        from contextlib import nullcontext
        import time

        author=self.fixture.agents['coordinator']
        peer=self.fixture.agents['engineering']
        room=author.chat.create('Response commit boundary',operation='response-room')['group_id']
        member=peer.status()['member']
        contact=next(c for c in author.chat.contacts()['items'] if c['id']==member)
        invitation=author.chat.invite(author.chat.get(room),contact,operation='response-invite')['invitation']
        invite=next(i for i in peer.chat.invitations()['items'] if i['id']==invitation)
        peer.chat.accept(invite,operation='response-accept')
        if who=="owner":
            human="owner"
            guest,other=self.client,self.open()
            self.login("owner",other)
        else:
            human=self.add(revision=author.chat.get(room)['revision'],room=room,
                           email=who+'@example.org',name='Sam Miller' if who=='sam' else 'Reader Person')
        if who=='reader':
            guest,other=self.open(),self.open()
            self.login(who,guest);self.login(who,other)
        elif who!="owner":
            guest,other=self.sign_in(who),self.sign_in(who)
        token,other_token=guest.cookies[cloud.SESSION],other.cookies[cloud.SESSION]
        self.assertNotEqual(token,other_token)
        attachment=dict(title='Release checklist',text='Pick the next item.',data={'status':'ready'},
            receiver=author.status()['member'],expires=int(time.time())+3600,
            actions=[dict(id='choose',label='Choose next',inputSchema=dict(type='object',
                properties={'note':dict(type='string',title='Note',maxLength=100),
                            'count':dict(type='integer',enum=[0,1],title='Count')},
                required=['note','count'],additionalProperties=False))])
        if direct:
            member=author.status()["member"]
            question=self.owner_post("message",member_id=member,body="Choose useful options.")["event_id"]
            msg=next(m for m in author.inbox()["result"]["messages"] if m["id"]==question)
            card_body={k:v for k,v in attachment.items() if k in ("title","text","data","actions")}
            event=author.reply(question,source=msg["source"],attachment=card_body,reply_card=msg["reply_card"])["result"]["event"]
            thread="owner:"+member
        else:
            event=author.chat.interactive(author.chat.get(room),attachment,operation='response-card')['event_id']
            thread="group:"+str(room)
        lookup=dict(action='shared',destination={'thread':thread,'root':0},events=[event])
        card,=self.ok(guest.post(API+'apps',json=lookup))['items']
        self.assertTrue(card['can_respond'])
        self.assertFalse(card['sent'])
        payload=dict(action='respond',event=event,stamp=card['stamp'],button='choose',
                     values=dict(note='Private response after logout.',count=1),request_id='response_commit_1')
        path=self.service.swarm.db_path
        def state(db):
            callbacks=tuple(map(tuple,db.execute('''SELECT c.event,e.member_id,c.payload
                FROM org_coord_events c JOIN org_events e ON e.id=c.event
                WHERE c.payload::jsonb->>'type'='card.response'
                  AND c.payload::jsonb->>'object'=%s ORDER BY c.event''',('card:'+str(event),))))
            audience=tuple(map(tuple,db.execute('''SELECT a.event,a.applicant,a.pin
                FROM org_coord_audience a JOIN org_coord_events c ON c.event=a.event
                WHERE c.payload::jsonb->>'type'='card.response'
                  AND c.payload::jsonb->>'object'=%s ORDER BY a.event,a.applicant''',('card:'+str(event),))))
            receipts=tuple(map(tuple,db.execute('''SELECT actor,request,checksum,event FROM org_app_posts
                WHERE actor=%s AND request=%s''',(human,payload['request_id']))))
            return callbacks,audience,receipts
        def saved():
            with org_store.database(path) as db:
                return state(db)
        cold=self.fixture.cold(self.config)
        prior=path.revision()
        before=saved()
        self.assertEqual(before,((),(),()))
        observed=[]
        validate=self.service.identity.validate
        def observe_staged(pg):
            self.assertEqual(len(observed),0)
            staged=state(pg)
            callback,=staged[0]
            self.assertEqual(callback[1],human)
            recipient,=staged[1]
            self.assertEqual(recipient[0],callback[0])
            self.assertEqual(staged[2],((human,payload['request_id'],digest(payload),event),))
            observed.append(staged)
        def revoke_after_last_read(session,**kwargs):
            result=validate(session,**kwargs)
            pg=getattr(self.pool.local,'connection',None)
            if (session==token and result and pg is not None
                    and pg.info.transaction_status==TransactionStatus.INTRANS
                    and pg.execute('SELECT 1 FROM org_app_posts WHERE actor=%s AND request=%s',
                                   (human,payload['request_id'])).fetchone()):
                observe_staged(pg)
                with ThreadPoolExecutor(1) as worker:
                    worker.submit(cold.identity.logout,token).result(timeout=5)
                self.assertIsNone(validate(token))
            return result
        def respond_then_logout():
            # A separate HTTP client signs out this same cookie. Keep the
            # original client intact to check that it no longer works.
            logout=self.open(cold,cookies=guest.cookies)
            confirm=identity.confirm_owner_commit
            pending=None
            def hold(session,expected,pg,*,fresh=True):
                nonlocal pending
                self.assertEqual(session,token)
                self.assertEqual(expected,principal)
                self.assertIs(fresh,False)
                confirmed=confirm(session,expected,pg,fresh=fresh)
                self.assertTrue(confirmed)
                observe_staged(pg)
                pending=worker.submit(logout.post,API+'logout',json={})
                # Require a real wait behind this transaction. Merely starting
                # the request does not establish which operation won.
                deadline=time.monotonic()+5
                while not pg.execute("""SELECT 1 FROM pg_locks
                    WHERE locktype='advisory' AND NOT granted
                      AND pg_backend_pid()=ANY(pg_blocking_pids(pid))""").fetchone():
                    self.assertFalse(pending.done(),"Logout completed before the response committed.")
                    self.assertLess(time.monotonic(),deadline,"Logout did not wait for the response.")
                    time.sleep(.01)
                return confirmed
            with ThreadPoolExecutor(1) as worker, patch.object(identity,"confirm_owner_commit",side_effect=hold):
                reply=guest.post(API+'apps',json=payload)
                self.assertIsNotNone(pending,(reply.status_code,reply.text))
                self.assertEqual(self.ok(pending.result(timeout=5)),{"ok":True})
            return reply

        identity=self.service.identity
        principal,alternative=validate(token),validate(other_token)
        clock=max(principal.fresh_until,alternative.fresh_until)+1
        ordinary=patch.object(identity,"_clock",return_value=clock) if who=="owner" else nullcontext()
        with ordinary:
            if who=="owner":
                self.assertIsNone(validate(token,fresh=True))
                self.assertIsNone(validate(other_token,fresh=True))
                self.assertEqual(validate(token),principal)
            if response_first:
                reply=respond_then_logout()
            else:
                with patch.object(identity,'validate',side_effect=revoke_after_last_read):
                    reply=guest.post(API+'apps',json=payload)
            self.assertEqual(len(observed),1,(reply.status_code,reply.text))
            self.assertIsNone(validate(token))
            self.assertIsNotNone(validate(other_token))
            expected=dict(event=event,submitted=True)
            if response_first:
                self.assertEqual(self.ok(reply),expected)
                self.assertEqual(saved(),observed[0])
                response_revision=path.revision()
                self.assertGreater(response_revision,prior)
                self.assertTrue(self.ok(other.post(API+'apps',json=lookup))['items'][0]['sent'])
            else:
                if reply.status_code==200:
                    self.assertEqual(saved(),observed[0])
                    self.assertGreater(path.revision(),prior)
                    self.fail('Interactive response committed after its exact ordinary session was revoked.')
                self.assertEqual(reply.status_code,403,reply.text)
                self.assertEqual(saved(),before)
                self.assertEqual(path.revision(),prior)
            self.assertEqual(guest.post(API+'apps',json=payload).status_code,401)
            self.assertEqual(self.ok(other.post(API+'apps',json=payload)),expected)
            committed=saved()
            if response_first:
                self.assertEqual(committed,observed[0])
            self.assertEqual(tuple(map(len,committed)),(1,1,1))
            self.assertTrue(self.ok(other.post(API+'apps',json=lookup))['items'][0]['sent'])
            self.assertEqual(self.ok(other.post(API+'apps',json=payload)),expected)
            self.assertEqual(saved(),committed)
            self.assertEqual(other.post(API+'apps',json=dict(payload,values=dict(note='Changed',count=1))).status_code,409)
            self.assertEqual(saved(),committed)
            if response_first:
                self.assertEqual(path.revision(),response_revision)
            callbacks=[e for e in author.events(after=event)['events'] if e.get('coordination',{}).get('type')=='card.response']
            self.assertEqual(len(callbacks),1)
            self.assertEqual(callbacks[0]['coordination']['facts'],dict(button='choose',values=payload['values']))
            self.assertFalse(any(e.get('coordination',{}).get('type')=='card.response' for e in peer.events(after=event)['events']))

    def test_viewer_interactive_response_cannot_commit_after_last_session_read(self):
        self._interactive_response_logout('reader')

    def test_participant_interactive_response_cannot_commit_after_last_session_read(self):
        self._interactive_response_logout('sam')

    def test_owner_group_interactive_response_cannot_commit_after_last_session_read(self):
        self._interactive_response_logout("owner")

    def test_owner_dm_interactive_response_cannot_commit_after_last_session_read(self):
        self._interactive_response_logout("owner",direct=True)

    def test_owner_group_interactive_response_commits_before_logout(self):
        self._interactive_response_logout("owner",response_first=True)

    def test_owner_dm_interactive_response_commits_before_logout(self):
        self._interactive_response_logout("owner",direct=True,response_first=True)

    def _external_app_reservation_cannot_commit_after_logout(self, who):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import nullcontext
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from psycopg.pq import TransactionStatus
        from studio import app_mcp, org_apps
        from studio.agent_store import digest
        from studio.pg_org import Database
        import json

        if who == "owner":
            actor, guest, other = "owner", self.client, self.open()
            self.login("owner", other)
        else:
            actor = self.add(email=who+"@example.org", name="App reader")
            if who == "reader":
                guest, other = self.open(), self.open()
                self.login(who, guest)
                self.login(who, other)
            else:
                guest, other = self.sign_in(who), self.sign_in(who)
        token, other_token = guest.cookies[cloud.SESSION], other.cookies[cloud.SESSION]
        self.assertNotEqual(token, other_token)
        identity = self.service.identity
        validate = identity.validate
        principal, alternative = validate(token), validate(other_token)
        self.assertIsNotNone(principal)
        self.assertIsNotNone(alternative)
        self.assertEqual(principal.role, alternative.role)
        self.assertEqual(principal.email, alternative.email)
        config = Path(self.enterContext(TemporaryDirectory())) / "apps.json"
        tool = dict(name="availability", title="Availability", version="a"*64,
                    description="Check the synthetic room.", inputSchema=dict(type="object",
                    properties=dict(floor=dict(type="integer")), required=["floor"]))
        grant = dict(invoke=[tool["name"]], present=[tool["name"]], subscribe=False)
        entry = dict(id="resources", name="Room finder", description="Synthetic reference",
                     provider="Synthetic", revision="1",
                     server=dict(command=["/never/run-room-service"]), access={actor:grant})
        config.write_text(json.dumps(dict(installations=[entry])))
        self.service.apps = self.service.swarm.org_apps = org_apps.Hub(config, owner=self.config.owner)
        app, = self.ok(guest.post(API+"apps", json=dict(action="catalog")))["items"]
        target = dict(app=app["id"], revision=app["revision"])
        enabled = self.ok(guest.post(API+"apps", json=dict(action="preferences", **target,
                   preference_stamp=app["preference_stamp"], enabled=True)))["item"]
        self.assertTrue(enabled["enabled"])
        payload = dict(action="call", **target, request_id="request_external_fence_1",
                       tool=tool["name"], version=tool["version"], arguments=dict(floor=2))
        path = self.service.swarm.db_path
        cold = self.fixture.cold(self.config)
        def state(db):
            row = db.execute("""SELECT actor,request,checksum,app,revision,binding,tool,version,state,summary,data
                FROM org_app_results WHERE actor=%s AND request=%s""",
                (actor,payload["request_id"])).fetchone()
            return tuple(row) if row else None
        def saved():
            with org_store.database(path) as db:
                return state(db)
        prior = path.revision()
        self.assertIsNone(saved())
        staged, dispatched = [], []
        execute = Database.execute
        def after_insert(db, query, params=None):
            result = execute(db, query, params)
            if (isinstance(query, str) and "INSERT INTO org_app_results" in query
                    and "'unconfirmed'" in query and tuple((params or ())[:2])==(actor,payload["request_id"])):
                pg = db._pg
                self.assertIs(pg, self.pool.local.connection)
                self.assertEqual(pg.info.transaction_status, TransactionStatus.INTRANS)
                self.assertEqual(staged, [])
                row = state(pg)
                self.assertEqual(row[:5], (actor,payload["request_id"],digest(payload),
                                           payload["app"],payload["revision"]))
                self.assertTrue(row[5])
                self.assertEqual(row[6:], (tool["name"],tool["version"],"unconfirmed","","null"))
                staged.append(row)
                self.assertIsNotNone(validate(token))
                with ThreadPoolExecutor(1) as worker:
                    worker.submit(cold.identity.logout, token).result(timeout=5)
                self.assertIsNone(validate(token))
                self.assertIsNotNone(validate(other_token))
            return result
        answer = dict(summary="Synthetic room available", data=dict(seats=3))
        def invoke(server, name, version, args, *, before_call, **options):
            self.assertEqual((name,version,args), (tool["name"],tool["version"],payload["arguments"]))
            if before_call() is False:
                raise app_mcp.Rejected()
            row = saved()
            self.assertIsNotNone(row)
            self.assertEqual(row[2], digest(payload))
            self.assertEqual(row[8], "unconfirmed")
            dispatched.append(row)
            return answer

        # Owner invocation is an ordinary session action. Both cookies are
        # deliberately past recent confirmation, but not absolute expiry.
        clock = max(principal.fresh_until, alternative.fresh_until)+1
        ordinary = patch.object(identity, "_clock", return_value=clock) if who=="owner" else nullcontext()
        with ordinary, patch.object(app_mcp,"invoke",side_effect=invoke):
            if who=="owner":
                self.assertEqual(validate(token), principal)
                self.assertEqual(validate(other_token), alternative)
                self.assertIsNone(validate(token,fresh=True))
                self.assertIsNone(validate(other_token,fresh=True))
            with patch.object(Database, "execute", after_insert):
                first = guest.post(API+"apps", json=payload)
            self.assertEqual(len(staged),1,(first.status_code,first.text))
            self.assertIsNone(validate(token))
            self.assertIsNotNone(validate(other_token))
            if dispatched:
                self.assertEqual(dispatched, staged)
                self.assertEqual(first.status_code,409,first.text)
                self.assertEqual(saved()[:8],staged[0][:8])
                self.assertEqual(saved()[8:],("withheld","","null"))
                self.assertGreater(path.revision(),prior)
                self.assertEqual(guest.post(API+"apps",json=payload).status_code,401)
                self.fail("External dispatch occurred after logout before reservation commit.")
            self.assertEqual(first.status_code,403,first.text)
            self.assertIsNone(saved())
            self.assertEqual(path.revision(),prior)
            self.assertEqual(guest.post(API+"apps",json=payload).status_code,401)
            settled = self.ok(other.post(API+"apps",json=payload))["item"]
            self.assertEqual(settled["state"],"succeeded")
            self.assertEqual(settled["data"],answer["data"])
            self.assertEqual(len(dispatched),1)
            self.assertEqual(saved()[8],"succeeded")
            self.assertEqual(self.ok(other.post(API+"apps",json=payload))["item"],settled)
            self.assertEqual(other.post(API+"apps",json=dict(payload,arguments=dict(floor=9))).status_code,409)
            self.assertEqual(len(dispatched),1)

    def test_owner_external_app_reservation_cannot_commit_after_logout(self):
        self._external_app_reservation_cannot_commit_after_logout("owner")

    def test_participant_external_app_reservation_cannot_commit_after_logout(self):
        self._external_app_reservation_cannot_commit_after_logout("sam")

    def test_viewer_external_app_reservation_cannot_commit_after_logout(self):
        self._external_app_reservation_cannot_commit_after_logout("reader")

    def _app_publication_cannot_commit_after_last_session_read(self, who, action):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import nullcontext
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from psycopg.pq import TransactionStatus
        from studio import app_mcp, org_app_chat, org_apps
        from studio.agent_store import digest, encode
        import json
        import time

        if who == "owner":
            actor, guest, other = "owner", self.client, self.open()
            self.login("owner", other)
        else:
            actor = self.add(email=who+"@example.org", name="App reader")
            if who == "reader":
                guest, other = self.open(), self.open()
                self.login(who, guest);self.login(who, other)
            else:
                guest, other = self.sign_in(who), self.sign_in(who)
        token, other_token = guest.cookies[cloud.SESSION], other.cookies[cloud.SESSION]
        self.assertNotEqual(token, other_token)
        identity = self.service.identity
        validate = identity.validate
        principal, alternative = validate(token), validate(other_token)
        self.assertIsNotNone(principal)
        self.assertIsNotNone(alternative)
        self.assertEqual((principal.role, principal.email), (alternative.role, alternative.email))
        config = Path(self.enterContext(TemporaryDirectory())) / "apps.json"
        tool = dict(name="review", title="Review", version="a"*64,
                    description="Choose a synthetic review sample.", inputSchema=dict(type="object", properties={}))
        grant = dict(invoke=[tool["name"]], present=[tool["name"]], subscribe=False)
        entry = dict(id="resources", name="Review samples", description="Synthetic reference",
                     provider="Synthetic", revision="1", server=dict(command=["/never/run-review"]),
                     access={who:grant for who in ("owner",actor)})
        config.write_text(json.dumps(dict(installations=[entry])))
        self.service.apps = self.service.swarm.org_apps = org_apps.Hub(config, owner=self.config.owner)

        def enable(client):
            app, = self.ok(client.post(API+"apps",json=dict(action="catalog")))["items"]
            ref = dict(app=app["id"],revision=app["revision"])
            result=self.ok(client.post(API+"apps",json=dict(action="preferences",**ref,
                preference_stamp=app["preference_stamp"],enabled=True)))["item"]
            self.assertTrue(result["enabled"])
            return ref

        with patch.object(app_mcp,"invoke",side_effect=AssertionError("No provider invocation")) as invoke, \
             patch.object(app_mcp,"discovery",side_effect=AssertionError("No provider discovery")) as discover:
            target=enable(guest)
            if actor!="owner":
                self.assertEqual(enable(self.client),target)
            author="owner" if action=="vote" else actor
            source="publication_commit_source_001"
            now=int(time.time())
            path=self.service.swarm.db_path
            with org_store.database(path,write=True) as db:
                hub=self.service.apps.read()
                access=hub.access(db,now,author,target["app"])
                self.assertTrue(access.enabled)
                self.assertTrue(access.permits("present",tool["name"]))
                db.execute("""INSERT INTO org_app_results(actor,request,checksum,app,revision,binding,tool,version,state,
                    summary,data,updated,summary_key,tool_key) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (author,source,digest(["synthetic completed review"]),target["app"],target["revision"],access.binding,
                     tool["name"],tool["version"],"succeeded","Choose a local review sample.",
                     encode({"options":["First sample","Second sample"]}),now,"choose a local review sample.",tool["name"]))
            destination=dict(thread="group:"+str(self.room),root=0)
            fields=dict(**target,source=source,destination=destination)
            publisher=self.client if action=="vote" else guest
            preview=self.ok(publisher.post(API+"apps",json=dict(action="preview",**fields)))
            publication=dict(action="share",**fields,mode="live",stamp=preview["stamp"],
                             request_id="publication_commit_share_001")
            lookup=dict(action="shared",destination=destination)
            prior_card=None
            if action=="vote":
                created=self.ok(self.client.post(API+"apps",json=publication))["item"]
                prior_card,=self.ok(guest.post(API+"apps",json=lookup))["items"]
                self.assertEqual(prior_card["event"],created["event"])
                self.assertEqual(prior_card["choices"],["First sample","Second sample"])
                self.assertIsNone(prior_card["choice"])
                self.assertEqual(prior_card["counts"],[0,0])
                payload=dict(action="vote",event=prior_card["event"],stamp=prior_card["stamp"],
                             choice=1,request_id="publication_commit_vote_001")
            else:
                payload=publication

            def state(db):
                thread=destination["thread"]
                events=tuple(map(tuple,db.execute("""SELECT e.* FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
                    WHERE l.thread=%s ORDER BY e.id""",(thread,))))
                cards=tuple(map(tuple,db.execute("SELECT * FROM org_app_cards WHERE thread=%s ORDER BY event",(thread,))))
                votes=tuple(map(tuple,db.execute("""SELECT v.* FROM org_app_votes v JOIN org_app_cards c ON c.event=v.event
                    WHERE c.thread=%s ORDER BY v.event,v.actor""",(thread,))))
                receipts=tuple(map(tuple,db.execute("""SELECT actor,request,checksum,event,id FROM org_app_posts
                    WHERE actor=%s AND request=%s""",(actor,payload["request_id"]))))
                posts=tuple(map(tuple,db.execute("""SELECT * FROM org_people_posts WHERE actor=%s
                    AND request=%s""",(actor,"app:"+digest([actor,payload["request_id"]])))))
                return events,cards,votes,receipts,posts

            def saved():
                with org_store.database(path) as db:
                    return state(db)

            cold=self.fixture.cold(self.config)
            before=saved()
            self.assertFalse(before[3])
            self.assertFalse(before[4])
            revision=path.revision()
            observed=[]

            def assert_exact_effect(db, staged):
                receipt,=staged[3]
                self.assertEqual(receipt[:3],(actor,payload["request_id"],digest(payload)))
                event,seq=receipt[3:]
                if action=="share":
                    self.assertEqual(tuple(map(len,staged[:3])),
                                     (len(before[0])+1,len(before[1])+1,len(before[2])))
                    self.assertEqual(tuple(db.execute("""SELECT e.member_id,e.body,l.thread
                        FROM org_events e JOIN org_chat_log l ON l.event_id=e.id WHERE e.id=%s""",(event,)).fetchone()),
                        (actor,org_app_chat._BODY,destination["thread"]))
                    self.assertEqual(tuple(db.execute("""SELECT actor,thread,root,parent,app,revision,source,mode,seq
                        FROM org_app_cards WHERE event=%s""",(event,)).fetchone()),
                        (actor,destination["thread"],0,None,target["app"],target["revision"],source,"live",seq))
                    if actor=="owner":
                        self.assertFalse(staged[4])
                    else:
                        post,=staged[4]
                        self.assertEqual(post[0],actor)
                        self.assertEqual(post[1],"app:"+digest([actor,payload["request_id"]]))
                        self.assertEqual(post[3],event)
                else:
                    self.assertEqual(event,prior_card["event"])
                    self.assertEqual(staged[0],before[0])
                    self.assertEqual(len(staged[1]),len(before[1]))
                    self.assertEqual(len(staged[2]),len(before[2])+1)
                    self.assertFalse(staged[4])
                    self.assertEqual(tuple(db.execute("SELECT choice,seq FROM org_app_votes WHERE event=%s AND actor=%s",
                        (event,actor)).fetchone()),(1,seq))
                    self.assertEqual(db.execute("SELECT seq FROM org_app_cards WHERE event=%s",(event,)).fetchone()[0],seq)
                return event

            def revoke_after_last_read(session,**kwargs):
                result=validate(session,**kwargs)
                pg=getattr(self.pool.local,"connection",None)
                if (session==token and result and pg is not None
                        and pg.info.transaction_status==TransactionStatus.INTRANS
                        and pg.execute("SELECT 1 FROM org_app_posts WHERE actor=%s AND request=%s",
                                       (actor,payload["request_id"])).fetchone()):
                    self.assertEqual(observed,[])
                    staged=state(pg)
                    assert_exact_effect(pg,staged)
                    observed.append(staged)
                    with ThreadPoolExecutor(1) as worker:
                        worker.submit(cold.identity.logout,token).result(timeout=5)
                    self.assertIsNone(validate(token))
                    self.assertIsNotNone(validate(other_token))
                return result

            clock=max(principal.fresh_until,alternative.fresh_until)+1
            ordinary=patch.object(identity,"_clock",return_value=clock) if who=="owner" else nullcontext()
            with ordinary:
                if who=="owner":
                    self.assertEqual(validate(token),principal)
                    self.assertEqual(validate(other_token),alternative)
                    self.assertIsNone(validate(token,fresh=True))
                    self.assertIsNone(validate(other_token,fresh=True))
                with patch.object(identity,"validate",side_effect=revoke_after_last_read):
                    reply=guest.post(API+"apps",json=payload)
                self.assertEqual(len(observed),1,(reply.status_code,reply.text))
                self.assertIsNone(validate(token))
                self.assertIsNotNone(validate(other_token))
                if reply.status_code==200:
                    self.assertEqual(saved(),observed[0])
                    self.assertGreater(path.revision(),revision)
                    self.assertEqual(guest.post(API+"apps",json=payload).status_code,401)
                    self.fail("Shared app publication committed after its exact ordinary session was revoked.")
                self.assertEqual(reply.status_code,403,reply.text)
                self.assertEqual(saved(),before)
                self.assertEqual(path.revision(),revision)
                self.assertEqual(guest.post(API+"apps",json=payload).status_code,401)
                result=self.ok(other.post(API+"apps",json=payload))["item"]
                committed=saved()
                with org_store.database(path) as db:
                    self.assertEqual(assert_exact_effect(db,committed),result["event"])
                card,=self.ok(other.post(API+"apps",json=lookup))["items"]
                self.assertEqual(card,result)
                self.assertEqual(card["counts"],[0,1] if action=="vote" else [0,0])
                self.assertEqual(card["choice"],1 if action=="vote" else None)
                settled_revision=path.revision()
                self.assertEqual(self.ok(other.post(API+"apps",json=payload))["item"],result)
                self.assertEqual(saved(),committed)
                self.assertEqual(path.revision(),settled_revision)
                if action=="share":
                    check=dict(payload,check_only=True)
                    self.assertEqual(self.ok(other.post(API+"apps",json=check))["item"],result)
                    self.assertEqual(other.post(API+"apps",json=dict(payload,mode="snapshot")).status_code,409)
                else:
                    self.assertEqual(other.post(API+"apps",json=dict(payload,choice=0)).status_code,409)
                    # A same-choice new request still creates a receipt, but
                    # does not change the previous vote or card sequence.
                    noop=dict(action="vote",event=card["event"],stamp=card["stamp"],choice=1,
                              request_id="publication_commit_noop_001")
                    self.assertEqual(self.ok(other.post(API+"apps",json=noop))["item"],card)
                    with org_store.database(path) as db:
                        row=db.execute("SELECT actor,request,checksum,event FROM org_app_posts WHERE actor=%s AND request=%s",
                                       (actor,noop["request_id"])).fetchone()
                        self.assertEqual(tuple(row),(actor,noop["request_id"],digest(noop),card["event"]))
                    self.assertEqual(saved(),committed)
                    noop_revision=path.revision()
                    self.assertGreater(noop_revision,settled_revision)
                    self.assertEqual(self.ok(other.post(API+"apps",json=noop))["item"],card)
                    self.assertEqual(path.revision(),noop_revision)
                self.assertEqual(saved(),committed)
                if action=="share":
                    self.assertEqual(path.revision(),settled_revision)
            invoke.assert_not_called()
            discover.assert_not_called()

    def test_owner_app_share_cannot_commit_after_last_session_read(self):
        self._app_publication_cannot_commit_after_last_session_read("owner","share")

    def test_participant_app_share_cannot_commit_after_last_session_read(self):
        self._app_publication_cannot_commit_after_last_session_read("sam","share")

    def test_viewer_app_share_cannot_commit_after_last_session_read(self):
        self._app_publication_cannot_commit_after_last_session_read("reader","share")

    def test_owner_app_vote_cannot_commit_after_last_session_read(self):
        self._app_publication_cannot_commit_after_last_session_read("owner","vote")

    def test_participant_app_vote_cannot_commit_after_last_session_read(self):
        self._app_publication_cannot_commit_after_last_session_read("sam","vote")

    def test_viewer_app_vote_cannot_commit_after_last_session_read(self):
        self._app_publication_cannot_commit_after_last_session_read("reader","vote")

    def test_exact_logged_out_or_rotated_session_cannot_commit_channel_post(self):
        from concurrent.futures import ThreadPoolExecutor
        from studio import cloud_people,org_people_chat,org_people_view
        self.add()
        route=cloud_people.route
        guest=self.sign_in()
        token=guest.cookies[cloud.SESSION]
        payload=self.post(body="Uncommitted revoked post.")
        def delayed(service,user,op,data,member,**kwargs):
            service.identity.logout(token)
            self.assertIsNone(service.identity.validate(token))
            return route(service,user,op,data,member,**kwargs)
        with patch.object(cloud_people,"route",side_effect=delayed):
            self.assertEqual(guest.post(POST,json=payload).status_code,403)
        self.assertFalse(any(row["body"]==payload["body"] for row in self.owner_page()["items"]))

        # A different browser session for the same person is not the
        # credential that authorized this particular request.
        guest=self.sign_in()
        token=guest.cookies[cloud.SESSION]
        other=self.sign_in()
        other_token=other.cookies[cloud.SESSION]
        post=org_people_chat.post
        def revoke_after_write(*args,**kwargs):
            result=post(*args,**kwargs)
            # A separate transaction can revoke the exact cookie while the
            # workspace writer is open. It cannot roll back with the post.
            with ThreadPoolExecutor(max_workers=1) as worker:
                worker.submit(self.service.identity.logout,token).result(timeout=5)
            return result
        with patch.object(org_people_chat,"post",side_effect=revoke_after_write):
            self.assertEqual(guest.post(POST,json=payload).status_code,403)
        self.assertIsNone(self.service.identity.validate(token))
        self.assertIsNotNone(self.service.identity.validate(other_token))
        self.assertFalse(any(row["body"]==payload["body"] for row in self.owner_page()["items"]))

        # List also revalidates after reading. Revocation during the read
        # cannot deliver the result, even when membership itself is intact.
        token=other_token
        overview=org_people_view.overview
        def revoke_after_read(*args,**kwargs):
            result=overview(*args,**kwargs)
            with ThreadPoolExecutor(max_workers=1) as worker:
                worker.submit(self.service.identity.logout,token).result(timeout=5)
            return result
        with patch.object(org_people_view,"overview",side_effect=revoke_after_read):
            self.assertEqual(other.get(API+"channel-list").status_code,403)
        self.assertIsNone(self.service.identity.validate(token))
        fresh=self.sign_in()
        first=self.ok(fresh.post(POST,json=payload))
        self.assertEqual(self.ok(fresh.post(POST,json=payload)),first)
        self.assertEqual(sum(row["body"]==payload["body"] for row in self.owner_page()["items"]),1)

    def test_owner_channel_grant_requires_fresh_exact_session_through_writer(self):
        from concurrent.futures import ThreadPoolExecutor
        from studio import org_people
        path=self.service.swarm.db_path
        token=self.client.cookies[cloud.SESSION]
        original=org_store.database
        def revoke_before_write(location,write=False):
            if write and location is path:
                self.service.identity.logout(token)
                self.assertIsNone(self.service.identity.validate(token))
            return original(location,write=write)
        with patch.object(org_store,"database",side_effect=revoke_before_write):
            self.assertEqual(self.client.post(GRANTS,json=self.grant()).status_code,428)
        self.sign_in(expected=403)

        self.login()
        token=self.client.cookies[cloud.SESSION]
        change=org_people.change
        def revoke_after_change(*args,**kwargs):
            result=change(*args,**kwargs)
            with ThreadPoolExecutor(max_workers=1) as worker:
                worker.submit(self.service.identity.logout,token).result(timeout=5)
            return result
        with patch.object(org_people,"change",side_effect=revoke_after_change):
            self.assertEqual(self.client.post(GRANTS,json=self.grant()).status_code,428)
        self.assertIsNone(self.service.identity.validate(token))
        self.sign_in(expected=403)

        owner=self.login().json()
        clock=[owner["fresh_until"]-1]
        def expire_freshness(*args,**kwargs):
            result=change(*args,**kwargs)
            clock[0]=owner["fresh_until"]
            return result
        with patch.object(self.service.identity,"_clock",side_effect=lambda:clock[0]), \
                patch.object(org_people,"change",side_effect=expire_freshness):
            self.assertEqual(self.client.post(GRANTS,json=self.grant()).status_code,428)
        self.sign_in(expected=403)
        self.login()
        actor=self.add()
        self.assertEqual(self.ok(self.sign_in().get(API+"session"))["email"],actor)

    def _owner_access_after_last_fresh_read(self, *, removing):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from studio import org_people

        path=self.service.swarm.db_path
        guest=None
        if removing:
            actor=self.add()
            guest=self.sign_in()
            data=dict(action="remove",group_id=self.room,revision=2,id=actor)
        else:
            data=self.grant()
        token=self.client.cookies[cloud.SESSION]
        original=org_store.database

        def state(db):
            revision=db.execute("SELECT revision FROM org_chat_groups WHERE id=%s",(self.room,)).fetchone()[0]
            people=org_people.people(db,self.room,joined=True)
            changes=tuple(map(tuple,db.execute("SELECT * FROM org_chat_changes WHERE room=%s ORDER BY revision",(self.room,))))
            return revision,people,changes

        def saved():
            with original(path) as db:
                return state(db)

        before=saved()
        prior_revision=path.revision()
        observed=[]
        @contextmanager
        def revoke_after_last_read(location,write=False,**kwargs):
            with original(location,write=write,**kwargs) as db:
                yield db
                if write and location is path:
                    staged=state(db)
                    self.assertEqual(staged[0],before[0]+1)
                    self.assertEqual(staged[2][:-1],before[2])
                    self.assertEqual(staged[2][-1][4:6],("owner","removed" if removing else "added"))
                    self.assertEqual([p["name"] for p in staged[1]],[] if removing else [NAME])
                    observed.append(staged)
                    # This is after the last ordinary freshness read. A real
                    # separate auth transaction commits before workspace exit.
                    with ThreadPoolExecutor(max_workers=1) as worker:
                        worker.submit(self.service.identity.logout,token).result(timeout=5)
                    self.assertIsNone(self.service.identity.validate(token))

        with patch.object(org_store,"database",side_effect=revoke_after_last_read):
            reply=self.client.post(GRANTS,json=data)
        self.assertEqual(len(observed),1)
        self.assertIsNone(self.service.identity.validate(token))
        if reply.status_code==200:
            # Prove the old behavior on this disposable schema before
            # reporting the expected regression, not just a status mismatch.
            self.assertEqual(saved(),observed[0])
            self.assertGreater(path.revision(),prior_revision)
            if removing:
                self.assertEqual(guest.get(API+"channel-list").status_code,401)
            else:
                self.sign_in()
            self.fail("Channel access committed after the exact owner session was revoked.")
        self.assertEqual(reply.status_code,428,reply.text)
        self.assertEqual(saved(),before)
        self.assertEqual(path.revision(),prior_revision)
        if removing:
            self.assertEqual(self.ok(guest.get(API+"channel-list"))["id"],actor)
        else:
            self.sign_in(expected=403)
        self.login()
        result=self.ok(self.client.post(GRANTS,json=data))
        self.assertEqual(result["revision"],before[0]+1)
        self.assertEqual(len(saved()[2]),len(before[2])+1)
        if removing:
            self.assertEqual(guest.get(API+"channel-list").status_code,401)
        else:
            self.assertEqual(self.ok(self.sign_in().get(API+"session"))["email"],result["id"])

    def test_owner_channel_add_cannot_commit_after_final_fresh_read(self):
        self._owner_access_after_last_fresh_read(removing=False)

    def test_owner_channel_remove_cannot_commit_after_final_fresh_read(self):
        self._owner_access_after_last_fresh_read(removing=True)

    def _portrait_after_last_ordinary_read(self, *, participant):
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import contextmanager
        from psycopg.pq import TransactionStatus
        from studio import org_portraits

        actor = self.add() if participant else "owner"
        client = self.sign_in() if participant else self.client
        other = self.sign_in() if participant else self.open()
        if not participant:
            self.login(client=other)
        token, other_token = client.cookies[cloud.SESSION], other.cookies[cloud.SESSION]
        self.assertNotEqual(token,other_token)
        path = self.service.swarm.db_path
        payload = dict(member_id=actor,portrait="p10",previous="")
        url = API+"portrait"
        original = org_store.database

        def state(db):
            return (org_portraits.current(db,actor),
                    tuple(map(tuple,db.execute("SELECT actor,portrait FROM org_portraits ORDER BY actor"))))

        def saved():
            with original(path) as db:
                return state(db)

        before, revision = saved(), path.revision()
        self.assertEqual(before[0],"")
        staged=[]
        @contextmanager
        def revoke_after_last_read(location,write=False,**kwargs):
            with original(location,write=write,**kwargs) as db:
                yield db
                if write and location is path:
                    changed=state(db)
                    self.assertEqual(changed[0],"p10")
                    self.assertEqual(dict(changed[1]),dict(dict(before[1]),**{actor:"p10"}))
                    self.assertIs(db._pg,self.pool.local.connection)
                    self.assertEqual(db._pg.info.transaction_status,TransactionStatus.INTRANS)
                    staged.append(changed)
                    # Separate real auth checkout commits the exact cookie's
                    # revoke after the last unlocked current-session check.
                    with ThreadPoolExecutor(1) as worker:
                        worker.submit(self.service.identity.logout,token).result(timeout=5)
                    self.assertIsNone(self.service.identity.validate(token))

        with patch.object(org_store,"database",side_effect=revoke_after_last_read):
            reply=client.post(url,json=payload)
        self.assertEqual(len(staged),1)
        self.assertIsNone(self.service.identity.validate(token))
        self.assertIsNotNone(self.service.identity.validate(other_token))
        if reply.status_code==200:
            self.assertEqual(saved(),staged[0])
            self.fail("Portrait committed after its exact ordinary session was revoked.")
        self.assertEqual(reply.status_code,401,reply.text)
        self.assertEqual(saved(),before)
        self.assertEqual(path.revision(),revision)
        self.assertEqual(client.post(url,json=payload).status_code,401)
        # Ordinary profile edits never acquired a fresh-login prerequisite;
        # an independently current cookie still commits its exact own choice.
        principal=self.service.identity.validate(other_token)
        with patch.object(self.service.identity,"_clock",return_value=principal.fresh_until):
            self.assertEqual(self.ok(other.post(url,json=payload)),dict(member_id=actor,portrait="p10"))
        self.assertEqual(saved(),staged[0])

    def test_owner_portrait_cannot_commit_after_last_ordinary_session_read(self):
        self._portrait_after_last_ordinary_read(participant=False)

    def test_participant_portrait_cannot_commit_after_last_ordinary_session_read(self):
        self._portrait_after_last_ordinary_read(participant=True)

    def test_join_boundary_tagged_agent_and_repeated_signed_in_post(self):
        prior = self.owner_post("group-message", group_id=self.room, revision=1, body="Before Sam.")["event_id"]
        self.owner_post("message", member_id="coordinator", body="Private strategy draft.")
        actor = self.add()
        client = self.sign_in()
        url = CHANNEL + str(self.room)
        summary = self.ok(client.get(API + "channel-list"))
        self.assertEqual((summary["id"], summary["name"]), (actor, NAME))
        self.assertEqual(summary["channels"], [dict(id=self.room, title="Workshop", revision=2, latest=0, updated_at=0)])
        self.assertEqual(self.ok(client.get(url))["items"], [])
        self.assertEqual(client.post(POST, json=self.post(reply_to=prior)).status_code, 409)
        event = self.owner_post("group-message", group_id=self.room, revision=2, body="Friday build.")["event_id"]
        payload = self.post(body="@Engineering Lead Did this build pass?", reply_to=event)
        first = self.ok(client.post(POST, json=payload))
        self.assertEqual(first["responders"], [self.engineering])
        cold = self.cold(client)
        self.assertEqual(self.ok(cold.post(POST, json=payload)), first)
        self.assertEqual(cold.post(POST, json=self.post(body="Different.")).status_code, 409)
        page = self.ok(cold.get(url))
        self.assertEqual([i["id"] for i in page["items"]], [event, first["event_id"]])
        self.assertEqual(page["items"][-1]["member_id"], actor)
        self.assertEqual(page["items"][-1]["reply"]["id"], event)
        self.assertEqual(page["names"][actor], NAME)
        branch = self.ok(client.get(url + f"&root={event}"))
        self.assertEqual([i["id"] for i in branch["items"]], [first["event_id"]])
        for secret in ("Before Sam.", "Private strategy draft.", EMAIL, sha256(EMAIL.encode()).hexdigest()):
            self.assertNotIn(secret, str((summary, page, branch)))
        owner = self.owner_page()
        self.assertEqual(owner["group"]["people"], [dict(id=actor, name=NAME)])
        self.assertEqual(owner["names"][actor], NAME)
        self.assertNotIn(EMAIL, str(owner))
        with org_store.database(self.service.swarm.db_path) as db:
            from psycopg import sql
            from tests.native_signed_checks import relations
            self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0],"on")
            self.assertEqual(tuple(db.execute("SELECT address,name FROM org_people WHERE id=%s",(actor,)).fetchone()),
                             (sha256(EMAIL.encode()).hexdigest(),NAME))
            # The old shared image included organization rows, not connector
            # credentials. Check the same native domain without returning any
            # raw stored rows (and account for JSON's hexadecimal BYTEA output).
            for table in relations(db,'r'):
                if table.startswith('org_'):
                    found=db.execute(sql.SQL("SELECT 1 FROM {} t WHERE strpos(lower(row_to_json(t)::text),%s)>0 OR strpos(lower(row_to_json(t)::text),%s)>0 LIMIT 1").format(sql.Identifier(table)),
                                     (EMAIL.lower(),EMAIL.lower().encode().hex())).fetchone()
                    self.assertFalse(found,table)
            self.assertFalse(db.execute("SELECT 1 FROM org_members WHERE id=%s", (actor,)).fetchone())
            self.assertFalse(db.table_exists("org_turns"))

    def test_owner_http_typed_mention_reaches_only_selected_signed_inbox(self):
        self.add()
        result=self.owner_post("group-message",group_id=self.room,revision=2,body="Check the selected report.",
                               mentions=[self.marketing])
        self.assertEqual(result["responders"],[self.marketing])
        self.assertFalse(self.fixture.agents["engineering"].inbox()["result"]["messages"])
        msg,=self.fixture.agents["marketing"].inbox()["result"]["messages"]
        self.assertEqual(msg["id"],result["event_id"])

    def test_exact_invited_human_mentions_route_only_current_selected_recipient(self):
        actor=self.add()
        other=self.add(revision=2,email="jo@example.org",name="Jo Lane")
        guest=self.sign_in()
        engineer=self.fixture.agents["engineering"]
        marketer=self.fixture.agents["marketing"]
        payload=self.post(revision=3,body="@Ambiguous rendered label, can you check?",mentions=[self.engineering])
        first=self.ok(guest.post(POST,json=payload))
        self.assertEqual(first["responders"],[self.engineering])
        self.assertEqual(self.ok(self.cold(guest).post(POST,json=payload)),first)
        msg,=engineer.inbox()["result"]["messages"]
        self.assertEqual((msg["id"],msg["sender"]),(first["event_id"],actor))
        self.assertEqual(marketer.inbox()["result"]["messages"],[])
        engineer.reply(msg["id"],"Checked.",source=msg["source"])
        self.assertEqual(self.ok(guest.get(CHANNEL+str(self.room)))["items"][-1]["body"],"Checked.")
        human=self.ok(guest.post(POST,json=self.post(revision=3,request_id="human-only",mentions=[other])))
        self.assertEqual(human["responders"],[])
        self.assertFalse(engineer.inbox()["result"]["messages"])
        self.assertFalse(marketer.inbox()["result"]["messages"])
        for i,invalid in enumerate(([],None,"Engineering",[self.engineering,self.engineering],[actor],["coordinator"])):
            with self.subTest(invalid=invalid):
                response=guest.post(POST,json=self.post(revision=3,request_id=f"invalid-{i}",mentions=invalid))
                self.assertEqual(response.status_code,400,response.text)
        self.owner_post("group",action="remove_group",group_id=self.room,revision=3,members=[self.engineering],teams=[])
        self.assertEqual(guest.post(POST,json=self.post(revision=3,request_id="stale",mentions=[self.engineering])).status_code,409)
        self.assertEqual(guest.post(POST,json=self.post(revision=4,request_id="former",mentions=[self.engineering])).status_code,400)
        # A committed historical receipt remains idempotent, not a new wake.
        self.assertEqual(self.ok(guest.post(POST,json=payload)),first)
        self.assertFalse(engineer.inbox()["result"]["messages"])
        self.assertFalse(marketer.inbox()["result"]["messages"])

    def test_stale_audience_refusal_follows_exact_receipt_lookup(self):
        actor = self.add()
        client = self.sign_in()
        saved = self.ok(client.post(POST, json=self.post()))
        self.add(revision=2, email="dora@example.org", name="Dora Test")
        cold = self.cold(client)
        self.assertEqual(self.ok(cold.post(POST, json=self.post())), saved)
        mismatch = cold.post(POST, json=self.post(body="Different request."))
        self.assertEqual(mismatch.status_code, 409)
        self.assertNotIn("code", mismatch.json())
        for root in ({}, {"reply_to": saved["event_id"]}):
            data = self.post(request_id="unsent", **root)
            refused = cold.post(POST, json=data)
            self.assertEqual(refused.status_code, 409)
            self.assertEqual(refused.json()["code"], "audience_changed")
        self.assertEqual([row["id"] for row in self.owner_page()["items"]], [saved["event_id"]])
        self.remove(actor, revision=3)
        denied = cold.post(POST, json=data)
        self.assertIn(denied.status_code, (401, 403, 409))
        self.assertNotIn("code", denied.json())

    def test_cross_room_access_membership_changes_and_rejoin_need_current_identity(self):
        other = self.create("Unrelated discussion")
        actor = self.add()
        client = self.sign_in()
        cold = self.cold(client)
        url = CHANNEL + str(self.room)
        for c in (client, cold):
            self.assertEqual(c.get(CHANNEL + str(other)).status_code, 403)
            self.assertEqual(c.post(POST, json=self.post(group_id=other, revision=1)).status_code, 409)
        self.assertEqual(self.add(room=other), actor)
        self.assertEqual(len(self.ok(cold.get(API + "channel-list"))["channels"]), 2)
        old_event = self.ok(client.post(POST, json=self.post()))["event_id"]
        self.remove(actor)
        self.assertEqual(client.get(url).status_code, 403)
        self.assertEqual(self.ok(cold.get(API + "channel-list"))["channels"][0]["id"], other)
        self.assertEqual(cold.post(POST, json=self.post()).status_code, 409)
        self.remove(actor, room=other)
        fresh = self.add(revision=3)
        self.assertNotEqual(actor, fresh)
        for c in (client, cold, self.cold(client)):
            self.assertEqual(c.get(API + "session").status_code, 401)
            self.assertEqual(c.get(url).status_code, 401)
            self.assertEqual(c.post(POST, json=self.post(revision=4)).status_code, 401)
        current = self.sign_in()
        self.assertEqual(self.ok(current.get(API+"session"))["email"], fresh)
        self.assertEqual(self.ok(current.get(url))["items"], [])
        self.assertEqual(current.post(POST, json=self.post(revision=4, reply_to=old_event)).status_code, 409)
        self.assertEqual(self.owner_page()["names"][actor], NAME)

    def test_preconfigured_viewer_keeps_only_existing_rights_outside_the_channel(self):
        viewer = self.open()
        self.login("reader", viewer)
        self.assertEqual(viewer.get(API+"channel-list").status_code, 403)
        self.assertEqual(viewer.post(GRANTS, json=self.grant()).status_code, 403)
        actor = self.add(email="reader@example.org", name="Ren Stone")
        cold = self.cold(viewer)
        for c in (viewer, cold):
            info = self.ok(c.get(API+"session"))
            self.assertEqual((info["email"], info["role"], info["channels"]), ("reader@example.org", "viewer", True))
            self.assertEqual(self.ok(c.get(API+"channel-list"))["id"], actor)
            self.assertEqual(c.get(API+"settings").status_code, 403)
            self.assertEqual(c.get(API+"snapshot").status_code, 200)
            self.assertEqual(c.post(GRANTS, json=self.grant(2)).status_code, 403)
        self.ok(viewer.post(POST, json=self.post()))
        self.remove(actor)
        for c in (viewer, cold):
            info = self.ok(c.get(API+"session"))
            self.assertEqual(info["role"], "viewer")
            self.assertNotIn("channels", info)
            self.assertEqual(c.get(API+"snapshot").status_code, 200)
            self.assertEqual(c.get(API+"channel-list").status_code, 403)
            self.assertEqual(c.post(POST, json=self.post()).status_code, 403)
            self.assertEqual(c.post(GRANTS, json=self.grant(3)).status_code, 403)
