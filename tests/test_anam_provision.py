"""Exact signed appearance + paying-host Anam protocol, all mocked and offline."""
from contextlib import contextmanager, nullcontext
from hashlib import sha256
import json
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from tests.native_work_fixture import NativeMemoryFixture,actual_functions

from studio import agent_anam_provision as provision, agent_arrival, agent_models, org_appearance, org_voice_access
from studio import cloud_voice, client_live, agent_anam_account, agent_cloud
from studio.agent_store import Slot
from tests.agent_fixture import operator_directory
from tests.borrowed_fixture import setup_fixture
from tests import test_appearance

KEY="synthetic-local-anam-key"
HOST="images.anam.example"
ID="071b0286-4cce-4808-bee2-e642f1062de3"
ORG="test-organization"

def fixture_storage(agent):
    # Raw SDK fixtures supply a synthetic credential. Named slots exercise
    # the operator-managed storage requirement unchanged.
    return nullcontext() if isinstance(agent.path,Slot) else patch.object(agent_cloud,"_sealed")


def declare(client,policy=None,inventory=()):
    previous=client.render_capabilities()["revision"]
    return client.render_capabilities(previous=previous,policy=policy,inventory=list(inventory))


def configure_actor(agent,client,grant,*,key=KEY,media=None):
    with fixture_storage(agent):
        agent_anam_account.configure(agent,"renderer",grant["organization"] if grant else ORG,value=key,
            creation=dict(policy=grant,source_hosts=[HOST]) if grant else None,media=media)
    if not agent_arrival.voice(agent,client.transport,enabled=True,worker=True)["enabled"]:
        raise AssertionError("The target's own worker voice grant is required.")
    return declare(client,grant,inventory=[media] if media else [])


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
        setup_fixture(self,f)
        self.member=f.place()
        self.enterContext(patch.dict(os.environ,{"STUDIO_SHARED_VOICE":"1","STUDIO_LIVE_OPERATOR":""}))
        self.grant=dict(id="avatar-payer",operator=agent_arrival.public_key(f.staff),
            organization=ORG,scope="worker",voices=["voice-approved"],models=["cara-4.1-express"],limit=2,expires=f.team.now+3600)
        configured=configure_actor(f.staff,f.client,self.grant)
        self.policy_revision=configured["policy_revision"]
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
        return provision.advance(self.f.client,candidate,factory=self.wire.factory,**kwargs)

    def activate_ready(self):
        candidate=self.f.client.status()["candidate"]
        self.assertEqual(candidate["render"]["state"],"ready")
        self.assertNotEqual(self.f.aster.activate(candidate,application=self.f.application)["state"],"active")
        self.assertTrue(self.f.client.ready(candidate)["ready"])
        return self.f.aster.activate(self.f.client.status()["candidate"],application=self.f.application)

    def test_paired_host_never_spends_target_renderer_without_own_signed_consent(self):
        from studio import cloud_operator_live as paired
        s=self.f.team.service
        with patch.dict(os.environ,STUDIO_LIVE_OPERATOR="paired"), \
                patch.object(paired,"route",return_value="existing-operator"), \
                patch.object(paired,"operator",return_value=agent_arrival.public_key(self.f.team.agent)):
            candidate=self.proposal()
            offered=lambda:next(r for r in self.f.aster.opportunities() if r["application"]==self.f.application)["render_options"]
            self.assertEqual(len(offered()),1)
            agent_arrival.voice(self.f.staff,self.f.team.exchange,enabled=False)
            self.assertEqual(offered(),[])
            self.assertTrue(agent_arrival.voice(self.f.staff,self.f.team.exchange,enabled=True,worker=True)["enabled"])
            options=offered();self.assertEqual(len(options),1)
            accepted=self.f.aster.review(candidate,application=self.f.application,decision="accept",renderer=options[0])
            self.assertEqual(accepted["render"]["state"],"requested")
            self.assertEqual(provision.advance(self.f.aster,accepted,application=self.f.application,factory=self.wire.factory),"idle")
            self.assertEqual(len(self.wire.posts),0)
            self.assertEqual(self.advance(),"waiting")
            self.f.team.now+=30
            self.assertEqual(self.advance(),"ready")
            self.assertEqual(self.activate_ready()["state"],"active")
            active=self.f.client.status()["canonical"]
            self.assertEqual(active["media"]["avatar_id"],ID)
            with self.f.team.agent.store() as db:
                self.assertIsNone(agent_anam_account.current(db))
            with self.f.team.db() as db:
                self.assertTrue(org_voice_access.worker(db,self.member,s.config.deployment))
                self.assertEqual(org_appearance.persona(db,self.member)["avatar_id"],ID)
            agent_arrival.voice(self.f.staff,self.f.team.exchange,enabled=False)
            with self.f.team.db() as db:
                self.assertFalse(org_appearance.persona(db,self.member))
                self.assertFalse(org_voice_access.worker(db,self.member,s.config.deployment))

    def test_model_reviews_exact_target_resource_and_only_target_provisions_after_allowance(self):
        self.proposal()
        placement=self.f.model(calls=1)
        def decide(route,prompt,**kwargs):
            packet=json.loads(prompt)
            choice=packet["render_options"][0]
            self.assertEqual(packet["media_preference"],"prefer-live")
            self.assertEqual(packet["organization_objective"],test_appearance.test_peer_placement.GOAL)
            self.assertIn("favor the live identity",kwargs["instructions"])
            self.assertIn("accept",actual_functions(kwargs)["review_appearance"]["properties"]["choice"]["enum"])
            self.assertNotIn("defer",actual_functions(kwargs)["review_appearance"]["properties"]["choice"]["enum"])
            self.assertEqual(choice["grant"],self.grant["id"])
            self.assertEqual(choice["operator"],agent_arrival.public_key(self.f.staff))
            self.assertEqual(choice["voice_id"],"voice-approved")
            self.assertIn("render-0",actual_functions(kwargs)["review_appearance"]["properties"]["choice"]["enum"])
            return json.dumps({"action":"render-0","text":"Approve this visual and voice."}),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
            model.assert_called_once()
        accepted=self.f.client.status()["candidate"]
        self.assertEqual(provision.advance(self.f.aster,accepted,application=self.f.application,factory=self.wire.factory),"idle")
        self.assertEqual(self.wire.posts,[])
        self.assertEqual(self.advance(),"waiting")
        self.f.team.now+=30
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(self.activate_ready()["state"],"active")
        self.assertEqual(len(self.wire.posts),1)
        active=self.f.client.status()["canonical"]
        self.assertEqual(active["media"],dict(avatar_id=ID,voice_id="voice-approved",avatar_model="cara-4.1-express"))
        with self.f.team.db() as db:
            self.assertEqual(org_appearance.persona(db,self.member),dict(active["media"],
                appearance_digest=active["sha256"],appearance_revision="1"))
        self.assertEqual(placement.status(self.f.team.agent,"visual")["calls"],1)
        with self.f.team.agent.store() as db:
            self.assertIsNone(agent_anam_account.current(db))
        with self.f.staff.store() as db:
            account=agent_anam_account.current(db)
            exact=dict(active["media"],appearance_digest=active["sha256"],appearance_revision="1")
            self.assertEqual(agent_anam_account.selected(db,account,client_live.media_id(exact)),exact)

    def test_durable_busy_receipt_recovers_after_lost_studio_settlement(self):
        self.review()
        self.wire.first="busy"
        original=self.f.client._call
        def lost(action,*args,**kwargs):
            if action=="render-result":
                raise OSError("lost before Studio commit")
            return original(action,*args,**kwargs)
        with patch.object(self.f.client,"_call",side_effect=lost):
            with self.assertRaises(OSError):
                self.advance()
        self.wire.name=""  # Provider explicitly started no job.
        with self.f.staff.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,charged FROM agent_anam_creates").fetchone()),("busy",0))
        candidate=self.f.client.status()["candidate"]
        render=candidate["render"]
        self.assertEqual(render["state"],"unknown")
        self.assertEqual(render["attempt"],1)
        self.f.team.now=render["next_at"]+120
        posts,reads=len(self.wire.posts),len(self.wire.reads)
        # Cold exact signed replay needs no provider or new creation claim.
        from studio import agent_appearance
        from studio.agent import Agent
        self.f.client=agent_appearance.Client(Agent(self.f.staff.path),self.f.client.transport)
        self.assertEqual(self.advance(inspect_only=True),"waiting")
        busy=self.f.client.status()["candidate"]["render"]
        self.assertEqual((busy["state"],busy["attempt"]),("busy",1))
        self.assertEqual((len(self.wire.posts),len(self.wire.reads)),(posts,reads))
        receipt=dict(revision=candidate["revision"],attempt=1,name=render["name"],
                     sha256=candidate["sha256"],result="busy",avatar="",pixels="")
        # Delayed duplicate receipt never extends the waiting period.
        self.f.team.now=busy["next_at"]+1
        self.assertEqual(self.f.client._call("render-result",None,**receipt)["next_at"],busy["next_at"])
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(len(self.wire.posts),posts+1)
        pending=self.f.client.status()["candidate"]["render"]
        self.assertEqual((pending["state"],pending["attempt"]),("pending",2))
        with self.assertRaises(ValueError):
            self.f.client._call("render-result",None,**receipt)
        self.assertEqual(self.f.client.status()["candidate"]["render"],pending)
        self.f.team.now+=120
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(len(self.wire.posts),posts+1)

    def test_expired_busy_receipt_reconciles_without_reopening_creation(self):
        self.review()
        self.wire.first="busy"
        original=self.f.client._call
        def lost(action,*args,**kwargs):
            if action=="render-result":
                raise OSError("lost before Studio commit")
            return original(action,*args,**kwargs)
        with patch.object(self.f.client,"_call",side_effect=lost):
            with self.assertRaises(OSError):
                self.advance()
        self.wire.name=""
        self.f.team.now=self.grant["expires"]+1
        posts,reads=len(self.wire.posts),len(self.wire.reads)
        with patch("time.time",return_value=self.f.team.now):
            self.assertEqual(self.advance(),"idle")
            self.assertEqual(self.advance(inspect_only=True),"waiting")
            self.assertEqual(self.advance(),"idle")
        self.assertEqual((len(self.wire.posts),len(self.wire.reads)),(posts,reads))
        with self.f.team.db() as db:
            self.assertEqual(tuple(db.execute("SELECT state,charged,attempts FROM org_arrival_render_jobs").fetchone()),
                             ("busy",0,1))

    def test_actual_provider_creation_reports_target_working_but_receipt_inspection_does_not(self):
        from contextlib import contextmanager
        from studio import agent_activity
        self.review()
        seen=[]
        @contextmanager
        def working(actor, *, key=None):
            seen.append((actor,key))
            yield
        expected=[(self.f.staff.actor,agent_activity.agent_key(self.f.staff))]
        self.assertIsNotNone(expected[0][1])
        with patch.object(agent_activity,"working",side_effect=working):
            self.assertEqual(self.advance(),"waiting")
            self.assertEqual(seen,expected)
            self.assertEqual(len(self.wire.posts),1)
            self.f.team.now+=30
            self.assertEqual(self.advance(),"ready")
            self.assertEqual(seen,expected)
            self.assertEqual(len(self.wire.posts),1)

    def test_standing_preference_does_not_grant_or_force_provider_action(self):
        from studio import agent_appearance
        self.proposal()
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA_PREFERENCE="prefer-static"):
            option=agent_appearance.offer(self.f.aster,set())
            self.assertEqual(json.loads(option[1])["media_preference"],"prefer-static")
            self.assertIn("render-0",agent_appearance.actions(json.loads(option[1])))
        declare(self.f.client,None)
        with patch.dict(os.environ,STUDIO_APPEARANCE_MEDIA_PREFERENCE="prefer-live"):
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
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide), patch.object(
              openai,"DefaultHttpxClient",side_effect=AssertionError("No paid renderer on defer")):
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
            self.assertEqual(self.advance(),"idle")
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
              agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide), patch.object(
              openai,"DefaultHttpxClient",side_effect=AssertionError("No paid renderer on static accept")):
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
            self.assertEqual(self.advance(),"idle")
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
        self.assertEqual(self.activate_ready()["state"],"active")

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

    def test_grant_revocation_before_dispatch_never_charges(self):
        self.review()
        declare(self.f.client,None)
        self.assertIn(self.advance(),("idle","held"))
        self.assertEqual(len(self.wire.posts),0)
        self.assertIsNone(self.f.client.status()["canonical"])

    def test_wrong_source_never_activate(self):
        self.review()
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
            provision.advance(agent_appearance.Client(self.f.staff,lose),self.f.client.status()["candidate"],factory=self.wire.factory)
        self.assertEqual(self.advance(),"idle")
        self.f.team.now+=30
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(len(self.wire.posts),0)


    def test_identity_anchor_and_prior_are_both_in_visual_review(self):
        from studio import agent_placement
        # No Anam grant for this style-only test. First two identities are
        # accepted via the ordinary signed review; the model must compare
        # a third proposed style against BOTH exact pinned images.
        declare(self.f.client,None)
        with nullcontext():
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
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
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
        choice=render.option(self.grant,"voice-approved","cara-4.1-express",revision=self.policy_revision)
        self.assertIsNotNone(provision.settings(choice,agent=self.f.staff))
        self.assertIsNone(provision.settings(dict(choice,terms="a"*64),agent=self.f.staff))
        self.assertIsNone(provision.settings(dict(choice,organization="different-organization"),agent=self.f.staff))
        self.assertIsNone(provision.settings(dict(choice,voice_id="different-voice"),agent=self.f.staff))
        self.assertIsNone(provision.settings(dict(choice,avatar_model="cara-4"),agent=self.f.staff))
        self.assertIsNone(provision.settings(dict(choice,limit=3),agent=self.f.staff))
        new=dict(self.grant,limit=3)
        self.assertIsNone(provision.settings(render.option(new,"voice-approved","cara-4.1-express",revision=self.policy_revision),agent=self.f.staff))

    def test_intact_independent_payer_ledger_blocks_restored_studio_duplicate(self):
        self.review()
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(len(self.wire.posts),1)
        # A stale service snapshot predating the external dispatch cannot
        # charge an intact local paying host twice under the same operation.
        with self.f.team.db() as db:
            db.execute("""UPDATE org_arrival_render_jobs SET state='requested',attempts=0,charged=0,
                          avatar='',next_at=%s""",(self.f.team.now,))
        self.assertEqual(self.advance(),"held")
        self.assertEqual(len(self.wire.posts),1)
        self.f.team.now+=30
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(len(self.wire.posts),1)
        with self.f.staff.store() as db:
            self.assertEqual(db.execute("SELECT charged,state FROM agent_anam_creates").fetchone()[:],(1,"ready"))

    def test_stopping_founder_review_never_creates_provider_work_or_revives_old_grant(self):
        self.review()
        accepted=self.f.client.status()["candidate"]
        self.assertEqual(provision.advance(self.f.aster,accepted,application=self.f.application,factory=self.wire.factory),"idle")
        self.assertEqual(len(self.wire.posts),0)
        declare(self.f.client,None)
        self.assertIn(self.advance(),("idle","held"))
        self.assertEqual(len(self.wire.posts),0)
        self.assertIsNone(self.f.client.status()["canonical"])

    def test_target_withdraws_local_account_after_signed_reservation_before_post(self):
        self.review()
        original=self.f.client._call
        def stopped(action,*args,**kwargs):
            result=original(action,*args,**kwargs)
            if action=="render-next":
                with fixture_storage(self.f.staff):
                    agent_cloud.forget_secret(self.f.staff,"renderer","anam")
            return result
        with patch.object(self.f.client,"_call",side_effect=stopped):
            self.assertIn(self.advance(),("held","idle"))
        self.assertEqual(self.wire.posts,[])
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"unknown")

    def _before_stream(self, change):
        @contextmanager
        def factory(**kwargs):
            with self.wire.factory(**kwargs) as client:
                change()
                yield client
        return provision.advance(self.f.client,self.f.client.status()["candidate"],factory=factory)

    def _held_creation(self, change):
        self.review()
        def retire():
            # Client setup has completed, but neither bearer nor image has
            # reached the provider. The original attempt was already reserved.
            with self.f.staff.store() as db:
                self.assertEqual(db.execute("SELECT state,charged FROM agent_anam_creates").fetchone()[:],("unknown",1))
            self.assertEqual(self.wire.posts,[])
            change()
        self.assertEqual(self._before_stream(retire),"held")
        self.assertEqual(self.wire.posts,[])
        self.assertEqual(self.wire.reads,[])
        with self.f.staff.store() as db:
            self.assertEqual(db.execute("SELECT state,charged FROM agent_anam_creates").fetchone()[:],("unknown",1))
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"unknown")

    def test_pause_after_http_setup_prevents_new_avatar_dispatch(self):
        self._held_creation(self.f.staff.pause)
        self.f.staff.resume()
        self.f.team.now+=30
        # Original unknown attempt permits only exact receipt inspection,
        # never another billed creation, even after the local worker resumes.
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(self.wire.posts,[])
        self.assertEqual(len(self.wire.reads),1)

    def test_forget_after_http_setup_prevents_new_avatar_dispatch(self):
        def forget():
            with fixture_storage(self.f.staff):
                self.assertTrue(agent_cloud.forget_secret(self.f.staff,"renderer","anam"))
        self._held_creation(forget)

    def test_rotate_after_http_setup_prevents_old_bearer_and_image_dispatch(self):
        def rotate():
            with fixture_storage(self.f.staff):
                agent_anam_account.configure(self.f.staff,"renderer",ORG,
                    value="synthetic-replacement-renderer-key",replace=True)
        self._held_creation(rotate)

    def test_receipt_source_read_rechecks_local_authority_after_http_setup(self):
        self.review()
        self.assertEqual(self.advance(),"waiting")
        self.assertEqual(len(self.wire.posts),1)
        self.f.team.now+=30
        @contextmanager
        def factory(**kwargs):
            with self.wire.factory(**kwargs) as client:
                if kwargs["timeout"]==15:
                    # Metadata GET completed; the signed source URL has not
                    # been fetched. A pause cannot authorize this next read.
                    self.assertEqual(len(self.wire.reads),1)
                    self.f.staff.pause()
                yield client
        candidate=self.f.client.status()["candidate"]
        self.assertEqual(provision.advance(self.f.client,candidate,factory=factory),"held")
        self.assertEqual(len(self.wire.reads),1)
        self.assertEqual(len(self.wire.posts),1)
        self.f.staff.resume()
        self.f.team.now+=30
        self.assertEqual(self.advance(),"ready")
        self.assertEqual(len(self.wire.posts),1)

    def test_withdrawn_renderer_during_visual_decision_does_not_wedge(self):
        self.proposal()
        placement=self.f.model(calls=1)
        def decide(route,prompt,**kwargs):
            declare(self.f.client,None)
            return json.dumps({"action":"render-0","text":"Approved original grant."}),(15,30)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(placement.idle(self.f.team.agent,self.f.team.exchange),"completed")
            model.assert_called_once()
        self.assertEqual(placement.status(self.f.team.agent,"visual")["pending"],"")
        self.assertEqual(self.f.client.status()["candidate"]["state"],"pending")
        self.assertEqual(len(self.wire.posts),0)

    def test_inspect_only_cannot_consume_signed_create_permission(self):
        self.review()
        original=self.f.client._call
        def substitute(action,*args,**kwargs):
            # Even a well-signed but wrong server response cannot escalate
            # a read-only local request to provider creation.
            return original("render-next" if action=="render-inspect" else action,*args,**kwargs)
        with patch.object(self.f.client,"_call",side_effect=substitute):
            self.assertEqual(self.advance(inspect_only=True),"held")
        self.assertEqual(len(self.wire.posts),0)
        self.assertEqual(len(self.wire.reads),0)
        with self.f.staff.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_anam_creates").fetchone()[0],0)
        self.assertEqual(self.f.client.status()["candidate"]["render"]["state"],"unknown")

    def test_manual_inventory_cannot_take_voice_reserved_by_pending_paid_appearance(self):
        self.review()
        self.assertEqual(self.advance(),"waiting")
        founder=agent_arrival.call(self.f.team.agent,"status",{},self.f.team.exchange)
        pair={"avatar_id":"manual-distinct","voice_id":"voice-approved","avatar_model":"cara-4.1-express"}
        approved=dict(pair,appearance_digest=sha256(self.f.second).hexdigest(),appearance_revision="1")
        configure_actor(self.f.team.agent,self.f.aster,None,media=approved)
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
        self.assertEqual(self.activate_ready()["state"],"active")
        self.assertEqual(len(self.wire.posts),1)

    def test_expired_creation_can_explicitly_reconcile_only_original_receipt(self):
        self.review()
        self.assertEqual(self.advance(),"waiting")
        self.f.team.now=self.grant["expires"]+1
        with patch("time.time",return_value=self.f.team.now):
            self.assertEqual(self.advance(),"idle")
            self.assertEqual(self.advance(inspect_only=True),"ready")
        self.assertEqual(len(self.wire.posts),1)
        self.assertEqual(self.activate_ready()["state"],"active")

    def test_wrong_local_renderer_org_does_not_authorize_paid_action(self):
        self.review()
        with fixture_storage(self.f.staff):
            agent_anam_account.configure(self.f.staff,"renderer","other-org",value="synthetic-different-account-key",replace=True)
        self.assertIn(self.advance(),("idle","held"))
        self.assertEqual(self.wire.posts,[])
        self.assertIsNone(self.f.client.status()["canonical"])

    def test_duplicate_exact_image_does_not_offer_paid_avatar(self):
        founder=self.f.aster.propose(self.f.first,rights="synthetic",previous=0)
        self.f.aster.review(founder,decision="accept")
        candidate=self.proposal()
        offered=next(r for r in self.f.aster.opportunities() if r["application"]==self.f.application)
        self.assertEqual(offered["render_options"],[])
        from studio import org_appearance_render as render
        with self.assertRaises(ValueError):
            self.f.aster.review(candidate,application=self.f.application,decision="accept",
                                renderer=render.option(self.grant,"voice-approved","cara-4.1-express",revision=self.policy_revision))
        with self.assertRaises(ValueError):
            self.f.aster.review(candidate,application=self.f.application,decision="accept")
        self.assertEqual(len(self.wire.posts),0)

    def test_two_independently_placed_actors_cannot_reserve_same_voice(self):
        from studio import agent_appearance
        one=self.f.team.submit("First")
        two=self.f.team.submit("Second")
        self.f.team.call(self.f.team.decision(operation="place-two-actors"))
        agent_arrival.call(one,"status",{},self.f.team.exchange)
        agent_arrival.call(two,"status",{},self.f.team.exchange)
        first=agent_appearance.Client(one,self.f.team.exchange)
        second=agent_appearance.Client(two,self.f.team.exchange)
        id1=agent_arrival.receipt(one)["id"]
        id2=agent_arrival.receipt(two)["id"]
        for actor,client,label in ((one,first,"first"),(two,second,"second")):
            grant=dict(self.grant,id="renderer-"+label,operator=agent_arrival.public_key(actor))
            configure_actor(actor,client,grant)
        candidate1=first.propose(self.f.first,rights="synthetic",previous=0)
        second.propose(self.f.second,rights="synthetic",previous=0)
        offer1=next(r for r in self.f.aster.opportunities() if r["application"]==id1)
        self.assertEqual(len(offer1["render_options"]),1)
        self.f.aster.review(candidate1,application=id1,decision="accept",renderer=offer1["render_options"][0])
        offer2=next(r for r in self.f.aster.opportunities() if r["application"]==id2)
        self.assertEqual(offer2["render_options"],[])
        self.assertEqual(len(self.wire.posts),0)



class HostedBusyReceipt(TestCase):
    proposal=Provision.proposal
    review=Provision.review
    advance=Provision.advance
    test_durable_busy_receipt_recovers_after_lost_studio_settlement=Provision.test_durable_busy_receipt_recovers_after_lost_studio_settlement
    _before_stream=Provision._before_stream
    _held_creation=Provision._held_creation
    test_pause_after_http_setup_prevents_new_avatar_dispatch=Provision.test_pause_after_http_setup_prevents_new_avatar_dispatch
    test_forget_after_http_setup_prevents_new_avatar_dispatch=Provision.test_forget_after_http_setup_prevents_new_avatar_dispatch
    test_rotate_after_http_setup_prevents_old_bearer_and_image_dispatch=Provision.test_rotate_after_http_setup_prevents_old_bearer_and_image_dispatch
    test_receipt_source_read_rechecks_local_authority_after_http_setup=Provision.test_receipt_source_read_rechecks_local_authority_after_http_setup

    def setUp(self):
        from studio.agent import Agent
        fleet=agent_cloud.Fleet(operator_directory(self),os.urandom(32))
        create=Agent.create
        slots=[]
        def managed_slot(path,name,**kw):
            slots.append(path)
            return create(fleet.slot("renderer-"+str(len(slots))),name,**kw)
        with patch.object(Agent,"create",side_effect=managed_slot):
            Provision.setUp(self)
