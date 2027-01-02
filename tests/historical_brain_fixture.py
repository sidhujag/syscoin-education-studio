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


def _posts(db, thread, after, through, limit, actor, reader, joined_after, media=None, *, title=None):
    """Hide identities in private exercises, but distinguish one's own words from new questions."""
    from studio import org_readers
    if not limit:
        return []
    order = "DESC" if through is not None else "ASC"
    rows = list(db.execute(f"""SELECT e.id,e.member_id AS sender,e.title,e.body,e.reply_to,
                 (e.id IN (SELECT id FROM org_simulated_events))::integer AS simulated
          FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
          LEFT JOIN org_members m ON m.id=e.member_id
          WHERE l.thread=%s AND l.event_id>%s AND l.event_id<=%s
          ORDER BY l.event_id {order} LIMIT %s""",
          (thread,after,through if through is not None else 2**63-1,limit)))
    if media and through is None:
        rows = media(rows)
    result = []
    for row in rows:
        post = {"id":row["id"]}
        if reader:
            if org_readers._neutral(row["body"]):
                post.update(body=row["body"],own=row["sender"]==actor,sender=row["sender"])
        else:
            post.update(sender=row["sender"],body=row["body"])
            if title and row["title"] != title:
                post["subject"] = row["title"]
            if row["simulated"]:
                post["simulated"] = True
        # A new member can see the new post without gaining the earlier conversation.
        if (post.get("body") and row["reply_to"] and row["reply_to"]>joined_after):
            ref = db.execute("""SELECT e.member_id,e.title,e.body,(e.id IN (SELECT id FROM org_simulated_events))::integer AS simulated
                   FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
                   LEFT JOIN org_members m ON m.id=e.member_id WHERE e.id=%s AND l.thread=%s""",
                   (row["reply_to"],thread)).fetchone()
            if ref and (not reader or org_readers._neutral(ref["body"])):
                post["reply"]={"id":row["reply_to"],"body":ref["body"][:260]}
                if not reader:
                    post["reply"]["sender"]=ref["member_id"]
                    if title and ref["title"] != title:
                        post["reply"]["subject"]=ref["title"]
                    if ref["simulated"]:
                        post["reply"]["simulated"]=True
        result.append(post)
    return result

def _group_packet(db, who, context, *, now, reader=False, media=None, include_history=True):
    """Only one's own threads follow a turn. Snapshot exactly which group posts were supplied."""
    actor = who["id"]
    peers = {m["id"] for m in context["contacts"]}
    incoming = {m["id"] for m in context["messages"]}
    relevant = [m["sender"] for m in context["messages"] if m.get("sender") in peers]
    if who["parent_id"] in peers:
        relevant.append(who["parent_id"])
    if not reader and include_history:
        history = []
        if any(m.get("sender")=="owner" and m.get("kind") in ("message","decision")
               for m in context["messages"]):
            rows = db.execute(f"""SELECT e.id,e.member_id AS sender,'owner' AS recipient,e.created_at,e.body
                   FROM org_chat_log l JOIN org_events e ON e.id=l.event_id WHERE l.thread=%s
                   AND e.member_id=%s {org_chat.replay_filter()} ORDER BY l.event_id DESC LIMIT 3""",("dm:"+actor,actor))
            history.extend(dict(r) for r in rows)
        for peer in dict.fromkeys(relevant):
            rows = db.execute("""SELECT e.id,e.member_id AS sender,e.peer_id AS recipient,e.created_at,
                       e.body FROM org_chat_log l JOIN org_events e ON e.id=l.event_id
                       WHERE l.thread=%s AND e.unread=0 ORDER BY l.event_id DESC LIMIT 4""",(org_chat.pair(actor,peer),))
            history.extend(dict(r) for r in rows if r["id"] not in incoming)
        if history:
            context["direct_history"] = sorted(history,key=lambda m:m["id"])[-10:]
    groups = db.execute("""SELECT g.id,g.title,g.revision,c.joined_after,c.seen,
               (SELECT min(l.event_id) FROM org_chat_log l WHERE l.thread='group:'||g.id
                       AND l.event_id>c.seen) AS pending
          FROM org_chat_members c JOIN org_chat_groups g ON c.group_id=g.id WHERE c.member_id=%s
          ORDER BY pending ASC NULLS LAST,g.id DESC LIMIT 6""",(actor,))
    chats = []
    remaining = 8
    for g in groups:
        if not remaining:
            break
        thread = "group:"+str(g["id"])
        after=g["seen"]
        posts = _posts(db,thread,after,None,min(6,remaining),actor,reader,g["joined_after"],media,title=g["title"])
        remaining -= len(posts)
        # Keep new posts and their explicit quotes. Earlier discussion would
        # also grant reply and agreement targets the member has not seen.
        earlier = _posts(db,thread,g["joined_after"],after,min(1,remaining),
                         actor,reader,g["joined_after"],title=g["title"]) if include_history else []
        remaining -= len(earlier)
        group = {"id":g["id"],"revision":g["revision"],"earlier":earlier,"posts":posts}
        if not reader:
            group["title"] = g["title"]
        present=list(db.execute("""SELECT c.member_id,m.name FROM org_chat_members c
            JOIN org_members m ON m.id=c.member_id WHERE c.group_id=%s AND m.active=1
            ORDER BY m.rank='staff',m.ordinal LIMIT 101""",(g["id"],)))
        group["audience"]={row[0]:row[1] for row in present[:100]}
        if not reader and who["rank"]!="staff":
            group["members"]=list(group["audience"])
        if len(present)>100:
            group["additional_members"]=db.execute("""SELECT count(*)-100 FROM org_chat_members c
                JOIN org_members m ON m.id=c.member_id WHERE c.group_id=%s AND m.active=1""",(g["id"],)).fetchone()[0]
        chats.append(group)
    if chats:
        context["group_chats"] = chats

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
        _group_packet(db,who,context,now=now,reader=True,media=media,
                                      include_history=include_history)
        return context,spec,""
    if staff_direction and not manager:
        # Hosted staff already receive this goal. Include it before choosing
        # memories on a quiet turn, after the isolated reader path returned.
        context["direction"] = ctl["goal"]
    from studio import org_role_briefs
    context["role_brief"]=org_role_briefs.current(db,who["id"])
    spec = schema(manager,reads)
    _group_packet(db,who,context,now=now,media=media,include_history=include_history)
    context["projects"] = projects
    from studio import org_decisions
    org_decisions.attach(db,who,context,spec,now)
    text = {"type":"string"}
    spec["properties"]["project"] = _object(action=_choice("","update","create","invite") if manager else _choice("","update"),
        id={"type":"integer"},title=text,body=text,status=_choice("",*org_projects.STATUSES),lead_id=text)
    spec["required"].append("project")
    return context,spec,""
