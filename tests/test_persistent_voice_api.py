"""Persistent API gating and separate shared media calls, with no provider access."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
import json
import os
import threading
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from studio import agent_arrival, cloud, cloud_avatar, cloud_voice, cloud_voice_ingress, org_store
from tests import test_peer_placement


class Ingress(IsolatedAsyncioTestCase):
    def setUp(self):
        self.calls=[]
        self.messages=[]
        self.secret="a"*64
        self.headers=[
            (b"host",b"media.example.invalid"),
            (b"x-forwarded-host",b"studio.example.invalid"),
            (b"x-forwarded-proto",b"https"),
            (b"x-studio-origin-secret",self.secret.encode()),
            (b"origin",b"https://studio.example.invalid"),
            (b"x-studio-request",b"1"),
            (b"cookie",b"__Host-studio=synthetic"),
        ]
        self.scope=dict(type="http",method="POST",path="/api/studio",raw_path=b"/api/studio",
                        query_string=b"op=voice",headers=self.headers)
        async def backend(scope,receive,send):
            self.calls.append(scope)
            await send({"type":"http.response.start","status":200,"headers":[]})
            await send({"type":"http.response.body","body":await receive()})
        self.app=cloud_voice_ingress.guard(backend,
            origins=("https://studio.example.invalid","https://alias.example.invalid"),
            ingress_host="media.example.invalid",secret=self.secret)

    async def request(self,expected,**changes):
        self.calls.clear()
        self.messages.clear()
        async def send(message):
            self.messages.append(message)
        async def receive():
            return b"original body"
        await self.app(dict(self.scope,**changes),receive,send)
        self.assertEqual(self.messages[0]["status"],expected)
        self.assertEqual(len(self.calls),int(expected==200))

    async def test_exact_edge_secret_and_origins_never_synthesize_caller_auth(self):
        await self.request(200)
        normalized=dict(self.calls[0]["headers"])
        self.assertEqual(normalized[b"host"],b"studio.example.invalid")
        self.assertEqual(normalized[b"origin"],b"https://studio.example.invalid")
        self.assertEqual(normalized[b"cookie"],b"__Host-studio=synthetic")
        self.assertEqual(self.messages[1]["body"],b"original body")
        self.assertFalse(any(key.startswith(b"x-forwarded-") or key==b"x-studio-origin-secret"
                             for key in normalized))
        alias=list(self.headers)
        alias[1]=(b"x-forwarded-host",b"alias.example.invalid")
        alias[4]=(b"origin",b"https://alias.example.invalid")
        await self.request(200,headers=alias)
        self.assertEqual(dict(self.calls[0]["headers"])[b"host"],b"alias.example.invalid")
        for i in range(6):
            with self.subTest(header=self.headers[i][0]):
                headers=list(self.headers)
                headers[i]=(headers[i][0],b"wrong")
                await self.request(403,headers=headers)
                await self.request(403,headers=self.headers+[self.headers[i]])
                await self.request(403,headers=self.headers[:i]+self.headers[i+1:])
        # A valid edge is not a browser session. Do not inject the missing cookie.
        await self.request(200,headers=self.headers[:-1])
        self.assertNotIn(b"cookie",dict(self.calls[0]["headers"]))

    async def test_only_exact_voice_operation_reaches_backend(self):
        for change in (dict(method="GET"),dict(path="/api/other"),
                       dict(raw_path=b"/api/%73tudio"),dict(query_string=b"op=voice&op=voice"),
                       dict(query_string=b"op=arrival"),dict(query_string=b"op=voice&member=other")):
            await self.request(403,**change)

    def test_cookie_key_whitespace_cannot_hide_duplicate_before_auth(self):
        from fastapi.testclient import TestClient
        headers={k.decode("ascii"):v.decode("ascii") for k,v in self.headers}
        with patch.object(cloud,"configured_service") as configured:
            app=cloud.routes()
            persistent=cloud_voice_ingress.guard(app,
                origins=("https://studio.example.invalid",),
                ingress_host="media.example.invalid",secret=self.secret)
            with TestClient(app,base_url="https://studio.example.invalid") as browser, \
                    TestClient(persistent,base_url="https://media.example.invalid") as edge:
                for name in (cloud.SESSION,cloud.NONCE):
                    cookie=f"{name}=viewer; {name} =owner"
                    ordinary=browser.get("/api/studio?op=settings",
                        headers={"x-studio-request":"1","cookie":cookie})
                    self.assertEqual(ordinary.status_code,400)
                    reply=edge.post("/api/studio?op=voice",
                        headers=dict(headers,cookie=cookie),json={})
                    self.assertEqual(reply.status_code,400)
                image=browser.get("/api/studio?op=appearance-image&asset="+"a"*64,
                    headers={"cookie":f"{cloud.SESSION}=viewer; {cloud.SESSION} =owner"})
                self.assertEqual(image.status_code,404)
            configured.assert_not_called()

    def test_voice_docker_context_allows_only_required_dependency_manifest(self):
        root=Path(__file__).resolve().parents[1]
        ignore=root/"ops/voice/Dockerfile.dockerignore"
        self.assertEqual(ignore.read_text().splitlines(),["**","!pyproject.toml"])
        self.assertIn("COPY pyproject.toml ",(root/"ops/voice/Dockerfile").read_text())

    def test_deployed_route_is_a_single_conditional_secret_authenticated_rewrite(self):
        root=Path(__file__).resolve().parents[1]
        config=json.loads((root/"vercel.json").read_text())
        self.assertFalse(config["cleanUrls"])
        self.assertTrue(config["headers"])
        route,=config["routes"]
        self.assertEqual(route["src"],"^/api/studio$")
        self.assertEqual(route["methods"],["POST"])
        self.assertEqual(route["has"],[
            {"type":"host","value":{"eq":"studio.syscoin.org"}},
            {"type":"query","key":"op","value":{"eq":"voice"}}])
        self.assertEqual(route["dest"],"https://faucet-zk.tanenbaum.io/studio-voice")
        transforms={item["target"]["key"]:item for item in route["transforms"]}
        self.assertEqual(set(transforms),{"x-studio-origin-secret","x-forwarded-host","x-forwarded-proto"})
        self.assertEqual(transforms["x-studio-origin-secret"]["args"],"$STUDIO_VOICE_ORIGIN_SECRET")
        self.assertEqual(transforms["x-studio-origin-secret"]["env"],["STUDIO_VOICE_ORIGIN_SECRET"])
        self.assertTrue(all(t["op"]=="set" and t["type"]=="request.headers" for t in transforms.values()))
        self.assertTrue(all("no-store" in value for value in route["headers"].values()))

    def test_factory_opts_in_only_on_persistent_host(self):
        settings={"STUDIO_PORTAL_ORIGIN":"https://studio.example.invalid",
                  "STUDIO_PORTAL_ALIAS":"",
                  "STUDIO_VOICE_INGRESS_HOST":"media.example.invalid",
                  "STUDIO_VOICE_ORIGIN_SECRET":self.secret}
        with patch.dict(os.environ,dict(settings,VERCEL=""),clear=True), \
                patch.object(cloud_voice_ingress.cloud,"routes",return_value=self.app) as factory:
            self.assertTrue(callable(cloud_voice_ingress.routes()))
            factory.assert_called_once_with(persistent_voice=True)
        with patch.dict(os.environ,dict(settings,VERCEL="1"),clear=True), \
                patch.object(cloud_voice_ingress.cloud,"routes") as factory:
            with self.assertRaises(ValueError):
                cloud_voice_ingress.routes()
            factory.assert_not_called()


class SharedCalls(TestCase):
    def setUp(self):
        self.team=t=test_peer_placement.Placement()
        t.setUp()
        self.addCleanup(t.doCleanups)
        agents=[t.agent]+[t.submit(name) for name in ("Uma","Ria","Mika","Nora","Lea")]
        t.call(t.decision())
        self.members=[agent_arrival.call(a,"status",{},t.exchange)["member"] for a in agents]
        self.media={actor:dict(avatar_id=f"face-{i}",voice_id=f"voice-{i}")
                    for i,actor in enumerate(self.members)}
        self.enterContext(patch.dict(os.environ,{"STUDIO_CANONICAL_APPEARANCE":"0",
            "STUDIO_ANAM":json.dumps(self.media),"STUDIO_SHARED_VOICE":"1",
            "STUDIO_LIVE_OPERATOR":"","STUDIO_ANAM_RENDER_ORG":"synthetic-org","VERCEL":""}))
        self.enterContext(patch("time.time",side_effect=lambda:t.now))
        self.service=t.service
        self.service.config.model="synthetic"
        self.service.swarm.model_provider=None
        self.service.swarm.org_deployment=self.service.config.deployment
        self.service.swarm.org_index=SimpleNamespace(query=lambda _:None)
        self.service.vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=1),
                                           for_sector=lambda _:"synthetic-vault-route")
        self.service.persistent_voice=True
        for a in agents:
            self.assertTrue(agent_arrival.voice(a,t.exchange,enabled=True)["enabled"])
        self.agents=agents

    def data(self,i,*,suffix=""):
        return dict(action="start",ticket=f"persistent_media_ticket_{i}{suffix}",
                    member=self.members[i],sdp="v=0",confirm=True)

    def reply(self,remote):
        return SimpleNamespace(session=SimpleNamespace(id=remote),
                               transport=SimpleNamespace(type="webrtc",sdp="v=0"))

    def test_private_media_requires_persistent_host_but_worker_stream_does_not(self):
        self.service.persistent_voice=False
        with patch.object(cloud_voice,"_offer",return_value=True), \
                patch.object(cloud_avatar,"private") as connect:
            with self.assertRaises(org_store.Conflict):
                cloud_voice.start(self.service,self.data(0))
            self.service.persistent_voice=True
            with patch.dict(os.environ,VERCEL="1"):
                with self.assertRaises(org_store.Conflict):
                    cloud_voice.start(self.service,self.data(0))
            connect.assert_not_called()
        with self.team.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calls'").fetchone())
        # A signed worker-stream route holds the actual peer on its own host.
        self.assertTrue(agent_arrival.voice(self.agents[0],self.team.exchange,enabled=True,worker=True)["enabled"])
        self.service.persistent_voice=False
        config,_=cloud_voice.reserve(self.service,self.members[0],self.data(0)["ticket"])
        self.assertEqual(config["model"],"anam")

    def test_five_independent_openings_and_duplicate_receipt_fails_closed(self):
        barrier=threading.Barrier(5,timeout=10)
        opened=[]
        def provider(service,ticket,key,media,config,offer):
            self.assertEqual(key,"synthetic-vault-route")
            i=int(ticket.rsplit("_",1)[1])
            self.assertEqual(media,self.media[self.members[i]])
            self.assertEqual(config["audio"]["output"]["voice"],cloud_voice.client_live.media_id(media))
            opened.append(ticket)
            if i<5:
                barrier.wait()
            return self.reply(f"session-{i if i<5 else 0}")
        with patch.object(cloud_voice,"_offer",return_value=True), \
                patch.object(cloud_avatar,"private",side_effect=provider), \
                patch.object(cloud_voice,"sdk") as fallback:
            with ThreadPoolExecutor(5) as pool:
                replies=list(pool.map(lambda i:cloud_voice.start(self.service,self.data(i)),range(5)))
            self.assertEqual(len(replies),5)
            with self.assertRaises(RuntimeError):
                cloud_voice.start(self.service,self.data(5))
            with self.assertRaises(org_store.Conflict):
                cloud_voice.start(self.service,self.data(5))
            fallback.assert_not_called()
        self.assertEqual(len(opened),6)
        with self.team.db() as db:
            live=db.execute("SELECT actor,remote FROM org_calls WHERE status='live' ORDER BY actor").fetchall()
            self.assertEqual(dict(live),{actor:f"session-{i}" for i,actor in enumerate(self.members[:5])})
            denied=db.execute("SELECT status,remote,live_seconds FROM org_calls WHERE ticket=?",
                              (self.data(5)["ticket"],)).fetchone()
            self.assertEqual(tuple(denied),("interrupted","pending",None))
            self.assertEqual(db.execute("SELECT count(*) FROM org_anam_sessions").fetchone()[0],5)
            self.assertEqual(db.execute("SELECT count(*) FROM org_voice_usage").fetchone()[0],0)

        # A different provider is not in the shared Anam session namespace.
        no_avatar=dict(self.media)
        del no_avatar[self.members[5]]
        with patch.dict(os.environ,STUDIO_ANAM=json.dumps(no_avatar)), \
                patch.object(cloud_voice,"_offer",return_value=True), \
                patch.object(cloud_voice,"sdk",return_value=nullcontext(
                    SimpleNamespace(create=lambda **kw:self.reply("session-0")))):
            cloud_voice.start(self.service,self.data(5,suffix="_ordinary"))
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_anam_sessions").fetchone()[0],5)

    def test_lost_close_session_id_remains_bound_after_grace_and_new_id_is_independent(self):
        with patch.object(cloud_voice,"_offer",return_value=True), \
                patch.object(cloud_avatar,"private",side_effect=[
                    self.reply("original"),self.reply("original"),self.reply("new")]) as render:
            cloud_voice.start(self.service,self.data(0))
            cloud_voice.end(self.service,self.data(0)["ticket"],failed=True,disrupted=True)
            self.team.now+=cloud_voice.FINAL_RECEIPT_GRACE+1
            with self.assertRaises(RuntimeError):
                cloud_voice.start(self.service,self.data(1))
            with self.assertRaises(org_store.Conflict):
                cloud_voice.start(self.service,self.data(1))
            cloud_voice.start(self.service,self.data(2))
            self.assertEqual(render.call_count,3)
        with self.team.db() as db:
            self.assertEqual(dict(db.execute("SELECT c.remote,c.actor FROM org_anam_sessions a JOIN org_calls c ON c.id=a.call")),
                             {"original":self.members[0],"new":self.members[2]})
            self.assertEqual(tuple(db.execute("SELECT status,remote FROM org_calls WHERE ticket=?",
                (self.data(0)["ticket"],)).fetchone()),("interrupted","original"))
            self.assertEqual(tuple(db.execute("SELECT status,remote,live_seconds FROM org_calls WHERE ticket=?",
                (self.data(1)["ticket"],)).fetchone()),("interrupted","pending",None))


    def test_duplicate_declined_meet_receipt_cannot_attribute_other_calls_duration(self):
        with patch.object(cloud_voice,"_offer",return_value=True), \
                patch.object(cloud_avatar,"private",return_value=self.reply("same-provider-id")):
            cloud_voice.start(self.service,self.data(0))
        ticket="synthetic_meet_declined_ticket"
        with self.team.db() as db:
            db.execute("""INSERT INTO org_calls(ticket,actor,channel,sector,start,expires,status,
                revision,remote,deployment,room) SELECT ?,id,'Meet',sector,?,?,'opening',
                1,'pending','offline','synthetic_room' FROM org_members WHERE id=?""",
                (ticket,self.team.now,self.team.now+100,self.members[1]))
        cloud_voice.declined_start(self.service,ticket,"same-provider-id",45,shared_anam=True)
        with self.team.db() as db:
            row=db.execute("SELECT remote,live_seconds,usage_final FROM org_calls WHERE ticket=?",(ticket,)).fetchone()
            self.assertEqual(tuple(row),("pending",None,None))
            self.assertEqual(db.execute("SELECT count(*) FROM org_anam_sessions").fetchone()[0],1)

    def test_known_separate_organizations_are_not_one_global_session_namespace(self):
        with patch.object(cloud_voice,"_offer",return_value=True), \
                patch.object(cloud_avatar,"private",return_value=self.reply("organization-local-id")):
            cloud_voice.start(self.service,self.data(0))
            with patch.dict(os.environ,STUDIO_ANAM_RENDER_ORG="other-known-org"):
                cloud_voice.start(self.service,self.data(1))
        with self.team.db() as db:
            self.assertEqual(set(r[0] for r in db.execute("SELECT organization FROM org_anam_sessions")),
                             {"synthetic-org","other-known-org"})
