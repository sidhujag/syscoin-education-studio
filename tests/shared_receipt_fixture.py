"""Explicit shared receipt fixtures, with no hosted writer or model workflow."""


def direct(db,now,ident):
    db.execute("INSERT INTO org_decision_queue(event_id,queued_at,action) VALUES(%s,%s,'direct')",(ident,now))


def queued(db,now,ident):
    """Seed a prior unanswered coordinator request, not a current operation."""
    changed=db.execute("""INSERT INTO org_decision_queue(event_id,queued_at) VALUES(%s,%s)
        ON CONFLICT(event_id) DO UPDATE SET queued_at=excluded.queued_at,action=NULL
        WHERE org_decision_queue.action='direct'""",(ident,now)).rowcount
    if changed!=1:
        raise AssertionError("Expected exactly one historical queue row.")


def recommendation(db,now,ident,body,*,action="escalate"):
    """Seed the exact historical event and route; no turn, policy or model choice."""
    from studio import org_roster, org_store as store
    row=db.execute("""SELECT e.* FROM org_events e JOIN org_decision_queue q ON q.event_id=e.id
        WHERE e.id=%s AND e.resolved_at IS NULL AND q.action IS NULL AND q.answer_id IS NULL""",(ident,)).fetchone()
    assert row and row["attention"] and row["kind"] in ("owner","delegate")
    assert action in ("resolve","escalate") and (row["kind"]!="owner" or action=="escalate")
    actor,coordinator=row["member_id"],org_roster.coordinator(db)
    peer=actor if action=="resolve" and actor!=coordinator else None
    if action=="resolve":
        db.execute("UPDATE org_events SET resolved_at=%s WHERE id=%s",(now,ident))
    prefix="Internal direction" if action=="resolve" else "For the owner"
    answer=store.event(db,now,coordinator,"handoff" if peer else "decision",
        f"{prefix} · {row['title']}"[:125],store.clean(body,1200,"team decision"),
        peer="owner" if action=="escalate" else peer,notify=bool(peer),reply_to=ident,
        work_id=row["work_id"] if action=="escalate" else None)
    changed=db.execute("UPDATE org_decision_queue SET action=%s,answer_id=%s WHERE event_id=%s",
        (action,answer,ident)).rowcount
    if changed!=1:
        raise AssertionError("Expected exactly one historical queue row.")
    return answer
