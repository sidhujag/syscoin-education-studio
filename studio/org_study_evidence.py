"""Read-only resolution of controls and deliverables kept in the study design.

The study receipt binds the design. Recheck its dependencies on every read,
including before a replacement lead repeats the method. Never return a raw
owner report, a private deliverable or a participant's details to a member.
"""

from . import org_roster
from hashlib import sha256
import json
import re

from . import org_store as store, org_study_expenses


def _digest(data):
    return sha256(store.compact(data).encode()).hexdigest()


def _control(db, row, now, *, ancestors=True, audience=None):
    # A pilot without its own control can establish an owner-reported baseline.
    # Its interpretation, votes and hypothesis are never carried forward.
    if (not row or row["source"]!="owner" or row["end"]>now or not row["started"]
            or row["contested"] or row["decision"]=="stop"
            or row["status"] not in ("inconclusive","kept","revised","stopped")):
        return
    data=json.loads(row["design"])
    if audience and not audience(data):
        return
    if ancestors and (row["receipt"] or data.get("control_pin") or data.get("work_pin") or data.get("adoption")):
        # Standalone choices and new proposals must see the same state as a
        # cold report. During report construction the caller walks the graph.
        from . import org_learning
        if org_learning._report(db,now,row,org_learning._evidence(db,now),org_roster.coordinator(db))["withdrawn"]:
            return
    sample=db.execute("""SELECT sum(numerator),sum(denominator),sum(missing),
        CASE WHEN count(*)=count(cost_micros) THEN sum(cost_micros) END
        FROM org_study_samples WHERE study=%s""",(row["id"],)).fetchone()
    if not sample[1] or sample[2]:
        return
    delta,unsettled=org_study_expenses.adjustment(db,row["id"])
    if unsettled and data.get("budget_micros") is not None:
        return
    price=None if unsettled or sample[3] is None else int(sample[3]+delta)
    return dict(baseline_ref=f"study:{row['id']}",subject=data["subject"],metric=row["metric"],
                direction=data["direction"],baseline=dict(numerator=sample[0],denominator=sample[1]),
                cost_micros=price,start=row["start"],end=row["end"])


def controls(db, now, actor):
    """Only offer an assigned or shared record. Keep report references private."""
    from . import org_guides
    audience=org_guides.study_audience(db,actor)
    rows=db.execute("""SELECT * FROM org_studies WHERE source='owner' AND "end"<=%s
        AND (lead=%s OR author=%s OR %s=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator') OR shared=1)
        AND status IN ('inconclusive','kept','revised','stopped')
        ORDER BY "end" DESC,id DESC LIMIT 12""",(now,actor,actor,actor))
    return [item for row in rows if (item:=_control(db,row,now,audience=audience))][:3]


def control_id(design):
    match=re.fullmatch(r"study:([1-9][0-9]{0,15})",design.get("baseline_ref",""))
    return int(match[1]) if match else None


def owner_pin(db, now, design, metric, *, actor=None, ancestors=True):
    reference=design.get("baseline_ref","")
    if not reference.startswith("study:"):
        return
    row=db.execute("SELECT * FROM org_studies WHERE id=%s",(control_id(design),)).fetchone()
    from . import org_guides
    audience=org_guides.study_audience(db,actor) if actor else None
    found=_control(db,row,now,ancestors=ancestors,audience=audience)
    sample=design["baseline"]
    if (not found or (actor and not row["shared"] and actor not in (row["lead"],row["author"],org_roster.coordinator(db)))
            or found["subject"]!=design["subject"] or found["metric"]!=metric
            or found["direction"]!=design["direction"] or sample["missing"]
            or any(sample[k]!=v for k,v in found["baseline"].items())
            or any(sample.get(k,v)!=v for k,v in (("started_at",found["start"]),("ended_at",found["end"])))
            or design["baseline_cost_micros"] not in (None,found["cost_micros"])):
        raise store.Conflict("Use a completed owner control with matching subject, metric, dates and counts.")
    if actor:
        sample.update(started_at=found["start"],ended_at=found["end"])
        design["baseline_cost_micros"]=found["cost_micros"]
    rows=db.execute("SELECT * FROM org_study_samples WHERE study=%s ORDER BY observed,ref",(row["id"],))
    return _digest([found,[tuple(r) for r in rows]])


def work_pin(db, now, artifact, *, actor=None):
    """Resolve the exact checked execution or independently accepted submission."""
    if not artifact.startswith(("project:","work:")):
        return
    match=re.fullmatch(r"(?:project:([1-9][0-9]{0,15})/)?work:([1-9][0-9]{0,15})/v:([1-9][0-9]{0,15})",artifact)
    if not match:
        raise store.Conflict("Use work:<id>/v:<version> with an optional project:<id>/ prefix.")
    project,ident,version=(int(v or 0) for v in match.groups())
    from . import org_repairs
    work=db.execute(f"""SELECT * FROM org_work w WHERE id=%s AND version=%s AND created_at<=%s
        AND {org_repairs.supported_work(db)}
        AND ok IS DISTINCT FROM 0 AND NOT EXISTS (SELECT 1 FROM org_work v WHERE v.root=w.root AND v.version>w.version)
        AND NOT EXISTS (SELECT 1 FROM org_work v JOIN org_simulated_work s ON s.id=v.id WHERE v.root=w.root)""",
        (ident,version,now)).fetchone()
    from . import org_lineage, org_projects
    checks=org_lineage.Inputs()
    if not work or checks.filter(db,now,"work",(r[0] for r in db.execute(
            "SELECT id FROM org_work WHERE root=%s",(work["root"],)))):
        raise store.Conflict("The study deliverable is unavailable or superseded.")
    proof=[tuple(work)]
    if project:
        row=db.execute("""SELECT * FROM org_projects WHERE id=%s AND work_id=%s AND status='done'
            AND updated_at<=%s AND manager_id!=%s""",(project,ident,now,work["member_id"])).fetchone()
        if (not row or (actor and actor not in (work["member_id"],row["manager_id"],row["lead_id"],org_roster.coordinator(db)))
                or not org_projects.confirmed(db,project,ident) or not checks.projects(db,now,[row])):
            raise store.Conflict("Choose a current, independently accepted project submission.")
        approval=db.execute("""SELECT * FROM org_project_updates WHERE project_id=%s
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


_DEPLOYMENT=re.compile(r"deployment:([1-9][0-9]{0,15})/v:([a-f0-9]{64})")


def _deployment(db, now, case, actor=None):
    """Resolve a saved GitHub observation, never a label, URL, or release tag alone."""
    from . import cloud_github, cloud_pull, cloud_source, org_coding, org_engineering, org_grants
    if not cloud_pull.installed(db) or not org_grants.installed(db):
        return
    job=org_coding._latest(db,case)
    if not job or (actor and actor not in (org_roster.coordinator(db),job["lead"],job["engineer_id"])):
        return
    row=db.execute("""SELECT d.*,c.evidence,c.receipt,r.evidence AS tests,r.repo_digest FROM org_drafts d
        JOIN org_grant_claims c ON c.id=d.claim AND c.grant_id=d.grant_id AND c.revision=d.grant_revision
        JOIN org_engineering_receipts r ON r.id=%s
        WHERE d.job=%s AND d.head=%s AND d.state='merged' AND d.tries=0 AND d.number>0
        AND d.updated BETWEEN r.at AND %s AND c.action='draft_pr' AND c.outcome='succeeded'
        AND c.actor=%s AND c.target=%s""",(job["receipt_id"],job["id"],job["head"],now,
                                          job["engineer_id"],job["repo"])).fetchone()
    if (not row or row["evidence"]!=org_grants._digest(job["head"])
            or row["receipt"]!=org_grants._digest(f"pull-{row['number']}")):
        return
    repo=db.execute("SELECT * FROM org_repositories WHERE path='cloud' AND name=%s",(job["repo"],)).fetchone()
    if not repo or repo["identity"]!=row["repo_digest"] or not cloud_source.allowed(repo):
        return
    try:
        # summary verifies the exact job and case revision, current local checks,
        # pull binding, head and the merge → tag → deployment observation.
        summary=org_engineering.summary(db,case)
        if (not summary or not summary["current"] or summary["id"]!=job["receipt_id"]
                or summary["patch_sha256"]!=sha256(job["patch"].encode()).hexdigest()
                or summary["ci"]!="passed" or summary["merge"]!="merged"
                or summary["release"]!="included" or summary["deployment"]!="deployed"
                or summary["observed_at"]["deployment"]!=row["updated"]
                or not org_coding.verified_delivery(db,case,now,job_id=job["id"])):
            return
        data=json.loads(row["report"])
        policy=cloud_github.policy(job["repo"])
        if (not policy or row["scope"]!=cloud_github.fingerprint(job["repo"])
                or not all(cloud_github._SHA.fullmatch(data[k]) for k in ("head","merge","release"))
                or not cloud_github._ref(data["tag"]) or not policy.get("environment")
                or data["environment"]!=policy["environment"]
                or type(data["deployment"]) is not int or data["deployment"]<=0):
            return
        version=dict(repo=job["repo"],pull=row["number"],tag=data["tag"],release=data["release"],
                     environment=data["environment"],id=data["deployment"],observed_at=row["updated"])
        proof=_digest([case,row["binding"],row["scope"],summary["id"],row["tests"],summary["patch_sha256"],
                       summary["plan_sha256"],job["head"],data["merge"],version])
        return dict(artifact=f"deployment:{case}/v:{proof}",deployment=version)
    except (KeyError,ValueError,TypeError,AttributeError):
        return


def deployments(db, now, actor):
    """An optional, bounded choice for the engineer, case lead or coordinator."""
    from . import cloud_pull
    if not cloud_pull.installed(db):
        return []
    rows=db.execute("""SELECT j.case_id FROM org_drafts d JOIN org_coding j ON j.id=d.job
        WHERE d.state='merged' AND d.tries=0 AND (%s=(SELECT id FROM org_members WHERE active=1 AND rank='coordinator') OR %s IN (j.engineer_id,j.lead))
        AND NOT EXISTS (SELECT 1 FROM org_coding n WHERE n.case_id=j.case_id AND n.id>j.id)
        ORDER BY d.updated DESC,d.job DESC LIMIT 12""",(actor,actor))
    return [item for case, in rows if (item:=_deployment(db,now,case,actor))][:3]


def owner_details(db, report):
    """Summarize a current owner projection without copying raw references or submissions."""
    from . import org_conversation, org_meet_history
    def safe(text):
        return org_meet_history._safe(text) and not org_conversation.confidential(text)
    if report["simulated"] or report["withdrawn"] or report["decision"]=="stop":
        return {}
    detail={}
    if safe(report["method"]):
        detail["method"]=report["method"]
    if report["complete"] and report["meets_threshold"] is not None:
        detail.update(change_pp=report["change_pp"],meets_threshold=report["meets_threshold"])
    if not report["artifact_verified"]:
        return detail
    ref=report["artifact"]
    if report.get("deployment"):
        detail["deployment"]=report["deployment"]
    elif ref=="activity":
        detail["deliverable"]=dict(kind="Study aggregate")
        if safe(report["title"]):
            detail["deliverable"]["title"]=report["title"]
    elif db is not None:
        if report.get("guide_author"):
            from . import org_guides
            key,version=map(int,org_guides._TRIAL.fullmatch(ref).groups())
            source=db.execute("SELECT title FROM org_guides WHERE id=%s AND revision=%s",(key,version)).fetchone()
            source=source or org_guides._bases(db,key).get(key)
            kind="Reference guide"
        else:
            key,version=map(int,ref.rsplit("work:",1)[1].split("/v:"))
            source=db.execute("SELECT title FROM org_work WHERE id=%s AND version=%s",(key,version)).fetchone()
            kind="Accepted project" if ref.startswith("project:") else "Checked calculation"
        if source:
            detail["deliverable"]=dict(kind=kind,version=version)
            if safe(source["title"]):
                detail["deliverable"]["title"]=source["title"]
    return detail


def pin(db, now, actor, design, source, metric, evidence):
    if design["artifact"].startswith("deployment:"):
        match=_DEPLOYMENT.fullmatch(design["artifact"])
        prior=match and _deployment(db,now,int(match[1]),None if design.get("adoption") else actor)
        if (source=="simulation" or not prior or prior["artifact"]!=design["artifact"]
                or prior["deployment"]["observed_at"]>design["start"]):
            raise store.Conflict("Choose a verified deployment observed by the start of the study.")
        design["deployment"]=prior["deployment"]
        design["work_pin"]=match[2]
        design["deployment_author"]=db.execute("""SELECT engineer_id FROM org_coding WHERE case_id=%s
            ORDER BY id DESC LIMIT 1""",(int(match[1]),)).fetchone()[0]
    if source=="simulation":
        return
    if source=="owner":
        design["control_pin"]=owner_pin(db,now,design,metric,actor=actor)
    else:
        before=evidence.get((design["baseline_subject"],metric),{})
        design["control_pin"]=before.get("id")
    # Reuse can only inherit the exact deliverable of a currently shared
    # adoption. A replacement researcher needs no access to its private body.
    if design["artifact"].startswith("guide:"):
        from . import org_guides
        design["work_pin"],design["guide_author"]=org_guides.trial_pin(db,now,actor,design["artifact"],new=True)
    elif not design.get("deployment"):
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
        if design.get("deployment"):
            match=_DEPLOYMENT.fullmatch(design["artifact"])
            return bool(match and design.get("work_pin")==match[2] and
                        _deployment(db,now,int(match[1]))==dict(artifact=design["artifact"],deployment=design["deployment"]))
        if design.get("guide_author"):
            from . import org_guides
            return org_guides.trial_pin(db,now,row["author"],design["artifact"])==(
                design["work_pin"],design["guide_author"])
        if design.get("work_pin") and work_pin(db,now,design["artifact"])!=design["work_pin"]:
            return False
    except ValueError:
        return False
    return True
