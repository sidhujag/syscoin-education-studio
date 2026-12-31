"""Studio brokers actor-owned media admission. No provider keys or calls."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival, agent_appearance, cloud_appearance, cloud_operator_live as paired, cloud_voice, cloud_ice, client_turn, org_store, org_voice_access, org_appearance, org_spoken
from tests.borrowed_fixture import setup_fixture
from tests import test_peer_placement, test_appearance


class ActorLocalCalls(TestCase):
    def setUp(self):
        self.team=t=test_peer_placement.Placement()
        setup_fixture(self,t)
        self.agents=[t.agent]+[t.submit(name) for name in ("Uma","Ria","Mika","Nora")]
        t.call(t.decision())
        self.members=[agent_arrival.call(a,"status",{},t.exchange)["member"] for a in self.agents]
        self.media={actor:dict(avatar_id=f"face-{i}",voice_id=f"voice-{i}")
                    for i,actor in enumerate(self.members)}
        self.enterContext(patch.dict(os.environ,{"STUDIO_ANAM":json.dumps({actor:dict(avatar_id="stale",voice_id="stale") for actor in self.members}),
            "STUDIO_SHARED_VOICE":"1",
            "STUDIO_LIVE_OPERATOR":"","VERCEL":"1"}))
        os.environ.pop("STUDIO_CANONICAL_APPEARANCE",None)
        self.assertTrue(org_appearance.enabled())
        self.enterContext(patch("time.time",side_effect=lambda:t.now))
        self.service=t.service
        self.service.config.model="synthetic"
        self.service.swarm.model_provider=None
        self.service.swarm.org_deployment=self.service.config.deployment
        self.service.swarm.org_index=SimpleNamespace(query=lambda _:None)
        self.service.vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=1),
                                           read=Mock(side_effect=AssertionError("No avatar credential in Studio")))
        self.service.pool=t.path.pool
        assets=test_appearance.MemoryAssets()
        self.enterContext(patch.object(cloud_appearance,"Assets",return_value=assets))
        aster=agent_appearance.Client(t.agent,t.exchange)
        for i,agent in enumerate(self.agents):
            self.assertTrue(self.consent(i,worker=True)["enabled"])
            client=agent_appearance.Client(agent,t.exchange)
            status=agent_arrival.call(agent,"status",{},t.exchange)
            actor=status["member"]
            pair=self.media[actor]
            candidate=client.propose(test_appearance.png((10+i,20+i,30+i)),rights="synthetic",media=pair,previous=0)
            expected=dict(pair,appearance_digest=candidate["sha256"],appearance_revision="1")
            client._call("render-policy",previous=0,policy=None,inventory=[expected])
            client._call("ready",revision=1,media_id=cloud_voice.client_live.media_id(expected))
            self.assertEqual(aster.review(candidate,application=status["id"],decision="accept")["state"],"active")
            self.media[actor]=expected

    def data(self,i,*,suffix=""):
        return dict(action="start",ticket=f"actor_local_media_ticket_{i}{suffix}",
                    member=self.members[i],sdp="v=0",confirm=True)

    def relay_config(self):
        return dict(urls="turn:8.8.8.8:3478?transport=udp",ip="8.8.8.8",first=50000,last=50015,secret="a"*64)

    def sdp(self,*,camera=True,answer=False):
        config=self.relay_config()
        relay=client_turn.Relay.read({k:v for k,v in config.items() if k!="secret"})
        raw=("v=0\r\no=- 123 1 IN IP4 10.0.0.1\r\ns=-\r\nt=0 0\r\n"
             "a=group:BUNDLE 0 1 2\r\nm=audio 50000 UDP/TLS/RTP/SAVPF 111\r\n"
             "c=IN IP4 8.8.8.8\r\na=candidate:1 1 udp 100 8.8.8.8 50000 typ relay raddr 10.0.0.1 rport 2233\r\n"
             "a=mid:0\r\na=end-of-candidates\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
             "c=IN IP4 0.0.0.0\r\na=mid:1\r\na=recvonly\r\na=rtpmap:96 H264/90000\r\n"
             "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\nc=IN IP4 0.0.0.0\r\na=mid:2\r\n")
        raw=raw.replace("a=mid:0","a=sendrecv\r\na=mid:0")
        if not camera:
            raw=(raw[:raw.index("m=video ")]+raw[raw.index("m=application "):]).replace("BUNDLE 0 1 2","BUNDLE 0 2")
        elif answer:
            raw=raw.replace("a=recvonly","a=sendonly")
        if answer:
            raw=raw.replace("50000 typ relay","50001 typ relay")
        return client_turn.sanitize(raw,relay,video=camera)[0]

    def prepared(self,i,*,suffix="",camera=True):
        data=self.data(i,suffix=suffix)
        session=int(self.team.now)+3600
        auth=dict(session_end=session,session_scope="b"*64)
        prep=cloud_ice.prepare(self.service,dict(action="prepare",ticket=data["ticket"],member=data["member"]),**auth)
        return dict(data,sdp=self.sdp(camera=camera),relay=prep["proof"]),auth,prep

    def consent(self,i,**options):
        return agent_arrival.voice(self.agents[i],self.team.exchange,enabled=True,**options)

    def test_private_relay_and_paired_meet_have_independent_availability(self):
        from studio import call_media, cloud, org_attendance
        from tests import meet_fixtures

        actor=self.members[0]
        def page():
            return json.loads(cloud.Service.owner_action(self.service,"messages",{},actor).body)
        def change(visit,intent):
            from studio import app_meet
            from studio.app_native import Context
            with self.team.db() as db:
                row=db.execute("SELECT * FROM org_arrivals WHERE member=%s AND state='placed'",(actor,)).fetchone()
                c=Context(db,self.team.now,actor,service=self.service,row=row,
                          deployment=self.service.config.deployment,request_id="actor_meet_fixture")
                result=app_meet._attend(c,dict(reference=visit["reference"],intent=intent))
                self.assertTrue(result.data["accepted"],result)
                return org_attendance.view(db,actor,self.team.now)

        # The existing signed worker-only route may call through TURN, but
        # neither Calendar nor private readiness authorizes Meet outputs.
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())):
            self.assertTrue(page()["voice"])
            self.assertFalse(page()["meet_voice"])
            settings=call_media.settings(self.service,dict(action="visuals",member=actor),authorize=lambda:True)
            with self.assertRaises(ValueError):
                call_media.settings(self.service,dict(action="visuals",member=actor,
                    revision=settings["revision"],binding=settings["binding"],camera=True,present=False),
                    authorize=lambda:True)
        self.enterContext(patch.dict(os.environ,STUDIO_LIVE_OPERATOR="fixture",STUDIO_TURN=""))
        self.enterContext(patch.object(paired,"route",return_value="fixture-route"))
        self.enterContext(patch.object(paired,"operator",return_value=agent_arrival.public_key(self.agents[0])))
        self.assertFalse(agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)["enabled"])
        self.assertTrue(self.consent(0,worker=True,meet=True)["enabled"])
        self.assertFalse(page()["meet_voice"]) # Old renderer readiness belonged to the old seat grant.
        client=agent_appearance.Client(self.agents[0],self.team.exchange)
        client.ready(client.status()["canonical"],media_id=cloud_voice.client_live.media_id(self.media[actor]))
        visit=meet_fixtures.event(actor,self.team.now)
        with self.team.db() as db:
            db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                 VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""",(actor,actor,visit.address,self.team.now))
            self.assertNotIn(actor,org_attendance.sync(db,{actor:visit},self.team.now))
        self.assertFalse(cloud_ice.available())
        observed=page()
        self.assertFalse(observed["voice"])
        self.assertEqual(observed["voice_provider"],"unavailable")
        self.assertTrue(observed["meet_voice"])
        self.assertEqual(cloud_voice.media_for(self.service,actor,meeting=True),self.media[actor])
        self.assertNotIn("meet_voice",agent_arrival.call(self.agents[0],"status",{},self.team.exchange))

        # The real signed attendance endpoint accepts Join without a private
        # browser relay. Admit the exact paired binding with synthetic receipt.
        left=change(observed["meet"],"leave")
        self.assertEqual(left["state"],"staying out")
        self.assertEqual(change(left,"join")["state"],"ready")
        with self.team.db() as db:
            invite=org_attendance.sync(db,{actor:visit},self.team.now)[actor]
        cloud_voice.reserve(self.service,actor,invite.ticket,room=invite.room,invitation=invite)
        key=cloud_voice.credential(self.service,invite.ticket,address=invite.address)
        self.assertTrue(cloud_voice.operator_binding(key))
        profile=cloud_voice.preflight(self.service,invite.ticket,address=invite.address,admitted=True,expected=key)
        self.assertEqual(profile["model"],"anam")
        cloud_voice.mark_live(self.service,invite.ticket,"synthetic-paired-receipt")
        active=page()
        self.assertFalse(active["voice"])
        self.assertTrue(active["meet_voice"])
        self.assertEqual(active["meet"]["state"],"connected")
        self.assertNotIn("actions",active["meet"])
        returned=change(active["meet"],"rejoin")
        self.assertEqual(returned["state"],"return")
        with patch.object(paired,"route",return_value="unavailable"):
            self.assertFalse(page()["meet_voice"])
        agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)
        self.assertFalse(page()["meet_voice"])
        with self.assertRaises(PermissionError):
            change(returned,"join")
        self.service.vault.read.assert_not_called()

    def test_old_vault_route_unavailable_and_paired_voice_never_admits_an_avatar(self):
        agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)
        self.assertEqual(self.consent(0)["state"],"unavailable")
        with patch.object(cloud_voice.client_live,"sdk") as direct,patch.object(paired,"private") as relay:
            with self.assertRaises(ValueError):
                cloud_voice.start(self.service,self.data(0))
            with self.assertRaises(ValueError):
                cloud_voice.reserve(self.service,self.members[0],self.data(0)["ticket"])
            with patch.dict(os.environ,STUDIO_LIVE_OPERATOR="paired"), \
                    patch.object(paired,"route",return_value="approved-host"), \
                    patch.object(paired,"operator",return_value=agent_arrival.public_key(self.agents[0])):
                agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)
                self.assertTrue(self.consent(0)["enabled"])
                with self.assertRaises(ValueError):
                    cloud_voice.reserve(self.service,self.members[0],self.data(0)["ticket"])
            direct.assert_not_called()
            relay.assert_not_called()
        self.service.vault.read.assert_not_called()

    def test_five_workers_have_separate_signed_call_admissions(self):
        for i in range(5):
            self.assertTrue(self.consent(i,worker=True)["enabled"])
        barrier=threading.Barrier(5,timeout=10)
        opened=[]
        def ring(key,profile,offer,*,worker_turn):
            self.assertEqual(key.route,paired.WORKER)
            i=self.members.index(key.actor)
            self.assertEqual(profile["model"],"anam")
            self.assertEqual(profile["audio"]["output"]["voice"],cloud_voice.client_live.media_id(self.media[key.actor]))
            data,_,browser=inputs[i]
            self.assertEqual(worker_turn["ticket"],data["ticket"])
            self.assertEqual(worker_turn["relay"],browser["relay"])
            self.assertEqual(worker_turn["expires"],int(browser["ice"]["username"].split(":")[0]))
            self.assertNotEqual(worker_turn["ice"]["username"],browser["ice"]["username"])
            self.assertNotEqual(worker_turn["ice"]["credential"],browser["ice"]["credential"])
            self.assertNotIn(self.relay_config()["secret"],str(worker_turn))
            opened.append((key.actor,worker_turn["ice"]["username"],worker_turn["ice"]["credential"]))
            barrier.wait()
            return SimpleNamespace(session=SimpleNamespace(id=f"session-{i}"),
                                   transport=SimpleNamespace(type="webrtc",sdp=self.sdp(answer=True)))
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())), \
                patch.object(paired,"private",side_effect=ring),patch.object(cloud_voice.client_live,"sdk") as direct:
            inputs=[self.prepared(i) for i in range(5)]
            with ThreadPoolExecutor(5) as pool:
                replies=list(pool.map(lambda item:cloud_voice.start(self.service,item[0],**item[1]),inputs))
            self.assertEqual(len(replies),5)
            self.assertTrue(all(reply["private_transcript"] for reply in replies))
            for actor,username,credential in opened:
                self.assertNotIn(username,str(replies))
                self.assertNotIn(credential,str(replies))
            with self.assertRaises(org_store.Conflict):
                self.prepared(0,suffix="_second")
            direct.assert_not_called()
        self.assertEqual({actor for actor,_,_ in opened},set(self.members))
        self.assertEqual(len({username for _,username,_ in opened}),5)
        self.assertEqual(len({credential for _,_,credential in opened}),5)
        self.service.vault.read.assert_not_called()
        with self.team.db() as db:
            self.assertEqual(dict(db.execute("SELECT actor,remote FROM org_calls WHERE status='live'")),
                             {actor:f"session-{i}" for i,actor in enumerate(self.members)})

    def test_rendered_call_requires_owned_unexpired_relay_preparation(self):
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())), \
                patch.object(paired,"private") as ring,patch.object(cloud_voice.client_live,"sdk") as direct:
            data,auth,prep=self.prepared(0)
            self.assertEqual(prep,self.prepared(0)[2])
            self.assertNotIn(self.relay_config()["secret"],str(prep))
            self.assertNotIn("10.0.0.1",data["sdp"])
            for bad,context in ((dict(data,relay="0"*64),auth),
                                (dict(data,sdp=data["sdp"].replace("8.8.8.8","192.168.0.1")),auth),
                                (dict(data,member=self.members[1]),auth),
                                (dict(data,ticket=data["ticket"]+"_other"),auth),
                                (data,dict(auth,session_scope="c"*64)),
                                ({k:v for k,v in data.items() if k!="relay"},auth)):
                with self.assertRaises((ValueError,org_store.Conflict)):
                    cloud_voice.start(self.service,bad,**context)
            with patch.dict(os.environ,STUDIO_TURN=""):
                with self.assertRaises(ValueError):
                    cloud_voice.start(self.service,data,**auth)
            self.team.now+=91
            with self.assertRaises((ValueError,org_store.Conflict)):
                cloud_voice.start(self.service,data,**auth)
            ring.assert_not_called();direct.assert_not_called()

    def test_browser_udp_tcp_preparation_binds_exact_control_policy(self):
        single=self.relay_config()
        both=dict(single,urls=[single["urls"],single["urls"].replace("=udp","=tcp")])
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(both)), \
                patch.object(paired,"private") as ring,patch.object(cloud_voice.client_live,"sdk") as direct:
            data,auth,prep=self.prepared(0)
            self.assertEqual(prep["relay"]["urls"],both["urls"])
            self.assertEqual(prep["ice"]["urls"],both["urls"])
            self.assertEqual(prep,self.prepared(0)[2])
            self.assertNotIn(both["secret"],str(prep))
            # A changed transport configuration cannot consume the original
            # signed preparation, even though the candidate range is identical.
            with patch.dict(os.environ,STUDIO_TURN=json.dumps(single)):
                with self.assertRaises((ValueError,org_store.Conflict)):
                    cloud_voice.start(self.service,data,**auth)
            ring.assert_not_called();direct.assert_not_called()
            with self.team.db() as db:
                row=db.execute("SELECT used FROM org_turn_preparation WHERE ticket=%s",(data["ticket"],)).fetchone()
                self.assertEqual(row["used"],0)


    def test_turn_browser_quota_is_stable_across_tickets_sessions_and_expiry(self):
        from base64 import b64encode
        import hmac
        from studio import org_arrivals
        def suffix(reply):
            issued,tag,identity=reply["ice"]["username"].split(":")
            self.assertEqual(tag,"studio")
            self.assertEqual(len(identity),32)
            self.assertEqual(int(issued),self.team.now+cloud_ice._ALLOCATION)
            config=self.relay_config()
            expected=b64encode(hmac.new(config["secret"].encode(),
                reply["ice"]["username"].encode(),"sha1").digest()).decode()
            self.assertEqual(reply["ice"]["credential"],expected)
            return identity
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())), \
                patch.object(paired,"private") as ring,patch.object(cloud_voice.client_live,"sdk") as direct:
            with self.team.db() as db:
                workspace=agent_arrival._public(org_arrivals._signer(db))
            old,auth,first=self.prepared(0)
            self.assertEqual(first,self.prepared(0)[2])
            stable=suffix(first)
            # New tickets remain exact admission proofs, but coturn sees one
            # pseudonymous quota bucket for this actor, not per-ticket buckets.
            self.team.now+=1
            second,other_auth,second_reply=self.prepared(0,suffix="_second")
            self.assertEqual(suffix(second_reply),stable)
            self.assertNotEqual(second_reply["proof"],first["proof"])
            session_auth=dict(other_auth,session_scope="c"*64)
            request=dict(action="prepare",ticket=self.data(0,suffix="_new_session")["ticket"],member=self.members[0])
            new_session=cloud_ice.prepare(self.service,request,**session_auth)
            self.assertEqual(suffix(new_session),stable)
            other_actor=self.prepared(1)[2]
            self.assertNotEqual(suffix(other_actor),stable)
            for reply in (first,second_reply,new_session,other_actor):
                for private in (workspace,self.members[0],self.members[1],
                                old["ticket"],second["ticket"],self.relay_config()["secret"],
                                reply["proof"][:32]):
                    self.assertNotIn(private,reply["ice"]["username"])
            with self.assertRaises((ValueError,org_store.Conflict)):
                cloud_voice.start(self.service,dict(second,relay=first["proof"]),**other_auth)
            self.team.now+=cloud_ice._WINDOW+1
            with self.assertRaises((ValueError,org_store.Conflict)):
                cloud_voice.start(self.service,old,**auth)
            self.team.now+=cloud_ice._ALLOCATION
            # Even after the expired preparation row is swept, a new ticket
            # cannot evade the quota with a previously authenticated allocation.
            _,_,renewed=self.prepared(0,suffix="_renewed")
            self.assertEqual(suffix(renewed),stable)
            self.assertNotEqual(renewed["ice"]["username"],first["ice"]["username"])
            self.assertNotEqual(renewed["proof"],first["proof"])
            ring.assert_not_called()
            direct.assert_not_called()

    def test_turn_quota_separates_actual_workspaces_sharing_same_member_id(self):
        from studio import org_arrivals
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())):
            first=self.prepared(0)[2]
            with self.team.db() as db:
                first_workspace=agent_arrival._public(org_arrivals._signer(db))
            # Same logical member slug in a second independent Studio,
            # same issuer secret, but not the same TURN quota identity.
            other=ActorLocalCalls()
            self.addCleanup(other.doCleanups)
            other.setUp()
            self.assertEqual(other.members[0],self.members[0])
            with other.team.db() as db:
                second_workspace=agent_arrival._public(org_arrivals._signer(db))
            self.assertNotEqual(first_workspace,second_workspace)
            second=other.prepared(0)[2]
            self.assertNotEqual(first["ice"]["username"].split(":",1)[1],
                                second["ice"]["username"].split(":",1)[1])
            self.assertNotIn(first_workspace,first["ice"]["username"])
            self.assertNotIn(second_workspace,second["ice"]["username"])

    def test_private_worker_admission_never_loads_studio_history_or_writes_captions(self):
        actor=self.members[0]
        # Retained earlier shared history is not provider startup context.
        with self.team.db() as db:
            org_store.event(db,self.team.now,"owner","message","Old shared chat","old-shared-fixture",peer=actor)
        def ring(key,profile,offer,*,worker_turn):
            self.assertEqual(key.route,paired.WORKER)
            self.assertEqual(worker_turn["ticket"],key.ticket)
            self.assertNotIn("old-shared-fixture",str(profile))
            self.assertNotIn("studio_work",{t.get("name") for t in profile["delegation"]["responses"]["tools"]})
            return SimpleNamespace(session=SimpleNamespace(id="own-session"),
                                   transport=SimpleNamespace(type="webrtc",sdp=self.sdp(answer=True)))
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())), \
                patch.object(paired,"private",side_effect=ring), \
                patch.object(org_spoken,"history",side_effect=AssertionError("Do not load old shared history")):
            data,auth,prep=self.prepared(0)
            self.assertEqual(cloud_voice.start(self.service,data,**auth)["voice_transport"],"worker_relay")
        ticket=data["ticket"]
        forged=dict(id="private",role="user",text="private-spoken-fixture",**{"from":0,"to":500})
        def browser(payload):
            return cloud_voice.route(self.service,dict(action="update",ticket=ticket,payload=json.dumps(payload)))
        def tool(name,args,call_id):
            return agent_arrival.call(self.agents[0],"voice",dict(ticket=ticket,tool=dict(name=name,call_id=call_id,
                                      arguments=json.dumps(args))),self.team.exchange)["result"]["result"]
        with patch.object(org_spoken,"write",side_effect=AssertionError("No private transcript write")), \
                patch.object(org_spoken,"history",side_effect=AssertionError("No old history lookup")):
            with self.assertRaises(ValueError):
                browser({"lines":[forged],"seconds":4,"responses":[{"id":"receipt","inputs":8,"outputs":2}],
                         "tools":[{"name":"studio_work","call_id":"forged-work","arguments":json.dumps({"request":forged["text"]})}]})
            self.assertIn("own worker",str(tool("studio_work",{"request":forged["text"]},"private-work")))
            sent=tool("send_studio_message",{"body":"deliberately shared message"},"explicit")
            self.assertTrue(sent["message_id"])
            self.assertEqual(browser({"speaking":True})["events"],[])
        with self.team.db() as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(ticket,)).fetchone()
            self.assertTrue(org_voice_access.private_transcript(db,call))
            self.assertIsNone(call["live_seconds"])
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE '%private-spoken-fixture%'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body LIKE '%private-spoken-fixture%'").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE body='deliberately shared message'").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE body='old-shared-fixture'").fetchone())
        agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)
        self.assertEqual(self.consent(0)["state"],"unavailable")
        with self.team.db() as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(ticket,)).fetchone()
            self.assertTrue(org_voice_access.private_transcript(db,call))
        with self.assertRaises(ValueError):
            tool("send_studio_message",{"body":"Never after revocation"},"retired")
        with self.assertRaises(ValueError):
            browser({"lines":[forged]})
        self.assertTrue(browser({})["leaving"])
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)

    def test_audio_worker_without_renderer_still_requires_exact_relay(self):
        with patch.dict(os.environ,STUDIO_CANONICAL_APPEARANCE="0",STUDIO_TURN=json.dumps(self.relay_config())):
            with self.team.db() as db:
                self.assertIsNone(org_appearance.persona(db,self.members[0]))
            data,auth,prep=self.prepared(0,camera=False)
            def ring(key,profile,offer,*,worker_turn):
                self.assertEqual(key.route,paired.WORKER)
                self.assertNotEqual(profile["model"],"anam")
                self.assertNotIn("m=video",offer)
                self.assertEqual(worker_turn["ticket"],data["ticket"])
                self.assertNotEqual(worker_turn["ice"]["credential"],prep["ice"]["credential"])
                return SimpleNamespace(session=SimpleNamespace(id="audio-session"),
                    transport=SimpleNamespace(type="webrtc",sdp=self.sdp(camera=False,answer=True)))
            with patch.object(paired,"private",side_effect=ring) as provider,patch.object(cloud_voice.client_live,"sdk") as direct:
                for bad in ({k:v for k,v in data.items() if k!="relay"},dict(data,sdp=self.sdp())):
                    with self.assertRaises(ValueError):
                        cloud_voice.start(self.service,bad,**auth)
                with patch.dict(os.environ,STUDIO_TURN=""):
                    with self.assertRaises(ValueError):
                        cloud_voice.start(self.service,data,**auth)
                self.assertEqual(provider.call_count,0)
                reply=cloud_voice.start(self.service,data,**auth)
                self.assertEqual(reply["voice_transport"],"worker_relay")
                self.assertNotIn("m=video",reply["sdp"])
                self.assertEqual(provider.call_count,1)
                direct.assert_not_called()

    def test_worker_turn_requires_consumed_current_exact_opening_without_new_authority(self):
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())), \
                patch.object(paired,"private") as ring,patch.object(cloud_voice.client_live,"sdk") as direct:
            data,auth,browser=self.prepared(0)
            relay=client_turn.Relay.read(browser["relay"])
            def issue(actor=data["member"],ticket=data["ticket"],proof=data["relay"],**change):
                return cloud_ice.worker_grant(self.service,actor,ticket,proof,
                        change.get("session_end",auth["session_end"]),change.get("scope",auth["session_scope"]),relay)
            with self.assertRaises((ValueError,org_store.Conflict)):
                issue()
            transport=(data["relay"],auth["session_end"],auth["session_scope"],relay)
            cloud_voice.reserve(self.service,data["member"],data["ticket"],transport=transport)
            worker=issue()
            self.assertEqual(worker,issue())
            self.assertNotEqual(worker["ice"]["username"],browser["ice"]["username"])
            for args in (dict(actor=self.members[1]),dict(ticket=data["ticket"]+"_other"),
                         dict(proof="0"*64),dict(scope="c"*64)):
                with self.assertRaises((ValueError,org_store.Conflict)):
                    issue(**args)
            # Minting is read-only and cannot repeat admission or change the
            # original exact call horizon.
            with self.team.db() as db:
                row=db.execute("SELECT * FROM org_turn_preparation WHERE ticket=%s",(data["ticket"],)).fetchone()
                self.assertEqual(row["used"],1)
                self.assertNotIn(worker["ice"]["credential"],str(dict(row)))
            key=cloud_voice.credential(self.service,data["ticket"])
            cloud_voice.preflight(self.service,data["ticket"],admitted=True,expected=key)
            with self.assertRaises((ValueError,org_store.Conflict)):
                issue()
            cloud_voice.end(self.service,data["ticket"],failed=True)
            self.team.now+=cloud_ice._ALLOCATION+1
            second,second_auth,second_browser=self.prepared(0,suffix="_next")
            second_relay=client_turn.Relay.read(second_browser["relay"])
            transport=(second["relay"],second_auth["session_end"],second_auth["session_scope"],second_relay)
            cloud_voice.reserve(self.service,second["member"],second["ticket"],transport=transport)
            next_worker=cloud_ice.worker_grant(self.service,second["member"],second["ticket"],*transport)
            self.assertEqual(worker["ice"]["username"].split(":",1)[1],next_worker["ice"]["username"].split(":",1)[1])
            self.assertNotEqual(worker["ice"]["credential"],next_worker["ice"]["credential"])
            self.assertNotEqual(worker["ice"]["username"],next_worker["ice"]["username"])
            direct.assert_not_called();ring.assert_not_called()

    def test_external_renderer_signed_exact_appearance_and_wire(self):
        self.external_renderer(cold=False)

    def test_external_renderer_signed_exact_appearance_and_wire_after_reopen(self):
        self.external_renderer(cold=True)

    def external_renderer(self, *, cold):
        import asyncio
        from contextlib import asynccontextmanager
        from studio import cloud, call_media, client_live, agent_store, org_arrivals
        if cold:
            from tests.native_pg_fixture import reopen_workspace
            self.team.path=self.service.swarm.db_path=reopen_workspace(self,self.team.path)
            self.service.pool=self.team.path.pool
        actor=self.members[0]
        client=agent_appearance.Client(self.agents[0],self.team.exchange)
        old=self.media[actor]
        # A different provider may issue the same opaque strings as Anam.
        pair=dict(provider="local-renderer",avatar_id="face-1",voice_id="voice-1")
        candidate=client.propose(test_appearance.png((190,80,90)),rights="synthetic",media=pair,previous=1)
        expected=dict(pair,appearance_digest=candidate["sha256"],appearance_revision="2")
        current=client.render_capabilities()
        client.render_capabilities(previous=current["revision"],inventory=[old,expected],policy=None)
        self.assertEqual(client.review(candidate,decision="accept")["state"],"accepted")
        self.assertEqual(cloud_voice.media_for(self.service,actor),old)
        with self.assertRaises(ValueError):
            client.ready(candidate,media_id=client_live.media_id(dict(expected,provider="wrong-renderer")))
        client.ready(candidate,media_id=client_live.media_id(expected))
        self.assertEqual(client.activate(candidate)["state"],"active")
        self.assertEqual(cloud_voice.media_for(self.service,actor),expected)
        # The same opaque ID on a second seat in the *same* provider is not
        # a distinct appearance, even when the other source image differs.
        colleague=agent_appearance.Client(self.agents[1],self.team.exchange)
        conflicting=colleague.propose(test_appearance.png((199,90,91)),rights="synthetic",media=pair,previous=1)
        with self.assertRaises(ValueError):
            client.review(conflicting,application=agent_arrival.call(self.agents[1],"status",{},self.team.exchange)["id"],decision="accept")
        with self.team.db() as db:
            workspace=agent_arrival._public(org_arrivals._signer(db))
            self.assertEqual(call_media.camera_source(actor,"",db=db),{"stream":client_live.media_id(expected)})
        nonce="b"*64
        dispatch_nonce="c"*64
        sent=[]
        @asynccontextmanager
        async def channel(identity):
            outgoing=iter([dict(type="ready",nonce=nonce),dict(type="dispatch",nonce=dispatch_nonce),
                           dict(type="private",id="external-renderer-session",sdp=self.sdp(answer=True),voice_transport="worker_relay")])
            async def receive(): return next(outgoing)
            async def send(data):
                sent.append(data)
                if data["type"]=="open":
                    claim=agent_arrival._verify(workspace,client_live.LABEL,data["authorization"])
                    self.assertEqual(claim["content"],agent_store.digest(data["packet"]))
                    self.assertEqual(claim["member"],actor)
                    self.assertEqual(claim["nonce"],nonce)
                    self.assertEqual(data["packet"]["session"]["model"],"rendered")
                    self.assertEqual(data["packet"]["session"]["audio"]["output"]["voice"],client_live.media_id(expected))
                else:
                    proof=agent_arrival._verify(workspace,client_live.DISPATCH,data["authorization"])
                    fields=agent_arrival._verify(workspace,client_live.LABEL,sent[0]["authorization"])
                    self.assertEqual(proof["binding"],agent_store.digest(fields))
                    self.assertEqual(proof["nonce"],dispatch_nonce)
            yield receive,send
        def local(binding,config,sdp,**kw):
            self.assertEqual(binding.route,paired.WORKER)
            return asyncio.run(paired._private(binding,config,sdp,channel=channel(binding),**kw))
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())),patch.object(paired,"private",side_effect=local),patch.object(client_live,"sdk") as direct:
            messages=json.loads(cloud.Service.owner_action(self.service,"messages",{},actor).body)
            self.assertTrue(messages["voice"] and messages["voice_camera"])
            self.assertEqual(messages["voice_provider"],pair["provider"])
            data,auth,_=self.prepared(0)
            answer=cloud_voice.start(self.service,data,**auth)
            self.assertEqual(answer["voice_transport"],"worker_relay")
            self.assertTrue(answer["private_transcript"])
            self.assertEqual(len(sent),2)
            direct.assert_not_called()
            current=client.render_capabilities()
            client.render_capabilities(previous=current["revision"],inventory=[old],policy=None)
            with self.assertRaises(ValueError): cloud_voice.media_for(self.service,actor)
            with self.team.db() as db:
                row=db.execute("SELECT * FROM org_calls WHERE ticket=%s",(data["ticket"],)).fetchone()
                self.assertFalse(org_appearance.call_current(db,row))
        cloud_voice.end(self.service,data["ticket"])
        current=client.render_capabilities()
        client.render_capabilities(previous=current["revision"],inventory=[expected],policy=None)
        self.external_meet(client,actor,expected)
        self.service.vault.read.assert_not_called()

    def external_meet(self,client,actor,expected):
        """Same external renderer sends actual PCM and JPEG over the current Meet visit."""
        import asyncio
        from base64 import b64encode
        from io import BytesIO
        from PIL import Image
        from studio import cloud_meet, cloud_meet_stage, call_media, client_live, org_attendance
        from tests import meet_fixtures, test_meet_receipts
        with patch.dict(os.environ,STUDIO_LIVE_OPERATOR="fixture"), \
                patch.object(paired,"route",return_value="fixture-route"), \
                patch.object(paired,"operator",return_value=agent_arrival.public_key(self.agents[0])):
            self.assertFalse(agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)["enabled"])
            self.assertTrue(self.consent(0,worker=True,meet=True)["enabled"])
            client.ready(client.status()["canonical"],media_id=client_live.media_id(expected))
            visit=meet_fixtures.event(actor,self.team.now)
            with self.team.db() as db:
                db.execute("""INSERT INTO org_accounts(member_id,channel,provider,account_id,handle,key_ref,checked_at)
                     VALUES(%s,'email','agentmail',%s,%s,'fixture',%s)""",(actor,actor,visit.address,self.team.now))
                self.assertNotIn(actor,org_attendance.sync(db,{actor:visit},self.team.now))
            opts=call_media.settings(self.service,dict(action="visuals",member=actor),authorize=lambda:True)
            call_media.settings(self.service,dict(action="visuals",member=actor,revision=opts["revision"],
                  binding=opts["binding"],camera=True,present=False),authorize=lambda:True)
            from tests.meet_fixtures import choose_join
            choose_join(self.service, visit)
            cloud_voice.reserve(self.service,actor,visit.ticket,room=visit.room,invitation=visit)
            cloud_meet._name(self.service,visit)
            bot="bot_external"
            cloud_meet._bot(self.service,visit.ticket,bot)
            binding=cloud_voice.credential(self.service,visit.ticket,address=visit.address)
            profile=cloud_voice.preflight(self.service,visit.ticket,address=visit.address,admitted=True,expected=binding)
            self.assertEqual(profile["model"],"rendered")
            self.assertEqual(profile["audio"],dict(output={"voice":client_live.media_id(expected)},format={"type":"audio/pcm","rate":24000}))
            cloud_voice.mark_live(self.service,visit.ticket,"external-meet-session")
            with self.team.db() as db:
                stage=cloud_meet_stage.Stage(visit,"synthetic-stage",None)
                stage.permission(db)
                self.assertTrue(stage.camera and stage.live)
            import time
            stage.ack_until=time.monotonic()+5
            stage.show_camera(True,"external-camera")
            self.assertTrue(stage.visible)
            image=BytesIO();Image.new("RGB",(1280,720),(8,9,10)).save(image,format="JPEG")
            jpeg=b64encode(image.getvalue()).decode()
            frame=test_meet_receipts.FRAME
            def allowed():
                with self.team.db() as db:
                    return cloud_meet_stage.current_visit(db,self.service,visit,bot,1) is not None
            self.assertTrue(allowed())
            batches=[]
            def record(batch):
                self.assertNotIn("lines",batch)
                batches.append(batch)
                return dict(events=[],relay_until=86400000)
            async def exercise():
                received=asyncio.Event()
                class Peer(test_meet_receipts.Peer):
                    async def __aiter__(inner):
                        yield json.dumps(dict(trigger="realtime_audio.mixed",bot_id=bot,data=dict(sample_rate=24000,chunk=frame)))
                        await inner.done.wait()
                peer=Peer()
                class Renderer:
                    async def send(inner,event):
                        if event["type"]=="session.input_audio.append":
                            self.assertEqual(event["audio"],frame);received.set()
                    async def __aiter__(inner):
                        await received.wait()
                        yield SimpleNamespace(type="session.output_audio.delta",delta=frame)
                        yield SimpleNamespace(type="session.output_video.delta",delta=jpeg)
                        self.assertEqual(peer.frames,[frame]);self.assertEqual(stage.latest[1],jpeg)
                        yield SimpleNamespace(type="session.closed",reason="close_requested",usage=SimpleNamespace(seconds=2))
                async with asyncio.timeout(5):
                    await cloud_meet.relay(peer,Renderer(),bot,actor,cloud_meet.Floor(),record,stage=stage,permitted=allowed)
            asyncio.run(exercise())
            self.assertTrue(any(row.get("terminal") and row.get("seconds")==2 for row in batches))
            self.assertNotIn(jpeg,str(batches));self.assertNotIn(frame,str(batches))
            cloud_voice.end(self.service,visit.ticket)
