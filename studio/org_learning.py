"""Versioned, internal studies. The caller authenticates the actor and owns the transaction.

act(db, now, actor, data) is the only input path. The caller retains request receipts.
view, get, lessons and summary are read-only and always check current community evidence.
tick persists time and evidence transitions. No member action grants funds, promotes
anyone, signs a human up, writes a shared memory or executes an experiment externally.
"""

from . import org_roster
from decimal import Decimal
from hashlib import sha256
import json
import re
from unicodedata import normalize

from . import org_community, org_developers as developers, org_expenses, org_store as store, org_study_evidence as pins, org_study_expenses

MAX = 2**53-1
COUNT = 10**9
METRICS = ("onboarding_completion","return_7d","question_resolution","repeat_questions")
OPEN = ("proposed","running","review")
_DECISIONS = {"adopt":"kept","revise":"revised","reject":"stopped"}
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS org_studies(
        id INTEGER PRIMARY KEY, revision INTEGER NOT NULL DEFAULT 1,
        author TEXT NOT NULL REFERENCES org_members(id), lead TEXT NOT NULL REFERENCES org_members(id),
        scope TEXT NOT NULL, metric TEXT NOT NULL, source TEXT NOT NULL, design TEXT NOT NULL,
        start INTEGER NOT NULL, end INTEGER NOT NULL, created INTEGER NOT NULL, updated INTEGER NOT NULL,
        status TEXT NOT NULL DEFAULT 'proposed', started INTEGER, predeclared INTEGER,
        assigned TEXT NOT NULL DEFAULT '[]', round INTEGER NOT NULL DEFAULT 1,
        contested INTEGER NOT NULL DEFAULT 0, receipt TEXT NOT NULL DEFAULT '',
        decision TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '',
        lesson TEXT NOT NULL DEFAULT '', shared INTEGER NOT NULL DEFAULT 0)""",
    """CREATE INDEX IF NOT EXISTS org_study_windows ON org_studies(scope,metric,status,start,end)""",
    """CREATE TABLE IF NOT EXISTS org_study_samples(
        study INTEGER NOT NULL REFERENCES org_studies(id), ref TEXT NOT NULL, dedup TEXT UNIQUE NOT NULL,
        numerator INTEGER NOT NULL, denominator INTEGER NOT NULL, missing INTEGER NOT NULL,
        cost_micros INTEGER, observed INTEGER NOT NULL, PRIMARY KEY(study,ref))""",
    """CREATE TABLE IF NOT EXISTS org_study_costs(
        study INTEGER PRIMARY KEY REFERENCES org_studies(id), ref TEXT NOT NULL, dedup TEXT UNIQUE NOT NULL,
        cost_micros INTEGER NOT NULL, observed INTEGER NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS org_study_history(
        study INTEGER NOT NULL REFERENCES org_studies(id), revision INTEGER NOT NULL,
        at INTEGER NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL, round INTEGER NOT NULL,
        decision TEXT NOT NULL, reason TEXT NOT NULL, receipt TEXT NOT NULL, evidence_ref TEXT NOT NULL, lesson TEXT NOT NULL,
        PRIMARY KEY(study,revision))""",
)
_FIELDS = {
    "propose":{"title","hypothesis","subject","metric","source","method","baseline","minimum","threshold",
               "stop_rule","lead_id","collaborators","start","end","budget_micros","direction","prior_id",
               "artifact","consequential","tools","cases","stop_loss","baseline_ref"},
    "start":{"reviewers"},
    "observe":{"numerator","denominator","missing","source_ref","cost_micros","expense_ref","allocation_micros"},
    "review":{"decision","reason","receipt","evidence_ref"},
    "challenge":{"reason"},
    "resolve":{"reason","reviewers"},
    "decide":{"decision","reason","lesson","share"},
    "share":set(),
    "stop_study":{"reason"},
}


def installed(db) -> bool:
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_studies'").fetchone())


def install(db) -> None:
    for stmt in _SCHEMA:
        db.execute(stmt)
    org_expenses.install(db)
    org_study_expenses.install(db)


def _digest(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def _key(text):
    return " ".join(normalize("NFKC",text).casefold().split())


def _amount(value):
    return None if value is None else store.integer(value,0,MAX,"cost in USD micros")


def _percent(value):
    if type(value) not in (float,int) or not 0<value<=100 or Decimal(str(value))*100%1:
        raise ValueError("Choose a positive percentage point change up to 100 with at most two decimals.")
    return value


def _boolean(value):
    if type(value) is not bool:
        raise ValueError("Choose true or false.")
    return value


def _strings(value, limit, label):
    if not isinstance(value,list) or len(value)>8:
        raise ValueError(f"Choose at most eight {label}.")
    entries=[store.clean(v,limit,label) for v in value]
    if len({_key(v) for v in entries})!=len(entries):
        raise ValueError(f"Choose distinct {label}.")
    return entries


def _ref(value):
    ref=store.clean(value,100,"evidence reference")
    if not re.fullmatch(r"[\w][\w .:/#-]{1,99}",ref) or "://" in ref:
        raise ValueError("Use a short aggregate reference without a URL or personal details.")
    return ref


def _member(db, actor, *, simulation=False):
    if not isinstance(actor,str):
        raise PermissionError()
    person=store.member(db,actor,active=False)
    if not person["active"] or (person["reading_project"] is not None and not simulation):
        raise PermissionError()
    return person


def _can_manage(db, actor, row):
    if actor in (org_roster.coordinator(db),row["lead"]):
        return True
    parent=store.member(db,row["lead"],active=False)["parent_id"]
    return parent==actor


def _sample(data):
    d=store.integer(data.get("denominator"),0,COUNT,"denominator")
    n=store.integer(data.get("numerator"),0,d,"numerator")
    missing=store.integer(data.get("missing",0),0,COUNT-d,"missing outcomes")
    if not d and not missing:
        raise ValueError("Record a known denominator or a missing outcome.")
    return dict(numerator=n,denominator=d,missing=missing)


def metrics(kind):
    return (developers.METRIC,) if kind==developers.KIND else METRICS


def _community(db, subject, metric, now):
    if not org_community.installed(db):
        raise ValueError("Choose a live community project and a supported metric.")
    project=db.execute("""SELECT p.id,p.started,p.kind,p.baseline,b.kind AS prior_kind,b.started AS prior_start
        FROM org_community_projects p LEFT JOIN org_community_projects b ON p.baseline=b.id
        WHERE p.id=? AND p.started<=?""",(subject,now)).fetchone()
    week=org_community.WEEK
    if (not project or metric not in metrics(project["kind"])
            or (metric=="onboarding_completion" and project["kind"]!="es-zksys")
            or now>=project["started"]+org_community._enrollment(project["kind"])):
        raise ValueError("Choose the matching project during initial enrollment.")
    if (project["baseline"] and (project["prior_kind"]!=project["kind"]
            or project["prior_start"]+2*week>project["started"])):
        raise ValueError("The community control must be a completed project of the same type.")
    return dict(start=project["started"],end=project["started"]+2*week,cohort=project["kind"],
                baseline_subject=project["baseline"])


def related(origin,baseline):
    """A later cohort names the earlier group or uses the very same comparison."""
    return bool(baseline and baseline in (origin["subject"],origin["baseline_subject"]))


def _proposal(db, now, actor, data, evidence):
    source=data.get("source")
    if source not in ("owner","community","simulation"):
        raise ValueError("Choose owner, community or simulation evidence.")
    simulated=source=="simulation"
    author=_member(db,actor,simulation=simulated)
    lead=data.get("lead_id",actor)
    if lead=="":
        lead=actor
    team=_strings(data.get("collaborators",[]),100,"collaborators")
    if lead in team:
        raise ValueError("The lead is already part of this study.")
    for person in [lead,*team]:
        _member(db,person,simulation=simulated)
    metric=store.clean(data.get("metric"),64,"metric")
    if not re.fullmatch("[a-z][a-z0-9_]{0,63}",metric):
        raise ValueError("Use a short lowercase metric code.")
    if metric==developers.METRIC and source!="community":
        raise ValueError("Developer retention requires signed exercise evidence.")
    subject=store.clean(data.get("subject"),120,"subject")
    direction=data.get("direction","down" if metric=="repeat_questions" else "up")
    if direction not in ("up","down") or (source=="community" and
            (direction=="down")!=(metric=="repeat_questions")):
        raise ValueError("Check which direction improves this measure.")
    design=dict(title=store.clean(data.get("title"),120,"study title"),
        hypothesis=store.clean(data.get("hypothesis"),600,"hypothesis"),
        subject=subject,unit="percent",direction=direction,collaborators=team,
        threshold=_percent(data.get("threshold")),minimum=store.integer(data.get("minimum"),1,COUNT,"minimum"),
        stop_rule=store.clean(data.get("stop_rule"),300,"stop rule"),
        stop_loss=_percent(data["stop_loss"]) if data.get("stop_loss") is not None else None,
        budget_micros=_amount(data.get("budget_micros")),simulated=simulated,
        consequential=_boolean(data.get("consequential",False)),
        artifact=store.clean(data.get("artifact",""),240,"artifact",optional=True))
    if source=="community":
        if set(data)&{"start","end","baseline","baseline_ref"}:
            raise ValueError("The community source supplies its own windows and comparison.")
        design.update(_community(db,subject,metric,now))
        design["minimum"]=max(design["minimum"],org_community.MIN_PEOPLE)
        if metric==developers.METRIC:
            baseline=evidence.get((design["baseline_subject"],metric),{})
            if baseline.get("status")!="observed" or baseline.get("builds",0)<design["minimum"]:
                raise store.Conflict("Choose a complete, verified developer control at the declared minimum.")
            design.update(consequential=True,guide_digest=developers.plan(db,subject)["guide"])
    else:
        baseline=data.get("baseline")
        if not isinstance(baseline,dict) or set(baseline)-{"numerator","denominator","missing","cost_micros","start","end"}:
            raise ValueError("Provide an aggregate comparison with a denominator.")
        start=store.integer(data.get("start",now),now,now+90*store.DAY,"start")
        end=store.integer(data.get("end",start+14*store.DAY),start+1,start+90*store.DAY,"end")
        comparison=_sample(baseline)
        if "start" in baseline or "end" in baseline:
            begin=store.integer(baseline.get("start"),1,start-1,"comparison start")
            comparison.update(started_at=begin,ended_at=store.integer(baseline.get("end"),begin+1,start,"comparison end"))
        design.update(start=start,end=end,baseline=comparison,
                      baseline_cost_micros=_amount(baseline.get("cost_micros")),
                      baseline_ref=_ref(data["baseline_ref"]) if data.get("baseline_ref") else "")
    if design["artifact"].startswith("guide:"):
        if (simulated or lead!=actor or team or design["end"]-design["start"]>14*store.DAY):
            raise store.Conflict("A guide trial needs one volunteer and a window of at most 14 days.")
    method=dict(method=store.clean(data.get("method"),1200,"method"),
                tools=_strings(data.get("tools",[]),100,"tools"),cases=_strings(data.get("cases",[]),200,"cases"))
    method_key=dict(**method,artifact=design["artifact"])
    if metric==developers.METRIC:
        method_key.update(guide_digest=design["guide_digest"],protocol=developers.RULES)
    fingerprint=_digest(method_key)
    prior=store.integer(data.get("prior_id",0),0,MAX,"previous study")
    version=1
    if prior:
        previous=_row(db,prior)
        old=json.loads(previous["design"])
        if (previous["metric"]!=metric or previous["status"] in (*OPEN,"withdrawn")
                or old["simulated"]!=simulated or previous["source"]!=source):
            raise ValueError("Choose a closed study with the same evidence type and metric.")
        version=old["method_version"]+(fingerprint!=old["method_digest"])
        if (metric==developers.METRIC and old.get("guide_digest")!=design["guide_digest"]
                and method["method"]==old["method"] and design["artifact"]==old["artifact"]):
            raise store.Conflict("An exact repeat needs the original guide. Register a new method for changed text.")
        if fingerprint==old["method_digest"] and previous["decision"]=="adopt":
            origin=_report(db,now,previous,evidence,actor)
            from . import org_experiments, org_guides
            if (not origin["shared"] or origin["end"]>design["start"]
                    or org_experiments._retired(db,now,origin,evidence)
                    or not org_guides.recommendations(db,now,actor)(origin,repeat=True)
                    or old.get("cohort")!=design.get("cohort") or (source=="owner" and old["subject"]!=subject)
                    or (source=="community" and not related(old,design["baseline_subject"]))
                    or any(old[k]!=design[k] for k in ("direction","threshold","minimum","stop_loss","stop_rule"))
                    or (old["consequential"] and not design["consequential"])):
                raise store.Conflict("Use a shared, verified method in a matching later trial.")
            design["adoption"]=dict(id=prior,revision=previous["revision"],receipt=origin["receipt"])
    pins.pin(db,now,actor,design,source,metric,evidence)
    if metric==developers.METRIC:
        developers.bind(db,design)
    if source=="community":
        from . import org_exposure
        org_exposure.register(db,design,metric)
    if design.get("guide_author"):
        # Current guide reads seek exact head/base artifacts, not retired revisions.
        db.execute("""CREATE INDEX IF NOT EXISTS org_guide_trials_artifact
                      ON org_studies(json_extract(design,'$.artifact'),end DESC,id DESC)
                      WHERE json_extract(design,'$.guide_author') IS NOT NULL""")
        db.execute("DROP INDEX IF EXISTS org_guide_trials")
        if db.execute("""SELECT 1 FROM org_studies WHERE status IN ('proposed','running','review')
                AND json_extract(design,'$.artifact')=? AND json_extract(design,'$.guide_author') IS NOT NULL""",
                (design["artifact"],)).fetchone():
            raise store.Conflict("This guide revision already has an open trial.")
    design.update(**method,method_digest=fingerprint,method_version=version,prior_id=prior)
    # A simulation neither occupies a real cohort nor supplies proof about it.
    scope=("simulation:" if simulated else "live:")+_key(subject)
    ident=db.execute("""INSERT INTO org_studies(author,lead,scope,metric,source,design,start,end,created,updated)
        VALUES(?,?,?,?,?,?,?,?,?,?)""",(author["id"],lead,scope,metric,source,store.compact(design),
                                        design["start"],design["end"],now,now)).lastrowid
    db.execute("""INSERT INTO org_study_history VALUES(?,1,?,?,'propose',1,'','','','','')""",
               (ident,now,actor))
    if not simulated:
        org_expenses.bind(db,now,f"study:{ident}","studies",lead)
    return ident


def _row(db, ident):
    row=db.execute("SELECT * FROM org_studies WHERE id=?",(ident,)).fetchone()
    if not row:
        raise store.Conflict("Choose an existing study.")
    return row


def _change(db, row, now, actor, action, *, evidence_ref="", vote="", explanation="", **changes):
    # Only our internal callers choose columns. Revision and history commit together.
    assignments="".join(","+key+"=?" for key in changes)
    saved=db.execute(f"""UPDATE org_studies SET updated=?,revision=revision+1{assignments}
        WHERE id=? AND revision=? AND updated<=?""",
        (now,*changes.values(),row["id"],row["revision"],now))
    if not saved.rowcount:
        raise store.Conflict("Refresh the current study.")
    db.execute("INSERT INTO org_study_history VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (row["id"],row["revision"]+1,now,actor,action,changes.get("round",row["round"]),
         vote or changes.get("decision",""),explanation or changes.get("reason",""),
         changes.get("receipt",row["receipt"]),evidence_ref,changes.get("lesson","")))


def _evidence(db, now, *, new_cohort=False):
    if not new_cohort and not db.execute("SELECT 1 FROM org_studies WHERE source='community' LIMIT 1").fetchone():
        return {}
    return {(e["subject"],e["metric"]):e for e in org_community.evidence(db,now)
            if e["source"]=="community" and e["simulated"] is False}


def _aggregate(entry):
    if not entry:
        return dict(numerator=0,denominator=0,missing=0,status="inconclusive")
    fields=("numerator","denominator","missing","people","status","withdrawn",
            "attempts","first_stops","recorded","started_at","ended_at","observed_at")
    if entry["metric"]==developers.METRIC:
        fields+=("enrolled","builds","reason")
    return {k:entry[k] for k in fields if k in entry}


def measurement_started(sample):
    """Use the first relevant action, even if its outcome is still pending."""
    if not sample:
        return False
    # Joining the onboarding project adds a missing outcome until the person
    # starts and reports a stop or completion. It is not itself an attempt.
    if sample.get("metric") in ("onboarding_completion",developers.METRIC):
        return bool(sample.get("attempts") or sample["denominator"])
    # A return needs a first contribution. Questions count before a reply.
    return bool(sample.get("initial") or sample["denominator"] or sample["missing"])


def _per_success(sample, cost, direction):
    if cost is None or sample["missing"]:
        return None
    count=sample["numerator"] if direction=="up" else sample["denominator"]-sample["numerator"]
    return (cost+count//2)//count if count else None


def _awaiting_cost(row, design, result):
    return (row["source"]=="community" and design["budget_micros"] is not None
            and result["spend_micros"] is None and result["meets_threshold"])


def _sources_current(db, now, row, design, evidence):
    # A study can reuse one method and compare against a different prior
    # cohort. Check both paths without recursion or counting a shared ancestor
    # twice. Each report checks its own pins against its direct inputs.
    pending=[(row,design)]
    checked={}
    while pending:
        study,data=pending.pop()
        origin=data.get("adoption")
        control=pins.control_id(data) if study["source"]=="owner" and data.get("control_pin") else None
        for key in (control,origin and origin["id"]):
            if not key:
                continue
            if key>=study["id"]:
                return False
            if key not in checked:
                prior=db.execute("SELECT * FROM org_studies WHERE id=?",(key,)).fetchone()
                if not prior:
                    return False
                report=_report(db,now,prior,evidence,org_roster.coordinator(db),ancestors=False)
                if report["withdrawn"]:
                    return False
                checked[key]=report
                pending.append((prior,report))
            parent=checked[key]
            if origin and key==origin["id"] and (
                    parent["revision"]!=origin["revision"] or parent["receipt"]!=origin["receipt"]
                    or parent["decision"]!="adopt" or not parent["shared"]
                    or parent["method_digest"]!=data["method_digest"]):
                return False
    return True


def _measure(db, row, design, evidence, now, *, ancestors=True):
    """Exact count comparisons, never percentages rounded for display."""
    community=row["source"]=="community"
    extra={}
    spent=None
    known=0
    if community:
        primary=row["metric"]
        target=design["subject"]
        control=design["baseline_subject"]
        available=metrics(design["cohort"])
        observations={m:evidence.get((target,m)) for m in available}
        previous={m:evidence.get((control,m)) for m in available}
        before=_aggregate(previous[primary])
        after=_aggregate(observations[primary])
        extra["measures"]={m:dict(observed=_aggregate(observations[m]),baseline=_aggregate(previous[m]))
                           for m in available if m!=primary and observations[m]}
        refs=[e["id"] for e in (*previous.values(),*observations.values()) if e]
        extra["withdrawn"]=any(e.get("withdrawn",0) for e in (before,after))
        extra["community_receipts"]=refs
        # The participant ledger has no attributable dollar amounts. A separate
        # owner receipt binds the final total to this study, never to its counts.
        # Older workspaces can be read before their first write installs the table.
        if design["budget_micros"] is not None and db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='org_study_costs'").fetchone():
            cost=db.execute("SELECT * FROM org_study_costs WHERE study=?",(row["id"],)).fetchone()
            if cost:
                known=spent=cost["cost_micros"]
                extra["cost_source"]="owner"
                refs=[*refs,_digest(dict(cost))]
    else:
        samples=[dict(r) for r in db.execute("""SELECT ref,numerator,denominator,missing,cost_micros,observed
            FROM org_study_samples WHERE study=? ORDER BY observed,ref""",(row["id"],))]
        before=design["baseline"]
        after={field:sum(r[field] for r in samples) for field in ("numerator","denominator","missing")}
        known=sum(r["cost_micros"] or 0 for r in samples)
        extra["unknown_costs"]=sum(r["cost_micros"] is None for r in samples)
        if samples and not extra["unknown_costs"]:
            spent=known
        # Older owner studies could choose any metric name. No attestation
        # under this reserved name can stand in for a signed exercise.
        extra.update(reports=len(samples),withdrawn=row["metric"]==developers.METRIC)
        refs=_digest(samples)
    complete=all(r["denominator"]>=design["minimum"] and not r["missing"] and
                   (not community or (r["status"]=="observed" and r["people"]>=design["minimum"]))
                   for r in (before,after))
    # A deliberate community follow-up is useful even if setup failed. Keep
    # the raw count, but never endorse an onboarding guide on that basis.
    if community and design["cohort"]=="es-zksys" and primary=="return_7d":
        if any(not side.get("numerator") or side.get("missing") or side.get("status")!="observed"
               for side in (previous.get("onboarding_completion") or {},observations.get("onboarding_completion") or {})):
            complete=False
            extra["inconclusive_reason"]="No complete setup evidence with successful participants in both groups. Community follow-ups alone cannot validate a guide."
    if community and primary==developers.METRIC:
        sides=(previous[primary],observations[primary])
        if (design.get("protocol")!=developers.RULES or any(side and side.get("archived") for side in sides)
                or (observations[primary] and observations[primary]["guide_digest"]!=design.get("guide_digest"))):
            extra["withdrawn"]=True
        if not complete:
            extra["inconclusive_reason"]=after.get("reason") or before.get("reason") or "The minimum number of distinct builders was not met."
    difference=after["numerator"]*before["denominator"]-before["numerator"]*after["denominator"]
    scale=before["denominator"]*after["denominator"]
    gain=difference if design["direction"]=="up" else -difference
    change=round(100*difference/scale,4) if scale else None
    def reaches(amount,delta):
        return bool(complete and delta*10_000>=int(Decimal(str(amount))*100)*scale)
    result=dict(baseline=before,observed=after,spend_micros=spent,known_spend_micros=known,
        cost_per_success_micros=_per_success(after,spent,design["direction"]),
        baseline_cost_per_success_micros=_per_success(before,design.get("baseline_cost_micros"),design["direction"]),
        change_pp=change,complete=complete,meets_threshold=reaches(design["threshold"],gain) if complete else None,
        regression=bool(design["stop_loss"] and reaches(design["stop_loss"],-gain)),**extra)
    if community and primary==developers.METRIC and complete:
        # Raising the return rate by losing first-time builders is not a win.
        if (after["builds"]<before["builds"] or
                after["builds"]*before["enrolled"] < before["builds"]*after["enrolled"]):
            result.update(meets_threshold=False, completion_regressed=True)
    if (not pins.current(db,now,row,design,evidence)
            or (ancestors and not _sources_current(db,now,row,design,evidence))):
        result["withdrawn"]=True
    if (design.get("tutorial_revision") and row["predeclared"] and not result["withdrawn"]
            and row["decision"]!="stop" and row["status"]!="withdrawn"):
        from . import org_exposure
        result["exposure"]=org_exposure.summary(db,row,design,now)
    # A cumulative settlement can change after the signed sample. Show
    # current costs everywhere, but only a declared budget makes the new
    # amount a condition of the original evidence and votes.
    signed=result
    delta,unsettled=org_study_expenses.adjustment(db,row["id"])
    if delta or unsettled:
        known+=delta
        final=None if unsettled or spent is None else known
        result=dict(result,spend_micros=final,known_spend_micros=known,
                    cost_per_success_micros=_per_success(after,final,design["direction"]),
                    unsettled_usage=unsettled)
        if design["budget_micros"] is not None:
            signed=result
    result["digest"]=_digest([row["id"],row["started"],row["design"],row["source"],row["metric"],refs,signed])
    return result


def _transition(row, now, design, result):
    """A read projects exactly the next persisted revision, even after a cold restart."""
    state=row["status"]
    if state=="withdrawn":
        return
    unsupported=state=="kept" and design["consequential"] and not (design.get("work_pin") or design["artifact"]=="activity")
    if row["receipt"] and result.get("unsettled_usage") and design["budget_micros"] is not None:
        return dict(status="withdrawn",reason="A linked usage charge is no longer settled.",
                    decision="withdrawn",shared=0,lesson="",contested=0,receipt="")
    if unsupported or result["withdrawn"] or (row["receipt"] and (row["receipt"]!=result["digest"]
                               or (row["source"]=="owner" and not design.get("control_pin")))):
        return dict(status="withdrawn",reason="A source, control, deliverable or adopted method changed.",
                    decision="withdrawn",shared=0,lesson="",contested=0,receipt="")
    if state not in ("proposed","running"):
        return
    if state=="proposed":
        cutoff=row["start"]+org_community._enrollment(design["cohort"]) if row["source"]=="community" else row["end"]
        if now>=cutoff:
            return dict(status="inconclusive",reason="The proposal missed the enrollment window.")
        return
    if design["budget_micros"] is not None and result["known_spend_micros"]>design["budget_micros"]:
        return dict(status="stopped",reason="Recorded cost exceeded the study budget.",decision="stop")
    if result["regression"]:
        return dict(status="stopped",reason="The prespecified regression limit was reached.",decision="stop")
    if now<row["end"]:
        return
    if result.get("unsettled_usage") and design["budget_micros"] is not None:
        return dict(status="inconclusive",reason="A linked usage charge is no longer settled.")
    if not row["predeclared"]:
        return dict(status="inconclusive",reason="Measurement began before registration. Use the counts descriptively.")
    if row["source"]=="owner" and not design.get("control_pin"):
        return dict(status="inconclusive",reason="No confirmed comparison. Use this owner report as a future control.")
    if not result["complete"]:
        return dict(status="inconclusive",reason=result.get("inconclusive_reason") or
                    "The control or trial is missing outcomes or below the minimum.")
    reason="The comparison needs independent review."
    if _awaiting_cost(row,design,result):
        reason="Record the final study cost to check the budget before independent review."
    return dict(status="review",receipt=result["digest"],reason=reason)


def _advance(db, now, row, evidence):
    design=json.loads(row["design"])
    change=_transition(row,now,design,_measure(db,row,design,evidence,now))
    if change:
        _change(db,row,now,"studio","reconcile",**change)
    return bool(change)


def tick(db, now: int) -> int:
    """One workspace transaction. No timer is required for an accurate read."""
    if not installed(db):
        return 0
    evidence=_evidence(db,now)
    # Owner samples enforce their stop conditions in the same transaction.
    rows=db.execute("""SELECT * FROM org_studies WHERE (status IN ('proposed','running') AND end<=?)
       OR (source='community' AND status!='withdrawn')
       OR (source='owner' AND status!='withdrawn' AND (receipt!=''
           OR json_extract(design,'$.control_pin') IS NOT NULL
           OR json_extract(design,'$.work_pin') IS NOT NULL)) ORDER BY id""",(now,)).fetchall()
    return sum(_advance(db,now,row,evidence) for row in rows)


def _conflicts(db, row, now):
    return [dict(r) for r in db.execute("""SELECT id,status FROM org_studies WHERE scope=? AND metric=?
        AND id!=? AND start<? AND end>? AND end>? AND status IN ('proposed','running')
        AND NOT (source='community' AND status='proposed' AND start+?<=?) ORDER BY id""",
        (row["scope"],row["metric"],row["id"],row["end"],row["start"],now,org_community.WEEK,now))]


def _reviews(db, row):
    return [dict(actor=r["actor"],name=r["name"] or r["actor"],decision=r["decision"],
                 reason=r["reason"],evidence_ref=r["evidence_ref"],at=r["at"],round=r["round"],
                 current=bool(r["round"]==row["round"] and r["receipt"]==row["receipt"]
                              and r["active"] and not r["simulated"]))
        for r in db.execute("""SELECT h.*,m.name,m.active,EXISTS(
            SELECT 1 FROM org_reading WHERE member_id=h.actor) AS simulated
            FROM org_study_history h LEFT JOIN org_members m ON m.id=h.actor WHERE h.study=?
            AND h.action IN ('challenge','resolve','review') ORDER BY h.revision""",(row["id"],))]


def _report(db, now, row, evidence, actor, *, ancestors=True):
    design=json.loads(row["design"])
    result=_measure(db,row,design,evidence,now,ancestors=ancestors)
    transition=_transition(row,now,design,result)
    if transition:
        row={**row,**transition,"revision":row["revision"]+1}
    status=row["status"]
    decisions=_reviews(db,row)
    active={v["actor"]:v["decision"] for v in decisions if v["current"] and v["decision"] in ("verify","reject")}
    quorum=2 if design["consequential"] else 1
    digest=result.pop("digest")
    confirmed=bool(row["receipt"] and row["receipt"]==digest and not row["contested"]
                   and len(active)>=quorum and all(v=="verify" for v in active.values()))
    artifact=bool(status!="withdrawn" and (design.get("work_pin") or
        (design["artifact"]=="activity" and not design["simulated"] and row["receipt"])))
    verified=confirmed and not design["simulated"] and (not design["consequential"] or artifact)
    if status=="proposed" and row["source"]=="community":
        result["registration_closed"]=measurement_started(evidence.get((design["subject"],row["metric"])))
    if status=="review" and _awaiting_cost(row,design,result):
        result["waiting_for"]="owner_final_cost"
    if status=="withdrawn" or (row["source"]=="community" and row["decision"]=="stop"):
        # Do not keep sampling participants after a stop or expose a stale verdict.
        for field in ("exposure","completion_regressed","inconclusive_reason"):
            result.pop(field,None)
        result.update(observed=_aggregate(None),baseline=_aggregate(None),measures={},community_receipts=[],
                      meets_threshold=None,change_pp=None,complete=False,regression=False,
                      cost_per_success_micros=None,baseline_cost_per_success_micros=None)
        for item in decisions:
            item.update(reason="",evidence_ref="",current=False)
    if status=="withdrawn" or row["decision"]=="stop":
        design.pop("deployment",None)
        design.pop("deployment_author",None)
    if status in ("running","proposed","inconclusive") or row["decision"]=="stop":
        result.update(meets_threshold=None)
    if status=="withdrawn":
        result.update(withdrawn=True)
    if actor!="owner" and row["source"]=="community":
        for pair in (result,*result.get("measures",{}).values()):
            for name in ("baseline","observed"):
                if pair[name].get("people",0)<org_community.MIN_PEOPLE:
                    pair[name]=dict(numerator=None,denominator=None,missing=None,suppressed=True)
        if result["observed"].get("suppressed") or result["baseline"].get("suppressed"):
            result["change_pp"]=None
    fields={k:row[k] for k in ("id","revision","metric","source","status","decision","reason","lesson",
                                "receipt","started","created","updated")}
    if not (row["shared"] and verified) and actor not in ("owner",org_roster.coordinator(db),row["lead"],row["author"],
            *design["collaborators"],*json.loads(row["assigned"])):
        fields["lesson"]=""
    conflicts=[r["id"] for r in _conflicts(db,row,now)] if status in ("proposed","running") else []
    source=row["source"]
    baseline=("owner_attested" if design.get("control_pin") else "proposal") if source=="owner" else source
    if baseline=="proposal" or result["withdrawn"]:
        result["baseline_cost_per_success_micros"]=None
    reuse=design.get("adoption",{}).get("id",0)
    use="none"
    if reuse:
        use=("withdrawn" if result["withdrawn"] else "planned" if not row["started"] else
             "observed" if result["observed"].get("denominator") else "registered")
    if row["metric"]==developers.METRIC and "protocol" in design and not result["withdrawn"] and row["decision"]!="stop":
        result["developer"]=developers.panel(db,row["id"],{**design,**result},now)
    return {**design,**fields,**result,"lead_id":row["lead"],"proposer_id":row["author"],
            "baseline_source":baseline,"artifact_verified":artifact,"method_use":use,"reused_from":reuse,
            "predeclared":bool(row["predeclared"]) if row["predeclared"] is not None else None,
            "assigned_reviewers":json.loads(row["assigned"]),"reviewers":decisions,"required_reviews":quorum,
            "conflicts":conflicts,"contested":bool(row["contested"]),"verified":verified,"review_complete":confirmed,
            "shared":bool(verified and row["shared"])}


def _access(db, actor):
    from . import org_guides
    if actor!="owner":
        _member(db,actor)
    audience=org_guides.study_audience(db,actor)
    def visible(report):
        if actor in ("owner",org_roster.coordinator(db),report["lead_id"],report["proposer_id"]):
            return True
        if report["artifact"].startswith("deployment:"):
            if report["shared"] or actor in report["collaborators"] or (
                    actor==store.member(db,report["lead_id"],active=False)["parent_id"]):
                return True
        elif audience(report):
            return True
        # An invited independent reviewer can check the evidence without gaining
        # standing access to the team's later decisions or other comparisons.
        if report["status"]!="review":
            return False
        if report["assigned_reviewers"]:
            return actor in report["assigned_reviewers"]
        from . import org_experiments
        return (org_experiments._active(db) and
                org_experiments._route(db,report,org_experiments._people(db))==(actor,"review"))
    return visible


def get(db, now: int, ident: int, actor: str="owner") -> dict:
    visible=_access(db,actor)
    if not installed(db):
        raise store.Conflict("Choose an existing study.")
    row=_row(db,store.integer(ident,1,MAX,"study"))
    report=_report(db,now,row,_evidence(db,now),actor)
    if not visible(report):
        raise store.Conflict("Choose an existing study.")
    return report


def comparison(db, now, report, actor, *, evidence=None):
    """Side measures for one finished Spanish trial. Never change its primary test or bill."""
    if (report["source"]!="community" or report.get("cohort")!="es-zksys" or not report.get("baseline_subject")
            or not report["predeclared"] or report["end"]>now or report["withdrawn"]
            or report["contested"] or report["decision"]=="stop"):
        return
    minimum=max(report["minimum"],org_community.MIN_PEOPLE)

    def current_evidence():
        nonlocal evidence
        if evidence is None:
            evidence=_evidence(db,now)
        return evidence

    def sample(side):
        counts={}
        for metric in ("onboarding_completion","repeat_questions","return_7d"):
            pair=report if report["metric"]==metric else report["measures"].get(metric,{})
            raw=pair.get(side,{})
            # Five questions from one contributor are still just one person.
            show=raw.get("people",0)>=minimum and raw.get("denominator",0)>=minimum
            counts[metric]={k:raw[k] for k in ("numerator","denominator","missing")} if show else None
            if metric=="onboarding_completion":
                # One attempt per person. Enough people may have started even
                # if the separate completion result is still suppressed.
                if raw.get("suppressed"):
                    subject=report["baseline_subject" if side=="baseline" else "subject"]
                    raw=current_evidence().get((subject,metric),{})
                counts["attempts"]=raw["attempts"] if raw.get("attempts",0)>=minimum else None
        return counts

    result=dict(baseline=dict(sample("baseline"),cost_micros=None),
                observed=dict(sample("observed"),cost_micros=report["spend_micros"]),
                baseline_study=None,differences=[])
    # Compare immutable invitations locally. Never pass participants, questions,
    # invitation text or cost references into this projection.
    control=report["baseline_subject"]
    if db.execute("""SELECT 1 FROM org_community_projects p JOIN org_community_projects b ON b.id=p.baseline
            WHERE p.id=? AND b.id=? AND p.brief!=b.brief""",(report["subject"],control)).fetchone():
        result["differences"].append("tutorial text")
    # Exactly one study can start per cohort and metric. Do not borrow a bill
    # from another measure, a sibling study, or a withdrawn or private finding.
    prior=db.execute("""SELECT * FROM org_studies WHERE scope=? AND metric=? AND source='community'
        AND shared=1 AND end<=? AND updated<=? AND id<?""",
        ("live:"+_key(control),report["metric"],report["start"],report["started"],report["id"])).fetchone()
    if prior:
        previous=_report(db,now,prior,current_evidence(),actor)
        if previous["shared"] and previous["subject"]==control and _access(db,actor)(previous):
            result["baseline_study"]=previous["id"]
            result["baseline"]["cost_micros"]=previous["spend_micros"]
            if not result["differences"] and previous["artifact"]!=report["artifact"]:
                result["differences"].append("artifact")
            if previous["method"]!=report["method"]:
                result["differences"].append("method description")
            for key in ("tools","cases"):
                if set(previous[key])!=set(report[key]):
                    result["differences"].append(key)
    return result


def view(db, now: int, actor: str="owner", *, limit: int=100) -> list[dict]:
    """Aggregate evidence only, with unfinished studies first."""
    visible=_access(db,actor)
    if not installed(db):
        return []
    evidence=_evidence(db,now)
    reports=[report for row in db.execute("""SELECT * FROM org_studies
        ORDER BY status IN ('proposed','running','review') DESC,updated DESC,id DESC LIMIT ?""",
        (store.integer(limit,1,500,"study count"),)) if visible(report:=_report(db,now,row,evidence,actor))]
    if actor=="owner":
        from . import org_experiments
        for report in reports:
            if panel:=comparison(db,now,report,actor,evidence=evidence):
                report["comparison"]=panel
            if "developer" in report and org_experiments._retired(db,now,report,evidence):
                report["developer"]["retired"]=True
    return reports


def lessons(db, now: int, *, limit: int=8, actor=None) -> list[dict]:
    """Share current, independently reviewed findings inside Studio without copying stale notes."""
    if actor is None:
        actor = org_roster.coordinator(db)
    limit=store.integer(limit,1,100,"lesson count")
    if not installed(db):
        return []
    evidence=_evidence(db,now)
    from . import org_experiments, org_guides
    eligible=org_guides.recommendations(db,now,actor)
    result=[]
    for row in db.execute("SELECT * FROM org_studies WHERE shared=1 ORDER BY updated DESC,id DESC"):
        report=_report(db,now,row,evidence,org_roster.coordinator(db))
        if report["shared"] and eligible(report) and not org_experiments._retired(db,now,report,evidence):
            result.append({k:report[k] for k in ("id","subject","source","metric","method","method_version",
                 "baseline","observed","threshold","decision","lesson","reason","receipt","artifact","end")})
            if report.get("deployment"):
                result[-1]["deployment"]=report["deployment"]
            if len(result)>=limit:
                break
    return result


def summary(db, now: int, *, on_started=None, bills=None, owner_page=()) -> dict:
    """Do not pool heterogeneous denominators, unconfirmed dollars or private simulations."""
    counts={}
    verified=unknown=exercises=known=0
    if bills is None:
        bills=org_study_expenses.rollup(db)
    billed,unresolved=org_study_expenses.exposure(bills)
    if installed(db):
        # The owner desk already projects its bounded current page from this
        # same snapshot. Reuse only those owner reports, not the full history.
        page={report["id"]:report for report in owner_page}
        evidence=None
        for row in db.execute("SELECT * FROM org_studies"):
            report=page.get(row["id"])
            if report is None:
                if evidence is None:
                    evidence=_evidence(db,now)
                report=_report(db,now,row,evidence,"owner")
            if report["simulated"]:
                exercises+=1
                continue
            counts[report["status"]]=counts.get(report["status"],0)+1
            verified+=int(report["verified"])
            if row["started"] is not None:
                unknown+=int(row["id"] in unresolved if row["id"] in billed else report["spend_micros"] is None)
                if on_started is not None:
                    on_started(report)
    known=sum(price for _,price,_,_ in bills if price is not None)
    return dict(counts=counts,verified=verified,simulations=exercises,unknown_costs=unknown,
                known_spend_micros=known,spend_micros=None if unknown else known)


def history(db, now: int, ident: int) -> list[dict]:
    """Owner audit of the decisions and references, including superseded votes."""
    report=get(db,now,ident)
    entries=[dict(r) for r in db.execute("""SELECT * FROM org_study_history WHERE study=? ORDER BY revision""",
                                        (ident,))]
    if report["status"]=="withdrawn":
        for entry in entries:
            entry.update(reason="",lesson="",evidence_ref="")
    return entries


def _assign(db, actor, report, data):
    reviewers=_strings(data.get("reviewers",report["assigned_reviewers"]),100,"reviewers")
    if report["consequential"] and (actor!=org_roster.coordinator(db) or len(reviewers)<2):
        raise store.Conflict("The coordinator must assign two independent reviewers.")
    involved={report["lead_id"],report["proposer_id"],report.get("guide_author"),
              report.get("deployment_author"),*report["collaborators"]}
    if report["metric"]==developers.METRIC:
        involved.update((org_roster.coordinator(db),*report.get("guide_team",())))
    for reviewer in reviewers:
        _member(db,reviewer)
        if reviewer in involved:
            raise store.Conflict("Choose reviewers outside the study team.")
    return store.compact(reviewers)


def _start(db, now, actor, row, report, data, evidence):
    if not _can_manage(db,actor,row):
        raise PermissionError()
    if row["status"]!="proposed" or row["contested"] or now<row["start"] or now>=row["end"]:
        raise store.Conflict("Choose an open proposal in its declared window.")
    _member(db,row["lead"],simulation=report["simulated"])
    conflicts=_conflicts(db,row,now)
    if any(item["status"]=="running" for item in conflicts):
        raise store.Conflict("The same subject and measure are in progress. Resolve the overlap first.")
    if conflicts and actor!=org_roster.coordinator(db):
        raise store.Conflict("Ask the coordinator to choose between overlapping proposals.")
    if row["source"]=="community" and db.execute("""SELECT 1 FROM org_studies
            WHERE scope=? AND metric=? AND source='community' AND started IS NOT NULL""",
            (row["scope"],row["metric"])).fetchone():
        raise store.Conflict("This cohort already has a study of that measure.")
    sample=evidence.get((report["subject"],row["metric"])) if row["source"]=="community" else None
    prior=measurement_started(sample)
    if row["metric"]==developers.METRIC and (prior or now>=row["start"]+store.DAY):
        raise store.Conflict("Register the developer comparison before enrollment closes.")
    reference="method:"+report["method_digest"] if report["reused_from"] else ""
    if reference and prior:
        raise store.Conflict("Register a repeated method before the first observation.")
    _change(db,row,now,actor,"start",status="running",started=now,predeclared=int(not prior),evidence_ref=reference,
            assigned=_assign(db,actor,report,data))


def _final_cost(db, now, actor, row, report, data, evidence):
    if actor!="owner" or set(data)&{"numerator","denominator","missing"}:
        raise PermissionError()
    if (row["status"]!="review" or now<row["end"] or report["budget_micros"] is None
            or report["spend_micros"] is not None):
        raise store.Conflict("Choose a closed observation window with a declared budget and no final cost.")
    amount=_amount(data.get("cost_micros"))
    if amount is None:
        raise ValueError("Record a confirmed final amount. Leave unknown costs unreported.")
    ref=_ref(data.get("source_ref"))
    if _key(ref) in {_key(v) for v in (report["receipt"],report["artifact"],*report["community_receipts"],
                                       *(r["evidence_ref"] for r in report["reviewers"]))}:
        raise store.Conflict("Use a separate reference for the final cost.")
    # The same bill must not be counted again for other measures on this cohort.
    fingerprint=_digest([row["scope"],_key(ref)])
    amount=org_study_expenses.record(db,row,data,fingerprint,ref,amount)
    saved=db.execute("""INSERT INTO org_study_costs VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING""",
                     (row["id"],ref,fingerprint,amount,now))
    if not saved.rowcount:
        raise store.Conflict("That study cost is already recorded.")
    if amount>report["budget_micros"]:
        _change(db,row,now,actor,"observe",evidence_ref=ref,status="stopped",decision="stop",
                reason="Recorded cost exceeded the study budget.",receipt="",contested=0)
        return
    # Rebind the comparison atomically. Votes on the former evidence cannot
    # authorize adoption and an outstanding challenge still requires resolution.
    updated=_measure(db,row,json.loads(row["design"]),evidence,now)
    _change(db,row,now,actor,"observe",evidence_ref=ref,receipt=updated["digest"],round=row["round"]+1,
            reason="The owner reported the cost. Review the comparison with its updated evidence.")


def _observe(db, now, actor, row, report, data, evidence):
    if row["source"]=="community":
        return _final_cost(db,now,actor,row,report,data,evidence)
    if not ((row["source"]=="owner" and actor=="owner") or
            (report["simulated"] and actor==row["lead"])):
        raise PermissionError()
    if row["status"]!="running" or not row["start"]<=now<row["end"]:
        raise store.Conflict("Record an observation during the running window.")
    sample=_sample(data)
    ref=_ref(data.get("source_ref"))
    if _key(ref)==_key(report["baseline_ref"]):
        raise store.Conflict("The comparison cannot also be a trial observation.")
    fingerprint=_digest([row["scope"],row["metric"],_key(ref)])
    cost=org_study_expenses.record(db,row,data,fingerprint,ref,_amount(data.get("cost_micros")))
    if (report["known_spend_micros"]+(cost or 0)>MAX or
            sum(sample[k]+report["observed"][k] for k in ("denominator","missing"))>COUNT):
        raise ValueError("The study total is too large.")
    saved=db.execute("""INSERT INTO org_study_samples VALUES(?,?,?,?,?,?,?,?) ON CONFLICT DO NOTHING""",
        (row["id"],ref,fingerprint,sample["numerator"],sample["denominator"],sample["missing"],cost,now))
    if not saved.rowcount:
        raise store.Conflict("That aggregate observation is already recorded.")
    _change(db,row,now,actor,"observe",evidence_ref=ref)


def _review(db, now, actor, row, report, data):
    if row["status"]!="review" or not row["receipt"] or data.get("receipt")!=row["receipt"]:
        raise store.Conflict("Review the current evidence receipt.")
    _member(db,actor)
    assigned=report["assigned_reviewers"]
    if (actor in (row["lead"],row["author"],report.get("guide_author"),report.get("deployment_author"),
                  *report["collaborators"]) or
            (assigned and actor not in assigned)):
        raise PermissionError()
    vote=data.get("decision")
    if vote not in ("verify","reject"):
        raise ValueError("Verify the evidence or reject its reliability.")
    ref=_ref(data.get("evidence_ref"))
    for reviewer in report["reviewers"]:
        if reviewer["current"] and reviewer["decision"] in ("verify","reject") and reviewer["actor"]==actor:
            raise store.Conflict("Each reviewer has one vote per review round.")
    # A new round after a challenge requires fresh checks. The prior review,
    # baseline or measurement itself cannot also be a new independent check.
    reused={_key(value) for value in (report["receipt"],report.get("baseline_ref",""),
                                     report["artifact"],*report.get("community_receipts",()))}
    reused.update(_key(r["evidence_ref"]) for r in report["reviewers"])
    reused.update(_key(r[0]) for r in db.execute("SELECT ref FROM org_study_samples WHERE study=?",(row["id"],)))
    reused.update(_key(r[0]) for r in db.execute("SELECT ref FROM org_study_costs WHERE study=?",(row["id"],)))
    if _key(ref) in reused:
        raise store.Conflict("Supply a new, independently recorded check.")
    _change(db,row,now,actor,"review",vote=vote,evidence_ref=ref,
            explanation=store.clean(data.get("reason"),500,"review reason"),
            contested=int(row["contested"] or vote=="reject"))


def _decide(db, now, actor, row, report, data):
    if not _can_manage(db,actor,row) or (row["metric"]==developers.METRIC and actor!=org_roster.coordinator(db)):
        raise PermissionError()
    choice=data.get("decision")
    if not isinstance(choice,str) or choice not in _DECISIONS:
        raise ValueError("Adopt, revise or reject this method.")
    if row["status"]!="review" or not report["review_complete"]:
        raise store.Conflict("Resolve challenges and obtain independent checks before deciding.")
    if choice=="adopt" and (not report["verified"] or not report["meets_threshold"]
            or (report["consequential"] and not report["artifact_verified"])
            or (report["budget_micros"] is not None and report["spend_micros"] is None)):
        raise store.Conflict("This result does not support adoption.")
    share=_boolean(data.get("share",False))
    if share and not report["verified"]:
        raise store.Conflict("Only verified findings with their required evidence can be shared.")
    lesson=store.clean(data.get("lesson",""),600,"lesson",optional=not share and choice!="adopt")
    _change(db,row,now,actor,"decide",status=_DECISIONS[choice],decision=choice,
            reason=store.clean(data.get("reason"),500,"decision reason"),lesson=lesson,shared=int(share))


def _apply(db, now, actor, data, evidence):
    action=data.get("action")
    common={"action"} if action=="propose" else {"action","id","revision"}
    if not isinstance(action,str) or action not in _FIELDS or set(data)-common-_FIELDS[action]:
        raise ValueError("Use the fields for one study action.")
    if actor=="owner" and action not in ("observe","stop_study"):
        raise PermissionError()
    if action=="propose":
        prior=store.integer(data.get("prior_id",0),0,MAX,"previous study")
        if prior:
            _advance(db,now,_row(db,prior),evidence)
        return _proposal(db,now,actor,data,evidence)
    ident=store.integer(data.get("id"),1,MAX,"study")
    row=_row(db,ident)
    if _advance(db,now,row,evidence):
        row=_row(db,ident)
    if store.integer(data.get("revision"),1,MAX,"revision")!=row["revision"] or now<row["updated"]:
        raise store.Conflict("Refresh the current study.")
    if actor!="owner":
        _member(db,actor,simulation=row["source"]=="simulation")
    report=_report(db,now,row,evidence,actor)
    if action=="start":
        _start(db,now,actor,row,report,data,evidence)
    elif action=="observe":
        _observe(db,now,actor,row,report,data,evidence)
    elif action=="review":
        _review(db,now,actor,row,report,data)
    elif action=="challenge":
        if (report.get("guide_author") or report.get("deployment")) and not _access(db,actor)(report):
            raise PermissionError()
        if row["status"] not in OPEN and row["decision"] not in _DECISIONS:
            raise store.Conflict("Choose a proposal, current study or reviewed finding.")
        status="review" if row["decision"] in _DECISIONS else row["status"]
        _change(db,row,now,actor,action,vote=action,reason=store.clean(data.get("reason"),500,"challenge"),
                status=status,contested=1,decision="",lesson="",shared=0)
    elif action=="resolve":
        if actor!=org_roster.coordinator(db):
            raise PermissionError()
        if row["status"] not in OPEN or not (row["contested"] or "reviewers" in data):
            raise store.Conflict("Choose an unresolved challenge or assign replacement reviewers.")
        _change(db,row,now,actor,action,vote=action,reason=store.clean(data.get("reason"),500,"resolution"),
                assigned=_assign(db,actor,report,data),contested=0,round=row["round"]+1)
    elif action=="decide":
        _decide(db,now,actor,row,report,data)
    elif action=="share":
        if not _can_manage(db,actor,row):
            raise PermissionError()
        if row["decision"] not in _DECISIONS or not report["verified"] or not row["lesson"] or row["shared"]:
            raise store.Conflict("Choose an unshared, independently verified lesson.")
        _change(db,row,now,actor,action,shared=1)
    else:
        if actor not in ("owner",row["author"],*report["collaborators"]) and not _can_manage(db,actor,row):
            raise PermissionError()
        if actor=="owner" and row["status"] not in (*OPEN,"withdrawn") and row["decision"]!="stop":
            _change(db,row,now,actor,action,status="withdrawn",decision="withdrawn",shared=0,
                    receipt="",contested=0,lesson="",reason=store.clean(data.get("reason"),500,"withdrawal reason"))
            return ident
        if row["status"] not in OPEN:
            raise store.Conflict("Only an open study can be stopped.")
        _change(db,row,now,actor,action,status="stopped",decision="stop",shared=0,receipt="",contested=0,
                reason=store.clean(data.get("reason"),500,"stop reason"))
    return ident


def act(db, now: int, actor: str, data: dict) -> dict:
    """Use a trusted member ID or 'owner'. Never take the actor from the payload.

    The action keys are listed in _FIELDS. Except for propose, pass the ID and
    revision from the current view. A reviewer verifies the evidence receipt,
    even when the hypothesis failed. A separate decision selects the method.
    Conflicting/stale input raises store.Conflict. Ineligible actors raise
    PermissionError and malformed fields raise ValueError.
    """
    store.integer(now,1,MAX,"study time")
    if not isinstance(data,dict):
        raise ValueError("Choose one study action.")
    db.execute("SAVEPOINT study_action")
    try:
        install(db)
        # A study action cannot mutate a cohort. Read the public aggregates once.
        evidence=_evidence(db,now,new_cohort=data.get("source")=="community")
        ident=_apply(db,now,actor,data,evidence)
        row=_row(db,ident)
        if _advance(db,now,row,evidence):
            row=_row(db,ident)
        return _report(db,now,row,evidence,actor)
    except Exception:
        db.execute("ROLLBACK TO study_action")
        raise
    finally:
        db.execute("RELEASE study_action")
