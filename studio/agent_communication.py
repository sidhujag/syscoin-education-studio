"""Deliberate ordinary Studio communication through the actor's signed SDK.

The standing local change capability authorizes choices, not automatic
publication. A selected operation stays in the existing private model receipt.
"""
import json
from .agent_store import digest, encode, text, identifier

NAME="studio_message"


def approval(db,actor,route,goal='',*,live=False):
    from . import agent_files,agent_iterative as loop, agent_studio_turn as studio
    if not agent_files.shared_scope(db):
        return None
    saved=loop._standing(db)
    if not saved or saved["config"]=="null":
        return None
    config=json.loads(saved["config"])
    if ("changes" not in studio.capabilities(config) or not studio._scope_matches(db,config)):
        return None
    # Live has its independently admitted current voice grant. Ordinary
    # standing route availability is credential readiness, not call balance.
    if not live and route not in loop._routes(db,actor,config):
        return None
    person=db.execute("SELECT identity,epoch FROM person WHERE actor=? AND NOT paused",(actor,)).fetchone()
    if not person:
        return None
    # A current iterative assignment/goal may narrow its standing allowance.
    # Ordinary mail has an existing goal but no iterative policy.
    effective=loop.policy(db,goal) if goal else None
    pin=""
    if effective:
        policy=json.loads(effective["config"])
        if ("changes" not in studio.capabilities(policy) or not studio._scope_matches(db,policy)
                or not loop._standing_current(db,actor,policy) or route not in loop._routes(db,actor,policy)):
            return None
        pin=digest(policy)
    return [saved["generation"],config["studio_scope"],goal,pin,live,person["identity"],person["epoch"]]


def contract(db,actor,route,goal='',*,live=False,existing=()):
    if not approval(db,actor,route,goal,live=live):
        return ()
    from .agent_decisions import native_function
    string=dict(type="string")
    integer=dict(type="integer")
    def choice(action,**props):
        fields=dict(action=dict(type="string",enum=[action]),**props)
        return dict(type="object",properties=fields,required=list(fields),additionalProperties=False)
    # Existing Work metadata choices already expose the same signed query.
    # Keep the generic exact group lookup (known ID need not be in that page).
    choices=[choice("group",group_id=integer),choice("direct",member=string,body=string),
             choice("post",group_id=integer,revision=integer,audience=string,body=string)]
    if not any(p.get("studio")=="contacts" and p.get("search") is True for p in existing):
        choices.insert(0,choice("contacts",query=string))
    choices.insert(0,choice("contacts_page",query=string,after=string,grant=string))
    if not any(p.get("studio")=="channels" and "before" not in p for p in existing):
        choices.insert(0,choice("groups",before=integer))
    return (native_function(NAME,
        "Find current Studio colleagues or groups, inspect a group's audience, or deliberately send an ordinary message. "
        "Use exact current member ID for a direct message, or the inspected group's ID, revision and audience for a group message. "
        "Choose whom to contact and what to say. Share only audience-appropriate content, never private records or credentials. "
        "An unavailable or unconfirmed send is not a delivered message.",
        dict(operation=dict(anyOf=choices))),)


def settle(db,actor,request,call,args,*,at,source,approved):
    from . import agent_local_effects
    row=db.execute("SELECT route,proposed FROM agent_model_runs WHERE actor=? AND request_id=?",(actor,request)).fetchone()
    if not row or not approved or approval(db,actor,row["route"],approved[2],live=approved[4])!=approved:
        raise ValueError("Check the current communication approval.")
    value=args["operation"]
    checksum=digest(value)
    for earlier in json.loads(row["proposed"] or "{}").get(agent_local_effects.FIELD,()):
        if earlier["key"]==digest(call):
            if (earlier["name"]!=NAME or earlier["source"]!=source
                    or earlier["result"].get("_request")!=checksum):
                raise ValueError("This communication call was already handled.")
            return agent_local_effects.visible_result(earlier["result"])
    action=value["action"]
    if action in ("contacts","contacts_page"):
        text(value["query"],200,empty=True)
        if action=="contacts_page":
            text(value["after"],4096)
            text(value["grant"],4096)
    elif action in ("groups","group","post"):
        key="before" if action=="groups" else "group_id"
        if type(value[key]) is not int or not (0 if key=="before" else 1)<=value[key]<2**53:
            raise ValueError("Choose a current group.")
    if action=="direct":
        identifier(value["member"])
    if action=="post":
        if type(value["revision"]) is not int or not 0<value["revision"]<2**53:
            raise ValueError("Inspect the current audience.")
        text(value["audience"],64)
    if action in ("direct","post"):
        text(value["body"],1200)
    if action not in ("contacts","contacts_page","groups","group","direct","post"):
        raise ValueError("Choose a communication action.")
    result=dict(state="requested",_communication=value,_approval=approved,_request=checksum)
    agent_local_effects.record(db,actor,request,call,NAME,result,at=at,source=source,origins={})
    return agent_local_effects.visible_result(result)


def pending(db,actor,request,key=None):
    from . import agent_local_effects
    return agent_local_effects.pending_file(db,actor,request,"_communication",key,name=NAME,states=("requested","unconfirmed"))


def fulfill(agent,request,*,current,verify_source=None,validate=None,key=None):
    from . import agent_files,agent_local_effects,agent_local,agent_studio_turn
    with agent.store() as db:
        selected=pending(db,agent.actor,request,key)
        if not selected:
            return None
        row,_,effect,value=selected
        route=row["route"]
        key=effect["key"]
        approved=effect["result"]["_approval"]
    def authorized(db):
        original=pending(db,agent.actor,request,key)
        return bool(original and original[3]==value and current(db)
                    and approval(db,agent.actor,route,approved[2],live=approved[4])==approved
                    and (validate is None or validate(db,value)))
    action=value["action"]
    operation="message-"+digest([request,key])
    writing=action in ("direct","post")
    attempted=False
    uncertain=bool(effect["result"].get("_dispatching"))
    def unavailable_transport():
        if uncertain:
            return dict(state="unconfirmed")
        with agent.store(write=True) as db:
            return agent_local_effects.finish_file(db,agent.actor,request,"_communication",key,value,
                dict(state="held"),agent_local.now(),name=NAME,states=("requested","unconfirmed"))
    with agent.store() as db:
        sdk=agent_files.shared_scope(db)
    if not sdk:
        return unavailable_transport()
    try:
        from . import agent_arrival,agent_chat
    except ModuleNotFoundError as error:
        if error.name!="cryptography":
            raise
        return unavailable_transport()
    def check(db):
        nonlocal attempted
        if not authorized(db):
            return False
        if writing:
            attempted=True
        return True
    try:
        if uncertain and action=="direct":
            # A previous process crossed the write boundary. The direct
            # protocol has no receipt-only lookup, so never automatically
            # resend this intent as though it were a read.
            return dict(state="unconfirmed")
        if verify_source is not None and not verify_source():
            raise ValueError("Check current Studio access.")
        wire=agent_studio_turn.transport(agent)
        client=agent_chat.Client(agent,wire,before_dispatch=authorized)
        if action in ("contacts","contacts_page"):
            value_out=client.contacts(query=value["query"],**({k:value[k] for k in ("after","grant")} if action=="contacts_page" else {}))
        elif action=="groups":
            value_out=client.list(before=value["before"])
        elif action=="group":
            value_out=client.get(value["group_id"])
            from . import agent_iterative
            with agent.store() as db:
                policy=agent_iterative.policy(db,approved[2]) if approved[2] else None
                config=json.loads(policy["config"]) if policy else None
            agent_studio_turn.refresh_observations(agent,wire,current=authorized,config=config)
        else:
            # A direct member ID is the existing durable contact identity.
            # Validate its current contact before sending. The signed mail
            # operation independently checks current pair access/preferences.
            if action=="direct":
                people=client.contacts(ids=[value["member"]])
                if not any(p["id"]==value["member"] for p in people.get("items",())):
                    raise ValueError("Choose a current contact.")
            # Persist the exact dispatch boundary before handing off a
            # signed write. This is the original local receipt, not a new
            # queue or delivery-proof requirement.
            with agent.store(write=True) as db:
                if not authorized(db):
                    raise ValueError("Check the current communication approval.")
                _,proposal,original,_=pending(db,agent.actor,request,key)
                uncertain=bool(original["result"].get("_dispatching"))
                if not uncertain:
                    original["result"].update(_dispatching=True,state="unconfirmed")
                    db.execute("UPDATE agent_model_runs SET proposed=? WHERE actor=? AND request_id=?",
                               (encode(proposal),agent.actor,request))
            client.before_dispatch=check
            def send():
                if action=="direct":
                    return client._exchange("post",dict(to=value["member"],body=value["body"],
                        operation=operation,subject="",needs_reply=False))
                return client.post(value,value["body"],operation=operation)
            try:
                if uncertain:
                    if action=="direct":
                        return dict(state="unconfirmed")
                    value_out=client.receipt(operation)
                else:
                    value_out=send()
            except agent_arrival.ResponseRejected:
                raise
            except OSError:
                if uncertain or action=="direct":
                    uncertain=True
                    raise
                # A group has an existing receipt-only lookup. Direct
                # operation replay would potentially send, not just inspect.
                uncertain=True
                value_out=client.receipt(operation)
            if not isinstance(value_out,dict):
                raise OSError("Original message is unconfirmed.")
            value_out={k:v for k,v in value_out.items() if k in ("event","event_id","state")}
            if not any(type(value_out.get(k)) is int and value_out[k]>0 for k in ("event","event_id")):
                raise OSError("Original message is unconfirmed.")
        if not writing:
            kind={"contacts":"contacts","contacts_page":"contacts","groups":"channels","group":"channel"}[action]
            if kind=="channel":
                value_out={k:value_out[k] for k in ("group_id","title","revision","audience","owner_visible","members","people")}
            value_out=agent_studio_turn._compact(dict(studio=kind),value_out)
        result=dict(state="sent" if writing else "read",result=value_out)
        text(encode(result),30000)
    except agent_arrival.ResponseRejected:
        result=dict(state="unconfirmed" if uncertain else "held")
    except (OSError,ValueError,TypeError,KeyError):
        result=dict(state="unconfirmed" if attempted or uncertain else "held")
    # An unresolved original write remains in the same receipt. Another
    # recovery must never retire the first executor's still-pending result.
    if result.get("state")=="unconfirmed":
        return result
    with agent.store(write=True) as db:
        # The reader's current authority and protected contents must still
        # match in this same writer. A confirmed send remains factual even
        # if the actor is paused or a permission changes after dispatch.
        if not writing and result.get("state")=="read":
            try:
                valid=authorized(db) and (validate is None or validate(db,result))
            except (ValueError,TypeError,KeyError):
                valid=False
            if not valid:
                result=dict(state="held")
        finished=agent_local_effects.finish_file(db,agent.actor,request,"_communication",key,value,result,
            agent_local.now(),name=NAME,states=("requested","unconfirmed"))
        if finished is not None:
            return finished
        # A simultaneous receipt-only group read may already have settled
        # this exact original successful action. Return that actual result.
        row=db.execute("SELECT proposed FROM agent_model_runs WHERE actor=? AND request_id=?",(agent.actor,request)).fetchone()
        if row:
            for prior in json.loads(row[0] or "{}").get(agent_local_effects.FIELD,()):
                if (prior["key"]==key and prior["name"]==NAME
                        and prior["result"].get("_request")==digest(value) and prior["result"].get("state")=="sent"):
                    return agent_local_effects.visible_result(prior["result"])


def _read_record(row, effect):
    """Original private receipt, exact native read selection and returned value."""
    result=effect.get("result",{})
    value=result.get("_communication")
    if (effect.get("name")!=NAME or result.get("state")!="read" or not isinstance(value,dict)
            or result.get("_request")!=digest(value)):
        return None
    kind={"contacts":"contacts","contacts_page":"contacts","groups":"channels","group":"channel"}.get(value.get("action"))
    if kind is None:
        return None
    plan=dict(studio=kind,**{k:value[k] for k in ("query","after","grant","before","group_id") if k in value})
    return dict(request=row["request_id"],route=row["route"],key=effect["key"],approval=result["_approval"],
        kind=kind,plan=plan,value=result["result"],visible={"state":"read","result":result["result"]})


def records(db,actor,requests):
    """Reopen only already selected private model receipts."""
    result=[]
    for request in dict.fromkeys(requests):
        row=db.execute("SELECT request_id,route,proposed FROM agent_model_runs WHERE actor=? AND request_id=? AND scope='private'",
                       (actor,request)).fetchone()
        if row:
            for effect in json.loads(row["proposed"] or "{}").get("own_effects",()):
                if record:=_read_record(row,effect):
                    result.append(record)
    return result


def _projected(prompt):
    try:
        body=json.loads(prompt)
    except (ValueError,TypeError):
        return {},[]
    if not isinstance(body,dict):
        return {},[]
    earlier=body.get("earlier_local_results",[])
    values=[body.get("previous_local_results",{}),*(earlier if isinstance(earlier,list) else [])]
    selected=[]
    for value in values:
        entry=value.get(NAME) if isinstance(value,dict) else None
        result=entry.get("result") if isinstance(entry,dict) else None
        if isinstance(result,dict) and result.get("state")=="read":
            selected.append(entry)
    return body,selected


def projected(db,actor,prompt,*,goal="",previous=()):
    """Bind current local result projections, not historical memory searches."""
    _,values=_projected(prompt)
    if not values:
        return {}
    wanted={digest(value["result"]) for value in values}
    if not previous and goal:
        from . import agent_memory
        previous=[row[0] for row in db.execute("""SELECT r.request_id FROM checkpoints c
            JOIN agent_model_runs r ON r.actor=? AND r.usage_ref=json_extract(c.receipt,'$.usage_ref')
            WHERE c.goal=? AND c.phase IN ('iterate','answer') ORDER BY c.step DESC LIMIT ?""",
            (actor,goal,agent_memory.RECENT_OBSERVATIONS))]
    found={}
    for record in records(db,actor,previous):
        key=digest(record["visible"])
        if key in wanted:
            found.setdefault(key,record)
    return {key:found.get(key) for key in wanted}


def current_record(db,actor,record):
    """Current local consent and exact immutable private read result."""
    if not record:
        return False
    pin=record["approval"]
    return (approval(db,actor,record["route"],pin[2],live=pin[4])==pin
            and record in records(db,actor,[record["request"]]))


def recheck(agent,selected,*,current):
    """Revalidate only current results actually about to enter a model request."""
    from . import agent_studio_turn
    from .agent_local import _Wait
    valid=set()
    for key,record in selected.items():
        if record is None:
            continue
        def authorized(db):
            return current(db) and current_record(db,agent.actor,record)
        try:
            with agent.store() as db:
                if not authorized(db):
                    continue
            if record["kind"]=="channels":
                from . import agent_chat
                client=agent_chat.Client(agent,agent_studio_turn.transport(agent),before_dispatch=authorized)
                value=client.list(before=record["plan"].get("before",0))
                if agent_studio_turn._compact(record["plan"],value)!=record["value"]:
                    continue
            else:
                agent_studio_turn.recheck(agent,[record],current=authorized)
            with agent.store() as db:
                if authorized(db):
                    valid.add(key)
        except ModuleNotFoundError as error:
            if error.name!="cryptography":
                raise
            continue
        except (OSError,ValueError,TypeError,KeyError,_Wait):
            continue
    return valid


def withhold(prompt,valid):
    """Keep the actual historical action, but not its now-unavailable current data."""
    body,values=_projected(prompt)
    changed=False
    for value in values:
        if digest(value["result"]) not in valid:
            value["result"]={"state":"historical_source"}
            changed=True
    return encode(body) if changed else prompt
