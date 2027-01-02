"""Existing signed Studio capabilities as optional, bounded personal Turn steps.

The local grant authorizes discovery and use, not a generic URL, provider or
data release. Metered services require a separately approved standing
capability and their existing signed service allowance. Arbitrary external
Apps invocation remains outside this adapter. Free native reads may receive
explicitly supplied goal arguments or select needed inputs from a signed
contract; change actions need an exact locally
authorized release and a current signed capability. Only a receipt pin enters
the transferable checkpoint. A lost effect is reconciled, never dispatched
again under a new request.
"""
import json

from . import agent_store
from .agent_core import POLL_STEPS
from .agent_store import digest, encode

ACTIONS = ("apps", "channels", "changes", "services")
NATIVE_READS = ("catalog", "tools", "describe", "call")
OWN_MEET = ("meet_attendance", "meet_visit")
ATTENTION_READS = (*NATIVE_READS, "card", "meet_visit")
PREFERENCE_MODES = ("normal", "muted", "blocked")
_MAX_RESULT = 24000
_METADATA = {"catalog", "tools", "describe", "channels", "invitations", "channel", "contacts", "card",
             "services", "service_preview"}


def capabilities(spec):
    values=spec.get("studio_actions", [])
    if (type(values) is not list or any(type(v) is not str or v not in ACTIONS for v in values)
            or len(set(values))!=len(values) or "changes" in values and "channels" not in values):
        raise ValueError("Choose approved signed Studio capabilities.")
    return values


def scope(db):
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='arrival_link'").fetchone():
        return None
    row=db.execute("SELECT * FROM arrival_link WHERE singleton=1").fetchone()
    if row and row["state"]=="placed" and row["origin"] and row["member"]:
        return [row[k] for k in ("origin","workspace","reference","member")]


def sdk_available():
    """A prior signed placement does not install an optional local SDK."""
    from importlib.util import find_spec
    return find_spec("cryptography") is not None


def _scope_matches(db, config):
    return sdk_available() and config.get("studio_scope") is not None and scope(db)==config["studio_scope"]


def own_meet(db, *, read=False):
    """Own attendance or current visit; signed Studio checks actual authority."""
    if not sdk_available() or not (placed:=scope(db)):
        return None
    from . import client_live
    app=_pin(client_live.meet_app_profile())
    tool=client_live.meet_visit_profile() if read else client_live.meet_attendance_profile()
    return dict(studio="meet_visit" if read else "meet_attendance",placement=placed,app=app,tool=tool,
                **({"arguments":{}} if read else {}))


def _plan_scope(db,config,plan):
    if plan["studio"] in OWN_MEET:
        return plan["placement"] if sdk_available() and scope(db)==plan["placement"] else None
    return config.get("studio_scope") if _scope_matches(db,config) else None


def _typed(row):
    value=json.loads(row["arguments"]) if row is not None else None
    return value if type(value) is dict else {}


def _release(typed):
    # Explicitly local signed-intent data. Never turn the model's free text
    # or a remembered string into a shared write.
    value=typed.get("studio_release")
    if type(value) is dict and len(encode(value).encode())<=8192:
        return value
    return {}


def _inputs(typed):
    value=typed.get("studio_inputs", {})
    return value if type(value) is dict else {}


def _pin(app):
    return {k:app[k] for k in ("id","revision","native")}


def _tools(result):
    return result.get("items",[]) if isinstance(result,dict) else []


def _offer(methods,kind,**data):
    key=f"studio:{len(methods)+1}"
    methods[key]=dict(studio=kind,**data)


def _safe_tool(tool):
    # A signed native read may record an acquisition audit only when its
    # server advertises and verifies the existing source-check contract.
    return (tool.get("effect")=="read" and not tool.get("fresh")
            and (not tool.get("protocol",{}).get("operation") or tool.get("source_check") is True))


def _board_page(tool):
    return tool.get("protocol")==dict(channel="board",command="sync",operation=False)


def _allowed_args(typed,app,tool):
    # Goal-local inputs are explicitly selected once before running the
    # model and may only be passed to the named tool. They never enter the
    # model prompt; the model sees just the field names.
    key=digest([app["id"],app["revision"],tool["name"],tool["version"]])
    supplied=_inputs(typed).get(key,{})
    if not isinstance(supplied,dict):
        return None
    props=tool["inputSchema"].get("properties",{})
    allowed={k:v for k,v in supplied.items() if k in props}
    if not set(tool["inputSchema"].get("required",[]))<=allowed.keys():
        return None
    from . import agent_app_tools
    try:
        agent_store._check(allowed)
        agent_app_tools.arguments(encode(allowed),tool["inputSchema"])
    except (ValueError,TypeError,KeyError):
        return None
    return allowed


def service_key(service,method):
    """The exact separately granted service revision, not a model-generated selector."""
    return digest(["service",service["grant_id"],service["revision"],service["target"],method])


def _service_plan(typed,grant,service,operation):
    supplied=_inputs(typed).get(service_key(service,operation["operation"]))
    if (not isinstance(supplied,dict) or set(supplied)!={"arguments","purpose","max_micros"}
            or type(supplied["max_micros"]) is not int or supplied["max_micros"]<0
            or type(operation["max_micros"]) is not int
            or not 0<=operation["max_micros"]<=min(supplied["max_micros"],service["available_micros"])
            or service["remaining"]<=0 or not isinstance(supplied["arguments"],dict)):
        return None
    try:
        agent_store._check(supplied)
        agent_store.text(supplied["purpose"],240)
        if len(encode(supplied["arguments"]).encode())>22000:
            return None
    except (ValueError,TypeError):
        return None
    return dict(studio="service_preview",request=dict(grant=grant,grant_id=service["grant_id"],
        revision=service["revision"],target=service["target"],method=operation["operation"],
        arguments=supplied["arguments"],purpose=supplied["purpose"]),
        max_micros=supplied["max_micros"],label=service["connection"])


class Waiting(Exception):
    """A signed original service request is still queued; poll, don't infer."""


def attention_cards(page):
    """Exact signed attachment pointers on the already selected private page."""
    from . import agent_arrival
    seen=set()
    for item in (page or {}).get("items", ()):
        body=item["body"]
        ref=body.get("attachment",{})
        event=item["source_id"]
        if (item["source"]=="studio_chat" and not body.get("withheld") and not body.get("superseded")
                and body.get("kind") in ("group","progress") and type(ref) is dict
                and ref.get("type")=="interactive" and ref.get("event")==event
                and type(event) is int and 0<event<2**53 and agent_arrival._hex(ref.get("revision"),64)
                and event not in seen):
            seen.add(event)
            yield dict(studio="card",event=event,revision=ref["revision"])


def menu(db,row,config,records,*,local_page=None):
    methods={}
    if plan:=own_meet(db):
        methods["studio:meet"]=plan
        methods["studio:visit"]=own_meet(db,read=True)
    if not _scope_matches(db,config):
        return methods
    caps=capabilities(config)
    if config.get("local_attention"):
        if "channels" in caps and config.get("attention_pin"):
            used={digest(r["plan"]) for r in records}
            for plan in attention_cards(local_page):
                if digest(plan) not in used:
                    _offer(methods,"card",event=plan["event"],revision=plan["revision"])
        caps=[cap for cap in caps if cap=="apps" and config.get("attention_pin")]
    # A recipient's own acknowledged preference changes the contact
    # directory snapshot, including its opaque page cursors.
    records=[r for i,r in enumerate(records) if not
             (r["kind"]=="contacts" and superseded(records,i))]
    kinds={record["kind"] for record in records}
    if "apps" in caps and "catalog" not in kinds:
        _offer(methods,"catalog")
    if "services" in caps and "services" not in kinds:
        _offer(methods,"services")
    if "channels" in caps and "channels" not in kinds:
        _offer(methods,"channels")
    if "channels" in caps and "invitations" not in kinds:
        _offer(methods,"invitations")
    if "channels" in caps and "contacts" not in kinds:
        _offer(methods,"contacts")
    typed=_typed(row)
    card=typed.get("studio_read_card")
    if "channels" in caps and type(card) is int and 0<card<2**53 and "card" not in kinds:
        _offer(methods,"card",event=card)
    used={digest(record["plan"]) for record in records}
    # Page controls must survive the bounded menu even when a catalog or
    # channel page offers many individual inspections. The cursor is supplied
    # by a completed signed read, never invented by model text.
    for rec in reversed(records):
        kind,data,previous=rec["kind"],rec["value"],rec["plan"]
        if kind in ("catalog","tools") and "apps" in caps:
            field="cursor"
            cursor=data.get("next")
        elif kind=="call" and "apps" in caps and "studio_inputs" not in typed and not config.get("local_attention"):
            # Board sync accepts only an optional integer boundary. A filtered
            # page can be empty and still have an earlier signed boundary.
            app,tool,page=previous["app"],previous["tool"],data.get("data")
            if (not isinstance(page,dict) or app.get("native") is not True or not _safe_tool(tool)
                    or tool.get("source_check") is not True
                    or not _board_page(tool)
                    or tool.get("inputSchema",{}).get("properties",{}).get("before")!=dict(type="integer",minimum=0)
                    or not any(r["kind"]=="describe" and r["plan"]["app"]==app and r["value"]==tool for r in records)):
                continue
            field="arguments"
            cursor=page.get("before")
        elif kind in ("channels","invitations") and "channels" in caps:
            field="before"
            cursor=data.get("before")
        elif (kind=="contacts" and "channels" in caps or kind=="services" and "services" in caps):
            field="after"
            cursor=data.get("after")
        else:
            continue
        if field=="after":
            if not isinstance(cursor,str) or not cursor or not isinstance(data.get("grant"),str):
                continue
            plan=dict(previous,after=cursor,grant=data["grant"])
        else:
            if type(cursor) is not int or cursor<=0:
                continue
            if field=="arguments":
                if cursor>=(previous["arguments"].get("before") or 2**63):
                    continue
                cursor=dict(previous["arguments"],before=cursor)
            plan=dict(previous,**{field:cursor})
        if digest(plan) not in used and plan not in methods.values():
            _offer(methods,kind,**{k:v for k,v in plan.items() if k!="studio"})
    if "channels" in caps:
        # A deliberate search is separate from page continuation. The model
        # chooses a bounded directory label, never a guessed peer or a URL.
        _offer(methods,"contacts",search=True)
    # One typed choice from the newest signed contacts page. Unlike a
    # shared post or invitation, a recipient's own delivery preference is
    # covered by its locally chosen change allowance, not a manager release.
    if "changes" in caps and not config.get("assignment"):
        for rec in reversed(records):
            if rec["kind"]!="contacts":
                continue
            contacts=[{k:c[k] for k in ("id","seat")} for c in _tools(rec["value"])]
            if contacts:
                _offer(methods,"preference",contacts=contacts,source=digest(rec))
            break
    controls=len(methods)
    # Inspect the newest page first. Older page results remain available as
    # receipts, but must not crowd out every newly discovered item.
    for rec in reversed(records):
        data=rec["value"]
        if rec["kind"]=="catalog" and "apps" in caps:
            for app in _tools(data):
                if not app["native"]:
                    continue  # Installed third-party invocation has its own provider contract.
                plan=dict(studio="tools",app=_pin(app),label=app["name"])
                if digest(plan) not in used:
                    _offer(methods,"tools",app=plan["app"], label=app["name"])
        elif rec["kind"]=="tools" and "apps" in caps:
            app=rec["plan"]["app"]
            for tool in _tools(data):
                if _safe_tool(tool):
                    plan=dict(studio="describe",app=app,tool=tool)
                    if digest(plan) not in used:
                        _offer(methods,"describe",app=app,tool=tool)
        elif rec["kind"]=="describe" and "apps" in caps:
            app=rec["plan"]["app"]
            tool=data
            if _safe_tool(tool) and "inputSchema" in tool and tool.get("source_check") is True:
                args=_allowed_args(typed,app,tool)
                selectable="studio_inputs" not in typed and not config.get("local_attention")
                # Optional fields are still choices. Keep the existing signed
                # Board cursor path and explicit maps (including empty maps) fixed.
                if args is not None and (not selectable or _board_page(tool)
                                         or not tool["inputSchema"].get("properties")):
                    plan=dict(studio="call",app=app,tool=tool,arguments=args)
                    if digest(plan) not in used:
                        _offer(methods,"call",app=app,tool=tool,arguments=args)
                elif selectable:
                    _offer(methods,"call",app=app,tool=tool)
        elif rec["kind"]=="services" and "services" in caps:
            for service in data["services"]:
                for op in service["operations"]:
                    if (plan:=_service_plan(typed,data["grant"],service,op)) and digest(plan) not in used:
                        _offer(methods,"service_preview",**{k:v for k,v in plan.items() if k!="studio"})
        elif rec["kind"]=="service_preview" and "services" in caps:
            plan=dict(studio="service_call",preview=data,label=rec["plan"]["label"])
            if digest(plan) not in used:
                _offer(methods,"service_call",preview=data,label=plan["label"])
        elif rec["kind"]=="channels" and "channels" in caps:
            for channel in _tools(data):
                plan=dict(studio="channel",group_id=channel["group_id"],label=channel.get("title",""))
                if digest(plan) not in used:
                    _offer(methods,"channel",group_id=channel["group_id"],label=channel.get("title",""))
        elif rec["kind"]=="invitations" and "changes" in caps:
            release=_release(typed)
            for invitation in _tools(data):
                channel=invitation["channel"]
                if release.get("kind") in ("join","decline") and release==dict(kind=release["kind"],
                        invitation=invitation["id"],group_id=channel["group_id"],
                        revision=channel["revision"],audience=channel["audience"]):
                    plan=dict(studio=release["kind"],invitation=invitation)
                    if digest(plan) not in used:
                        _offer(methods,release["kind"],invitation=invitation)
        elif rec["kind"]=="channel" and "changes" in caps:
            release=_release(typed)
            channel=data
            if (release.get("group_id")!=channel.get("group_id")
                    or release.get("audience")!=channel.get("audience")
                    or release.get("revision")!=channel.get("revision")):
                continue
            common={"kind","group_id","audience","revision"}
            if release.get("kind") in ("post","interactive"):
                field="body" if release["kind"]=="post" else "attachment"
                extras={"mentions":release["mentions"]} if field=="body" and "mentions" in release else {}
                if set(release)==common|{field}|extras.keys():
                    plan=dict(studio=release["kind"],channel=channel,**{field:release[field]},**extras)
                    if digest(plan) not in used:
                        _offer(methods,release["kind"],channel=channel,**{field:release[field]},**extras)
            elif release.get("kind")=="invite" and set(release)==common|{"member","seat"}:
                for contacts in (r["value"] for r in records if r["kind"]=="contacts"):
                    for contact in _tools(contacts):
                        if contact["id"]==release["member"] and contact["seat"]==release["seat"]:
                            plan=dict(studio="invite",channel=channel,contact=contact)
                            if digest(plan) not in used:
                                _offer(methods,"invite",channel=channel,contact=contact)
            elif release.get("kind")=="leave" and set(release)==common:
                plan=dict(studio="leave",channel=channel)
                if digest(plan) not in used:
                    _offer(methods,"leave",channel=channel)
        elif rec["kind"]=="card" and "changes" in caps:
            release=_release(typed)
            if (set(release)=={"kind","event","stamp","button","values"} and release["kind"]=="respond"
                    and release["event"]==data["event"] and release["stamp"]==data["stamp"]
                    and type(release["values"]) is dict):
                plan=dict(studio="respond",card=data,button=release["button"],values=release["values"])
                if digest(plan) not in used:
                    _offer(methods,"respond",card=data,button=release["button"],values=release["values"])
    if "changes" in caps and "channels" in caps and _release(typed).get("kind")=="create":
        release=_release(typed)
        if set(release)=={"kind","title"} and digest(dict(studio="create",title=release["title"])) not in used:
            _offer(methods,"create",title=release["title"])
    # Keep navigation controls and approved operations reachable before
    # optional per-item inspections, independent of unrelated browse volume.
    choices=list(methods.items())
    choices[controls:]=sorted(choices[controls:],key=lambda item:
        item[1]["studio"] in _METADATA and item[1]["studio"]!="service_preview")
    return dict(choices[:32])


def incoming_peers(page):
    """Only exact received member-to-member DMs, not owner/group/call prose."""
    peers=set()
    for item in (page or {}).get("items",[]):
        body=item["body"]
        sender=body.get("sender")
        if (item["source"]=="studio_chat" and body.get("direction")=="incoming"
                and body.get("kind") in ("message","progress","handoff") and isinstance(sender,str)
                and body.get("thread")=="pair:"+":".join(sorted((sender,item["scope"][2])))):
            peers.add(sender)
    return peers


def attention_contacts(agent,page,*,current):
    """Resolve only exact received DM senders, independently of the roster size."""
    from . import agent_chat
    wanted=sorted(incoming_peers(page))
    if not wanted:
        return []
    client=agent_chat.Client(agent,transport(agent),before_dispatch=current)
    found={}
    for start in range(0,len(wanted),agent_chat._CONTACT_LIMIT):
        ids=wanted[start:start+agent_chat._CONTACT_LIMIT]
        for contact in _tools(client.contacts(ids=ids)):
            if contact["id"] in ids:
                found[contact["id"]]={k:contact[k] for k in ("id","seat")}
    return [found[k] for k in sorted(found)]


def attention_preference(page,contacts):
    from . import agent_observation_turn as attention
    peers=incoming_peers(page)
    choices=[c for c in contacts if c["id"] in peers]
    if choices:
        return dict(studio="preference",contacts=choices,source=digest(attention.pin(page)))


def selection_schema(plan):
    if plan.get("studio") in ("call","meet_attendance") and "arguments" not in plan:
        return plan["tool"]["inputSchema"]
    if plan.get("studio")=="contacts" and plan.get("search") is True:
        return dict(type="object",properties=dict(query=dict(type="string",maxLength=200)),
                    required=["query"],additionalProperties=False)
    if plan.get("studio")=="preference" and "contacts" in plan:
        return dict(type="object",properties=dict(
            member=dict(type="string",enum=[c["id"] for c in plan["contacts"]]),
            mode=dict(type="string",enum=list(PREFERENCE_MODES))),
            required=["member","mode"],additionalProperties=False)


def native_schema(plan):
    """Permit null as the omission marker without requiring it from sparse callers."""
    schema=selection_schema(plan)
    if not schema:
        return
    properties=schema["properties"]
    required=set(schema.get("required",()))
    if required==properties.keys():
        return schema
    omit=dict(type="null",description="Omit this optional input.")
    fields={k:v if k in required else dict(anyOf=[v,omit]) for k,v in properties.items()}
    return dict(schema,properties=fields)


def native_selection(plan,value):
    """Remove only omission markers for declared optional inputs before pinning."""
    if isinstance(value,dict):
        schema=selection_schema(plan)
        optional=schema["properties"].keys()-set(schema.get("required",()))
        value={k:v for k,v in value.items() if v is not None or k not in optional}
    select(plan,value)
    return value


def select(plan,choice):
    schema=selection_schema(plan)
    if schema is None:
        if choice is not None:
            raise ValueError("Choose a supported signed Studio selection.")
        return plan
    if plan.get("studio") in ("call","meet_attendance"):
        from . import agent_app_tools
        if choice in (None,"") and not schema.get("required"):
            choice={}
        return dict(plan,arguments=agent_app_tools.arguments(encode(choice),schema))
    if plan.get("studio")=="contacts" and plan.get("search") is True:
        if type(choice) is not dict or set(choice)!={"query"}:
            raise ValueError("Choose a current contact search.")
        from .client_dialogue import clean
        return dict(studio="contacts",query=clean(choice["query"],200,"contact search"))
    if (type(choice) is not dict or set(choice)!={"member","mode"}
            or choice["mode"] not in PREFERENCE_MODES):
        raise ValueError("Choose an offered colleague and direct-message preference.")
    contact=next((c for c in plan["contacts"] if c["id"]==choice["member"]),None)
    if contact is None:
        raise ValueError("Choose a colleague on the current signed contact page.")
    return dict(studio="preference",contact=contact,mode=choice["mode"],source=plan["source"])


def describe(plan):
    kind=plan["studio"]
    if kind=="contacts" and plan.get("search") is True:
        return dict(name="search_contacts",purpose="Search current permitted colleagues by directory name, role, sector or ID. Use only plain non-private labels, not private notes or credentials.",
                    contract=selection_schema(plan))
    if kind=="meet_visit":
        return dict(name=plan["tool"]["name"],purpose=plan["tool"]["description"],app=plan["app"]["id"],effect="read")
    if kind in ("call","meet_attendance"):
        tool=plan["tool"]
        return dict(name=tool["name"],kind="studio_capability",app=plan["app"]["id"],
                    purpose=tool["description"],contract=tool["inputSchema"],
                    input_fields=sorted(plan.get("arguments",tool["inputSchema"].get("properties",{}))),effect=tool["effect"],
                    **({"selection":"arguments"} if "arguments" not in plan else {}))
    if selection_schema(plan):
        return dict(name="preference",purpose="Choose your own direct-message delivery preference for one listed colleague.",
                    contract=selection_schema(plan))
    if kind=="describe":
        return dict(name="inspect_operation",app=plan["app"]["id"],operation=plan["tool"]["name"],
                    purpose=plan["tool"]["description"])
    if kind=="tools":
        return dict(name="more_tools" if "cursor" in plan else "inspect_app",app=plan["app"]["id"],
                    purpose="Read the next native operation page." if "cursor" in plan else "Inspect available native operation contracts.")
    if kind=="service_preview":
        return dict(name="preview_service",service=plan["label"],operation=plan["request"]["method"],
                    input_fields=sorted(plan["request"]["arguments"]),max_micros=plan["max_micros"],
                    purpose="Read the exact price and plan for the locally approved service inputs. No reservation.")
    if kind=="service_call":
        return dict(name="call_service",service=plan["label"],operation=plan["preview"]["request"]["method"],
                    max_micros=plan["preview"]["max_micros"],
                    purpose="Reserve and submit this exact metered service plan. The original service grant pays.")
    if kind=="channel":
        return dict(name="inspect_channel",group_id=plan["group_id"],purpose="Inspect the current shared channel.")
    if kind=="card":
        return dict(name="card",event=plan["event"],purpose="Read the current signed shared card.")
    if kind in ("catalog","channels","invitations","contacts","services"):
        if "cursor" in plan or "before" in plan or "after" in plan:
            return dict(name="more_"+kind,purpose="Read the next signed Studio capability page.")
        return dict(name=kind,purpose="Read current signed Studio capability metadata.")
    return dict(name=kind,purpose="Submit the exact locally authorized shared change; no model-composed input is released.")


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS agent_studio_turn(
        goal TEXT NOT NULL REFERENCES goals(id), step TEXT PRIMARY KEY,
        plan TEXT NOT NULL, scope TEXT NOT NULL, route TEXT NOT NULL,
        state TEXT NOT NULL, value TEXT NOT NULL DEFAULT '')""")


def load(db,goal,step):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_studio_turn'").fetchone():
        return db.execute("SELECT * FROM agent_studio_turn WHERE goal=? AND step=?",(goal,step)).fetchone()


def defer_check(db,goal,step,*,metadata=False):
    """Bound exact receipt or unpaid metadata retries, without dispatching an effect.

    An unconfirmed row's value is otherwise unused until its real result
    replaces it. Keep the counter device-local with this exact operation.
    """
    row=load(db,goal,step)
    state,key,limit=("prepared","read_checks",5) if metadata else ("unknown","receipt_checks",4)
    if not row or row["state"]!=state:
        return 0
    try:
        if metadata and json.loads(row["plan"])["studio"] not in _METADATA:
            return 0
        saved=json.loads(row["value"]) if row["value"] else {}
        count=saved[key] if row["value"] else 0
    except (KeyError,TypeError,ValueError):
        return 0
    if type(count) is not int or not 0<=count<limit:
        return 0
    count+=1
    if not db.execute("""UPDATE agent_studio_turn SET value=? WHERE goal=? AND step=?
                        AND state=? AND value=?""",
                      (encode(dict(saved,**{key:count})),goal,step,state,row["value"])).rowcount:
        return 0
    return 30*(2**(count-int(metadata))) if count<limit else 0


def _record(saved):
    return dict(kind=json.loads(saved["plan"])["studio"],plan=json.loads(saved["plan"]),
                value=json.loads(saved["value"]))


def expected(db,goal,step,config):
    saved=load(db,goal,step)
    if (not saved or saved["state"]!="completed"
            or json.loads(saved["scope"])!=_plan_scope(db,config,json.loads(saved["plan"]))):
        raise ValueError("Check the original signed Studio receipt.")
    record=_record(saved)
    proof=dict(studio=step,stamp=digest(record))
    return dict(ok=True,studio=record["kind"],stamp=proof["stamp"]),proof,record


def attention_origin(db,ref):
    """Exact signed read results actually available to this private model step."""
    from . import agent_iterative as loop, agent_recall
    try:
        goal,step=agent_recall._work_observation_key(ref)
        saved=loop.policy(db,goal);config=json.loads(saved["config"])
        row=db.execute("SELECT g.step,g.context,p.identity FROM goals g CROSS JOIN person p WHERE g.id=?",(goal,)).fetchone()
        if (not row or not 2<=step<=row["step"] or config["identity"]!=row["identity"]
                or row["context"]!="private" or not config.get("local_attention")
                or config.get("attention_page")!=digest(config["attention_pin"])
                or not _scope_matches(db,config)):
            return None
        sources=[]
        for cp in db.execute("""SELECT c.step,c.value,c.receipt,p.value AS choice FROM checkpoints c
                JOIN checkpoints p ON p.goal=c.goal AND p.step=c.step-1 AND p.phase='iterate'
                WHERE c.goal=? AND c.phase='iterate_tool' AND c.step<?""",(goal,step)):
            proof=json.loads(cp["receipt"])
            if proof["studio"]!=digest([row["identity"],goal,cp["step"]]):
                return None
            actual,witness,record=expected(db,goal,proof["studio"],config)
            prior=json.loads(cp["choice"])
            if (record["kind"] not in ATTENTION_READS or load(db,goal,proof["studio"])["route"]!=saved["route"]
                    or actual!=json.loads(cp["value"]) or proof!=witness
                    or prior.get("tool_plan")!=dict(studio=record["kind"],pin=digest(record["plan"]))):
                return None
            sources.append((cp["step"],proof))
        if sources:
            return dict(stamp=digest([row["identity"],goal,step,config["attention_page"],sorted(sources)]))
    except (KeyError,IndexError,TypeError,ValueError):
        return None


def transport(agent):
    from . import agent_arrival
    with agent.store() as db:
        placed=scope(db)
    if not placed:
        raise ValueError("Check your placement.")
    return agent_arrival.https(placed[0])


def _compact(plan,result):
    # Never store a provider credential, raw opaque UI view or a response
    # too large to handle in the next model step.
    kind=plan["studio"]
    if kind=="catalog":
        result=dict(items=[{k:a[k] for k in ("id","revision","native","name","description")} for a in result["items"]
             if a.get("enabled") and a.get("permissions",{}).get("invoke")],next=result.get("next"))
    elif kind=="tools":
        result=dict(items=[{k:t[k] for k in ("name","title","description","version","inputSchema","effect","fresh","protocol","source_check") if k in t}
                           for t in result["items"] if t.get("native")],next=result.get("next"))
    elif kind=="describe":
        result={k:result[k] for k in ("name","title","description","version","inputSchema","effect","fresh","protocol","source_check") if k in result}
    elif kind in ("call",*OWN_MEET):
        result={k:result[k] for k in ("app","revision","tool","version","request_id","state","summary","data","timestamps","source_stamp") if k in result}
    elif kind=="services":
        result={k:result[k] for k in ("grant","services","after")}
    elif kind in ("channels","invitations"):
        result=dict(items=result["items"],before=result.get("before",0))
    elif kind=="contacts":
        result={k:result[k] for k in ("items","after","grant")}
    agent_store._check(result)
    if len(encode(result).encode())>_MAX_RESULT:
        raise ValueError("Choose a smaller Studio result.")
    return result


def superseded(records,index):
    record=records[index]
    kind=record["kind"]
    for later in records[index+1:]:
        plan=later["plan"]
        if kind=="channel" and plan.get("channel")==record["value"]:
            # A committed membership or message action is its own historical
            # receipt. No need to reopen a source that may now be withdrawn.
            return True
        if kind=="card" and plan.get("card")==record["value"] and later["kind"]=="respond":
            return True
        if kind=="contacts" and later["kind"]=="preference":
            return True  # A successful preference replaces the old directory snapshot.
    return False


def projection(records):
    def visible(record):
        value=record["value"]
        if record["kind"]=="services":
            return {k:v for k,v in value.items() if k!="grant"}
        if record["kind"]=="service_preview":
            return {k:v for k,v in value.items() if k!="request"}
        return value
    return [dict(source="studio_tool",audience="agent_private",kind=r["kind"],
                 result={"state":"historical_source"} if superseded(records,i) else visible(r))
            for i,r in enumerate(records) if i>=len(records)-2]


def recheck(agent,records,*,current):
    """Current app permission must still cover every private result we use."""
    from . import agent_apps, agent_chat
    wire=None
    for index,record in enumerate(records):
        if superseded(records,index):
            continue
        plan=record["plan"]
        kind=record["kind"]
        if kind not in ("call","card","channel","contacts","service_call"):
            continue
        if wire is None:
            wire=transport(agent)
        if kind=="call":
            previous=record["value"]
            client=agent_apps.Client(agent,wire,before_dispatch=current)
            reply=client.receipt(plan["app"],previous["request_id"])
            if (reply.get("state")!="succeeded" or any(reply.get(k)!=previous.get(k)
                    for k in ("app","revision","tool","version","request_id"))):
                raise ValueError("The original app result is no longer available.")
            if "data" in previous:
                selector=plan["arguments"].get("query") if plan["tool"].get("protocol",{}).get("channel")=="reference-search" else None
                client.check_source(plan["app"],previous["request_id"],previous["source_stamp"],query=selector)
        elif kind=="service_call":
            from . import agent_resources
            prior=record["value"]
            result=agent_resources.Client(agent,wire,before_dispatch=current).result(
                grant=plan["preview"]["request"]["grant"],operation=prior["operation"])
            try:
                unchanged=_service_receipt(plan,prior["operation"],result)==prior
            except Waiting:
                unchanged=False
            if not unchanged:
                raise ValueError("The original service result changed or is no longer available.")
        elif kind=="card":
            reply=agent_chat.Client(agent,wire,before_dispatch=current).card(plan["event"])
            if _compact(plan,reply)!=record["value"]:
                raise ValueError("The original card changed.")
        elif kind=="contacts":
            reply=agent_chat.Client(agent,wire,before_dispatch=current).contacts(
                after=plan.get("after",""),grant=plan.get("grant"),
                **({"query":plan["query"]} if "query" in plan else {}))
            if _compact(plan,reply)!=record["value"]:
                raise ValueError("The original contacts page changed.")
        else:
            # Current membership, not possession of an earlier channel view.
            reply=agent_chat.Client(agent,wire,before_dispatch=current).get(plan["group_id"])
            if reply["audience"]!=record["value"]["audience"]:
                raise ValueError("The original channel audience changed.")


def _service_receipt(plan,operation,result):
    preview=plan["preview"]
    request=preview["request"]
    if (any(result.get(k)!=request[k] for k in ("grant_id","revision","method"))
            or any(result.get(k)!=preview[k] for k in ("digest","max_micros"))
            or type(result.get("id")) is not int or result["id"]<1):
        raise ValueError("Review the original service receipt.")
    state=result.get("state")
    if state in ("queued","running","claimed","dispatch","pending"):
        raise Waiting()
    if state not in ("succeeded","failed","held","withheld"):
        raise ValueError("The original service request is unconfirmed.")
    return dict(operation=operation,**result)


def native_read(apps,plan,operation,*,attempted=False,dispatch=lambda:None):
    """The same exact source-checked native operation on any actor-owned turn."""
    kind=plan["studio"]
    if kind=="catalog":
        result=apps.catalog(filter="enabled",cursor=plan.get("cursor",0))
    elif kind=="tools":
        result=apps.tools(plan["app"],cursor=plan.get("cursor",0))
    elif kind=="describe":
        result=apps.describe(plan["app"],plan["tool"],source_check=True)
        if result["name"]!=plan["tool"]["name"] or result["version"]!=plan["tool"]["version"]:
            raise ValueError("The approved operation contract changed.")
    elif kind=="call":
        app,tool=plan["app"],plan["tool"]
        if attempted:
            result=apps.receipt(app,operation)
        else:
            actual=apps.describe(app,tool,source_check=True)
            if any(actual.get(k)!=tool.get(k) for k in ("name","version","effect","fresh","protocol","inputSchema","source_check")):
                raise ValueError("The approved operation contract changed.")
            dispatch()
            result=apps.call(app,tool,plan["arguments"],request_id=operation,source_check=True)
        if (result.get("app"),result.get("revision"),result.get("tool"),result.get("version"),result.get("request_id"))!=(
            app["id"],app["revision"],tool["name"],tool["version"],operation):
            raise ValueError("Review the original app receipt.")
        if result.get("state")!="succeeded":
            raise ValueError("The app operation is not confirmed.")
        if "data" in result and not isinstance(result.get("source_stamp"),str):
            raise ValueError("The original app result has no checkable source.")
        if "data" not in result:
            result=dict(result,state="confirmed_status_only",summary="Original invocation confirmed; its private result was not recovered.")
    else:
        raise ValueError("Choose a native read.")
    return result


def native_meet(apps,plan,operation,*,attempted=False,dispatch=lambda value:None,pinned=None):
    """One exact own-Meet invocation; Studio owns consent and the current visit."""
    app,expected=plan["app"],plan["tool"]
    read=plan["studio"]=="meet_visit"
    contract=("name","effect","fresh","protocol","inputSchema")
    if attempted:
        tool=(pinned or {}).get("tool")
        if not isinstance(tool,dict) or any(tool.get(k)!=expected.get(k) for k in contract):
            raise ValueError("Review the original own-Meet contract.")
        result=apps.receipt(app,operation)
    else:
        choices=[item for item in apps.tools(app,query=expected["name"])["items"]
                 if item["name"]==expected["name"]]
        if len(choices)!=1:
            raise ValueError("The own Meet operation is not currently available.")
        tool=apps.describe(app,choices[0],source_check=read)
        if any(tool.get(k)!=expected.get(k) for k in contract):
            raise ValueError("The current own Meet operation changed.")
        # The signed descriptor includes the exact consent-bound version.
        # Store it in the existing original operation row before dispatch.
        dispatch(dict(tool=tool,receipt_checks=0))
        result=apps.call(app,tool,plan["arguments"],request_id=operation,source_check=read)
    if (result.get("app"),result.get("revision"),result.get("tool"),result.get("version"),result.get("request_id"))!=(
            app["id"],app["revision"],tool["name"],tool["version"],operation) or result.get("state")!="succeeded":
        raise ValueError("Review the original own-Meet receipt.")
    if read:
        if "data" not in result:
            return dict(result,state="confirmed_status_only",summary="Original visit read confirmed; its result was not recovered.")
        data=result["data"]
        if (not isinstance(data,dict) or "meet" not in data or
                not isinstance(result.get("source_stamp"),str) or
                data["meet"] is not None and not isinstance(data["meet"],dict)):
            raise ValueError("The original current visit result is invalid.")
        return result
    if "data" in result and (not isinstance(result["data"],dict) or result["data"].get("accepted") is not True):
        raise ValueError("The original attendance was not accepted.")
    return result


def read_current(read,current,*,follow_sequence=False):
    """Bound exact readback on a concurrent signed sequence, never a new effect."""
    from time import monotonic,sleep
    from . import agent_arrival
    attempt=0
    while True:
        started=monotonic()
        try:
            return read()
        except (ValueError,OSError) as exc:
            sequence=isinstance(exc,(agent_arrival.Superseded,agent_arrival.StaleSequence,
                                     agent_arrival.SequenceRejected))
            if sequence and follow_sequence:
                # A real newer local request may retire any number of older
                # read responses. Never extend a same-sequence rejection.
                if getattr(exc,"sequence_advanced",False) and current():
                    continue
                raise
            concurrent=(sequence or isinstance(exc,OSError) and not isinstance(exc,agent_arrival.ResponseRejected)
                        and monotonic()-started<1)
            if not concurrent or attempt==2 or not current():
                raise
            attempt+=1
            sleep(.02*attempt)


class NativeReader:
    """A bounded, actor-local session view. No provider request or new store."""
    def __init__(self,agent,wire,config,*,current,observer,ticket,snapshot):
        from threading import Event
        self.agent,self.wire,self.config=agent,wire,config
        self.authorized,self.observer,self.ticket=current,observer,ticket
        self.snapshot=snapshot
        self.admit=None
        self.stopped=Event()
        self.records=[]
        self._delivery={}
        # A live reader is one bounded turn, not a resumable private goal.
        self.limit=(min(config["steps"],POLL_STEPS)-1)//2

    def close(self):
        self.stopped.set()

    def finish_delivery(self,call_id,received):
        """The read has already spent its slot. Only a received answer can offer choices."""
        if any(r["call_id"]==call_id for r in self.records):
            self._delivery[call_id]=received

    def current(self,db=None):
        if self.stopped.is_set():
            return False
        if db is not None:
            return self.authorized(db)
        with self.agent.store() as db:
            return self.authorized(db)

    def _menu(self,*,offering=None):
        with self.agent.store() as db:
            if not self.current(db) or len(self.records)>=self.limit:
                return {}
            # Only received metadata advances discovery. A later explicit
            # request must read it afresh. Executed operations stay spent.
            records=[]
            for r in self.records:
                if r is offering or self._delivery.get(r["call_id"]):
                    records.append(r)
                elif r["kind"] not in _METADATA:
                    records.append(dict(r,value={}))  # Spent, but no cursor from an interrupted answer.
            plans=menu(db,None,self.config,records).values()
            return {("catalog" if p["studio"]=="catalog" and not records else digest(p)):p
                    for p in plans if p["studio"] in NATIVE_READS}

    def choose(self,choice,call_id,selection=None):
        from . import agent_apps,agent_arrival
        current=self.current
        dispatching=attempted=False
        # Use the same exact signed read and typed choice as a private goal.
        # A live call is not a new approval to disclose memory or buy a service.
        try:
            offered=self._menu().get(choice)
            if not offered or offered["studio"] not in NATIVE_READS:
                return dict(state="unavailable")
            try:
                plan=select(offered,selection)
            except (ValueError,TypeError,KeyError,RecursionError):
                return dict(state="unavailable")
            if plan["studio"]=="call" and any(r["plan"]==plan for r in self.records):
                # A completed operation stays spent even if its output was interrupted.
                return dict(state="unavailable")
            try:
                if self.admit:
                    current=self.admit(lambda:read_current(self.observer,self.current),
                                       call_id=call_id,current=self.current)
                    if not current:
                        return None
                elif not read_current(self.observer,self.current):
                    return None
            except (OSError,ValueError) as error:
                if agent_arrival.temporary_read_failure(error):
                    return dict(state="unavailable")
                raise
            if not current():
                return dict(state="unavailable")
            def wire_current(db):
                nonlocal attempted
                if not current(db):
                    return False
                # The signed connection is about to hand off its request.
                # A stale pre-dispatch choice has not attempted the operation.
                if dispatching:
                    attempted=True
                return True
            apps=agent_apps.Client(self.agent,self.wire,before_dispatch=wire_current)
            operation="st-live-"+digest([self.ticket,call_id])
            def dispatch():
                nonlocal dispatching
                if not current():
                    raise ValueError("Check the current native read approval.")
                dispatching=True
            def invoke():
                # Once the call may have dispatched, all further requests
                # on this operation are reads of its original receipt.
                was_attempted=attempted
                try:
                    return native_read(apps,plan,operation,attempted=attempted,dispatch=dispatch)
                except OSError:
                    if was_attempted or not attempted or not current():
                        raise
                    return native_read(apps,plan,operation,attempted=True)
            value=read_current(invoke,current)
            record=dict(kind=plan["studio"],plan=plan,value=_compact(plan,value),call_id=call_id)
            records=[*self.records,record]
            # A confirmed operation has spent its slot even if its visit
            # ends before source verification or delivery.
            self.records=records
            try:
                if not current():
                    return dict(state="unavailable")
                read_current(lambda:recheck(self.agent,[record],current=current),current)
            except (OSError,ValueError,TypeError,KeyError):
                if not current():
                    return dict(state="unavailable")
                raise
            if not current():
                return dict(state="unavailable")
            # Prior results already belong to the actor's current session.
            # Return only the fresh bounded page and its exact next choices.
            choices=[]
            for key,p in self._menu(offering=record).items():
                detail=describe(p)
                kind="discovery" if p["studio"] in _METADATA else "operation"
                choices.append(dict(id=key,kind=kind,
                    **{k:detail[k] for k in ("name","app","operation","input_fields","selection") if k in detail},
                    **({"contract":detail["contract"]} if detail.get("selection")=="arguments" else {})))
            result=dict(state="read",observations=projection(records)[-1:],choices=choices)
            if len(encode(result).encode())>30000:
                raise ValueError("Choose a smaller Studio result.")
            return result
        except (OSError,ValueError,TypeError,KeyError):
            # A visit cancelled before the signed operation was handed off
            # has not spent a read. Keep the reader for a new approved turn.
            if current and not attempted and not current():
                return dict(state="unavailable")
            self.close()
            return dict(state="unavailable")


    def approved_results(self,db=None):
        # Retained local results do not permit a new choice after approval changes.
        if db is not None:
            return self.authorized(db)
        with self.agent.store() as db:
            return self.authorized(db)

    def selected_results(self,ids,*,checking=False):
        if not self.approved_results():
            return {}
        return {record["call_id"]:record for record in self.records
                if record["call_id"] in ids and self._delivery.get(record["call_id"],checking)}

    @staticmethod
    def source_checks(records):
        checks={}
        for record in records.values():
            if record["kind"]!="call":
                continue
            value,plan=record["value"],record["plan"]
            fields={k:value[k] for k in ("app","revision","tool","version","request_id")}
            if "data" in value:
                fields["source_stamp"]=value["source_stamp"]
                if plan["tool"].get("protocol",{}).get("channel")=="reference-search":
                    fields["query"]=plan["arguments"]["query"]
            key=fields["request_id"]
            if key in checks and checks[key]!=fields:
                raise ValueError("The original native source changed.")
            checks[key]=fields
        return list(checks.values())

    def checked_results(self,records,valid,*,db=None):
        if not self.approved_results(db):
            return set()
        return {call for call,record in records.items()
                if record["kind"]!="call" or record["value"]["request_id"] in valid}

    def current_results(self,ids):
        # The final source check must inspect the pending result before
        # delivery. It does not put that result in the next model request.
        records=self.selected_results(ids,checking=True)
        _,valid=read_current(lambda:self.snapshot({},self.source_checks(records)),lambda:True)
        return self.checked_results(records,valid)


def refresh_observations(agent,wire,*,current,config=None):
    """A deliberate current conversation read can refresh permitted local events."""
    from . import agent_cloud, agent_iterative, agent_memory, agent_messages, agent_observation_turn
    with agent.store() as db:
        if not current(db):
            return "off"
        if config is None:
            saved=agent_iterative._standing(db)
            config=json.loads(saved["config"]) if saved and saved["config"]!="null" else {}
        if not (agent_memory.settings(db) or "studio_chat" in agent_observation_turn.sources(config)):
            return "off"
        replay=agent_messages.replay_binding(db,agent)
    if not replay:
        return "off"
    # The normal bounded signed replay retains source-labelled observations.
    # It schedules no decision, reply, or additional work.
    return agent_cloud._observe_mail(agent,wire,expected=replay)


def execute(agent,goal,step,plan,config,route,*,current):
    """One local reservation before effect; after loss recover the exact ID."""
    agent_store._check(plan)
    operation="st-"+step
    with agent.store(write=True) as db:
        placed=_plan_scope(db,config,plan)
        if not current(db) or not placed:
            raise ValueError("The original Studio action approval changed.")
        _install(db)
        row=load(db,goal,step)
        if row and (json.loads(row["plan"])!=plan or json.loads(row["scope"])!=placed or row["route"]!=route):
            raise ValueError("Review the original Studio action.")
        if row and row["state"]=="completed":
            return expected(db,goal,step,config)[:2]
        if not row:
            db.execute("INSERT INTO agent_studio_turn VALUES(?,?,?,?,?,'prepared','')",
                       (goal,step,encode(plan),encode(placed),route))
    from . import agent_apps, agent_chat
    attempted=bool(row and row["state"]=="unknown")
    def dispatch(pin=None):
        with agent.store(write=True) as db:
            if (not current(db) or not db.execute("""UPDATE agent_studio_turn SET state='unknown',
                    value=COALESCE(?,value) WHERE goal=? AND step=? AND state='prepared' AND plan=?""",
                    (encode(pin) if pin is not None else None,goal,step,encode(plan))).rowcount):
                raise ValueError("The original operation may already have dispatched.")
    wire=transport(agent)
    kind=plan["studio"]
    apps=agent_apps.Client(agent,wire,before_dispatch=current) if kind in (*NATIVE_READS,*OWN_MEET) else None
    resources=None
    if kind in ("services","service_preview","service_call"):
        from . import agent_resources
        resources=agent_resources.Client(agent,wire,before_dispatch=current)
    chat=agent_chat.Client(agent,wire,before_dispatch=current) if not apps and not resources else None
    # These are current metadata reads; repeating an interrupted read has no
    # provider execution. An interrupted action only reads the original
    # receipt. A native status-only receipt is not a recovered data page.
    if apps:
        if kind in OWN_MEET:
            result=native_meet(apps,plan,operation,attempted=attempted,dispatch=dispatch,
                                     pinned=json.loads(row["value"]) if attempted and row["value"] else None)
        else:
            result=native_read(apps,plan,operation,attempted=attempted,dispatch=dispatch)
    elif kind=="services":
        result=resources.services(grant=plan.get("grant"),after=plan.get("after",""))
    elif kind=="service_preview":
        result=resources.preview(**plan["request"])
        if (result.get("request")!=plan["request"] or type(result.get("max_micros")) is not int
                or not 0<=result["max_micros"]<=plan["max_micros"]):
            raise ValueError("The original service price changed.")
    elif kind=="service_call":
        preview=plan["preview"]
        if attempted:
            result=resources.result(grant=preview["request"]["grant"],operation=operation)
        else:
            if resources.preview(**preview["request"])!=preview:
                raise ValueError("Review the current exact service plan and price.")
            dispatch()
            result=resources.submit(preview,operation=operation)
        result=_service_receipt(plan,operation,result)
    elif kind=="channels":
        result=chat.list(before=plan.get("before",0))
    elif kind=="invitations":
        result=chat.invitations(before=plan.get("before",0))
    elif kind=="channel":
        result=chat.get(plan["group_id"])
        refresh_observations(agent,wire,current=current,config=config)
    elif kind=="contacts":
        result=chat.contacts(after=plan.get("after",""),grant=plan.get("grant"),
                             **({"query":plan["query"]} if "query" in plan else {}))
    elif kind=="card":
        result=chat.card(plan["event"])
        if (result.get("event")!=plan["event"] or
                "revision" in plan and result.get("revision")!=plan["revision"]):
            raise ValueError("The original shared card changed.")
    elif attempted:
        result=chat.receipt(operation)
    else:
        dispatch()
        if kind=="create":
            result=chat.create(plan["title"],operation=operation)
        elif kind=="join":
            result=chat.accept(plan["invitation"],operation=operation)
        elif kind=="decline":
            result=chat.decline(plan["invitation"]["id"],operation=operation)
        elif kind=="post":
            result=chat.post(plan["channel"],plan["body"],operation=operation,mentions=plan.get("mentions"))
        elif kind=="invite":
            result=chat.invite(plan["channel"],plan["contact"],operation=operation)
        elif kind=="interactive":
            result=chat.interactive(plan["channel"],plan["attachment"],operation=operation)
        elif kind=="respond":
            result=chat.respond(plan["card"],plan["button"],plan["values"],operation=operation)
        elif kind=="leave":
            result=chat.leave(plan["channel"],operation=operation)
        elif kind=="preference":
            result=chat.preference(plan["contact"],plan["mode"],operation=operation)
        else:
            raise ValueError("Check the offered signed Studio operation.")
    if not isinstance(result,dict):
        raise ValueError("The original operation is not confirmed.")
    if kind=="preference" and result!=dict(member=plan["contact"]["id"],preference=plan["mode"]):
        raise ValueError("Review the original direct-message preference receipt.")
    value=_compact(plan,result)
    with agent.store(write=True) as db:
        if not current(db):
            raise ValueError("The original Studio action permission changed.")
        if not db.execute("""UPDATE agent_studio_turn SET state='completed',value=?
                WHERE goal=? AND step=? AND state IN ('prepared','unknown') AND plan=?""",
                (encode(value),goal,step,encode(plan))).rowcount:
            raise ValueError("Review the original operation receipt.")
        return expected(db,goal,step,config)[:2]
