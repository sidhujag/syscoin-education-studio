"""Bind a group answer and an optional return to the owner to the actual question.

Only event references live here. Never forward a private report into a group.
"""
import re

from . import org_chat, org_directory, org_readers, org_roster, org_store as store


class ThreadUnavailable(store.Conflict):
    message = ("Start a new channel post to reach the tagged agents. "
               "This thread is unavailable to one or more of them.")

    def __init__(self):
        super().__init__(self.message)


def install(db):
    """Install current routed message/answer links and their partial indexes."""
    db.execute("""CREATE TABLE org_chat_routes(
        event BIGINT NOT NULL REFERENCES org_events(id), member TEXT NOT NULL REFERENCES org_members(id),
        room BIGINT REFERENCES org_chat_groups(id), question BIGINT REFERENCES org_events(id),
        answer BIGINT REFERENCES org_events(id), report BIGINT REFERENCES org_events(id),
        PRIMARY KEY(event,member))""")
    db.execute("""CREATE INDEX org_chat_open_routes ON org_chat_routes(member,event)
        WHERE answer IS NULL OR (question IS NOT NULL AND report IS NULL)""")
    # Room status reads seek the same active subset without scanning the
    # settled history reached by the ordinary room index.
    db.execute("""CREATE INDEX org_chat_open_room ON org_chat_routes(room,event,member)
        WHERE room IS NOT NULL AND (answer IS NULL OR (question IS NOT NULL AND report IS NULL))""")
    db.execute("""CREATE INDEX org_chat_children ON org_chat_routes(question)
        WHERE question IS NOT NULL AND (answer IS NULL OR report IS NULL)""")
    db.execute("""CREATE INDEX org_chat_route_room ON org_chat_routes(room,event,member)
                  WHERE room IS NOT NULL""")
    # Task links can still be followed after the open queue settles.
    for field in ("question", "answer", "report"):
        db.execute(f"""CREATE INDEX org_chat_route_{field}
            ON org_chat_routes({field}) WHERE {field} IS NOT NULL""")


def _save(db, event, member, group, question):
    db.execute("""INSERT INTO org_chat_routes(event,member,room,question)
                  VALUES(%s,%s,%s,%s)""",(event,member,group,question["event"] if question else None))


def authorities(db, events):
    """Exact private direction per root, including nested delegations."""
    result={event:{event} for event in events}
    if not result:
        return result
    keys=list(result)
    # Bound each batch without capping the total roots or ancestry depth.
    # UNION deduplicates each root's own links, including cycles.
    for start in range(0,len(keys),256):
        for root,link in db.execute("""WITH RECURSIVE origins(root,id) AS (
            SELECT value,value FROM unnest(%s::bigint[]) k(value) UNION
            SELECT o.root,r.question FROM origins o CROSS JOIN LATERAL (
                SELECT question FROM org_chat_routes WHERE event=o.id AND question IS NOT NULL OFFSET 0
            ) r) SELECT root,id FROM origins""",
            (keys[start:start+256],)):
            result[root].add(link)
    return result


def authority(db, event):
    return authorities(db,(event,))[event]


def questions(context):
    return [m["id"] for m in context.get("messages",()) if m.get("sender")=="owner"
            and m.get("kind") in ("message","decision") and m.get("body") and not m.get("held_event")]


def origin(db, context, mail):
    """A handoff returns to exactly one source. Never infer the most recent DM."""
    if mail.get("answering") or mail.get("attendance_for"):
        return None
    ids=questions(context)
    if len(ids)==1:
        return {"event":ids[0]}
    # A later, unrelated question cannot silently take ownership of this check.
    if mail.get("for_owner") in ids:
        return {"event":mail["for_owner"]}
    if ids:
        return None
    if request:=context.get("group_request"):
        if mail.get("needs_reply") is False:
            return None
        if mail.get("to") and db.execute("""SELECT 1 FROM org_events WHERE member_id=%s
                AND id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",
                (mail["to"],store.compact(request["posts"]))).fetchone():
            return None  # A DM to the original asker isn't a new dependency.
        if mail.get("group_id")!=request["group_id"]:
            return {"event":request["posts"][-1]}
        return None
    # A colleague can need a second opinion before answering. Link the
    # nested check only when its incoming request is unambiguous.
    possible=[m["id"] for m in context.get("messages",()) if m.get("kind")=="handoff"
              and m.get("body") and not m.get("held_event") and m.get("sender")!=mail.get("to")]
    parents=list(db.execute("""SELECT event FROM org_chat_routes WHERE member=%s
        AND answer IS NULL AND event IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)) LIMIT 2""",
        (context["you"]["id"],store.compact(possible))))
    if len(parents)==1:
        return {"event":parents[0][0]}


def _mentions(db, body, people, *, room=None):
    found=set()
    directory=None
    for tag in re.finditer(r"(?:^|[\s(,¿¡«“])@(?=\w)",body):
        tail=org_roster._name_key(body[tag.end():])
        if re.match(r"owner(?![\w'-])",tail):
            continue
        matches=[]
        for person in people:
            name=org_roster._name_key(person["name"])
            for label in (name,name.split()[0]):
                if re.match(re.escape(label)+r"(?![\w'-])",tail):
                    matches.append((len(label),person["id"],label==name))
                    break
        # A longer exact directory name must not become a shorter current
        # tag, even when the current member's full name is a single word.
        size=max((length for length,_,_ in matches),default=0)
        full=any(length==size and exact for length,_,exact in matches)
        if matches and (not full or len(tail)>size):
            if directory is None:
                directory=[org_roster._name_key(n) for n, in db.execute("SELECT name FROM org_members")]
                if room:
                    from . import org_people
                    if org_people._installed(db):
                        directory.extend(r[0] for r in db.execute("""SELECT p.name_key
                            FROM org_chat_changes c CROSS JOIN LATERAL jsonb_array_elements_text(c.members::jsonb) j JOIN org_people p ON p.id=j.value
                            WHERE c.room=%s AND c.action='removed'""",(room,)))
            if any((len(n)>size or (len(n)==size and not full)) and tail.startswith(n)
                    and re.match(r"(?![\w'-])",tail[len(n):]) for n in directory):
                matches=[]
        if not matches:
            raise ValueError("Tag a current member of this group.")
        matches.sort(reverse=True)
        if len(matches)>1 and matches[0][0]==matches[1][0]:
            raise ValueError("Use a full name to tag one group member.")
        found.add(matches[0][1])
    return found


def _bare_tag(body, name):
    name=org_roster._name_key(name)
    return org_roster._name_key(body.strip(" ,.!?？")) in ("@"+name,"@"+name.split()[0])


def branch_reader(db, now, *, committed=False, retain_authors=False):
    """Reuse exact room/stay checks only for one caller's read snapshot."""
    from . import org_people_view as view
    names, rooms = None, {}
    def visible(branches):
        nonlocal names
        if not branches:
            return {}
        if names is None:
            # Exact branch checks resolve only the authors of selected
            # source events, using the same current active/reader predicate.
            names = view._names({})
        result = {}
        for scope, parents in branches.items():
            room, after = scope
            if scope not in rooms:
                rooms[scope] = view._Room(db, now, dict(id=room, joined_after=after), names,
                                          committed=committed, retain_authors=retain_authors,
                                          resolve_members=True)
            result[scope] = rooms[scope].discussion.visible(parents)
        return result
    return visible


def visible_branches(db, now, branches, *, committed=False, retain_authors=False):
    """Batch ancestry checks for the same channel and membership boundary."""
    return branch_reader(db,now,committed=committed,retain_authors=retain_authors)(branches)


def visible_parent(db, now, room, parent, joined_after, *, read=None, committed=False):
    """A retained discussion can outlive its author, but not its source or audience."""
    scope = (room, joined_after)
    return parent in (read or branch_reader(db, now, committed=committed))({scope:[parent]})[scope]


def group_post(db, now, group, sender, event, body, reply, *, question=None, opening=False,
               explicit_only=False, directory_text=None, mentions=None, owner_edit=False):
    """Only tag current members. An open question has one designated responder."""
    people=list(db.execute("""SELECT m.id,m.name,m.rank,c.joined_after,r.member_id IS NOT NULL AS reader
        FROM org_chat_members c JOIN org_members m ON m.id=c.member_id
        LEFT JOIN org_reading r ON r.member_id=m.id WHERE c.group_id=%s AND m.active=1
        ORDER BY m.rank='staff',m.id!=%s,m.ordinal""",(group["id"],group["creator"])))
    human=sender.startswith("human-")
    eligible={p["id"] for p in people if p["id"]!=sender and (not p["reader"] or org_readers._neutral(body))}
    if mentions is not None:
        # Explicit composer/SDK selection is authority only for current room
        # members, never an instruction to resolve names in prose. Human
        # recipients still observe the conversation; only agents get routes.
        from . import org_people
        participants=org_people.people(db,group["id"])
        audience={p["id"] for p in people+participants}
        if (type(mentions) is not list or not 1<=len(mentions)<=16
                or any(type(member) is not str for member in mentions)
                or len(set(mentions))!=len(mentions) or sender in mentions
                or not set(mentions)<=audience):
            raise ValueError("Tag distinct current members of this group.")
        targets=set(mentions)-{p["id"] for p in participants}
        if not targets:
            return []
    elif owner_edit:
        # A text edit carries the still-open request, never a new addressee
        # inferred from prose. A selected short name followed by an ordinary
        # word can spell someone else's full name. Only explicit recipient IDs
        # above can redirect or reopen an answered request.
        targets={r[0] for r in db.execute("""SELECT member FROM org_chat_routes
            WHERE event=%s AND room=%s AND answer IS NULL""",(reply,group["id"]))} & eligible
        if not targets:
            return []
    elif human or "@" in body:
        from . import org_people
        participants=org_people.people(db,group["id"])
        tags=_mentions(db,body,people+participants,room=group["id"])
        targets=tags-{p["id"] for p in participants}
        # A human post is not an open assignment. A tag addressed only to a
        # person must not be redirected to some other member of the room.
        if not targets and (human or tags):
            return []
    else:
        targets=_mentions(db,body,people)
    tagged = bool(targets)
    # An owner sharing a channel preview may be addressing only the people
    # in the room. Never assign that upload to an agent by implication.
    if (mentions is None and not explicit_only and not targets and not (sender!="owner" and org_chat.owner_tag(body))
            and (sender=="owner" or opening or question or "?" in body or "？" in body)):
        # Prefer the person being replied to, then a named colleague or
        # their closest manager in this room. Do not wake every seat.
        author=db.execute("SELECT member_id FROM org_events WHERE id=%s",(reply,)).fetchone()
        names={p["name"]:p["id"] for p in people if p["id"] in eligible}
        requested=[author[0]] if author else []
        for match in org_directory.lookup(db,body if directory_text is None else directory_text):
            requested.extend(names.get(m["name"]) for m in (match,*match["management_chain"]))
        target=next((m for m in [*requested,*names.values()] if m in eligible),None)
        if target:
            targets.add(target)
    if (sender=="owner" or mentions is not None) and targets-eligible:
        raise ValueError("This member cannot respond to that request.")
    assigned=sorted(targets & eligible)
    if assigned and reply:
        # A thread must be visible even to the most recent recipient. A
        # passive reply is still a valid post when there is no eligible wake.
        after = max(p["joined_after"] for p in people if p["id"] in targets and p["id"] in eligible)
        if not visible_parent(db,now,group["id"],reply,after):
            if tagged:
                raise ThreadUnavailable()
            return []
    for member in assigned:
        _save(db,event,member,group["id"],question)
    return assigned




def acknowledge(db,event,member):
    """Close an ordinary group invitation without a public answer or a parent report."""
    return db.execute("""UPDATE org_chat_routes SET answer=event WHERE event=%s AND member=%s
        AND answer IS NULL AND question IS NULL""",(event,member)).rowcount


def _answered(db,now,event,member,answer):
    row=db.execute("""UPDATE org_chat_routes SET answer=%s,report=NULL WHERE event=%s AND member=%s AND answer IS NULL
                     RETURNING question""",(answer,event,member)).fetchone()
    if row and row[0] is None:
        _linked_answer(db,now,event,member,answer)
    return row is not None


def _linked_answer(db,now,event,member,answer):
    """A direct quote or a bare tag in a single-check room can bring another lead into the check."""
    post=db.execute("""SELECT e.reply_to,e.body,r.room,m.name FROM org_chat_routes r
            JOIN org_events e ON e.id=r.event JOIN org_members m ON m.id=r.member
            WHERE r.event=%s AND r.member=%s AND e.member_id='owner' AND r.room IS NOT NULL""",
            (event,member)).fetchone()
    if not post:
        return
    target=post["reply_to"]
    if not target and not _bare_tag(post["body"],post["name"]):
        return
    # Do not guess a private origin from time or the last DM. Both the original
    # author and this respondent must have access back to the exact check.
    origins=db.execute("""SELECT DISTINCT r.event,r.question,e.member_id
        FROM org_chat_routes r JOIN org_events e ON e.id=r.event
        JOIN org_chat_members s ON s.group_id=r.room AND s.member_id=e.member_id AND s.joined_after<r.event
        JOIN org_chat_members a ON a.group_id=r.room AND a.member_id=%(actor)s AND a.joined_after<r.event
        WHERE r.room=%(room)s AND e.member_id!=%(actor)s AND r.event<%(event)s
          AND r.question IS NOT NULL
          AND ((%(target)s::bigint IS NOT NULL AND r.event=%(target)s) OR (%(target)s::bigint IS NULL AND e.created_at>=%(since)s))
        LIMIT 2""",dict(room=post["room"],actor=member,event=event,target=target,since=now-1800)).fetchall()
    if len(origins)!=1:
        return
    origin=origins[0]
    db.execute("""INSERT INTO org_chat_routes(event,member,room,question,answer)
        VALUES(%s,%s,%s,%s,%s) ON CONFLICT(event,member) DO UPDATE SET answer=excluded.answer,report=NULL
        WHERE org_chat_routes.answer IS NULL OR org_chat_routes.answer<excluded.answer""",
        (origin["event"],member,post["room"],origin["question"],answer))


_PRIORITY = "e.member_id='owner' OR EXISTS(SELECT 1 FROM org_events q WHERE q.id=r.question AND q.member_id='owner')"


def inbox_checkpoint(db, now, actor, priority, ordinary):
    """The visited prefix ends at a different event in each lane."""
    lower,upper = sorted((priority,ordinary))
    row = db.execute(f"""WITH prefix AS (
            SELECT r.room,max(r.event) AS latest,max(e.created_at) AS newest_at,count(*) AS n
            FROM org_chat_routes r JOIN org_events e ON e.id=r.event
            JOIN org_chat_members c ON c.group_id=r.room AND c.member_id=r.member
            WHERE r.member=%s AND r.answer IS NULL AND r.room IS NOT NULL
              AND c.joined_after<r.event AND e.created_at<=%s
              AND NOT EXISTS (SELECT 1 FROM org_chat_corrections WHERE target=r.event)
              AND r.event<=%s AND (r.event<=%s OR ({_PRIORITY})=%s)
            GROUP BY r.room)
        SELECT max(p.latest),max(p.newest_at),sum(p.n)::text,sum(g.revision)::text,
               max(CASE WHEN n.room IS NOT NULL THEN a.id END)
        FROM prefix p JOIN org_chat_groups g ON g.id=p.room
        LEFT JOIN org_agent_channels n ON n.room=g.id
        LEFT JOIN LATERAL (
            SELECT id,action FROM org_group_actions
            WHERE room=g.id AND action IN ('archived','restored')
            ORDER BY id DESC LIMIT 1) a ON TRUE
        WHERE n.room IS NULL OR a.action IS DISTINCT FROM 'archived'""",
        (actor,now,upper,lower,priority>ordinary)).fetchone()
    return list(row)


def inbox_routes(db, now, actor, limit, position, events, *, through=None):
    """Page by the actual sort key, including older non-priority posts.

    Advance over the raw batch even if later lineage checks hide every row.
    Do not load the whole backlog and its ancestry for a 12-message poll.
    """
    page = dict(position=None, visited=position, through=through, limit=limit)
    while True:
        yield from pending(db, now, actor=actor, incoming_groups=True, events=events, page=page)
        if not page.get("next"):
            return
        page["position"] = page.pop("next")


def replay_routes(db, now, actor, after, limit, events=None):
    """Chronological group replay keeps the existing exact pending-route checks."""
    if events is not None:
        yield from sorted(pending(db, now, actor=actor, after=after,
            incoming_groups=True, events=events, committed=True), key=lambda r:r["event"])
        return
    # Start with the visible lookahead. If the caller still needs rows
    # after a full batch, widen the next indexed read geometrically.
    # The route itself and its immediate question are always authority roots.
    # Corrections to either can be excluded before the full ancestry check.
    batch = limit
    while True:
        ids = [r[0] for r in db.execute("""SELECT r.event FROM org_chat_routes r
            WHERE r.member=%s AND r.answer IS NULL AND r.room IS NOT NULL AND r.event>%s
              AND r.event>(SELECT joined_after FROM org_chat_members
                           WHERE group_id=r.room AND member_id=r.member)
              AND NOT EXISTS (SELECT 1 FROM org_chat_corrections
                              WHERE target IN (r.event,r.question))
            ORDER BY r.event LIMIT %s""", (actor, after, batch))]
        if not ids:
            return
        yield from sorted(pending(db, now, actor=actor, after=after,
            incoming_groups=True, events=ids, committed=True), key=lambda r:r["event"])
        if len(ids) < batch:
            return
        # A rejected route still advances the cursor. The original pending
        # checks remain authoritative for every candidate, including ancestry.
        after = ids[-1]
        batch *= 2


def pending(db,now,*,owner_only=False,actor=None,include_waiting=False,group_status=False,rooms=None,after=None,incoming_groups=False,events=None,committed=False,page=None):
    """Use the same visible receipts for scheduling, pagination and delivery."""
    # Resolve ancestry and corrections only for events after the cursor.
    cursor=" AND r.event>%(after)s" if after is not None else ""
    # Delivery only consumes unanswered room requests for this recipient.
    # Seek the existing (member,event) open-queue index before lineage checks.
    if incoming_groups:
        cursor += " AND r.answer IS NULL AND r.member=%(actor)s AND r.room IS NOT NULL"
    elif actor is not None:
        # Unanswered routes belong to their recipient; answered routes
        # still belong to the original event's author, resolved below.
        cursor += " AND (r.answer IS NOT NULL OR r.member=%(actor)s)"
    if events is not None:
        cursor+=" AND r.event IN (SELECT value::bigint FROM jsonb_array_elements_text(%(events)s::jsonb))"
    room_scope,route_source="", "org_chat_routes"
    if rooms is not None:
        rooms=list(rooms)
        # Seek the selected room's own routes and exact returning children.
        # The original author/member join, current stay and all visibility
        # checks below still decide which open routes are admissible.
        room_scope="""scoped_routes AS (
            SELECT r.* FROM org_chat_routes r
            WHERE r.room IS NOT NULL AND r.room=ANY(%(room_ids)s::bigint[])
              AND (r.answer IS NULL OR (r.question IS NOT NULL AND r.report IS NULL))
            UNION
            SELECT r.* FROM org_chat_routes r
            JOIN org_chat_routes p ON p.event=r.question AND p.room=ANY(%(room_ids)s::bigint[])
            CROSS JOIN LATERAL (SELECT id FROM org_events WHERE id=r.event AND member_id=p.member LIMIT 1) e
            WHERE r.question IS NOT NULL AND (r.answer IS NULL OR r.report IS NULL)),
        """
        route_source="scoped_routes"
    priority=_PRIORITY
    seek = ""
    params = {"room_ids":list(rooms)} if rooms is not None else {}
    if page:
        params["limit"] = page["limit"]
        if page.get("through"):
            params["through"] = page["through"]
            cursor += " AND r.event<=%(through)s"
        if page.get("visited"):
            owner,ordinary = page["visited"]
            params["lower"],params["upper"] = sorted(page["visited"])
            params["behind"] = owner<ordinary
            cursor += " AND r.event>%(lower)s"
            seek = f" AND (r.event>%(upper)s OR ({priority})=%(behind)s)"
        if page["position"]:
            params["normal"], params["key"] = not page["position"][0], page["position"][1]
            seek += f" AND (NOT ({priority}),r.event) > (%(normal)s,%(key)s)"
    # Resolve the exact open queue before joining recipient or event
    # metadata. A parent is a single (event, member) lookup per open route.
    rows=db.execute(f"""WITH {room_scope}open_routes AS MATERIALIZED (
            SELECT r.* FROM {route_source} r
            WHERE (r.answer IS NULL OR (r.question IS NOT NULL AND r.report IS NULL))
            {cursor})
        SELECT r.*,m.id AS actor,e.member_id AS sender,e.created_at AS asked_at,
                parent.room AS return_room,
                CASE WHEN r.answer IS NOT NULL THEN (
                    SELECT max(h.created_at)+1800 FROM org_chat_routes child JOIN org_events h ON h.id=child.event
                    JOIN org_members delegate ON delegate.id=child.member
                    WHERE child.question IS NOT NULL AND child.question=r.event
                    AND h.member_id=r.member AND child.report IS NULL
                    AND delegate.active=1 AND h.created_at>%(since)s) END AS waiting_until,
                {priority} AS priority,
                m.id IN (SELECT member_id FROM org_reading) AS reader,e.body,
                CASE WHEN r.room IS NOT NULL AND r.answer IS NULL THEN e.reply_to END AS parent_post,
                c.joined_after
        FROM open_routes r
        CROSS JOIN LATERAL (SELECT * FROM org_events WHERE id=r.event LIMIT 1) e
        CROSS JOIN LATERAL (SELECT * FROM org_members WHERE id=CASE
            WHEN r.answer IS NULL THEN r.member ELSE e.member_id END LIMIT 1) m
        LEFT JOIN org_chat_members c ON c.group_id=r.room AND c.member_id=m.id
        LEFT JOIN LATERAL (
            SELECT event,room FROM org_chat_routes
            WHERE event=r.question AND member=e.member_id LIMIT 1
        ) parent ON TRUE
        LEFT JOIN org_chat_members p ON p.group_id=parent.room AND p.member_id=e.member_id
        WHERE (parent.room IS NULL OR p.joined_after<parent.event)
          AND m.active=1 AND (%(actor)s::text IS NULL OR m.id=%(actor)s) AND (%(all)s OR e.member_id='owner' OR EXISTS(SELECT 1 FROM org_events q WHERE q.id=r.question AND q.member_id='owner'))
          AND (%(rooms)s::text IS NULL OR r.room IN (SELECT value::bigint FROM jsonb_array_elements_text(%(rooms)s::jsonb))
               OR parent.room IN (SELECT value::bigint FROM jsonb_array_elements_text(%(rooms)s::jsonb)))
          AND (r.room IS NULL OR c.joined_after<r.event)
          AND ((r.answer IS NULL AND (r.room IS NOT NULL OR
               (%(visibility)s AND parent.room IS NOT NULL AND e.created_at>%(since)s)))
               OR (r.answer IS NOT NULL AND NOT EXISTS (SELECT 1 FROM org_reading reader WHERE reader.member_id=m.id)))
        {seek} ORDER BY priority DESC,r.event {"LIMIT %(limit)s" if page else ""}""",
                {**params,"actor":actor,"all":not owner_only,"after":after,
                "events":store.compact(list(events)) if events is not None else None,
                "since":now-1800,"visibility":group_status,
                "rooms":store.compact(list(rooms)) if rooms is not None else None}).fetchall()
    if page and len(rows) == page["limit"]:
        page["next"] = rows[-1]["priority"], rows[-1]["event"]
    if not include_waiting:
        rows=[r for r in rows if r["waiting_until"] is None]
    if not rows:
        return []
    branches = {}
    for row in rows:
        if row["parent_post"]:
            branches.setdefault((row["room"],row["joined_after"]),set()).add(row["parent_post"])
    if branches:
        visible = visible_branches(db,now,branches,committed=committed)
        rows = [r for r in rows if not r["parent_post"] or
                r["parent_post"] in visible[r["room"],r["joined_after"]]]
    directions=authorities(db,{r["event"] for r in rows})
    from . import org_chat_sources, org_people_chat
    amended=org_chat_sources.replaced(db,{k for sources in directions.values() for k in sources})
    rows=[r for r in rows if not amended.intersection(directions[r["event"]])]
    current=org_people_chat.current_many(db,{(r["event"],r["sender"]) for r in rows
                                              if r["sender"].startswith("human-")})
    return [r for r in rows if (not r["sender"].startswith("human-") or (r["event"],r["sender"]) in current)
            and (not r["reader"] or org_readers._neutral(r["body"]))]


def group_target(db,now,actor):
    """Pin the relevant room and post even after the ordinary unread page has moved on."""
    rows=pending(db,now,actor=actor)
    for row in rows:
        if row["return_room"] and row["answer"]:
            return row["return_room"],row["question"]
    return next(((r["room"],r["event"]) for r in rows if r["room"] and not r["answer"]),(0,0))


def settle_group(db,now,actor,context,event):
    # Register the answer after dispatch so its wake accounts for actual
    # dependencies, including a partial delivery or a rejected handoff.
    for source in context["group_request"]["posts"]:
        if context.get("team_result"):
            db.execute("UPDATE org_chat_routes SET answer=NULL WHERE event=%s AND member=%s",(source,actor))
        _answered(db,now,source,actor,event)
