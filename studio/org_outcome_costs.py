"""Read-only cost per independently evidenced outcome. Never add the ledgers.

A study's final cost may already include a service or a session. Each source
therefore has its own numerator and outcome type. Retiring a member, withdrawing
evidence or repeating a failed attempt must not erase the original expense.
"""

from . import org_economy, org_grants, org_growth, org_learning, org_lineage, org_sessions, org_skills, org_store as store


def _study(report):
    verified=report["verified"] and not report["withdrawn"] and report["meets_threshold"] is not None
    return dict(reported_micros=report["known_spend_micros"],unknown=report["spend_micros"] is None,
        pending=report["status"]=="running",failed=report["decision"]=="stop",
        outcomes=verified,negative=verified and not report["meets_threshold"],
        adopted=verified and report["status"]=="kept" and report["decision"]=="adopt",
        repeats=verified and report["method_use"]=="observed")


def _sessions(db, now):
    if not org_sessions.policy(db):
        return
    # Read only accounting and source IDs, including before the first write
    # upgrades a legacy session table. Do not materialize answers or briefs.
    columns={row[1] for row in db.execute("PRAGMA table_info(org_sessions)")}
    scored="trim(verify)!=''" if "verify" in columns else "0"
    highest="peak_cents" if "peak_cents" in columns else "0"
    latest="max(updated,peak_at)" if "peak_at" in columns else "updated"
    # Completion alone earns no outcome. Require the assessment, independent
    # review, unique milestone and still-current sources.
    verified=set()
    if "verify" in columns:
        verified={int(r[0]) for r in db.execute(f"""SELECT reference FROM org_milestones
                  WHERE kind='verified' AND {org_growth.current(db)}""")}
    inputs=org_lineage.Inputs()
    for row in db.execute(f"""SELECT id,actor,event_id,state,spent,cents,{latest} AS hold_at,
            {highest} AS peak,{scored} AS scored FROM org_sessions WHERE started>0"""):
        checked=row["id"] in verified and org_sessions.sources_current(db,row,now,inputs)
        negative=checked and bool(db.execute("""SELECT 1 FROM org_task_tests t,json_each(t.evidence)
                WHERE job=? AND json_extract(value,'$.disposition')='no'""",(row["id"],)).fetchone())
        # Provider reports are cumulative cents. Only the highest observation
        # counts. A missing or lower terminal receipt leaves the cost unresolved.
        peak=max(row["spent"] or 0,row["peak"])
        pending=row["state"] not in ("completed","cancelled","failed","limit","rejected")
        # Match org_sessions._window. A higher late receipt extends the hold
        # without moving the time of the original result.
        reserved=pending or row["hold_at"]>now-store.DAY
        yield "tasks" if row["scored"] else "unscored",row["actor"],dict(
            reported_micros=peak*10_000,unknown=pending or row["spent"]!=peak,
            held_micros=max(row["cents"]-peak,0)*10_000 if reserved else 0,
            pending=pending,failed=row["state"] in ("failed","limit","cancelled","rejected"),
            outcomes=checked,negative=negative)


def _operations(db):
    if not org_grants.installed(db):
        return
    # The per-grant claim is the canonical settlement. Operation-specific
    # receipts, status polls and retries describe the same attempt.
    # Private patch proposals reserve a draft_pr slot for local review.
    # Their opaque target can never be a GitHub owner/repository.
    for row in db.execute("""SELECT actor,action,outcome,spent_micros,max_micros,receipt!='' AS proof
                             FROM org_grant_claims
                             WHERE action!='draft_pr' OR target NOT GLOB 'private-patch:*'"""):
        pending=row["outcome"] in ("pending","unknown")
        spent=row["spent_micros"]
        yield row["action"],row["actor"],dict(
            reported_micros=spent or 0,unknown=pending or spent is None,
            held_micros=max(row["max_micros"]-(spent or 0),0) if pending or spent is None else 0,
            pending=pending,failed=row["outcome"]=="failed",outcomes=row["outcome"]=="succeeded" and row["proof"])


def _tools(db):
    if not org_skills.installed(db) or not org_economy.installed(db):
        return
    # Each review is an attempt. Only the current winner for that user,
    # field and objective counts. Execution timings have no USD receipt.
    winners={row["id"] for row in org_economy._winners(db).values()}
    for row in db.execute("SELECT id,author,json_extract(measurement,'$.outcome') result FROM org_contributions"):
        adopted=row["id"] in winners
        yield "tools",row["author"],dict(reported_micros=0,unknown=True,
            failed=row["result"]=="quality_failed",outcomes=adopted,
            improved=adopted and row["result"]=="improved")


def _finish(data):
    # Divide the complete cost of ALL attempts, including failures, by
    # evidenced outcomes. Round once to the nearest micro, half upwards.
    settled=not data["unknown"] and not data.get("pending")
    for count,field in (("outcomes","per_outcome_micros"),("adopted","per_adoption_micros")):
        if count in data:
            n=data[count]
            data[field]=(data["reported_micros"]+n//2)//n if n and settled else None
    # A valid sum can exceed the browser's safe integer range.
    return {k:str(v) if k.endswith("_micros") and v is not None and v>2**53-1 else v
            for k,v in data.items()}


def snapshot(db, now, *, members=False):
    """All recorded attempts. Aster gets aggregate counts without underlying receipts."""
    groups={}
    people={}

    def add(key,actor,values):
        totals=[groups.setdefault(key,{})]
        if members:
            totals.append(people.setdefault(key,{}).setdefault(actor,{}))
        for total in totals:
            total["attempts"]=total.get("attempts",0)+1
            for name,value in values.items():
                total[name]=total.get(name,0)+value

    studies=org_learning.summary(db,now,on_started=lambda s:add("studies",s["lead_id"],_study(s)))
    for source in (_sessions(db,now),_operations(db),_tools(db)):
        for key,actor,values in source:
            add(key,actor,values)
    main=("studies","tasks","tools","unscored")
    order=(*main,*sorted(groups.keys()-set(main)))
    result={key:_finish(groups[key]) for key in order if key in groups}
    if members:
        for key,row in result.items():
            row["members"]=[dict(member=actor,**_finish(values))
                            for actor,values in sorted(people[key].items())]
    return studies,result


def progress(db,now,studies):
    """Open work and decision times, without personal data or submitted text."""
    from . import org_decisions
    counts=studies["counts"]
    work={k:counts[k] for k in ("proposed","running","review") if counts.get(k)}
    result={"studies":work} if work else {}
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_decision_queue'").fetchone():
        waits=org_decisions.wait_summary(db,now)
        if any(waits.values()):
            result["owner_wait"]=waits
    return result


def oversight(db, now):
    studies,categories=snapshot(db,now)
    current=progress(db,now,studies)
    if not categories:
        return dict(progress=current) if current else None
    compact={}
    for key,row in categories.items():
        # Never present an empty subtotal to Aster as a confirmed free task.
        if row["unknown"] and not row["reported_micros"]:
            row["reported_micros"]=None
        compact[key]={k:v for k,v in row.items() if v or k in ("outcomes","reported_micros","per_outcome_micros")}
    return dict(scope="All recorded attempts in USD micros, including failures. Categories overlap. Never add them.",
        outcomes="Verified study findings and tasks, current internal tool adoptions or confirmed operations. "
            "Task amounts use peak reports. Holds are separate. No price inferred from calls or timing.",
        categories=compact,**({"progress":current} if current else {}))
