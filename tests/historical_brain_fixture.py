"""Historical packet fixtures, not a worker or production prompt.

The retired hosted turn adapter no longer runs. These test-only assemblies
exercise the existing read/audience/receipt projections on seeded historical
records without starting a provider or reproducing its instruction strings.
"""
from tests import historical_delivery_fixture as historical_delivery
from datetime import datetime, timezone
import json

from studio import org_lab, org_roster as roster, org_work as work
from studio import org_direction, org_chat
from studio.org_direction import CHARTER, PURPOSE
from studio.org_store import DAY, settings
from studio.org_brain import _object, _choice, _contacts


# Archived hosted packet vocabulary only, not an offered runtime capability.
READS = {
    "rpc": "Public RPC + explorer samples. data.items has id, label, status, head, delta, observed_at, history.",
    "upstream": "Recent public project, release and pull request metadata from Studio's cache.",
    "developers": "Public change evidence and developer documentation.",
    "media": "Citable reference material for an educational piece.",
    "community": "Local terminology and public documentation for your audience.",
    "settlement": "Dated comparison of Starknet's proposed L1 with Syscoin, including source links.",
    "activity": "My team's internal workload. data.items has name, turns, pending, last_at. Never user adoption.",
    "library": "Look up a Studio source by its ID from the reading list.",
    "zksys": "Read-only zkSYS Genesis testnet height and SHA-256 check.",
    "tanenbaum": "Read-only Tanenbaum testnet height and SHA-256 check.",
}
TESTNET = {"zksys", "tanenbaum"}

def _last_read(db, who, now):
    saved = json.loads(who["tool"] or "{}")
    if key := saved.get("public_cache"):
        from studio import cloud_readings, org_briefs
        if not cloud_readings.enabled():
            return {}
        if key in ("rpc", "zksys", "tanenbaum"):
            return cloud_readings.network(db, now, key)
        if key in ("upstream", "developers"):
            report = (org_briefs.engineering if key == "upstream" else org_briefs.developers)(db, now)
            return dict(report, public_cache=key)
        return {}
    return saved


def _perspective_schema():
    # Archived hosted response shape: test fixture only.
    text = {"type":"string"}
    return {"anyOf":[text,_object(
        kind=_choice("belief","goal","relationship","place","interest","insight","question"),
        subject=text,thought=text,why=text,attention=_choice("core","active","background"),
        confidence=_choice("tentative","likely","confident"),evidence=text,replaces={"type":"integer"})]}


def _agenda_schema():
    # Archived packet field only; no current central agenda capability.
    fields = dict(action=_choice("new","move","clear","complete"),
                  id={"type":"integer"},title={"type":"string"},
                  minutes={"type":"integer"},repeat_minutes={"type":"integer"})
    return {"anyOf":[{"type":"integer"},_object(**fields)]}


def historical_agenda(db, actor, now):
    return [dict(id=key,title=title,due_at=due,repeat_minutes=repeat,due=due<=now)
            for key,title,due,repeat in db.execute("""SELECT id,title,due_at,repeat_minutes
                FROM org_agenda WHERE member_id=%s ORDER BY due_at,id""",(actor,))]


def schema(manager, reads):
    from studio import client_dialogue
    text = {"type":"string"}
    fields=dict(step=text,inspired_by={"type":"integer"},feeling=_choice(*client_dialogue.MOOD_UPDATES))
    focus={"anyOf":[text,_object(**fields),_object(**fields,performance=client_dialogue.performance_schema())]}
    spec = _object(title=text, report=text, focus=focus, outlook=text,
        memory=_perspective_schema(),
        signal=_choice("progress","waiting","blocked","owner"), revisit_minutes=_agenda_schema(),
        messages={"type":"array","items":_object(to=text, subject=text, body=text)},
        read=_choice("", *reads), reference=text,
        deliverable=_object(kind=_choice("",*work.KINDS), title=text, body=text, code=text, fixture=text,
                            revision_of={"type":"integer"}))
    if manager:
        ids = {"type":"array","items":text}
        number = {"type":"integer"}
        spec["properties"]["messages"]["items"] = {"anyOf":[
            spec["properties"]["messages"]["items"],
            _object(title=text,action=_choice("create_group"),members=ids,teams=ids,body=text),
            _object(members=ids,action=_choice("add_group","remove_group"),group_id=number,teams=ids)]}
        spec["properties"].update(team_lesson=text,
            management=_object(action=_choice("","coach","recognize","hire","replace","retire"),
                               member_id=text, rank=_choice("","staff","manager"),
                               role=text, region=text, reason=text))
        spec["required"] = list(spec["properties"])
    return spec


def _group_replies(db, who, context, spec, *, now=None, reader=False, media=None, include_history=True):
    """Extend the role's private message choices only for groups included in this turn."""
    org_chat.prepare(db,who,context,now=now,reader=reader,media=media,include_history=include_history)
    from studio import org_groups
    org_groups.guidance(context,spec,_object,_choice)
    if not context.get("group_chats"):
        return
    messages = spec["properties"]["messages"]
    items = messages["items"]
    reply = _object(action=_choice("group_message"),body={"type":"string"},
                    group_id={"type":"integer","enum":[g["id"] for g in context["group_chats"]]})
    choices = [*items.get("anyOf",[items]),reply,
               _object(action=_choice("leave_group"),group_id=reply["properties"]["group_id"])]
    targets = [p["id"] for g in context["group_chats"] for p in g.get("posts",[])+g.get("earlier",[]) if p.get("body")]
    if targets:
        choices.append(_object(**reply["properties"],reply_to={"type":"integer","enum":targets}))
    messages["items"] = {"anyOf":choices}


def _fields(row, names):
    return {k:row[k] for k in names.split()}


def revision_choices(db, actor, context, spec):
    """An attachment is evidence. Only the author can extend its revision history."""
    packet = context["my_work"]
    items = [*packet.get("mine", ()), packet.get("inspect"), *packet.get("also_attached", ())]
    visible = {item["id"] for item in items if item and "id" in item}
    choices = [r[0] for r in db.execute("""SELECT w.id FROM org_work w
        WHERE w.member_id=%s AND w.id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
          AND NOT EXISTS (SELECT 1 FROM org_work newer WHERE newer.root=w.root AND newer.version>w.version)
        ORDER BY w.id DESC""", (actor, json.dumps(sorted(visible))))] if visible else []
    spec["properties"]["deliverable"]["properties"]["revision_of"]["enum"] = [0, *choices]
    packet["revisable_ids"] = choices
    # The work saved by a turn need not belong to any of its other actions.
    # Each destination chooses independently. Never offer forwarding an
    # incoming work item that belongs to a colleague.
    simulated = {r[0] for r in db.execute(
        "SELECT id FROM org_simulated_work WHERE id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))",
        (json.dumps(choices),))} if choices else set()
    field = {"type":"integer","enum":[0,-1,*(w for w in choices if w not in simulated)]}
    props = spec["properties"]
    if "owner" in props["signal"]["enum"]:
        props["decision_work"] = field
    if "project" in props:
        props["project"]["properties"]["attach_work"] = field
    private = props["messages"]["items"]
    for item in private.get("anyOf",[private]):
        if "to" in item["properties"]:
            item["properties"]["attach_work"] = field


def _personal(db, who, context, now, index, trace, *, browse=False, include_history=True):
    from studio import org_spoken
    context["agenda"] = historical_agenda(db,who["id"],now)
    if trace is None:
        trace = []
    if context["you"].get("focus"):
        # Never use a retired objective as the query for recall. Final
        # assignment filtering separately watches what the worker receives.
        from studio import org_lineage
        context["you"]["focus"] = org_lineage.Inputs().focus(db,now,who)
    from studio import org_personal
    org_personal.prune_history(db,who["id"],context)
    org_spoken.attach(db,who,now,context,trace,include_history=include_history)


def _overview(db, now):
    return [dict(r) for r in db.execute("""SELECT m.sector,count(*) AS members,
            sum(CASE WHEN b.last_at>=%s THEN 1 ELSE 0 END) AS contributed_today,
            (SELECT count(*) FROM org_events e JOIN org_members p ON p.id=e.member_id
             WHERE p.sector=m.sector AND e.attention=1 AND e.resolved_at IS NULL) AS unresolved
            FROM org_members m JOIN org_minds b ON b.id=m.id WHERE m.active=1 GROUP BY m.sector""", (now-DAY,))]


def prepare(db, who, catalog, now, *, index=None, trace=None, media=None, browse=False,
            include_history=True, staff_direction=False):
    ctl = settings(db)
    manager = who["rank"] != "staff"
    from studio import org_coordination, org_delivery, org_projects
    # Select a private assignment before batching. Other mail and attachments
    # keep their place until this member returns to ordinary work.
    incoming, attachments, projects = historical_delivery.packet(
        db, who["id"], now=now, media=media, reading=who["reading_project"] or None)
    contacts = _contacts(db, who, incoming)
    from studio import cloud_readings
    if cloud_readings.enabled():
        reads = {**READS, "rpc":"Dated public zkSYS and Tanenbaum RPC samples with history.",
                 **{chain:f"Cached {chain} chain ID and height. No live request." for chain in TESTNET}}
    else:
        reads = {k:v for k,v in READS.items() if ctl["testnet"] or k not in TESTNET}
    context = {
        "at":datetime.fromtimestamp(now,timezone.utc).isoformat(), "purpose":PURPOSE,
        "you":_fields(who,"id name role rank region personality interests outlook focus turns last_at"),
        "messages":incoming, "contacts":list(contacts.values()), "memory":[],
        "my_work":attachments,
        "last_read":_last_read(db,who,now), "available_readings":reads,
        "reading_list":list(catalog), "analysis_language":org_lab.LANGUAGE,
    }
    if include_history:
        context["earlier_owner_messages"] = [dict(m) for m in db.execute("""SELECT id,kind,title,body,created_at
             FROM org_events WHERE peer_id=%s AND member_id='owner' AND unread=0 AND kind IN ('message','decision')
             ORDER BY id DESC LIMIT 4""",(who["id"],))]
        # Directory replies are private to the owner and may have changed.
        # They must never be replayed as ambient progress in a staff or group turn.
        context["last_moves"] = [m for m in org_coordination.recent(db,who["id"])
                                 if m["kind"] not in ("personal_account","private_note")]
    from studio import org_growth
    context["practice"] = [dict(m) for m in db.execute(f"""SELECT id,title,detail,work_id FROM org_milestones
        WHERE member_id=%s AND {org_growth.current(db)} ORDER BY id DESC LIMIT 4""",(who["id"],))]
    if manager:
        context.update(charter=CHARTER, direction=ctl["goal"], review_due=0<who["review_at"]<=now,
            staffing={"permitted":bool(ctl["staffing"]), "can_add_manager":roster.capacity(db,who["id"],"manager"),
                      "can_add_staff":roster.capacity(db,who["id"],"staff")})
        if who["rank"]=="coordinator":
            context["project"] = _overview(db,now)
    if not manager and who["reading_project"] is not None:
        from studio import org_readers
        key=who["reading_project"]
        context["reading_project"]=key
        if key:
            projects=[p for p in projects if p["id"]==key]
        context["prior_reaction"] = org_readers.prior(db,who["id"])
        context["assigned"] = [{"id":p["id"],"goal":p["body"],"work_id":p.get("work_id")} for p in projects
                               if p["lead_id"]==who["id"] and p["status"] in ("proposed","active","blocked")]
        spec = schema(False,reads)
        from tests import historical_reader_projection
        historical_reader_projection.prepare(context,spec)
        context["reading_project"]=key
        if key:
            return context,spec,""
        _group_replies(db,who,context,spec,now=now,reader=True,media=media,
                                      include_history=include_history)
        _personal(db,who,context,now,index,trace,include_history=include_history)
        return context,spec,""
    if staff_direction and not manager:
        # Hosted staff already receive this goal. Include it before choosing
        # memories on a quiet turn, after the isolated reader path returned.
        context["direction"] = ctl["goal"]
    from studio import org_role_briefs
    context["role_brief"]=org_role_briefs.current(db,who["id"])
    spec = schema(manager,reads)
    _group_replies(db,who,context,spec,now=now,media=media,include_history=include_history)
    context["projects"] = projects
    from studio import org_decisions
    org_decisions.attach(db,who,context,spec,now)
    # Original brief revisions are still used by offline historical
    # acknowledgements. Use the live source checks, not a hosted prompt.
    if manager and org_coordination.integrated(db):
        actor=who["id"]
        head=roster.coordinator(db)
        if actor==head or org_coordination._heads(db).get(who["sector"])==actor:
            briefs=[]
            for project in projects:
                row=org_coordination.brief(db,project["id"])
                if not row or (actor!=head and actor!=row["lead_id"]):
                    continue
                issue=org_coordination.evidence_issue(db,now,row)
                if issue=="source":
                    project.update(body="",last_update="Investigation unavailable. Recheck the source.",blocker="")
                    for msg in context["messages"]:
                        if msg.get("project_id")==row["project_id"]:
                            msg["body"]="Source on hold. Do not use this handoff."
                if (not issue and row["phase"] not in (*org_coordination.CLOSED,"owner")
                        and not set(org_coordination.work_refs(row))<=org_coordination.attachment_ids(context)):
                    issue="deferred"
                briefs.append(dict(project_id=row["project_id"],revision=row["revision"],issue=issue))
            context["studio"]=dict(briefs=briefs)
    from studio import org_cases
    org_cases.attach(db, who, now, context)
    text = {"type":"string"}
    spec["properties"]["project"] = _object(action=_choice("","update","create","invite") if manager else _choice("","update"),
        id={"type":"integer"},title=text,body=text,status=_choice("",*org_projects.STATUSES),lead_id=text)
    spec["required"].append("project")
    _personal(db,who,context,now,index,trace,browse=browse and not context.get("decision_request"),
                         include_history=include_history)
    return context,spec,""
