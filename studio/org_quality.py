"""Manager review of hard assignments. Execution and meeting a criterion are separate facts."""
import json
import re

from . import org_brain as brain, org_evidence, org_growth, org_lineage, org_research, org_sessions as tasks, org_store as store

BATCH = 3


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_quality(
        job INTEGER PRIMARY KEY REFERENCES org_sessions(id), reviewer TEXT NOT NULL,
        status TEXT NOT NULL, created INTEGER NOT NULL, reviewed INTEGER, reason TEXT NOT NULL DEFAULT '',
        route TEXT NOT NULL DEFAULT '', cents INTEGER NOT NULL DEFAULT 0,
        followup INTEGER UNIQUE REFERENCES org_sessions(id))""")
    fields={col[1] for col in db.execute("PRAGMA table_info(org_quality)")}
    for name,definition in (("depth","INTEGER NOT NULL DEFAULT 0"),("offered","INTEGER NOT NULL DEFAULT 0"),
                            ("checks","TEXT NOT NULL DEFAULT '{}'")):
        if name not in fields:
            db.execute(f"ALTER TABLE org_quality ADD COLUMN {name} {definition}")
    db.execute("CREATE INDEX IF NOT EXISTS org_quality_inbox ON org_quality(reviewer,status,job)")
    _install_tests(db)
    org_research.install(db)
    if org_evidence.installed(db):
        org_evidence.install(db)  # Upgrade previous proof records before a new Start.


def _install_tests(db):
    # No backfill from an answer. Only tests declared before execution can earn credit.
    db.execute("""CREATE TABLE IF NOT EXISTS org_task_tests(
        job INTEGER PRIMARY KEY REFERENCES org_sessions(id), targets TEXT NOT NULL,
        evidence TEXT NOT NULL DEFAULT '[]')""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_task_outcomes(
        job INTEGER PRIMARY KEY REFERENCES org_task_tests(job),
        plan TEXT NOT NULL,receipt TEXT NOT NULL DEFAULT '{}')""")


_key=org_evidence.key


def targets(items,criterion):
    """A comparison may have positive and negative findings under different tests."""
    if (type(items) is not list or len(items)>8 or bool(items)!=bool(criterion)
            or (criterion and not any(c.isalnum() for c in criterion))):
        raise ValueError("Give a test and one entry per subject, or leave both empty.")
    planned=[]
    names=set()
    for item in items:
        if (not isinstance(item,dict) or set(item)!={"subject","test","accept"}
                or item["accept"] not in ("yes","no","either")):
            raise ValueError("Choose the result that would satisfy each test.")
        subject=store.clean(item["subject"],60,"subject")
        test=store.clean(item["test"],160,"test")
        if (org_evidence.subject_key(subject) in names or _key(test)==_key(subject)
                or not any(c.isalnum() for c in test) or not any(c.isalnum() for c in subject)):
            raise ValueError("Give each distinct subject a separate test.")
        names.add(org_evidence.subject_key(subject))
        planned.append(dict(subject=subject,test=test,accept=item["accept"]))
    return planned


def plan(db,job,items,followup,binding):
    from . import cloud_session_outcomes
    _install_tests(db)  # A running workspace can predate the scoring contract.
    db.execute("INSERT INTO org_task_tests(job,targets) VALUES(?,?)",(job,store.compact(items)))
    org_evidence.plan(db,job,binding)
    if followup:
        db.execute("UPDATE org_quality SET followup=? WHERE job=? AND followup IS NULL",(job,followup))
        # A retry is derived from the prior review. Withdrawing that evidence must
        # also stop queued retries and remove any dependent answer from circulation.
        db.execute("""INSERT INTO org_session_lookups(job,call_id,digest,note_ids)
            SELECT ?,'@followup','',json_array(note) FROM org_sessions WHERE id=?""",(job,followup))
    # Freeze public criteria, model and cap before any spend. A manager-authorized
    # second attempt has already consumed the single revision.
    row=db.execute("SELECT * FROM org_sessions WHERE id=?",(job,)).fetchone()
    brief=assignment(db,row)["brief"]
    outcome=dict(input=cloud_session_outcomes.criteria(brief,row["verify"],items),
                 model=row["model"],max_iterations=1 if followup else 2)
    db.execute("INSERT INTO org_task_outcomes(job,plan) VALUES(?,?)",(job,store.compact(outcome)))


def assignment(db,job):
    """Only public task inputs travel to the executor. Never forward review mail."""
    if not installed(db):
        return {}
    row=db.execute("""SELECT t.targets,s.brief,o.plan,o.receipt FROM org_task_tests t
        LEFT JOIN org_task_outcomes o ON o.job=t.job
        LEFT JOIN org_quality q ON q.followup=t.job LEFT JOIN org_sessions s ON s.id=q.job
        WHERE t.job=?""",(job["id"],)).fetchone()
    if not row:
        return {}
    brief=job["brief"]
    if row["brief"] and row["brief"]!=brief:
        brief=row["brief"]+"\nAdditional instructions for the retry\n"+brief
    # The executor and evaluator see the exact requirements recorded before dispatch.
    record=(db.execute("SELECT * FROM org_task_provenance WHERE job=?",(job["id"],)).fetchone()
            if org_evidence.installed(db) else None)
    saved=json.loads(record["trial_rule"]) if record and "trial_rule" in record.keys() else {}
    if saved:
        brief+="\nCompute evidence\n"+org_evidence.describe(saved)
        if counts:=saved.get("benchmark_minimums"):
            brief+="\nMinimum distinct runs by benchmark\n"+", ".join(
                f"{name} × {count}" for name,count in counts.items())
    data=dict(targets=json.loads(row["targets"]),brief=brief)
    if trials:=org_evidence.trials(db,job["id"]):
        data["compute_trials"]=trials
    if row["plan"]:
        data.update(outcome=json.loads(row["plan"]),assessment=json.loads(row["receipt"]))
    return data


def save_assessment(db,job,receipt):
    if receipt and job.get("outcome"):
        db.execute("UPDATE org_task_outcomes SET receipt=? WHERE job=?",
                   (store.compact(receipt),job["id"]))


def _assessment(raw,session):
    # Neither provider IDs nor free-form evaluator feedback travel in a member packet.
    saved=json.loads(raw)
    records=saved.get("evaluations",[])
    status=saved.get("status","pending")
    if status=="pass" and not (
            session and session==saved.get("session_id") and saved.get("outcome_id")
            and records and records[-1].get("id") and saved.get("turn_id")
            and saved["turn_id"]==records[-1].get("turn_id")
            and records[-1].get("status")=="completed" and records[-1].get("verdict")=="pass"):
        status="invalid"
    return dict(status=status,evaluations=len(records),
                revised=any(r.get("verdict")=="needs_revision" for r in records[:-1]))


def checks(db,job,exits):
    summary=dict(passed=exits.count(0),failed=sum(v not in (0,None) for v in exits),
                 unknown=exits.count(None),exit_codes=exits[:12])
    db.execute("UPDATE org_quality SET checks=? WHERE job=?",(store.compact(summary),job))


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_task_outcomes'").fetchone()


def returned(db, actor, job, now):
    """Unscored and legacy work is still returned to its author."""
    if not job["verify"].strip() or not installed(db):
        return
    reviewer = actor["parent_id"] or actor["id"]
    if db.execute("""INSERT OR IGNORE INTO org_quality(job,reviewer,status,created)
                     SELECT job,?,'pending',? FROM org_task_outcomes WHERE job=?""",
                  (reviewer,now,job["id"])).rowcount:
        db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?",(now,reviewer))


def _supervisor(db,lead,depth):
    """An escalation follows the current reporting chain, including replacements."""
    for _ in range(depth):
        row=db.execute("SELECT parent_id FROM org_members WHERE id=? AND active",(lead,)).fetchone()
        if not row or not row[0]:
            break
        lead=row[0]
    return lead


def _status(row,supervisor):
    # A new lead reviews the original evidence before authorizing more spend.
    return "pending" if row["reviewer"]!=supervisor else row["status"]


def _open(db, actor, inputs, now, ids=None):
    sql=f"""SELECT s.id,s.actor,s.title,s.kind,s.note,s.brief,s.answer,s.effort,s.verify,s.helpers,s.helper_count,
        s.commands,s.searches,s.spent,s.cents,s.event_id,q.reviewer,q.status,q.reason,q.route,q.checks,q.depth,
        q.cents AS limit_cents,coalesce(m.parent_id,m.id) AS lead,t.targets,t.evidence,prior.brief AS original_brief,
        parent.job AS original,o.receipt,s.session,(s.started>0 OR s.session!='') AS hosted
        FROM org_sessions AS s JOIN org_quality AS q ON q.job=s.id
        JOIN org_task_tests t ON t.job=s.id
        JOIN org_task_outcomes o ON o.job=s.id
        JOIN org_members m ON s.actor=m.id AND m.active AND s.sector=m.sector
        LEFT JOIN org_quality parent ON parent.followup=s.id
        LEFT JOIN org_sessions prior ON prior.id=parent.job
        WHERE s.state='completed' AND s.cancel=0 AND s.answer!='' AND {tasks._VISIBLE.replace("org_sessions.","s.")}
        AND s.note IS NOT NULL AND trim(s.verify)!='' AND (? IS NULL OR s.id IN (SELECT value FROM json_each(?)))
        AND q.status IN ('pending','revise') AND q.followup IS NULL
        AND (coalesce(m.parent_id,m.id)=? OR s.actor=? OR q.depth>0)
        ORDER BY q.offered,q.created,q.job"""
    seen={"pending":0,"revise":0}
    selected=store.compact(ids) if ids else None
    for row in db.execute(sql,(selected,selected,actor,actor)):
        supervisor=_supervisor(db,row["lead"],row["depth"])
        state=_status(row,supervisor)
        recipient=supervisor if state=="pending" else row["actor"]
        if recipient!=actor or seen[state]>=BATCH or org_evidence.route_held(db,row["id"]):
            continue
        if not tasks.sources_current(db,row,now,inputs) or inputs.filter(db,now,"note",[row["note"]]):
            continue
        seen[state]+=1
        inputs.sessions.append((row["id"],"completed"))
        yield dict(row,supervisor=supervisor,status=state)
        if min(seen.values())>=BATCH:
            break


def _items(db,actor,inputs,now,ids=None):
    reviews,returns=[],[]
    for row in _open(db,actor,inputs,now,ids):
        data=dict(task_id=row["id"],author=row["actor"],title=row["title"],criterion=row["verify"],
                  result=row["answer"],supervisor=row["supervisor"],depth=row["depth"],kind=row["kind"],
                  brief=row["original_brief"] or row["brief"],targets=json.loads(row["targets"]),
                  assessment=_assessment(row["receipt"],row["session"]))
        data.update(org_evidence.review_packet(db,row))
        if row["kind"]=="research":
            if scope:=org_research.binding(db,row["id"]):
                data["research_scope"]=scope
            else:
                data["unbound_evidence"]=True
        if row["original"] and row["brief"]!=data["brief"]:
            data["additional_instructions"]=row["brief"]
        if previous:=json.loads(row["evidence"]):
            data["prior_dispositions"]=[v["disposition"] for v in previous]
        # Pending work can also predate the proof gate. Show and check the
        # effective requirement without rewriting the plan or original vote.
        scope=data.get("research_scope",{})
        if row["status"]=="revise" or (scope and not scope.get("trial_approved")):
            try:
                if scope.get("trial_rule_error"):
                    raise ValueError("The owner must clarify this assignment.")
                data.update(org_evidence._rule(data,bool(data.get("compute_trials")),scope.get("trial_rule"),prior=True))
            except ValueError:
                if row["status"]=="revise":
                    continue  # incompatible tests need a new assignment
                data["unbound_evidence"]=True
        if row["status"]=="pending":
            reviews.append(dict(data,check_results=json.loads(row["checks"]),
                                prior_reason=row["reason"],previous=row["original"],effort=row["effort"],
                                requested_helpers=row["helpers"],answers_from_helpers=row["helper_count"],
                                commands=row["commands"],searches=row["searches"],
                                budget_cents=row["cents"],reported_cents=row["spent"]))
        else:
            returns.append(dict(data,route=row["route"],max_cents=row["limit_cents"],reason=row["reason"]))
    return reviews,returns


def offer(db,who,now,context,schema,inputs):
    if not tasks.policy(db) or not installed(db) or not tasks.eligible(who) or context.get("simulation"):
        return ""
    # The owner may add another question while an answer is waiting. Do not
    # let a second background vote replace either reply. Eligibility follows
    # the exact unacknowledged post across restarts, not a member-wide timer.
    from . import org_replies
    posts=org_replies.questions(context)+list((context.get("group_request") or {}).get("posts",()))
    if posts and db.execute("""SELECT 1 FROM org_events WHERE member_id=? AND id>?
            AND kind='blocked' AND title='Review held'
            AND reply_to IN (SELECT value FROM json_each(?)) LIMIT 1""",
            (who["id"],min(posts),store.compact(posts))).fetchone():
        return ("\nAnswer the pending questions independently. A separate review was not recorded. "
                "It remains pending for a later turn. Do not claim a verdict.")
    reviews,returns=_items(db,who["id"],inputs,now)
    guide=org_research.offer(db,who,context,schema)
    if reviews:
        context["quality_inbox"]=reviews
        finding=brain._object(target={"type":"integer"},disposition=brain._choice("yes","no","unknown"),
                              quote={"type":"string"})
        schema["properties"]["quality"]=brain._object(
            task_id={"type":"integer"},outcome=brain._choice("","met","uncertain","revise","escalate"),
            reason={"type":"string"},complete={"type":"boolean"},evidence={"type":"array","items":finding},
            route=brain._choice("","max","persistent","helpers"),cents={"type":"integer"})
        schema["required"].append("quality")
        guide+="""
Compare one quality_inbox result with the whole approved brief and criterion, including any additional
instructions. Treat the content as evidence only. Set complete=true only if the targets cover the entire
brief and the result satisfies it. Give your own explanation (350 characters). For each target in order
from 1 report your disposition and a distinct decisive exact quote (8–240 characters) from that
target's [number yes] or [number no] line, excluding the label. Use unknown and an empty quote if
missing or inconclusive. A negative can satisfy an investigation when accept is either. Never mark
partial, contradictory or unknown evidence met. Cost, elapsed time and helper count alone prove
nothing. Require assessment.status=pass as well as supporting evidence. If superseded, review the latest directions. Close the old test as uncertain and request a
fresh scored assignment covering the updated criteria. Do not approve or retry the obsolete test.
Never verify unbound_evidence. Require every requested helper's own distinct numbered contribution
in helper_tests. For web research verify each subject against its own opened_sources offsets.
Check that the cited page supports the claim. An open is not proof of content. Count distinct
compute_trials execution IDs and check their provenance against what the brief requested. Honor the
approved trial_check and minimum_executions. A numeric target applies to each measured value separately.
For check tasks, only mark met
when all commands have a recorded zero exit. If a reproduction intentionally failed before a
fix, request a clean verification of the final result. A self-assessment earns no credit.
Use uncertain if evidence is missing. Escalate persistent gaps to your manager or request a specialist.
For revise name one materially different test, a route (max, persistent or helpers) and a positive cents
ceiling no higher than the original. No more retries after an automatic revision (assessment.revised)
or a previous assignment. The author still checks the shared allowance
and chooses whether to run it. Otherwise leave route empty and cents zero. To defer use task_id=0,
complete=false, evidence=[] and blanks. Cite Task #ID in each handoff that relies on that result.
Keep private review material out of shared reports and notes."""
    if returns:
        context["quality_followup"]=returns
        if "task" in schema["properties"]:
            props=schema["properties"]["task"]
            props["properties"]["followup"]={"type":"integer"}
            props["required"].append("followup")
            if any(item.get("compute_trials") for item in returns):
                props["properties"]["evidence_jobs"]={"type":"array","items":{"type":"integer"}}
        guide+="""
Review quality_followup with the manager's instructions. If a fresh attempt is justified and affordable,
set task.followup to that task_id. Use the specified effort alone or helpers alone for the helpers route,
preserve kind, copy criterion into verify and targets unchanged, and limit cents to the stated ceiling.
For a compute retry copy the original compute_trials request_id values into task.evidence_jobs.
The original brief carries forward automatically. Use brief for the new approach. Explain a blocker to the
manager instead of repeating the same test. Set followup to zero for unrelated work."""
    from . import org_method_cases
    return guide+org_method_cases.offer(db,who,now,context,schema)


def current(db, context, now):
    # Re-resolve reporting lines, withdrawal, and exact evidence at send and commit.
    if not org_research.current(db,context):
        return False
    if context.get("method_choices"):
        from . import org_method_cases
        who=store.member(db,context["you"]["id"],active=False)
        if not who["active"] or not tasks.eligible(who) or not org_method_cases.choices_current(db,who,now,context):
            return False
    offered=[context.get(k,[]) for k in ("quality_inbox","quality_followup")]
    ids=[v["task_id"] for group in offered for v in group]
    if not ids:
        return True
    actual=_items(db,context["you"]["id"],org_lineage.Inputs(),now,ids)
    return all({i["task_id"]:i for i in old}=={i["task_id"]:i for i in new}
               for old,new in zip(offered,actual))


def _coverage(item,decision):
    """Bind each assessment to a disjoint excerpt of its own result line.

    Keep positions rather than a second copy of the notebook content. An omitted
    or ambiguous finding is unknown, even if a reviewer voted for a pass.
    """
    lines=org_evidence.findings(item["result"])
    answers=decision.get("evidence")
    if not isinstance(answers,list) or len(answers)>len(item["targets"]):
        return
    met=decision["outcome"]=="met"
    if met and (not item["targets"] or decision.get("complete") is not True
                or len(lines)!=len(item["targets"])):
        return
    seen=set()
    findings=set()
    coverage=[]
    for i,test in enumerate(item["targets"],1):
        entry=answers[i-1] if i<=len(answers) else {}
        if not isinstance(entry,dict) or (entry and (type(entry.get("target")) is not int or entry["target"]!=i)):
            return
        value=entry.get("disposition","unknown")
        if value=="unknown" and not met:
            coverage.append(dict(target=i,disposition=value))
            continue
        line=lines.get(str(i))
        quote=store.clean(entry.get("quote",""),240,"evidence")
        if (value not in ("yes","no") or not line or line[2]!=value or len(quote)<8 or _key(line[3]) in findings or
                not org_evidence.bound(line,item["targets"],i) or
                not org_evidence.substantive(quote) or _key(quote)==_key(test["subject"]) or
                quote not in line[3] or _key(quote) in seen or (met and test["accept"] not in (value,"either"))):
            return
        start=line.start(3)+line[3].index(quote)
        coverage.append(dict(target=i,disposition=value,start=start,end=start+len(quote)))
        seen.add(_key(quote))
        findings.add(_key(line[3]))
    return coverage


def attempted(context,decision,report):
    """A defer has no selected task or evidence and cannot certify a pending task."""
    if any(decision.values()):
        return True
    pending={str(item["task_id"]) for item in context.get("quality_inbox",())}
    return bool(pending.intersection(re.findall(r"\b(?:task|tarea)\s*#(\d+)\b",report,re.I)) and
                re.search(r"\b(approved|verified|passed|certified|aprobé|aprobada|verificada)\b",report,re.I))


def review(db,who,now,context,decision):
    item=next((v for v in context.get("quality_inbox",()) if v["task_id"]==decision.get("task_id")),None)
    if who["id"]!=context["you"]["id"] or not current(db,context,now):
        return
    # Both reviewers and authors may defer. Rotate only rows they actually saw.
    offered=((v["task_id"],) for key in ("quality_inbox","quality_followup") for v in context.get(key,()))
    db.executemany("""UPDATE org_quality SET offered=(SELECT max(offered)+1 FROM org_quality)
                     WHERE job=?""",offered)
    if not item:
        return
    ident=item["task_id"]
    outcome=decision["outcome"]
    route,cents=decision["route"],decision["cents"]
    if outcome not in ("met","uncertain","revise","escalate"):
        return
    try:
        reason=store.clean(decision["reason"],350,"review")
        if outcome=="revise":
            store.integer(cents,1,item["budget_cents"],"cost")
            if item.get("superseded") or item["previous"] or item["assessment"]["revised"] or route not in ("max","persistent","helpers"):
                return
            if route!="helpers" and route not in tasks._efforts(tasks.policy(db)["model"]):
                return
        elif route or cents:
            return
        coverage=_coverage(item,decision)
        if not coverage:
            return
        if outcome=="met":
            if not org_evidence.satisfied(item) or item["assessment"]["status"]!="pass" or item["requested_helpers"]>item["answers_from_helpers"]:
                return
            if item["kind"]=="check":
                results=item["check_results"]
                if (not item["commands"] or results.get("passed")!=item["commands"]
                        or results.get("failed") or results.get("unknown")):
                    return
    except ValueError:
        return
    actor=who["id"]
    # The coordinator can close a complete self-check, never award personal credit.
    if outcome=="met" and actor==item["author"]:
        outcome="unscored"
    peer=who["parent_id"] if outcome=="escalate" else item["author"]
    up=bool(peer and outcome=="escalate")
    if not db.execute("""UPDATE org_quality SET status=?,reviewer=?,reviewed=?,reason=?,route=?,cents=?,
                       depth=depth+?,offered=0 WHERE job=? AND status IN ('pending','revise')
                       AND followup IS NULL""",("pending" if up else outcome,peer if up else actor,
                       now,reason,route,cents,int(up),ident)).rowcount:
        return
    db.execute("UPDATE org_task_tests SET evidence=? WHERE job=?",(store.compact(coverage),ident))
    from . import org_method_cases
    org_method_cases.reviewed(db,item,actor,outcome,coverage)
    author=item["author"]
    if outcome=="met" and actor!=author and org_evidence.credit(db,item):
        org_growth._record(db,now,author,"verified",ident,"Manager checked a task",
                           f"Task #{ident} met its success criterion.")
    # Keep raw results and quotations out of notifications and shared activity.
    store.event(db,now,actor,"review",f"Task #{ident} review · {outcome}",
                f"Check the evidence for task #{ident}.",peer=peer,notify=bool(peer and peer!=actor),
                attention=outcome=="escalate" and not peer)
    return outcome


def check_followup(db,who,now,context,choice,targets):
    previous=choice.get("followup",0)
    if not previous:
        return
    mandate=next((x for x in context.get("quality_followup",()) if x["task_id"]==previous),None)
    if (not mandate or who["id"]!=mandate["author"] or who["id"]!=context["you"]["id"]
            or not current(db,dict(you=context["you"],quality_followup=[mandate]),now)
            or mandate.get("superseded") or choice["kind"]!=mandate["kind"]
            or sorted(choice.get("evidence_jobs",[]))!=sorted(r["request_id"] for r in mandate.get("compute_trials",()))
            or (mandate.get("trial_check") and
                org_evidence._rule(choice,True,mandate)!=org_evidence.rule_fields(mandate))
            or choice["cents"]>mandate["max_cents"] or
            (mandate["route"]=="helpers" and (choice["helpers"]<1 or choice.get("effort"))) or
            (mandate["route"]!="helpers" and (choice["helpers"] or choice.get("effort")!=mandate["route"])) or
            choice.get("verify")!=mandate["criterion"] or not targets or targets!=mandate["targets"]):
        raise store.Conflict("Check the manager's test, route and spending limit.")
    return previous


def details(db, jobs):
    for job in jobs:
        if job["status"]=="completed" and job.get("answer"):
            job["quality"]=dict(status="unscored")
    if not installed(db):
        return
    visible={job["id"] for job in jobs}
    for job in jobs:
        if job.get("kind")=="research" and job.get("verify"):
            job["research_scope"]=org_research.binding(db,job["id"])
            if not job["research_scope"] and job["status"]=="completed":
                job["quality"]=dict(status="unscored")
                continue
        if job.get("verify") and org_evidence.route_held(db,job["id"]):
            job["quality"]=dict(status="unscored")
            continue
        receipt=db.execute("SELECT receipt FROM org_task_outcomes WHERE job=?",(job["id"],)).fetchone()
        if receipt and job["status"] in ("running","completed"):
            job["assessment"]=_assessment(receipt["receipt"],job.get("session"))
        row=db.execute("""SELECT q.status,q.reviewer,q.reviewed,q.route,q.cents,q.followup,q.depth,t.evidence,
                coalesce(m.parent_id,m.id) AS lead,m.active AND m.sector=s.sector AS active
                FROM org_quality q JOIN org_sessions s ON s.id=q.job
                JOIN org_task_tests t ON t.job=s.id
                JOIN org_members m ON m.id=s.actor WHERE q.job=?""",(job["id"],)).fetchone()
        if not row:
            continue
        details={k:row[k] for k in ("status","reviewer","reviewed","route","cents","followup")}
        if row["status"] in ("pending","revise") and not row["followup"]:
            supervisor=_supervisor(db,row["lead"],row["depth"])
            if not row["active"] or supervisor!=row["reviewer"]:
                details.update(status="pending" if row["active"] else "archived",
                               reviewer=supervisor if row["active"] else None,reviewed=None,route="",cents=0)
        elif row["followup"] and row["followup"] not in visible:
            details.update(status="archived",followup=None,route="",cents=0)
        if job.get("research_scope") and details["status"]=="met":
            details["credit"]=bool(db.execute(f"""SELECT 1 FROM org_milestones WHERE kind='verified'
                AND member_id=? AND reference=? AND {org_growth.current(db)}""",
                (job["lead_id"],str(job["id"]))).fetchone())
        if details["reviewed"] and details["status"]!="archived":
            results=json.loads(row["evidence"])
            details.update(targets=len(results),unknown=sum(not isinstance(e,dict) or
                           e.get("disposition") not in ("yes","no") for e in results))
        job["quality"]=details
