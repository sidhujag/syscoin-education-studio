"""Exact signed appearance + paying-host Anam protocol, all mocked and offline."""
from hashlib import sha256
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_anam_provision as provision, agent_arrival, agent_models, org_appearance, org_voice_access
from studio import cloud_voice, client_live, cloud_avatar
from tests import test_appearance

KEY="synthetic-local-anam-key"
HOST="images.anam.example"
ID="071b0286-4cce-4808-bee2-e642f1062de3"
ORG="test-organization"


class Wire:
    def __init__(self,raw,*,first="created",source=None):
        self.raw=raw
        self.source=source or raw
        self.first=first
        self.posts=[]
        self.reads=[]
        self.name=""
        self.source_host=HOST

    def row(self):
        return dict(id=ID,displayName=self.name,createdByOrganizationId=ORG,
                    availableVersions=["cara-4.1-express"],activeVersion="cara-4.1-express",
                    sourceImageUrl="https://"+self.source_host+"/source.png?signature=synthetic",
                    landscapeImageUrl="https://"+HOST+"/landscape.png")

    def make(self,status,body,mime="application/json"):
        import httpx2 as httpx
        raw=json.dumps(body).encode() if mime=="application/json" else body
        return httpx.Response(status,headers={"Content-Type":mime},
                              stream=httpx.ByteStream(raw))

    def send(self,request):
        import httpx2 as httpx
        if request.method=="POST":
            self.posts.append(request)
            assert str(request.url)=="https://api.anam.ai/v1/avatars"
            assert request.headers["Authorization"]=="Bearer "+KEY
            body=request.read()
            assert self.raw in body and b'name="imageProcessing"\r\n\r\npreserve' in body
            assert b'name="avatarModel"\r\n\r\ncara-4.1-express' in body
            assert b'name="imageUrl"' not in body and b'widerPercent' not in body
            import re
            self.name=re.search(rb'name="displayName"\r\n\r\n(Studio-[0-9a-f]+)',body).group(1).decode()
            first,self.first=self.first,"created"
            if first=="lost":
                raise httpx.ReadTimeout("synthetic lost")
            if first=="busy":
                return self.make(429,{"code":"CREATION_BUSY"})
            if first=="other429":
                return self.make(429,{"code":"RATE_LIMIT"})
            return self.make(201,self.row())
        self.reads.append(request)
        if request.url.host=="api.anam.ai":
            assert request.headers["Authorization"]=="Bearer "+KEY
            if request.url.path=="/v1/avatars":
                return self.make(200,dict(data=[self.row()] if self.name else [],
                                     meta=dict(currentPage=1,lastPage=1)))
            assert request.url.path=="/v1/avatars/"+ID
            return self.make(200,self.row())
        assert request.url.host==HOST and "Authorization" not in request.headers
        return self.make(200,self.source,"image/png")

    def factory(self,**kwargs):
        import httpx2 as httpx
        return httpx.Client(transport=httpx.MockTransport(self.send),**kwargs)


class Provision(TestCase):
    def setUp(self):
        self.f=f=test_appearance.Appearance()
        f.setUp()
        self.addCleanup(f.doCleanups)
        self.member=f.place()
        self.grant=dict(id="avatar-payer",operator=agent_arrival.public_key(f.team.agent),
            organization=ORG,scope="shared",voices=["voice-approved"],models=["cara-4.1-express"],limit=2,expires=f.team.now+3600)
        self.enterContext(patch.dict(os.environ,{"STUDIO_ANAM_CREATION_GRANTS":json.dumps([self.grant]),
            "STUDIO_ANAM_RENDER_ORG":ORG,"ANAM_API_KEY":KEY,"AGENT_ANAM_CREATION":json.dumps([{"policy":self.grant,"key_sha256":sha256(KEY.encode()).hexdigest(),"source_hosts":[HOST]}]),
            "STUDIO_ANAM":"","AGENT_ANAM":"","STUDIO_APPEARANCE_MEDIA":""}))
        self.wire=Wire(f.first)

    def proposal(self):
        return self.f.client.propose(self.f.first,rights="synthetic",previous=0)

    def review(self):
        candidate=self.proposal()
        offered=next(r for r in self.f.aster.opportunities() if r["application"]==self.f.application)
        self.assertEqual(len(offered["render_options"]),1)
        result=self.f.aster.review(candidate,application=self.f.application,decision="accept",
                                   renderer=offered["render_options"][0])
        self.assertEqual(result["state"],"accepted")
        self.assertEqual(result["render"]["state"],"requested")
        self.assertIsNone(self.f.client.status()["canonical"])
        return result

    def advance(self,**kwargs):
        candidate=self.f.client.status()["candidate"]
        return provision.advance(self.f.aster,candidate,application=self.f.application,
                                 factory=self.wire.factory,**kwargs)

    def test_paired_host_does_not_authorize_shared_renderer_without_explicit_seat(self):
        from studio import cloud_operator_live as paired
        s=self.f.team.service
        s.config.model="synthetic"
        with patch.dict(os.environ,STUDIO_SHARED_VOICE="1",STUDIO_SHARED_VOICE_PAYER="1",STUDIO_LIVE_OPERATOR="paired",
                        VERCEL_DEPLOYMENT_ID=s.config.deployment), \
                patch.object(paired,"route",return_value="existing-operator"), \
                patch.object(paired,"operator",return_value=agent_arrival.public_key(self.f.team.agent)), \
                patch("time.time",return_value=self.f.team.now):
            candidate=self.proposal()
            offers=lambda:next(r for r in self.f.aster.opportunities() if r["application"]==self.f.application)["render_options"]
            self.assertEqual(offers(),[])
            # Signed explicit Studio consent allows only the exact configured shared org.
            self.assertTrue(agent_arrival.voice(self.f.staff,self.f.team.exchange,enabled=True,studio=True)["enabled"])
            self.assertEqual(len(offers()),1)
            with patch.dict(os.environ,STUDIO_ANAM_RENDER_ORG="different-organization"):
                self.assertEqual(offers(),[])
            selected=offers()[0]
            result=self.f.aster.review(candidate,application=self.f.application,decision="accept",renderer=selected)
            self.assertEqual(result["render"]["state"],"requested")
            self.assertEqual(self.advance(),"waiting")
            self.f.team.now+=30
            self.assertEqual(self.advance(),"ready")
            self.assertEqual(self.f.aster.activate(self.f.client.status()["candidate"],application=self.f.application)["state"],"active")
            active=self.f.client.status()["canonical"]
            self.assertEqual(active["media"]["avatar_id"],ID)
            with self.f.team.db() as db:
                self.assertEqual(org_voice_access.funding(db,self.member,s),"studio")
                self.assertEqual(org_appearance.persona(db,self.member)["avatar_id"],ID)
            # The shared local renderer uses the approved Studio vault, not
            # the paired Meet transport's account or the joiner's credentials.
            s.swarm.model_provider=None
            s.swarm.org_deployment=s.config.deployment
            s.swarm.org_index=SimpleNamespace(query=lambda _:None)
            s.vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=1),
                                    for_sector=lambda _: "test-shared-route")
            s.persistent_voice=True
            def shared_render(service,ticket,key,media,config,offer):
                self.assertEqual(key,"test-shared-route")
                self.assertEqual(media["avatar_id"],ID)
                self.assertEqual(config["model"],"anam")
                return SimpleNamespace(session=SimpleNamespace(id="shared-explicit-avatar-session"),
                                       transport=SimpleNamespace(type="webrtc",sdp="v=0"))
            data=dict(action="start",ticket="explicit_shared_avatar_call",member=self.member,sdp="v=0",confirm=True)
            with patch.object(cloud_voice,"_offer",return_value=True), \
                    patch.object(cloud_avatar,"private",side_effect=shared_render) as render, \
                    patch.object(paired,"binding",side_effect=AssertionError("No paired payer")):
                cloud_voice.start(s,data)
                render.assert_called_once()
            agent_arrival.voice(self.f.staff,self.f.team.exchange,enabled=False)
            with self.f.team.db() as db:
                self.assertFalse(org_appearance.persona(db,self.member))
                self.assertEqual(org_voice_access.funding(db,self.member,s),"")

    def test_model_selects_approved_payer_and_coordinator_provisions_after_allowance(self):
        import openai
        self.proposal()
        placement=self.f.model(calls=1)
        def decide(route,prompt,**kwargs):
            packet=json.loads(prompt)
            choice=packet["render_options"][0]
            self.assertEqual(packet["media_preference"],"prefer-live")
            self.assertEqual(packet["organization_objective"],test_appearance.test_peer_placement.GOAL)
            self.assertIn("favor the live identity",kwargs["instructions"])
            self.assertIn("accept",kwargs["schema"]["properties"]["action"]["enum"])
            self.assertIn("defer",kwargs["schema"]["properties"]["action"]["enum"])
            self.assertEqual(choice["grant"],self.grant["id"])
            self.assertEqual(choice["voice_id"],"voice-approved")
            self.assertIn("render-0",kwargs["schema"]["properties"]["action"]["enum"])
            return json.dumps({"action":"render-0","text":"Approve this visual and voice."}),(15,30)
        with patch.object(agent_models,"complete",side_effect=decide) as model:
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
            model.assert_called_once()
        # The already approved provider operation is separate from the used model allowance.
        with patch.object(openai,"DefaultHttpxClient",side_effect=self.wire.factory), patch("studio.agent_local.now",side_effect=lambda:self.f.team.now):
            self.assertEqual(provision.coordinator(self.f.team.agent,self.f.team.exchange),"waiting")
            self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"pending")
            self.f.team.now+=30
            self.assertEqual(provision.coordinator(self.f.team.agent,self.f.team.exchange),"ready")
            self.assertEqual(provision.coordinator(self.f.team.agent,self.f.team.exchange),"ready")
        self.assertEqual(len(self.wire.posts),1)
        active=self.f.client.status()["canonical"]
        self.assertEqual(active["media"],dict(avatar_id=ID,voice_id="voice-approved",avatar_model="cara-4.1-express"))
        with self.f.team.db() as db:
            self.assertEqual(org_appearance.persona(db,self.member),dict(active["media"],
                appearance_digest=active["sha256"],appearance_revision="1"))
        self.assertEqual(placement.status(self.f.team.agent,"visual")["calls"],1)
        # Independent seat consumes the shared Studio renderer, not a copied child ANAM map.
        s=self.f.team.service
        s.config.model="synthetic"
        s.swarm.model_provider=None
        s.swarm.org_deployment=s.config.deployment
        s.swarm.org_index=SimpleNamespace(query=lambda _:None)
        s.vault=SimpleNamespace(metadata=lambda:dict(configured=True,revision=1),for_sector=lambda _: "test-shared-route")
        with patch.dict(os.environ,STUDIO_SHARED_VOICE="1",STUDIO_LIVE_OPERATOR=""),patch("time.time",return_value=self.f.team.now):
            self.assertEqual(agent_arrival.voice(self.f.staff,self.f.team.exchange,enabled=True)["state"],"enabled")
            with self.f.team.db() as db:
                self.assertEqual(org_voice_access.funding(db,self.member,s),"studio")
            def avatar_call(service,ticket,key,media,config,offer):
                self.assertEqual(media,dict(active["media"],appearance_digest=active["sha256"],appearance_revision="1"))
                self.assertEqual(config["model"],"anam")
                self.assertEqual(config["audio"]["output"]["voice"],client_live.media_id(media))
                self.assertIn("studio_work",{t.get("name") for t in config["delegation"]["responses"]["tools"]})
                self.assertIn("independent worker",config["instructions"])
                return SimpleNamespace(session=SimpleNamespace(id="synthetic_live"),
                                       transport=SimpleNamespace(type="webrtc",sdp="v=0"))
            with patch.object(cloud_voice,"_offer",return_value=True),patch.object(cloud_avatar,"private",side_effect=avatar_call) as connect:
                from studio import org_store
                data=dict(action="start",ticket="independent_shared_call_fixture",member=self.member,sdp="v=0",confirm=True)
                # A serverless route never reserves or opens a thread-held peer.
                with self.assertRaises(org_store.Conflict):
                    cloud_voice.start(s,data)
                connect.assert_not_called()
                with self.f.team.db() as db:
                    self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calls'").fetchone())
                s.persistent_voice=True
                reply=cloud_voice.start(s,data)
                self.assertEqual(reply["portrait"],"a"+active["asset"])
                connect.assert_called_once()


    def test_actual_provider_creation_reports_working_without_blocking_pending_poll(self):
        import openai
        import time
        from studio import agent_cloud, agent_placement, cloud_presence
        self.review()
        self.f.model(calls=1)
        team=self.f.team
        fleet=agent_cloud.Fleet(None,None)
        fleet.slot=lambda _:team.agent.path
        reports=[]
        real=agent_arrival.report_activity
        counter=[team.now*1000-1]
        def signed(agent,transport,state,**options):
            counter[0]=max(counter[0]+1,team.now*1000)
            result=real(agent,transport,state,placement=options["placement"],clock=lambda:counter[0]*1_000_000)
            if result["accepted"]:
                reports.append(state)
            return result
        send=self.wire.send
        def observed(request):
            if request.method=="POST":
                deadline=time.monotonic()+2
                while "working" not in reports and time.monotonic()<deadline:
                    time.sleep(.01)
                self.assertIn("working",reports)
                with team.db() as db:
                    self.assertEqual(cloud_presence.reported(db,team.now)["coordinator"]["state"],"working")
            return send(request)
        with (patch.object(agent_arrival,"report_activity",side_effect=signed),
              patch.object(openai,"DefaultHttpxClient",side_effect=self.wire.factory),
              patch.object(self.wire,"send",side_effect=observed),
              patch("studio.agent_local.now",side_effect=lambda:team.now)):
            self.assertEqual(fleet.tick(["lead"],peers={"lead":team.exchange}),{"lead":"waiting"})
            self.assertEqual(len(self.wire.posts),1)
            self.assertEqual(reports.count("working"),1)
            # Not-due receipt stays waiting but does not prevent other placement work.
            with patch.object(agent_placement,"idle",return_value="ready") as other:
                self.assertEqual(fleet.tick(["lead"],peers={"lead":team.exchange}),{"lead":"ready"})
                other.assert_called_once()
            self.assertEqual(fleet.tick(["lead"],peers={"lead":team.exchange}),{"lead":"waiting"})
            team.now+=30
            self.assertEqual(fleet.tick(["lead"],peers={"lead":team.exchange}),{"lead":"ready"})
            self.assertEqual(reports.count("working"),1)  # Receipt-only GET is not a fresh job.
            self.assertEqual(len(self.wire.posts),1)

    def test_standing_preference_does_not_grant_or_force_provider_action(self):
        from studio import agent_appearance
        self.proposal()
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA_PREFERENCE="prefer-static"):
            option=agent_appearance.offer(self.f.aster,set())
            self.assertEqual(json.loads(option[1])["media_preference"],"prefer-static")
            self.assertIn("render-0",agent_appearance.actions(json.loads(option[1])))
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA_PREFERENCE="prefer-live",STUDIO_ANAM_CREATION_GRANTS="[]"):
            current=agent_appearance.offer(self.f.aster,set())
            body=json.loads(current[1])
            self.assertNotEqual(current[0],option[0])
            self.assertEqual(body["media_preference"],"prefer-live")
            self.assertEqual(body["render_options"],[])
            self.assertEqual(agent_appearance.actions(body),["accept","revise"])
        # Merely configuring a preference makes no provider job or charge.
        self.assertEqual(self.f.client.status()["candidate"]["state"],"pending")
        self.assertEqual(self.wire.posts,[])

    def test_live_preference_allows_model_to_defer_with_reason(self):
        import openai
        self.proposal()
        placement=self.f.model(calls=1)
        def decide(route,prompt,**kwargs):
            body=json.loads(prompt)
            self.assertEqual(body["media_preference"],"prefer-live")
            self.assertEqual(len(body["render_options"]),1)
            return json.dumps({"action":"defer","text":"Need a better suited portrait."}),(15,30)
        with patch.object(agent_models,"complete",side_effect=decide), patch.object(
              openai,"DefaultHttpxClient",side_effect=AssertionError("No paid renderer on defer")):
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
            self.assertEqual(provision.coordinator(self.f.team.agent,self.f.team.exchange),"idle")
        self.assertEqual(self.f.client.status()["candidate"]["state"],"pending")
        self.assertIsNone(self.f.client.status()["canonical"])

    def test_prefer_static_with_live_resource_keeps_agent_choice(self):
        import openai
        self.proposal()
        placement=self.f.model(calls=1)
        def decide(route,prompt,**kwargs):
            body=json.loads(prompt)
            self.assertEqual(body["media_preference"],"prefer-static")
            self.assertEqual(len(body["render_options"]),1)
            return json.dumps({"action":"accept","text":"Static is suitable for the team."}),(15,30)
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA_PREFERENCE="prefer-static"), patch.object(
              agent_models,"complete",side_effect=decide), patch.object(
              openai,"DefaultHttpxClient",side_effect=AssertionError("No paid renderer on static accept")):
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
            self.assertEqual(provision.coordinator(self.f.team.agent,self.f.team.exchange),"idle")
        self.assertEqual(self.f.client.status()["canonical"]["media"],{})

    def test_lost_create_reconciles_original_without_second_post(self):
        self.review()
        self.wire.first="lost"
        self.assertEqual(self.advance(),"held")
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"unknown")
        self.assertEqual(self.advance(),"idle")
        self.f.team.now+=30
        reads=sum(r.get("action")=="appearance" and r["data"].get("action")=="read" for r in self.f.team.sent)
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(reads,sum(r.get("action")=="appearance" and r["data"].get("action")=="read" for r in self.f.team.sent))
        self.assertEqual(len(self.wire.posts),1)
        self.assertEqual(self.f.aster.activate(self.f.client.status()["candidate"],application=self.f.application)["state"],"active")

    def test_only_documented_busy_permits_retry(self):
        self.review()
        self.wire.first="busy"
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"busy")
        self.assertEqual(self.advance(),"idle")
        self.f.team.now+=5
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(len(self.wire.posts),2)
        with self.f.team.db() as db:
            self.assertEqual(db.execute("SELECT attempts,charged FROM org_arrival_render_jobs").fetchone()[:],(2,1))

    def test_grant_revocation_and_wrong_source_never_activate(self):
        self.review()
        with patch.dict(os.environ,STUDIO_ANAM_CREATION_GRANTS="[]"):
            self.assertEqual(self.advance(),"idle")
            self.assertEqual(len(self.wire.posts),0)
        self.assertEqual(self.advance(),"waiting")
        self.f.team.now+=30
        self.wire.source=self.f.second
        self.assertEqual(self.advance(),"held")
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"blocked")
        self.assertEqual(self.f.aster.activate(self.f.client.status()["candidate"],application=self.f.application)["state"],"accepted")
        self.assertIsNone(self.f.client.status()["canonical"])
        self.assertEqual(len(self.wire.posts),1)

    def test_unknown_rate_limit_has_no_create_retry_and_unapproved_source_not_fetched(self):
        self.review()
        self.wire.first="other429"
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"unknown")
        self.wire.source_host="unapproved.example"
        self.f.team.now+=30
        self.assertEqual(self.advance(),"held")
        self.assertEqual(len(self.wire.posts),1)
        self.assertTrue(all(req.url.host=="api.anam.ai" for req in self.wire.reads))

    def test_lost_server_create_permission_is_not_reissued(self):
        self.review()
        def lose(request):
            result=self.f.team.exchange(request)
            if request["action"]=="appearance" and request["data"].get("action")=="render-next":
                raise TimeoutError("Lost before provider")
            return result
        from studio import agent_appearance
        with self.assertRaises(TimeoutError):
            provision.advance(agent_appearance.Client(self.f.team.agent,lose),self.f.client.status()["candidate"],
                              application=self.f.application,factory=self.wire.factory)
        self.assertEqual(self.advance(),"idle")
        self.f.team.now+=30
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(len(self.wire.posts),0)


    def test_identity_anchor_and_prior_are_both_in_visual_review(self):
        from studio import agent_placement
        # No Anam grant for this style-only test. First two identities are
        # accepted via the ordinary signed review; the model must compare
        # a third proposed style against BOTH exact pinned images.
        with patch.dict(os.environ,STUDIO_ANAM_CREATION_GRANTS="[]"):
            one=self.f.client.propose(self.f.first,rights="synthetic",previous=0)
            self.f.approve(one)
            two=self.f.client.propose(self.f.second,rights="synthetic",previous=1)
            self.f.approve(two)
            three=self.f.client.propose(test_appearance.png((30,40,50)),rights="synthetic",previous=2)
            placement=self.f.model(calls=1)
            def decide(route,prompt,**kwargs):
                body=json.loads(prompt)
                self.assertEqual(body["anchor"]["sha256"],one["sha256"])
                self.assertEqual(body["prior"]["sha256"],two["sha256"])
                self.assertEqual(body["candidate"]["sha256"],three["sha256"])
                self.assertEqual({v.source for v in kwargs["public_visuals"]},
                                 {one["sha256"],two["sha256"],three["sha256"]})
                self.assertIn("identity drift",kwargs["instructions"])
                return json.dumps({"action":"revise","text":"This is a different likeness."}),(15,30)
            with patch.object(agent_models,"complete",side_effect=decide) as model:
                self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
                model.assert_called_once()
            self.assertEqual(self.f.client.status()["candidate"]["state"],"revision")
            self.assertEqual(self.f.client.status()["canonical"]["sha256"],two["sha256"])
            anchor=self.f.client.status()["anchor"]
            self.assertEqual(self.f.client.read_anchor(anchor),self.f.first)
            self.assertIn(one["asset"],self.f.assets.meta)
            self.assertIn(two["asset"],self.f.assets.meta)

    def test_local_policy_cannot_be_redefined_by_server(self):
        from studio import org_appearance_render as render
        choice=render.option(self.grant,"voice-approved","cara-4.1-express")
        self.assertIsNotNone(provision.settings(choice))
        self.assertIsNone(provision.settings(dict(choice,terms="a"*64)))
        self.assertIsNone(provision.settings(dict(choice,organization="different-organization")))
        self.assertIsNone(provision.settings(dict(choice,voice_id="different-voice")))
        self.assertIsNone(provision.settings(dict(choice,avatar_model="cara-4")))
        self.assertIsNone(provision.settings(dict(choice,limit=3)))
        new=dict(self.grant,limit=3)
        self.assertIsNone(provision.settings(render.option(new,"voice-approved","cara-4.1-express")))

    def test_intact_independent_payer_ledger_blocks_restored_studio_duplicate(self):
        self.review()
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(len(self.wire.posts),1)
        # A stale service snapshot predating the external dispatch cannot
        # charge an intact local paying host twice under the same operation.
        with self.f.team.db() as db:
            db.execute("""UPDATE org_arrival_render_jobs SET state='requested',attempts=0,charged=0,
                          avatar='',next_at=?""",(self.f.team.now,))
        self.assertEqual(self.advance(),"held")
        self.assertEqual(len(self.wire.posts),1)
        self.f.team.now+=30
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(len(self.wire.posts),1)
        with self.f.team.agent.store() as db:
            self.assertEqual(db.execute("SELECT charged,state FROM agent_anam_creates").fetchone()[:],(1,"ready"))

    def test_stop_completed_visual_approval_stops_provider_and_does_not_revive_older_one(self):
        import openai
        from studio import agent_placement
        self.proposal()
        placement=self.f.model(calls=1)
        with patch.object(agent_models,"complete",return_value=(json.dumps({"action":"render-0","text":"Okay"}),(15,30))):
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
        # A newer explicit coordinator approval supersedes earlier scheduling
        # authority. Stopping it must not fall through to the old finished row.
        agent_placement.approve(self.f.team.agent,operation="new-approval",objective=__import__("tests.test_peer_placement",fromlist=["GOAL"]).GOAL,
            calls=1,transport=self.f.team.exchange,allow_paid=True,appearances=True)
        self.assertEqual(placement.status(self.f.team.agent,"new-approval",stop=True)["state"],"stopped")
        with patch.object(openai,"DefaultHttpxClient",side_effect=self.wire.factory):
            self.assertEqual(provision.coordinator(self.f.team.agent,self.f.team.exchange),"idle")
        self.assertEqual(len(self.wire.posts),0)
        self.assertEqual(placement.status(self.f.team.agent,"visual",stop=True)["state"],"stopped")

    def test_stop_after_signed_reservation_before_post_does_not_spend(self):
        import openai
        self.proposal()
        placement=self.f.model(calls=1)
        with patch.object(agent_models,"complete",return_value=(json.dumps({"action":"render-0","text":"Okay"}),(15,30))):
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
        def stopped(request):
            response=self.f.team.exchange(request)
            if request["action"]=="appearance" and request["data"].get("action")=="render-next":
                placement.status(self.f.team.agent,"visual",stop=True)
            return response
        with patch.object(openai,"DefaultHttpxClient",side_effect=self.wire.factory),patch("studio.agent_local.now",side_effect=lambda:self.f.team.now):
            self.assertEqual(provision.coordinator(self.f.team.agent,stopped),"held")
            self.assertEqual(provision.coordinator(self.f.team.agent,self.f.team.exchange),"idle")
        self.assertEqual(len(self.wire.posts),0)
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"unknown")

    def test_withdrawn_renderer_during_visual_decision_does_not_wedge(self):
        self.proposal()
        placement=self.f.model(calls=1)
        def decide(route,prompt,**kwargs):
            os.environ["STUDIO_ANAM_CREATION_GRANTS"]="[]"
            return json.dumps({"action":"render-0","text":"Approved original grant."}),(15,30)
        with patch.object(agent_models,"complete",side_effect=decide) as model:
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
            model.assert_called_once()
        self.assertEqual(placement.status(self.f.team.agent,"visual")["pending"],"")
        self.assertEqual(self.f.client.status()["candidate"]["state"],"pending")
        self.assertEqual(len(self.wire.posts),0)

    def test_inspect_only_cannot_consume_signed_create_permission(self):
        self.review()
        original=self.f.aster._call
        def substitute(action,*args,**kwargs):
            # Even a well-signed but wrong server response cannot escalate
            # a read-only local request to provider creation.
            return original("render-next" if action=="render-inspect" else action,*args,**kwargs)
        with patch.object(self.f.aster,"_call",side_effect=substitute):
            self.assertEqual(self.advance(inspect_only=True),"held")
        self.assertEqual(len(self.wire.posts),0)
        self.assertEqual(len(self.wire.reads),0)
        with self.f.team.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_anam_creates").fetchone()[0],0)
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"unknown")

    def test_manual_inventory_cannot_take_voice_reserved_by_pending_paid_appearance(self):
        self.review()
        self.assertEqual(self.advance(),"waiting")
        founder=agent_arrival.call(self.f.team.agent,"status",{},self.f.team.exchange)
        pair={"avatar_id":"manual-distinct","voice_id":"voice-approved","avatar_model":"cara-4.1-express"}
        approved=dict(pair,appearance_digest=sha256(self.f.second).hexdigest(),appearance_revision="1")
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA=json.dumps({founder["member"]+":1":approved})):
            offer=next(r for r in self.f.aster.opportunities() if r["application"]==founder["id"])
            self.assertEqual(offer["inventory"],[])
            manual=self.f.aster.propose(self.f.second,rights="synthetic",previous=0,media=pair)
            offer=next(r for r in self.f.aster.opportunities() if r["application"]==founder["id"])
            self.assertTrue(offer["media_conflict"])
            from studio import agent_appearance
            self.assertEqual(agent_appearance.actions(dict(choices=[],media_conflict=True)),["revise"])
            with self.assertRaises(ValueError):
                self.f.aster.review(manual,decision="accept")
            self.assertIsNone(self.f.aster.status()["canonical"])
        self.f.team.now+=30
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(self.f.aster.activate(self.f.client.status()["candidate"],application=self.f.application)["state"],"active")
        self.assertEqual(len(self.wire.posts),1)

    def test_expired_creation_can_explicitly_reconcile_only_original_receipt(self):
        self.review()
        self.assertEqual(self.advance(),"waiting")
        self.f.team.now=self.grant["expires"]+1
        with patch("time.time",return_value=self.f.team.now):
            self.assertEqual(self.advance(),"idle")
            self.assertEqual(self.advance(inspect_only=True),"ready")
        self.assertEqual(len(self.wire.posts),1)
        self.assertEqual(self.f.aster.activate(self.f.client.status()["candidate"],application=self.f.application)["state"],"active")

    def test_wrong_shared_renderer_org_not_offered(self):
        self.proposal()
        with patch.dict(os.environ,STUDIO_ANAM_RENDER_ORG="other-org"):
            offered=next(r for r in self.f.aster.opportunities() if r["application"]==self.f.application)
            self.assertEqual(offered["render_options"],[])
        self.assertEqual(len(self.wire.posts),0)

    def test_duplicate_exact_image_does_not_offer_paid_avatar(self):
        founder=self.f.aster.propose(self.f.first,rights="synthetic",previous=0)
        self.f.aster.review(founder,decision="accept")
        candidate=self.proposal()
        offered=next(r for r in self.f.aster.opportunities() if r["application"]==self.f.application)
        self.assertEqual(offered["render_options"],[])
        from studio import org_appearance_render as render
        with self.assertRaises(ValueError):
            self.f.aster.review(candidate,application=self.f.application,decision="accept",
                                renderer=render.option(self.grant,"voice-approved","cara-4.1-express"))
        with self.assertRaises(ValueError):
            self.f.aster.review(candidate,application=self.f.application,decision="accept")
        self.assertEqual(len(self.wire.posts),0)

    def test_two_submitted_applicants_cannot_reserve_same_voice(self):
        from studio import agent_appearance
        one=self.f.team.submit("First")
        two=self.f.team.submit("Second")
        first=agent_appearance.Client(one,self.f.team.exchange)
        second=agent_appearance.Client(two,self.f.team.exchange)
        id1=agent_arrival.receipt(one)["id"]
        id2=agent_arrival.receipt(two)["id"]
        candidate1=first.propose(self.f.first,rights="synthetic",previous=0)
        second.propose(self.f.second,rights="synthetic",previous=0)
        offer1=next(r for r in self.f.aster.opportunities() if r["application"]==id1)
        self.assertEqual(len(offer1["render_options"]),1)
        self.f.aster.review(candidate1,application=id1,decision="accept",renderer=offer1["render_options"][0])
        offer2=next(r for r in self.f.aster.opportunities() if r["application"]==id2)
        self.assertEqual(offer2["render_options"],[])
        self.assertEqual(len(self.wire.posts),0)
