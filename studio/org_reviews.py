"""Recurring reviews, verified growth and single-assignment support for hosted teams.

The review clock is independent of a member's ordinary work. Completion requires
a separate decision against each direct report's current evidence. A missed
review never counts as a negative review of the person waiting for feedback.
"""
from hashlib import sha256

from . import org_brain as brain, org_growth, org_store as store

INTERVAL=2*store.DAY
BATCH=6


def install(db):
    for ddl in (
        """CREATE TABLE IF NOT EXISTS org_review_cycles(
           manager TEXT PRIMARY KEY, due INTEGER NOT NULL, escalated INTEGER NOT NULL DEFAULT 0,
           cursor TEXT NOT NULL DEFAULT '')""",
        """CREATE TABLE IF NOT EXISTS org_assessments(
           id INTEGER PRIMARY KEY,manager TEXT NOT NULL,actor TEXT NOT NULL,due INTEGER NOT NULL,
           turn INTEGER NOT NULL REFERENCES org_turns(id),at INTEGER NOT NULL,evidence TEXT NOT NULL,
           outcome TEXT NOT NULL,reason TEXT NOT NULL,UNIQUE(manager,actor,due))""",
        """CREATE TABLE IF NOT EXISTS org_advances(
           id INTEGER PRIMARY KEY,actor TEXT NOT NULL, reviewer TEXT NOT NULL,at INTEGER NOT NULL,
           level INTEGER NOT NULL, milestone INTEGER UNIQUE REFERENCES org_milestones(id), reason TEXT NOT NULL,
           UNIQUE(actor,level))""",
        "CREATE INDEX IF NOT EXISTS org_review_recency ON org_assessments(manager,at)"):
        db.execute(ddl)


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_assessments'").fetchone()


def defer(db,actor,now,retry):
    """A failed send can postpone a review without erasing the missed deadline."""
    if installed(db):
        db.execute("""INSERT OR IGNORE INTO org_review_cycles(manager,due)
            SELECT id,review_at FROM org_minds WHERE id=? AND review_at BETWEEN 1 AND ?""",(actor,now))
    db.execute("""UPDATE org_minds SET next_at=?,
        review_at=CASE WHEN review_at BETWEEN 1 AND ? THEN ? ELSE review_at END WHERE id=?""",
        (retry,now,retry,actor))


def level(db,actor):
    if not installed(db):
        return 0
    return db.execute("SELECT coalesce(max(level),0) FROM org_advances WHERE actor=?",(actor,)).fetchone()[0]


def _proof(db,actor,now=None,proof=None):
    """An award must still have a current source at assessment and commit."""
    from . import org_quality, org_sessions, org_lineage
    for item in db.execute("""SELECT id,kind,reference,created_at FROM org_milestones WHERE member_id=?
            AND kind IN ('accepted','repair','review','verified','owner_accept')
            AND (? IS NULL OR id=?) AND NOT EXISTS
            (SELECT 1 FROM org_advances a WHERE a.milestone=org_milestones.id)
            ORDER BY id DESC""",(actor,proof,proof)):
        if item["kind"]=="verified":
            if not org_quality.installed(db):
                continue
            result=db.execute(f"""SELECT * FROM org_sessions WHERE actor=? AND id=? AND note IS NOT NULL
                AND state='completed' AND cancel=0 AND {org_sessions._VISIBLE} AND EXISTS
                (SELECT 1 FROM org_quality WHERE job=org_sessions.id AND status='met' AND reviewer!=?)""",
                (actor,item["reference"],actor)).fetchone()
            if (not result or not org_sessions.sources_current(db,result,now or item["created_at"],
                                                               org_lineage.Inputs())):
                continue
        return item["id"]


def _advance(db,who,reviewer,now,proof,reason):
    if who["id"]==reviewer or db.execute("SELECT 1 FROM org_reading WHERE member_id=?",(who["id"],)).fetchone():
        return False
    floor=level(db,who["id"])
    if proof:
        if not _proof(db,who["id"],now,proof):
            return False
        grade=min(len(org_growth.LEVELS)-1,max(floor,org_growth.baseline(db,who)[0])+1)
    else:
        grade=2  # An expressly commissioned specialist, never inferred from a title.
    if grade<=floor:
        return False
    return bool(db.execute("""INSERT OR IGNORE INTO org_advances
        (actor,reviewer,at,level,milestone,reason) VALUES(?,?,?,?,?,?)""",
        (who["id"],reviewer,now,grade,proof,reason)).rowcount)


def expert(db,manager,hire,now,reason):
    if not _advance(db,store.member(db,hire),manager,now,None,reason):
        raise ValueError("Choose an eligible specialist.")


def owner_accept(db, job, now):
    """Only a tested, owner-accepted Studio improvement can advance Aster this way."""
    if not installed(db):
        return
    authors=[job["engineer_id"]]
    if db.execute("SELECT 1 FROM org_improve_jobs WHERE case_id=?",(job["case_id"],)).fetchone():
        authors.append("coordinator")
    for actor in authors:
        reason="Owner accepted a tested patch for case #"+str(job["case_id"])+"."
        org_growth._record(db,now,actor,"owner_accept",job["head"],"Tested change accepted",reason)
        if actor=="coordinator":
            proof=db.execute("""SELECT id FROM org_milestones WHERE member_id=? AND kind='owner_accept'
                AND reference=?""",(actor,job["head"])).fetchone()
            _advance(db,store.member(db,actor),"owner",now,proof[0],reason)


def _reports(db,manager,due,cursor=""):
    return [r[0] for r in db.execute("""SELECT m.id FROM org_members m
        WHERE m.active AND m.parent_id=? AND NOT EXISTS(
          SELECT 1 FROM org_assessments a WHERE a.manager=? AND a.actor=m.id AND a.due=?)
          ORDER BY m.id<=?,m.id""",(manager,manager,due,cursor))]


def _evidence(db,actor,now=None):
    row=db.execute("""SELECT m.id,m.parent_id,m.name,m.role,b.turns,b.last_at,
            (SELECT max(id) FROM org_work WHERE member_id=m.id) AS recent_work
            FROM org_members m JOIN org_minds b ON b.id=m.id WHERE m.id=? AND m.active""",(actor,)).fetchone()
    if not row:
        return
    data=dict(row)
    if data["recent_work"]:
        data["delivery"]=dict(db.execute("SELECT version,kind,ok,created_at FROM org_work WHERE id=?",
                                         (data["recent_work"],)).fetchone())
    proof=data["milestone"]=_proof(db,actor,now)
    if proof:
        data["proof"]=dict(db.execute("SELECT kind,created_at,work_id,title FROM org_milestones WHERE id=?",
                                      (proof,)).fetchone())
    person=store.member(db,actor)
    if person["rank"]!="staff":
        cycle=db.execute("SELECT due FROM org_review_cycles WHERE manager=?",(actor,)).fetchone()
        last=db.execute("SELECT max(at) FROM org_assessments WHERE manager=?",(actor,)).fetchone()[0]
        total=db.execute("SELECT count(*) FROM org_members WHERE active AND parent_id=?",(actor,)).fetchone()[0]
        data["coverage"]=dict(reports=total,last_assessment=last,next_check=person["review_at"],
            still_open=len(_reports(db,actor,cycle[0])) if cycle else 0)
    data["level"]=org_growth.LEVELS[org_growth.baseline(db,person)[0]]
    data["receipt"]=sha256(store.compact(data).encode()).hexdigest()[:16]
    return data


def _exceptions(db,manager,now):
    """Roll up unfinished cycles even if an intermediate manager was absent."""
    rows=db.execute("""WITH RECURSIVE tree(id,root) AS (
        SELECT id,id FROM org_members WHERE active AND parent_id=? AND rank!='staff'
        UNION SELECT m.id,tree.root FROM org_members m JOIN tree ON m.parent_id=tree.id
        WHERE m.active AND m.rank!='staff')
        SELECT tree.id,tree.root,coalesce(c.due,b.review_at) AS due
        FROM tree JOIN org_minds b ON b.id=tree.id LEFT JOIN org_review_cycles c ON c.manager=tree.id
        WHERE coalesce(c.due,b.review_at) BETWEEN 1 AND ? ORDER BY due,c.due IS NULL,tree.id""",(manager,now))
    outstanding=[]
    for actor,root,due in rows:
        pending=_reports(db,actor,due)
        if pending:
            outstanding.append(dict(manager=actor,via=root,missing=len(pending),due=due))
    return outstanding


def attach(db,who,now,context,schema):
    """No management authority is inherited by attached helpers or staff."""
    if not installed(db) or who["rank"]=="staff":
        return ""
    actor=who["id"]
    text={"type":"string"}
    fields=schema["properties"]
    fields["management"]["properties"]["rank"]["enum"].append("expert")
    guide="""
Review your direct reports and check that managers reviewed theirs. Resolve overdue exceptions through
the reporting line. A check-in, replacement, hire or busy activity alone is not a successful review.
Use replace to retain a manager's team. Retire normally moves reports up. Sector leads and roles
needed to keep teams manageable get a successor. Wait for the staffing receipt before announcing
the result or messaging the new team. A fresh hire starts a new team. Use management.rank expert for a specialist when recurring work merits a higher
reasoning cost. Regular hires grow with experience. Explain the need and cost tradeoff in reason."""
    exceptions=_exceptions(db,actor,now)
    by_lead={}
    for gap in exceptions:
        by_lead[gap["via"]]=by_lead.get(gap["via"],0)+gap["missing"]
    context["review_exceptions"]={"total":len(exceptions),"by_lead":by_lead,"oldest":exceptions[:12]}
    if context.get("team_check"):
        guide+="""
Check team_check for blocked or quiet reports. Respect planned waits and existing work.
Resolve the specific need, continue the original discussion or give a relevant assignment when useful.
Branch counts summarize older needs below that lead. Check whether your leads have supported their teams.
Skip busywork and blanket status requests. A quiet period alone is not evidence of poor performance.
This is operational support, separate from a formal assessment."""
    if context["review_due"]:
        cycle=db.execute("SELECT due,cursor FROM org_review_cycles WHERE manager=?",(actor,)).fetchone()
        due=cycle[0] if cycle else who["review_at"]
        pending=_reports(db,actor,due,cycle[1] if cycle else "")
        context["review_cycle"]=dict(due=due,remaining=len(pending),reports=[
            _evidence(db,k,now) for k in pending[:BATCH]])
        if pending:
            fields["assessments"]={"type":"array","items":brain._object(
                member_id=text,receipt=text,outcome=brain._choice("continue","waiting","support","escalate","advance"),
                reason=text)}
            schema["required"].append("assessments")
            guide+="""
For each listed report in review_cycle, evaluate the available evidence. Include their exact id and
receipt, a specific reason and next step in at most 350 characters. Continue or waiting may be correct.
Use support for coaching, escalate for unresolved needs, and advance below xhigh only for demonstrated ability
with a new milestone. Don't penalize lack of opportunities or a participant choosing to disengage.
Omit a decision if evidence is missing. The review stays open. Never claim a promotion in advance."""
    return guide


def record(db,who,now,key,context,result,next_review):
    cycle=context.get("review_cycle")
    if not cycle:
        return next_review
    actor=who["id"]
    due=cycle["due"]
    db.execute("INSERT OR IGNORE INTO org_review_cycles(manager,due) VALUES(?,?)",(actor,due))
    candidates={r["id"]:r for r in cycle["reports"]}
    for choice in result.get("assessments",[])[:BATCH]:
        ident=choice["member_id"]
        data=candidates.pop(ident,None)
        if (not data or data["parent_id"]!=actor or choice["receipt"]!=data["receipt"]
                or data!=_evidence(db,ident,now)):
            continue
        try:
            reason=store.clean(choice["reason"],350,"review reasoning")
        except ValueError:
            continue
        outcome=choice["outcome"]
        if outcome=="advance":
            if not data["milestone"] or not _advance(db,store.member(db,ident),actor,now,data["milestone"],reason):
                continue
        saved=db.execute("""INSERT OR IGNORE INTO org_assessments
            (manager,actor,due,turn,at,evidence,outcome,reason) VALUES(?,?,?,?,?,?,?,?)""",
            (actor,ident,due,key,now,data["receipt"],outcome,reason))
        if saved.rowcount and outcome in ("support","advance","escalate"):
            target=who["parent_id"] if outcome=="escalate" else ident
            store.event(db,now,actor,"review",f"Review of {store.member(db,ident)['name']} · {outcome}",
                        reason,peer=target or actor,notify=bool(target))
    missing=_reports(db,actor,due)
    if not missing:
        db.execute("DELETE FROM org_review_cycles WHERE manager=?",(actor,))
        return now+INTERVAL
    if cycle["reports"]:
        db.execute("UPDATE org_review_cycles SET cursor=? WHERE manager=?",(cycle["reports"][-1]["id"],actor))
    if who["parent_id"] and db.execute("""UPDATE org_review_cycles SET escalated=1 WHERE manager=?
                    AND escalated=0 AND due<=?""",(actor,now-3600)).rowcount:
        store.event(db,now,actor,"review","Review needs follow-up",f"{len(missing)} assessments outstanding.",
                    peer=who["parent_id"],notify=True)
    # Keep the original due date for escalation, with bounded retries rather
    # than burning every turn on the same unreviewed page.
    return now+(300 if cycle["remaining"]>len(missing) else 3600)
