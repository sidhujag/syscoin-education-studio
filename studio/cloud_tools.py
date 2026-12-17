"""Responses tools for hosted members. Keep authority and long-term state in Studio."""

from dataclasses import dataclass
import json
import re

from . import org_capacity, org_dispatch, org_knowledge, org_store as store
from .cloud_skill_tools import SkillCalls
from .cloud_infer import Inference

# A JSON-escaped Unicode scalar can occupy twelve characters. Limit each
# decoded field independently from the envelope used by all transports.
MAX_ARGUMENTS = 8192


def arguments(call,output,unique,name,*,limit=MAX_ARGUMENTS):
    if (call.get("name")!=name or call.get("status","completed")!="completed"
            or call.get("caller") not in (None,{"type":"direct"}) or call.get("namespace")
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,180}",call["call_id"])
            or not isinstance(call["arguments"],str) or len(call["arguments"])>limit):
        raise ValueError()
    # Keep the provider's reasoning state in memory only, for this continuation.
    for item in output:
        if item["type"]=="reasoning":
            if (not isinstance(item.get("encrypted_content"),str) or not item["encrypted_content"]
                    or not isinstance(item.get("id"),str) or not item["id"]):
                raise ValueError()
            if not isinstance(item.get("summary",[]),list):
                raise ValueError()
        elif item is not call and not (item["type"]=="message" and item.get("phase")=="commentary"):
            raise ValueError()
    return json.loads(call["arguments"],object_pairs_hook=unique)


@dataclass(frozen=True)
class Search:
    query: str
    call_id: str
    items: list

    @classmethod
    def parse(cls, call, output, unique):
        args=arguments(call,output,unique,"search_studio")
        if (not isinstance(args,dict) or set(args)!={"query"} or not isinstance(args["query"],str)
                or not 1<=len(args["query"].strip())<=300):
            raise ValueError()
        return cls(args["query"].strip(),call["call_id"],output)

    def follow_up(self, context, results):
        return [{"role":"user","content":context}, *self.items,
                {"type":"function_call_output","call_id":self.call_id,"output":store.compact(results)}]


def eligible(db, now, context):
    """Do not invite a second paid call on the last allowance or on a reader simulation."""
    if context.get("simulation") or context.get("decision_request"):
        return False
    from . import org_runtime
    ctl=store.settings(db)
    used=org_runtime.allowance(db,now)
    reserved=org_capacity.reserved_calls(db,now=now)
    return used["calls"]+reserved+2<=ctl["budget"]


def search(db, who, query, index, inputs, trace, now, *, vector=None, notes_only=False, context=None):
    """The authenticated turn fixes the audience. No model-provided member IDs or scopes."""
    from . import cloud_context, org_coordination, org_perspective, org_readers
    if org_readers.reading(who):
        return {"matches":[]}
    if query=="@access" or query.startswith("@access:"):
        from . import org_access
        if notes_only:
            return []
        if context is not None and not org_access.private(context):
            return {"matches":[]}
        return {"matches":[],"access":org_access.lookup(db,who,query,now,
                        inputs=inputs if context is not None else None)}
    if query=="@receipts" or query.startswith("@receipts:"):
        from . import org_service_receipts
        return [] if notes_only else {"matches":[],**org_service_receipts.lookup(db,who,query,inputs,now,context)}
    if query=="@tasks" or query.startswith("@tasks:"):
        from . import cloud_session_api
        return [] if notes_only else {"matches":[],**cloud_session_api.tasks(db,who,query,inputs,now)}
    selected=cloud_context.select(db,who,query)
    if selected is None:
        if vector is None and index:
            vector=index.query(query)
        notes=org_knowledge.search(db,query,sector=who["sector"],member_id=who["id"],
                  group_ids=store.ancestors(db,who),vector=vector,limit=6)
        extra={}
    else:
        notes,extra=selected
    omitted=set()
    if org_coordination.integrated(db):
        omitted=inputs.filter(db,now,"note",[r["id"] for r in notes])
    seen={item[1]:i for i,item in enumerate(trace) if item[0]=="note"}
    views = org_perspective.describe(db,who["id"],[r["id"] for r in notes])
    matches=[]
    for note in notes:
        if note["id"] in omitted:
            continue
        body=note["body"] if selected is not None else note["body"][:1200]
        scope=("personal" if note["member_id"] else "team" if note["group_id"] else
               "shared" if note["shared"] else "sector")
        item={k:note[k] for k in ("id","title","created_at","source")}
        if len(body)<len(note["body"]):
            item["truncated"]=True
        if note["id"] in views:
            item["perspective"] = views[note["id"]]
        matches.append(dict(item,body=body,scope=scope))
        entry=("note",note["id"],"full" if len(body)==len(note["body"]) else "gist",
               body,"Requested during this turn.")
        prior=seen.get(note["id"])
        if prior is None:
            trace.append(entry)
        elif entry[2]=="full" and trace[prior][2]=="gist":
            trace[prior]=entry
    # A correction or withdrawal invalidates the answer both before the follow-up and at commit.
    inputs.note_ids=tuple(t[1] for t in trace if t[0]=="note")
    if notes_only:
        return [dict(title=m["title"],body=m["body"]) for m in matches]
    from . import org_directory
    results={"matches":matches,**extra}
    if selected is None or query=="@guides" or query.startswith("@guides:"):
        from . import org_guides
        results.update(org_guides.discover(db,who,query,inputs,now))
    if selected is not None and query!="@roster":
        return results
    people=org_directory.search(db,query)
    inputs.people[query]=people
    if people:
        results["people"]=people
    return results


def continuation(swarm, key, clock, result, usage, who, context, revisions, inputs, trace, *, reply=None):
    """Receipt one step, then atomically transfer the same member and slot to the next."""
    from . import org_runtime as runtime
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        actor=runtime._live(db,key,now)
        if (actor!=who["id"] or not runtime.api_authorized(db,swarm)
                or runtime._shutdown(swarm) or not inputs.current(db,now)):
            raise runtime.Interrupted()
        runtime._check_context(db,now,context,revisions)
        current=store.member(db,actor)
        if any(current[k]!=who[k] for k in ("rank","sector","parent_id")):
            raise runtime.Interrupted()
        slot,model=db.execute("SELECT result,model FROM org_turns WHERE id=?",(key,)).fetchone()
        private=isinstance(result,Inference) and reply is None
        if isinstance(result,Inference):
            from . import org_routes
            reservation=db.execute("SELECT lookup,follows_lookup FROM org_pending_sends WHERE turn_id=?",
                                   (key,)).fetchone()
            if not reservation or tuple(reservation)!=((2,0) if private else (1,1)):
                raise runtime.Interrupted()
            if private:
                inputs.inference=(actor,current["rank"],current["sector"],current["parent_id"])
                notes=search(db,current,result.query,getattr(swarm,"org_index",None),inputs,trace,now,
                             notes_only=True) if result.query else []
                effort=result.effort or db.execute("SELECT effort FROM org_reasoning WHERE turn_id=?",
                                                  (key,)).fetchone()[0]
                results=dict(model=model,effort=effort,notes=notes)
                summary="Requested private inference"
            else:
                if result.route:
                    model=org_routes.original_model(db,key)
                results=reply
                summary="Completed private inference"
        elif isinstance(result,SkillCalls):
            from .cloud_skill_tools import execute
            results=[execute(db,actor,now,args,key,call["call_id"]) for call,args in result.calls]
            inputs.skills.extend((actor,r) for r in results if r["artifact_sha256"])
            summary="Checked Studio skills"
        else:
            from . import org_review_links
            from .cloud_toolkit import lookup
            results=lookup(result.call_id,result.query,
                lambda q: search(db,current,q,getattr(swarm,"org_index",None),inputs,trace,now,context=context))
            if choices:=results.get("approved_skills"):
                from . import org_skills
                # Keep the original request intact. The final structured reply can use only
                # the server-selected revisions from this search or the original offer.
                cards=inputs.skill_choices[actor]=org_skills.lookup_cards(db,actor,choices)
                for choice,card in zip(choices,cards,strict=True):
                    choice.update(field=card["field"],steps=card["steps"])
                results["use_skill"]=("Optional in this reply. Set skill.action to run with the chosen id, "
                    "revision and 1–8 refs. Studio checks and runs it after this reply. Do not claim a result yet.")
            # The first packet's memory does not include on-demand results. Keep
            # their exact visible spans private until the reply is committed.
            inputs.reference_sources.update(org_review_links.note_sources(db,results.get("matches",())))
            summary="Searched Studio memory"
        runtime._receipt(db,key,now,usage,"completed",summary)
        ctl=store.settings(db)
        step=runtime._reserve(db,ctl,actor,now,slot=slot,model=model)[0]
        if private:
            if result.route:
                org_routes.bind(db,swarm,current,inputs,step,key,result,results)
            db.execute("UPDATE org_reasoning SET effort=?,reason=? WHERE turn_id=?",
                       (results["effort"],"Private inference via "+(result.route or "the member's model")+".",step))
        from . import org_checkins, org_experiments
        if context.get("experiments",{}).get("task"):
            org_experiments.follow(db,key,step)
        if org_checkins.early(db,key):
            # The answer still belongs to the same operational check.
            db.execute("UPDATE org_checkins SET turn=? WHERE turn=?",(step,key))
        # Losing the worker between calls would otherwise repeat the paid lookup.
        if not org_dispatch.bind(db,actor,step,follows_lookup=True,lookup=private):
            raise runtime.Interrupted()
        return step,results
