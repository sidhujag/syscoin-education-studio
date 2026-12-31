"""Synthetic scenario-to-native response adapter used only by offline fixtures."""
import json
from unittest.mock import MagicMock

def actual_functions(kw):
    return {tool["name"]:tool["parameters"] for tool in kw.get("functions",())}


def reflection_fields(kw):
    functions=actual_functions(kw)
    if functions:
        return functions["remember_reflection"]["properties"]
    return kw["schema"]["properties"]["reflection"]["properties"]


def native_fixture(result, kw, prompt=""):
    """Express old scenario inputs as actual native test calls, never product decoding."""
    from studio import agent_models
    functions=actual_functions(kw)
    if kw.get("instructions","").startswith("Reply naturally to the current sender"):
        from tests.native_mail_fixture import native_mail_fixture
        return native_mail_fixture(result,kw)
    if "manage_observations" in functions:
        from tests.native_attention_fixture import native_attention_fixture
        return native_attention_fixture(result,kw,prompt)
    if not functions or not isinstance(result,tuple) or not isinstance(result[0],str):
        return result
    raw,usage=result
    try:
        fields=json.loads(raw)
    except ValueError:
        return agent_models.NativeTurn(raw),usage
    if not isinstance(fields,dict):
        return agent_models.NativeTurn(raw),usage
    if "place_members" in functions and "placements" in fields:
        action=fields.get("review","apply")
        plan={k:v for k,v in fields.items() if k!="review"}
        if action=="wait" and not plan["placements"]:
            return agent_models.NativeTurn("Leave the current chart unchanged."),usage
        if action!="apply":
            navigation=dict(id="fixture-page",name="open_placement_page",arguments=dict(position=action))
            if plan["placements"]:
                # Two actual effects are still invalid, rather than silently
                # discarding the placements in a malformed old fixture.
                call=dict(id="fixture-place",name="place_members",arguments=plan)
                return agent_models.NativeTurn("",(navigation,call)),usage
            return agent_models.NativeTurn("",navigation),usage
        return agent_models.NativeTurn("",dict(id="fixture-place",name="place_members",arguments=plan)),usage
    if "review_appearance" in functions and "action" in fields:
        if fields["action"]=="defer":
            return agent_models.NativeTurn(fields.get("text") or "No appearance review action now."),usage
        return agent_models.NativeTurn("",dict(id="fixture-appearance",name="review_appearance",
            arguments=dict(choice=fields["action"],text=fields.get("text","")))),usage
    if "text" not in fields and "restrict_resource" not in functions:
        return agent_models.NativeTurn(raw),usage
    action=fields.get("action","answer");body=fields.get("text","")
    selected=fields.get("next","keep")
    calls=[]; prose=""
    if "board_action" in functions or "schedule_revisit" in functions:
        if action=="skip":
            prose=body or "Nothing useful to add now."
            if fields.get("revisit"):
                calls.append(dict(id="fixture-action",name="schedule_revisit",arguments=fields["revisit"]))
        elif action!="answer":
            props=functions["board_action"]["properties"]
            args=dict(choice=action,title=fields.get("title",""),text=body)
            if "revisit" in props:
                args["revisit"]=fields.get("revisit")
            calls.append(dict(id="fixture-action",name="board_action",arguments=args))
        else:
            prose=body
    elif "restrict_resource" in functions:
        if action=="skip":
            prose="The evidence does not warrant a restriction."
        else:
            calls.append(dict(id="fixture-action",name="restrict_resource",
                              arguments=dict(target=action,reason=fields["reason"])))
    elif action.startswith("publish:") and "publish_reviewed_asset" in functions:
        prose=body
        calls.append(dict(id="fixture-publish",name="publish_reviewed_asset",arguments=dict(choice=action)))
    elif action=="answer":
        prose=body
        if selected!="keep" and "prefer_next_model" in functions:
            calls.append(dict(id="fixture-route",name="prefer_next_model",arguments=dict(route_effort=selected)))
    elif action in ("clarify","decline"):
        name,key=("request_input","question") if action=="clarify" else ("stop_goal","reason")
        calls.append(dict(id="fixture-action",name=name,arguments={key:body}))
    elif action=="reconsider" and isinstance(body,dict) and "query" in body and "local_recall" in functions:
        calls.append(dict(id="fixture-action",name="local_recall",arguments=body))
    else:
        args=dict(choice=action,text=body)
        props=functions.get("work_tool",{}).get("properties",{})
        if "next" in props:
            args["next"]=selected
        if "line" in props and "line" in fields:
            args["line"]=fields["line"]
        calls.append(dict(id="fixture-action",name="work_tool",arguments=args))
    if "remember_reflection" in functions and (lesson:=fields.get("reflection")):
        if (lesson.get("topic") or lesson.get("insight") or lesson.get("used") or lesson.get("replaces")
                or lesson.get("feeling") or lesson.get("performance") is not None):
            props=functions["remember_reflection"]["properties"]
            defaults=dict(topic="",insight="",summary="",importance="normal",feeling="",performance=None,used=[],replaces=0)
            args={k:lesson.get(k,defaults[k]) for k in props}
            calls.append(dict(id="fixture-reflection",name="remember_reflection",arguments=args))
    return agent_models.NativeTurn(prose,calls[0] if len(calls)==1 else tuple(calls) if calls else None),usage


class NativeMemoryFixture(MagicMock):
    def _execute_mock_call(self,*args,**kw):
        return native_fixture(super()._execute_mock_call(*args,**kw),kw,args[1] if len(args)>1 else kw.get("prompt",""))


def wire_native(connection,result):
    """Use the actual offered provider functions to express a synthetic scenario."""
    from studio import agent_models
    data=json.loads(connection.request.call_args.kwargs["body"])
    funcs=tuple(t.get("function",t) for t in data.get("tools",()))
    instructions=data.get("instructions") or next(
        (m["content"] for m in data.get("messages",()) if m["role"]=="system"),"")
    prompt=data.get("input") or next((m["content"] for m in reversed(data.get("messages",())) if m["role"]=="user"),"")
    if isinstance(prompt,list):
        prompt=next((m.get("content","") for m in reversed(prompt) if m.get("role")=="user"),"")
    if isinstance(prompt,list):
        prompt=next((p.get("text","") for p in prompt if p.get("type") in ("input_text","text")),"")
    answer,_=native_fixture((json.dumps(result),(93,17)),dict(functions=funcs,instructions=instructions),prompt)
    return answer if isinstance(answer,agent_models.NativeTurn) else None


def llama_reply(connection,result):
    value=wire_native(connection,result)
    if value is None:
        return dict(finish_reason="stop",message=dict(role="assistant",content=json.dumps(result)))
    calls=value.call if isinstance(value.call,tuple) else (value.call,) if value.call else ()
    msg=dict(role="assistant",content=value.text)
    if calls:
        msg["tool_calls"]=[dict(id=c["id"],type="function",
            function=dict(name=c["name"],arguments=json.dumps(c["arguments"]))) for c in calls]
    return dict(finish_reason="tool_calls" if calls else "stop",message=msg)


def openai_reply(connection,result):
    from tests.provider_fixtures import response
    doc=response(result)
    value=wire_native(connection,result)
    if value is not None:
        calls=value.call if isinstance(value.call,tuple) else (value.call,) if value.call else ()
        doc["output"]=[dict(type="reasoning",summary=[])]
        if value.text:
            doc["output"].append(dict(type="message",role="assistant",status="completed",
                content=[dict(type="output_text",text=value.text)]))
        doc["output"].extend(dict(type="function_call",name=c["name"],call_id=c["id"],
            arguments=json.dumps(c["arguments"]),status="completed") for c in calls)
    return doc


def board_functions(connection):
    data=json.loads(connection.request.call_args.kwargs["body"])
    assert "response_format" not in data
    return {f["name"]:f["parameters"] for t in data.get("tools",()) for f in [t.get("function",t)]}
