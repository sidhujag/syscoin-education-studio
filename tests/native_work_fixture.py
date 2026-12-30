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


def native_fixture(result, kw):
    """Express old scenario inputs as actual native test calls, never product decoding."""
    from studio import agent_models
    functions=actual_functions(kw)
    if not functions or not isinstance(result,tuple) or not isinstance(result[0],str):
        return result
    raw,usage=result
    try:
        fields=json.loads(raw)
    except ValueError:
        return agent_models.NativeTurn(raw),usage
    if not isinstance(fields,dict) or "text" not in fields:
        return agent_models.NativeTurn(raw),usage
    action=fields.get("action","answer");body=fields["text"]
    selected=fields.get("next","keep")
    calls=[]; prose=""
    if action=="answer":
        prose=body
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
        return native_fixture(super()._execute_mock_call(*args,**kw),kw)
