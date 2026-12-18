"""One optional, private follow-up. Only timing markers live in the team database."""

from dataclasses import dataclass
from datetime import datetime, timezone

from . import org_brain, org_chat, org_lineage, org_store


def queue(db, actor, now, *, started_epoch=None):
    # A calendar change is not a new assignment. Never advance an agenda or
    # move a scheduled review, even temporarily. Stop/Start retires old wakes.
    db.execute("""CREATE TABLE IF NOT EXISTS org_calendar_updates(
        actor TEXT PRIMARY KEY, observed INTEGER NOT NULL, epoch INTEGER NOT NULL,
        woken INTEGER, shown INTEGER)""")
    # Delayed reviews can be much newer than the event. Keep the cooldown.
    db.execute("""DELETE FROM org_calendar_updates WHERE observed<=?
                  AND (woken IS NULL OR woken<=?)""",(now-3600,now-900))
    ctl=org_store.settings(db)
    epoch=ctl["epoch"] if ctl["enabled"] and started_epoch in (None,ctl["epoch"]) else -1
    # Moving the cutoff retires old notices on Stop and Start, even when a
    # newer cancellation occurs in the same mailbox before the next turn.
    db.execute("""INSERT INTO org_calendar_updates(actor,observed,epoch) VALUES(?,?,?)
        ON CONFLICT(actor) DO UPDATE SET
           shown=CASE WHEN epoch<>excluded.epoch THEN observed ELSE shown END,
           observed=excluded.observed,epoch=excluded.epoch
        WHERE excluded.observed>observed""",(actor,now,epoch))


def offer(db, swarm, who, context, inputs, now):
    if not inputs.personal_scope or not getattr(swarm,"org_calendar",None):
        return ""
    value=org_lineage.private_calendar(db,swarm,who,now)
    inputs.calendar_current=lambda db,at: org_lineage.private_calendar(db,swarm,who,at)==value
    if value is None:
        return ""
    context["calendar"]=value
    return org_lineage.CALENDAR_GUIDE


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calendar_updates'").fetchone()


def acknowledge(db, actor, now, context):
    if context.get("calendar",{}).get("recent_changes") and _installed(db):
        db.execute("UPDATE org_calendar_updates SET shown=observed WHERE actor=? AND observed<=?",(actor,now))


def _changes(db, swarm, who, now, since):
    from . import cloud_calendar
    value=org_lineage.private_calendar(db,swarm,who,now)
    if not value or value.get("state")!="checked":
        return []
    return [change for change in value.get("recent_changes",())
            if not since or change.get("observed") and cloud_calendar._time(change["observed"])>since]


def _conversation(db,actor,now):
    # Only this guest's recent owner conversation helps evaluate a commitment.
    items=org_chat.history(db,now,"dm:"+actor)["items"]
    # The owner can still see private exchanges and service receipts in chat.
    # Reapply the worker's event filter before taking the six recent messages.
    if items and (exclude:=org_chat.replay_filter(db)):
        ids=org_store.compact([m["id"] for m in items])
        allowed={r[0] for r in db.execute(f"""SELECT e.id FROM org_events e
            WHERE e.id IN (SELECT value FROM json_each(?)) {exclude}""",(ids,))}
        items=[m for m in items if m["id"] in allowed]
    return [dict(id=m["id"],sender=m["member_id"],body=m["body"][:900],created_at=m["created_at"])
            for m in items if m["kind"] in ("message","progress","owner_update")
            and not m.get("held") and not m["simulated"] and m["created_at"]>now-org_store.DAY][-6:]


def candidate(db, swarm, now, ctl, unavailable):
    if not getattr(swarm,"org_calendar",None) or not _installed(db):
        return
    rows=db.execute(f"""SELECT u.actor,u.observed,u.shown FROM org_calendar_updates u
        JOIN org_members m ON m.id=u.actor AND m.active AND m.rank!='staff'
        WHERE u.epoch=? AND u.observed>? AND u.observed<=? AND u.observed>coalesce(u.shown,0)
        AND (u.woken IS NULL OR u.woken<=?)
        AND NOT EXISTS(SELECT 1 FROM org_reading WHERE member_id=u.actor)
        AND NOT EXISTS(SELECT 1 FROM org_events WHERE peer_id=u.actor AND unread)
        AND EXISTS(SELECT 1 FROM org_events e WHERE e.member_id='owner' AND e.kind='message'
                   AND e.peer_id=u.actor AND e.created_at>? AND e.created_at<=u.observed
                   {org_chat.replay_filter(db)})
        ORDER BY u.observed,u.actor""",(ctl["epoch"],now-3600,now,now-900,now-org_store.DAY))
    for actor, observed, since in rows:
        if actor in unavailable or not org_chat.owner_update_available(db,now,actor):
            continue
        who=org_store.member(db,actor)
        changes=_changes(db,swarm,who,now,since)
        if not changes:
            # Restored, replaced, no longer verified or the reader is stale.
            db.execute("UPDATE org_calendar_updates SET shown=observed WHERE actor=?",(actor,))
            continue
        return Review(actor,observed,since,changes,_conversation(db,actor,now))


@dataclass(frozen=True)
class Review:
    actor: str
    observed: int
    since: int | None
    changes: list
    history: list

    def current(self,db,swarm,who,now):
        return (self.observed<=now<self.observed+3600 and who["rank"]!="staff"
                and _changes(db,swarm,who,now,self.since)==self.changes
                and _conversation(db,self.actor,now)==self.history)

    def claim(self,db,swarm,actor,now,key):
        # Consume only at the actual send boundary. A later receipt cannot
        # acknowledge another change observed while this reply was in flight.
        if actor!=self.actor or not org_chat.owner_update_available(db,now,actor):
            return False
        return db.execute("""UPDATE org_calendar_updates SET woken=?,shown=observed
            WHERE actor=? AND observed=? AND observed>coalesce(shown,0)""",
            (now,actor,self.observed)).rowcount==1

    def request(self,who,now):
        context=dict(at=datetime.fromtimestamp(now,timezone.utc).isoformat(),
                     you={k:who[k] for k in ("id","name","role","rank","region")},
                     direct_history=self.history,calendar_changes=self.changes,messages=[])
        text={"type":"string"}
        schema=org_brain._object(messages={"type":"array","items":org_brain._object(to=text,subject=text,body=text)})
        instructions=org_lineage.CHANGE_GUIDE+"""
Review only how these changes affect commitments in your recent owner conversation.
Return messages=[] for silence, or one short factual update with to="owner", subject and body.
Nothing else can be sent or changed on this review. Do not promise a new action or repeat a notice."""
        return context,schema,instructions

    def finish(self,db,who,context,now,result):
        for mail in result["messages"]:
            if mail["to"]=="owner" and mail["body"].strip():
                org_chat.owner_update(db,now,who,context,mail,None)
                break
