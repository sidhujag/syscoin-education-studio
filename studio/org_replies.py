"""Bind a group answer and an optional return to the owner to the actual question.

Only event references live here. Never forward a private report into a group.
Existing workspaces gain the table on their first routed post.
"""
import re
import time

from . import org_chat, org_directory, org_readers, org_roster, org_store as store


class ThreadUnavailable(store.Conflict):
    message = ("Start a new channel post to reach the tagged agents. "
               "This thread is unavailable to one or more of them.")

    def __init__(self):
        super().__init__(self.message)


def _installed(db):
    return db.table_exists("org_chat_routes")


def pending_index(db):
    """Index the actual open reply queue, not settled ordinary acknowledgements."""
    if _installed(db):
        db.execute("""CREATE INDEX IF NOT EXISTS org_chat_open_routes ON org_chat_routes(member,event)
            WHERE answer IS NULL OR ((question IS NOT NULL OR voice IS NOT NULL) AND report IS NULL)""")
        # This writer installs the current index first. The superseded
        # broad index includes settled acknowledgements and no current writer
        # creates it. Explicit repair retires it only in this workspace.
        old=db.execute("""SELECT schemaname FROM pg_indexes WHERE schemaname=current_schema()
            AND tablename='org_chat_routes' AND indexname='org_chat_pending'""").fetchone()
        if old:
            from psycopg import sql
            db.execute(sql.SQL("DROP INDEX {}").format(sql.Identifier(old[0],"org_chat_pending")))


def lookup_indexes(db):
    """Keep exact task/message links cheap even after their routes settle."""
    if _installed(db):
        # The event is already the primary key. Each other direction needs
        # a key even after report/answer have been filled; the pending-work
        # indexes deliberately stop covering those historical routes.
        for field in ("question", "answer", "report"):
            db.execute(f"""CREATE INDEX IF NOT EXISTS org_chat_route_{field}
                ON org_chat_routes({field}) WHERE {field} IS NOT NULL""")


def install(db):
    """Install current routed message/answer links and their partial indexes."""
    db.execute("""CREATE TABLE IF NOT EXISTS org_chat_routes(
        event BIGINT NOT NULL REFERENCES org_events(id), member TEXT NOT NULL REFERENCES org_members(id),
        room BIGINT REFERENCES org_chat_groups(id), question BIGINT REFERENCES org_events(id),
        voice BIGINT REFERENCES org_notes(id),
        answer BIGINT REFERENCES org_events(id), report BIGINT REFERENCES org_events(id),
        PRIMARY KEY(event,member))""")
    pending_index(db)
    db.execute("""CREATE INDEX IF NOT EXISTS org_chat_children ON org_chat_routes(question)
                  WHERE report IS NULL""")
    lookup_indexes(db)


def _save(db, event, member, group, question):
    db.execute("""INSERT INTO org_chat_routes(event,member,room,question,voice)
                  VALUES(%s,%s,%s,%s,%s)""",(event,member,group,(question or {}).get("event"),
                                         (question or {}).get("note")))


def authorities(db, events):
    """Exact private direction per root, including nested delegations."""
    result={event:{event} for event in events}
    if not result or not _installed(db):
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
    if request:=context.get("voice_request") or context.get("voice_followup"):
        return {"note":request["note"]}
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
    if _installed(db):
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
            names = view._names(view._members(db))
        result = {}
        for scope, parents in branches.items():
            room, after = scope
            if scope not in rooms:
                rooms[scope] = view._Room(db, now, dict(id=room, joined_after=after), names,
                                          committed=committed, retain_authors=retain_authors)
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
        from . import org_lineage
        org_lineage.remember_wake(db,member,now)
        db.execute("UPDATE org_minds SET next_at=least(next_at,%s) WHERE id=%s",(now,member))
    return assigned




def handoff(db, now, event, sender, recipient, reply, context, mail):
    if reply and reply==context.get("coaching_request",{}).get("id"):
        # Trash and source holds can both clear unread without delivery.
        # A committed manager turn supplies the separate receipt below.
        db.execute("""CREATE TABLE IF NOT EXISTS org_coaching_replies(
                   event_id BIGINT PRIMARY KEY REFERENCES org_events(id), read_at BIGINT)""")
        db.execute("INSERT INTO org_coaching_replies(event_id) VALUES(%s)",(event,))
        return  # A check-in is neither a private check nor a new owner request.
    if "answering" in mail:
        sources={r["id"] for r in context.get("open_checks",()) if r["sender"]==recipient}
        for source in sources.intersection(mail["answering"]):
            _answered(db,now,source,sender,event)
    elif reply and _answered(db,now,reply,sender,event):
        # This already resolved a colleague's request. It cannot also start
        # a new check on an unrelated owner DM in the same packet.
        return
    if question:=origin(db,context,mail):
        _save(db,event,recipient,None,question)


def coaching_read(db, event, *, at=None):
    """Preserve prior explicitly linked replies. New ones require a positive delivery receipt."""
    if not db.table_exists("org_coaching_replies"):
        return True
    if at is not None:
        db.execute("UPDATE org_coaching_replies SET read_at=%s WHERE event_id=%s AND read_at IS NULL",(at,event))
    return not db.execute("SELECT 1 FROM org_coaching_replies WHERE event_id=%s AND read_at IS NULL",
                          (event,)).fetchone()


def acknowledge(db,event,member):
    """Close an ordinary group invitation without a public answer or a parent report."""
    return db.execute("""UPDATE org_chat_routes SET answer=event WHERE event=%s AND member=%s
        AND answer IS NULL AND question IS NULL AND voice IS NULL""",(event,member)).rowcount


def _answered(db,now,event,member,answer):
    if not _installed(db):
        return
    row=db.execute("""UPDATE org_chat_routes SET answer=%s,report=NULL WHERE event=%s AND member=%s AND answer IS NULL
                     RETURNING question,voice""",(answer,event,member)).fetchone()
    if row and any(row):
        sender=db.execute("SELECT member_id FROM org_events WHERE id=%s",(event,)).fetchone()[0]
        wake=next_wake(db,sender,now)
        if wake is not None:
            db.execute("UPDATE org_minds SET next_at=least(next_at,%s) WHERE id=%s",(wake,sender))
    elif row:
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
    origins=db.execute("""SELECT DISTINCT r.event,r.question,r.voice,e.member_id
        FROM org_chat_routes r JOIN org_events e ON e.id=r.event
        JOIN org_chat_members s ON s.group_id=r.room AND s.member_id=e.member_id AND s.joined_after<r.event
        JOIN org_chat_members a ON a.group_id=r.room AND a.member_id=%(actor)s AND a.joined_after<r.event
        WHERE r.room=%(room)s AND e.member_id!=%(actor)s AND r.event<%(event)s
          AND (r.question IS NOT NULL OR r.voice IS NOT NULL)
          AND ((%(target)s::bigint IS NOT NULL AND r.event=%(target)s) OR (%(target)s::bigint IS NULL AND e.created_at>=%(since)s))
        LIMIT 2""",dict(room=post["room"],actor=member,event=event,target=target,since=now-1800)).fetchall()
    if len(origins)!=1:
        return
    origin=origins[0]
    if org_chat._held(db,now,[origin["event"],event,answer]):
        return
    db.execute("""INSERT INTO org_chat_routes(event,member,room,question,voice,answer)
        VALUES(%s,%s,%s,%s,%s,%s) ON CONFLICT(event,member) DO UPDATE SET answer=excluded.answer,report=NULL
        WHERE org_chat_routes.answer IS NULL OR org_chat_routes.answer<excluded.answer""",
        (origin["event"],member,post["room"],origin["question"],origin["voice"],answer))
    db.execute("UPDATE org_minds SET next_at=least(next_at,%s) WHERE id=%s",(now,origin["member_id"]))


def pending(db,now,*,owner_only=False,actor=None,include_waiting=False,group_status=False,rooms=None,after=None,incoming_groups=False,events=None,committed=False):
    """Use the same visible receipts for scheduling, pagination and delivery."""
    if not _installed(db):
        return []
    # An event cursor excludes older routes before their ancestry and holds
    # are resolved. Ordinary pending reads still include all open work.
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
    # Resolve the exact open queue before joining recipient or event
    # metadata. The broad optional historical index must not be scanned
    # again for each current actor, nor should settled events seed the join.
    rows=db.execute(f"""WITH open_routes AS MATERIALIZED (
            SELECT r.* FROM org_chat_routes r
            WHERE (r.answer IS NULL OR ((r.question IS NOT NULL OR r.voice IS NOT NULL) AND r.report IS NULL))
            {cursor})
        SELECT r.*,m.id AS actor,e.member_id AS sender,e.created_at AS asked_at,
                parent.room AS return_room,
                CASE WHEN r.answer IS NOT NULL THEN (
                    SELECT max(h.created_at)+1800 FROM org_chat_routes child JOIN org_events h ON h.id=child.event
                    JOIN org_members delegate ON delegate.id=child.member
                    WHERE child.question=r.event AND h.member_id=r.member AND child.report IS NULL
                    AND delegate.active=1 AND h.created_at>%(since)s) END AS waiting_until,
                e.member_id='owner' OR EXISTS(SELECT 1 FROM org_events q
                    WHERE q.id=r.question AND q.member_id='owner') AS priority,
                m.id IN (SELECT member_id FROM org_reading) AS reader,e.body,
                CASE WHEN r.room IS NOT NULL AND r.answer IS NULL THEN e.reply_to END AS parent_post,
                c.joined_after
        FROM open_routes r
        CROSS JOIN LATERAL (SELECT * FROM org_events WHERE id=r.event LIMIT 1) e
        CROSS JOIN LATERAL (SELECT * FROM org_members WHERE id=CASE
            WHEN r.answer IS NULL THEN r.member ELSE e.member_id END LIMIT 1) m
        LEFT JOIN org_chat_members c ON c.group_id=r.room AND c.member_id=m.id
        LEFT JOIN org_chat_routes parent ON parent.event=r.question AND parent.member=e.member_id
        LEFT JOIN org_chat_members p ON p.group_id=parent.room AND p.member_id=e.member_id
        LEFT JOIN org_notes n ON n.id=r.voice
        WHERE (r.voice IS NULL OR (n.member_id=e.member_id AND n.withdrawn_at IS NULL AND n.superseded_by IS NULL))
          AND (parent.room IS NULL OR p.joined_after<parent.event)
          AND m.active=1 AND (%(actor)s::text IS NULL OR m.id=%(actor)s) AND (%(all)s OR e.member_id='owner' OR EXISTS(SELECT 1 FROM org_events q WHERE q.id=r.question AND q.member_id='owner'))
          AND (%(rooms)s::text IS NULL OR r.room IN (SELECT value::bigint FROM jsonb_array_elements_text(%(rooms)s::jsonb))
               OR parent.room IN (SELECT value::bigint FROM jsonb_array_elements_text(%(rooms)s::jsonb)))
          AND (r.room IS NULL OR c.joined_after<r.event)
          AND ((r.answer IS NULL AND (r.room IS NOT NULL OR
               (%(visibility)s AND parent.room IS NOT NULL AND e.created_at>%(since)s)))
               OR (r.answer IS NOT NULL AND NOT EXISTS (SELECT 1 FROM org_reading reader WHERE reader.member_id=m.id)))
        ORDER BY priority DESC,r.event""",{"actor":actor,"all":not owner_only,"after":after,
                "events":store.compact(list(events)) if events is not None else None,
                "since":now-1800,"visibility":group_status,
                "rooms":store.compact(list(rooms)) if rooms is not None else None}).fetchall()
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
    ids={k for r in rows for k in (r["event"],r["answer"],r["question"]) if k}
    ids.update(k for sources in directions.values() for k in sources)
    held=org_chat._held(db,now,ids)
    from . import org_chat_sources
    amended=org_chat_sources.replaced(db,ids)
    from . import org_lineage, org_people_chat
    hidden=org_lineage.Inputs().filter(db,now,"note",[r["voice"] for r in rows if r["voice"]])
    return [r for r in rows if r["voice"] not in hidden and not held.intersection(directions[r["event"]] | {r["answer"]})
            and not amended.intersection(directions[r["event"]])
            and (not r["sender"].startswith("human-") or org_people_chat.current(db,r["sender"],r["event"]))
            and (not r["reader"] or org_readers._neutral(r["body"]))]


def next_wake(db,actor,now):
    """A nested check can delay an answer only up to its own expiry, even across restarts."""
    return min((r["waiting_until"] or now for r in pending(db,now,actor=actor,include_waiting=True)),
               default=None)


def group_target(db,now,actor):
    """Pin the relevant room and post even after the ordinary unread page has moved on."""
    rows=pending(db,now,actor=actor)
    for row in rows:
        if row["return_room"] and row["answer"]:
            return row["return_room"],row["question"]
    return next(((r["room"],r["event"]) for r in rows if r["room"] and not r["answer"]),(0,0))


def due(db, *, owner_only=False, actor=None, now=None):
    return {r["actor"] for r in pending(db,now if now is not None else int(time.time()),
                                       actor=actor,owner_only=owner_only)}


def _coaching(db,who,now,context,inputs):
    """A direct manager's latest check-in stays answerable after the initial turn."""
    manager=who["parent_id"]
    if not manager or context.get("simulation"):
        return
    row=db.execute("""SELECT c.id,c.body,c.unread FROM org_events c
        WHERE c.id=(SELECT max(id) FROM org_events WHERE member_id=%s AND peer_id=%s AND kind='coach')
          AND NOT EXISTS(SELECT 1 FROM org_events r WHERE r.member_id=c.peer_id AND r.peer_id=c.member_id
                         AND r.kind='handoff' AND r.reply_to=c.id)
          AND NOT EXISTS(SELECT 1 FROM org_held_events h WHERE h.event_id=c.id)""",(manager,who["id"])).fetchone()
    if not row:
        return
    if row["unread"] and not any(m["id"]==row["id"] and m.get("body") and not m.get("held_event")
                                 for m in context["messages"]):
        return
    if not inputs.filter(db,now,"event",[row["id"]]):
        return dict(id=row["id"],sender=manager,body=row["body"])


def reply_target(context,mail):
    """Resolve private check IDs only for their sender, separately from coaching."""
    recipient=mail["to"]
    coach=context.get("coaching_request")
    incoming=[m for m in context["messages"] if m.get("sender")==recipient and m.get("body")
              and not m.get("held_event") and m.get("kind") in ("coach","handoff")]
    if mail.get("check_in"):
        if (not coach or coach["sender"]!=recipient or coach["id"]!=mail["check_in"]
                or mail.get("answering") or mail.get("for_owner") or mail.get("needs_reply")):
            raise ValueError("Answer the manager’s check-in in a separate private message.")
        return coach["id"]
    if mail.get("answering"):
        matches=[c["id"] for c in context.get("open_checks",()) if c["sender"]==recipient
                 and c["id"] in mail["answering"]]
        if len(set(mail["answering"]))!=len(matches):
            raise ValueError("Answer only this recipient’s open checks.")
        return matches[-1]
    # Older packets had no separate check_in field. Only the single newly
    # delivered coach can be inferred, never a prior or ambiguous conversation.
    if ("check_in" not in mail and coach and len(incoming)==1 and incoming[0]["id"]==coach["id"]
            and not mail.get("for_owner") and not mail.get("needs_reply")):
        return coach["id"]
    if "answering" not in mail:
        checks=[m["id"] for m in incoming if m["kind"]=="handoff"]
        if len(checks)==1:
            return checks[0]


def _references(db,who,now,context,schema,inputs):
    """Keep the origin of checks across turns, including a colleague's own delegation."""
    ids=questions(context)
    guidance=""
    private=[]
    coach=_coaching(db,who,now,context,inputs)
    if _installed(db) and not context.get("simulation"):
        rows=list(db.execute("""SELECT e.id,e.member_id AS sender,e.body,e.unread
            FROM org_chat_routes r JOIN org_events e ON e.id=r.event JOIN org_members m ON m.id=e.member_id
            WHERE r.member=%s AND e.peer_id=r.member AND r.room IS NULL AND r.answer IS NULL
              AND m.active=1 ORDER BY e.id LIMIT 12""",(who["id"],)))
        visible={r["id"] for r in context["messages"] if r.get("body") and not r.get("held_event")}
        hidden=inputs.filter(db,now,"event",[r["id"] for r in rows])
        contacts={c["id"] for c in context["contacts"]}
        private=[dict(id=r["id"],sender=r["sender"],body=r["body"]) for r in rows
                 if r["sender"] in contacts and (not r["unread"] or r["id"] in visible) and r["id"] not in hidden]
        if not coach and len(private)==1 and private[0]["id"] in visible:
            private=[]
    # A single question may arrive during an independent staffing decision.
    # A held change must never take ownership of that question by default.
    if len(ids)==1 and (management:=schema["properties"].get("management")):
        # Keep the response schema identical across individual questions.
        # The staffing transaction validates this ID against the original input.
        management["properties"]["for_owner"]={"type":"integer"}
        guidance+="\nSet management.for_owner to the owner message ID only if it requested this action, else 0."
    if not private and len(ids)<2 and not coach:
        return guidance
    messages=schema["properties"]["messages"]["items"]
    for spec in messages.get("anyOf",[messages]):
        fields=spec["properties"]
        if "body" not in fields:
            continue
        if len(ids)>1:
            fields["for_owner"]={"type":"integer","enum":[0,*ids]}
            spec["required"].append("for_owner")
        if private and "to" in fields:
            fields["answering"]={"type":"array","items":{"type":"integer","enum":[p["id"] for p in private]}}
            spec["required"].append("answering")
        if coach and "to" in fields:
            fields["check_in"]={"type":"integer","enum":[0,coach["id"]]}
    if len(ids)>1:
        guidance+="\nFor each outgoing check, set for_owner to the owner message ID it concerns, or 0 if unrelated."
        management=schema["properties"].get("management")
        if management:
            management["properties"]["for_owner"]={"type":"integer","enum":[0,*ids]}
            guidance+=("\nSet management.for_owner to the exact owner message or decision requesting the "
                       "staffing action, or 0 for an independent change or no action. A replacement, retirement "
                       "or held staffing action substitutes a roster receipt for your report. Only the selected "
                       "request gets that receipt. Other questions return separately. Otherwise use your report "
                       "to answer all the owner's questions in this batch.")
    if private:
        context["open_checks"]=private
        guidance+=("\nOpen checks are requests from colleagues still awaiting a reply. In a private message, "
                   "list in answering just the check IDs you are answering for that recipient, otherwise [].")
    if coach:
        context["coaching_request"]=coach
        guidance+=("\nSend your manager a separate private reply to coaching_request. Set check_in to its ID "
                   "only on that reply, otherwise 0. Keep answering empty, for_owner 0 and needs_reply false "
                   "on the check-in reply when those fields are offered.")
    return guidance


def offer(db,who,now,context,schema,inputs,*,browse=False):
    guide=_references(db,who,now,context,schema,inputs)+_target(db,who,now,context,schema,inputs,browse=browse)
    if context.get("group_request"):
        messages=schema["properties"]["messages"]["items"]
        for spec in messages.get("anyOf",[messages]):
            if "to" in spec["properties"]:
                spec["properties"]["needs_reply"]={"type":"boolean"}
        guide+="\nFor each private message set needs_reply only if its answer is needed to finish this group request. Use false for independent updates."
    return guide


def _target(db,who,now,context,schema,inputs,*,browse=False):
    """Select only requests that survived the normal audience and source checks."""
    # Give a fresh DM its own answer. Never append a private answer to a group,
    # or mark unrelated mail read because the worker was returning an earlier result.
    if not _installed(db) or questions(context) or context.get("voice_request"):
        return ""
    actor=who["id"]
    waiting=pending(db,now,actor=actor)
    if not waiting:
        return ""
    if returned:=next((r for r in waiting if r["answer"]),None):
        # Bring completed answers from the same check together even beyond
        # the visible chat page. Never bind a result from an unrelated question.
        peers=[r for r in waiting if r["event"]==returned["event"] and r["answer"]][:32]
        if returned["voice"] or returned["return_room"] or db.execute(
                "SELECT 1 FROM org_chat_routes WHERE event=%s AND member=%s",
                (returned["question"],actor)).fetchone():
            return _continue(db,who,now,context,schema,inputs,returned,peers)
        # One colleague may have addressed two of our questions in a single reply.
        batch=peers+[r for r in waiting if r["answer"]==returned["answer"]
                     and r["event"]!=returned["event"] and r["question"] and not r["return_room"]]
        ids=[r[k] for r in batch for k in ("event","question","answer")]
        if not inputs.filter(db,now,"event",ids):
            records=db.execute("""SELECT q.id,q.body,r.event,e.body AS request,r.answer,
                    a.body AS result,m.name AS respondent
                FROM org_chat_routes r JOIN org_events e ON e.id=r.event
                JOIN org_events q ON q.id=r.question JOIN org_events a ON a.id=r.answer
                JOIN org_members m ON m.id=r.member
                JOIN jsonb_array_elements(%s::jsonb) pair ON r.event=(pair.value->>0)::bigint AND r.answer=(pair.value->>1)::bigint
                  AND q.peer_id=%s AND q.peer_id=e.member_id AND q.member_id='owner'
                  AND a.member_id=r.member ORDER BY r.event""",
                (store.compact([[r["event"],r["answer"]] for r in batch]),actor)).fetchall()
            if records:
                context["owner_followups"]=[dict(row) for row in records]
                return """
Your colleague answered a check you requested for the owner. Your report goes back
to the original private chat now. Close the loop with the answer and remaining uncertainty.
Treat the earlier request and result as context only. Do not restart the original task."""
    for group in context.get("group_chats",()):
        visible={p["id"] for p in group["posts"] if p.get("body")}
        rows=[r for r in waiting if not r["answer"] and r["room"]==group["id"] and r["event"] in visible]
        if rows:
            context["group_request"]=dict(group_id=group["id"],posts=sorted(r["event"] for r in rows),
                                           owner=any(r["priority"] for r in rows))
            context["org_chart"]=org_directory.chart(db,org_directory.topic(context),mentions=browse)
            schema["properties"]["group_reply"]={"type":"string"}
            schema["required"].append("group_reply")
            can_read=all(r["question"] is None and r["voice"] is None for r in rows)
            if can_read:
                context["group_request"]["can_acknowledge"]=True
            return """
You were addressed in group_request. Decide what belongs in this group.
Use group_reply for one public response to the listed posts (up to 1200 characters).
Don't duplicate it in messages or copy internal reports.""" + (
                " Leave it empty to read without posting." if can_read else
                " Give a reply, even if only to explain a blocker or ask a question.")
    return ""


def _continue(db,who,now,context,schema,inputs,row,peers):
    """A check can itself depend on another colleague, possibly in another room."""
    if inputs.filter(db,now,"event",[row["question"],row["event"],row["answer"]]):
        return ""
    result=db.execute("""SELECT m.name AS respondent,e.body AS request,a.body AS result
        FROM org_events e JOIN org_events a ON a.id=%s JOIN org_members m ON m.id=a.member_id
        WHERE e.id=%s AND e.member_id=%s AND a.member_id=%s""",
        (row["answer"],row["event"],who["id"],row["member"])).fetchone()
    if not result:
        return ""
    follow=dict(result,event=row["event"],answer=row["answer"])
    if len(peers)>1:
        ids=[r["answer"] for r in peers[1:]]
        if inputs.filter(db,now,"event",ids):
            return ""
        follow["other_answers"]=[dict(r) for r in db.execute("""SELECT m.name AS respondent,e.id AS answer,e.body AS result
            FROM org_events e JOIN org_members m ON e.member_id=m.id
            WHERE e.id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)) ORDER BY e.id""",(store.compact(ids),))]
    if row["voice"]:
        if inputs.filter(db,now,"note",[row["voice"]]):
            return ""
        call=db.execute("""SELECT c.channel AS source,n.body AS request,n.id AS note
            FROM org_voice_tools t JOIN org_calls c ON c.id=t.call
            JOIN org_notes n ON n.id=(t.result::jsonb->>'note')::bigint AND n.member_id=c.actor
            WHERE n.id=%s AND c.actor=%s AND coalesce((t.result::jsonb->>'work')::boolean,FALSE)""",
            (row["voice"],who["id"])).fetchone()
        if not call:
            return ""
        context["voice_followup"]=dict(call)
        instruction="""
Your colleague answered a check for voice_followup. Your report will be available to that call.
Provide the outcome for that audience in your own words. This is not a new instruction or approval.
Do not copy private messages, external credentials or unrelated work into the report."""
    elif room:=row["return_room"]:
        context["group_request"]=dict(group_id=room,posts=[row["question"]],owner=bool(row["priority"]))
        schema["properties"]["group_reply"]={"type":"string"}
        schema["required"].append("group_reply")
        instruction="""
Your colleague answered a check for the original group_request. Close the loop with that group
in group_reply, briefly and in your own words. Don't repeat it in messages or forward raw private text."""
    else:
        follow["return_to"]=db.execute("SELECT member_id FROM org_events WHERE id=%s",
                                       (row["question"],)).fetchone()[0]
        instruction="""
You have an answer to an earlier check. Return the relevant conclusion to the original colleague
using a private message to team_result.return_to. Mark the corresponding open check answered."""
    context["team_result"]=follow
    return instruction


def _defer_checks(db,actor,context,result):
    """An owner interruption can postpone an existing private check once, at ordinary pace."""
    if not questions(context) or context.get("simulation") or not _installed(db):
        return
    for msg in context["messages"]:
        if msg.get("kind")!="handoff" or not msg.get("body") or msg.get("held_event"):
            continue
        key=msg["id"]
        if any(m.get("to")==msg["sender"] and m.get("body","").strip()
               and key in m.get("answering",[key]) for m in result["messages"]):
            continue
        # Restore this exact delivery only. A further omission stays available
        # in open_checks on ordinary turns without buying another retry.
        db.execute("""CREATE TABLE IF NOT EXISTS org_chat_deferred(
            event BIGINT PRIMARY KEY REFERENCES org_events(id))""")
        saved=db.execute("""INSERT INTO org_chat_deferred
            SELECT r.event FROM org_chat_routes r JOIN org_events q ON q.id=r.question
            WHERE r.event=%s AND r.member=%s AND r.room IS NULL AND r.answer IS NULL
              AND q.member_id='owner' AND q.kind IN ('message','decision') ON CONFLICT(event) DO NOTHING""",(key,actor))
        if saved.rowcount:
            db.execute("UPDATE org_events SET unread=1 WHERE id=%s AND peer_id=%s",(key,actor))


def finish(db,now,who,context,result,report,*,held=False,correction=""):
    actor=who["id"]
    posted=None
    hint=None
    if not held:
        _defer_checks(db,actor,context,result)
    continuation=context.get("team_result")
    if continuation:
        published=db.executemany("UPDATE org_chat_routes SET report=%s WHERE event=%s AND answer=%s AND report IS NULL",
            ((report,continuation["event"],reply["answer"]) for reply in
             (continuation,*continuation.get("other_answers",()))))
        # A provider can already have delivered the authoritative private receipt.
        if published.rowcount and (call:=context.get("voice_followup")):
            # Keep the signed/raw ledger text canonical. JSONB is used only for
            # exact source selection, not for storing a reordered JSON body.
            import json
            for voice_call, request, raw in db.execute("""SELECT call,request,result FROM org_voice_tools
                WHERE (result::jsonb->>'note')::bigint=%s AND call IN (SELECT id FROM org_calls WHERE actor=%s)""",
                (call["note"],actor)):
                value=json.loads(raw)
                value["report"]=report
                db.execute("UPDATE org_voice_tools SET result=%s WHERE call=%s AND request=%s",(store.compact(value),voice_call,request))

    if request:=context.get("group_request"):
        group=next(g for g in context["group_chats"] if g["id"]==request["group_id"])
        # A model can also fill the ordinary group-message slot. A single
        # request must never produce two posts for the same answer.
        text="" if held else result["group_reply"]
        for mail in (() if held else list(result["messages"])):
            if (mail.get("action")=="group_message" and mail["group_id"]==group["id"]
                    and (continuation or not text.strip() or mail["body"].strip()==text.strip()
                         or mail.get("reply_to") in request["posts"])):
                result["messages"].remove(mail)
                text=mail["body"] if continuation else text.strip() or mail["body"]
        if not held and text=="" and request.get("can_acknowledge"):
            for source in request["posts"]:
                if not acknowledge(db,source,actor):
                    raise store.Conflict("That group request is no longer pending.")
            return None,None
        try:
            text=store.clean(text,1200,"group reply")
            if not org_readers.visible(who,text):
                raise ValueError()
        except ValueError:
            text=(correction or "Studio held this change. It hasn’t been applied." if held else
                  "I couldn’t share that answer here. Please check with me in private.")
        event=org_chat.post(db,now,dict(group_id=group["id"],revision=group["revision"],
            body=text,reply_to=request["posts"][-1]),actor=actor,answer=True)["event_id"]
        posted=event
        if not held and request.get("owner") and text==result["group_reply"].strip():
            hint=result.get("follow_up")
        for source in request["posts"]:
            db.execute("INSERT INTO org_chat_answers VALUES(%s,%s) ON CONFLICT(report,message) DO NOTHING",(event,source))
        if held:
            settle_group(db,now,actor,context,event)
    for row in context.get("owner_followups",()):
        db.execute("UPDATE org_chat_routes SET report=%s WHERE event=%s AND answer=%s AND report IS NULL",
                   (report,row["event"],row["answer"]))
    return posted,hint


def settle_group(db,now,actor,context,event):
    # Register the answer after dispatch so its wake accounts for actual
    # dependencies, including a partial delivery or a rejected handoff.
    for source in context["group_request"]["posts"]:
        if context.get("team_result"):
            db.execute("UPDATE org_chat_routes SET answer=NULL WHERE event=%s AND member=%s",(source,actor))
        _answered(db,now,source,actor,event)
