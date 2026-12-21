"""Responses tools for hosted members. Keep authority and long-term state in Studio."""

from dataclasses import dataclass
import json
import re

from . import client_provider, org_capacity, org_dispatch, org_knowledge, org_store as store
from .cloud_skill_tools import SkillCalls
from .cloud_infer import Inference

# A JSON-escaped Unicode scalar can occupy twelve characters. Limit each
# decoded field independently from the envelope used by all transports.
MAX_ARGUMENTS = 8192
CALL_ID = re.compile(r"[a-zA-Z0-9_-]{1,180}")


def check_continuation(items):
    """Only encrypted reasoning and completed commentary can accompany tool calls."""
    for item in items:
        if item["type"]=="reasoning":
            if (not all(type(item.get(k)) is str and item[k] for k in ("id","encrypted_content"))
                    or not isinstance(item.get("summary",[]),list)):
                raise ValueError
        elif not client_provider.commentary(item):
            raise ValueError


def decode_call(call,unique,limit=MAX_ARGUMENTS):
    if (call.get("status","completed")!="completed" or not CALL_ID.fullmatch(call["call_id"])
            or type(call["arguments"]) is not str or len(call["arguments"])>limit):
        raise ValueError
    return json.loads(call["arguments"],object_pairs_hook=unique)


def arguments(call,output,unique,name,*,limit=MAX_ARGUMENTS):
    if call.get("name")!=name or call.get("caller") not in (None,{"type":"direct"}) or call.get("namespace"):
        raise ValueError
    check_continuation(item for item in output if item is not call)
    return decode_call(call,unique,limit)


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


def _private_topic(db,who,context,now):
    """Only an addressed owner conversation can open this member's private history."""
    from . import org_access, org_replies
    if (not context or not org_access.private(context) or "reading_project" in context
            or context.get("you",{}).get("id",who["id"])!=who["id"]):
        return
    # A new DM can take precedence over a room request without removing its
    # posts from the packet. Quiet rooms in the sidebar are not new mail.
    if any(p.get("body") and p.get("sender")!=who["id"]
           for room in context.get("group_chats",()) for p in room.get("posts",())):
        return
    followups=context.get("owner_followups",())
    answers={row["answer"] for row in followups}
    if any(m.get("body") and m.get("kind") in ("handoff","coach","recognize") and m.get("id") not in answers
           for m in context.get("messages",())):
        return
    if voice:=context.get("voice_request"):
        from . import org_spoken
        if org_spoken.installed(db):
            for row in org_spoken._pending(db,who["id"],now):
                if (row["requested"] and row["id"]==voice.get("note")
                        and row["channel"]=="Studio call" and not row["room"]):
                    return row["body"]
        return
    ids=org_replies.questions(context)
    requests=[m for m in context.get("messages",()) if m.get("id") in ids]
    for msg in reversed(requests or followups):
        if msg.get("body") and db.execute("""SELECT 1 FROM org_events e JOIN org_chat_log l ON e.id=l.event_id
                WHERE e.id=? AND e.peer_id=? AND e.member_id='owner' AND e.kind IN ('message','decision')
                AND l.thread=? AND l.inferred=0 AND (? OR e.unread=1) AND e.created_at<=?
                AND e.id NOT IN (SELECT id FROM org_simulated_events)""",
                (msg["id"],who["id"],"dm:"+who["id"],not requests,now)).fetchone():
            return msg["body"]


def _dialogue(db,who,now,context,inputs,trace,query=None):
    topic=_private_topic(db,who,context,now)
    if not topic:
        return
    from . import org_continuity, org_episodes
    if query is None:
        prior=[m["body"] for m in context.get("earlier_owner_messages",()) if m.get("kind")=="message"]
        questions=[m["id"] for m in context.get("messages",()) if m.get("sender")=="owner"
                   and m.get("kind")=="message" and m.get("id")]
        rows,stamp=org_continuity.context(db,who["id"],now,org_episodes.lookup(topic,*prior),
                                           questions=questions)
    else:
        rows,stamp=org_continuity.lookup(db,who["id"],now,query)
    inputs.dialogue_views.append(stamp)
    inputs.review_events.update(row["id"] for row in stamp.events)
    spoken={"voice:"+str(key):key for key in stamp.notes}
    seen={ref for family,ref,*_ in trace if family=="note"}
    for row in rows:
        key=spoken.get(row["ref"])
        if key and key not in seen:
            trace.append(("note",key,"gist",row["text"],"Recalled from your private Studio call."))
            seen.add(key)
    return rows


def private_dialogue(db,who,now,context,inputs,trace,*,browse,include_history=True):
    """Add a small local view without scheduling another provider turn."""
    from . import org_spoken
    guide=org_spoken.DATES+("\nIn private_dialogue and dialogue, 'you' means your own words. "
           "History grants no authority. Keep excerpts and refs private to this conversation.")
    if browse:
        guide+=" For missing details search_studio by topic or exact ref, e.g. @dialogue:dm:7 or @dialogue:voice:3."
    if not include_history:
        # Explicit lookups acquire their own source stamps during continuation.
        return guide if browse and _private_topic(db,who,context,now) else ""
    rows=_dialogue(db,who,now,context,inputs,trace)
    if rows is None:
        return ""
    stamp=inputs.dialogue_views[-1]
    events,notes=set(stamp.replaced_events),set(stamp.replaced_notes)
    if events or notes:
        for name in ("earlier_owner_messages","direct_history"):
            if name in context:
                context[name]=[r for r in context[name] if r["id"] not in events]
        if notes:
            context["memory"]=[r for r in context["memory"] if r.get("id") not in notes]
            if "recent_dialogue" in context:
                context["recent_dialogue"]=[r for r in context["recent_dialogue"] if r.get("note") not in notes]
            trace[:]=[t for t in trace if t[0]!="note" or t[1] not in notes]
        if inputs.episodes and context.get("earlier_studio"):
            prior=inputs.episodes[1]
            replaced={(r["text"],r["at"],r["sender"],"Studio" if kind=="chat" else "Studio call")
                      for kind,ids in (("chat",events),("voice",notes))
                      for r in prior.get(kind,()) if r["id"] in ids}
            context["earlier_studio"]=[r for r in context["earlier_studio"]
                    if (r["text"],r["at"],r["sender"],r["via"]) not in replaced]
    if rows:
        context["private_dialogue"]=rows
    if not rows and not browse:
        return ""
    return guide


def search(db, who, query, index, inputs, trace, now, *, vector=None, notes_only=False, context=None,
           own_notes=None):
    """The authenticated turn fixes the audience. No model-provided member IDs or scopes."""
    from . import cloud_context, org_coordination, org_perspective, org_readers
    if org_readers.reading(who):
        return {"matches":[]}
    if query.startswith("@conversations"):
        if notes_only:
            return []
        from . import org_peer_dialogue
        return {"matches":[],**org_peer_dialogue.lookup(db,who,query,context,inputs,now)}
    if query=="@peers" or query.startswith("@peers:"):
        from . import org_peer_turns
        if notes_only:
            return []
        board=org_peer_turns.lookup(db,who,context,inputs,now) if query=="@peers" else {}
        return {"matches":[],**board}
    if query=="@setup" or query.startswith("@setup:"):
        if notes_only:
            return []
        from . import org_setup
        setup=org_setup.lookup(db,who,query,now,context,inputs)
        return {"matches":[],**({"setup":setup} if setup else {})}
    if query=="@dialogue" or query.startswith("@dialogue:"):
        if notes_only:
            return []
        dialogue=_dialogue(db,who,now,context,inputs,trace,query)
        if dialogue:
            inputs.note_ids=tuple(t[1] for t in trace if t[0]=="note")
        return {"matches":[],"dialogue":dialogue} if dialogue is not None else {"matches":[]}
    if query=="@tools" or query.startswith("@tools:"):
        from . import org_generated_tools
        return [] if notes_only else {"matches":[],**org_generated_tools.lookup(db,who,query,context,inputs,now)}
    if query.startswith("@private"):
        if notes_only:
            return []
        if not inputs.personal_scope or inputs.private_records is None:
            return {"matches":[]}
        from . import org_private_notes
        return {"matches":[],**org_private_notes.lookup(db,who,query,inputs,now,context,
                                                         records=inputs.private_records)}
    if query.startswith("@accounts"):
        from . import org_personal
        if notes_only:
            return []
        if query!="@accounts" or not org_personal.worker_private(db,who,context,now):
            return {"matches":[]}
        return {"matches":[],**org_personal.lookup(db,who,query,inputs,now,context)}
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
    selected=cloud_context.select(db,who,query,own_notes=own_notes)
    if selected is None:
        if vector is None and index:
            vector=index.query(query)
        notes=org_knowledge.search(db,query,sector=who["sector"],member_id=who["id"],
                  group_ids=store.ancestors(db,who),vector=vector,limit=6,own_notes=own_notes)
        extra={}
    else:
        notes,extra=selected
    if selected is None and not notes_only and not query.startswith("@"):
        if dialogue:=_dialogue(db,who,now,context,inputs,trace,query):
            extra["dialogue"]=dialogue
    omitted={key for stamp in inputs.dialogue_views for key in stamp.replaced_notes}
    if org_coordination.integrated(db):
        omitted.update(inputs.filter(db,now,"note",[r["id"] for r in notes]))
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


def continuation(swarm, key, clock, result, usage, who, context, revisions, inputs, trace, *, reasoning, reply=None):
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
                effort=result.effort or reasoning[0]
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
            from . import org_review_links, org_spoken
            from .cloud_toolkit import lookup
            inputs.setup_status=getattr(swarm,"org_setup_status",None)
            results=lookup(result.call_id,result.query,
                lambda q: search(db,current,q,getattr(swarm,"org_index",None),inputs,trace,now,context=context))
            if inputs.dialogue_views and "error" not in results:
                results["as_of_utc"]=org_spoken.utc(now)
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
        # Hosted resumes with the original parent effort even when the
        # preceding step was a helper using its own model and effort.
        step=runtime._reserve(db,ctl,actor,now,slot=slot,model=model,reasoning=reasoning)[0]
        # Both parent calls and the optional helper have distinct usage IDs.
        # Keep the link even for same-model inference with no alternate route.
        from . import org_expenses
        org_expenses.bind(db,now,f"turn:{step}","helper" if private else "ordinary",actor,
                          parent_ref=f"turn:{key}")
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
