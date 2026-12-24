"""Studio brokers actor-owned media admission. No provider keys or calls."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
import threading
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_arrival, agent_appearance, cloud_appearance, cloud_operator_live as paired, cloud_voice, cloud_ice, client_turn, org_store, org_voice_access, org_appearance, org_spoken
from tests import test_peer_placement, test_appearance


class ActorLocalCalls(TestCase):
    def setUp(self):
        self.team=t=test_peer_placement.Placement()
        t.setUp()
        self.addCleanup(t.doCleanups)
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
                                           for_sector=Mock(side_effect=AssertionError("No avatar credential in Studio")))
        self.service.pool=object()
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

    def sdp(self):
        config=self.relay_config()
        relay=client_turn.Relay.read({k:v for k,v in config.items() if k!="secret"})
        raw=("v=0\r\no=- 123 1 IN IP4 10.0.0.1\r\ns=-\r\nt=0 0\r\n"
             "a=group:BUNDLE 0 1 2\r\nm=audio 50000 UDP/TLS/RTP/SAVPF 111\r\n"
             "c=IN IP4 8.8.8.8\r\na=candidate:1 1 udp 100 8.8.8.8 50000 typ relay raddr 10.0.0.1 rport 2233\r\n"
             "a=mid:0\r\na=end-of-candidates\r\nm=video 9 UDP/TLS/RTP/SAVPF 96\r\n"
             "c=IN IP4 0.0.0.0\r\na=mid:1\r\na=recvonly\r\na=rtpmap:96 H264/90000\r\n"
             "m=application 9 UDP/DTLS/SCTP webrtc-datachannel\r\nc=IN IP4 0.0.0.0\r\na=mid:2\r\n")
        return client_turn.sanitize(raw,relay)[0]

    def prepared(self,i,*,suffix=""):
        data=self.data(i,suffix=suffix)
        session=int(self.team.now)+3600
        auth=dict(session_end=session,session_scope="b"*64)
        prep=cloud_ice.prepare(self.service,dict(action="prepare",ticket=data["ticket"],member=data["member"]),**auth)
        return dict(data,sdp=self.sdp(),relay=prep["proof"]),auth,prep

    def consent(self,i,**options):
        return agent_arrival.voice(self.agents[i],self.team.exchange,enabled=True,**options)

    def test_ordinary_vault_or_paired_voice_never_admits_an_avatar(self):
        agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)
        self.assertTrue(self.consent(0)["enabled"])
        with patch.object(cloud_voice,"sdk") as direct,patch.object(paired,"private") as relay:
            with self.assertRaises(org_store.Conflict):
                cloud_voice.start(self.service,self.data(0))
            with self.assertRaises(org_store.Conflict):
                cloud_voice.reserve(self.service,self.members[0],self.data(0)["ticket"])
            with patch.dict(os.environ,STUDIO_LIVE_OPERATOR="paired"), \
                    patch.object(paired,"route",return_value="approved-host"), \
                    patch.object(paired,"operator",return_value=agent_arrival.public_key(self.agents[0])):
                agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)
                self.assertTrue(self.consent(0)["enabled"])
                with self.assertRaises(org_store.Conflict):
                    cloud_voice.reserve(self.service,self.members[0],self.data(0)["ticket"])
            direct.assert_not_called()
            relay.assert_not_called()
        self.service.vault.for_sector.assert_not_called()

    def test_five_workers_have_separate_signed_call_admissions(self):
        for i in range(5):
            self.assertTrue(self.consent(i,worker=True)["enabled"])
        barrier=threading.Barrier(5,timeout=10)
        opened=[]
        def ring(key,profile,offer):
            self.assertEqual(key.route,paired.WORKER)
            i=self.members.index(key.actor)
            self.assertEqual(profile["model"],"anam")
            self.assertEqual(profile["audio"]["output"]["voice"],cloud_voice.client_live.media_id(self.media[key.actor]))
            opened.append(key.actor)
            barrier.wait()
            return SimpleNamespace(session=SimpleNamespace(id=f"session-{i}"),
                                   transport=SimpleNamespace(type="webrtc",sdp=self.sdp()))
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())), \
                patch.object(cloud_voice,"_offer",return_value=True), \
                patch.object(paired,"private",side_effect=ring),patch.object(cloud_voice,"sdk") as direct:
            inputs=[self.prepared(i) for i in range(5)]
            with ThreadPoolExecutor(5) as pool:
                replies=list(pool.map(lambda item:cloud_voice.start(self.service,item[0],**item[1]),inputs))
            self.assertEqual(len(replies),5)
            self.assertTrue(all(reply["private_transcript"] for reply in replies))
            with self.assertRaises(org_store.Conflict):
                self.prepared(0,suffix="_second")
            direct.assert_not_called()
        self.assertEqual(set(opened),set(self.members))
        self.service.vault.for_sector.assert_not_called()
        with self.team.db() as db:
            self.assertEqual(dict(db.execute("SELECT actor,remote FROM org_calls WHERE status='live'")),
                             {actor:f"session-{i}" for i,actor in enumerate(self.members)})

    def test_rendered_call_requires_owned_unexpired_relay_preparation(self):
        with patch.dict(os.environ,STUDIO_TURN=json.dumps(self.relay_config())), \
                patch.object(paired,"private") as ring,patch.object(cloud_voice,"sdk") as direct:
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
                patch.object(paired,"private") as ring,patch.object(cloud_voice,"sdk") as direct:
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
                row=db.execute("SELECT used FROM org_turn_preparation WHERE ticket=?",(data["ticket"],)).fetchone()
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
                patch.object(paired,"private") as ring,patch.object(cloud_voice,"sdk") as direct:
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
        ticket=self.data(0)["ticket"]
        actor=self.members[0]
        # A legacy shared conversation remains in storage; the new worker
        # call cannot request it through startup or hidden private lookup.
        with self.team.db() as db:
            org_store.event(db,self.team.now,"owner","message","Old shared chat","old-shared-fixture",peer=actor)
        with patch.object(org_spoken,"history",side_effect=AssertionError("Do not load old shared history")), \
                patch.object(cloud_voice,"_private_view",side_effect=AssertionError("No shared dialogue")):
            config,_=cloud_voice.reserve(self.service,actor,ticket)
        self.assertNotIn("old-shared-fixture",str(config))
        self.assertNotIn("studio_work",{t.get("name") for t in config["delegation"]["responses"]["tools"]})
        cloud_voice.preflight(self.service,ticket,admitted=True)
        cloud_voice.mark_live(self.service,ticket,"own-session")
        forged=dict(id="private",role="user",text="private-spoken-fixture",**{"from":0,"to":500})
        with patch.object(org_spoken,"write",side_effect=AssertionError("No private transcript write")), \
                patch.object(org_spoken,"history",side_effect=AssertionError("No old history lookup")), \
                patch("studio.org_voice_followup.resume",side_effect=AssertionError("No private speech followup")):
            report=cloud_voice.process(self.service,ticket,{"lines":[forged],"seconds":4,
                "responses":[{"id":"receipt","inputs":8,"outputs":2}],
                "tools":[{"name":"studio_work","call_id":"forged-work","arguments":json.dumps({"request":forged["text"]})}]})
            self.assertEqual(report["saved"],0)
            self.assertIn("own worker",str(report["events"]))
            sent=cloud_voice.process(self.service,ticket,{"tools":[{"name":"send_studio_message","call_id":"explicit",
                                      "arguments":json.dumps({"body":"deliberately shared message"})}]})
            self.assertTrue(sent["message_id"])
        with self.team.db() as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=?",(ticket,)).fetchone()
            self.assertTrue(org_voice_access.private_transcript(db,call))
            self.assertEqual(call["live_seconds"],4)
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)
            self.assertFalse(db.execute("SELECT 1 FROM org_notes WHERE body LIKE '%private-spoken-fixture%'").fetchone())
            self.assertFalse(db.execute("SELECT 1 FROM org_events WHERE body LIKE '%private-spoken-fixture%'").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE body='deliberately shared message'").fetchone())
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE body='old-shared-fixture'").fetchone())
        # The original ticket's policy cannot become shared when the actor
        # later changes or withdraws its route, even for receipt settlement.
        agent_arrival.voice(self.agents[0],self.team.exchange,enabled=False)
        self.assertTrue(self.consent(0)["enabled"])
        with self.team.db() as db:
            call=db.execute("SELECT * FROM org_calls WHERE ticket=?",(ticket,)).fetchone()
            self.assertTrue(org_voice_access.private_transcript(db,call))
        self.assertEqual(cloud_voice.process(self.service,ticket,{"lines":[forged]}),
                         dict(saved=0,events=[],leaving=True))
        with self.team.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_spoken").fetchone()[0],0)

    def test_stale_public_environment_never_selects_renderer(self):
        with patch.dict(os.environ,STUDIO_CANONICAL_APPEARANCE="0"):
            with self.team.db() as db:
                self.assertIsNone(org_appearance.persona(db,self.members[0]))
            config,_=cloud_voice.reserve(self.service,self.members[0],self.data(0)["ticket"])
            self.assertNotEqual(config["model"],"anam")
