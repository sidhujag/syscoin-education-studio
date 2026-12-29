"""Generate pre-existing numerical trial, review and usage records in tests only.

The original diagnostics include failed runs, timing controls and transfers
of credit between versions. Produce those rows outside the application and
use Studio's own current scope and evidence checks when reading them.
"""
import json
from math import fsum, isclose
import re
from statistics import median
from time import perf_counter_ns

from studio import org_economy as eco, org_reference_sources as origins, org_skill_ops as ops
from studio import org_skills as skills, org_store as store, org_tool_review


def run(steps, values):
    series = values
    for op in steps[:-1]:
        if op == "sort":
            series = sorted(series)
        elif op == "absolute":
            series = [abs(n) for n in series]
        else:
            if len(series) < 2 or op == "change_percent" and 0 in series[:-1]:
                raise ValueError("A change needs two values and percentage changes need nonzero bases.")
            series = [ops.number(b-a if op == "delta" else 100*(b-a)/abs(a))
                      for a,b in zip(series, series[1:])]
    reduce = {"min": min, "max": max, "median": median, "sum": fsum,
              "mean": lambda ns: fsum(ns)/len(ns), "spread": lambda ns: max(ns)-min(ns)}
    return ops.number(reduce[steps[-1]](series))


def measure(field, steps, values):
    """Time the reducer pipeline, excluding data access, storage and model latency."""
    ops.validate(field, steps)
    samples = []
    value = None
    for _ in range(ops.REPEATS):
        start = perf_counter_ns()
        try:
            value = run(steps, values)
        except ValueError:
            return None, []
        samples.append(perf_counter_ns()-start)
    return value, samples


def unit(field, steps):
    return "percent" if "change_percent" in steps else ops.FIELDS[field]


def action(**changes):
    return dict(dict(action="",id=0,revision=0,name="",intent="",field="",steps=[],example=[],
                     expected=0,refs=[],reason=""),**changes)


def _measure(db, row, actor, phase, values, expected, now, *, binding=None, request=None, turn=0):
    """Persist a positive or negative measurement, including the actual timing samples."""
    steps = json.loads(row["steps"])
    value, times = measure(row["field"],steps,values)
    # Preserve the zero representation of the historical receipts.
    if expected==0:
        expected=0.0
    if value==0:
        value=0.0
    ok = value is not None and (expected is None or isclose(value,expected,abs_tol=1e-9,rel_tol=1e-9))
    baseline = None
    if phase=="review" and row["parent"]:
        previous = skills._version(db,row["id"],row["parent"])
        if row["field"]==previous["field"] and skills._verified(db,previous):
            before,prior = measure(previous["field"],json.loads(previous["steps"]),values)
            baseline = store.compact(dict(revision=previous["revision"],digest=previous["digest"],
                observed=before,ok=before is not None and isclose(before,expected,abs_tol=1e-9,rel_tol=1e-9),
                elapsed_ns=median(prior) if prior else None))
    payload = binding if binding is not None else values
    artifact = ops.digest([row["digest"],payload,expected,value,ok])
    trial=db.execute("""INSERT INTO org_skill_trials(skill,revision,digest,actor,phase,inputs,expected,observed,
                elapsed_ns,timings,ok,artifact,request,created,baseline) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
               (row["id"],row["revision"],row["digest"],actor,phase,store.compact(payload),expected,value,
                median(times) if times else None,store.compact(times),int(ok),artifact,request,now,baseline)).fetchone()[0]
    from studio import org_expenses
    org_expenses.bind(db,now,f"tool:{trial}","tool_runs",actor,
                      parent_ref=f"turn:{turn}" if turn else "")
    return value,ok,artifact


def _propose(db, who, now, action, context):
    actor = who["id"]
    if action["action"]=="propose_studio":
        org_tool_review.path(db,actor)
    name = store.clean(action["name"],48,"tool name")
    intent = store.clean(action["intent"],120,"tool intent")
    if not re.fullmatch("[a-z][a-z0-9_]{2,47}",name) or not re.fullmatch(r"[\w ,.-]+",intent):
        raise ValueError("Use a lowercase name and a short plain description.")
    field,steps = action["field"],action["steps"]
    values,expected = skills._example(action,field)
    digest = ops.validate(field,steps)
    if db.execute("""SELECT count(*) FROM org_skill_versions v JOIN org_skills s ON s.id=v.skill
                  WHERE s.author=%s AND v.state IN ('pending','checked')""",(actor,)).fetchone()[0]>=3:
        raise ValueError("Finish the pending tool reviews first.")
    if action["id"] == 0 and action["revision"] == 0:
        if db.execute("SELECT 1 FROM org_skills WHERE sector=%s AND name=%s",(who["sector"],name)).fetchone():
            raise ValueError("That team name already has a version history.")
        citations=origins.copied(db,context,"skill",None,name=name,intent=intent)
        ident = db.execute("INSERT INTO org_skills(author,sector,name) VALUES(%s,%s,%s) RETURNING id",
                           (actor,who["sector"],name)).fetchone()[0]
        revision,parent = 1,0
    else:
        old = skills._version(db,action["id"],action["revision"])
        ident,parent = old["id"],old["active"]
        latest = db.execute("SELECT max(revision) FROM org_skill_versions WHERE skill=%s",(ident,)).fetchone()[0]
        if (old["author"] != actor or old["sector"] != who["sector"] or old["name"] != name
                or old["state"] in skills._REVIEW or old["revision"] != latest):
            raise ValueError("Revise only your latest settled version under the same name.")
        revision = latest+1
        citations=origins.copied(db,context,"skill",old,name=name,intent=intent)
    db.execute("""INSERT INTO org_skill_versions(skill,revision,parent,intent,field,steps,digest,state,created,due)
                VALUES(%s,%s,%s,%s,%s,%s,%s,'pending',%s,%s)""",
               (ident,revision,parent,intent,field,store.compact(steps),digest,now,now))
    origins.bind(db,"skill",ident,revision,citations)
    row = skills._version(db,ident,revision)
    if action["action"]=="propose_studio":
        org_tool_review.start(db, "skill", ident, revision, actor, digest)
        db.execute("""INSERT INTO org_skill_decisions(skill,revision,actor,decision,reason,digest,created)
                    VALUES(%s,%s,%s,'propose_studio','Requested Studio use.',%s,%s)""",
                   (ident,revision,actor,digest,now))
    _,ok,_ = _measure(db,row,actor,"author",values,expected,now)
    if not ok:
        _close(db,row,"failed")
    return f"Skill #{ident} v{revision} " + ("awaits an independent check." if ok else "failed its example.")


def _close(db,row,state):
    db.execute("UPDATE org_skill_versions SET state=%s,due=0 WHERE skill=%s AND revision=%s",
               (state,row["id"],row["revision"]))


def _review(db, actor, row):
    reviewer = skills._awaiting(db,row) if row["state"] in skills._REVIEW else skills._reviewer(db,row)
    if actor == row["author"] or reviewer != actor:
        raise ValueError("Only the independent current reviewer can make this decision.")


def _test(db, who, now, row, action):
    actor = who["id"]
    _review(db,actor,row)
    if (row["state"] not in skills._REVIEW or row["parent"]!=row["active"]
            or row["studio"] and (row["state"]!="pending" or not skills._participants(db,row,actor))):
        raise ValueError("Choose a pending version.")
    values, expected = skills._example(action,row["field"])
    prior = db.execute("""SELECT actor,inputs FROM org_skill_trials WHERE skill=%s AND revision=%s
                         AND phase!='run'""",(row["id"],row["revision"])).fetchall()
    if any(actor==r[0] or sorted(json.loads(r[1]))==sorted(values) for r in prior):
        raise ValueError("The reviewer must supply a different example once.")
    _,ok,_ = _measure(db,row,actor,"review",values,expected,now)
    if ok:
        db.execute("""UPDATE org_skill_versions SET state='checked',due=%s,offers=0
                      WHERE skill=%s AND revision=%s""",(now,row["id"],row["revision"]))
    else:
        _close(db,row,"failed")
    return f"Skill #{row['id']} v{row['revision']} " + (
        "passed independent testing. Promotion needs a separate decision." if ok else "failed independent testing.")


def adopt(db, actor, now, id, revision, decision, reason):
    """Explicit manager approval or rollback of a pinned, independently tested revision."""
    skills._member(db,actor)
    row = skills._version(db,id,revision)
    requested = row["studio"]
    if decision!="withdraw_studio" or actor!=row["author"]:
        _review(db,actor,row)
    reason = store.clean(reason,240,"decision reason")
    if decision=="withdraw_studio" and requested and not skills._decision(db,row,decision):
        if row["state"] in skills._REVIEW:
            _close(db,row,"rejected")
        outcome = "withdrawn from Studio sharing"
    elif decision == "rollback" and row["active"] == revision and row["state"] == "approved":
        restore = row["parent"]
        if restore:
            previous = skills._version(db,id,restore)
            if not skills._approved(db,previous):
                restore = 0
        db.execute("UPDATE org_skills SET active=%s WHERE id=%s",(restore,id))
        _close(db,row,"rolled_back")
        outcome = f"rolled back to v{restore}" if restore else "disabled"
        # No pending change may silently reintroduce a withdrawn base version.
        db.execute("""UPDATE org_skill_versions SET state='superseded',due=0 WHERE skill=%s
                      AND state IN ('pending','checked')""",(id,))
    elif decision=="reject" and row["state"] in skills._REVIEW:
        _close(db,row,"rejected")
        outcome = "rejected"
    elif (decision==("promote_studio" if requested else "promote") and row["state"]=="checked"
          and row["parent"]==row["active"] and (not requested or skills._participants(db,row,actor))
          and skills._verified(db,row,reviewer=skills._reviewer(db,row))):
        pending = skills._remaining(db,row) if requested else ()
        if len(pending)>1:
            decision = "endorse"
            outcome = f"endorsed. Next review by {pending[1]}"
            db.execute("UPDATE org_skill_versions SET offers=0,due=%s WHERE skill=%s AND revision=%s",
                       (now,id,revision))
        else:
            db.execute("UPDATE org_skills SET active=%s WHERE id=%s",(revision,id))
            _close(db,row,"approved")
            outcome = "approved for Studio use" if requested else "approved for team use"
    else:
        raise ValueError("This decision lacks a current independent check or the version changed.")
    if decision in ("promote","promote_studio","rollback"):
        eco.retire_version(db,actor,now,id,row["active"])
    db.execute("""INSERT INTO org_skill_decisions(skill,revision,actor,decision,reason,digest,created)
                  VALUES(%s,%s,%s,%s,%s,%s,%s)""",(id,revision,actor,decision,reason,row["digest"],now))
    return f"Skill #{id} v{revision} {outcome}."


def call(db, actor, now, id, revision, refs, *, turn=0, call_id=""):
    """Run a currently approved tool. A repeated delivery returns the same result once."""
    row = skills._executable(db,actor,id,revision)
    values, source = ops.resolve(db,actor,row["field"],refs)
    binding = skills._binding(db,actor,row,refs,source)
    request = ops.digest([actor,turn,call_id]) if turn and call_id else None
    saved = request and db.execute("SELECT * FROM org_skill_trials WHERE request=%s",(request,)).fetchone()
    if saved:
        if (saved["skill"] != id or saved["revision"]!=revision or saved["inputs"]!=store.compact(binding)
                or saved["digest"]!=row["digest"]):
            raise ValueError("The recorded call and the current inputs differ.")
        value,ok,artifact = saved["observed"],bool(saved["ok"]),saved["artifact"]
    else:
        value,ok,artifact = _measure(db,row,actor,"run",values,None,now,binding=binding,request=request,turn=turn)
    return dict(skill_id=id,revision=revision,ok=ok,value=value,unit=unit(row["field"],json.loads(row["steps"])),
                refs=refs,artifact_sha256=artifact)


def session_tools(db, job, *, start=None):
    """Pin the exact authorized inventory on first send, including across worker restarts."""
    if start is not None:
        offered = skills.discover(db,job["actor"],job["title"]+" "+job["brief"],start)
        if offered:
            db.execute("INSERT INTO org_skill_sessions VALUES(%s,%s)",(job["id"],store.compact(offered)))
        return offered
    row = db.execute("SELECT offered FROM org_skill_sessions WHERE job=%s",(job["id"],)).fetchone()
    if not row:
        return []
    # Do not add newly granted tools to a running task. Recheck existing pins.
    result = []
    for pin in json.loads(row[0]):
        try:
            version = skills._executable(db,job["actor"],pin["id"],pin["revision"])
        except ValueError:
            continue
        if version["digest"]==pin["digest"]:
            shared=version["studio"] and skills._member(db,job["actor"])["sector"]!=version["sector"]
            result.append(skills._show(db,version,shared=shared or pin.get("scope")=="studio"))
    return result


def offer(db, who, context, now):
    from studio import org_readers
    if context.get("simulation") or org_readers.reading(who):
        return ""
    actor = who["id"]
    if skills.installed(db):
        pending = []
        for row in db.execute(skills._JOIN+""" WHERE v.state IN ('pending','checked')
                                       ORDER BY v.offers,v.due,v.created,s.id"""):
            if card := skills._review_card(db,actor,row):
                pending.append(card)
            if len(pending)==2:
                break
        if pending:
            context["skill_review"] = pending
        skills.select(db,who,context,now)
        if history := skills.recent(db,actor,now):
            context["skill_measurements"] = history
        own = [skills._own_card(db,who,skills._version(db,row["id"],row["revision"]))
               for row in db.execute("""SELECT s.id,v.revision
                 FROM org_skills s JOIN LATERAL (SELECT revision,created FROM org_skill_versions
                     WHERE skill=s.id ORDER BY revision DESC LIMIT 1) v ON true
                 WHERE s.author=%s ORDER BY v.created DESC,s.id LIMIT 4""",(actor,))]
        if own:
            context["my_skills"] = own
    return context


def apply(db, who, context, entry, now):
    actor = who["id"]
    if context.get("simulation"):
        return None
    for row in context.get("skill_review",()):
        db.execute("""UPDATE org_skill_versions SET offers=CASE WHEN last_reviewer=%s THEN offers+1 ELSE 1 END,
                    due=%s,last_reviewer=%s WHERE skill=%s AND revision=%s AND state IN ('pending','checked')
                    AND (last_reviewer!=%s OR due<=%s)""",(actor,now+3600,actor,row["id"],row["revision"],actor,now))
    if not entry.get("action"):
        return None
    try:
        if entry.keys() != action().keys():
            raise ValueError("Invalid skill fields.")
        live = skills._member(db,actor)
        if live["sector"] != who["sector"] or live["parent_id"] != who["parent_id"]:
            raise ValueError("The team changed.")
        choice = entry["action"]
        if choice in ("propose","propose_studio"):
            return _propose(db,live,now,entry,context)
        row = skills._version(db,entry["id"],entry["revision"])
        if choice=="test":
            return _test(db,live,now,row,entry)
        if choice=="run":
            if not any(m["id"]==row["id"] and m["revision"]==row["revision"] for m in context.get("skills",())):
                raise ValueError("Choose a tool offered for this task.")
            output = call(db,actor,now,row["id"],row["revision"],entry["refs"])
            if context.get("group_request"):
                return ("A local calculation ran. Measurements stay private." if output["ok"] else
                        "The local calculation could not compute a value.")
            if row["studio"]:
                outcome = "ran" if output["ok"] else "could not compute a value"
                return f"Skill #{row['id']} v{row['revision']} {outcome}. See your private measurements."
            return "Skill result "+store.compact(output)
        return adopt(db,actor,now,row["id"],row["revision"],choice,entry["reason"])
    except ValueError as error:
        return store.Held("Skill held. "+str(error))


def _control_cases(trial,goal):
    # A largest adjacent gap can equal the overall spread on every random case.
    # These fixed controls distinguish the goals, including on binary pass data.
    cases = ([[1,1],[0,1,0],[0,1,1],[1,0]] if trial["field"]=="lookup_pass"
             else [[1,7,11,4],[11,1,7,4]])
    if goal!="largest_gap":
        cases.append([1])
    return cases


def _prior(db,trial,objective):
    # A rollback can reactivate a revision older than the latest receipt.
    previous = db.execute("""SELECT * FROM org_contributions WHERE consumer=%s AND code=%s
                     ORDER BY withdrawn IS NOT NULL DESC,revision=%s DESC,id DESC LIMIT 1""",
                     (trial["actor"],trial["digest"],trial["revision"])).fetchone()
    if not previous:
        return None
    measured = json.loads(previous["measurement"])
    if measured["objective"]!=objective:
        raise ValueError("This use was already evaluated for a different objective.")
    if (previous["withdrawn"] is not None or previous["trial"]>=trial["trial_id"]
            or previous["skill"]!=trial["id"] or previous["revision"]>trial["revision"]
            or previous["created"]>trial["at"] or previous["field"]!=trial["field"]
            or measured["outcome"] not in eco._WIN):
        return previous
    old = db.execute("SELECT * FROM org_skill_trials WHERE id=%s",(previous["trial"],)).fetchone()
    if not old or old["artifact"]!=previous["artifact"] or not skills._intact(old,dict(digest=previous["code"])):
        return previous
    refs = json.loads(old["inputs"])[0]
    if set(refs)==set(trial["refs"]):
        return previous
    # A separately approved successor with the same calculation still
    # needs a new independent use. A clone under another name never counts.
    if previous["revision"]<trial["revision"]:
        return None
    # For the same revision require a retired benchmark and newly started
    # executions. Retrying another old sample cannot restore the credit.
    retired = db.execute("""SELECT max(coalesce(n.withdrawn_at,s.created_at))
          FROM org_compute j JOIN org_notes n ON n.id=j.note
          LEFT JOIN org_notes s ON s.id=n.superseded_by
          WHERE j.id =ANY(%s::bigint[])""",(refs,)).fetchone()[0]
    if retired is None:
        return previous
    fresh = db.execute("""SELECT count(*) FROM org_compute WHERE started>=%s
           AND id =ANY(%s::bigint[])""",(retired,trial["refs"])).fetchone()[0]
    return None if fresh==len(trial["refs"]) else previous


def adopt_use(db,actor,now,trial_id,objective,reason):
    from tests import numeric_comparison as checks
    if not store.settings(db)["enabled"]:
        raise ValueError("Studio is stopped.")
    if objective not in checks.OBJECTIVES:
        raise ValueError("Use a supported outcome check.")
    reason = store.clean(reason,180,"adoption reason")
    trial,version,reviewer = eco._use(db,actor,trial_id)
    if trial["at"]>now:
        raise ValueError("The trial is not available yet.")
    prior = _prior(db,trial,objective)
    if prior:
        return eco.receipt(db,now,prior["id"])
    task = ops.digest([actor,version["field"],objective])
    leader = eco._winners(db,tasks={task}).get(task)
    baseline = leader["id"] if leader else None
    previous = skills.trial(db,actor,leader["trial"]) if leader else None
    excluded = {tuple(sorted(json.loads(r[0]))) for r in db.execute(
        """SELECT inputs FROM org_skill_trials WHERE skill=%s AND revision=%s AND phase!='run'""",
        (version["id"],version["revision"]))}
    excluded.add(tuple(sorted(trial["inputs"])))
    controls = _control_cases(trial,objective)
    passed,total = checks._quality(trial["steps"],objective,controls),len(controls)
    measurement = checks.compare(trial,previous if passed==total else None,objective,task,excluded)
    measurement.update(control_passed=passed,control_checks=total)
    if passed!=total:
        measurement.update(quality=False,outcome="quality_failed")
    proof = eco._proof(trial,version["author"],reviewer,task,baseline,measurement)
    ident = db.execute("""INSERT INTO org_contributions(trial,consumer,author,reviewer,sector,skill,revision,
                       name,field,code,artifact,task,baseline,measurement,proof,created)
                       VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                       (trial_id,actor,version["author"],reviewer,version["sector"],trial["id"],trial["revision"],
                        trial["name"],trial["field"],trial["digest"],trial["artifact_sha256"],task,baseline,
                        store.compact(measurement),proof,now)).fetchone()[0]
    if measurement["outcome"] in eco._WIN:
        # A restored tool needs a fresh Aster decision for a displaced grant.
        db.execute("UPDATE org_priority_grants SET closed=%s WHERE task=%s AND closed IS NULL",(now,task))
    eco._log(db,actor,now,"evaluate",ident,reason)
    return eco.receipt(db,now,ident)
