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


def _projects(db):
    rows = db.execute("""SELECT id,lead_id,manager_id,status,created_at,updated_at
        FROM org_projects p WHERE status IN ('proposed','active','blocked')
        AND NOT EXISTS (SELECT 1 FROM org_briefs_workflow WHERE project_id=p.id)
        AND NOT EXISTS (SELECT 1 FROM org_brief_links WHERE family='work' AND ref=p.work_id)
        AND NOT EXISTS (SELECT 1 FROM org_project_updates u JOIN org_brief_links l
            ON l.family='update' AND l.ref=u.id WHERE u.project_id=p.id)
        ORDER BY status='blocked' DESC,updated_at,id""")
    result = {}
    for row in rows:
        result.setdefault((row["manager_id"],row["lead_id"]),[]).append(row)
    return result


def _need(person, now, assigned, waiting):
    last = person["last"]
    at = person["signal_at"]
    project = assigned[0] if assigned else None
    if waiting is not None:
        reason, since, project = "outstanding group reply", waiting, None
    elif project and project["status"]=="blocked" and project["updated_at"]<=now-HOUR:
        reason, since = "blocked project", project["updated_at"]
    elif person["signal"]=="blocked" and last<=at<=now-HOUR:
        # A later assignment is not evidence about the earlier blocker.
        # Don't guess if several projects were open at that point.
        prior = [p for p in assigned if p["created_at"]<=at]
        project = prior[0] if len(prior)==1 else None
        reason, since = "reported a blocker", at
    elif max(last,project["updated_at"] if project else 0)<=now-QUIET:
        reason = "quiet assignment" if project else "no recent turn"
        since = max(last,project["updated_at"] if project else 0)
    else:
        return
    item = dict(member_id=person["id"],reason=reason,since=since,next_at=person["next_at"])
    if project:
        item["project_id"] = project["id"]
    return item


def _needs(db, now, manager=None, *, occupied=None):
    """Select operational facts, never message bodies, private goals or calendar text."""
    from .cloud_view import _SHARED_EVENT
    from . import org_agenda, org_replies
    if occupied is None:
        occupied = _occupied(db,now)
    seen = {}
    if _installed(db):
        seen = {(lead,member):at for lead,member,at in db.execute("""
            SELECT manager,j.value,max(c.at) FROM org_checkins c,json_each(c.reports) j
            WHERE c.at>? GROUP BY manager,j.value""",(now-QUIET,))}
    waiting = {}
    for r in org_replies.pending(db,now,include_waiting=True):
        if r["room"] and r["asked_at"]<=now-HOUR:
            waiting[r["actor"]] = min(r["asked_at"],waiting.get(r["actor"],now))
    assignments = _projects(db)
    rows = db.execute(f"""WITH RECURSIVE branch(id) AS (
            SELECT id FROM org_members WHERE active AND parent_id=:manager
            UNION SELECT m.id FROM org_members m JOIN branch ON m.parent_id=branch.id WHERE m.active)
        SELECT m.id,m.parent_id,b.next_at,coalesce(b.last_at,m.created_at) AS last,
               s.kind AS signal,s.created_at AS signal_at
        FROM org_members m JOIN org_minds b ON b.id=m.id
        LEFT JOIN org_events s ON s.id=(SELECT e.id FROM org_events e
            WHERE e.member_id=m.id AND {_SHARED_EVENT} ORDER BY e.id DESC LIMIT 1)
        WHERE m.active AND m.parent_id IS NOT NULL AND (:manager IS NULL OR m.id IN branch)
          AND NOT EXISTS (SELECT 1 FROM org_reading z WHERE z.member_id=m.id)
          AND b.next_at<:stopped""",{"manager":manager,"stopped":org_agenda.STOPPED})
    people = {p["id"]:p for p in rows}
    direct, below = {}, {}
    for actor, person in people.items():
        if actor in occupied:
            continue
        lead = person["parent_id"]
        key = (lead,actor)
        item = _need(person,now,assignments.get(key,()),waiting.get(actor))
        if not item or seen.get(key,-1)>=item["since"]:
            continue
        direct[key] = item
        # Give the direct manager first opportunity. Older needs roll up
        # through the reporting line as counts, without names or work IDs.
        if item["since"] > now-QUIET:
            continue
        visited = set()
        while lead in people and lead not in visited:
            visited.add(lead)
            parent = people[lead]["parent_id"]
            if lead not in occupied and seen.get((parent,lead),-1)<item["since"]:
                counts = below.setdefault((parent,lead),dict(quiet=0,blocked=0,since=item["since"]))
                counts["quiet" if item["reason"] in ("quiet assignment","no recent turn") else "blocked"]+=1
                counts["since"]=min(counts["since"],item["since"])
            lead=parent
    for key, counts in below.items():
        person = people[key[1]]
        row = direct.setdefault(key,dict(member_id=key[1],reason="branch overview",
                                    since=counts["since"],next_at=person["next_at"]))
        row["branch"] = dict(quiet=counts["quiet"],blocked=counts["blocked"])
    by_manager = {}
    for (lead,actor),item in direct.items():
        by_manager.setdefault(lead,[]).append(item)
    for items in by_manager.values():
        items.sort(key=lambda r:(_overview(r),r["since"],r["member_id"]))
    return by_manager


def _overview(item):
    return item["reason"] in ("no recent turn","branch overview")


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
    for lead,rows in _needs(db,now,occupied=occupied).items():
        if lead in occupied:
            continue
        manager = store.member(db,lead)
        if (manager["next_at"]<=now+300 or manager["last_at"] is None
                or 0<manager["review_at"]<=now+300):
            continue
        # A quiet branch alone merits a coordinator overview, not a
        # separate paid check by every manager with sleeping staff.
        overview = _overview(rows[0])
        if overview and (manager["rank"]!="coordinator" or (_installed(db) and db.execute(
                "SELECT 1 FROM org_checkins WHERE manager=? AND extra AND at>?",
                (lead,now-QUIET)).fetchone())):
            continue
        if db.execute("""SELECT 1 FROM org_turns WHERE member_id=?
            AND status IN ('failed','expired','interrupted') AND started_at>=?""",
            (lead,manager["last_at"])).fetchone():
            continue
        choices.append((overview,rows[0]["since"],lead))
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
    return all(row in pending for row in offered)


def record(db, now, turn, actor, context):
    if not context.get("team_check"):
        return
    _install(db)
    reports = [r["member_id"] for r in context["team_check"]]
    db.execute("""INSERT INTO org_checkins(turn,manager,at,extra,reports) VALUES(?,?,?,0,?)
        ON CONFLICT(turn) DO UPDATE SET reports=excluded.reports,at=excluded.at""",
        (turn,actor,now,store.compact(reports)))
