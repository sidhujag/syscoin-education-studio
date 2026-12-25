"""Read-only cost per independently evidenced outcome. Never sum category totals.

A study's final cost may already include a service or a session. Each source
therefore has its own numerator and outcome type. Retiring a member, withdrawing
evidence or repeating a failed attempt must not erase the original expense.
"""

from . import org_cost_sources, org_expenses, org_study_expenses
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
    tokens="inputs,outputs" if {"inputs","outputs"}<=columns else "NULL AS inputs,NULL AS outputs"
    # Completion alone earns no outcome. Require the assessment, independent
    # review, unique milestone and still-current sources.
    verified=set()
    if "verify" in columns:
        verified={int(r[0]) for r in db.execute(f"""SELECT reference FROM org_milestones
                  WHERE kind='verified' AND {org_growth.current(db)}""")}
    inputs=org_lineage.Inputs()
    for row in db.execute(f"""SELECT id,actor,event_id,state,spent,cents,{latest} AS hold_at,
            {highest} AS peak,{scored} AS scored,{tokens} FROM org_sessions WHERE started>0"""):
        checked=row["id"] in verified and org_sessions.sources_current(db,row,now,inputs)
        negative=checked and bool(db.execute("""SELECT 1 FROM org_task_tests t,json_each(t.evidence)
                WHERE job=? AND json_extract(value,'$.disposition')='no'""",(row["id"],)).fetchone())
        # Provider reports are cumulative cents. Only the highest observation
        # counts. A missing or lower terminal receipt leaves the cost unresolved.
        amount,unknown,pending=org_cost_sources.session_price(row)
        # Match org_sessions._window. A higher late receipt extends the hold
        # without moving the time of the original result.
        reserved=pending or row["hold_at"]>now-store.DAY
        yield f"session:{row['id']}", "tasks" if row["scored"] else "unscored",row["actor"],dict(
            inputs=row["inputs"] or 0,outputs=row["outputs"] or 0,
            missing_usage=row["inputs"] is None or row["outputs"] is None,
            reported_micros=amount,unknown=unknown,
            held_micros=max(row["cents"]*10_000-amount,0) if reserved else 0,
            pending=pending,failed=row["state"] in ("failed","limit","cancelled","rejected"),
            outcomes=checked,negative=negative)


def _operations(db):
    if not org_grants.installed(db):
        return
    # The per-grant claim is the canonical settlement. Operation-specific
    # receipts, status polls and retries describe the same attempt.
    # Private patch proposals reserve a draft_pr slot for local review.
    # Their opaque target can never be a GitHub owner/repository.
    for row in db.execute("""SELECT id,actor,action,outcome,spent_micros,max_micros,receipt!='' AS proof
                             FROM org_grant_claims
                             WHERE action!='draft_pr' OR target NOT GLOB 'private-patch:*'"""):
        spent,unknown,pending=org_cost_sources.operation_price(row)
        yield f"operation:{row['id']}",row["action"],row["actor"],dict(
            reported_micros=spent or 0,unknown=unknown,
            held_micros=max(row["max_micros"]-(spent or 0),0) if unknown else 0,
            pending=pending,failed=row["outcome"]=="failed",outcomes=row["outcome"]=="succeeded" and row["proof"])


def _tools(db):
    if not org_skills.installed(db) or not org_economy.installed(db):
        return
    # Each review is an attempt. Only the current winner for that user,
    # field and objective counts. Execution timings have no USD receipt.
    winners={row["id"] for row in org_economy._winners(db).values()}
    for row in db.execute("SELECT id,trial,author,json_extract(measurement,'$.outcome') result FROM org_contributions"):
        adopted=row["id"] in winners
        yield f"tool:{row['trial']}","tools",row["author"],dict(reported_micros=0,unknown=True,
            failed=row["result"]=="quality_failed",outcomes=adopted,
            improved=adopted and row["result"]=="improved")


def _finish(key,data):
    # Divide the complete cost of ALL attempts, including failures, by
    # evidenced outcomes. Round once to the nearest micro, half upwards.
    settled=not data["unknown"] and not data.get("pending")
    for count,field in (("outcomes","per_outcome_micros"),("adopted","per_adoption_micros")):
        if count in data:
            n=data[count]
            data[field]=(data["reported_micros"]+n//2)//n if n and settled else None
    # The raw API preserves an explicit zero peak for active managed work.
    # A row of token counts with no monetary reports has no USD subtotal.
    if ((key in ("ordinary","helper","voice","rentals","compute","tool_runs") or data.get("unallocated_attempts"))
            and data["unknown"]==data["attempts"] and not data["reported_micros"]):
        data["reported_micros"]=None
    return _money(data)


def _money(data):
    # A valid sum can exceed the browser's safe integer range.
    return {k:str(v) if k.endswith("_micros") and v is not None and v>2**53-1 else v
            for k,v in data.items()}


def _bills(ledger,owners,objective,reports,bills,group,people):
    """One charge per invoice. Never guess at cross-member or cross-goal splits."""
    unallocated=set()
    for charge,total,shares,unsettled in bills:
        external=charge.startswith("bill:")
        lines=[(objective(f"study:{s}"),reports[s][0],share)
               for s,share in shares.items() if s in reports]
        if not lines:
            continue
        group["reported_micros"]+=total or 0
        group["charges"]=group.get("charges",0)+1
        if unsettled:
            group["unknown"]=max(group["unknown"],1)
        # Linking a portable bill to one study does not establish that its
        # lead owns the entire expense. Honor explicit study shares as usual.
        shared=len({x[1] for x in lines})>1 or owners.get(charge,"") is None
        if len(lines)>1 or shared:
            group["shared_invoices"]=group.get("shared_invoices",0)+1
        split=lines[0][2] is not None
        by_goal={}
        if split and total is not None:
            left=total-sum(x[2] for x in lines)
            if left>0:
                group["unallocated_micros"]=group.get("unallocated_micros",0)+left
                # A pre-migration study may itself be unattributed. Combine
                # its share with the unassigned balance before deduplication.
                by_goal[org_expenses.LEGACY]=left
        if shared and not split and total:
            group["unallocated_micros"]=group.get("unallocated_micros",0)+total
            unallocated.update(s for s in shares if s in reports)
        for key,actor,share in lines:
            if split:
                by_goal[key]=by_goal.get(key,0)+share
                if actor in people and total is not None:
                    people[actor]["reported_micros"]+=share
            else:
                by_goal[key]=total
        if people and not split and not shared:
            people[lines[0][1]]["reported_micros"]+=total or 0
        if not split and len(by_goal)>1:
            by_goal={org_expenses.LEGACY:total}
        if external:
            if ledger is not None:
                for key,amount in by_goal.items():
                    ledger.add(key,"studies",charge,amount,attempts=0)
        else:
            # The original usage ledger owns this price. Its late reports
            # stay authoritative even after the study review has closed.
            group["linked_charges"]=group.get("linked_charges",0)+1
    # A study can cite multiple shared bills. Count its missing share once,
    # without duplicating a missing-price flag already on that study.
    for study in unallocated:
        actor,values=reports[study]
        if actor in people and not values["unknown"]:
            member=people[actor]
            member["unknown"]+=1
            member["unallocated_attempts"]=member.get("unallocated_attempts",0)+1


def snapshot(db, now, *, members=False, objectives=None, receipts=None, owner_page=()):
    """All recorded attempts. Aster gets aggregate counts without underlying receipts."""
    groups={}
    people={}

    tasks_by_goal={}
    def accumulate(total,values):
        total["attempts"]=total.get("attempts",0)+1
        for name,value in values.items():
            total[name]=total.get(name,0)+value

    def add(key,actor,values,task_goal=None,*,unallocated=False):
        accumulate(groups.setdefault(key,{}),values)
        if task_goal is not None:
            accumulate(tasks_by_goal.setdefault(task_goal,{}),values)
        if members:
            if unallocated:
                values=dict(values,reported_micros=0,unknown=True,unallocated_attempts=1)
            accumulate(people.setdefault(key,{}).setdefault(actor,{}),values)

    # A category-only read still requires complete cross-member invoice
    # ownership, but no one consumes an objective accumulator from it.
    ledger=org_expenses.Ledger(db) if objectives is not None else None
    owners=ledger.portable_owners if ledger is not None else org_expenses._portable_owners(db)
    refs=org_cost_sources.identities(db) if receipts is not None else org_expenses.identities(db)
    def objective(ref):
        return refs[ref][0] if ref in refs else org_expenses.LEGACY

    reports={}
    bills=org_study_expenses.rollup(db)
    def started(report):
        reports[report["id"]]=(report["lead_id"],_study(report))
        if (receipts is not None and report["source"]=="owner"
                and report.get("unknown_costs") and report["id"] in unresolved):
            receipts.studies.append(report["id"])
    billed,unresolved=org_study_expenses.exposure(bills)
    studies=org_learning.summary(db,now,bills=bills,on_started=started,owner_page=owner_page)
    for ident,(actor,values) in reports.items():
        if ident in billed:
            values["unknown"]=ident in unresolved
        values["reported_micros"]=0
        add("studies",actor,values)
        ref=f"study:{ident}"
        missing=values["unknown"] and ident not in billed
        if ledger is not None:
            ledger.add(objective(ref),"studies",ref if missing else None,None,
                       outcomes=values["outcomes"],failed=values["failed"],pending=values["pending"])
    if reports:
        _bills(ledger,owners,objective,reports,bills,groups["studies"],people.get("studies",{}))

    for source in (_sessions(db,now),_operations(db),_tools(db),org_cost_sources.measured(db,now,refs)):
        for ref,key,actor,values in source:
            # Count managed tasks at their original objective, separately
            # from studies and the cost of answering the inquiry itself.
            add(key,actor,values,objective(ref) if objectives is not None and key=="tasks" else None)
            if key=="tools":
                # A contribution cites an existing execution. Neither award
                # points nor an adoption constitute another billable run.
                continue
            if receipts is not None:
                receipts.add(refs,ref,key,actor,values)
            if ledger is not None:
                data={k:values[k] for k in ("pending","failed","inputs","outputs","held_micros","seconds",
                                             "missing_usage") if k in values}
                amount=values["reported_micros"]
                ledger.add(objective(ref),key,ref,amount if amount or not values["unknown"] else None,
                           unknown=values["unknown"],outcomes=values["outcomes"] if key=="tasks" else 0,**data)
    # Standalone agents can import the same opaque usage identity repeatedly.
    # Charge each category once, but decide member attribution from the
    # entire receipt. An explicit zero leaves no amount to divide.
    seen=set()
    for goal,kind,actor,usage,charge,price,state,inputs,outputs in org_expenses.portable(db):
        owner=owners[charge]
        if kind=="tools":
            kind="tool_runs"
            if (receipts is not None and usage==charge and usage.startswith("wasm:")
                    and state in ("completed","failed")):
                receipts.add(refs,usage,kind,owner,dict(unknown=price is None,reported_micros=price))
        first=(kind,charge) not in seen
        seen.add((kind,charge))
        add(kind,actor,dict(unknown=price is None,reported_micros=(price or 0) if first else 0,
                           pending=state in org_expenses._OPEN,failed=state in org_expenses._TERMINAL,
                           inputs=inputs or 0,outputs=outputs or 0,
                           missing_usage=kind in ("ordinary","helper") and (inputs is None or outputs is None),
                           outcomes=0),unallocated=owner is None and bool(price))
        if first and owner is None:
            group=groups[kind]
            group["shared_invoices"]=group.get("shared_invoices",0)+1
            if price:
                group["unallocated_micros"]=group.get("unallocated_micros",0)+price
    if objectives is not None:
        active=org_expenses.current(db)
        for key in sorted(ledger.rows,key=lambda k:(k!=active,k)):
            row=ledger.result(key)
            row["current"]=key==active
            if key in tasks_by_goal:
                tasks=_finish("tasks",tasks_by_goal[key])
                if tasks["unknown"] and not tasks["reported_micros"]:
                    tasks["reported_micros"]=None
                row["tasks"]=tasks
            objectives.append(_money(row))
    main=("studies","tasks","tools","unscored")
    order=(*main,*sorted(groups.keys()-set(main)))
    result={key:_finish(key,groups[key]) for key in order if key in groups}
    if members:
        for key,row in result.items():
            row["members"]=[dict(member=actor,**_finish(key,values))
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


def oversight(db, now, *, requested=()):
    objectives=[]
    studies,categories=snapshot(db,now,objectives=objectives)
    if requested and len(objectives)>8:
        # Prefer a named objective over unrelated history in the bounded view.
        objectives.sort(key=lambda row:(not row["current"],row["objective"] not in requested))
    current=progress(db,now,studies)
    if not categories and not objectives:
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
        objectives=objectives[:8],other_objectives=max(len(objectives)-8,0),
        objective_basis="Per verified finding or task. Excludes operation confirmations and internal tool adoptions. "
                        "Unpriced or pending attempts prevent a final average.",
        categories=compact,**({"progress":current} if current else {}))
