"""Bind exported messages to the exact result their author saw. No notebook text crosses the link."""
import json
import re

from . import org_store as store


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_review_events'").fetchone()


def bind(db,event,jobs):
    if not jobs:
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_review_events(
        event INTEGER REFERENCES org_events(id), job INTEGER REFERENCES org_sessions(id),
        source INTEGER NOT NULL REFERENCES org_notes(id), PRIMARY KEY(event,job)) WITHOUT ROWID""")
    db.execute("""INSERT OR IGNORE INTO org_review_events
        SELECT ?,id,note FROM org_sessions WHERE state='completed' AND note IS NOT NULL
        AND id IN (SELECT value FROM json_each(?))""",(event,store.compact(sorted(jobs))))


def links(db,events):
    if events and installed(db):
        yield from db.execute("""SELECT event,job,source FROM org_review_events
            WHERE event IN (SELECT value FROM json_each(?))""",(store.compact(sorted(events)),))


def received(context):
    ids={m["id"] for m in context.get("messages",()) if m.get("kind")=="handoff"
         and m.get("body") and not m.get("held_event")}
    ids.update(context.get("group_request",{}).get("posts",()))
    ids.update(m["event"] for m in context.get("owner_followups",()))
    if request:=context.get("decision_request"):
        ids.add(request["event_id"])
    return ids


def copied(db,context,text):
    """Recognize a literal quoted sentence, never infer a dependency from a topic."""
    messages={m["id"]:m["body"] for m in context.get("messages",())
              if m.get("kind")=="handoff" and m.get("body") and not m.get("held_event")}
    for key,job,_ in links(db,messages):
        for part in re.split(r"(?<=[.!?])\s+|\n",messages[key]):
            if len(part)>=24 and part in text:
                yield job
                break
    # The reviewer can quote a finding without naming the task. Compare only
    # the exact approved excerpts from results already in this packet.
    from . import org_evidence,org_perspective
    returned,offered=org_perspective._task_ids(context)
    if not (returned or offered) or len(text)<24:
        return
    excerpts={row["task_id"]:row["result"] for name in ("quality_inbox","quality_followup")
              for row in context.get(name,()) if row.get("result")}
    excerpts.update({row["id"]:row["result"] for name in ("my_tasks","requested_tasks")
                    for row in context.get(name,()) if row.get("id") in returned and row.get("result")})
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='org_task_tests'").fetchone():
        return
    wording=org_evidence.key(text)
    for ident,proof in db.execute("""SELECT t.job,t.evidence FROM org_task_tests t JOIN org_quality q ON q.job=t.job
                 WHERE q.status='met' AND t.job IN (SELECT value FROM json_each(?))""",
                 (store.compact(list(excerpts)),)):
        for item in json.loads(proof):
            if not isinstance(item,dict):
                continue
            start,end=item.get("start"),item.get("end")
            if type(start)!=int or type(end)!=int or not 0<=start<end<=len(excerpts[ident]):
                continue
            phrase=org_evidence.key(excerpts[ident][start:end]).strip(".,!?")
            if len(phrase)>=24 and re.search(r"(?<!\w)"+re.escape(phrase)+r"(?!\w)",wording):
                yield ident
                break


def dependencies(db,context,mail,*,reply=None,prior=False):
    """A number in prose is never authority to read a different member's job."""
    from . import org_perspective, org_quality, org_sessions
    parents=set(mail.get("answering",()))
    if reply:
        parents.add(reply)
    jobs={job for _,job,_ in links(db,parents)}
    text=(mail.get("subject") or mail.get("title",""))+" "+mail.get("body","")
    jobs.update(copied(db,context,text))
    named=set(org_sessions._numbers(text))
    if named:
        returned,offered=org_perspective._task_ids(context)
        shown=received(context) | {m["id"] for m in context.get("direct_history",())}
        shared={job for _,job,_ in links(db,shown)}
        jobs.update(named & (returned|offered|shared))
        # A manager can delegate an already approved result after a restart.
        # Consult only their own review receipts and never retrieve the answer.
        if prior and named-jobs and org_quality.installed(db):
            previous=db.execute(f"""SELECT job,cancel=0 AND state='completed' AND note IS NOT NULL
                AND {org_sessions.visible_sql(db)} FROM org_quality JOIN org_sessions ON job=org_sessions.id
                WHERE job IN (SELECT value FROM json_each(?)) AND reviewer=? AND status='met'""",
                (store.compact(sorted(named-jobs)),context["you"]["id"]))
            for job,current in previous:
                if not current:
                    raise ValueError("That reviewed result changed. Request current evidence first.")
                jobs.add(job)
    return jobs


def responses(db,context,report,text,group):
    """A reply inherits the checks it actually closes, not every nearby message."""
    if group:
        bind(db,group,{job for _,job,_ in links(db,context["group_request"]["posts"])})
    answers=[m["event"] for m in context.get("owner_followups",())]
    jobs=dependencies(db,context,dict(body=text))
    jobs.update(job for _,job,_ in links(db,answers))
    bind(db,report,jobs)


def unavailable(db,*,installed_here=False):
    """For event alias e. Check indexed receipts without ever replaying a trial."""
    if not installed_here and not installed(db):
        return "0"
    from . import org_sessions
    return f"""EXISTS(SELECT 1 FROM org_review_events l WHERE l.event=e.id
        AND NOT EXISTS(SELECT 1 FROM org_sessions WHERE id=l.job AND note=l.source
        AND state='completed' AND cancel=0 AND {org_sessions.visible_sql(db)}))"""


def hidden(db,ids,*,watch=None):
    if not ids or not installed(db):
        return set()
    rows=db.execute(f"""SELECT e.id,{unavailable(db,installed_here=True)} FROM org_events e
        WHERE e.id IN (SELECT value FROM json_each(?))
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
        WHERE e.unread=1 AND e.kind='handoff' AND {unavailable(db,installed_here=True)}"""))
    if not stale:
        return
    keys=(store.compact([key for key,_,_ in stale]),)
    db.execute("UPDATE org_events SET unread=0 WHERE id IN (SELECT value FROM json_each(?))",keys)
    db.execute("DELETE FROM org_delivery WHERE event_id IN (SELECT value FROM json_each(?))",keys)
    for _,peer,at in stale:
        db.execute("""UPDATE org_minds SET next_at=w.prior_due FROM org_brief_wakes w
            WHERE id=? AND w.member_id=id AND w.advanced_at=? AND next_at=w.advanced_at
            AND NOT EXISTS(SELECT 1 FROM org_events WHERE peer_id=? AND unread=1)""",(peer,at,peer))
