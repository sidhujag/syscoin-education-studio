"""A real worker and Start gate using a synthetic HTTPS transport and an in-memory adapter."""
from contextlib import nullcontext
from dataclasses import replace
from importlib.util import find_spec
import json
from types import SimpleNamespace
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

from studio import cloud_usage, org_dispatch, org_routes, org_runtime, org_store as store, organization
from tests import test_cloud_infer as base


PLUS=org_routes.Route("openai","test-plus",sectors=("studio","engineering"),member=True)
LAB=org_routes.Route("lab","local-one",actors=("coordinator",),efforts=("low","medium"))
SMALL=org_routes.Route("openai","test-small",actors=("engineering",),efforts=("low",))


def service_module():
    if not all(find_spec(name) for name in ("fastapi","cryptography","psycopg","psycopg_pool")):
        raise SkipTest("Requires the hosted API dependencies.")
    from studio import cloud
    return cloud


class RouteTests(TestCase):
    def setUp(self):
        self.f=base.PrivateInference()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.swarm=self.f.swarm
        self.rev=21
        self.online=True
        self.local=[]
        self.reserved=[]
        self.during=None
        self.driver=org_routes.Adapter("synthetic-v1",lambda model,sector:self.online,self.infer)
        self.swarm.org_routes=(PLUS,LAB,SMALL)
        self.swarm.org_inference_adapters={"lab":self.driver}
        self.swarm.org_deployment="build-alpha"
        self.swarm.org_route_revision=lambda:self.rev
        self.control("stop")

    def infer(self,**payload):
        self.local.append(payload)
        with store.database(self.f.path) as db:
            self.reserved.append((org_runtime.allowance(db,self.f.f.now)["calls"],org_dispatch.answers(db,self.f.f.now)))
        if self.during:
            self.during()
        return base.PRIVATE,dict(input_tokens=8,output_tokens=3,input_tokens_details=dict(cached_tokens=2))

    def control(self,action,**fields):
        with store.database(self.f.path) as db:
            version=store.settings(db)["version"]
        request=dict(action=action,request_id=f"control-{version}",version=version,**fields)
        return organization.act(self.swarm,request,now=self.f.f.now)

    def settings(self):
        with store.database(self.f.path) as db:
            return org_routes.settings(db,self.swarm)

    def start(self,*routes,budget=3):
        approval=dict(revision=self.settings()["revision"],routes=[r.id for r in routes])
        self.control("start",budget=budget,inference_routes=approval)

    def offer(self,actor="coordinator"):
        with store.database(self.f.path) as db:
            return org_routes.offer(db,self.swarm,actor)

    def send(self,route=LAB,**changes):
        fields=dict(base.PROMPT,route=route.id)
        fields.update(changes)
        self.f.replies=[base.invocation(fields),base.http.response(base.END)]
        if not fields["route"] or fields["route"].startswith("openai:"):
            self.f.replies.insert(1,base.answer())
        return self.f.send()

    def test_all_42_keep_default_and_absent_config_does_no_lookup(self):
        self.swarm.org_routes=()
        self.swarm.org_route_revision=Mock(side_effect=AssertionError())
        self.control("start",budget=3)
        self.assertIsNone(self.settings())
        with store.database(self.f.path) as db:
            members=list(db.execute("SELECT * FROM org_members WHERE active"))
            self.assertEqual(len(members),42)
            for who in members:
                self.assertEqual(org_routes.member_models(db,self.swarm,who),(base.MODEL,))
        self.swarm.org_route_revision.assert_not_called()
        self.assertEqual(len(self.f.send()),3)
        self.assertNotIn("route",self.infer_fields())

    def infer_fields(self):
        return next(t for t in self.f.wire()[0]["tools"] if t.get("name")=="infer")["parameters"]["properties"]

    def reviewed_member(self,actor="coordinator"):
        from studio import org_reviews, org_growth
        now=self.f.f.now
        with store.database(self.f.path,write=True) as db:
            org_reviews.install(db)
            org_growth._record(db,now,actor,"owner_accept" if actor=="coordinator" else "repair",
                               "reviewed-artifact","Checked task","Independent acceptance.")
            proof=org_reviews._proof(db,actor,now)
            who=store.member(db,actor)
            self.assertIsNone(org_routes.reviewed(db,self.swarm,actor,now))
            self.assertFalse(org_reviews._advance(db,who,actor,now,proof,"Self"))
            self.assertTrue(org_reviews._advance(db,who,who["parent_id"] or "owner",now,proof,"Checked"))
            return proof

    def test_review_permits_one_durable_model_choice_and_no_automatic_upgrade(self):
        self.start(PLUS,LAB,budget=6)
        proof=self.reviewed_member()
        self.f.replies=[base.http.response(dict(base.END,preferred_model=PLUS.model)),base.http.response(base.END)]
        self.assertEqual(self.f.send(6)[0]["status"],"completed")
        first=self.f.wire()[0]
        self.assertEqual(first["model"],base.MODEL)
        self.assertEqual(first["text"]["format"]["schema"]["properties"]["preferred_model"]["enum"],
                         ["",base.MODEL,PLUS.model])
        self.f.f.now+=10
        self.assertEqual(self.f.send(6)[-1]["status"],"completed")
        second=self.f.wire()[-1]
        self.assertEqual(second["model"],PLUS.model)
        self.assertNotIn("preferred_model",second["text"]["format"]["schema"]["properties"])
        with store.database(self.f.path) as db:
            self.assertEqual([tuple(r) for r in db.execute("SELECT milestone,model FROM org_model_choices")],
                             [(proof,PLUS.model)])
        self.control("stop")
        self.control("start",budget=6)
        self.f.f.now+=10
        self.f.replies.append(base.http.response(base.END))
        self.assertEqual(self.f.send(6)[-1]["model"],base.MODEL)
        self.assertEqual(self.f.wire()[-1]["model"],base.MODEL)

    def test_withdrawn_approval_before_save_cannot_change_the_future_model(self):
        self.start(PLUS)
        self.reviewed_member()
        self.f.replies=[base.http.response(dict(base.END,preferred_model=PLUS.model))]
        self.f.after=lambda n:setattr(self,"rev",22)
        row,=self.f.send()
        self.assertEqual((row["status"],row["charged"]),("interrupted",1))
        self.rev=21
        with store.database(self.f.path) as db:
            profile=org_routes.reviewed(db,self.swarm,"coordinator",self.f.f.now)
            self.assertEqual((profile.model,profile.options),(base.MODEL,(base.MODEL,PLUS.model)))

    def test_private_helper_does_not_change_the_reviewed_parent(self):
        self.start(PLUS,LAB,budget=6)
        self.reviewed_member()
        self.f.replies=[base.http.response(dict(base.END,preferred_model=PLUS.model)),
                        base.invocation(dict(base.PROMPT,route=LAB.id)),base.http.response(base.END)]
        self.f.send(6)
        self.f.f.now+=5
        rows=self.f.send(6)
        self.assertEqual([r["model"] for r in rows],[base.MODEL,PLUS.model,LAB.model,PLUS.model])
        self.assertEqual([r["model"] for r in self.f.wire()],[base.MODEL,PLUS.model,PLUS.model])
        self.assertEqual(len(self.local),1)

    def test_owned_reviewed_model_never_crosses_to_a_colleague(self):
        self.start(PLUS,SMALL,budget=6)
        self.reviewed_member("engineering")
        self.f.replies=[base.http.response(dict(base.END,preferred_model=PLUS.model)),
                        base.http.response(base.END),base.http.response(base.END)]
        self.f.send(6,member="engineering")
        self.f.f.now+=5
        self.f.send(6)
        self.f.f.now+=5
        self.f.send(6,member="engineering")
        self.assertEqual([r["model"] for r in self.f.wire()],[base.MODEL,base.MODEL,PLUS.model])

    def test_proposals_need_owner_approval_each_start(self):
        self.assertEqual(self.settings()["active"],[])
        self.start(PLUS,LAB,SMALL)
        self.assertEqual(self.offer(),(PLUS,LAB))
        self.assertEqual(self.offer("engineering"),(PLUS,SMALL))
        self.assertFalse(self.offer("community"))
        self.assertFalse(self.offer("missing"))
        with store.database(self.f.path) as db:
            models=lambda actor:org_routes.member_models(db,self.swarm,actor)
            self.assertEqual(models("coordinator"),(base.MODEL,PLUS.model))
            self.assertEqual(models("engineering"),(base.MODEL,PLUS.model))
            self.assertEqual(models(dict(id="community",active=True,sector="studio")),(base.MODEL,))
        self.control("stop")
        self.assertEqual(self.settings()["active"],[])
        self.control("start",budget=3)
        self.assertFalse(self.offer())
        self.assertEqual(self.settings()["active"],[])
        self.f.send()
        self.assertNotIn("route",self.infer_fields())

    def test_stale_approval_rolls_back_start(self):
        old=self.settings()["revision"]
        self.rev+=1
        for revision,routes in [(old,[PLUS.id]),(self.settings()["revision"],["arbitrary:target"])]:
            with self.assertRaises(store.Conflict):
                self.control("start",budget=3,inference_routes=dict(revision=revision,routes=routes))
        for invalid in [True,[],{},dict(revision=old,routes=[PLUS.id,PLUS.id]),dict(revision=old,routes=[{}])]:
            with self.assertRaises(ValueError):
                self.control("start",budget=3,inference_routes=invalid)
        with store.database(self.f.path) as db:
            self.assertFalse(store.settings(db)["enabled"])
            self.assertFalse(org_runtime.api_authorized(db,self.swarm))
        self.start(PLUS)
        self.assertEqual(self.offer(),(PLUS,))

    def test_missing_adapter_unavailable_actor_or_wrong_team_never_proposed(self):
        self.swarm.org_routes=(PLUS,LAB,replace(SMALL,actors=("unknown",)),
                               replace(PLUS,model="bad-scope",actors=("community",)))
        self.online=False
        self.assertEqual([r["id"] for r in self.settings()["choices"]],[PLUS.id])
        self.swarm.org_inference_adapters={}
        self.online=True
        self.assertEqual([r["id"] for r in self.settings()["choices"]],[PLUS.id])
        self.swarm.org_inference_adapters={"lab":replace(self.driver,available=Mock(side_effect=RuntimeError()))}
        self.assertEqual([r["id"] for r in self.settings()["choices"]],[PLUS.id])
        self.swarm.org_deployment=""
        self.assertIsNone(self.settings())

    def test_openai_uses_original_team_key_and_restores_parent_model(self):
        self.start(PLUS,LAB,SMALL)
        rows=self.send(PLUS,effort="high")
        self.assertEqual([r["status"] for r in rows],["completed"]*3,rows)
        self.assertEqual([r["model"] for r in rows],[base.MODEL,PLUS.model,base.MODEL])
        self.assertEqual(self.infer_fields()["route"]["enum"],["",PLUS.id,LAB.id])
        self.assertEqual(self.f.routes,["studio"]*3)
        start,child,finish=self.f.wire()
        self.assertEqual(start["model"],finish["model"])
        self.assertEqual(child,dict(model=PLUS.model,input=base.PROMPT["input"],instructions=base.PROMPT["system"],
                                    reasoning=dict(effort="high"),max_output_tokens=1024,store=False))
        self.assertEqual(finish["input"][-1]["output"],base.PRIVATE)
        self.assertEqual(self.f.reserved,[(1,2),(2,1),(3,0)])
        with store.database(self.f.path) as db:
            self.assertEqual([org_routes.selected(db,r["id"]) for r in rows],[None,PLUS.id,None])
        self.assertFalse(self.local)

    def test_other_adapter_gets_only_authorized_plain_fields_and_one_metered_slot(self):
        self.start(LAB)
        rows=self.send()
        self.assertEqual([r["status"] for r in rows],["completed"]*3,rows)
        self.assertEqual([r["charged"] for r in rows],[1,1,1])
        self.assertEqual([r["model"] for r in rows],[base.MODEL,LAB.model,base.MODEL])
        self.assertEqual(rows[1]["effort"],"low")
        self.assertEqual(self.infer_fields()["route"]["enum"],["",LAB.id])
        self.assertEqual(self.f.routes,["studio"]*2)
        self.assertEqual(self.local,[dict(sector="studio",model=LAB.model,input=base.PROMPT["input"],
                                        system=base.PROMPT["system"],notes=[],effort="low",max_output_tokens=1024,
                                        timeout=90)])
        self.assertEqual(self.f.reserved,[(1,2),(3,0)])
        self.assertEqual(self.reserved,[(2,1)])
        self.assertEqual(self.f.wire()[-1]["input"][-1]["output"],base.PRIVATE)
        with store.database(self.f.path) as db:
            self.assertEqual(cloud_usage.summary(db,self.f.f.now)["cached"],2)
            self.assertEqual([org_routes.selected(db,r["id"]) for r in rows],[None,LAB.id,None])
            saved=" ".join(db.iterdump())
            for private in ("synthetic-team",base.PRIVATE,base.PROMPT["input"],base.PROMPT["system"],"opaque"):
                self.assertNotIn(private,saved)

    def test_unknown_name_is_rejected_without_a_fallback_provider(self):
        self.start(LAB)
        rows=self.send(replace(LAB,model="elsewhere"))
        self.assertFalse(self.local)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["status"],"failed")

    def test_blank_route_and_no_new_approval_preserve_parent(self):
        self.start(LAB)
        self.f.replies[0]=base.invocation(dict(base.PROMPT,route=""))
        rows=self.f.send()
        self.assertEqual([r["model"] for r in rows],[base.MODEL]*3)
        self.assertEqual(self.f.routes,["studio"]*3)
        self.assertFalse(self.local)
        with store.database(self.f.path) as db:
            self.assertFalse(any(org_routes.selected(db,r["id"]) for r in rows))

    def test_valid_approval_without_invocation_costs_one(self):
        self.start(PLUS,LAB)
        self.f.replies=[base.http.response(base.END)]
        row,=self.f.send()
        self.assertEqual((row["charged"],row["status"]),(1,"completed"))
        self.assertEqual(self.infer_fields()["route"]["enum"],["",PLUS.id,LAB.id])
        self.assertFalse(self.local)

    def test_explicit_notes_only_and_unsupported_inherited_effort_selects_low(self):
        self.f.notes()
        self.start(LAB)
        rows=self.send(effort="",query="saffron")
        self.assertNotIn(rows[0]["effort"],LAB.efforts)
        self.assertEqual(rows[1]["effort"],"low")
        self.assertEqual(self.local[0]["notes"],[dict(title="Saffron",body="The approved cover is blue.")])
        self.assertNotIn("Engineering-only",str(self.local))

    def test_offered_enum_cannot_be_overridden_with_destination_model_or_unsupported_effort(self):
        self.start(LAB)
        provider=self.f.f
        provider.http.getresponse.side_effect=None
        for updates in (dict(url="local"),dict(provider="lab"),dict(model="other"),dict(effort="xhigh"),
                        dict(route=PLUS.id),dict(route=False),dict(route="lab:other"),dict(actor="engineering")):
            fields=dict(dict(base.PROMPT,route=LAB.id),**updates)
            provider.http.getresponse.return_value=base.http.reply(base.invocation(fields))
            with self.subTest(fields=updates):
                error=provider.error(lookup=True,infer=True,routes=self.offer())
                self.assertEqual(error.usage,(125,34))
        self.assertFalse(self.local)

    def test_no_route_if_only_two_slots_remain(self):
        self.start(LAB,budget=2)
        self.f.replies=[base.invocation(dict(base.PROMPT,route=LAB.id))]
        row,=self.f.send(2)
        self.assertEqual((row["charged"],row["status"]),(1,"failed"))
        self.assertNotIn("infer",[t["name"] for t in self.f.wire()[0]["tools"]])
        self.assertFalse(self.local)

    def test_adapter_goes_offline_after_first_request(self):
        self.start(LAB)
        self.f.after=lambda n:setattr(self,"online",False)
        row,=self.send()
        self.assertEqual((row["charged"],row["status"],row["output_tokens"]),(1,"interrupted",34))
        self.assertFalse(self.local)
        self.assertFalse(self.offer())
        self.assertEqual(self.settings()["active"],[])

    def test_key_rotation_between_child_preparation_and_send(self):
        self.start(PLUS)
        self.f.before=lambda n:setattr(self,"rev",22) if n==2 else None
        rows=self.send(PLUS)
        self.assertEqual([(r["charged"],r["status"]) for r in rows],[(1,"completed"),(0,"interrupted")])
        self.assertEqual(len(self.f.wire()),1)
        self.assertEqual(self.settings()["active"],[])

    def test_changed_grants_during_child_keep_usage_but_disallow_final(self):
        self.start(LAB)
        def revoke():
            with store.database(self.f.path,write=True) as db:
                db.execute("UPDATE org_route_grants SET choices='[]'")
        self.during=revoke
        rows=self.send()
        self.assertEqual([(r["status"],r["output_tokens"]) for r in rows],[("completed",34),("interrupted",3)])
        self.assertEqual(len(self.f.wire()),1)
        self.assertFalse(self.offer())

    def test_owner_stop_during_adapter_keeps_usage_and_holds(self):
        self.start(LAB)
        self.during=lambda:self.control("stop")
        rows=self.send()
        self.assertEqual([(r["status"],r["output_tokens"]) for r in rows],[("completed",34),("interrupted",3)])
        self.assertEqual(len(self.f.wire()),1)
        with store.database(self.f.path) as db:
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})
            self.assertEqual(db.execute("SELECT turns FROM org_minds WHERE id='coordinator'").fetchone()[0],0)

    def test_changed_adapter_before_final_is_held(self):
        self.start(LAB)
        def replace_driver(n):
            if n==2:
                self.swarm.org_inference_adapters={"lab":replace(self.driver,revision="v2")}
        self.f.before=replace_driver
        rows=self.send()
        self.assertEqual([(r["status"],r["charged"]) for r in rows],
                         [("completed",1),("completed",1),("interrupted",0)])
        self.assertEqual(len(self.f.wire()),1)
        self.assertFalse(self.offer())

    def test_owner_stop_after_final_response_blocks_memory_commit(self):
        self.start(PLUS)
        self.f.after=lambda n:self.control("stop") if n==3 else None
        rows=self.send(PLUS)
        self.assertEqual([(r["status"],r["charged"]) for r in rows],
                         [("completed",1),("completed",1),("interrupted",1)])
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT turns FROM org_minds WHERE id='coordinator'").fetchone()[0],0)

    def test_adapter_timeout_after_send_is_not_replayed_on_restart(self):
        self.start(LAB)
        self.during=Mock(side_effect=TimeoutError("private adapter failure detail"))
        rows=self.send()
        self.assertEqual([(r["charged"],r["input_tokens"]) for r in rows],[(1,125),(1,None)])
        self.assertEqual(len(self.f.wire()),1)
        store.init(self.f.path,self.f.f.now+901)
        with store.database(self.f.path,write=True) as db:
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})
            self.assertNotIn("private adapter failure detail"," ".join(db.iterdump()))
            db.execute("UPDATE org_minds SET next_at=?,review_at=0 WHERE id!='coordinator'",(self.f.f.now+3600,))
        self.assertFalse(org_runtime.process_one(self.swarm,clock=lambda:self.f.f.now+901))
        self.assertEqual(len(self.local),1)

    def test_missing_adapter_usage_is_unconfirmed(self):
        self.swarm.org_inference_adapters={"lab":replace(self.driver,infer=Mock(return_value=("ok",None)))}
        self.start(LAB)
        rows=self.send()
        self.assertEqual([(r["charged"],r["status"]) for r in rows],[(1,"completed"),(1,"failed")])
        with store.database(self.f.path) as db:
            self.assertEqual(org_runtime.allowance(db,self.f.f.now)["awaiting"],1)
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})
        self.assertEqual(len(self.f.wire()),1)

    def test_settings_and_control_roundtrip_authorize_exact_subset_and_replay_once(self):
        # Only the outer storage and calendar metadata are synthetic. The signed-in
        # control handler itself commits the real Start, idempotency receipt and grants.
        cloud=service_module()
        service=cloud.Service.__new__(cloud.Service)
        service.swarm=self.swarm
        service.config=SimpleNamespace(workers=1,model=base.MODEL,deployment=self.swarm.org_deployment)
        metadata=dict(configured=True,revision=self.rev)
        service.vault=SimpleNamespace(metadata=lambda:metadata,routes=lambda:{"openai":metadata})
        service.presence=lambda:(self.f.f.now,True)
        pg=Mock()
        pg.execute.return_value.fetchone.return_value=None
        service.pool=SimpleNamespace(connection=lambda:nullcontext(pg))
        with patch("studio.cloud_maintenance.view",return_value={}),patch.object(cloud.cloud_media,"usage",return_value={}):
            before=service.settings()
            catalog=before["inference_routes"]
            self.assertEqual(catalog["active"],[])
            self.assertEqual([c["id"] for c in catalog["choices"]],[PLUS.id,LAB.id,SMALL.id])
            self.assertNotIn(self.driver.revision,json.dumps(catalog))
            data=dict(version=before["version"],request_id="owner-start",action="start",budget=3,
                      goal="Check the figures.",model=base.MODEL,key_revision=self.rev,confirm_spend=True,
                      inference_routes=dict(revision=catalog["revision"],routes=[LAB.id]))
            for changes,status in ((dict(key_revision=self.rev-1),409),(dict(confirm_spend=False),400),
                                   (dict(extra="lab"),400)):
                self.assertEqual(service.owner_action("control",dict(data,**changes),"").status_code,status)
            self.assertFalse(self.offer())
            answer=service.owner_action("control",dict(data),"")
            self.assertEqual(answer.status_code,200,answer.body)
            self.assertEqual(answer.body,service.owner_action("control",dict(data),"").body)
            self.assertEqual(service.settings()["inference_routes"]["active"],[LAB.id])
            self.control("stop")
            self.assertEqual(service.settings()["inference_routes"]["active"],[])
            self.assertEqual(service.owner_action("control",dict(data),"").body,answer.body)
            self.assertFalse(self.offer())

    def test_real_environment_loader_only_accepts_a_typed_catalog(self):
        cloud=service_module()
        raw='[{"provider":"openai","model":"test-plus","sectors":["studio","engineering"],"member":true}]'
        synthetic=dict(VERCEL_ENV="production",VERCEL_DEPLOYMENT_ID="synthetic",STUDIO_PORTAL_ORIGIN="fake",
                       CLOUD_GOOGLE_CLIENT_ID="unused",CLOUD_OWNER_EMAIL="unused",CLOUD_VAULT_KEY="unused",
                       CLOUD_API_MODEL=base.MODEL)
        with patch.dict("os.environ",synthetic,clear=True):
            self.assertEqual(cloud.Config.env().inference_routes,())
            with patch.dict("os.environ",dict(CLOUD_INFERENCE_ROUTES=raw)):
                self.assertEqual(cloud.Config.env().inference_routes,(PLUS,))
        spec=json.loads(raw)[0]
        malformed=[None,{},[1],[spec,spec],[dict(spec,sectors=[])],
                   [dict(spec,sectors=["ghost"])],[dict(spec,sectors=["studio","studio"])],
                   [dict(spec,provider="https://example.invalid")],[dict(spec,model="other:model")],
                   [dict(spec,model="name with spaces")],[dict(spec,provider="lab")],
                   [dict(spec,actors=["*"])],[dict(spec,member="yes")],[dict(spec,efforts=["low"])],
                   [dict(spec,member=False,efforts=["max"])],[dict(spec,credentials="hidden")],
                   [dict(spec,endpoint="local")],[dict(spec,model=f"test{i}") for i in range(9)]]
        for invalid in malformed:
            with self.subTest(invalid=invalid),self.assertRaisesRegex(ValueError,"deployment"):
                org_routes.parse(json.dumps(invalid))
        with self.assertRaises(ValueError):
            org_routes.parse(raw.replace('"provider":','"provider":"lab","provider":'))

    def test_engineering_child_keeps_engineering_credentials_and_actor_only_scope(self):
        self.start(LAB,SMALL)
        self.f.replies[0]=base.invocation(dict(base.PROMPT,route=SMALL.id))
        rows=self.f.send(member="engineering")
        self.assertEqual([r["status"] for r in rows],["completed"]*3,rows)
        self.assertEqual(self.f.routes,["engineering"]*3)
        self.assertEqual(self.infer_fields()["route"]["enum"],["",SMALL.id])
        self.assertEqual([r["model"] for r in rows],[base.MODEL,SMALL.model,base.MODEL])
        with store.database(self.f.path) as db:
            self.assertEqual(org_routes.member_models(db,self.swarm,"engineering"),(base.MODEL,))

    def test_official_sdk_roundtrip_preserves_all_three_request_shapes(self):
        try:
            import httpx2
            import openai
        except ImportError:
            self.skipTest("Needs the worker's OpenAI SDK.")
        self.start(PLUS,LAB)
        self.send(PLUS)
        packets=self.f.wire()
        sent=[]
        def handle(request):
            self.assertEqual(request.url.path,"/v1/responses")
            index=len(sent)
            sent.append(json.loads(request.content))
            self.assertEqual(sent[-1],packets[index])
            return httpx2.Response(200,json=dict(self.f.replies[index],id=f"resp_{index}",object="response",
                                                created_at=self.f.f.now,model=sent[-1]["model"]))
        client=httpx2.Client(transport=httpx2.MockTransport(handle))
        with openai.OpenAI(api_key="mock",http_client=client,max_retries=0) as sdk:
            replies=[sdk.responses.create(**packet) for packet in packets]
        self.assertEqual(len(sent),3)
        self.assertEqual(json.loads(replies[0].output[-1].arguments)["route"],PLUS.id)
        self.assertEqual(replies[1].model,PLUS.model)
        self.assertEqual(replies[2].model,base.MODEL)

    def test_replacing_the_provider_before_send_suppresses_child(self):
        self.start(LAB)
        from studio import cloud_provider
        original=cloud_provider.Provider.infer
        def remount(provider,*args,**kwargs):
            self.swarm.org_inference_adapters={"lab":replace(self.driver,infer=Mock())}
            return original(provider,*args,**kwargs)
        with patch.object(cloud_provider.Provider,"infer",remount):
            rows=self.send()
        self.assertEqual([(r["charged"],r["status"]) for r in rows],[(1,"completed"),(0,"interrupted")])
        self.assertFalse(self.local)
        self.swarm.org_inference_adapters["lab"].infer.assert_not_called()

    def test_over_limit_reply_is_held_with_cost(self):
        counts=dict(input_tokens=8,output_tokens=1025)
        self.swarm.org_inference_adapters={"lab":replace(self.driver,infer=Mock(return_value=("ok",counts)))}
        self.start(LAB)
        rows=self.send()
        self.assertEqual([(r["status"],r["output_tokens"]) for r in rows],[("completed",34),("failed",1025)])
        self.assertEqual(len(self.f.wire()),1)

    def test_unsupported_model_cannot_use_default_key_on_expired_approval(self):
        self.start(PLUS,LAB)
        self.swarm.org_deployment="build-beta"
        self.assertFalse(self.offer())
        self.assertEqual(self.settings()["active"],[])
        with store.database(self.f.path) as db:
            self.assertEqual(org_routes.member_models(db,self.swarm,"coordinator"),(base.MODEL,))
        self.assertFalse(self.f.wire())

    def test_actor_grant_does_not_follow_a_manager_replacement(self):
        direct=replace(PLUS,sectors=("engineering",),actors=("protocol",))
        self.swarm.org_routes=(direct,)
        self.start(direct)
        self.assertEqual(self.offer("protocol"),(direct,))
        self.assertFalse(self.offer("engineering"))
        with store.database(self.f.path,write=True) as db:
            prior=store.member(db,"protocol")
            successor=store.retire(db,self.f.f.now+1,prior,"Rotation.",True,owner=True)
        self.assertFalse(self.offer(prior))
        self.assertFalse(self.offer(successor))
        self.assertIsNone(self.settings())

    def test_same_registry_cold_open_retains_scope_but_worker_without_adapter_cannot_forward(self):
        self.start(LAB)
        store.init(self.f.path,self.f.f.now+1)
        self.swarm.org_inference_adapters={}
        self.assertEqual(self.settings()["active"],[])
        self.assertFalse(self.offer())
        self.swarm.org_inference_adapters={"lab":replace(self.driver)}
        self.assertEqual(self.offer(),(LAB,))
        self.assertEqual(self.settings()["active"],[LAB.id])
        self.assertEqual([r["status"] for r in self.send()],["completed"]*3)
        self.assertEqual(len(self.local),1)

    def test_disabled_target_during_last_response_preserves_usage_and_suppresses_memory(self):
        self.start(LAB)
        self.f.after=lambda n:setattr(self,"online",False) if n==2 else None
        rows=self.send()
        self.assertEqual([(r["status"],r["output_tokens"]) for r in rows],
                         [("completed",34),("completed",3),("interrupted",34)])
        with store.database(self.f.path) as db:
            self.assertEqual(db.execute("SELECT turns FROM org_minds WHERE id='coordinator'").fetchone()[0],0)
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
