"""Actual wire fixtures for one completed normal text or explicit native call."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_models as models
from studio import model
from tests import provider_fixtures as http

FUNCTIONS=(dict(type="function",name="task_update",strict=True,description="Update the current task.",
                parameters=dict(type="object",properties=dict(body=dict(type="string")),required=["body"],additionalProperties=False)),)
ARGS={"body":"Task verified."}
TEXT="I am done, but this is only my private response."

class NativeTurn(TestCase):
    def response(self, provider, call=None, text=TEXT):
        if provider=="openai":
            output=[dict(type="message",role="assistant",status="completed",content=[dict(type="output_text",text=text)])] if text else []
            if call:
                output.append(dict(type="function_call",status="completed",call_id="call-1",name=call,arguments=json.dumps(ARGS)))
            return http.response(output=output)
        if provider=="anthropic":
            content=[dict(type="text",text=text)] if text else []
            if call:
                content.append(dict(type="tool_use",id="call-1",name=call,input=ARGS))
            return dict(type="message",role="assistant",model="claude-sonnet-5-5",stop_reason="tool_use" if call else "end_turn",
                        content=content,usage=dict(input_tokens=10,output_tokens=8))
        message=dict(role="assistant",content=text)
        if call:
            message["tool_calls"]=[dict(id="call-1",type="function",function=dict(name=call,arguments=json.dumps(ARGS)))]
        return dict(model="cpu",choices=[dict(finish_reason="tool_calls" if call else "stop",message=message)],
                    usage=dict(prompt_tokens=10,completion_tokens=8))

    def invoke(self, provider, response, functions=FUNCTIONS):
        route,transport,kw={
            "openai":("openai:test","studio.client_provider.HTTPSConnection",dict(key="fictional-native-key")),
            "anthropic":("anthropic:claude-sonnet-5-5","studio.agent_models.HTTPSConnection",dict(key="fictional-native-key")),
            "llama":("llama:cpu","studio.agent_models.HTTPConnection",dict(port=8090)),
        }[provider]
        with patch(transport) as connection:
            client=connection.return_value;client.getresponse.return_value=http.reply(response)
            turn,usage=models.complete(route,"Synthetic prompt",effort="low",functions=functions,**kw)
            wire=json.loads(client.request.call_args.kwargs["body"])
            self.assertNotIn("response_format",wire)
            if provider=="llama":
                self.assertEqual(wire["reasoning_format"],"deepseek")
            else:
                self.assertNotIn("reasoning_format",wire)
            self.assertNotIn("text",wire)
            self.assertNotIn("Return only one JSON object",str(wire))
            self.assertTrue(wire["tools"])
            parallel=any(t["name"] in ("remember_reflection","manage_observations") for t in functions)
            if provider=="anthropic":
                self.assertEqual(wire["tool_choice"]["disable_parallel_tool_use"],not parallel)
            else:
                self.assertEqual(wire["parallel_tool_calls"],parallel)
            self.assertGreater(usage[0],0)
            return turn

    def test_plain_text_never_becomes_a_call_and_explicit_call_keeps_natural_text(self):
        for provider in ("openai","anthropic","llama"):
            with self.subTest(provider=provider):
                self.assertEqual(self.invoke(provider,self.response(provider)),models.NativeTurn(TEXT))
                call=self.invoke(provider,self.response(provider,"task_update"))
                self.assertEqual(call,models.NativeTurn(TEXT,dict(id="call-1",name="task_update",arguments=ARGS)))
                self.assertEqual(self.invoke(provider,self.response(provider,"task_update",text="")).text,"")

    def test_optional_studio_inputs_are_strict_on_wire_and_sparse_on_selection(self):
        from studio import agent_apps, agent_iterative, agent_studio_turn as studio
        tool=agent_apps.native_tool_profile("browse","Browse","Read a page.",
            inputs=dict(topic=dict(type="string"),offset=dict(type="integer"),reverse=dict(type="boolean")),
            required=("topic",))
        plan=dict(studio="call",tool=tool)
        for local in (False,True):
            choice=agent_iterative.Choice({"studio:1":plan},{},{},0,0,"fixture",local_ids=("obs",) if local else ())
            functions=choice.native_contract()
            name,field=("studio_action","input") if local else ("work_tool","text")
            schema=next(t["parameters"] for t in models.strict_functions(functions) if t["name"]==name)["properties"][field]
            shape=schema if local else schema["anyOf"][-1]
            self.assertEqual(set(shape["required"]),set(tool["inputSchema"]["properties"]))
            for values in ({},{"offset":0},{"reverse":False},{"offset":42,"reverse":True}):
                sparse=dict(topic="Harbour",**values)
                for supplied in (sparse,dict(offset=None,reverse=None)|sparse):
                    args=dict(choice="studio:1",**{field:supplied},**({} if local else {"next":"keep"}))
                    for provider in ("openai","anthropic","llama"):
                        response=self.response(provider,name)
                        if provider=="openai":
                            response["output"][-1]["arguments"]=json.dumps(args)
                        elif provider=="anthropic":
                            response["content"][-1]["input"]=args
                        else:
                            response["choices"][0]["message"]["tool_calls"][0]["function"]["arguments"]=json.dumps(args)
                        turn=self.invoke(provider,response,functions)
                        saved=choice.native_unpack(turn)[1]["studio_selection"]
                        self.assertEqual(saved,sparse)
                        self.assertEqual(studio.select(plan,saved)["arguments"],saved)
            for invalid in (dict(supplied,topic=None),dict(supplied,extra=None),dict(supplied,offset="42")):
                with self.assertRaises(ValueError):
                    models.native_turn("",dict(name=name,id="bad",arguments=dict(args,**{field:invalid})),functions)
        self.assertEqual(studio.selection_schema(plan)["required"],["topic"])
        with self.assertRaises(ValueError):
            studio.select(plan,dict(topic="Harbour",offset=None))

    def test_optional_reflection_can_accompany_one_task_but_never_two_effects(self):
        reflection=dict(type="function",name="remember_reflection",strict=True,description="Keep a private lesson.",
                        parameters=dict(type="object",properties=dict(insight=dict(type="string")),required=["insight"],additionalProperties=False))
        functions=(*FUNCTIONS,reflection)
        task=dict(id="call-1",name="task_update",arguments=ARGS)
        private=dict(id="call-reflect",name="remember_reflection",arguments=dict(insight="Private evidence."))
        for provider in ("openai","anthropic","llama"):
            for second in (private,dict(task,id="call-2")):
                with self.subTest(provider=provider,second=second["name"]):
                    response=self.response(provider,"task_update")
                    if provider=="openai":
                        response["output"].append(dict(type="function_call",status="completed",
                            call_id=second["id"],name=second["name"],arguments=json.dumps(second["arguments"])))
                    elif provider=="anthropic":
                        response["content"].append(dict(type="tool_use",id=second["id"],name=second["name"],input=second["arguments"]))
                    else:
                        response["choices"][0]["message"]["tool_calls"].append(dict(id=second["id"],type="function",
                            function=dict(name=second["name"],arguments=json.dumps(second["arguments"]))))
                    if second is private:
                        self.assertEqual(self.invoke(provider,response,functions),models.NativeTurn(TEXT,(task,private)))
                    else:
                        with self.assertRaises(model.StepError):
                            self.invoke(provider,response,functions)
        with self.assertRaises(ValueError):
            models.native_turn(TEXT,[task,dict(private,id=task["id"])],functions)

    def test_optional_local_management_and_reflection_can_accompany_one_actual_effect(self):
        def offer(name,field):
            return dict(type="function",name=name,strict=True,description="Use the offered actual function.",
                parameters=dict(type="object",properties={field:dict(type="string")},required=[field],additionalProperties=False))
        manage=offer("manage_observations","discard")
        reflection=offer("remember_reflection","insight")
        other=offer("another_effect","body")
        functions=(*FUNCTIONS,manage,reflection,other)
        task=dict(id="call-1",name="task_update",arguments=ARGS)
        local=dict(id="local-1",name="manage_observations",arguments=dict(discard="source:one"))
        note=dict(id="local-2",name="remember_reflection",arguments=dict(insight="Own lesson."))
        external=dict(id="call-2",name="another_effect",arguments=ARGS)
        def response(provider,extras):
            answer=self.response(provider,"task_update")
            for call in extras:
                if provider=="openai":
                    answer["output"].append(dict(type="function_call",status="completed",call_id=call["id"],
                        name=call["name"],arguments=json.dumps(call["arguments"])))
                elif provider=="anthropic":
                    answer["content"].append(dict(type="tool_use",id=call["id"],name=call["name"],input=call["arguments"]))
                else:
                    answer["choices"][0]["message"]["tool_calls"].append(dict(type="function",id=call["id"],
                        function=dict(name=call["name"],arguments=json.dumps(call["arguments"]))))
            return answer
        for provider in ("openai","anthropic","llama"):
            with self.subTest(provider=provider):
                self.assertEqual(self.invoke(provider,response(provider,[local,note]),functions),
                    models.NativeTurn(TEXT,(task,local,note)))
                self.assertEqual(self.invoke(provider,response(provider,[local]),(*FUNCTIONS,manage)),
                    models.NativeTurn(TEXT,(task,local)))
                malformed=dict(local,arguments=dict(discard=21))
                self.assertEqual(self.invoke(provider,response(provider,[malformed,note]),functions),
                    models.NativeTurn(TEXT,(task,note),("manage_observations",)))
                for extras,offered in (([local,note,external],functions),
                                       ([local,dict(local,id="local-3")],functions),
                                       ([dict(local,id=task["id"])],functions),
                                       ([local],FUNCTIONS)):
                    with self.assertRaises(model.StepError):
                        self.invoke(provider,response(provider,extras),offered)

    def test_malformed_optional_reflection_does_not_cancel_valid_task_or_text(self):
        reflection=dict(type="function",name="remember_reflection",strict=True,description="Keep a private lesson.",
                        parameters=dict(type="object",properties=dict(insight=dict(type="string")),required=["insight"],additionalProperties=False))
        functions=(*FUNCTIONS,reflection)
        task=dict(id="call-1",name="task_update",arguments=ARGS)
        bad=dict(insight=42)
        for provider in ("openai","anthropic","llama"):
            response=self.response(provider,"task_update")
            if provider=="openai":
                response["output"].append(dict(type="function_call",status="completed",call_id="optional",name="remember_reflection",arguments=json.dumps(bad)))
            elif provider=="anthropic":
                response["content"].append(dict(type="tool_use",id="optional",name="remember_reflection",input=bad))
            else:
                response["choices"][0]["message"]["tool_calls"].append(dict(id="optional",type="function",
                    function=dict(name="remember_reflection",arguments=json.dumps(bad))))
            self.assertEqual(self.invoke(provider,response,functions),models.NativeTurn(TEXT,task,("remember_reflection",)))

    def typed_reasoning(self, provider, response):
        hidden="<think>Fictional provider reasoning marker</think>"
        if provider=="openai":
            response["output"].insert(0,dict(type="reasoning",summary=[dict(type="summary_text",text=hidden)]))
        elif provider=="anthropic":
            response["content"][:0]=[dict(type="thinking",thinking=hidden),dict(type="redacted_thinking",data=hidden)]
        else:
            response["choices"][0]["message"]["reasoning_content"]=hidden
        return response

    def test_native_completion_excludes_interim_commentary_and_private_reasoning(self):
        commentary=dict(type="message",role="assistant",phase="commentary",status="completed",
                        content=[dict(type="output_text",text="Interim-not-final")])
        for call in (None,"task_update"):
            response=self.response("openai",call,text=TEXT if call is None else "")
            response["output"].insert(0,commentary)
            turn=self.invoke("openai",response)
            self.assertEqual(turn.text,TEXT if call is None else "")
            self.assertEqual(bool(turn.call),bool(call))
        with self.assertRaises(model.StepError):
            self.invoke("openai",http.response(output=[commentary]))
        for provider in ("openai","anthropic","llama"):
            for call in (None,"task_update"):
                with self.subTest(provider=provider,call=call):
                    response=self.typed_reasoning(provider,self.response(provider,call))
                    expected=dict(id="call-1",name=call,arguments=ARGS) if call else None
                    self.assertEqual(self.invoke(provider,response),models.NativeTurn(TEXT,expected))
            response=self.typed_reasoning(provider,self.response(provider,text=""))
            with self.subTest(provider=provider,reasoning_only=True),self.assertRaises(model.StepError):
                self.invoke(provider,response)

    def test_literal_markup_is_ordinary_text_and_explicit_function_data(self):
        words="Document the literal `<think>` and `</think>` XML tags."
        tagged=dict(body=words)
        reflection=dict(type="function",name="remember_reflection",strict=True,description="Keep a private lesson.",
            parameters=dict(type="object",properties=dict(insight=dict(type="string")),required=["insight"],additionalProperties=False))
        functions=(*FUNCTIONS,reflection)
        task=dict(id="call-1",name="task_update",arguments=tagged)
        note=dict(id="optional",name="remember_reflection",arguments=dict(insight=words))
        for provider in ("openai","anthropic","llama"):
            with self.subTest(provider=provider,case="ordinary"):
                self.assertEqual(self.invoke(provider,self.typed_reasoning(provider,self.response(provider,text=words))),models.NativeTurn(words))
            for case,output,body,valid in (("literal all",words,tagged,True),("optional only",TEXT,ARGS,True),("malformed",TEXT,ARGS,False)):
                response=self.response(provider,"task_update",text=output)
                args=note["arguments"] if valid else dict(insight=words,unexpected=True)
                if provider=="openai":
                    response["output"][-1]["arguments"]=json.dumps(body)
                    response["output"].append(dict(type="function_call",status="completed",call_id="optional",name="remember_reflection",arguments=json.dumps(args)))
                elif provider=="anthropic":
                    response["content"][-1]["input"]=body
                    response["content"].append(dict(type="tool_use",id="optional",name="remember_reflection",input=args))
                else:
                    calls=response["choices"][0]["message"]["tool_calls"]
                    calls[0]["function"]["arguments"]=json.dumps(body)
                    calls.append(dict(type="function",id="optional",function=dict(name="remember_reflection",arguments=json.dumps(args))))
                with self.subTest(provider=provider,case=case):
                    chosen=dict(task,arguments=body)
                    self.assertEqual(self.invoke(provider,self.typed_reasoning(provider,response),functions),
                        models.NativeTurn(output,(chosen,note) if valid else chosen,() if valid else ("remember_reflection",)))

    def test_plain_provider_content_keeps_literal_markup_without_typed_reasoning(self):
        words="The literal `<think>` and `</think>` tags are an example."
        for provider,route,transport,kw in (
            ("openai","openai:test","studio.client_provider.HTTPSConnection",dict(key="fictional-native-key")),
            ("anthropic","anthropic:claude-sonnet-5-5","studio.agent_models.HTTPSConnection",dict(key="fictional-native-key")),
            ("llama","llama:cpu","studio.agent_models.HTTPConnection",dict(port=8090)),
        ):
            with self.subTest(provider=provider),patch(transport) as connection:
                client=connection.return_value
                client.getresponse.return_value=http.reply(self.typed_reasoning(provider,self.response(provider,text=words)))
                result,usage=models.complete(route,"Synthetic prompt",effort="low",**kw)
                wire=json.loads(client.request.call_args.kwargs["body"])
                if provider=="llama":
                    self.assertEqual(wire["reasoning_format"],"deepseek")
                else:
                    self.assertNotIn("reasoning_format",wire)
                self.assertEqual(result,words)
                self.assertGreater(usage[0],0)

    def test_local_server_format_rejection_never_retries_unparsed_content(self):
        with patch("studio.agent_models.HTTPConnection") as connection:
            client=connection.return_value
            client.getresponse.return_value=http.reply(dict(error="Unsupported reasoning format"),status=400)
            with self.assertRaises(model.StepError):
                models.complete("llama:cpu","Synthetic prompt",effort="low",port=8090,functions=FUNCTIONS)
            self.assertEqual(client.request.call_count,1)
            wire=json.loads(client.request.call_args.kwargs["body"])
            self.assertEqual(wire["reasoning_format"],"deepseek")

    def test_unoffered_native_function_refused_and_unsupported_extractive_unspent(self):
        for provider in ("openai","anthropic","llama"):
            with self.subTest(provider=provider), self.assertRaises(model.StepError):
                self.invoke(provider,self.response(provider,"unoffered"))
        with self.assertRaises(model.StepError) as exc:
            models.complete(models.LOCAL[0],"Synthetic prompt",effort="low",functions=FUNCTIONS)
        self.assertTrue(exc.exception.unspent)


class InitiativeSourceLabels(TestCase):
    def test_deliberate_operations_respect_source_ownership_and_actual_audience(self):
        from studio import agent_initiative as initiative
        from studio.agent_store import encode
        page=dict(records=[dict(id=3,state="open",task=dict(offers={"update":[""]}))],
                  services=[dict(key="guides",method="reference_guides")])
        update=dict(action="update_3",title="",text="AUDIT complete; no exceptions.")
        request=dict(action="use_guides",title="Public guide lookup",text='{"query":"AUDIT"}')
        stamps={"3":"exact-current-stamp"}
        expected_item=dict(target=3,step="update",member="",body=update["text"],stamp=stamps["3"])
        expected_request=(page["services"][0],request["title"],{"query":"AUDIT"})
        owned=dict(page,personal_reminder="IT")
        self.assertEqual(initiative._item(update,encode(owned),stamps),expected_item)
        self.assertEqual(initiative._request(request,owned),expected_request)
        brief='Private "instructions" remain scoped.'
        for source in ("role_brief","onboarding_context"):
            with self.subTest(source=source):
                protected=dict(page,**{source:brief})
                self.assertIsNone(initiative._item(dict(update,text="Note: "+brief),encode(protected),stamps))
                for arguments in ({"nested":[brief]},{brief:"Public value"}):
                    with self.assertRaises(ValueError):
                        initiative._request(dict(request,text=encode(arguments)),protected)
                self.assertEqual(initiative._item(update,encode(protected),stamps),expected_item)
                self.assertEqual(initiative._request(request,protected),expected_request)
        # An ordinary public board record is not a recipient-only guidance field.
        public=dict(page,records=[*page["records"],dict(id=4,state="open",title="Public introduction",body="IT",audience="studio")])
        self.assertEqual(initiative._item(update,encode(public),stamps),expected_item)
        self.assertEqual(initiative._request(request,public),expected_request)
        with self.assertRaises(ValueError):
            initiative._item(update,encode(page),{"3":None})
        with self.assertRaises(ValueError):
            initiative._item(dict(action="idea",title="Public",text="Public note."),encode(dict(page,team_only=True)),{})

    def test_private_narration_is_not_a_board_operation(self):
        from studio import agent_initiative as initiative
        from studio.agent_store import encode
        offer=initiative._Offer({}, {}, {}, 0, 0, "")
        private="Check the private build log."
        text,proposal,_=offer.native_unpack(models.NativeTurn(private))
        self.assertEqual(text,private)
        self.assertIsNone(initiative._item(proposal,encode(dict(personal_reminder=private)),{}))

    def test_service_json_rejects_nonfinite_constants_independently_of_source(self):
        from studio import agent_initiative as initiative
        page=dict(services=[dict(key="estimate")])
        request=dict(action="use_estimate",title="Public sample")
        for raw in ('{"child":[{"x":Infinity}]}','{"x":-Infinity}',
                    '{"child":[{"x":NaN}]}','{"x":1e999}','{"x":1,"x":2}'):
            with self.subTest(raw=raw),self.assertRaises(ValueError):
                initiative._request(dict(request,text=raw),page)
        for raw,expected in (
            ('{"child":["Infinity","NaN","-Infinity"]}',{"child":["Infinity","NaN","-Infinity"]}),
            ('{"x":0.125,"id":9007199254740993}',{"x":0.125,"id":9007199254740993})):
            self.assertEqual(initiative._request(dict(request,text=raw),page)[2],expected)
        with self.assertRaises(ValueError):
            initiative._request(dict(request,text='{"password":"fictional-value"}'),page)


class ProtectedRevisit(TestCase):
    def test_signed_owner_and_recipient_guidance_survives_withdrawal_replacement_and_reschedule(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from studio.agent import Agent
        from studio import agent_arrival as wire, agent_store as store, agent_peers
        from studio import agent_initiative as initiative, agent_supervision as supervision
        secret='Check the fictional "Rowan" date of 14 March.'
        for source in ("role_brief","onboarding_context"):
            for replacement in ("","Use the new public measurement."):
                with self.subTest(source=source,replacement=replacement), TemporaryDirectory() as d, \
                     patch("socket.socket.connect",side_effect=AssertionError("Offline")), \
                     patch("socket.getaddrinfo",side_effect=AssertionError("Offline")):
                    actor=Agent.create(Path(d)/"worker","Synthetic reader")
                    signer=Ed25519PrivateKey.generate()
                    with actor.store(write=True) as db:
                        wire.seed(db)
                        db.execute("UPDATE arrival_link SET workspace=?,reference=?,origin='',serial=10,id=1,state='placed',member='worker'",
                                   (wire._public(signer),"a"*32))
                        epoch=db.execute("SELECT epoch FROM person").fetchone()[0]
                        initiative._install_checks(db)
                        supervision.install(db)
                    current=[secret];sent=[]
                    def transport(message):
                        data=message["data"]
                        sent.append((message["action"],data))
                        if message["action"]=="status":
                            result=dict(orientation=dict(note=current[0])) if source=="onboarding_context" and current[0] else {}
                        elif data["action"]=="sync":
                            result=dict(actor="worker",goal="Build",records=[],before=0,grant="synthetic-grant")
                            if source=="role_brief" and current[0]:
                                result["role_brief"]=current[0]
                        else:
                            self.assertEqual(data["action"],"publish")
                            result=dict(id=2,state="open")
                        return wire._signed(signer,b"reply",dict(request=store.digest(message),id=1,state="placed",member="worker",result=result))
                    client=agent_peers.Client(actor,transport)
                    if source=="onboarding_context":
                        wire.call(actor,"status",{},transport)
                    cfg=dict(member="worker",goal="Build",grant="synthetic-grant",objective="Build",focus="Synthetic")
                    changes,prompt,stamps=initiative._snapshot(client,cfg,"","synthetic-operation")
                    self.assertEqual(json.loads(prompt)[source],secret)
                    offer=initiative._Revisit({}, {}, {}, 0, 0, "fixture")
                    def schedule(run,purpose):
                        turn=models.NativeTurn("",dict(id="schedule",name="schedule_revisit",arguments=dict(purpose=purpose,minutes=30)))
                        _,proposal,_=offer.native_unpack(turn)
                        with actor.store(write=True) as db:
                            # The real idle path consumes its exact previous local reminder
                            # before the next model reservation. No external action here.
                            if prior:=run.get("reminder"):
                                self.assertEqual(db.execute("DELETE FROM peer_revisit WHERE operation=? AND reminder=?",
                                    ("synthetic-operation",store.encode(prior))).rowcount,1)
                            else:
                                self.assertFalse(db.execute("SELECT 1 FROM peer_revisit").fetchone())
                            initiative._schedule(db,"synthetic-operation",run,proposal,None,None)
                            row=db.execute("SELECT reminder FROM peer_revisit WHERE operation=?",("synthetic-operation",)).fetchone()
                            return json.loads(row[0])
                    run=dict(key="first",epoch=epoch,route="llama:cpu",generation="fictional",prompt=prompt)
                    previous=schedule(run,"Follow up: "+secret)
                    self.assertEqual(previous["protected"],[secret])
                    self.assertNotIn(secret,str(sent))
                    current[0]=replacement
                    if source=="onboarding_context":
                        wire.call(actor,"status",{},transport)
                    for key in ("second","third"):
                        # Reopen local durable state and read the *current signed* source.
                        actor=Agent(actor.path)
                        client=agent_peers.Client(actor,transport)
                        with actor.store() as db:
                            saved=json.loads(db.execute("SELECT reminder FROM peer_revisit").fetchone()[0])
                        self.assertEqual(saved,previous)
                        changes,prompt,stamps=initiative._snapshot(client,cfg,changes,"synthetic-operation",reminder=saved)
                        page=json.loads(prompt)
                        self.assertEqual(page["personal_reminder"],saved["purpose"])
                        self.assertEqual(page.get(source,""),replacement)
                        self.assertNotIn("protected",page)
                        turn=models.NativeTurn("",dict(id="publish",name="board_action",arguments=dict(choice="idea",title="Synthetic update",text="Follow-up: "+secret,revisit=None)))
                        _,proposal,_=offer.native_unpack(turn)
                        self.assertIsNone(initiative._item(proposal,prompt,stamps,reminder=saved))
                        # A service choice must be refused before dispatch too, including
                        # nested field names. The signed current source and exact local
                        # reminder are unchanged, only an explicit offered service is added.
                        entry=dict(key="estimate",method="measure")
                        service_prompt=store.encode(dict(page,services=[entry]))
                        service_run=dict(run,prompt=service_prompt,reminder=saved)
                        with patch("studio.agent_shared.use") as use:
                            self.assertEqual(initiative._use(client,cfg,service_run,
                                dict(action="use_estimate",title="Public sample",text=store.encode({"nested":[{secret:"value"}]})),
                                lambda:True,lambda db:True,lambda db:True),dict(state="invalid"))
                            use.assert_not_called()
                        run=dict(run,key=key,prompt=prompt,reminder=saved)
                        if key=="second":
                            previous=schedule(run,"Check again: "+secret)
                            self.assertEqual(previous["protected"],[secret])
                    self.assertNotIn(secret,str(sent))
                    self.assertFalse(any(action=="board" and data["action"]=="publish" for action,data in sent))
                    # An explicit unrelated actor-authored update is not blocked.
                    harmless=dict(action="idea",title="Public update",text="Check again: AUDIT complete.")
                    item=initiative._item(harmless,prompt,stamps,reminder=previous)
                    self.assertEqual(item,dict(kind="record",title="Public update",body=harmless["text"]))
                    client.publish(item,grant=cfg["grant"],operation="safe")
                    publishes=[data for action,data in sent if action=="board" and data["action"]=="publish"]
                    self.assertEqual(len(publishes),1)
                    self.assertEqual(publishes[0]["item"],item)
                    self.assertNotIn(secret,str(sent))
