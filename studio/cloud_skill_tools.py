"""Wire adapters for Studio's approved, local, read-only numerical skills.

Hosted search and program execution are provider operations. Studio never runs
provider code from these calls. The separate agent_tool action runs only
inside the restricted WebAssembly process.
"""
from dataclasses import dataclass
import json
import re

from . import org_skill_ops as ops, org_skills, org_store as store

NAMESPACE = "studio_skills"
MAX_CALLS = 4
_ID = re.compile(r"[a-zA-Z0-9_-]{1,180}")
_PARAMS = {"type":"object","properties":{"refs":{"type":"array","items":{"type":"string"}}},
           "required":["refs"],"additionalProperties":False}
_RESULTS = dict(skill_id={"type":"integer"},revision={"type":"integer"},ok={"type":"boolean"},
                value={"type":["number","null"]},unit={"type":"string"},
                refs=_PARAMS["properties"]["refs"],artifact_sha256={"type":"string"})
_OUTPUT = dict(type="object",properties=_RESULTS,required=list(_RESULTS),additionalProperties=False)


def name(skill):
    return f"skill_{skill['id']}_v{skill['revision']}"


def tools(skills, *, managed=False):
    result = []
    for skill in skills[:4]:
        source = ("IDs of bundled public excerpts" if skill["field"].startswith("source_") else
                  "own completed lookup-v1 execution IDs as strings with matching input and environment")
        # Use only the version's typed operation names in executable descriptions.
        rule = " then ".join([skill["field"],*skill["steps"]])
        description = (f"Apply {rule} to 1-8 distinct {source}, in order. Returns value, unit, evidence "
                       "digest and ok. If ok is false there is no usable result.")
        spec = dict(type="function",name=name(skill),parameters=_PARAMS,description=description)
        if not managed:
            spec.update(strict=True,defer_loading=True,allowed_callers=["direct","programmatic"],
                        output_schema=_OUTPUT)
        result.append(spec)
    if managed or not result:
        return result
    return [dict(type="namespace",name=NAMESPACE,
                 description="Checked local calculations on bundled source excerpts or your own lookup benchmarks.",
                 tools=result),dict(type="tool_search"),dict(type="programmatic_tool_calling")]


def offered(context, model):
    if (not re.fullmatch(r"gpt-6\.3-astra(?:-\d{4}-\d{2}-\d{2})?",model)
            or context.get("simulation") or context.get("decision_request")):
        return []
    return context.get("skills",[])[:4]


def arguments(skills, action, args):
    skill = next((s for s in skills if name(s)==action),None)
    if not skill or type(args) is not dict or set(args)!={"refs"}:
        raise ValueError("Unknown tool or invalid arguments.")
    return dict(id=skill["id"],revision=skill["revision"],refs=ops.refs(args["refs"]))


def execute(db, actor, now, args, turn, call_id):
    try:
        return org_skills.call(db,actor,now,**args,turn=turn,call_id=call_id)
    except ValueError:
        # Never disclose which other actors, jobs or source IDs may exist.
        return dict(skill_id=args["id"],revision=args["revision"],refs=args["refs"],ok=False,
                    value=None,unit="",artifact_sha256="")


@dataclass(frozen=True)
class SkillCalls:
    items: list
    calls: list
    program: str
    depth: int

    @property
    def another_batch(self):
        # A second program pause is allowed only if the following answer can
        # also be reserved at its actual send boundary.
        return bool(self.program and self.depth < 2)

    def outputs(self, results):
        items = []
        for (call,_),out in zip(self.calls,results,strict=True):
            item = dict(type="function_call_output",call_id=call["call_id"],output=store.compact(out))
            if "caller" in call:
                item["caller"] = call["caller"]
            items.append(item)
        return items

    def follow_up(self, context, results):
        return [{"role":"user","content":context}, *self.items, *self.outputs(results)]


def _loaded(item, allowed):
    found = set()
    for group in item["tools"]:
        if not isinstance(group,dict) or group.get("type")!="namespace" or group.get("name")!=NAMESPACE:
            raise ValueError
        for spec in group["tools"]:
            if not isinstance(spec,dict) or spec.get("type")!="function" or spec["name"] not in allowed:
                raise ValueError
            found.add(spec["name"])
    return found


def parse(output, skills, unique, *, continuation=None, allow=True):
    """Validate a stateless sequence. Return a batch or the remaining final/lookup items."""
    from .cloud_tools import MAX_ARGUMENTS
    history,loaded,ids,depth,program = [],set(),set(),1,""
    allowed = {name(s) for s in skills}
    if continuation:
        previous,results = continuation
        if isinstance(previous,SkillCalls):
            history = [*previous.items,*previous.outputs(results)]
            depth,program = previous.depth+1,previous.program
            for prior in history:
                if prior["type"]=="tool_search_output":
                    loaded.update(_loaded(prior,allowed))
                if prior.get("call_id"):
                    ids.add(prior["call_id"])
    searching = False
    calls,plain = [],[]
    for item in output:
        kind = item["type"]
        if kind in ("tool_search_call","tool_search_output"):
            if (item.get("execution")!="server" or item.get("status")!="completed" or program or calls
                    or searching != (kind=="tool_search_output")):
                raise ValueError
            searching = kind=="tool_search_call"
            if not searching:
                loaded.update(_loaded(item,allowed))
        elif kind=="program":
            if (program or searching or calls or not _ID.fullmatch(item["call_id"]) or item["call_id"] in ids
                    or not all(type(item.get(k)) is str and item[k] for k in ("id","code","fingerprint"))):
                raise ValueError
            program = item["call_id"]
            ids.add(program)
        elif kind=="program_output":
            if (not program or item["call_id"]!=program or item["status"]!="completed"
                    or not isinstance(item["result"],str) or calls):
                raise ValueError
            program = ""
        elif kind=="function_call" and item.get("name") not in ("search_studio","infer"):
            if (not allow or depth>2 or len(calls)>=MAX_CALLS or item.get("namespace")!=NAMESPACE
                    or item["name"] not in loaded or item.get("status","completed")!="completed"
                    or not _ID.fullmatch(item["call_id"]) or item["call_id"] in ids
                    or type(item["arguments"]) is not str or len(item["arguments"])>MAX_ARGUMENTS):
                raise ValueError
            caller = item.get("caller")
            if ((program and caller != {"type":"program","caller_id":program})
                    or not program and (calls or caller not in (None,{"type":"direct"}))):
                raise ValueError
            args = json.loads(item["arguments"],object_pairs_hook=unique)
            calls.append((item,arguments(skills,item["name"],args)))
            ids.add(item["call_id"])
        else:
            if kind=="function_call" and (program or item.get("caller") not in (None,{"type":"direct"})):
                raise ValueError
            plain.append(item)
    if searching or program and not calls:
        raise ValueError
    if calls:
        for item in plain:
            if item["type"]=="reasoning":
                if (not all(type(item.get(k)) is str and item[k] for k in ("id","encrypted_content"))
                        or not isinstance(item.get("summary",[]),list)):
                    raise ValueError
            elif not (item["type"]=="message" and item.get("phase")=="commentary"
                      and item.get("role")=="assistant" and item.get("status")=="completed"
                      and isinstance(item.get("content"),list) and item["content"]
                      and all(isinstance(x,dict) and x.get("type")=="output_text"
                              and type(x.get("text")) is str for x in item["content"])):
                raise ValueError
        return SkillCalls([*history,*output],calls,program,depth)
    if not plain or plain[-1] is not output[-1]:
        raise ValueError
    return plain
