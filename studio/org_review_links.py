"""Bind exported messages to the exact result their author saw. No notebook text crosses the link."""
from hashlib import sha256
import json
import re

from . import org_store as store


def installed(db):
    return db.table_exists("org_review_events")


class _Handoff(set):
    """The event depends on all these jobs. Later quotations may have narrower origins."""
    def __init__(self,jobs,quotes):
        super().__init__(jobs)
        self.quotes=quotes


def bind(db,event,jobs):
    if not jobs:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_review_events(
        event BIGINT REFERENCES org_events(id), job BIGINT REFERENCES org_sessions(id),
        source BIGINT NOT NULL REFERENCES org_notes(id), PRIMARY KEY(event,job))""")
    db.execute("""INSERT INTO org_review_events
        SELECT %s,id,note FROM org_sessions WHERE state='completed' AND note IS NOT NULL
        AND id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)) ON CONFLICT(event,job) DO NOTHING""",(event,store.compact(sorted(jobs))))
    if isinstance(jobs,_Handoff) and jobs.quotes:
        db.execute("""CREATE TABLE IF NOT EXISTS org_handoff_quotes(
            event BIGINT,job BIGINT,size BIGINT,digest BYTEA,
            PRIMARY KEY(event,job,size,digest), FOREIGN KEY(event,job) REFERENCES org_review_events(event,job)
            )""")
        db.executemany("""INSERT INTO org_handoff_quotes
            SELECT event,job,%s,%s FROM org_review_events WHERE event=%s AND job=%s ON CONFLICT(event,job,size,digest) DO NOTHING""",
            ((len(phrase),sha256(phrase.encode()).digest(),event,job) for job,phrase in jobs.quotes))


def links(db,events):
    if events and installed(db):
        yield from db.execute("""SELECT event,job,source FROM org_review_events
            WHERE event IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",(store.compact(sorted(events)),))


def work_events(db,keys):
    """An immutable work revision owns exactly one creation event."""
    if not keys or not installed(db):
        return {}
    return dict(db.execute("""SELECT id,work_id FROM org_events e WHERE kind='work'
        AND work_id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
        AND EXISTS (SELECT 1 FROM org_review_events l WHERE l.event=e.id)""",
        (store.compact(sorted(keys)),)))


def bind_work(db,context,key,spec):
    if not key:
        return
    body=spec["body"]
    if spec.get("story"):
        body+=" "+store.compact(spec["story"])
    jobs=dependencies(db,context,dict(title=spec["title"],body=body),prior=True)
    if jobs:
        event=db.execute("SELECT id FROM org_events WHERE kind='work' AND work_id=%s",(key,)).fetchone()[0]
        bind(db,event,jobs)


def received(context):
    ids={m["id"] for m in context.get("messages",()) if m.get("kind")=="handoff"
         and m.get("body") and not m.get("held_event")}
    ids.update(context.get("group_request",{}).get("posts",()))
    ids.update(m["event"] for m in context.get("owner_followups",()))
    if request:=context.get("decision_request"):
        ids.add(request["event_id"])
    return ids


def _spans(item):
    """Keep fields separate. Adjoining a heading and a body can invent a quote."""
    for field in ("title","subject","body","text"):
        if isinstance(item.get(field),str) and item[field]:
            yield item[field]


def with_dialogue(context,views):
    """Carry exactly the visible private DM spans, including on-demand reads, at commit only."""
    shown=[row for view in views for row in view.events]
    if not shown:
        return context
    return dict(context,_chat_sources=[*context.get("_chat_sources",()),*shown])


def _visible(context):
    # A receipt can appear more than once, with different truncation in each
    # view. Never fetch the missing text from the original event.
    for key in ("messages","open_checks","direct_history","earlier_owner_messages","_chat_sources"):
        for row in context.get(key,()):
            if not row.get("held_event"):
                yield row.get("id"),row
                if answer:=row.get("answers"):
                    yield answer.get("id"),answer
                if reply:=row.get("reply"):
                    yield row.get("reply_to"),reply
    for room in context.get("group_chats",()):
        for post in (*room["posts"],*room.get("earlier",())):
            yield post["id"],post
            if reply:=post.get("reply"):
                yield reply["id"],reply
    if coach:=context.get("coaching_request"):
        yield coach.get("id"),coach
    for row in context.get("owner_followups",()):
        yield row.get("id"),row
        yield row.get("event"),{"body":row.get("request")}
        yield row.get("answer"),{"body":row.get("result")}
    if follow:=context.get("team_result"):
        yield follow.get("event"),{"body":follow.get("request")}
        for row in (follow,*follow.get("other_answers",())):
            yield row.get("answer"),{"body":row.get("result")}
    if request:=context.get("decision_request"):
        yield request["event_id"],request


def _message_sources(db,messages):
    """Find the original cited words even in clipped history, using only visible text."""
    from . import org_evidence
    linked=list(links(db,messages))
    if not linked:
        return
    quotes={}
    if db.table_exists("org_handoff_quotes"):
        for event,job,size,digest in db.execute("""SELECT event,job,size,digest FROM org_handoff_quotes
                WHERE event IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",(store.compact(sorted(messages)),)):
            quotes.setdefault((event,job),{}).setdefault(size,set()).add(digest)
    for event,job,_ in linked:
        precise=quotes.get((event,job))
        for part in messages[event]:
            if not precise:
                # Explicit task directions and legacy messages keep their whole-sentence links.
                yield job,part
                continue
            text=org_evidence.key(part)
            for size,digests in precise.items():
                if size>len(text):
                    continue
                # Use the same boundaries as match_excerpt. Overlapping
                # candidates need a lookahead when the quote is nested.
                for match in re.finditer(r"(?<!\w)(?=(.{%d})(?!\w))"%size,text):
                    phrase=match[1]
                    if sha256(phrase.encode()).digest() in digests:
                        yield job,phrase


def _relayed(db,context):
    """Return only text already shown to the member, paired with its task origin."""
    from . import org_group_sources, org_project_sources
    yield from org_group_sources.relayed(db,context)
    yield from context.get("_reference_sources",())
    yield from org_project_sources.relayed(db,context)
    messages={}
    for key,row in _visible(context):
        if key:
            messages.setdefault(key,set()).update(_spans(row))
    yield from _message_sources(db,messages)
    work=context.get("my_work",{})
    drafts={}
    for item in (work.get("inspect"),*work.get("also_attached",()),*work.get("mine",())):
        if item and item.get("id"):
            shown=drafts.setdefault(item["id"],set())
            shown.update(_spans(item))
            if item.get("story"):
                shown.add(store.compact(item["story"]))
    origins=work_events(db,drafts)
    for key,job,_ in links(db,origins):
        for part in drafts[origins[key]]:
            yield job,part
    for job,_,part in note_sources(db,context.get("memory",())):
        yield job,part


def note_sources(db,items):
    """Resolve task ancestry by ID, keeping only the excerpts the member actually saw."""
    notes={}
    for item in items:
        if item.get("id"):
            notes.setdefault(item["id"],set()).update(_spans(item))
    if not notes or not db.table_exists("org_sessions"):
        return
    ancestry=""
    if db.table_exists("org_note_inputs"):
        ancestry="UNION SELECT o.shown,i.source FROM org_note_inputs i JOIN origins o ON i.result=o.id"
    for key,job,source in db.execute(f"""WITH RECURSIVE origins(shown,id) AS (
            SELECT value::bigint,value::bigint FROM jsonb_array_elements_text(%s::jsonb) AS seed(value) {ancestry})
            SELECT o.shown,s.id,s.note FROM origins o JOIN org_sessions s ON s.note=o.id
            WHERE s.state='completed'""",(store.compact(sorted(notes)),)):
        for part in notes[key]:
            yield job,source,part


def copied(db,context,text):
    for job,_ in excerpts(db,context,text):
        yield job


def match_excerpt(body,phrase):
    return phrase in body and re.search(r"(?<!\w)"+re.escape(phrase)+r"(?!\w)",body)


def _task_ids(context):
    """Only completed results actually visible on this turn."""
    returned={item["id"] for name in ("my_tasks","requested_tasks") for item in context.get(name,())
              if item.get("status")=="completed" and item.get("result")}
    offered={item["task_id"] for name in ("quality_inbox","quality_followup") for item in context.get(name,())
             if item.get("result")}
    return returned,offered


def excerpts(db,context,text):
    """Compare literal approved excerpts against both sides of a handoff."""
    from . import org_evidence
    wording=org_evidence.key(text)
    if len(wording)<8:
        return

    shown={}
    for job,body in _relayed(db,context):
        # Keep the existing whole-sentence link for directions based on
        # reviewed work, even if they go beyond the original finding.
        for part in re.split(r"(?<=[.!?])\s+|\n",body):
            phrase=org_evidence.key(part).strip(".,!?")
            if len(phrase)>=24 and match_excerpt(wording,phrase):
                yield job,phrase
        shown.setdefault(job,[]).append(org_evidence.key(body))
    returned,offered=_task_ids(context)
    for name in ("quality_inbox","quality_followup","my_tasks","requested_tasks"):
        for row in context.get(name,()):
            job=row.get("task_id") if name.startswith("quality") else row.get("id")
            if job in returned|offered and row.get("result"):
                shown.setdefault(job,[]).append(org_evidence.key(row["result"]))
    if not shown or not db.table_exists("org_task_tests"):
        return
    # Match the exact approved span, even inside a longer sentence or
    # quotation. Never copy hidden portions of the source into a packet.
    for job,proof,answer in db.execute("""SELECT t.job,t.evidence,s.answer FROM org_task_tests t
            JOIN org_quality q ON q.job=t.job JOIN org_sessions s ON s.id=t.job
            WHERE q.status='met' AND s.state='completed'
            AND t.job IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))""",(store.compact(list(shown)),)):
        for item in json.loads(proof):
            if not isinstance(item,dict):
                continue
            start,end=item.get("start"),item.get("end")
            if type(start)!=int or type(end)!=int or not 0<=start<end<=len(answer):
                continue
            phrase=org_evidence.key(answer[start:end]).strip(".,!?")
            if phrase and match_excerpt(wording,phrase) and any(match_excerpt(part,phrase) for part in shown[job]):
                yield job,phrase


def dependencies(db,context,mail,*,reply=None,prior=False,attachment=None):
    """A number in prose is never authority to read a different member's job."""
    from . import org_quality, org_sessions
    parents=set(mail.get("answering",()))
    if reply:
        parents.add(reply)
    if attachment:
        parents.update(work_events(db,[attachment]))
    inherited={job for _,job,_ in links(db,parents)}
    fields=(mail.get("subject") or mail.get("title",""),mail.get("body",""))
    text=" ".join(fields)
    quotes={pair for part in (fields if mail.get("to") else (text,)) for pair in excerpts(db,context,part)}
    jobs=inherited|{job for job,_ in quotes}
    named=set(org_sessions._numbers(text))
    if named:
        returned,offered=_task_ids(context)
        shown=received(context) | {m["id"] for m in context.get("direct_history",())}
        shared={job for _,job,_ in links(db,shown)}
        jobs.update(named & (returned|offered|shared))
        # A manager can delegate an already approved result after a restart.
        # Consult only their own review receipts and never retrieve the answer.
        if prior and named-jobs and org_quality.installed(db):
            previous=db.execute(f"""SELECT job,cancel=0 AND state='completed' AND note IS NOT NULL
                AND {org_sessions.visible_sql(db)} FROM org_quality JOIN org_sessions ON job=org_sessions.id
                WHERE job IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb)) AND reviewer=%s AND status='met'""",
                (store.compact(sorted(named-jobs)),context["you"]["id"]))
            for job,current in previous:
                if not current:
                    raise ValueError("That reviewed result changed. Request current evidence first.")
                jobs.add(job)
    if mail.get("to") and quotes:
        # An explicit assignment, reply or attachment can rely on more than
        # the copied words. Narrow only dependencies created by quotation.
        whole=inherited|named
        return _Handoff(jobs,{(job,phrase) for job,phrase in quotes if job not in whole})
    return jobs


def responses(db,context,report,group):
    """A reply inherits the checks it actually closes, not every nearby message."""
    for key in (report,group):
        if not key:
            continue
        parents=(context["group_request"]["posts"] if key==group else
                 [m["event"] for m in context.get("owner_followups",())])
        title,body=db.execute("SELECT title,body FROM org_events WHERE id=%s",(key,)).fetchone()
        # Group posts inherit the room title even on unrelated replies.
        bind(db,key,dependencies(db,context,dict(title="" if key==group else title,body=body,answering=parents)))


def current_source(db):
    """For an individual reviewed source l, without replaying a trial."""
    from . import org_sessions
    return f"""org_sessions.id=l.job AND org_sessions.note=l.source
        AND org_sessions.state='completed' AND org_sessions.cancel=0 AND {org_sessions.visible_sql(db)}"""


def source_missing(db):
    return f"NOT EXISTS(SELECT 1 FROM org_sessions WHERE {current_source(db)})"


def unavailable(db,*,installed_here=False):
    """For event alias e. Check indexed receipts without ever replaying a trial."""
    if not installed_here and not installed(db):
        return "FALSE"
    return f"""EXISTS(SELECT 1 FROM org_review_events l WHERE l.event=e.id AND {source_missing(db)})"""


def hidden(db,ids,*,watch=None):
    if not ids or not installed(db):
        return set()
    rows=db.execute(f"""SELECT e.id,{unavailable(db,installed_here=True)} FROM org_events e
        WHERE e.id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))
        AND EXISTS(SELECT 1 FROM org_review_events l WHERE l.event=e.id)""",(store.compact(sorted(ids)),))
    held=set()
    for key,stale in rows:
        if stale:
            held.add(key)
        elif watch is not None:
            watch.add(key)
    return held


def retire(db):
    """A withdrawn task cannot be restored. Don't spend a turn on its obsolete mail."""
    if not installed(db):
        return
    stale=list(db.execute(f"""SELECT e.id,e.peer_id,e.created_at FROM org_events e
        WHERE e.unread=1 AND e.kind IN ('handoff','project') AND {unavailable(db,installed_here=True)}"""))
    if not stale:
        return
    keys=(store.compact([key for key,_,_ in stale]),)
    db.execute("UPDATE org_events SET unread=0 WHERE id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))",keys)
    db.execute("DELETE FROM org_delivery WHERE event_id IN (SELECT value::bigint FROM jsonb_array_elements_text(%s::jsonb))",keys)
    for _,peer,at in stale:
        db.execute("""UPDATE org_minds SET next_at=w.prior_due FROM org_brief_wakes w
            WHERE id=%s AND w.member_id=id AND w.advanced_at=%s AND next_at=w.advanced_at
            AND NOT EXISTS(SELECT 1 FROM org_events WHERE peer_id=%s AND unread=1)""",(peer,at,peer))
