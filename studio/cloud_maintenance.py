"""Opt-in for Aster to commission isolated, tested changes to this deployment.

No destination or checkout comes from a model. The owner's revision binds the
source, deployment, model, resource allowance and exact test profile together.
"""

import time

from . import cloud_ci, cloud_snapshot, org_coding, org_improve, org_store as store


def grant(db):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='org_hosted_maintenance'").fetchone():
        return db.execute("SELECT * FROM org_hosted_maintenance WHERE id=1").fetchone()


def current(db):
    current=grant(db)
    if not current or not current["enabled"]:
        return
    repo=db.execute("SELECT * FROM org_repositories WHERE name=?",(cloud_snapshot.REPO,)).fetchone()
    perm=db.execute("SELECT * FROM org_improve_grant WHERE id=1").fetchone()
    if (repo and perm and perm["enabled"] and not perm["submit_pr"] and perm["continuous"]
            and perm["revision"]==current["revision"] and repo["registration"]==perm["registration"]
            and repo["base"]==perm["base"] and cloud_snapshot.allowed(repo)):
        return current


def authorized(db,model):
    from . import org_runtime, org_capacity
    row=current(db)
    active=org_runtime._api_pin(db)
    pool=org_capacity._row(db)
    ctl=store.settings(db)
    return bool(row and pool and active and ctl["enabled"] and ctl["epoch"]==active["epoch"]
                and active["budget"]==ctl["budget"] and pool["deployment"]==row["deployment"]
                and model==active["model"]==row["model"])


def revoke_for_key_change(db,now):
    """An old continuing grant cannot be transferred to a different payer."""
    prior=grant(db)
    if prior and prior["enabled"]:
        revision=db.execute("SELECT revision FROM org_improve_grant WHERE id=1").fetchone()
        if revision:
            state=org_improve.configure(db,store.settings(db),dict(revision=revision[0],enabled=False),now)
            db.execute("UPDATE org_hosted_maintenance SET enabled=0,revision=? WHERE id=1",
                       (state["revision"],))


def view(service,db,now):
    repo=cloud_snapshot.available(service.config.deployment)
    row=grant(db)
    if not row and not repo:
        return None
    active=current(db)
    revision=db.execute("SELECT revision FROM org_improve_grant WHERE id=1").fetchone()
    last=db.execute("SELECT case_id FROM org_improve_jobs ORDER BY job_id DESC LIMIT 1").fetchone()
    return dict(revision=revision[0] if revision else 0,
                enabled=bool(active and active["model"]==service.config.model),
                requested=bool(row and row["enabled"]),ready=bool(repo and cloud_ci.configured()),
                base=repo["base"] if repo else "",registration=repo["registration"] if repo else "",
                last=org_improve._outcome(db,last[0]) if last else None)


def change(service,pg,data):
    now=int(time.time())
    enable=data.get("enabled")
    if type(enable) is not bool:
        raise ValueError("Choose whether the coordinator may commission Studio fixes.")
    with store.database(service.swarm.db_path,write=True) as db:
        if not org_coding.installed(db):
            raise ValueError("Engineering is unavailable.")
        state=view(service,db,now)
        if not state or type(data.get("revision")) is not int or data["revision"]!=state["revision"]:
            raise store.Conflict("Review the latest Studio permission.")
        choices=dict(revision=data["revision"],enabled=enable)
        if enable:
            expected={"revision","enabled","approved","base","registration","model","key_revision"}
            if data.get("background") is True:
                expected.add("background")
            key=service.vault.metadata()
            if (set(data)!=expected or data["approved"] is not True or not state["ready"]
                    or data["base"]!=state["base"] or data["registration"]!=state["registration"]
                    or data["model"]!=service.config.model or not key["configured"]
                    or type(data["key_revision"]) is not int or data["key_revision"]!=key["revision"]):
                raise store.Conflict("Review the deployment, provider and isolated check costs.")
            repo=cloud_snapshot.available(service.config.deployment)
            if not repo or db.execute("""SELECT 1 FROM org_coding WHERE repo=? AND registration!=?
                    AND status IN ('queued','working','testing','submitting')""",
                    (cloud_snapshot.REPO,data["registration"])).fetchone():
                raise store.Conflict("Finish or cancel the earlier deployment’s coding work first.")
            cloud_snapshot.install(service,pg,repo)
            db.execute("""INSERT OR REPLACE INTO org_repositories
                       (name,path,identity,base,target,can_submit,registration,runner)
                       VALUES(:name,:path,:identity,:base,:target,:can_submit,:registration,:runner)""",repo)
            choices.update(approved=True,continuous=True,submit_pr=False,repo=repo["name"],
                           base=repo["base"],registration=repo["registration"])
        elif set(data)!={"revision","enabled"}:
            raise ValueError("Review the current permission.")
        changed=org_improve.configure(db,store.settings(db),choices,now)
        db.execute("""CREATE TABLE IF NOT EXISTS org_hosted_maintenance(
            id INTEGER PRIMARY KEY CHECK(id=1),revision INTEGER NOT NULL,enabled INTEGER NOT NULL,
            deployment TEXT NOT NULL,model TEXT NOT NULL,background INTEGER NOT NULL)""")
        db.execute("INSERT OR REPLACE INTO org_hosted_maintenance VALUES(1,?,?,?,?,?)",
                   (changed["revision"],enable,service.config.deployment,service.config.model,
                    data.get("background") is True))
        return view(service,db,now)


def suggestions(db,state,context,now):
    """An owner intent or a specialist finding can justify a proposal before incidents recur."""
    if not state or not state["enabled"] or not current(db):
        return
    if state["reason"] and state["reason"]!="No fresh repeated failures or measured weekly gaps.":
        return
    # Only a specific commitment from a private call can enter the existing
    # improvement review. A transcript or reminder alone never qualifies.
    if request:=context.get("voice_request"):
        from . import org_spoken
        ident=f"input-call-{request['note']}"
        note=next((r for r in org_spoken._pending(db,"coordinator",now)
                   if r["requested"] and r["channel"]!="Meet" and r["id"]==request["note"]
                   and r["body"]==request["request"]),None)
        if note and not db.execute("SELECT 1 FROM org_improve_jobs WHERE issue=?",(ident,)).fetchone():
            state["opportunities"].append(dict(id=ident,signal=f"input:call-{note['id']}",
                title="Private call request for assessment",count=1,latest_at=note["created_at"],
                criteria="Check the intended behavior with an isolated regression."))
            state["reason"]=""
    for item in context.get("messages",()):
        if not item.get("body") or item.get("held_event") or item["kind"] not in ("message","handoff"):
            continue
        source=item.get("sender")
        owner=source=="owner"
        if not owner and not db.execute("""SELECT 1 FROM org_members WHERE id=? AND active=1
                AND sector='engineering' AND rank='manager'""",(source,)).fetchone():
            continue
        event=item["id"]
        row=db.execute("""SELECT created_at FROM org_events WHERE id=? AND peer_id='coordinator'
            AND member_id=? AND NOT EXISTS(SELECT 1 FROM org_improve_jobs WHERE issue=?)""",
                       (event,source,f"input-{event}")).fetchone()
        if not row:
            continue
        state["opportunities"].append(dict(id=f"input-{event}",signal=f"input:{event}",
            title="Owner message for assessment" if owner else "Engineering finding",count=1,latest_at=row[0],
            criteria="Check the intended behavior with an isolated regression.",message_id=event))
        state["reason"]=""
