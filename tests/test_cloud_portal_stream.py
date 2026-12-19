"""The real portal routes with a temporary workspace and an in-process change source."""
import asyncio
from contextlib import asynccontextmanager, contextmanager
from dataclasses import replace
from importlib.util import find_spec
import json
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if (not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool"))
        or not any(find_spec(name) for name in ("httpx","httpx2"))):
    raise SkipTest("Requires the hosted API and test client dependencies.")

from fastapi.testclient import TestClient
from fastapi import WebSocketDisconnect
from studio import cloud, cloud_identity, cloud_portal_stream as stream, cloud_updates
from tests import test_cloud_direct as local


ORIGIN = "https://studio.example.invalid"
ALIAS = "https://other.example.invalid"
URL = ORIGIN.replace("https:","wss:")+"/api/studio?op=stream"
TOKEN = "a"*43
COOKIE = cloud.SESSION+"="+TOKEN
DM = dict(member_id="coordinator",body="Can you compare the two builds?",version=1,request_id="first")


def frame(number, op, **fields):
    return dict(type="request",id=number,op=op,**fields)


class Stream(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("offline")))
        fixture = local.Direct()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.enterContext(patch("time.time",return_value=fixture.now))
        self.user = cloud_identity.Principal("owner@example.invalid","owner",fixture.now+900,0)
        self.service = fixture.s
        self.service.config = SimpleNamespace(origin=ORIGIN,alias=ALIAS,model="test-chat",workers=2)
        self.service.identity = Mock()
        self.service.identity.validate.side_effect = lambda token:self.user if token==TOKEN else None
        self.opened = self.closed = 0
        self.real_listen = cloud_updates.listen
        self.enterContext(patch.object(cloud_updates,"listen",self.listen))
        self.client = self.enterContext(TestClient(cloud.routes(self.service),base_url=ORIGIN))
        self.http = {"Origin":ORIGIN,"Cookie":COOKIE,"X-Studio-Request":"1"}

    @asynccontextmanager
    async def listen(self, service, member):
        self.assertIs(service,self.service)
        self.assertIsNone(member)
        self.opened += 1
        self.loop = asyncio.get_running_loop()
        self.events = asyncio.Queue(maxsize=64)
        try:
            yield self.events
        finally:
            self.closed += 1

    def push(self, *events):
        def deliver():
            for event in events:
                self.events.put_nowait(event)
        self.loop.call_soon_threadsafe(deliver)

    def connect(self, url=URL, **headers):
        return self.client.websocket_connect(url,headers={"origin":ORIGIN,"cookie":COOKIE,**headers})

    @contextmanager
    def ready(self, *args, **headers):
        before = self.opened
        with self.connect(*args,**headers) as ws:
            self.assertEqual(ws.receive_json(),{"type":"ready"})
            self.assertEqual(self.opened,before+1)
            yield ws
        self.assertEqual(self.opened,self.closed)

    def request(self, ws, number, op, status=200, **fields):
        ws.send_json(frame(number,op,**fields))
        reply = ws.receive_json()
        self.assertEqual(set(reply),{"type","id","status","data"})
        self.assertEqual((reply["type"],reply["id"],reply["status"]),("reply",number,status),reply)
        return reply["data"]

    def close_code(self, ws, code):
        with self.assertRaises(WebSocketDisconnect) as closed:
            ws.receive_json()
        self.assertEqual(closed.exception.code,code)

    def test_secure_origin_and_exact_handshake(self):
        for url,headers in (
            (URL.replace("wss:","ws:"),{}),(URL+"&op=stream",{}),(URL+"&member=coordinator",{}),
            (URL.replace("stream","messages"),{}),(URL,dict(origin="null")),(URL,dict(origin=ALIAS)),
            (URL,dict(origin="")),(URL,dict(authorization="Bearer other")),(URL,dict(cookie="")),
            (URL,{"sec-websocket-protocol":"unexpected"}),
            (URL,dict(cookie=COOKIE+"; "+cloud.SESSION+" =another")),
            (URL,dict(cookie=COOKIE+"; "+cloud.NONCE+"=1; "+cloud.NONCE+"=2"))):
            with self.subTest(url=url,headers=headers),self.assertRaises(WebSocketDisconnect):
                with self.connect(url,**headers):
                    self.fail("Unexpected upgrade")
        for header in ((b"host",b"studio.example.invalid"),(b"origin",ORIGIN.encode()),
                       (b"cookie",COOKIE.encode())):
            session = self.connect()
            session.scope["headers"].append(header)
            with self.assertRaises(WebSocketDisconnect),session:
                self.fail("Ambiguous upgrade")
        self.assertEqual(self.opened,0)
        with self.ready(URL.replace("studio.","other."),origin=ALIAS) as ws:
            self.assertEqual(self.request(ws,1,"session")["role"],"owner")

    def test_no_viewer_unknown_or_expired_connection(self):
        original = self.user
        for self.user in (None,replace(original,role="viewer"),replace(original,expires_at=1)):
            with self.assertRaises(WebSocketDisconnect),self.connect():
                self.fail("Unexpected upgrade")
        self.assertEqual(self.opened,0)

    def test_sign_out_during_subscribe_prevents_upgrade_and_releases_subscription(self):
        @asynccontextmanager
        async def interrupted(service, member):
            async with self.listen(service,member) as events:
                self.user = None
                yield events
        with patch.object(cloud_updates,"listen",interrupted):
            with self.assertRaises(WebSocketDisconnect),self.connect():
                self.fail("Subscription outlived the original session")
        self.assertEqual((self.opened,self.closed),(1,1))

    def test_http_queries_return_the_same_status_and_body(self):
        with self.ready() as ws:
            for i,(op,query) in enumerate((
                ("session",{}),("snapshot",{}),("messages",dict(member="coordinator")),
                ("conversation",dict(member="dm:coordinator")),
                ("messages",dict(member="coordinator",before="4")),
                ("conversation",dict(member="dm:coordinator",before="bad")),
                ("messages",dict(member="coordinator&op=logout"))),1):
                http = self.client.get("/api/studio",headers=self.http,params=dict(op=op,**query))
                self.assertEqual(http.status_code,200 if i<=5 else 400)
                self.assertEqual(self.request(ws,i,op,http.status_code,**query),http.json())

    def test_message_receipt_crosses_transport_and_reconnect_without_duplicate(self):
        with self.ready() as ws:
            result = self.request(ws,1,"message",body=DM)
        http = self.client.post("/api/studio?op=message",headers=self.http,json=DM)
        self.assertEqual(http.json(),result)
        with self.ready() as ws:
            self.assertEqual(self.request(ws,1,"message",body=DM),result)
            self.request(ws,2,"message",409,body=dict(DM,body="Different"))
            history = self.request(ws,3,"messages",member="coordinator")
            self.assertEqual([row["id"] for row in history["items"] if row["body"]==DM["body"]],
                             [result["event_id"]])

    def test_lost_ack_after_sign_out_recovers_committed_message_once(self):
        handle = self.service.handle
        owner = self.user
        def lose(*args):
            result = handle(*args)
            self.user = None
            return result
        with self.ready() as ws,patch.object(self.service,"handle",side_effect=lose):
            ws.send_json(frame(1,"message",body=DM))
            self.close_code(ws,4401)
        self.user = owner
        result = self.client.post("/api/studio?op=message",headers=self.http,json=DM)
        self.assertEqual(result.status_code,200)
        with self.ready() as ws:
            items = self.request(ws,1,"messages",member="coordinator")["items"]
            self.assertEqual([r["id"] for r in items if r["body"]==DM["body"]],
                             [result.json()["event_id"]])

    def test_hint_during_a_save_survives_until_the_reply_is_sent(self):
        handle = self.service.handle
        def commit(*args):
            result = handle(*args)
            self.push("chat")
            return result
        with self.ready() as ws:
            with patch.object(self.service,"handle",side_effect=commit):
                self.request(ws,1,"message",body=DM)
            self.assertEqual(ws.receive_json(),dict(type="changed",area="chat"))
            self.assertIn(DM["body"],str(self.request(ws,2,"messages",member="coordinator")))

    def test_group_revision_and_member_visibility_use_existing_handler(self):
        group = dict(action="create_group",title="Report",members=["coordinator","engineering"],
                     teams=[],request_id="room",version=1)
        saved = self.client.post("/api/studio?op=group",headers=self.http,json=group).json()
        post = dict(group_id=saved["group_id"],revision=1,body="@Aster Please compare.",
                    request_id="room-one",version=1)
        with self.ready() as ws:
            result = self.request(ws,1,"group-message",body=post)
            http = self.client.post("/api/studio?op=group-message",headers=self.http,json=post)
            self.assertEqual(http.json(),result)
            self.request(ws,2,"group-message",409,body=dict(post,request_id="stale",revision=2))
            history = self.request(ws,3,"conversation",member="group:"+str(post["group_id"]))
            self.assertIn(post["body"],str(history))

    def test_only_supported_ops_and_text_messages_reach_service(self):
        cases = [("control",404,dict(body=dict(action="stop"))),("reply",404,dict(body=DM)),
                 ("reveal-key",404,{}),("upload",404,{}),("voice",404,{}),
                 ("message",400,dict(body=dict(DM,direct=True))),
                 ("message",400,dict(body=dict(DM,media=["file"]))),
                 ("group-message",400,dict(body=dict(DM,analyze=True))),
                 ("message",400,dict(body=dict(DM,body={"nested":1}))),
                 ("message",400,dict(body=DM,member="engineering")),
                 ("messages",400,dict(before=3)),("snapshot",400,dict(member="coordinator")),
                 ("session",400,dict(body={})),("message",413,dict(body=dict(DM,body="x"*12288)))]
        with self.ready() as ws,patch.object(self.service,"handle") as dispatch:
            for i,(op,status,fields) in enumerate(cases,1):
                self.assertIn("error",self.request(ws,i,op,status,**fields))
            dispatch.assert_not_called()

    def test_repeated_and_decreasing_ids_cannot_start_a_second_write(self):
        for invalid in (4,3):
            with self.ready() as ws:
                self.request(ws,4,"message",body=DM)
                with patch.object(self.service,"handle") as dispatch:
                    ws.send_json(frame(invalid,"message",body=dict(DM,request_id="another")))
                    self.close_code(ws,1008)
                    dispatch.assert_not_called()

    def test_malformed_oversized_and_ambiguous_frames(self):
        bad = [json.dumps(frame(i,"message",body=DM)) for i in (True,1.0,"2",0,-1,2**53)]
        bad += ['{"type":"request","id":1,"op":"message","body":{"body":"a","body":"b"}}',
                '{"type":"request","id":1,"id":2,"op":"snapshot"}','{"type":"pong"}',
                '[]','{"id":NaN}',"["*1100+"0"+"]"*1100]
        with patch.object(self.service,"handle") as dispatch:
            for raw in bad:
                with self.ready() as ws:
                    ws.send_text(raw)
                    self.close_code(ws,1008)
            with self.ready() as ws:
                ws.send_bytes(b"{}")
                self.close_code(ws,1008)
            with self.ready() as ws:
                ws.send_text("界"*6000)
                self.close_code(ws,1009)
            dispatch.assert_not_called()

    def test_hint_bursts_merge_without_exposing_event_payloads(self):
        with self.ready() as ws:
            self.push("work","work")
            self.assertEqual(ws.receive_json(),dict(type="changed",area="work"))
            self.push("chat","work","chat")
            self.assertEqual(ws.receive_json(),dict(type="changed",area="all"))
            self.push("chat")
            self.assertEqual(ws.receive_json(),dict(type="changed",area="chat"))
            self.push("private message contents")
            self.close_code(ws,1011)

    def test_two_portals_share_a_listener_and_filter_other_audiences(self):
        from tests.test_cloud_updates import Fake, change
        self.service.pool = pool = Fake()
        self.service.swarm.db_path = SimpleNamespace(record_namespace="workspace-private")
        with patch.object(cloud_updates,"listen",self.real_listen):
            with self.connect() as first,self.connect() as second:
                for ws in (first,second):
                    self.assertEqual(ws.receive_json(),{"type":"ready"})
                self.assertEqual(pool.opens,1)
                for event in (*change(members={"owner":"work","coordinator":"work"}),
                              *change("all",namespace="elsewhere"),*change("chat")):
                    pool.inbox.put(event)
                for ws in (first,second):
                    self.assertEqual(ws.receive_json(),dict(type="changed",area="chat"))
                pool.inbox.put(None)
                for ws in (first,second):
                    self.close_code(ws,1011)
            self.assertTrue(pool.released.wait(2))
            self.assertEqual(pool.active,0)
            with self.connect() as retry:
                self.assertEqual(retry.receive_json(),{"type":"ready"})
                self.assertEqual(pool.opens,2)
            self.assertTrue(pool.released.wait(2))
            self.assertEqual(pool.active,0)

    def test_owner_session_checked_before_request_hint_and_private_response(self):
        owner = self.user
        with self.ready() as ws,patch.object(self.service,"handle") as dispatch:
            self.user = replace(owner,email="other@example.invalid")
            ws.send_json(frame(1,"message",body=DM))
            self.close_code(ws,4401)
            dispatch.assert_not_called()
        self.user = owner
        with self.ready() as ws:
            self.user = replace(owner,role="viewer")
            self.push("chat")
            self.close_code(ws,4401)
        self.user = owner
        original = self.service.handle
        def revoke(*args):
            result = original(*args)
            self.user = None
            return result
        with self.ready() as ws,patch.object(self.service,"handle",side_effect=revoke):
            ws.send_json(frame(1,"messages",member="coordinator"))
            self.close_code(ws,4401)

    def test_session_replacement_or_alias_removal_closes_the_original_connection(self):
        with self.ready() as ws:
            self.user = replace(self.user,expires_at=self.user.expires_at+1)
            ws.send_json(frame(1,"session"))
            self.close_code(ws,4401)
        with self.ready(URL.replace("studio.","other."),origin=ALIAS) as ws:
            self.service.config.alias = ""
            self.push("work")
            self.close_code(ws,1008)

    def test_ping_pong_timeout_and_idle_expiry_release_listeners(self):
        self.enterContext(patch.object(stream,"_PING_INTERVAL",.05))
        self.enterContext(patch.object(stream,"_PONG_TIMEOUT",.25))
        with self.ready() as ws:
            self.assertEqual(ws.receive_json(),{"type":"ping"})
            ws.send_json({"type":"pong"})
            self.assertEqual(ws.receive_json(),{"type":"ping"})
            self.close_code(ws,1001)
        with self.ready() as ws:
            self.user = None
            self.close_code(ws,4401)
