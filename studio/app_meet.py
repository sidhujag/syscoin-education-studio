"""Private Calendar and Meet controls. The existing connector owns admission and media."""
from hashlib import sha256

from . import org_attendance, org_peer_access, org_store as store, org_voice_access, client_live
from .agent_store import digest
from .app_native import Action, App, Reply, Tool


_MEMBER = {"title": "Member name or ID", "type": "string", "minLength": 1, "maxLength": 100, "x-studio-picker": "member"}
_PAGE = 16


def _member(ctx, target):
    if not ctx.owner:
        raise PermissionError()
    # Seek the unique indexes separately. Prefer an exact ID even if another
    # member uses it as a display name. Keep the exact-name requirement.
    row = ctx.db.execute("SELECT id,name FROM org_members WHERE active=1 AND id=%s", (target,)).fetchone()
    if row:
        return row
    row = ctx.db.execute("SELECT id,name FROM org_members WHERE active=1 AND lower(name COLLATE \"C\")=lower(%s::text COLLATE \"C\")",
                         (target,)).fetchone()
    if not row or row["name"] != target:
        raise ValueError("Choose a current member by ID or exact name.")
    return row


def _reader(service):
    return getattr(getattr(service, "swarm", None), "org_calendar", None)


def owner_context(db, service, member, now, *, latest):
    """Meet status stays current on older DM pages. Only the latest page reads invitations."""
    from . import cloud_calendar, cloud_calendar_tags
    config = getattr(service, "config", None)
    contact = cloud_calendar.contacts(db).get(member)
    tag = cloud_calendar_tags.tag(db, config, member)
    visit = org_voice_access.meet_view(db, member, now, getattr(config, "deployment", ""))
    read = _reader(service)
    calendar = read(db, member, now) if latest and read else None
    fields = dict(email=contact, calendar_tag=tag, meet=visit, calendar=calendar)
    return {key: value for key, value in fields.items() if value}


def _invitations(ctx, args):
    member, name = _member(ctx, args["member"])
    read = _reader(ctx.service)
    if not read:
        raise store.Conflict("Calendar is unavailable.")
    return _calendar(member, name, read(ctx.db, member, ctx.now), owner=True)


def _check(member, name):
    return Action("attendance", "Check attendance", f"{name} · Current Meet visit", {"member": member})


def _calendar(member, name, calendar, *, owner=False):
    actions = ()
    if not calendar or calendar["state"] != "checked":
        text = f"Calendar is unavailable for {name}."
    else:
        shown = len(calendar["invitations"])
        count = calendar.get("total", shown)
        changes = len(calendar.get("recent_changes", ()))
        text = f"{name} · {count} invitation{'s' if count != 1 else ''}"
        if count > shown:
            text += f" (showing {shown})"
        text += f" · {changes} recent change{'s' if changes != 1 else ''}"
        if calendar.get("recent_changes_truncated"):
            text += " shown · earlier changes omitted"
        # Calendar titles and times never identify or authorize a visit.
        if owner:
            actions = (_check(member, name),)
    return Reply(text, {"member": member, "name": name, "calendar": calendar}, actions=actions)


def _attendance(ctx, args):
    if not ctx.owner:
        raise PermissionError()
    cursor = args.get("cursor", "")
    rows = []
    if "member" in args:
        if cursor:
            raise ValueError("Clear Continue after to look up one member.")
        rows = [_member(ctx, args["member"])]
    elif org_attendance.installed(ctx.db):
        # Seek bounded raw name-ordered roster candidates before applying
        # current visit eligibility. A whole page can be retired, stale or
        # ambiguous; advance the internal raw cursor, not the visible cursor.
        # Seek the exact current window for each actor before counting.
        while len(rows) <= _PAGE:
            candidates = ctx.db.execute("""WITH candidates AS MATERIALIZED (
                SELECT id,name,active FROM org_members
                WHERE lower(name COLLATE "C") > lower(%s::text COLLATE "C")
                ORDER BY lower(name COLLATE "C") LIMIT %s)
                SELECT m.id,m.name,CASE WHEN m.active=1 THEN 1=(
                    SELECT count(*) FROM (
                        SELECT 1 FROM org_attendance WHERE actor=m.id
                        AND expires>%s AND checked>%s OFFSET 0) a) ELSE false END AS present
                FROM candidates m ORDER BY lower(m.name COLLATE "C")""",
                (cursor, _PAGE+1, ctx.now, ctx.now-org_attendance.FRESH)).fetchall()
            rows.extend((member,name) for member,name,present in candidates if present)
            if len(candidates)<_PAGE+1:
                break
            cursor=candidates[-1]["name"]
    items = []
    for member, name in rows[:_PAGE]:
        if visit := org_voice_access.meet_view(ctx.db, member, ctx.now, ctx.deployment):
            items.append(dict(member=member, name=name, **visit))
    actions = []
    data = {"items": items}
    text = " · ".join(f"{v['name']} is {v['state']}" for v in items[:3])
    if len(items) > 3:
        text += f" · {len(items) - 3} more on this page"
    if len(rows) > _PAGE:
        data["next"] = rows[_PAGE - 1][1]
        actions.append(Action("attendance", "Next page", f"Visits after {data['next']}", {"cursor": data["next"]}))
        text += f". Continue after {data['next']} for more visits."
    return Reply(text or "No current Meet invitation found.", data, actions=tuple(actions),
                 timestamps=("ends",) if items else ())


def _attendance_stamp(ctx):
    # Follow the current visits across all pages without expanding actions or
    # rebuilding the voice roster for each member. Ignore routine poll times.
    # A ready/returning/staying-out visit may still depend on an older exit
    # receipt, even when that prior invitation is no longer current. Match
    # the same physical-visit fence as org_attendance._another_visit.
    stamp = sha256()
    if org_attendance.installed(ctx.db):
        for row in ctx.db.execute(f"""SELECT a.actor,m.name,a.ticket,a.revision,a.expires,a.state,
                c.status,(c.status='live' AND c.last_ping>=%s)::int,(a.state='held' AND a.bot<>'')::int,
                CASE WHEN (a.state IN ('offered','ready') AND NOT (a.bot='?' AND coalesce(c.status,'')='interrupted'))
                    OR a.state='decide'
                    OR (a.state IN ('return','out') AND (a.bot='' OR coalesce(c.status,'') NOT IN ('ended','interrupted')))
                    OR (a.state='held' AND a.bot='' AND coalesce(c.status,'') NOT IN ('opening','live'))
                THEN EXISTS (SELECT 1 FROM org_attendance prior WHERE prior.actor=a.actor AND prior.room<>a.room
                    AND prior.bot<>'' AND (prior.binding=a.binding OR (prior.physical=a.physical
                    AND prior.physical<>'' AND prior.begins<a.expires AND prior.cleanup_until>a.begins+%s)))
                ELSE false END AS prior_departure,
                a.attempt,CASE WHEN a.bot='?' THEN '?' ELSE '' END AS bot
            FROM (SELECT a.*,count(*) OVER (PARTITION BY a.actor) AS current_count
                FROM org_attendance a WHERE a.expires>%s AND a.checked>%s) a
            JOIN org_members m ON m.id=a.actor
            LEFT JOIN org_calls c ON c.ticket=a.ticket
            WHERE m.active=1 AND a.current_count=1 ORDER BY a.actor""",
            (ctx.now - 40, org_attendance.FRESH, ctx.now, ctx.now - org_attendance.FRESH)):
            stamp.update(store.compact(tuple(row)).encode())
    return stamp.hexdigest()


def _grant(ctx, *, meeting=False):
    if not ctx.same_placement():
        raise PermissionError()
    grant = org_voice_access._grant(ctx.db, ctx.actor, ctx.deployment, meeting=meeting)
    if grant and grant[0] != ctx.row["id"]:
        raise PermissionError()
    return grant


def _voice(ctx):
    # Meet is an additional approval on the same voice grant.
    meet = bool(_grant(ctx, meeting=True))
    return {"enabled": meet or bool(_grant(ctx)), "meet": meet}


def _status(ctx, args):
    status = _voice(ctx)
    # The private result projection keeps only tools offered on this grant.
    reads = (Action("my_invitations", "My calendar", "My invitations and recent changes", {}),
             Action("my_visit", "Check visit", "My current Meet invitation and visit", {}))
    return Reply("Voice and Meet approved." if status["meet"] else
                 "Private voice only." if status["enabled"] else "No current voice approval.", status,
                 actions=reads if status["meet"] else ())


def _personal_calendar(ctx, *, following=False):
    from . import org_lineage
    if not _grant(ctx, meeting=True) or not _reader(ctx.service):
        raise PermissionError()
    who = store.member(ctx.db, ctx.actor)
    return who, org_lineage.private_calendar(ctx.db, ctx.service.swarm, who, ctx.now, following=following)


def _mine(ctx, args):
    who, calendar = _personal_calendar(ctx)
    return _calendar(ctx.actor, who["name"], calendar)


def _visit(ctx, *, speech=False):
    from . import cloud_calendar, org_meet_chat
    grant = _grant(ctx, meeting=True)
    if not grant:
        raise PermissionError()
    row = org_attendance._current(ctx.db, ctx.actor, ctx.now)
    if not row or row["bot"] in ("", "?") or not org_peer_access.installed(ctx.db, "org_meet_contacts"):
        return None
    ref = org_attendance._reference(row)
    call = org_meet_chat.live_call(ctx.db, row, ctx.now)
    if (not call or not org_meet_chat.fresh(call, ctx.now) or call["deployment"] != ctx.deployment
            or org_voice_access.pinned(ctx.db, call) != grant):
        return None
    address = cloud_calendar.contacts(ctx.db, config=ctx.service.config).get(ctx.actor)
    if not address or not ctx.db.execute("SELECT 1 FROM org_meet_contacts WHERE call=%s AND proof=%s",
            (call["id"], digest([call["ticket"], address]))).fetchone():
        return None
    visit = dict(reference=ref, state="connected", ends=min(row["expires"], call["expires"]), actions=["leave"])
    if speech:
        visit["speech"] = _speech(ctx, call["id"])
    return visit


def _speech(ctx, call):
    # Use the same private history checks, including current-only work, busy
    # turns, corrections and sharing. Never forward words or another call.
    from . import agent_history, org_arrival_mail
    try:
        page = org_arrival_mail.handle(ctx.db, ctx.now, ctx.row, "history", agent_history.selector(limit=3))
    except store.Conflict:
        return []
    return [dict(ref=r["ref"], at=r["at"]) for r in page.get("speech", ())
            if r["via"] == "Meet" and ctx.db.execute(
                "SELECT 1 FROM org_spoken WHERE call=%s AND note=%s", (call, int(r["ref"][5:]))).fetchone()]


def _active(ctx, args):
    visit = org_voice_access.meet_view(ctx.db,ctx.actor,ctx.now,ctx.deployment,own=True)
    if not visit:
        return Reply("No current Meet invitation.", {"meet": None})
    current = _visit(ctx,speech=True)
    if current:
        choices=visit["actions"]
        visit.update(current)
        visit["actions"]=choices
    elif visit["state"]=="connected":
        visit.update(state="connection unconfirmed",actions=["leave"])
    actions = tuple(Action("attend",intent.capitalize(),f"Your current Meet visit {visit['reference']}",
                           {"reference":visit["reference"],"intent":intent}) for intent in visit["actions"])
    return Reply("Meet · "+visit["state"], {"meet":visit}, actions=actions)


def _attend(ctx, args):
    if not ctx.placed or not ctx.request_id or not _grant(ctx,meeting=True):
        raise PermissionError()
    result=org_attendance.request(ctx.db,ctx.actor,ctx.now,args["reference"],args["intent"])
    if not result["accepted"]:
        raise store.Conflict(result["status"])
    return Reply(result["status"],result)


def changes(ctx):
    if ctx.agent:
        status = _voice(ctx)
        if not status["meet"]:
            return digest(status)
        calendar = _personal_calendar(ctx, following=True)[1] if _reader(ctx.service) else None
        return digest([status, calendar, org_voice_access.meet_view(ctx.db,ctx.actor,ctx.now,ctx.deployment,own=True), _visit(ctx)])
    if not ctx.owner:
        return None
    reader = getattr(ctx.service, "calendar_reader", None)
    calendar = reader.changes(ctx.db, ctx.now) if reader else ""
    return None if calendar is None else digest([calendar, _attendance_stamp(ctx)])


def offer(ctx):
    if ctx.owner:
        if _reader(ctx.service):
            yield Tool("invitations", "Calendar invitations", "Check a member's invitations, changes and cancellations.",
                       _invitations, inputs={"member": _MEMBER}, required=("member",),
                       scope=getattr(getattr(ctx.service, "calendar_reader", None), "binding", ""))
        yield Tool("attendance", "Meet attendance", "Leave both fields blank to start, or look up one member.",
                   _attendance, inputs={"member": _MEMBER, "cursor": {
                       "type": "string", "title": "Continue after", "minLength": 1, "maxLength": 100,
                       "description": "For the next page, copy the name shown under Next. Leave Member blank."}})
    elif ctx.placed:
        yield Tool("voice_status", "My voice permissions", "Check your own private voice and Meet approval.", _status,
                   recheck=lambda c, stamp: digest(_voice(c)) == stamp)
        if not (grant := _grant(ctx, meeting=True)):
            return
        scope = digest([ctx.deployment, ctx.row["reference"], grant])
        if _reader(ctx.service):
            binding = getattr(getattr(ctx.service, "calendar_reader", None), "binding", "")
            yield Tool("my_invitations", "My invitations", "Check my private invitations, changes and cancellations.",
                       _mine, scope=digest([scope, binding]),
                       recheck=lambda c, stamp: digest(_mine(c, {}).data) == stamp)
        yield own_visit_tool(scope)
        yield own_attendance_tool(scope)


def own_visit_tool(scope=""):
    return Tool(*client_live.MEET_VISIT_FIELDS,_active,scope=scope,revision=client_live.MEET_VISIT_REVISION,
                recheck=lambda c, stamp: digest(_active(c, {}).data) == stamp)


def own_attendance_tool(scope=""):
    return Tool(*client_live.MEET_ATTENDANCE_FIELDS,_attend,write=True,
                required=client_live.MEET_ATTENDANCE_REQUIRED,scope=scope,
                inputs=client_live.meet_attendance_inputs(),revision=client_live.MEET_ATTENDANCE_REVISION)


APP = App(*client_live.MEET_APP_FIELDS,offer,changes=changes,revision=client_live.MEET_APP_REVISION)
