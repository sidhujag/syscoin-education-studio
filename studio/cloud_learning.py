"""Owner learning desk. All checks and receipts share the workspace transaction.

This route reads local integration metadata only. It never opens credentials,
starts Studio, calls a provider or reserves a worker operation.
"""
from hashlib import sha256
import json
import re

from . import cloud_github, cloud_snapshot, cloud_source
from . import org_engineering, org_grants, org_learning, org_operations
from . import org_public, org_social, org_store as store


def _digest(data):
    return sha256(json.dumps(data,sort_keys=True,allow_nan=False).encode()).hexdigest()


def _study(report,db=None):
    # Leave sample references, project receipts and individual submissions in the ledger.
    item={k:report[k] for k in ("id","revision","title","hypothesis","lead_id","metric","unit",
        "subject","source","status","start","end","minimum","threshold","direction","stop_rule",
        "decision","reason","lesson","conflicts","simulated","verified")}
    item["reviewers"]=[{key:r[key] for key in ("name","decision","reason")}
                       for r in report["reviewers"] if r["current"]]
    for field in ("baseline","observed"):
        item[field]=None if item["simulated"] else {
            key:report[field][key] for key in ("numerator","denominator","missing")}
    for field in ("spend_micros","cost_per_success_micros","baseline_cost_per_success_micros","budget_micros"):
        item[field]=None if item["simulated"] else report[field]
    if item["baseline_cost_per_success_micros"] is not None:
        item["baseline_cost_micros"]=report["baseline_cost_micros"]
    for field in ("baseline_source","reused_from","method_use","method_version"):
        if field in report:
            item[field]=report[field]
    if "artifact_verified" in report:
        from . import org_study_evidence
        item["evidence_verified"]=report["artifact_verified"]
        item.update(org_study_evidence.owner_details(db,report))
    for field in ("exposure","comparison","developer","completion_regressed"):
        if field in report:
            item[field]=report[field]
    return item


def _drafts(db):
    if not cloud_github.factory():
        return
    for repo in db.execute("SELECT * FROM org_repositories WHERE path='cloud' ORDER BY name"):
        name=repo["name"]
        if name.lower()==cloud_snapshot.REPO.lower() or not cloud_source.allowed(repo):
            continue
        try:
            policy=cloud_github.fingerprint(name)
        except org_engineering.Refused:
            continue
        if policy:
            yield (dict(action="draft_pr",target=name,label=f"{name} · {repo['base'][:12]}",
                        minimum_micros=0),[repo["registration"],policy])
            from . import cloud_revision
            if revision:=cloud_revision.mandate(name,repo["base"],repo["registration"]):
                label=f"{name} · {repo['base']} · {revision['author']} · one update per failed draft"
                yield (dict(action="draft_pr",target=revision["target"],label=label,minimum_micros=0),
                       revision["target"])


def _accounts(db,now):
    from . import org_distribution
    yield from org_distribution.targets(db,now)
    for provider in org_public.PROVIDERS:
        a=org_public.account(db,provider)
        if (not a or a["state"] not in ("pending","ready") or a["issue"] or a["retry_at"]>now
                or not org_public._actor(db,a["member_id"])
                or (a["state"]=="ready" and not (a["checked"] and a["checked"]<=now))):
            continue
        try:
            org_social.channel(provider,a["account_id"],a["handle"],a["subreddit"])
        except ValueError:
            continue
        target=org_public.target(a)
        label=f"{target} · {a['member_id']}"
        if a["state"]=="pending":
            label+=" · identity check pending"
        actions=["social_read"]
        if a["state"]=="ready" and a["writable"]:
            actions.extend(("publish","correct"))
        for action in actions:
            yield (dict(action=action,target=target,label=label,operator=a["member_id"],
                        minimum_micros=a["fee"]),a["revision"])


def _targets(db,now,*,mail=None):
    from . import cloud_services, org_correspondence, org_initiative
    offers=[*_drafts(db),*org_initiative.targets(db,now),*_accounts(db,now)]
    for source in (org_operations,cloud_services):
        offers.extend((t,t["target"]) for t in source.targets(db,now))
    offers.extend(mail.targets if mail is not None else org_correspondence.targets(db,now))
    return offers


def _scope(db,now,*,deployment="",mail=None):
    roster=[dict(r,simulated=bool(r["simulated"])) for r in db.execute("""
        SELECT id,name,role,rank,parent_id AS manager_id,
               EXISTS(SELECT 1 FROM org_reading WHERE member_id=m.id) AS simulated
        FROM org_members m WHERE active ORDER BY id""")]
    offers=_targets(db,now,mail=mail)
    changes=(list(map(tuple,db.execute("SELECT id,revision FROM org_grants ORDER BY id")))
             if org_grants.installed(db) else [])
    # The display name alone does not identify a checkout, account revision or rollout plan.
    refs=[roster,offers,changes]
    service_members=[]
    if deployment and any(t["action"] in org_grants.MANAGED_SERVICES and "operator" not in t for t,_ in offers):
        from . import org_peer_services
        if approval:=org_peer_services.approval(db,now,deployment):
            refs.append(approval)
            service_members=[member for member,seat in approval[1] if seat]
    scope="v1:"+_digest(refs)
    return dict(scope=scope,roster=roster,targets=[item for item,_ in offers],service_members=service_members)


def _permissions(db,now,targets):
    from . import org_initiative
    grants=org_grants.view(db,now)
    by_id={g["id"]:g for g in grants}
    for g in grants:
        g["members"]=[]
    if grants:
        for key,member in db.execute("SELECT grant_id,member FROM org_grant_members ORDER BY member"):
            by_id[key]["members"].append(member)
    for g in grants:
        g["available"]=any(t["action"]==g["action"] and t["target"]==g["target"]
            and t["minimum_micros"]<=g["max_micros"]
            and ("operator" not in t or t["operator"] in g["members"]) for t in targets)
    org_initiative.annotate(db,grants,now)
    return grants


def _count(number,label):
    return f"{number} {label}{'' if number==1 else 's'}"


def _outcomes(db,now,studies):
    from . import org_economy
    if studies["verified"]:
        costs=_count(studies["unknown_costs"],"unconfirmed cost")
        yield dict(title="Independently verified studies",source="Studio",status="verified",
                   detail=f"{studies['verified']} verified · {costs} across started studies")
    if org_economy.installed(db):
        score=org_economy.overview(db,now)
        earned=sum(m["earned"] for m in score["members"])
        if earned:
            contributions=_count(earned,"verified contribution")
            allocations=_count(len(score["allocations"]),"active priority allocation")
            yield dict(title="Shared tools",source="Studio",status="verified",detail=f"{contributions} · {allocations}")
    for provider in org_public.PROVIDERS:
        a=org_public.account(db,provider)
        if not a or a["state"]=="disconnected":
            continue
        counts=org_public.outcomes(db,now,a)
        if counts["questions"] or counts["accepted"] or counts["uncertain"]:
            yield dict(title=f"Project account · {org_public.target(a)}",source=provider,status="observed",
                detail=f"Last 30 days · Questions {counts['questions']} · Requester confirmations "
                       f"{counts['requester_confirmed']} · Accepted posts {counts['accepted']} · "
                       f"Unconfirmed posts {counts['uncertain']}")


def _grant(db,now,data,*,deployment=""):
    board=_scope(db,now,deployment=deployment)
    if data.pop("scope",None)!=board["scope"]:
        raise store.Conflict("Review the current targets and team.")
    target=next((t for t in board["targets"] if t["action"]==data.get("operation")
                 and t["target"]==data.get("target")),None)
    if not target:
        raise ValueError("Choose a configured target.")
    members=org_grants._scope(db,data.get("actor"),data.get("team"))
    if (target.get("operator") and target["operator"] not in members or
            any(p["simulated"] and p["id"] in members for p in board["roster"])):
        raise ValueError("Choose an eligible member or team for this operation.")
    store.integer(data.get("max_micros"),target["minimum_micros"],2**53-1,"per-operation limit")
    if "initiative" in target:
        from . import org_initiative
        return org_initiative.grant(db,now,data,target)
    receipt=org_grants.manage(db,now,data,board["targets"])
    if deployment and not data["team"] and data["operation"] in org_grants.MANAGED_SERVICES and "operator" not in target:
        from . import org_peer_services
        org_peer_services.bind(db,now,receipt["id"],data["actor"],deployment)
    return receipt


def suspend(db,now,action,key,revision):
    """A missing integration must never prevent suspension of an old permission."""
    receipt=org_grants.manage(db,now,dict(action=action,id=key,revision=revision),[])
    from . import org_initiative, org_coding
    if org_initiative.installed(db):
        for job, in db.execute("SELECT job FROM org_patch_proposals WHERE grant_id=? AND job IS NOT NULL",
                               (receipt["id"],)):
            org_coding.expire(db,now,only=job)
    return receipt


def _apply(db,now,data,*,deployment=""):
    action=data.get("action")
    if action=="study_price":
        from . import org_study_expenses
        return org_study_expenses.confirm(db,now,data)
    if action=="cost_receipt":
        from . import org_cost_sources
        return org_cost_sources.confirm(db,now,data)
    if action=="service_review":
        from . import org_service_receipts
        return org_service_receipts.record(db,now,data)
    if action in ("mail_contact","mail_withdraw","mail_cancel"):
        from . import org_correspondence
        return org_correspondence.edit(db,now,data)
    if action=="grant":
        return _grant(db,now,data,deployment=deployment)
    if action in ("pause","revoke") and set(data)=={"action","id","revision"}:
        return suspend(db,now,action,data["id"],data["revision"])
    if action in ("stop_study","observe") and "missing" not in data:
        report=org_learning.act(db,now,"owner",data)
        return dict(id=report["id"],revision=report["revision"])
    raise ValueError("Choose one owner decision.")


def decide(db,now,data,*,deployment=""):
    """Record one decision and its small retry receipt in a fresh owner's transaction."""
    request=data.get("request_id")
    if (store.clean(request,128,"request ID")!=request
            or not re.fullmatch(r"[a-zA-Z0-9_.:-]{1,128}",request)):
        raise ValueError("Use a stable request ID.")
    digest=_digest(["learning_action",data])
    old=db.execute("SELECT * FROM org_receipts WHERE request_id=?",(request,)).fetchone()
    if old:
        if old["digest"]!=digest:
            raise store.Conflict("Use a new request ID for a different decision.")
        result=json.loads(old["response"])
    else:
        result=_apply(db,now,{k:v for k,v in data.items() if k!="request_id"},deployment=deployment)
        db.execute("INSERT INTO org_receipts VALUES(?,?,?,?)",(request,digest,store.compact(result),now))
    return dict(request_id=request,result=result)


def view(db,now,*,deployment=""):
    """Always read current state, including after a retry of an older decision."""
    from . import org_correspondence, org_cost_sources, org_outcome_costs, org_service_receipts
    mail=org_correspondence.owner_mail(db,now)
    board=_scope(db,now,deployment=deployment,mail=mail)
    objectives=[]
    receipts=org_cost_sources.ReceiptWindow()
    studies,costs=org_outcome_costs.snapshot(db,now,members=True,objectives=objectives,receipts=receipts)
    return dict(now=now,**board,actions=list(org_grants.ACTIONS),costs=costs,
                objectives=objectives,**receipts.view(),
                progress=org_outcome_costs.progress(db,now,studies),
                mail=org_correspondence.view(db,now,mail),service_reviews=org_service_receipts.reviews(db),
                studies=[_study(s,db) for s in org_learning.view(db,now)],
                grants=_permissions(db,now,board["targets"]),outcomes=list(_outcomes(db,now,studies)))
