"""Steering affects one in-flight task. Ordinary chat follows its usual path."""

import json
import secrets

from . import org_brain, org_lineage, org_sessions, org_store as store


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_steers(
        event INTEGER PRIMARY KEY REFERENCES org_events(id),
        job INTEGER NOT NULL REFERENCES org_sessions(id), nonce TEXT UNIQUE NOT NULL,
        state TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0)""")
    db.execute("CREATE INDEX IF NOT EXISTS org_steers_job ON org_steers(job,event)")


def _open(db, now, *, sender=None, actor=None):
    if not (plan:=org_sessions.policy(db)) or not plan["daily"]:
        return []
    ctl=store.settings(db)
    if not ctl["enabled"]:
        return []
    # Only a member's own task, or one of a manager's immediate reports.
    rows=list(db.execute("""SELECT s.*,m.parent_id FROM org_sessions s JOIN org_members m ON m.id=s.actor
        WHERE s.state='running' AND s.cancel=0 AND s.epoch=? AND s.revision=? AND s.session!=''
        AND m.active AND m.sector=s.sector AND (? IS NULL OR s.actor=?)
        AND (? IS NULL OR s.actor=? OR m.parent_id=?) ORDER BY s.id""",
        (ctl["epoch"],plan["revision"],actor,actor,sender,sender,sender)))
    hidden=org_lineage.Inputs().filter(db,now,"event",[r["event_id"] for r in rows])
    return [r for r in rows if r["event_id"] not in hidden and now<org_sessions.deadline(r)
            and org_sessions.can_continue(db,now,r)]


def active(db, now, actor):
    rows=_open(db,now,actor=actor)
    if rows:
        row=rows[0]
        return dict(id=row["id"],title=row["title"])


def receipts(db, events):
    if not events or not org_sessions.policy(db):
        return {}
    return {r["event"]:dict(task=r["job"],status=r["state"]) for r in db.execute(
        """SELECT event,job,state FROM org_steers WHERE event IN (SELECT value FROM json_each(?))""",
        (store.compact(events),))}


def offer(db, who, now, context, schema):
    rows=_open(db,now,sender=who["id"])
    if not rows:
        return ""
    items=[]
    for row in rows:
        item=dict(id=row["id"],lead=row["actor"],title=row["title"],verify=row["verify"])
        if prior:=db.execute("""SELECT state,event FROM org_steers WHERE job=?
                                ORDER BY event DESC LIMIT 1""",(row["id"],)).fetchone():
            item.update(last_direction=prior["event"],delivery=prior["state"])
        items.append(item)
    context["steerable_tasks"]=items
    schema["properties"]["steer"]=org_brain._object(task_id={"type":"integer"},body={"type":"string"})
    schema["required"].append("steer")
    return ("\nSteer work already underway when new evidence or a changed goal warrants a correction. "
            "Use steer with a listed task_id and concise direction (1200 characters), or zero and empty "
            "text to leave it alone. Do not repeat a queued change. Share only material for this task. "
            "Select one of steer, a new task or a compute request. Queued input has not yet been applied.")


def queue(db, now, sender, task_id, body, *, actor=None, inputs=None):
    task_id=store.integer(task_id,1,2**63-1,"task")
    body=store.clean(body,1200,"direction")
    eligible=_open(db,now,sender=None if sender=="owner" else sender,actor=actor)
    row=next((r for r in eligible if r["id"]==task_id),None)
    if not row:
        raise store.Conflict("That task is no longer running for this member. Refresh to see its result.")
    peer=row["actor"] if row["actor"]!=sender else None
    kind="message" if sender=="owner" else ("handoff" if peer else "session")
    event=store.event(db,now,sender,kind,f"Steer task #{task_id}",body,peer=peer)
    db.execute("INSERT INTO org_steers(event,job,nonce,state) VALUES(?,?,?,'queued')",
               (event,task_id,secrets.token_hex(16)))
    if inputs and (inputs.guides or inputs.skills):
        # A manager can steer a direct report. Resolve approved references for
        # the sender, without exposing the manager's inputs to that report.
        db.execute("""CREATE TABLE IF NOT EXISTS org_steer_sources(
            event INTEGER PRIMARY KEY, guides TEXT NOT NULL, skills TEXT NOT NULL)""")
        db.execute("INSERT INTO org_steer_sources VALUES(?,?,?)",
            (event,store.compact(sorted(inputs.guides)),store.compact(inputs.skills)))
    db.execute("UPDATE org_sessions SET due=min(due,?) WHERE id=? AND token=''",(now,task_id))
    return {"event_id":event,"task_id":task_id,"delivery":"queued"}


def _valid(db, now, events):
    if not events or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE name='org_steer_sources'").fetchone():
        return True
    from . import org_guides, org_skills
    for guides,skills in db.execute("""SELECT guides,skills FROM org_steer_sources
            WHERE event IN (SELECT value FROM json_each(?))""",(store.compact(events),)):
        if not org_guides.current(db,json.loads(guides),now) or not all(
                org_skills.current(db,actor,out) for actor,out in json.loads(skills)):
            return False
    return True


def sources(db, now, job, inputs):
    events=[r[0] for r in db.execute("""SELECT event FROM org_steers WHERE job=?
        AND state IN ('sending','accepted','unconfirmed')""",(job["id"],))]
    return not inputs.filter(db,now,"event",events) and _valid(db,now,events)


def claim(db, job, now):
    """Called under the active session lease after observing a live provider turn."""
    row=db.execute("""SELECT s.*,e.member_id,e.body FROM org_steers s JOIN org_events e ON s.event=e.id
        WHERE s.job=? AND s.state IN ('queued','sending') ORDER BY s.event LIMIT 1""",(job["id"],)).fetchone()
    if not row:
        return
    actor=store.member(db,job["actor"])
    sender=row["member_id"]
    if (row["attempts"]>=3 or sender not in ("owner",actor["id"],actor["parent_id"]) or
            org_lineage.Inputs().filter(db,now,"event",[row["event"]]) or
            not _valid(db,now,[row["event"]])):
        db.execute("""UPDATE org_steers SET state=CASE WHEN state='sending' THEN 'unconfirmed'
                   ELSE 'cancelled' END WHERE event=?""",(row["event"],))
        return
    db.execute("UPDATE org_steers SET state='sending',attempts=attempts+1 WHERE event=?",(row["event"],))
    return dict(event=row["event"],key="direction-"+row["nonce"],text=_text(actor["id"],row),
                retry=row["state"]=="sending")


def _text(actor,row):
    sender=row["member_id"]
    source="Owner" if sender=="owner" else ("Lead" if sender==actor else "Manager")
    return f"{source} update {row['event']} for the current task.\n{row['body']}"


def expected(db,job):
    """Same stable text and order as the provider's descending item history."""
    return tuple(_text(job["actor"],row) for row in db.execute(
        """SELECT s.event,e.member_id,e.body FROM org_steers s JOIN org_events e ON e.id=s.event
           WHERE s.job=? AND s.state IN ('sending','accepted','unconfirmed') ORDER BY s.event DESC""",
        (job["id"],)))


def confirm(db, job, messages):
    """A matching provider-side user item proves delivery despite a lost POST receipt."""
    if not messages:
        return
    for row in list(db.execute("""SELECT s.event,e.member_id,e.body FROM org_steers s
            JOIN org_events e ON s.event=e.id WHERE s.job=? AND s.state IN ('sending','unconfirmed')""",
            (job["id"],))):
        if _text(job["actor"],row) in messages:
            db.execute("UPDATE org_steers SET state='accepted' WHERE event=?",(row["event"],))


def finish(db, job_id, cancelled):
    # Never post to an idle session. A transport timeout does not establish delivery.
    db.execute("""UPDATE org_steers SET state=CASE WHEN state='sending' THEN 'unconfirmed' ELSE ? END
               WHERE job=? AND state IN ('sending','queued')""",
               ("cancelled" if cancelled else "missed",job_id))
