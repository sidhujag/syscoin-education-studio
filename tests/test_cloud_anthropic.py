"""Real hosted worker and route control. Both HTTPS transports are local fakes."""
from dataclasses import replace
import json
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import cloud_anthropic as claude, cloud_infer, cloud_usage, model as limits
from studio import org_dispatch, org_knowledge, org_routes, org_runtime, org_store as store
from tests import test_cloud_routes as routes, test_cloud_infer as base


MODEL="claude-sonnet-5-5"
ROUTE=org_routes.Route("anthropic",MODEL,sectors=("studio",),actors=("coordinator",),efforts=("low","high"))
KEY="sk-ant-"+"api03-"+("example"*5)
ENV={"CLOUD_ANTHROPIC_API_KEY":KEY}
USAGE=dict(input_tokens=5,cache_creation_input_tokens=3,cache_read_input_tokens=4,output_tokens=17)


def message(**changes):
    return dict(dict(type="message",id="msg_synthetic",role="assistant",model=MODEL,stop_reason="end_turn",
           content=[dict(type="thinking",thinking="internal-only",signature="secret-signature"),
                    dict(type="text",text="68, "),dict(type="text",text="verified in a separate calculation.")],
           usage=USAGE),**changes)


class Transport(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Offline only")))
        self.conn=self.enterContext(patch.object(claude,"HTTPSConnection"))
        self.driver=claude.adapter((ROUTE,),dict(ENV))
        self.call=cloud_infer.Inference(**base.PROMPT,call_id="call",items=[],route=ROUTE.id)

    def invoke(self):
        return cloud_infer.adapted(self.driver,"studio",self.call,MODEL,"low",[],lambda:True)

    def test_public_contract_needs_no_credentials_or_provider_call(self):
        a=claude.contract()
        self.assertEqual(a["models"][MODEL],["low","medium","high","xhigh"])
        self.assertFalse(a["tools"] or a["stream"])
        self.assertEqual(a["limits"]["max_tokens"],cloud_infer.LIMIT)
        self.assertEqual(a["version"],"2026-10-21")
        a["models"].clear()
        self.assertIn(MODEL,claude.contract()["models"])
        self.assertNotIn(KEY,repr(self.driver)+json.dumps(claude.contract()))
        env=Mock()
        self.assertIsNone(claude.adapter((),env))
        self.assertIsNone(claude.adapter((routes.LAB,),env))
        env.get.assert_not_called()
        self.conn.assert_not_called()

    def test_unsupported_or_absent_configuration_never_enables_a_route(self):
        for env in ({},{"ANTHROPIC_API_KEY":KEY},dict(CLOUD_ANTHROPIC_API_KEY="invalid"),
                    dict(CLOUD_ANTHROPIC_API_KEY=KEY.replace("api03","oat01")),
                    dict(CLOUD_ANTHROPIC_API_KEY=KEY+"\n")):
            self.assertIsNone(claude.adapter((ROUTE,),env))
        for route in (replace(ROUTE,model="latest"),replace(ROUTE,model="claude-sonnet-4-6",efforts=("xhigh",))):
            self.assertIsNone(claude.adapter((route,),ENV))
        self.assertTrue(self.driver.available(MODEL,"studio"))
        self.assertFalse(self.driver.available(MODEL,"engineering"))
        self.assertFalse(self.driver.available("other","studio"))
        self.conn.assert_not_called()

    def test_input_guards_run_before_any_connection(self):
        payload=dict(sector="studio",model=MODEL,system="",input="test",notes=[],effort="low",
                     max_output_tokens=1024,timeout=90)
        for update in (dict(input=KEY),dict(model="other"),dict(sector="engineering"),dict(effort="xhigh"),
                       dict(timeout=91),dict(max_output_tokens=1025),dict(input="X"*3001),
                       dict(notes=[dict(title="one",body="ok",source="private")]),
                       dict(notes=[dict(title="one",body=KEY)]),dict(notes=[dict(title="",body="x")]*7)):
            with self.subTest(update=tuple(update)),self.assertRaises(ValueError):
                self.driver.infer(**dict(payload,**update))
        self.conn.assert_not_called()

    def test_invalid_or_incomplete_outputs_are_withheld_with_known_usage(self):
        for doc in (message(stop_reason="max_tokens"),message(stop_reason="pause_turn"),message(stop_reason="refusal"),
                    message(model="other"),message(role="user"),message(content=[]),
                    message(content=[dict(type="text",text=KEY)]),
                    message(content=[dict(type="text",text="partial"),dict(type="tool_use")]),
                    message(content=[dict(type="thinking",thinking="private")]),
                    message(content=[dict(type="text",text="x"*8193)])):
            self.conn.return_value.getresponse.return_value=base.http.reply(doc)
            with self.assertRaises(limits.StepError) as caught:
                self.invoke()
            self.assertEqual(caught.exception.usage,(12,17))
            self.assertNotIn(KEY,str(caught.exception))
        self.assertEqual(self.conn.return_value.request.call_count,10)

    def test_malformed_receipts_and_redirects_never_retry_or_surface_content(self):
        for code,data in ((302,{}),(401,dict(error=KEY)),(429,{}),(503,{}),
                          (200,b'{"usage":{}, "usage":{}}'),(200,b'x'*(limits.MAX_RESPONSE_BYTES+1)),
                          (200,message(usage={})),(200,message(usage=dict(USAGE,cache_read_input_tokens=True))),
                          (200,message(usage=dict(USAGE,cache_creation_input_tokens=-3)))):
            self.conn.reset_mock()
            self.conn.return_value.getresponse.return_value=base.http.reply(data,status=code)
            with self.assertRaises(limits.StepError) as caught:
                self.invoke()
            self.assertTrue(caught.exception.uncertain)
            self.assertNotIn(KEY,str(caught.exception))
            self.conn.assert_called_once_with("api.anthropic.com",timeout=90)
            self.conn.return_value.request.assert_called_once()
            self.conn.return_value.close.assert_called_once()

    def test_supported_models_forward_selected_effort_verbatim(self):
        for model,efforts in claude.contract()["models"].items():
            driver=claude.adapter((replace(ROUTE,model=model,efforts=tuple(efforts)),),ENV)
            for effort in efforts:
                self.conn.return_value.getresponse.return_value=base.http.reply(message(model=model))
                text,usage=driver.infer(sector="studio",model=model,system="",input="Écho",notes=[],
                                       max_output_tokens=128,timeout=4,effort=effort)
                request=json.loads(self.conn.return_value.request.call_args.kwargs["body"])
                self.assertEqual((request["model"],request["output_config"]["effort"],request["max_tokens"]),
                                 (model,effort,128))
                self.assertEqual(text,base.PRIVATE)
                self.assertEqual(usage["input_tokens"],12)

    def test_late_or_error_responses_keep_receipts_and_withhold_text(self):
        for status,seconds,data,tokens in ((200,91,message(),17),(503,1,dict(usage=USAGE),17),
                 (200,1,message(error=dict(message="cannot complete")),17),
                 (200,1,message(usage=dict(USAGE,output_tokens=1025)),1025)):
            self.conn.return_value.getresponse.return_value=base.http.reply(data,status=status)
            with patch.object(claude,"monotonic",side_effect=[0,seconds]),self.assertRaises(limits.StepError) as caught:
                self.invoke()
            self.assertEqual(caught.exception.usage,(12,tokens))

    def test_cache_fields_can_be_absent_without_implying_a_measured_hit_rate(self):
        self.conn.return_value.getresponse.return_value=base.http.reply(message(usage=dict(input_tokens=7,output_tokens=1)))
        text,counts=self.invoke()
        self.assertEqual((text,counts),(base.PRIVATE,(7,1)))
        self.assertEqual((counts.cached,counts.written),(None,None))

    def test_service_mount_uses_only_the_named_deployment_setting(self):
        cloud=routes.service_module()
        cfg=cloud.Config(origin="https://studio.invalid",google_id="",owner="",viewers=(),encryption="A"*43,
                         model=base.MODEL,inference_routes=(ROUTE,),deployment="demo")
        with patch.object(cloud,"Workspace",return_value=Mock(record_namespace="fixture")),patch.object(cloud.cloud_identity,"Identity"), \
                patch.object(cloud.cloud_vault,"Vault"),patch.dict("os.environ",{},clear=True):
            self.assertFalse(cloud.Service(cfg,None).swarm.org_inference_adapters)
            with patch.dict("os.environ",ENV):
                self.assertFalse(cloud.Service(replace(cfg,inference_routes=()),None).swarm.org_inference_adapters)
                self.assertFalse(cloud.Service(cfg,None,inference_adapters={}).swarm.org_inference_adapters)
                service=cloud.Service(cfg,None)
                self.assertEqual(service.swarm.org_inference_adapters["anthropic"].revision,self.driver.revision)
                self.assertNotIn(KEY,repr(service.config))
        self.conn.assert_not_called()


class Worker(TestCase):
    def setUp(self):
        self.j=routes.RouteTests()
        self.addCleanup(self.j.doCleanups)
        self.j.setUp()
        self.s=self.j.swarm
        self.env=dict(ENV,ANTHROPIC_BASE_URL="https://other.invalid",HTTPS_PROXY="https://proxy.invalid")
        self.s.org_routes=(ROUTE,)
        self.mount()
        self.conn=self.enterContext(patch.object(claude,"HTTPSConnection"))
        self.http=self.conn.return_value
        self.http.getresponse.return_value=base.http.reply(message())

    def mount(self):
        self.s.org_inference_adapters={"anthropic":claude.adapter(self.s.org_routes,self.env)}

    def test_one_child_plain_text_only_measured_and_original_parent_restored(self):
        self.j.f.notes()
        self.j.start(ROUTE)
        self.assertFalse(self.j.offer("engineering"))
        rows=self.j.send(ROUTE)
        self.assertEqual([r["model"] for r in rows],[base.MODEL,MODEL,base.MODEL])
        self.assertEqual([(r["charged"],r["status"]) for r in rows],[(1,"completed")]*3)
        self.assertEqual((rows[1]["input_tokens"],rows[1]["output_tokens"]),(12,17))
        self.conn.assert_called_once_with("api.anthropic.com",timeout=90)
        self.http.set_debuglevel.assert_called_once_with(0)
        self.http.request.assert_called_once()
        req=self.http.request.call_args
        self.assertEqual(req.args,("POST","/v1/messages"))
        self.assertEqual(req.kwargs["headers"],{"Authorization":"Bearer "+KEY,"anthropic-version":"2026-10-21",
                                                "Content-Type":"application/json"})
        self.assertEqual(json.loads(req.kwargs["body"]),dict(model=MODEL,system=base.PROMPT["system"],stream=False,
                max_tokens=1024,output_config=dict(effort="low"),
                messages=[dict(role="user",content=[dict(type="text",text=base.PROMPT["input"])])]))
        initial,final=self.j.f.wire()
        self.assertEqual(initial["model"],final["model"])
        self.assertEqual(final["input"][-1]["output"],base.PRIVATE)
        self.assertNotIn("internal-only",str(final))
        self.assertNotIn("secret-signature",str(final))
        with store.database(self.j.f.path) as db:
            self.assertEqual(org_routes.member_models(db,self.s,"coordinator"),(base.MODEL,))
            self.assertEqual([org_routes.selected(db,r["id"]) for r in rows],[None,ROUTE.id,None])
            summary=cloud_usage.summary(db,self.j.f.f.now)
            self.assertEqual((summary["cached"],summary["writes"],summary["unknown"]),(4,3,0))
            saved=" ".join(db.iterdump())
            self.assertNotIn(KEY,saved+str(self.j.f.wire())+str(self.j.settings()))
            self.assertNotIn(base.PRIVATE,saved)

    def test_only_explicit_query_includes_visible_titles_and_bodies(self):
        self.j.f.notes()
        self.j.start(ROUTE)
        self.j.send(ROUTE,system="",query="saffron",effort="high")
        body=json.loads(self.http.request.call_args.kwargs["body"])
        self.assertNotIn("system",body)
        note,prompt=body["messages"][0]["content"]
        self.assertEqual(json.loads(note["text"]),dict(notes=[dict(title="Saffron",body="The approved cover is blue.")]))
        self.assertEqual(prompt,dict(type="text",text=base.PROMPT["input"]))
        self.assertNotIn("Engineering-only",str(body))

    def test_changed_authorization_rolls_back_start_and_disables_cold_reuse(self):
        stale=self.j.settings()["revision"]
        self.env["CLOUD_ANTHROPIC_API_KEY"]=KEY+"updated"
        self.assertIsNone(self.j.settings())
        self.mount()
        self.assertNotEqual(self.j.settings()["revision"],stale)
        with self.assertRaises(store.Conflict):
            self.j.control("start",budget=3,inference_routes=dict(revision=stale,routes=[ROUTE.id]))
        with store.database(self.j.f.path) as db:
            self.assertFalse(store.settings(db)["enabled"] or org_runtime.api_authorized(db,self.s))
        self.j.start(ROUTE)
        self.assertEqual(self.j.offer(),(ROUTE,))
        self.env.update(ENV)
        self.mount()
        self.assertFalse(self.j.offer())
        self.conn.assert_not_called()

    def test_stop_requires_new_approval_and_ungranted_route_never_falls_back(self):
        self.j.start(ROUTE)
        self.j.control("stop")
        self.j.control("start",budget=3)
        self.assertFalse(self.j.offer())
        row,=self.j.send(ROUTE)
        self.assertEqual((row["status"],row["charged"]),("failed",1))
        self.assertEqual(len(self.j.f.wire()),1)
        self.conn.assert_not_called()

    def test_blank_selection_keeps_the_entire_turn_on_the_ordinary_model(self):
        self.j.start(ROUTE)
        self.j.f.replies=[base.invocation(dict(base.PROMPT,route="")),base.answer(),base.http.response(base.END)]
        self.assertEqual([r["model"] for r in self.j.f.send()],[base.MODEL]*3)
        self.conn.assert_not_called()

    def test_disappearing_grant_during_parent_stops_before_any_external_call(self):
        self.j.start(ROUTE)
        self.j.f.after=lambda _:self.env.clear()
        row,=self.j.send(ROUTE)
        self.assertEqual((row["status"],row["charged"]),("interrupted",1))
        self.conn.assert_not_called()

    def test_stop_during_child_retains_only_usage(self):
        self.j.start(ROUTE)
        def stop():
            self.j.control("stop")
            return base.http.reply(message())
        self.http.getresponse.side_effect=stop
        rows=self.j.send(ROUTE)
        self.assertEqual([(r["status"],r["output_tokens"]) for r in rows],[("completed",34),("interrupted",17)])
        self.assertEqual(len(self.j.f.wire()),1)
        self.http.request.assert_called_once()
        self.held()

    def test_withdrawn_note_cannot_feed_final_answer(self):
        mine,_=self.j.f.notes()
        self.j.start(ROUTE)
        def withdraw():
            with store.database(self.j.f.path,write=True) as db:
                org_knowledge.withdraw(db,mine,now=self.j.f.f.now)
            return base.http.reply(message())
        self.http.getresponse.side_effect=withdraw
        rows=self.j.send(ROUTE,query="saffron")
        self.assertEqual((rows[-1]["status"],rows[-1]["output_tokens"]),("interrupted",17))
        self.assertEqual(len(self.j.f.wire()),1)
        self.held()

    def held(self):
        with store.database(self.j.f.path) as db:
            self.assertEqual(org_dispatch.blocked(db),{"coordinator"})
            saved=" ".join(db.iterdump())
            self.assertNotIn(KEY,saved)
            self.assertNotIn(base.PRIVATE,saved)
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())

    def test_timeout_charged_once_and_held_across_restart(self):
        self.j.start(ROUTE)
        self.http.getresponse.side_effect=TimeoutError(KEY)
        rows=self.j.send(ROUTE)
        self.assertEqual([(r["charged"],r["input_tokens"]) for r in rows],[(1,125),(1,None)])
        self.assertEqual(len(self.j.f.wire()),1)
        later=self.j.f.f.now+901
        store.init(self.j.f.path,later)
        self.mount()
        with store.database(self.j.f.path,write=True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=0 WHERE id!='coordinator'",(later+3600,))
        self.assertFalse(org_runtime.process_one(self.s,clock=lambda:later))
        self.http.request.assert_called_once()
        self.held()

    def test_refused_reply_preserves_usage_without_producing_a_followup(self):
        self.j.start(ROUTE)
        self.http.getresponse.return_value=base.http.reply(message(stop_reason="refusal"))
        rows=self.j.send(ROUTE)
        self.assertEqual([(r["charged"],r["output_tokens"]) for r in rows],[(1,34),(1,17)])
        self.assertEqual(rows[-1]["status"],"failed")
        self.assertEqual(len(self.j.f.wire()),1)
        self.http.request.assert_called_once()
        self.held()

    def test_without_space_for_both_child_and_parent_no_external_send_is_possible(self):
        self.j.start(ROUTE,budget=2)
        self.j.f.replies=[base.invocation(dict(base.PROMPT,route=ROUTE.id))]
        row,=self.j.f.send(2)
        self.assertEqual((row["charged"],row["status"]),(1,"failed"))
        self.assertNotIn("infer",[t["name"] for t in self.j.f.wire()[0]["tools"]])
        self.conn.assert_not_called()

    def test_different_member_cannot_send_to_the_approved_external_model(self):
        self.j.start(ROUTE)
        self.j.f.replies=[base.invocation(dict(base.PROMPT,route=ROUTE.id))]
        row,=self.j.f.send(member="engineering")
        self.assertEqual((row["charged"],row["status"]),(1,"failed"))
        self.assertEqual(len(self.j.f.wire()),1)
        self.conn.assert_not_called()
