"""Responses tools for hosted members. Keep authority and long-term state in Studio."""

from dataclasses import dataclass
import json
import re

from . import org_capacity, org_dispatch, org_knowledge, org_store as store

# A JSON-escaped Unicode scalar can occupy twelve characters. Limit each
# decoded field independently from the envelope used by all transports.
MAX_ARGUMENTS = 8192


@dataclass(frozen=True)
class Search:
    query: str
    call_id: str
    items: list

    @classmethod
    def parse(cls, call, output, unique):
        if (call.get("name")!="search_studio" or call.get("status","completed")!="completed"
                or not re.fullmatch(r"[a-zA-Z0-9_-]{1,180}",call["call_id"])
                or not isinstance(call["arguments"],str) or len(call["arguments"])>MAX_ARGUMENTS):
            raise ValueError()
        args=json.loads(call["arguments"],object_pairs_hook=unique)
        if (not isinstance(args,dict) or set(args)!={"query"} or not isinstance(args["query"],str)
                or not 1<=len(args["query"].strip())<=300):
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


def search(db, who, query, index, inputs, trace, now, *, vector=None):
    """The authenticated turn fixes the audience. No model-provided member IDs or scopes."""
    from . import org_coordination, org_perspective
    if vector is None and index:
        vector=index.query(query)
    notes=org_knowledge.search(db,query,sector=who["sector"],member_id=who["id"],
              group_ids=store.ancestors(db,who),vector=vector,limit=6)
    omitted=set()
    if org_coordination.integrated(db):
        omitted=inputs.filter(db,now,"note",[r["id"] for r in notes])
    seen={item[1] for item in trace if item[0]=="note"}
    views = org_perspective.describe(db,who["id"],[r["id"] for r in notes])
    matches=[]
    for note in notes:
        if note["id"] in omitted:
            continue
        body=note["body"][:1200]
        scope=("personal" if note["member_id"] else "team" if note["group_id"] else
               "shared" if note["shared"] else "sector")
        item={k:note[k] for k in ("id","title","created_at","source")}
        if note["id"] in views:
            item["perspective"] = views[note["id"]]
        matches.append(dict(item,body=body,scope=scope))
        if note["id"] not in seen:
            trace.append(("note",note["id"],"full" if len(body)==len(note["body"]) else "gist",
                          body,"Requested during this turn."))
    # A correction or withdrawal invalidates the answer both before the follow-up and at commit.
    inputs.note_ids=tuple(t[1] for t in trace if t[0]=="note")
    from . import org_directory
    results={"matches":matches}
    people=org_directory.lookup(db,query)
    inputs.people[query]=people
    if people:
        results["people"]=people
    return results


def continuation(swarm, key, clock, result, usage, who, context, revisions, inputs, trace):
    """Receipt one lookup, then atomically keep the same member and slot for the answer."""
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
        from .cloud_toolkit import lookup
        results=lookup(result.call_id,result.query,
            lambda q: search(db,current,q,getattr(swarm,"org_index",None),inputs,trace,now))
        runtime._receipt(db,key,now,usage,"completed","Searched Studio memory")
        ctl=store.settings(db)
        step=runtime._reserve(db,ctl,actor,now,slot=slot,model=model)[0]
        from . import org_checkins
        if org_checkins.early(db,key):
            # The answer still belongs to the same operational check.
            db.execute("UPDATE org_checkins SET turn=? WHERE turn=?",(step,key))
        # Losing the worker between calls would otherwise repeat the paid lookup.
        if not org_dispatch.bind(db,actor,step,follows_lookup=True):
            raise runtime.Interrupted()
        return step,results
