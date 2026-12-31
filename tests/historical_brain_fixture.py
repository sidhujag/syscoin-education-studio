"""Historical packet fixtures, not a worker or production prompt.

The retired hosted turn adapter no longer runs. These test-only assemblies
exercise the existing read/audience/receipt projections on seeded historical
records without starting a provider or reproducing its instruction strings.
"""
from tests import historical_delivery_fixture as historical_delivery
from datetime import datetime, timezone
import json

from studio import org_roster as roster
from studio import org_chat
from studio.org_store import settings
from studio.org_directory import _contacts


def _object(**props):
    return {"type":"object", "properties":props, "required":list(props), "additionalProperties":False}


def _choice(*values):
    return {"type":"string", "enum":list(values)}


def _perspective_schema():
    # Archived hosted response shape: test fixture only.
    text = {"type":"string"}
    return {"anyOf":[text,_object(
        kind=_choice("belief","goal","relationship","place","interest","insight","question"),
        subject=text,thought=text,why=text,attention=_choice("core","active","background"),
        confidence=_choice("tentative","likely","confident"),evidence=text,replaces={"type":"integer"})]}


def schema(manager, reads):
    from studio import client_dialogue
    text = {"type":"string"}
    fields=dict(step=text,inspired_by={"type":"integer"},feeling=_choice(*client_dialogue.MOOD_UPDATES))
    focus={"anyOf":[text,_object(**fields),_object(**fields,performance=client_dialogue.performance_schema())]}
    spec = _object(title=text, report=text, focus=focus, outlook=text,
        memory=_perspective_schema(),
        signal=_choice("progress","waiting","blocked","owner"),
        messages={"type":"array","items":_object(to=text, subject=text, body=text)},
        read=_choice("", *reads), reference=text,
        deliverable=_object(kind=_choice("", "brief", "proposal", "design", "program", "chart", "funding"), title=text, body=text, code=text, fixture=text,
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


def group_choices(context, spec):
    """Expose only choices relevant to the current packet."""
    chats = context.get("group_chats", ())
    reviews = context.get("group_review", ())
    votes = [c["id"] for c in chats if c.get("status", {}).get("can_agree")]
    archives = [c["id"] for c in chats if c.get("status", {}).get("can_archive")]
    archives.extend(r["group_id"] for r in reviews if r["action"] == "archive_group")
    checks = [r for r in reviews if r["action"] == "check_group"]
    options = []
    if votes:
        options.append(_object(action=_choice("conclude_group"), group_id={"type":"integer","enum":votes}))
    if archives:
        options.append(_object(action=_choice("archive_group"), group_id={"type":"integer","enum":sorted(set(archives))}))
    if checks:
        options.append(_object(action=_choice("check_group"),
            group_id={"type":"integer","enum":sorted({r["group_id"] for r in checks})},
            member_id=_choice(*sorted({r["member_id"] for r in checks}))))
    if options:
        messages = spec["properties"]["messages"]
        items = messages["items"]
        messages["items"] = {"anyOf":[*items.get("anyOf",[items]), *options]}


def _group_replies(db, who, context, spec, *, now=None, reader=False, media=None, include_history=True):
    """Extend the role's private message choices only for groups included in this turn."""
    org_chat.prepare(db,who,context,now=now,reader=reader,media=media,include_history=include_history)
    group_choices(context,spec)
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


def prepare(db, who, catalog, now, *, index=None, trace=None, media=None, browse=False,
            include_history=True, staff_direction=False):
    ctl = settings(db)
    manager = who["rank"] != "staff"
    from studio import org_delivery, org_projects
    # Select a private assignment before batching. Other mail and attachments
    # keep their place until this member returns to ordinary work.
    incoming, attachments, projects = historical_delivery.packet(
        db, who["id"], now=now, media=media, reading=who["reading_project"] or None)
    contacts = _contacts(db, who)
    reads = {}
    context = {
        "at":datetime.fromtimestamp(now,timezone.utc).isoformat(), "purpose":ctl["goal"],
        "you":_fields(who,"id name role rank region personality interests"),
        "messages":incoming, "contacts":list(contacts.values()), "memory":[],
        "my_work":attachments,
    }
    if include_history:
        context["earlier_owner_messages"] = [dict(m) for m in db.execute("""SELECT id,kind,title,body,created_at
             FROM org_events WHERE peer_id=%s AND member_id='owner' AND unread=0 AND kind IN ('message','decision')
             ORDER BY id DESC LIMIT 4""",(who["id"],))]
        # Directory replies are private to the owner and may have changed.
        # They must never be replayed as ambient progress in a staff or group turn.
        context["last_moves"] = [m for m in historical_delivery.recent(db,who["id"])
                                 if m["kind"] not in ("personal_account","private_note")]
    from studio import org_growth
    context["practice"] = [dict(m) for m in db.execute(f"""SELECT id,title,detail,work_id FROM org_milestones
        WHERE member_id=%s AND {org_growth.current(db)} ORDER BY id DESC LIMIT 4""",(who["id"],))]
    if manager:
        context.update(direction=ctl["goal"],
            staffing={"permitted":bool(ctl["staffing"]), "can_add_manager":roster.capacity(db,who["id"],"manager"),
                      "can_add_staff":roster.capacity(db,who["id"],"staff")})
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
    text = {"type":"string"}
    spec["properties"]["project"] = _object(action=_choice("","update","create","invite") if manager else _choice("","update"),
        id={"type":"integer"},title=text,body=text,status=_choice("",*org_projects.STATUSES),lead_id=text)
    spec["required"].append("project")
    return context,spec,""
