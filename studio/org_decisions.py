"""Read historical owner decision receipts and send an explicit private owner direction."""

from . import org_store as store


SCHEMA = """
CREATE TABLE IF NOT EXISTS org_decision_policy(
 id INTEGER PRIMARY KEY CHECK(id=1), enabled INTEGER NOT NULL, revision BIGINT NOT NULL
);
CREATE TABLE IF NOT EXISTS org_decision_queue(
 event_id BIGINT PRIMARY KEY REFERENCES org_events(id),
 queued_at BIGINT NOT NULL, action TEXT, answer_id BIGINT UNIQUE REFERENCES org_events(id),
 retry_at BIGINT NOT NULL DEFAULT 0
);
"""

def _available(db,now,row,*,answered=False):
    work = row["work_id"]
    if work and not db.execute("""SELECT 1 FROM org_work w WHERE id=%s AND member_id=%s
            AND NOT EXISTS (SELECT 1 FROM org_simulated_work WHERE id=w.id)
            AND (%s OR NOT EXISTS (SELECT 1 FROM org_work n WHERE n.root=w.root AND n.version>w.version))""",
            (work,row["member_id"],answered)).fetchone():
        return False
    return True


_QUESTION_META = """m.active,(e.id IN (SELECT id FROM org_simulated_events))::int AS simulated,
           q.action,q.queued_at,q.retry_at,q.answer_id"""
_QUESTION_FROM = """
    FROM org_events e LEFT JOIN org_members m ON m.id=e.member_id
    LEFT JOIN org_decision_queue q ON e.id=q.event_id
    LEFT JOIN org_events a ON a.id=q.answer_id
    WHERE e.attention=1"""
_QUESTIONS = "SELECT e.*,"+_QUESTION_META+",a.body AS escalation,a.created_at AS escalated_at"+_QUESTION_FROM
# Numeric waits need the same current work/source authorization and clocks,
# never the private question or recommendation text.
_QUESTION_METRICS = "SELECT e.id,e.member_id,e.work_id,e.created_at,e.resolved_at,"+_QUESTION_META+",a.created_at AS escalated_at"+_QUESTION_FROM
def _routed(db,now,ident=None,*,history=False,member=None,aggregate=False):
    """Each queue row is one owner clock. Coordinator processing time is not owner wait."""
    where=(" AND (e.resolved_at IS NULL OR e.resolved_at>%s)" if history else " AND e.resolved_at IS NULL")
    params=(now-30*store.DAY,) if history else ()
    if ident is not None:
        where+=" AND e.id=%s"
        params+=ident,
    if member is not None:
        where+=" AND e.member_id=%s"
        params+=member,
    projection = _QUESTION_METRICS if aggregate else _QUESTIONS
    rows=db.execute(projection+""" AND e.kind IN ('delegate','owner')
        AND ((q.action='direct' AND e.kind='owner' AND q.answer_id IS NULL)
          OR (q.action='escalate' AND a.member_id IN (SELECT id FROM org_members WHERE rank='coordinator') AND a.kind='decision'
              AND a.reply_to=e.id AND (a.peer_id IS NULL OR a.peer_id='owner')
              AND a.id NOT IN (SELECT id FROM org_simulated_events)
              AND (a.work_id IS NULL OR a.work_id=e.work_id)))"""+where+
        " ORDER BY coalesce(e.resolved_at,a.created_at,e.created_at) DESC,coalesce(a.id,e.id) DESC",params)
    for row in rows:
        if not row["simulated"]:
            yield row


def _bulk_stable(db, rows):
    # Borrowed read scopes can inherit READ COMMITTED. Only a pinned read
    # snapshot can share the existing row-level authority checks safely.
    return (not db.write and any(row["work_id"] for row in rows)
            and db.execute("SHOW transaction_isolation").fetchone()[0]
            in ("repeatable read", "serializable"))


def _visible(db,now,rows,replies,*,work_versions=None):
    """Recheck linked work and votes at read time; batch stable owner reads."""
    if not rows:
        return set()
    visible=set()
    linked=[]
    for row in rows:
        key,answer=row["id"],row["answer_id"]
        if not row["active"]:
            continue
        if work_versions is None:
            # Preserve the repeated current checks for an exact question or
            # any writer / nonstable reader, including owner_answer.
            if row["work_id"] and not _available(db,now,row,answered=key in replies):
                continue
        else:
            if row["work_id"]:
                linked.append((key,row["work_id"],row["member_id"],key in replies))
                continue
        visible.add(key)
    if linked:
        # The answered exception belongs to this exact question and actual
        # matching owner reply, not to the work ID or a closing timestamp.
        valid=db.execute("""WITH requests(question,work,actor,answered) AS (
            SELECT * FROM unnest(%s::bigint[],%s::bigint[],%s::text[],%s::boolean[]))
            SELECT q.question,w.id,w.version FROM requests q JOIN org_work w ON w.id=q.work AND w.member_id=q.actor
            WHERE NOT EXISTS (SELECT 1 FROM org_simulated_work WHERE id=w.id)
              AND (q.answered OR NOT EXISTS (SELECT 1 FROM org_work n WHERE n.root=w.root AND n.version>w.version))""",
            tuple(list(values) for values in zip(*linked))).fetchall()
        current={question:version for question,work,version in valid}
        work_versions.update(current)
        visible.update(current)
    return visible


def _card(db,row,*,work_versions=None):
    work=row["work_id"]
    version=(db.execute("SELECT version FROM org_work WHERE id=%s",(work,)).fetchone()[0]
             if work_versions is None else work_versions[row["id"]]) if work else 0
    direct=row["action"]=="direct"
    return dict(category="Decision",id=row["id"],revision=row["id"] if direct else row["answer_id"],
                lead_id=row["member_id"],title=row["title"],question=row["body"],route=row["action"],
                recommendation=row["escalation"] or "",status="needs_decision",work_id=work or 0,
                work_version=version,updated_at=row["created_at"] if direct else row["escalated_at"])


def owner_requests(db,now,ident=None,*,member=None):
    """Return actionable questions even while stopped. A read never resolves a decision."""
    rows=list(_routed(db,now,ident,member=member))
    versions={} if ident is None and _bulk_stable(db,rows) else None
    visible=_visible(db,now,rows,{},work_versions=versions)
    for row in rows:
        if row["id"] in visible:
            yield _card(db,row,work_versions=versions)


def owner_board(db,now,*,aggregate=False):
    """Report open waits and recent outcomes. Only a matching owner direction proves an answer."""
    cards,history=[],[]
    opened=answered=total=superseded=unavailable=0
    oldest=None
    # The owner reply and closing timestamp are committed together. Closing a
    # task, replacing work or changing staff cannot manufacture an answer.
    replies={r[0]:r[1] for r in db.execute("""SELECT e.id,d.id FROM org_events d
        JOIN org_events e ON e.id=d.reply_to JOIN org_decision_queue q ON q.event_id=e.id
        WHERE d.member_id='owner' AND d.kind='decision' AND d.peer_id=e.member_id
          AND d.created_at=e.resolved_at AND d.created_at>%s AND d.id>coalesce(q.answer_id,e.id)
          AND d.work_id IS NOT DISTINCT FROM e.work_id AND d.body!='' AND d.id NOT IN (SELECT id FROM org_simulated_events)""",
        (now-30*store.DAY,))}
    rows=list(_routed(db,now,history=True,aggregate=aggregate))
    versions={} if _bulk_stable(db,rows) else None
    visible=_visible(db,now,rows,replies,work_versions=versions)
    for row in rows:
        key,closed=row["id"],row["resolved_at"]
        start=row["created_at"] if row["action"]=="direct" else row["escalated_at"]
        if closed is not None and key not in replies and row["active"]:
            status="superseded"
            superseded+=1
        elif key not in visible or (closed is not None and closed<start):
            status="unavailable"
            unavailable+=1
        elif closed is None:
            opened+=1
            oldest=start if oldest is None else min(oldest,start)
            if not aggregate:
                cards.append(_card(db,row,work_versions=versions))
            continue
        else:
            status="answered"
            answered+=1
            total+=closed-start
        if not aggregate and len(history)<20:
            item=dict(id=key,status=status)
            if status=="answered":
                item.update(lead_id=row["member_id"],title=row["title"],route=row["action"],
                            requested_at=start,answered_at=closed,wait_seconds=closed-start)
            history.append(item)
    summary=dict(open=opened,oldest_at=oldest,answered_30d=answered,
                 mean_seconds_30d=(total+answered//2)//answered if answered else None,
                 superseded_30d=superseded,unavailable=unavailable)
    if not aggregate:
        summary["history"]=history
    return cards,summary


def wait_summary(db,now):
    """Numeric oversight only. No member IDs, questions, answers or work references."""
    _,s=owner_board(db,now,aggregate=True)
    start=s.pop("oldest_at")
    return dict(s,oldest_seconds=max(0,now-start) if start is not None else None)


def owner_answer(db, now, data):
    """Send a private direction only. A message never changes a grant or releases work."""
    ident=store.integer(data.get("event_id"),1,2**63-1,"question")
    revision=store.integer(data.get("revision"),1,2**63-1,"recommendation")
    work=store.integer(data.get("work_id"),0,2**63-1,"work")
    version=store.integer(data.get("work_version"),0,2**63-1,"work revision")
    item=next(owner_requests(db,now,ident),None)
    if (not item or now<item["updated_at"] or item["revision"]!=revision or item["work_id"]!=work or item["work_version"]!=version
            or item["lead_id"]!=data.get("member_id")):
        raise store.Conflict("This decision has changed. Check the current question.")
    body=store.clean(data.get("body"),1200,"decision")
    actor=item["lead_id"]
    db.execute("UPDATE org_events SET resolved_at=%s WHERE id=%s",(now,ident))
    # The owner can see the original question alongside the answer in the
    # requester's private chat. Reading this thread never closes a decision.
    db.execute("INSERT INTO org_chat_log(event_id,thread) VALUES(%s,%s) ON CONFLICT(event_id) DO NOTHING",(ident,"dm:"+actor))
    answer=store.event(db,now,"owner","decision","Owner decision",body,peer=actor,notify=True,
                       work_id=work or None,reply_to=ident)
    return dict(event_id=answer,question_id=ident,member_id=actor)
