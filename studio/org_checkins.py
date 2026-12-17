"""Early operational support within the existing worker and its normal allowance.

Formal performance reviews still require individual evidence. An opportunity
to help is neither an assessment nor a message to the person being reviewed.
"""
from . import org_dispatch, org_reviews, org_store as store

HOUR = 3600
QUIET = 6 * HOUR
MAX_REPORTS = 6


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_checkins'").fetchone()


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_checkins(
        turn INTEGER PRIMARY KEY REFERENCES org_turns(id),
        manager TEXT NOT NULL, at INTEGER NOT NULL, extra INTEGER NOT NULL,
        reports TEXT NOT NULL DEFAULT '[]')""")
    db.execute("CREATE INDEX IF NOT EXISTS org_checkins_at ON org_checkins(at)")


def _occupied(db, now):
    from . import org_compute, org_sessions, org_runtime, org_spoken
    skip = org_dispatch.blocked(db).union(org_runtime._busy_engineers(db,now))
    skip.update(r[0] for r in db.execute("""SELECT member_id FROM org_turns
        WHERE status IN ('preparing','working') AND deadline>?""", (now,)))
    if org_sessions.policy(db):
        skip.update(r[0] for r in db.execute(f"SELECT actor FROM org_sessions WHERE state IN {org_sessions.OPEN}"))
    if org_compute.installed(db):
        skip.update(r[0] for r in db.execute("SELECT actor FROM org_compute WHERE state IN ('queued','running')"))
    if org_spoken.installed(db):
        skip.update(r[0] for r in db.execute("""SELECT actor FROM org_calls
            WHERE status IN ('opening','live') AND expires>?
            AND (channel!='Studio call' OR coalesce(last_ping,start)>=?)""",(now,now-120)))
    return skip


def _needs(db, now, manager=None):
    """Select operational facts, never message bodies, private goals or calendar text."""
    from .cloud_view import _SHARED_EVENT
    from . import org_replies
    occupied = _occupied(db,now)
    seen = {}
    if _installed(db):
        seen = {(lead,member):at for lead,member,at in db.execute("""
            SELECT manager,j.value,max(c.at) FROM org_checkins c,json_each(c.reports) j
            WHERE c.at>? GROUP BY manager,j.value""",(now-QUIET,))}
    waiting = {}
    for r in org_replies.pending(db,now,include_waiting=True):
        if r["room"]:
            stamp = db.execute("SELECT created_at FROM org_events WHERE id=?",(r["event"],)).fetchone()[0]
            if stamp<=now-HOUR:
                waiting[r["actor"]] = min(stamp,waiting.get(r["actor"],now))
    # A status can be blocked even when only the manager is allowed to
    # change the board. Prefer that project to the four most recent cards.
    people = db.execute(f"""SELECT m.id,m.parent_id,m.rank,b.next_at,
          coalesce(b.last_at,m.created_at) AS last,
          (SELECT e.id FROM org_events e WHERE e.member_id=m.id AND {_SHARED_EVENT}
           ORDER BY e.id DESC LIMIT 1) AS signal
        FROM org_members m JOIN org_minds b ON b.id=m.id
        WHERE m.active AND m.parent_id IS NOT NULL AND (:manager IS NULL OR m.parent_id=:manager)
          AND NOT EXISTS (SELECT 1 FROM org_reading z WHERE z.member_id=m.id)
          AND b.next_at<253402300799""",{"manager":manager})
    by_manager = {}
    for person in people:
        actor, lead = person["id"], person["parent_id"]
        if actor in occupied:
            continue
        last = person["last"]
        signal = db.execute("SELECT kind,created_at FROM org_events WHERE id=?",(person["signal"],)).fetchone()
        project = db.execute("""SELECT id,status,updated_at FROM org_projects p
            WHERE lead_id=? AND manager_id=? AND status IN ('proposed','active','blocked')
            AND NOT EXISTS (SELECT 1 FROM org_briefs_workflow WHERE project_id=p.id)
            AND NOT EXISTS (SELECT 1 FROM org_project_updates u JOIN org_brief_links l
                 ON l.family='update' AND l.ref=u.id WHERE u.project_id=p.id)
            ORDER BY status='blocked' DESC,updated_at DESC,id DESC LIMIT 1""",(actor,lead)).fetchone()
        since = last
        if actor in waiting:
            reason = "outstanding group reply"
            since = waiting[actor]
        elif signal and signal[0]=="blocked" and signal[1]>=last and signal[1]<=now-HOUR:
            reason = "reported a blocker"
            since = signal[1]
        elif project and project["status"]=="blocked" and project["updated_at"]<=now-HOUR:
            reason = "blocked project"
            since = project["updated_at"]
        elif last<=now-QUIET:
            reason = "quiet assignment" if project else "no recent turn"
        else:
            continue
        if seen.get((lead,actor),-1)>=since:
            continue
        item = dict(member_id=actor,reason=reason,since=since,next_at=person["next_at"])
        if project:
            item["project_id"] = project["id"]
        by_manager.setdefault(lead,[]).append(item)
    for rows in by_manager.values():
        rows.sort(key=lambda r:(r["reason"]=="no recent turn",r["since"],r["member_id"]))
    return by_manager


def prepare(db, who, now):
    if who["rank"]=="staff" or not org_reviews.installed(db):
        return []
    return _needs(db,now,who["id"]).get(who["id"],[])[:MAX_REPORTS]


def candidate(db, now, ctl, used):
    """Use spare capacity only. No review sweep of the whole roster."""
    if (not org_reviews.installed(db) or ctl["reserve"] or ctl["failures"]
            or used+2>=ctl["budget"] or ctl["budget"]<40):
        return
    if _installed(db):
        count,last = db.execute("""SELECT count(*),max(at) FROM org_checkins
            WHERE extra AND at>?""",(now-store.DAY,)).fetchone()
        if count>=ctl["budget"]//40 or last and last>now-300:
            return
    if not db.execute("""SELECT 1 FROM org_minds WHERE last_at<=? LIMIT 1""",(now-HOUR,)).fetchone():
        return
    occupied = _occupied(db,now)
    choices = []
    for lead,rows in _needs(db,now).items():
        if lead in occupied:
            continue
        manager = store.member(db,lead)
        if (manager["next_at"]<=now+300 or manager["last_at"] is None
                or 0<manager["review_at"]<=now+300):
            continue
        # A quiet branch alone merits a coordinator overview, not a
        # separate paid check by every manager with sleeping staff.
        if rows[0]["reason"]=="no recent turn" and manager["rank"]!="coordinator":
            continue
        if db.execute("""SELECT 1 FROM org_turns WHERE member_id=?
            AND status IN ('failed','expired','interrupted') AND started_at>=?""",
            (lead,manager["last_at"])).fetchone():
            continue
        choices.append((rows[0]["reason"]=="no recent turn",rows[0]["since"],lead))
    return min(choices)[2] if choices else None


def reserve(db, now, turn, actor):
    _install(db)
    db.execute("INSERT INTO org_checkins(turn,manager,at,extra) VALUES(?,?,?,1)",(turn,actor,now))


def early(db, turn):
    return bool(_installed(db) and db.execute(
        "SELECT 1 FROM org_checkins WHERE turn=? AND extra",(turn,)).fetchone())


def current(db, now, actor, context):
    offered = context.get("team_check",[])
    if not offered:
        return False
    pending = _needs(db,now,actor).get(actor,())
    return any(row in pending for row in offered)


def record(db, now, turn, actor, context):
    if not context.get("team_check"):
        return
    _install(db)
    reports = [r["member_id"] for r in context["team_check"]]
    db.execute("""INSERT INTO org_checkins(turn,manager,at,extra,reports) VALUES(?,?,?,0,?)
        ON CONFLICT(turn) DO UPDATE SET reports=excluded.reports,at=excluded.at""",
        (turn,actor,now,store.compact(reports)))
