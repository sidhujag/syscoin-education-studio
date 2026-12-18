"""One private opportunity to reconsider a plan. Calendar details stay in the reader."""

from . import org_lineage, org_store


def queue(db, actor, now):
    db.execute("""CREATE TABLE IF NOT EXISTS org_calendar_updates(
        actor TEXT PRIMARY KEY, observed INTEGER NOT NULL, woken INTEGER, shown INTEGER)""")
    db.execute("DELETE FROM org_calendar_updates WHERE observed<=?",(now-3600,))
    db.execute("""INSERT INTO org_calendar_updates(actor,observed) VALUES(?,?)
        ON CONFLICT(actor) DO UPDATE SET observed=excluded.observed,shown=NULL
        WHERE excluded.observed>observed""",(actor,now))
    # Keep ordinary pacing and budget. Avoid waking a whole team on one
    # cancellation. Follow up early only after a recent private conversation.
    if (org_store.settings(db)["enabled"] and db.execute("""SELECT 1 FROM org_members m
            JOIN org_calendar_updates u ON m.id=u.actor
            WHERE m.id=? AND m.active AND m.rank!='staff' AND (u.woken IS NULL OR u.woken<=?)
            AND EXISTS(SELECT 1 FROM org_events WHERE member_id='owner' AND kind='message'
                       AND peer_id=m.id AND created_at>?)""",(actor,now-900,now-org_store.DAY)).fetchone()):
        db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?",(now,actor))
        db.execute("UPDATE org_calendar_updates SET woken=? WHERE actor=?",(now,actor))


def pending(db, actor, now):
    return (db.execute("SELECT 1 FROM sqlite_master WHERE name='org_calendar_updates'").fetchone()
            and db.execute("""SELECT 1 FROM org_calendar_updates WHERE actor=?
                               AND shown IS NULL AND observed>?""",(actor,now-3600)).fetchone())


def offer(db, swarm, who, context, inputs, now):
    from . import org_personal
    if not getattr(swarm,"org_calendar",None):
        return ""
    if inputs.personal_scope:
        value=org_lineage.private_calendar(db,swarm,who,now)
        inputs.calendar_current=lambda db,at: org_lineage.private_calendar(db,swarm,who,at)==value
        if value is not None:
            context["calendar"]=value
            return org_lineage.CALENDAR_GUIDE
        return ""
    if (not pending(db,who["id"],now) or not org_personal._private(db,who,context)
            or any(context.get(k) for k in ("messages","open_checks","owner_followups",
                    "team_check","coaching_request","voice_request","voice_followup"))
            or any(room.get("posts") for room in context.get("group_chats",()))):
        return ""
    # Supply the change only, never the rest of the private calendar,
    # account details or owner-only tools on a background turn.
    def changes(db,at):
        calendar=org_lineage.private_calendar(db,swarm,who,at)
        return (calendar or {}).get("recent_changes",[])
    if recent:=changes(db,now):
        context["calendar_changes"]=recent
        inputs.calendar_current=lambda db,at: changes(db,at)==recent
        return org_lineage.CHANGE_GUIDE
    return ""


def acknowledge(db,actor,now,context):
    if ((context.get("calendar_changes") or context.get("calendar",{}).get("recent_changes"))
            and pending(db,actor,now)):
        db.execute("UPDATE org_calendar_updates SET shown=? WHERE actor=?",(now,actor))
