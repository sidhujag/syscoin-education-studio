"""Read-only resolution of controls and deliverables kept in the study design.

The study receipt binds the design. Recheck its dependencies on every read,
including before a replacement lead repeats the method. Never return a raw
owner report, a private deliverable or a participant's details to a member.
"""
from hashlib import sha256
import json
import re

from . import org_store as store


def _digest(data):
    return sha256(store.compact(data).encode()).hexdigest()


def _control(db, row, now, *, ancestors=True):
    # A pilot without its own control can establish an owner-reported baseline.
    # Its interpretation, votes and hypothesis are never carried forward.
    if (not row or row["source"]!="owner" or row["end"]>now or not row["started"]
            or row["contested"] or row["decision"]=="stop"
            or row["status"] not in ("inconclusive","kept","revised","stopped")):
        return
    data=json.loads(row["design"])
    if ancestors and (row["receipt"] or data.get("control_pin") or data.get("work_pin") or data.get("adoption")):
        # Standalone choices and new proposals must see the same state as a
        # cold report. During report construction the caller walks the graph.
        from . import org_learning
        if org_learning._report(db,now,row,org_learning._evidence(db,now),"coordinator")["withdrawn"]:
            return
    sample=db.execute("""SELECT sum(numerator),sum(denominator),sum(missing),
        CASE WHEN count(*)=count(cost_micros) THEN sum(cost_micros) END
        FROM org_study_samples WHERE study=?""",(row["id"],)).fetchone()
    if not sample[1] or sample[2]:
        return
    return dict(baseline_ref=f"study:{row['id']}",subject=data["subject"],metric=row["metric"],
                direction=data["direction"],baseline=dict(numerator=sample[0],denominator=sample[1]),
                cost_micros=sample[3],start=row["start"],end=row["end"])


def controls(db, now, actor):
    """Only offer an assigned or shared record. Keep report references private."""
    rows=db.execute("""SELECT * FROM org_studies WHERE source='owner' AND end<=?
        AND (lead=? OR author=? OR ?='coordinator' OR shared=1)
        AND status IN ('inconclusive','kept','revised','stopped')
        ORDER BY end DESC,id DESC LIMIT 12""",(now,actor,actor,actor))
    return [item for row in rows if (item:=_control(db,row,now))][:3]


def control_id(design):
    match=re.fullmatch(r"study:([1-9][0-9]{0,15})",design.get("baseline_ref",""))
    return int(match[1]) if match else None


def owner_pin(db, now, design, metric, *, actor=None, ancestors=True):
    reference=design.get("baseline_ref","")
    if not reference.startswith("study:"):
        return
    row=db.execute("SELECT * FROM org_studies WHERE id=?",(control_id(design),)).fetchone()
    found=_control(db,row,now,ancestors=ancestors)
    sample=design["baseline"]
    if (not found or (actor and not row["shared"] and actor not in (row["lead"],row["author"],"coordinator"))
            or found["subject"]!=design["subject"] or found["metric"]!=metric
            or found["direction"]!=design["direction"] or sample["missing"]
            or any(sample[k]!=v for k,v in found["baseline"].items())
            or any(sample.get(k,v)!=v for k,v in (("started_at",found["start"]),("ended_at",found["end"])))
            or design["baseline_cost_micros"] not in (None,found["cost_micros"])):
        raise store.Conflict("Use a completed owner control with matching subject, metric, dates and counts.")
    if actor:
        sample.update(started_at=found["start"],ended_at=found["end"])
        design["baseline_cost_micros"]=found["cost_micros"]
    rows=db.execute("SELECT * FROM org_study_samples WHERE study=? ORDER BY observed,ref",(row["id"],))
    return _digest([found,[tuple(r) for r in rows]])


def work_pin(db, now, artifact, *, actor=None):
    """Resolve the exact checked execution or independently accepted submission."""
    if not artifact.startswith(("project:","work:")):
        return
    match=re.fullmatch(r"(?:project:([1-9][0-9]{0,15})/)?work:([1-9][0-9]{0,15})/v:([1-9][0-9]{0,15})",artifact)
    if not match:
        raise store.Conflict("Use work:<id>/v:<version> with an optional project:<id>/ prefix.")
    project,ident,version=(int(v or 0) for v in match.groups())
    work=db.execute("""SELECT * FROM org_work w WHERE id=? AND version=? AND created_at<=?
        AND ok IS NOT 0 AND NOT EXISTS (SELECT 1 FROM org_work v WHERE v.root=w.root AND v.version>w.version)
        AND NOT EXISTS (SELECT 1 FROM org_work v JOIN org_simulated_work s ON s.id=v.id WHERE v.root=w.root)""",
        (ident,version,now)).fetchone()
    from . import org_lineage, org_projects
    checks=org_lineage.Inputs()
    if not work or checks.filter(db,now,"work",(r[0] for r in db.execute(
            "SELECT id FROM org_work WHERE root=?",(work["root"],)))):
        raise store.Conflict("The study deliverable is unavailable or superseded.")
    proof=[tuple(work)]
    if project:
        row=db.execute("""SELECT * FROM org_projects WHERE id=? AND work_id=? AND status='done'
            AND updated_at<=? AND manager_id!=?""",(project,ident,now,work["member_id"])).fetchone()
        if (not row or (actor and actor not in (work["member_id"],row["manager_id"],row["lead_id"],"coordinator"))
                or not org_projects.confirmed(db,project,ident) or not checks.projects(db,now,[row])):
            raise store.Conflict("Choose a current, independently accepted project submission.")
        approval=db.execute("""SELECT * FROM org_project_updates WHERE project_id=?
            AND kind!='reassign' ORDER BY id DESC LIMIT 1""",(project,)).fetchone()
        if (not approval or approval["status"]!="done" or approval["member_id"]!=approval["manager_id"]
                or approval["member_id"]==work["member_id"]):
            raise store.Conflict("The manager must sign off on the submitted revision.")
        proof.append(approval["id"])
        if work["kind"]=="storyboard":
            from . import org_storyboard
            info=org_storyboard._load(db,now,project,ident)[3]
            if info["issues"] or info["review"] not in ("manager","owner"):
                raise store.Conflict("A storyboard needs a current, cleared media review.")
            proof.extend([info["pin"],info["review_id"]])
    elif (work["kind"] not in ("program","chart") or work["ok"]!=1
            or (actor and actor!=work["member_id"])):
        raise store.Conflict("Use your own successful calculation or an accepted project submission.")
    return _digest([proof,sorted(checks.seen.items())])


def pin(db, now, actor, design, source, metric, evidence):
    if source=="simulation":
        return
    if source=="owner":
        design["control_pin"]=owner_pin(db,now,design,metric,actor=actor)
    else:
        before=evidence.get((design["baseline_subject"],metric),{})
        design["control_pin"]=before.get("id")
    # Reuse can only inherit the exact deliverable of a currently shared
    # adoption. A replacement researcher needs no access to its private body.
    design["work_pin"]=work_pin(db,now,design["artifact"],actor=None if design.get("adoption") else actor)


def current(db, now, row, design, evidence):
    try:
        if design.get("control_pin"):
            if row["source"]=="owner":
                control=owner_pin(db,now,design,row["metric"],ancestors=False)
            else:
                control=evidence.get((design["baseline_subject"],row["metric"]),{}).get("id")
            if control!=design["control_pin"]:
                return False
        if design.get("work_pin") and work_pin(db,now,design["artifact"])!=design["work_pin"]:
            return False
    except ValueError:
        return False
    return True
