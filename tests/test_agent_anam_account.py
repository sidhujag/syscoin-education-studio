"""Actor-local sealed renderer identity and original-provider receipt, offline."""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import patch

from studio import agent_anam_account as account, agent_anam, agent_arrival as wire
from studio import agent_anam_provision as provision, agent_live, agent_personas, client_live
from studio.agent_store import digest
from studio.agent import Agent
from tests import test_agent_live as fixture


def profile(i):
    return dict(avatar_id=f"avatar-{i}",voice_id=f"voice-{i}",
                appearance_digest=f"{i+1:064x}",appearance_revision="1")


class Accounts(TestCase):
    def setUp(self):
        self.worker=fixture.Live()
        self.addCleanup(self.worker.doCleanups)
        self.worker.setUp()
        self.agent=self.worker.agent

    def install(self,agent,i,*,media=True):
        # All slots use the same label, but never the same secret reference.
        return account.configure(agent,"renderer",f"org-{i}",value=f"synthetic-anam-key-slot-{i}",
                                 media=profile(i) if media else None)

    def opening(self,agent,media,cfg=None,channel="Studio call"):
        packet=dict(type="private" if channel=="Studio call" else "session.start",
                    session=dict(model="anam",audio={"output":{"voice":client_live.media_id(media)}}))
        record=self.worker.record(agent,channel=channel,content=digest(packet))
        return agent_live.reserve(self.worker.f.fleet,cfg or self.worker.cfg,record,packet=packet)

    def test_live_speech_requires_its_own_approved_identity(self):
        from hashlib import sha256
        legacy = dict(profile(0), voice_id="marin", avatar_model="cara-4", language_code="en")
        native = dict(legacy, speech_model=client_live.MODEL)
        old_id = "anam-" + sha256(json.dumps(legacy, sort_keys=True).encode()).hexdigest()
        self.assertEqual(client_live.media_id(legacy), old_id)
        self.assertFalse(client_live.passthrough(None))
        self.assertFalse(client_live.passthrough(legacy))
        self.assertEqual(client_live.renderer(legacy),
                         dict(avatar_id="avatar-0", avatar_model="cara-4", voice_id="marin", language_code="en"))
        self.assertTrue(client_live.passthrough(native))
        self.assertEqual(client_live.render_model(native), "anam")
        self.assertNotEqual(client_live.media_id(native), old_id)
        self.assertEqual(client_live.media_id(native), client_live.media_id(dict(native, provider="anam")))
        self.assertEqual(client_live.renderer(native),
                         dict(avatar_id="avatar-0", avatar_model="cara-4", enable_audio_passthrough=True))
        account.configure(self.agent, "renderer", "org-0", value="synthetic-anam-key-slot-0", media=legacy)
        with self.assertRaises(ValueError):
            self.opening(self.agent, native)
        self.opening(self.agent, legacy).unstarted()
        account.configure(self.agent, "renderer", "org-0", media=native)
        for channel in ("Studio call", "Meet"):
            with self.assertRaises(ValueError):
                self.opening(self.agent, dict(native, voice_id="ash"), channel=channel)
            grant = self.opening(self.agent, native, channel=channel)
            self.assertEqual(grant.media, native)
            self.assertTrue(grant.current())
            grant.unstarted()
        self.assertEqual(self.worker.rows("agent_model_runs"), [])

    def test_unknown_speech_options_cannot_select_a_renderer(self):
        native = dict(profile(1), speech_model=client_live.MODEL, voice_id="marin")
        for change in (dict(speech_model="other"), dict(speech_model=None), dict(voice_id="provider-voice"),
                       dict(provider="independent")):
            media = dict(native, **change)
            with self.subTest(change=change):
                self.assertFalse(client_live.passthrough(media))
                with self.assertRaises(ValueError):
                    client_live.profiles(json.dumps({"slot":media}))
                with self.assertRaises(ValueError):
                    client_live.renderer(media)
        with self.assertRaises(ValueError):
            client_live.profiles(json.dumps({"slot":dict(profile(1), enable_audio_passthrough="true")}))

    def test_five_separate_signed_slot_reservations_and_sessions(self):
        f=self.worker.f
        cfg=f.load(max_agents=4,voice=True,live_route=fixture.ROUTE,grants=[fixture.TERMS])
        agents=[self.agent]
        for i in range(1,5):
            agents.append(f.invite(cfg,"appearance-"+str(i),dict(fixture.fixture.PROFILE,name="Actor "+str(i))))
        f.place()
        f.sweep(cfg)
        for i,agent in enumerate(agents):
            self.install(agent,i)
        def start(i):
            grant=self.opening(agents[i],profile(i),cfg,channel="Meet" if i%2 else "Studio call")
            assert grant.anam_account.key==f"synthetic-anam-key-slot-{i}"
            assert grant.anam_account.organization==f"org-{i}"
            assert grant.media==profile(i)
            grant.dispatch()
            grant.settle({"session_id":f"session-{i}"},final=False)
            return grant
        with ThreadPoolExecutor(max_workers=5) as pool:
            grants=list(pool.map(start,range(5)))
        self.assertEqual(len({g.ticket for g in grants}),5)
        self.assertEqual(len({g.anam_account.pin for g in grants}),5)
        for i,g in enumerate(grants):
            self.assertTrue(g.current())
            g.settle({"seconds":i+1},final=True)
            [run]=self.worker.rows("agent_model_runs",agent=agents[i])
            self.assertEqual((run["state"],run["dispatches"]),("completed",1))

    def test_non_anam_declared_renderer_cannot_use_reference_local_account(self):
        self.install(self.agent,0)
        external=dict(profile(0),provider="local-renderer")
        for model in ("anam","rendered"):
            packet=dict(type="private",session=dict(model=model,audio={"output":{"voice":client_live.media_id(external)}}))
            record=self.worker.record(self.agent,channel="Studio call",content=digest(packet))
            with self.assertRaises(ValueError):
                agent_live.reserve(self.worker.f.fleet,self.worker.cfg,record,packet=packet)
        with self.assertRaises(ValueError):
            account.configure(self.agent,"renderer","org-0",media=external)
        self.assertEqual(self.worker.rows("agent_model_runs"),[])
        legitimate=self.opening(self.agent,profile(0))
        legitimate.unstarted()

    def test_missing_or_revoked_slot_never_uses_host_global_or_other_actor(self):
        with patch.dict(os.environ,ANAM_API_KEY="global-synthetic-do-not-use",AGENT_ANAM=json.dumps({"coordinator":profile(0)}),STUDIO_ANAM="unapproved"):
            with self.assertRaises(ValueError):
                self.opening(self.agent,profile(0))
        self.install(self.agent,0)
        with self.assertRaises(ValueError):
            self.opening(self.agent,profile(1))
        grant=self.opening(self.agent,profile(0))
        account.configure(self.agent,"renderer","org-0",value="different-synthetic-key",replace=True,media=profile(0))
        self.assertFalse(grant.current())
        with self.assertRaises(ValueError):
            grant.dispatch()
        self.assertEqual(self.worker.rows("agent_model_runs"),[])
        replacement=self.opening(self.agent,profile(0))
        self.assertEqual(replacement.anam_account.key,"different-synthetic-key")
        replacement.unstarted()

    def test_reinstall_identical_key_cannot_revive_previous_ticket(self):
        from studio import agent_cloud
        self.install(self.agent,0)
        first=self.opening(self.agent,profile(0))
        # Ordinary identical setup has no effect on the exact grant.
        self.install(self.agent,0)
        self.assertTrue(first.current())
        self.assertTrue(agent_cloud.forget_secret(self.agent,"renderer","anam"))
        self.assertFalse(first.current())
        # Generic secret install cannot restore revoked account authority.
        agent_cloud.put_secret(self.agent,"renderer","anam","synthetic-anam-key-slot-0")
        self.assertFalse(first.current())
        account.configure(self.agent,"renderer","org-0",replace=True,media=profile(0))
        self.assertFalse(first.current())
        with self.assertRaises(ValueError):
            first.dispatch()
        replacement=self.opening(self.agent,profile(0))
        self.assertEqual(first.anam_account.pin,replacement.anam_account.pin)
        self.assertNotEqual(first.anam_account.authority,replacement.anam_account.authority)
        account.configure(self.agent,"renderer","other-org",replace=True,media=profile(0))
        account.configure(self.agent,"renderer","org-0",replace=True,media=profile(0))
        self.assertFalse(replacement.current())
        with self.assertRaises(ValueError):
            replacement.dispatch()
        self.assertEqual(self.worker.rows("agent_model_runs"),[])

    def test_never_publish_local_key_in_public_profile_or_policy(self):
        from hashlib import sha256
        secret="synthetic-render-key-secret"
        for media,org in ((dict(profile(0),avatar_id=secret),"org-0"),
                          (dict(profile(0),voice_id=sha256(secret.encode()).hexdigest()),"org-0"),
                          (profile(0),secret)):
            with self.assertRaises(ValueError):
                account.configure(self.agent,"renderer",org,value=secret,media=media)
        with self.agent.store() as db:
            self.assertEqual(account.public(db),dict(policy=None,inventory=[]))

    def test_external_adapter_can_attest_exact_media_without_reference_store(self):
        from studio import agent_appearance
        candidate=dict(media={"avatar_id":"face","voice_id":"voice"},sha256="a"*64,revision=1)
        expected=dict(candidate["media"],appearance_digest=candidate["sha256"],appearance_revision="1")
        external=SimpleNamespace()  # deliberately no personal store
        client=agent_appearance.Client(external,object())
        with patch.object(wire,"call",return_value={"state":"placed"}), \
                patch.object(client,"_call",return_value={"ready":True}) as send:
            with self.assertRaises(ValueError):
                client.ready(candidate,media_id="wrong")
            send.assert_not_called()
            self.assertTrue(client.ready(candidate,media_id=client_live.media_id(expected))["ready"])
            send.assert_called_once_with("ready",revision=1,media_id=client_live.media_id(expected))

    def test_local_public_projection_sync_uses_stable_seat_not_wire_serial(self):
        from studio import agent_appearance
        self.install(self.agent,0)
        saved=dict(revision=0,policy=None,inventory=[])
        writes=[]
        def exchange(client,*,policy=None,inventory=None,previous=None):
            # The real signed arrival read consumes one ordinary serial.
            with self.agent.store(write=True) as db:
                db.execute("UPDATE arrival_link SET serial=serial+1")
            if previous is not None:
                self.assertEqual(previous,saved["revision"])
                saved.update(revision=previous+1,policy=policy,inventory=inventory)
                writes.append(dict(policy=policy,inventory=inventory))
            return dict(saved)
        with patch.object(agent_appearance.Client,"render_capabilities",exchange), \
                patch.object(agent_appearance.Client,"status",return_value={"candidate":None}):
            self.assertEqual(provision.own(self.agent,self.worker.f.send),"ready")
            self.assertEqual(provision.own(self.agent,self.worker.f.send),"idle")
            from studio import agent_cloud
            agent_cloud.forget_secret(self.agent,"renderer","anam")
            self.assertEqual(provision.own(self.agent,self.worker.f.send),"ready")
            self.assertEqual(provision.own(self.agent,self.worker.f.send),"idle")
        self.assertEqual(writes,[{"policy":None,"inventory":[profile(0)]},{"policy":None,"inventory":[]}])

    def test_normal_explicit_worker_syncs_and_withdraws_own_renderer_inventory(self):
        from studio import agent_appearance,agent_cloud,agent_models,org_arrivals,org_arrival_mail,org_appearance
        from tests.test_appearance import MemoryAssets
        from tests.test_agent_hiring import PARENT
        self.install(self.agent,0)
        worker=self.worker.f
        assets=MemoryAssets()
        packets=[]
        def handle(db,now,applicant,action,data):
            if action=="appearance":
                return org_appearance.exchange(db,now,applicant,data,assets)
            return org_arrival_mail.handle(db,now,applicant,action,data)
        def send(packet):
            packets.append(packet)
            with worker.db() as db:
                return org_arrivals.exchange(db,self.worker.now,packet,handler=handle,deployment="test-build")
        send.studio_origin=worker.send.studio_origin
        client=agent_appearance.Client(self.agent,send)
        self.assertEqual(client.render_capabilities()["inventory"],[])
        with patch.object(wire,"https",return_value=send) as connect, \
                patch.object(provision,"Provider") as provider,patch.object(agent_models,"complete") as model:
            self.assertEqual(worker.fleet.tick([PARENT])[PARENT],"ready")
            self.assertEqual(client.render_capabilities()["inventory"],[profile(0)])
            self.assertEqual(worker.fleet.tick([PARENT])[PARENT],"idle")
            self.assertTrue(agent_cloud.forget_secret(self.agent,"renderer","anam"))
            self.assertEqual(worker.fleet.tick([PARENT])[PARENT],"ready")
            self.assertEqual(client.render_capabilities()["inventory"],[])
            self.assertEqual(worker.fleet.tick([PARENT])[PARENT],"idle")
            self.assertTrue(connect.called)
            self.assertTrue(all(c.args==(send.studio_origin,) for c in connect.call_args_list))
            provider.assert_not_called()
            model.assert_not_called()
        mutations=[p["data"] for p in packets if p["action"]=="appearance" and "previous" in p["data"]]
        self.assertEqual(mutations,[dict(action="render-policy",previous=0,policy=None,inventory=[profile(0)]),
                                    dict(action="render-policy",previous=1,policy=None,inventory=[])])
        self.assertNotIn("synthetic-anam-key-slot-0",str(packets))

    def test_default_renderer_transport_never_follows_a_changed_seat(self):
        self.install(self.agent,0)
        sent=[]
        def send(packet):
            sent.append(packet)
            raise AssertionError("No old renderer sync to a new seat.")
        send.studio_origin=self.worker.f.send.studio_origin
        def moved(origin):
            # Change the actor's association after choosing its old original
            # HTTPS origin, before the first signed appearance request.
            self.assertEqual(origin,send.studio_origin)
            with self.agent.store(write=True) as db:
                db.execute("UPDATE arrival_link SET reference=?",( "f"*64,))
            return send
        with patch.object(wire,"https",side_effect=moved),patch.object(provision,"Provider") as provider:
            self.assertEqual(provision.coordinator(self.agent,None),"idle")
            provider.assert_not_called()
        self.assertEqual(sent,[])

    def test_approved_creation_and_public_projection_are_private_slot_scoped(self):
        policy=dict(id="worker-allowance",operator=wire.public_key(self.agent),organization="org-0",
                    scope="worker",voices=["voice-0"],models=["cara-4.1-express"],limit=1,
                    expires=2**40)
        account.configure(self.agent,"renderer","org-0",value="synthetic-private-render-key",
            media=profile(0),creation=dict(policy=policy,source_hosts=["images.example.invalid"]))
        request=dict(grant=policy["id"],provider="anam",terms=digest(policy),voice_id="voice-0",
                     avatar_model="cara-4.1-express",**{k:policy[k] for k in ("operator","organization","scope","limit","expires")})
        approved=provision.settings(request,agent=self.agent)
        self.assertEqual(approved[0].key,"synthetic-private-render-key")
        self.assertEqual(approved[1],("images.example.invalid",))
        self.assertIsNone(provision.settings(dict(request,organization="other"),agent=self.agent))
        new_policy=dict(policy,id="new-allowance")
        account.configure(self.agent,"renderer","org-0",creation=dict(policy=new_policy,source_hosts=["images.example.invalid"]))
        self.assertIsNone(provision.settings(request,agent=self.agent))
        self.assertEqual(provision.settings(request,agent=self.agent,inspect_only=True),approved)
        with self.agent.store() as db:
            public=account.public(db)
            self.assertEqual(public,dict(policy=new_policy,inventory=[profile(0)]))
            self.assertNotIn("public",repr(approved[0]))
            self.assertNotIn("synthetic-private-render-key",repr(public)+repr(approved[0]))
        with TemporaryDirectory() as path:
            exported=Path(path)/"export.json"
            self.agent.export(exported)
            raw=exported.read_text()
            self.assertNotIn("synthetic-private-render-key",raw)
            self.assertNotIn("images.example.invalid",raw)
        from studio import agent_cloud
        agent_cloud.forget_secret(self.agent,"renderer","anam")
        self.assertIsNone(provision.settings(request,agent=self.agent))
        with self.agent.store() as db:
            self.assertEqual(account.public(db),dict(policy=None,inventory=[]))


class ProviderSessions(IsolatedAsyncioTestCase):
    async def test_same_captured_key_for_concurrent_connect_and_duration(self):
        entered=[]
        read=[]
        all_open=asyncio.Event()
        class Conversation:
            def __init__(self,client,avatar,media,*,speaker,duration):
                self.avatar,self.duration=avatar,duration
            async def close(self):
                self.duration(self.avatar.session)
        def avatar(*,api_key,persona_config):
            self.assertTrue(api_key.startswith("synthetic-slot-key-"))
            return SimpleNamespace(session="session-"+api_key.rsplit("-",1)[1],key=api_key)
        class Model:
            def __init__(self,**kw): pass
            async def __aenter__(self):return self
            async def __aexit__(self,*args):pass
        def duration(session,*,key,before_send):
            self.assertTrue(before_send())
            read.append((session,key))
            return 5
        async def run(i):
            identity=account.Account("renderer",f"org-{i}",f"synthetic-slot-key-{i}")
            async with agent_anam.connect("synthetic-openai-key",profile(i),account=identity,duration_current=lambda:True) as live:
                entered.append(live.avatar.key)
                if len(entered)==5:
                    all_open.set()
                await all_open.wait()
        with patch("anam.AnamClient",side_effect=avatar),patch("openai.AsyncOpenAI",Model), \
                patch.object(agent_anam,"Conversation",Conversation),patch.object(agent_personas,"duration",side_effect=duration):
            await asyncio.wait_for(asyncio.gather(*(run(i) for i in range(5))),3)
        self.assertEqual(set(read),{(f"session-{i}",f"synthetic-slot-key-{i}") for i in range(5)})
