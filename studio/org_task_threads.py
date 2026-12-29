"""Exact task/message references. Callers authorize the task in this transaction.

No conversation text or permissions are copied. Resolve both ends again on
every read, including reverse lookups used to decorate a page of chat.
"""
from collections import defaultdict
from itertools import islice
import re

from . import org_chat as chat, org_chat_cleanup, org_coordination
from . import org_group_sources, org_lineage, org_peer_dialogue, org_people, org_review_links, org_store as store


PAGE = 20
_MAX = 2**63-1
_KEY = re.compile(r"(peer|project|session|job|work|case|research):([1-9][0-9]{0,18})")
_CHANGED = "Choose a current message in a conversation you can access."


def _task(key):
    match = isinstance(key,str) and _KEY.fullmatch(key)
    if not match or int(match[2])>_MAX:
        raise ValueError("Choose a task.")
    return match[1]


def _tables(db, requested):
    # Resolve just the current optional source relations the caller can use,
    # by exact current namespace and name. No catalog-wide inventory or cache.
    return {r[0] for r in db.execute("""SELECT k.name FROM unnest(%s::text[]) k(name)
        CROSS JOIN LATERAL (SELECT 1 FROM pg_catalog.pg_class c
            WHERE c.relnamespace=to_regnamespace(quote_ident(current_schema()))
              AND c.relname=k.name AND c.relkind IN ('r','p') LIMIT 1) current_relation""",
        (sorted(requested),))}


def _communication_sources(db, rows):
    """Exact authoring receipts, not the meaning of a message's prose."""
    candidates={r["id"]:(r["member_id"],r["kind"]) for r in rows}
    if not candidates:
        return set()
    tables=_tables(db,{"org_arrival_mail","org_arrival_receipts","org_people_posts","org_arrival_references"})
    found=set()
    # These are deliberately authored communications in existing transactions.
    # Do not infer provenance from a report's title, kind or a matching body.
    owner=[key for key,(actor,kind) in candidates.items()
           if actor=="owner" and kind in ("message","group")]
    if owner:
        for key, in db.execute("""SELECT i.id FROM unnest(%s::bigint[]) i(id)
            CROSS JOIN LATERAL (SELECT 1 FROM org_receipts r
                WHERE r.response::jsonb->>'event_id'=i.id::text
                  AND jsonb_typeof(r.response::jsonb->'event_id')='number'
                  AND r.response::jsonb->'event_id'=to_jsonb(i.id)
                  AND r.response::jsonb->>'event_id' ~ '^[1-9][0-9]*$' LIMIT 1) r""",(owner,)):
            found.add(key)
    signed=[key for key,(actor,kind) in candidates.items()
            if actor!="owner" and not actor.startswith("human-") and kind in ("handoff","progress","group")]
    if signed:
        args=(signed,)
        if "org_arrival_mail" in tables:
            for key,actor,operation in db.execute("""SELECT r.event,a.member,r.operation
                FROM unnest(%s::bigint[]) k(event)
                CROSS JOIN LATERAL (SELECT event,applicant,operation FROM org_arrival_mail r
                    WHERE r.event=k.event AND (r.operation LIKE 'post:%%' OR r.operation LIKE 'reply:%%')
                    OFFSET 0) r
                CROSS JOIN LATERAL (SELECT member FROM org_arrivals a
                    WHERE a.id=r.applicant AND a.sponsor='' LIMIT 1) a""",args):
                author,kind=candidates[key]
                if actor==author and (operation.startswith("reply:") or kind=="handoff"):
                    found.add(key)
        if "org_arrival_receipts" in tables:
            for key,actor in db.execute("""SELECT i.id,a.member
                FROM unnest(%s::bigint[]) i(id)
                CROSS JOIN LATERAL (SELECT applicant FROM org_arrival_receipts r
                    WHERE r.action='chat' AND jsonb_typeof(r.result::jsonb->'event_id')='number'
                      AND r.result::jsonb->>'event_id'=i.id::text
                      AND r.result::jsonb->'event_id'=to_jsonb(i.id)
                      AND r.result::jsonb->>'event_id' ~ '^[1-9][0-9]*$' OFFSET 0) r
                CROSS JOIN LATERAL (SELECT member FROM org_arrivals a
                    WHERE a.id=r.applicant AND a.sponsor='' LIMIT 1) a""",args):
                if candidates[key]==(actor,"group"):
                    found.add(key)
    people=[key for key,(actor,kind) in candidates.items()
            if actor.startswith("human-") and kind=="group"]
    if people and "org_people_posts" in tables:
        for key,actor in db.execute("""SELECT event,actor FROM org_people_posts
            WHERE event = ANY(%s::bigint[])""",(people,)):
            if candidates[key]==(actor,"group"):
                found.add(key)

    # A signed receipt is provenance, not permission to reopen other source
    # material. Private call/media and linked evidence keep their existing
    # filters even if the human or agent also has a typed delivery receipt.
    from . import org_arrival_media, org_channel_media
    # A signed answer's source may be private media, a voice/Meet input or
    # linked evidence even when the answer itself has no marker. Keep the
    # old semantic path for such answers; authorship never declassifies
    # their original context.
    origins = list(db.execute("""SELECT report,message FROM org_chat_answers
        WHERE report = ANY(%s::bigint[])""",(sorted(found),))) if found else []
    scoped = found | {message for _,message in origins}
    ordinary = set(scoped)
    ordinary.difference_update(org_arrival_media._marked(db,sorted(ordinary)))
    ordinary.difference_update(org_channel_media.marked(db,ordinary))
    org_arrival_media._without_voice(db,ordinary)
    ordinary.difference_update(key for key,_,_ in org_review_links.links(db,ordinary))
    if ordinary and "org_arrival_references" in tables:
        ordinary.difference_update(key for key, in db.execute("""SELECT report FROM org_arrival_references
            WHERE report = ANY(%s::bigint[])""",(sorted(ordinary),)))
    found.intersection_update(ordinary)
    found.difference_update(report for report,message in origins if message not in ordinary)
    return found


def _communication_text(value):
    """Use actual chat input validation, not a model-context keyword test."""
    from .client_dialogue import mail_text
    try:
        mail_text(value,1200,optional=True)
        return True
    except ValueError:
        return False


def _messages(db, now, actor, ids, *, writing=False, history=None, wire=False, committed=False,
              retain_authors=False):
    """Resolve exact current messages. Oversight allows reading only, never a new audience."""
    if not ids:
        return {}
    owner = actor=="owner"
    if not owner and not db.execute("""SELECT 1 FROM org_members m WHERE id=%s AND active=1
            AND NOT EXISTS (SELECT 1 FROM org_reading WHERE member_id=m.id)""",(actor,)).fetchone():
        return {}
    if ((wire and (owner or writing or history is None))
            or (committed and (writing or (not owner and history is not True)))
            or (retain_authors and (owner or writing or history is not True))):
        raise ValueError("Use the authenticated read-only communication history.")
    oversight = not (writing or history) and org_peer_dialogue._coordinator(db,actor)
    oversight_after = org_peer_dialogue.oversight_after(db) if oversight else 0
    safe = org_peer_dialogue.reference_safe if history else org_peer_dialogue._safe
    extra = " AND NOT "+org_review_links.unavailable(db)
    if org_coordination.integrated(db):
        extra += " AND NOT EXISTS (SELECT 1 FROM org_held_events h WHERE h.event_id=e.id)"
        if not owner:
            extra += " AND NOT EXISTS (SELECT 1 FROM org_brief_links b WHERE b.family='event' AND b.ref=e.id)"
    if not owner:
        extra += " AND e.work_id IS NULL"+chat.replay_filter(db)
    if wire:
        from . import org_agent_history
        extra += org_agent_history.source_filter(db)
    # Each candidate has a unique event ID and at most one chat projection.
    # The exact seek must not turn into a scan of unrelated retained events
    # when PostgreSQL estimates a larger candidate batch.
    time_guard="e.created_at>=1" if committed else "e.created_at BETWEEN 1 AND %s"
    arguments=(list(ids),) if committed else (list(ids),now)
    rows = list(db.execute("""SELECT r.* FROM unnest(%s::bigint[]) i(id)
        CROSS JOIN LATERAL (
            SELECT e.id,e.member_id,e.peer_id,e.kind,e.title,e.body,e.created_at,l.thread
            FROM org_events e JOIN org_chat_log l ON l.event_id=e.id
            WHERE e.id=i.id AND l.inferred=0 AND e.id NOT IN (SELECT id FROM org_simulated_events)
            AND """+time_guard+""" AND length(e.body)>0"""+extra+"""
            LIMIT 1) r""",arguments))
    held = chat._held(db,now,[r["id"] for r in rows])
    # Resolve only the actual message authors, peers and DM titles. Archived
    # names still qualify historical evidence; unrelated roster rows do not
    # need to be read for every bounded page.
    member_ids={key for row in rows for key in (row["member_id"],row["peer_id"],
                row["thread"][3:] if row["thread"].startswith("dm:") else None) if key}
    names=dict(db.execute("""SELECT m.id,m.name FROM org_members m
        WHERE m.id = ANY(%s::text[])""",(sorted(member_ids),)))
    # People are channel authors only. Never treat their IDs as team seats,
    # DM targets, pair participants or authority to read a task.
    people = org_people.names(db, {r["member_id"] for r in rows if r["kind"]=="group"}
                              - names.keys() - {"owner"})
    threads = {int(r["thread"][6:]) for r in rows if re.fullmatch("group:[1-9][0-9]{0,18}",r["thread"]) and int(r["thread"][6:])<=_MAX}
    rooms = {}
    if threads:
        # Seek only these rooms by ID, still requiring the exact canonical
        # thread label. A closed or unrelated room never enters the page.
        guard = org_chat_cleanup.exclude_closed(db,"g.id")
        rooms = {r["id"]:dict(r) for r in db.execute(f"""SELECT g.id,g.title,g.title original,g.created_at,c.joined_after
            FROM org_chat_groups g
            LEFT JOIN org_chat_members c ON c.group_id=g.id AND c.member_id=%s
            WHERE g.id = ANY(%s::bigint[]){guard}""",
            (actor,sorted(threads)))}
        org_group_sources.mask(db,rooms)
    # Native provenance is a room property, not a message property. Resolve
    # just the visible candidate rooms once for the entire source batch.
    native_rooms=set()
    if not owner and rooms:
        from . import org_peer_access
        if org_peer_access.installed(db,"org_agent_channels"):
            native_rooms={room for room, in db.execute(
                "SELECT room FROM org_agent_channels WHERE room = ANY(%s::bigint[])",(sorted(rooms),))}
    visible = {}
    scoped_branches = defaultdict(list)
    authored = None
    def explicit(event):
        nonlocal authored
        if not wire:
            return False
        if authored is None:
            authored=_communication_sources(db,rows)
        return event in authored
    for event,sender,peer,kind,subject,body,created,thread in rows:
        if event in held or (sender!="owner" and sender not in names and sender not in people):
            continue
        if kind=="group" and peer is None and re.fullmatch("group:[1-9][0-9]{0,18}",thread):
            room = rooms.get(int(thread[6:]))
            if not room or (not committed and created<room["created_at"]):
                continue
            # A native channel grants its exact members content access, not
            # a separate administrative read of its pre-join messages.
            # Owner history has neither a membership boundary nor oversight.
            native=room["id"] in native_rooms
            review = oversight and not native and event>oversight_after
            if not (owner or review or room["joined_after"] is not None and room["joined_after"]<event):
                continue
            if (native or sender in people or explicit(event) or review and oversight_after) and not owner:
                # The native channel uses the exact whole-branch boundary
                # for every author, just as the existing human view does.
                # A recent child cannot reopen a pre-join/held ancestor.
                scoped_branches[room["id"], oversight_after if review else room["joined_after"]].append(event)
            title = room["title"]
            if subject==room["original"]:
                subject = ""
        elif (kind in ("handoff","coach","recognize") and sender in names and peer in names
              and sender!=peer and thread==chat.pair(sender,peer)):
            if not (owner or oversight and event>oversight_after or actor in (sender,peer)):
                continue
            title = " · ".join(names[k] for k in sorted((sender,peer)))
        elif thread.startswith("dm:") and thread[3:] in names:
            person = thread[3:]
            if not owner and actor!=person:
                continue
            if sender=="owner":
                if peer!=person or kind not in ("message","decision"):
                    continue
            elif sender!=person or peer not in (None,"owner"):
                continue
            title = names[person]
        else:
            continue
        fields=(title,body,subject,names.get(sender,people.get(sender,"Owner")))
        if not owner and not all(safe(s) for s in fields if s):
            if not explicit(event) or not all(_communication_text(s) for s in fields if s):
                continue
            # Only the receipt-proven explicit communication can use the
            # raw transport boundary. No inferred, private or attached source
            # becomes visible merely by including similar words.
        visible[event] = dict(id=event,thread=thread,title=title,member_id=sender,created_at=created,body=body)
    if scoped_branches:
        from . import org_replies
        # An amendment can also read its target with history=True. Only a
        # history reader asks to retain a former group author's byline.
        branches = org_replies.visible_branches(db, now, scoped_branches, committed=committed,
                                                 retain_authors=retain_authors)
        for scope, events in scoped_branches.items():
            for event in events:
                if event not in branches[scope]:
                    visible.pop(event,None)
    return visible


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_task_threads(
        task TEXT NOT NULL, event BIGINT NOT NULL REFERENCES org_chat_log(event_id) ON DELETE CASCADE,
        thread TEXT NOT NULL, actor TEXT NOT NULL, created BIGINT NOT NULL,
        PRIMARY KEY(task,event))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_message_tasks ON org_task_threads(event,created DESC)")


def _change(db, now, actor, key, thread, event, adding):
    _task(key)
    store.integer(event,1,_MAX,"message")
    message = _messages(db,now,actor,[event],writing=True).get(event)
    if not message or message["thread"]!=thread:
        raise store.Conflict(_CHANGED)
    if adding:
        from . import org_chat_sources
        if event in org_chat_sources.replaced(db,[event]):
            raise store.Conflict("This message has been amended. Choose its current replacement.")
        db.execute("""INSERT INTO org_task_threads VALUES(%s,%s,%s,%s,%s)
            ON CONFLICT(task,event) DO NOTHING""",(key,event,thread,actor,now))
    else:
        old = db.execute("SELECT actor FROM org_task_threads WHERE task=%s AND event=%s AND thread=%s",
                         (key,event,thread)).fetchone()
        if old and actor not in ("owner",old[0]):
            raise store.Conflict(_CHANGED)
        db.execute("DELETE FROM org_task_threads WHERE task=%s AND event=%s AND thread=%s",(key,event,thread))
    return dict(key=key,thread=thread,event=event,linked=adding)


def bind(db, now, actor, key, thread, event):
    return _change(db,now,actor,key,thread,event,True)


def unbind(db, now, actor, key, thread, event):
    return _change(db,now,actor,key,thread,event,False)


def _anchors(db, tables, key, ids):
    """Existing receipts name an event directly or pin one immutable work revision.

    A turn, a case URL, a coincident report.work_id or an unpinned legacy
    attachment is not an assignment to that conversation.
    """
    project=int(key[8:]) if key and key.startswith("project:") else None
    parts = []
    if "org_projects" in tables:
        parts.append("SELECT 'project:'||id,assignment_id,NULL::bigint FROM org_projects WHERE assignment_id IS NOT NULL"+(" AND id=%(project)s" if project is not None else ""))
    if project is None and "org_coding" in tables:
        parts.append("SELECT 'job:'||id,failure_event_id,NULL::bigint FROM org_coding WHERE failure_event_id IS NOT NULL")
    sessions = []
    if project is None and "org_sessions" in tables:
        sessions.append("SELECT id job,event_id event FROM org_sessions")
    for table in ("org_steers","org_decision_reviews","org_review_events"):
        if project is None and table in tables:
            sessions.append(f"SELECT job,event FROM {table}")
    if sessions:
        source = " UNION ALL ".join(sessions)
        parts.append(f"SELECT 'session:'||job,event,NULL::bigint FROM ({source})")
        if {"org_research_tasks","org_research_scopes"}<=tables:
            parts.append(f"""SELECT 'research:'||r.scope,s.event,NULL::bigint FROM ({source}) s
                JOIN org_research_tasks r ON r.job=s.job
                JOIN org_research_scopes a ON a.id=r.scope AND a.revision=r.revision AND a.open=1""")
    # Owner decision replies confirm a specific work revision independently
    # of the report that originally raised the question.
    attachments = ["""SELECT d.id event,d.work_id work FROM org_events d
        JOIN org_events q ON q.id=d.reply_to AND q.work_id=d.work_id AND q.member_id=d.peer_id
        JOIN org_work w ON w.id=d.work_id
        WHERE d.member_id='owner' AND d.kind='decision' AND q.kind IN ('owner','delegate')"""]
    if "org_chat_update_work" in tables:
        attachments.append("SELECT message event,work_id work FROM org_chat_update_work")
    if "org_attachment_pins" in tables:
        attachments.append("""SELECT a.ref event,a.work_id work FROM org_attachment_pins a
            JOIN org_work w ON w.id=a.work_id AND w.version=a.version
            JOIN org_events e ON e.id=a.ref AND e.kind='handoff' AND e.work_id=a.work_id
            WHERE a.kind='handoff'""")
    source = " UNION ALL ".join(attachments)
    if project is None:
        parts.append(f"SELECT 'work:'||work,event,work FROM ({source})")
    def messages(match):
        if project is None:
            return f"JOIN ({source}) m ON m.work {match}"
        # Seek attachments for each selected work. Keep the correlated
        # lookup separate from unrelated historical handoffs.
        return f"CROSS JOIN LATERAL (SELECT * FROM ({source}) r WHERE r.work {match} OFFSET 0) m"

    ordinary = " WHERE u.project_id=%(project)s" if project is not None else ""
    if "org_briefs_workflow" in tables:
        # A joint brief can have two concurrent deliverables. Returned
        # drafts are no longer a submission even if an old update was pinned.
        parts.append(f"""SELECT 'project:'||b.project_id,m.event,m.work FROM org_briefs_workflow b
            {messages("IN (b.engineering_work,b.marketing_work)")}
            WHERE b.phase!='archived'"""+(" AND b.project_id=%(project)s" if project is not None else ""))
        ordinary += (" AND " if ordinary else " WHERE ") + "NOT EXISTS (SELECT 1 FROM org_briefs_workflow b WHERE b.project_id=u.project_id)"
    if {"org_attachment_pins","org_project_updates"}<=tables:
        parts.append(f"""SELECT 'project:'||u.project_id,m.event,m.work FROM org_project_updates u
            JOIN org_attachment_pins p ON p.kind='update' AND p.ref=u.id AND p.work_id=u.work_id
            JOIN org_work w ON w.id=p.work_id AND w.version=p.version
            {messages("= w.id")}{ordinary}""")
    if not parts:
        return []
    where = "task=%(ref)s" if key else """origin = ANY(%(ref)s::bigint[])
                                       OR e.reply_to = ANY(%(ref)s::bigint[])"""
    return list(db.execute(f"""WITH anchors(task,origin,work) AS ({" UNION ALL ".join(parts)})
        SELECT task,origin,work,e.reply_to FROM anchors a JOIN org_events e ON e.id=a.origin
        WHERE {where}""",dict(ref=key or list(ids),project=project)))


def _adjacent(db, tables, ids, *, page=False):
    """Only direct reply pairs and one recorded handoff. Never flood a thread."""
    related = defaultdict(set)
    if not ids:
        return related
    arg = dict(ids=list(ids))
    sources = [("org_events",("id","reply_to")),("org_chat_answers",("message","report")),
               ("org_chat_routes",("question","event","answer","report")),
               ("org_decision_queue",("event_id","answer_id"))]
    for table,cols in sources:
        if table not in tables:
            continue
        # On chat pages the reverse direction comes from the anchor row
        # itself. Never scan the entire events table for replies to the page.
        fields = ("id",) if page and table=="org_events" else cols
        match = " OR ".join(f"{col} = ANY(%(ids)s::bigint[])" for col in fields)
        for row in db.execute(f"SELECT {','.join(cols)} FROM {table} WHERE {match}",arg):
            refs = set(row)-{None}
            for origin in refs & ids:
                related[origin].update(refs)
    return related


def _records(db, now, actor, *, key=None, ids=None):
    tables = _tables(db,{"org_task_threads","org_projects","org_coding","org_sessions","org_steers",
        "org_decision_reviews","org_review_events","org_research_tasks","org_research_scopes",
        "org_chat_update_work","org_attachment_pins","org_briefs_workflow","org_project_updates",
        "org_events","org_chat_answers","org_chat_routes","org_decision_queue","org_held_events"})
    result = defaultdict(dict)
    if "org_task_threads" in tables:
        where = "t.task=%s" if key else "t.event = ANY(%s::bigint[])"
        for task,event in db.execute(f"""SELECT t.task,t.event FROM org_task_threads t
                JOIN org_chat_log l ON l.event_id=t.event AND l.thread=t.thread
                WHERE {where} ORDER BY t.created DESC,t.event DESC""",(key or list(ids),)):
            result[event][task] = True
    if key and _task(key) in ("peer","case"):
        return result
    if ids is not None:
        related = _adjacent(db,tables,ids,page=True)
        roots = _anchors(db,tables,None,ids.union(*related.values()))
    else:
        roots = _anchors(db,tables,key,None)
    if not roots:
        return result
    origins = {row[1] for row in roots}
    works = {row[2] for row in roots if row[2]}
    unavailable = set()
    if works:
        if org_coordination.integrated(db):
            unavailable = org_lineage.Inputs().filter(db,now,"work",works)
            unavailable.update(org_coordination.withheld(db,now,works))
        unavailable.update(r[0] for r in db.execute(
            "SELECT id FROM org_simulated_work WHERE id = ANY(%s::bigint[])",
            (list(works),)))
    # Some assignments are internal notifications. Only a genuine chat reply
    # is displayable in that case. Hidden chat sources cannot seed new links.
    visible = set(_messages(db,now,actor,origins))
    held = (" AND NOT EXISTS(SELECT 1 FROM org_held_events h WHERE h.event_id=e.id)"
            if "org_held_events" in tables else "")
    notices = {r[0] for r in db.execute("""SELECT e.id FROM org_events e
        WHERE e.id = ANY(%s::bigint[]) AND e.created_at BETWEEN 1 AND %s
        AND e.kind IN ('session','case','project')
        AND e.id NOT IN (SELECT id FROM org_simulated_events)
        AND NOT EXISTS(SELECT 1 FROM org_chat_log l WHERE l.event_id=e.id)"""+held,
        (list(origins),now))}
    visible.update(notices-chat._held(db,now,notices))
    if ids is None:
        targets = _adjacent(db,tables,visible)
    else:
        targets = defaultdict(set)
        for target,neighbors in related.items():
            for origin in neighbors:
                targets[origin].add(target)
    for task,origin,work,parent in roots:
        if origin not in visible or work in unavailable:
            continue
        if parent:
            targets[origin].add(parent)
        for event in targets[origin]|{origin}:
            if ids is None or event in ids:
                result[event].setdefault(task,False)
    return result


def _explicit_batches(db, actor, key, before, size):
    if not db.table_exists("org_task_threads"):
        return
    while True:
        bound = " AND t.event<%s" if before else ""
        args = (key,before) if before else (key,)
        if actor != "owner":
            # _messages never exposes another member's direct thread,
            # including to a coordinator. Keep every other visibility check.
            bound += " AND (left(t.thread,3)<>'dm:' OR t.thread=%s)"
            args += ("dm:"+actor,)
        # Seek the exact current chat projection and exclude inferred events
        # before fetching the candidate batch. The remaining visibility checks
        # still run for every candidate in _messages below.
        batch = [r[0] for r in db.execute("""SELECT t.event FROM org_task_threads t
            CROSS JOIN LATERAL (SELECT 1 FROM org_chat_log l
                WHERE l.event_id=t.event AND l.thread=t.thread AND l.inferred=0 LIMIT 1) l
            WHERE t.task=%s"""+bound+" ORDER BY t.event DESC LIMIT %s",(*args,size))]
        if not batch:
            return
        yield batch
        if len(batch)<size:
            return
        before=batch[-1]


def linked(db, now, actor, key, before=0):
    """Newest visible messages first. Zero means no earlier page."""
    explicit = _task(key) in ("peer","case")
    store.integer(before,0,_MAX,"before")
    if explicit:
        batches = _explicit_batches(db,actor,key,before,PAGE+1)
    else:
        records = _records(db,now,actor,key=key)
        ids = iter(sorted((i for i in records if not before or i<before),reverse=True))
        batches = iter(lambda:list(islice(ids,64)),[])
    items = []
    def page(before):
        from . import org_chat_sources
        org_chat_sources.annotate(db,now,actor,items,task=True)
        return dict(items=items,before=before)
    for batch in batches:
        visible = _messages(db,now,actor,batch)
        for event in batch:
            if event in visible:
                if len(items)==PAGE:
                    return page(items[-1]["id"])
                items.append(dict(visible[event],explicit=explicit or records[event][key]))
    return page(0)


def keys(db, now, actor, thread, events):
    """Internal reverse map. Callers must apply current task visibility before returning keys."""
    ids = {store.integer(event,1,_MAX,"message") for event in events}
    ids = {event for event,item in _messages(db,now,actor,ids).items() if item["thread"]==thread}
    if not ids:
        return {}
    return {event:list(tasks) for event,tasks in _records(db,now,actor,ids=ids).items()}
