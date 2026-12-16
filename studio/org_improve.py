"""Owner-scoped Studio improvements. Only Engineering can build or submit a change."""

from datetime import datetime, timezone
import re
import uuid

from . import org_cases, org_coding, org_meet_memory, org_store as store, org_voice_outcomes as voice, org_weekly


REPO = "sidhujag/syscoin-education-studio"
VOICE_OUTCOMES = voice.OUTCOMES
VOICE_FEEDBACK = voice.FEEDBACK
SCHEMA = voice.SCHEMA + """
CREATE INDEX IF NOT EXISTS org_improve_failures ON org_turns(finished_at)
 WHERE status='failed' AND charged=1;
CREATE TABLE IF NOT EXISTS org_improve_grant(
 id INTEGER PRIMARY KEY CHECK(id=1), revision INTEGER NOT NULL, enabled INTEGER NOT NULL,
 registration TEXT NOT NULL, base TEXT NOT NULL, submit_pr INTEGER NOT NULL, updated_at INTEGER NOT NULL,
 continuous INTEGER NOT NULL DEFAULT 0, reconsider INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS org_improve_jobs(
 job_id INTEGER PRIMARY KEY REFERENCES org_coding(id),
 case_id INTEGER UNIQUE NOT NULL REFERENCES org_cases(id),
 grant_revision INTEGER NOT NULL, issue TEXT NOT NULL UNIQUE, created_at INTEGER NOT NULL,
 signal TEXT NOT NULL DEFAULT ''
);
"""
_SCOPE = ("Propose one small Studio change in isolation. Reproduce a local gap with synthetic inputs first. "
          "Preserve permissions, budgets, policy and human review. No real data, outside actions, "
          "installation, deployment or merge.")
_CHECK = "A regression must fail on the base and pass on the tested head, with all local checks passing."
_TURNS = {
    "rejected": ("Repeated turn rejections", "Preserve validation and make the rejected field actionable."),
    "provider": ("Repeated provider errors", "Handle a simulated provider error without losing work or double charging."),
    "failed": ("Repeated failed turns", "Preserve the last committed state and show a safe next step."),
}


def upgrade(db):
    for table, name, decl in (("org_improve_grant", "continuous", "INTEGER NOT NULL DEFAULT 0"),
                              ("org_improve_grant", "reconsider", "INTEGER NOT NULL DEFAULT 0"),
                              ("org_improve_jobs", "signal", "TEXT NOT NULL DEFAULT ''")):
        if name not in {row[1] for row in db.execute(f"PRAGMA table_info({table})")}:
            db.execute(f"ALTER TABLE {table} ADD COLUMN {name} {decl}")


def voice_outcome(db, now, outcome, seconds=None, *, feedback=""):
    """Record one terminal input, including any tentative feedback, without storing its content."""
    voice.record(db, now, outcome, seconds, feedback=feedback)
    if feedback or outcome in ("unavailable","delivery_failed","lookup_failed","interrupted","expired"):
        signal(db)


def signal(db):
    """Request one eligibility check. Only fresh, repeated evidence can wake Aster early."""
    if _installed(db):
        db.execute("UPDATE org_improve_grant SET reconsider=1 WHERE enabled AND continuous AND NOT reconsider")


def voice_signals(db, now):
    """Anonymous counts only. Safe to call before a Studio checkout is registered."""
    return voice.summarize(db, now)[0]


def _installed(db):
    return org_coding.installed(db) and bool(db.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_improve_grant'").fetchone())


def _checkout(db):
    row = db.execute("""SELECT registration,base,target,can_submit FROM org_repositories
                      WHERE name=? AND path!='' AND identity!=''""", (REPO,)).fetchone()
    if (row and row["registration"] and re.fullmatch("[0-9a-f]{40}(?:[0-9a-f]{24})?", row["base"])
            and (not row["can_submit"] or len(row["base"]) == 40)):
        return row


def configure(db, ctl, data, now):
    """A distinct grant revision prevents an in-flight turn surviving a revoke and regrant."""
    if not _installed(db):
        raise ValueError("Open the integrated Studio to configure improvements.")
    current = db.execute("SELECT revision FROM org_improve_grant WHERE id=1").fetchone()
    revision = current[0] if current else 0
    if type(data.get("revision")) is not int or data["revision"] != revision:
        raise store.Conflict("Review the current Studio improvement permission first.")
    enabled = data.get("enabled")
    if type(enabled) is not bool:
        raise ValueError("Choose whether to allow Studio improvements.")
    registration = base = ""
    submit = continuous = False
    if enabled:
        submit = data.get("submit_pr", False)
        continuous = data.get("continuous", False)
        if data.get("approved") is not True or type(submit) is not bool or type(continuous) is not bool:
            raise ValueError("Confirm the Studio checkout and destination.")
        repo = _checkout(db)
        if (not repo or data.get("repo", REPO) != REPO or data.get("registration") != repo["registration"]
                or data.get("base") != repo["base"]):
            raise store.Conflict("Review the current registered Studio checkout.")
        if submit and not repo["can_submit"]:
            raise ValueError("This Studio registration does not allow GitHub submission.")
        registration, base = repo["registration"], repo["base"]
    db.execute("""INSERT OR REPLACE INTO org_improve_grant
               (id,revision,enabled,registration,base,submit_pr,updated_at,continuous,reconsider)
               VALUES(1,?,?,?,?,?,?,?,?)""",
               (revision + 1, enabled, registration, base, submit, now, continuous, continuous))
    db.execute("UPDATE org_control SET version=version+1")
    scope = "Team may open tested GitHub PRs for review" if submit else "Private patch review"
    if continuous:
        scope += " · Continuous within the organization allowance"
    if not enabled:
        scope = "Off"
    store.event(db, now, "owner", "case", "Studio improvements · " + scope,
                (REPO + " at " + base) if enabled else "No future assignments. Review existing jobs separately.")
    return {"revision":revision + 1, "enabled":enabled, "submit_pr":submit, "continuous":continuous}


def _causes():
    # Use persisted outcomes only. Neither exception text nor example messages leave this query.
    from . import org_runtime
    # Only exact fixed diagnostics can be shown. A missing token count does
    # not turn one known cause into another. Unknown prose never becomes a label.
    causes = {label+suffix:label for label in org_runtime._PROVIDER_CAUSES.values()
              for suffix in ("", " Token usage was not reported.")}
    causes.update({f"Turn rejected. {label} No changes applied.":"field: "+label
                   for label in (*org_runtime._REJECTIONS.values(), *org_runtime._OLD_WORK_ERRORS)})
    from . import cloud_provider
    causes.update({label+suffix:label for label in cloud_provider.SAFE_ERRORS
                   for suffix in (""," Token usage was not reported.")})
    return causes


def _legacy_signal(db, issue, causes):
    # Before per-signal tracking, issue IDs named the original event.
    kind, _, ref = issue.partition("-")
    if kind == "voice":
        return "voice:" + ref.rpartition("-")[0]
    if kind == "week":
        row = db.execute("SELECT goal FROM org_experiments WHERE id=?", (ref,)).fetchone()
        return "week:" + row[0] if row else issue
    row = db.execute("SELECT result FROM org_turns WHERE id=?", (ref,)).fetchone()
    return "turn:" + (causes.get(row[0], kind) if row else kind)


def _opportunities(db, now, causes, used, reserved):
    result = []
    for category, count, latest, ident in db.execute("""
        WITH incidents AS (
            SELECT CASE WHEN p.value IS NOT NULL THEN p.value
                     WHEN t.result LIKE 'Turn rejected.%' THEN 'rejected'
                     WHEN t.result LIKE 'Codex %' THEN 'provider'
                     ELSE 'failed' END AS category, t.finished_at,t.id
            FROM org_turns t JOIN org_members m ON m.id=t.member_id
            LEFT JOIN org_reasoning r ON r.turn_id=t.id
            LEFT JOIN json_each(?) p ON p.key=t.result
            WHERE t.status='failed' AND t.charged=1 AND t.finished_at>? AND t.finished_at<=?
              AND t.sent_at<=t.finished_at AND NOT (m.sector='community' AND m.rank='staff')
              AND coalesce(r.reason,'') NOT IN ('Engineering issue','Live spoken reply',
                  'Private Meet rehearsal','Spoken public lookup')
              AND NOT EXISTS (SELECT 1 FROM org_questions q WHERE q.turn_id=t.id))
        SELECT category,count(*),max(finished_at),max(incidents.id)
          FROM incidents LEFT JOIN json_each(?) consumed ON consumed.key='turn:'||category
          WHERE finished_at>coalesce(consumed.value,0)
          GROUP BY category HAVING count(*)>=2 ORDER BY max(finished_at) DESC,category""",
            (store.compact(causes), now-org_weekly.WEEK, now, store.compact(used))):
        signal = "turn:" + category
        if signal in reserved:
            continue
        kind = "rejected" if category.startswith("field: ") else category if category in _TURNS else "provider"
        title, criteria = _TURNS[kind]
        if category != kind:
            title += " · " + category.removeprefix("field: ")
        result.append(dict(id=f"{kind}-{ident}", signal=signal, title=title, count=count,
                           latest_at=latest, criteria=criteria))
        if len(result) >= 6:
            break
    # Use the most recent reviewed week. Do not sum overlapping account audiences,
    # infer missing observations, or attribute a change in the metric to Studio.
    for row in db.execute("""SELECT * FROM org_experiments WHERE decision='review'
                     AND decided_at>? AND decided_at<=? AND end>?
                     ORDER BY decided_at DESC,id DESC""",
                     (now-org_weekly.WEEK, now, now-2*org_weekly.WEEK)):
        signal = "week:" + row["goal"]
        if signal in reserved:
            continue
        if row["decided_at"] <= used.get(signal, 0):
            break
        reviewed = org_weekly._experiment(db, row, now)
        if reviewed and reviewed["decided_at"]:
            goal, target = reviewed["goal"], reviewed["target"]
            value = reviewed.get(goal)
            if goal == "returning_readers" and reviewed["account_count"] == 1:
                value = reviewed["accounts"][0]["returning_readers"]
            lower = goal in ("repeat_questions", "response_seconds", "unresolved_deliveries")
            if (value is not None and (value > target if lower else value < target)
                    and (goal != "response_seconds" or reviewed["responses"])):
                result.append(dict(id=f"week-{row['id']}", signal=signal, count=1, latest_at=row["decided_at"],
                                   title=f"Owner review · {goal.replace('_',' ')} {value}, target {target}",
                                   criteria="Test a local improvement with synthetic inputs. The outcome does not prove causation."))
        break
    return result


def _latest(db, case):
    return db.execute("""SELECT j.id,j.status,j.engineer_id,j.updated_at,c.revision,
        (c.status!='answered' AND c.decision='' AND j.repo=? AND j.status IN ('failed','cancelled','stale')
         AND j.lease='' AND j.head='' AND j.pr_url=''
         AND NOT EXISTS (SELECT 1 FROM org_case_threads WHERE case_id=c.id)) AS closeable,
        EXISTS (SELECT 1 FROM org_case_history WHERE case_id=c.id AND revision=c.revision
                AND operation='close_improvement') AS closed
        FROM org_improve_jobs a JOIN org_cases c ON c.id=a.case_id JOIN org_coding j ON j.case_id=c.id
        WHERE a.case_id=? ORDER BY j.id DESC LIMIT 1""", (REPO,case)).fetchone()


def _dismissible(db, job, now):
    # A verified delivery can outlive the registered base. The owner may
    # archive that stale review without accepting it or touching GitHub.
    return bool(job and job["repo"] == REPO and job["status"] in ("opened","ready")
                and not job["lease"] and not org_coding.applicable(db,job)
                and db.execute("""SELECT 1 FROM org_cases c WHERE id=? AND c.status!='answered'
                     AND c.decision='' AND NOT EXISTS (SELECT 1 FROM org_case_threads t WHERE t.case_id=c.id)""",
                               (job["case_id"],)).fetchone()
                and org_coding.verified_delivery(db,job["case_id"],now,job_id=job["id"]))


def close(db, now, data):
    """Resolve a failed assignment or dismiss an old review without approving a patch."""
    if not _installed(db) or data.get("approved") is not True:
        raise ValueError("Confirm closing this Studio improvement without a fix.")
    case = store.integer(data.get("case_id"),1,2**63-1,"case")
    ident = store.integer(data.get("job_id"),1,2**63-1,"job")
    revision = store.integer(data.get("revision"),1,2**63-1,"case revision")
    job = _latest(db,case)
    if not job or job["id"]!=ident or job["revision"]!=revision:
        raise store.Conflict("Review the latest unsuccessful Studio improvement first.")
    if "head" in data:
        prior = org_coding._latest(db, case)
        if not _dismissible(db,prior,now) or prior["head"]!=data["head"]:
            raise store.Conflict("Review the exact stale Studio patch first.")
        note = "Owner dismissed the outdated Studio review. No approval or GitHub change."
    elif job["closeable"]:
        note = "Closed by the owner without a fix. No change approved."
    else:
        raise store.Conflict("Review the latest unsuccessful Studio improvement first.")
    db.execute("""UPDATE org_cases SET revision=revision+1,updated_at=?,answered_at=?,status='answered',
                  next_action=?,remaining_calls=0 WHERE id=?""", (now,now,note,case))
    fresh = db.execute("SELECT * FROM org_cases WHERE id=?", (case,)).fetchone()
    db.execute("""INSERT INTO org_case_history(case_id,revision,operation,note,evidence,at,lead_id,
                  status,request_id,details) VALUES(?,?,'close_improvement',?,'',?,?,'answered',?,?)""",
               (case,revision+1,note,now,fresh["lead_id"],data["request_id"],store.compact(dict(fresh))))
    db.execute("""UPDATE org_events SET resolved_at=? WHERE attention=1 AND resolved_at IS NULL
                  AND kind='case' AND member_id=? AND created_at=? AND title=?""",
               (now,job["engineer_id"],job["updated_at"],f"Case #{case} · failed"))
    store.event(db,now,"owner","case",f"Case #{case} · closed without a fix",note,peer=fresh["lead_id"])
    reconsider(db,case)
    return dict(case_id=case,job_id=ident,revision=revision+1)


def _outcome(db, case):
    job = _latest(db,case)
    if not job:
        return None
    result = dict(id=job["id"], case_id=case, case_revision=job["revision"], closeable=bool(job["closeable"]),
                  current=False, status="stale", head="", checks={}, owner_review="")
    if job["closed"]:
        result.update(status=job["status"],owner_review="closed")
        return result
    # Includes retries and owner revisions. Never present checks inherited from an earlier head.
    items = org_cases.coding_cases(db, "coordinator", f"case #{case}")
    if items:
        result.update({k:items[0][k] for k in result if k in items[0]})
    # Changing the checkout invalidates applicability, not the decision made
    # on an earlier head. Never carry its test results onto the new base.
    if not result["current"] and job["status"]=="accepted":
        accepted = db.execute("""SELECT j.head FROM org_coding j JOIN org_code_reviews r
            ON r.job_id=j.id AND r.head=j.head WHERE j.id=? AND r.decision='accept'""",(job["id"],)).fetchone()
        if accepted:
            result.update(status="accepted",head=accepted[0],owner_review="approved",checks={})
    return result


def _queue(db, now, causes):
    """An outstanding review owns its signal, not the whole Engineering queue."""
    used, reserved, reviews = {}, set(), []
    from . import cloud_maintenance
    hosted=cloud_maintenance.current(db)
    registration=db.execute("SELECT registration FROM org_improve_grant WHERE id=1").fetchone() if hosted else None
    active = None
    for job in db.execute("""SELECT a.signal,a.issue,a.created_at,c.status AS case_status,c.revision AS case_revision,
                         j.id,j.status,j.repo,j.case_id,j.head,j.pr_url,j.lease,j.registration
            FROM org_improve_jobs a JOIN org_cases c ON c.id=a.case_id
            JOIN org_coding j ON j.case_id=c.id AND j.id=(SELECT max(id) FROM org_coding WHERE case_id=c.id)
            WHERE a.created_at>? OR c.status!='answered' OR j.status IN ('queued','working','testing','submitting','uncertain')
            ORDER BY a.job_id DESC""", (now-org_weekly.WEEK,)):
        signal = job["signal"] or _legacy_signal(db, job["issue"], causes)
        used[signal] = max(used.get(signal,0), job["created_at"])
        if registration and job["registration"]!=registration[0]:
            # Preserve the old attempt's cutoff, but a different deployment
            # can investigate new observations independently of owner review.
            continue
        if job["case_status"] == "answered" and job["status"] not in (*org_coding.ACTIVE, "uncertain"):
            continue
        if (job["status"] in ("opened", "ready") and not job["lease"] and job["repo"] == REPO
                and org_coding.verified_delivery(db, job["case_id"], now, job_id=job["id"])):
            reserved.add(signal)
            review = {key:job[key] for key in ("case_id","case_revision","id","status","head","pr_url")}
            latest = org_coding._latest(db, job["case_id"])
            review["current"] = org_coding.applicable(db, latest)
            review["dismissible"] = not review["current"] and _dismissible(db, latest, now)
            reviews.append(review)
        elif hosted:
            # A stalled case reserves its own issue, never all of Engineering.
            # Other requests get their own case and the same budget checks.
            reserved.add(signal)
        elif active is None:
            active = job
    return used, reserved, reviews, active


def snapshot(db, now):
    if not _installed(db):
        return None
    repo = _checkout(db)
    if not repo:
        return None
    ctl = store.settings(db)
    grant = db.execute("SELECT * FROM org_improve_grant WHERE id=1").fetchone()
    enabled = bool(grant and grant["enabled"] and grant["registration"] == repo["registration"]
                   and grant["base"] == repo["base"] and (not grant["submit_pr"] or repo["can_submit"]))
    continuous = bool(enabled and grant["continuous"])
    last = db.execute("SELECT job_id,case_id,created_at FROM org_improve_jobs ORDER BY job_id DESC LIMIT 1").fetchone()
    next_at = last["created_at"] + store.DAY if last and not continuous else 0
    causes = _causes()
    used, reserved, reviews, active = _queue(db, now, causes)
    trend, voice_issues = voice.summarize(db, now, since=0, generation=last["job_id"] if last else 0)
    options = _opportunities(db, now, causes, used, reserved)
    options.extend(item for item in voice_issues if item["signal"] not in reserved)
    reason = ""
    if not enabled:
        reason = ("Review the changed checkout before enabling improvements again."
                  if grant and grant["enabled"] else "Studio improvements are off.")
    elif not ctl["enabled"]:
        reason = "Assignments wait until the organization is running."
    elif active:
        reason = (f"Engineering is working on case #{active['case_id']}." if active["status"] in org_coding.ACTIVE
                  else f"Check case #{active['case_id']} before another assignment.")
    elif next_at > now:
        reason = "One automatic assignment is allowed per rolling 24 hours."
    elif not options:
        reason = "No fresh repeated failures or measured weekly gaps."
    return dict(repo=REPO, registration=repo["registration"], base=repo["base"], target=repo["target"],
                can_submit=bool(repo["can_submit"]), submit_pr=bool(enabled and grant["submit_pr"]),
                enabled=enabled, revision=grant["revision"] if grant else 0, next_at=next_at, reason=reason,
                continuous=continuous, pending_reviews=reviews, active_job=active["id"] if active else None,
                last_job=_outcome(db,(active or last)["case_id"]) if last else None,
                opportunities=options, voice=trend)


def _coordinator(db, who, context):
    return (who["id"] == "coordinator" and who["rank"] == "coordinator"
            and context.get("you", {}).get("id", "coordinator") == "coordinator"
            and "huddle" not in context and "question" not in context
            and db.execute("SELECT 1 FROM org_members WHERE id='coordinator' AND active").fetchone())


def reconsider(db, case):
    """Offer one ordinary turn after Engineering frees the automatic queue."""
    if _installed(db):
        db.execute("""UPDATE org_improve_grant SET reconsider=1 WHERE enabled AND continuous
                   AND EXISTS (SELECT 1 FROM org_improve_jobs WHERE case_id=?)""", (case,))


def due(db, now):
    """A one-shot scheduling hint, never a second quota or an owner request."""
    if not _installed(db) or not db.execute("""SELECT 1 FROM org_improve_grant
            WHERE enabled AND continuous AND reconsider""").fetchone():
        return False
    state = snapshot(db, now)
    if state and not state["reason"]:
        return True
    db.execute("UPDATE org_improve_grant SET reconsider=0")
    return False


def offered(db, now, context, *, early):
    """Consume only the grant actually presented to Aster, at the send boundary."""
    prior = context.get("studio_improvement")
    if not prior or not prior.get("continuous") or prior.get("reason"):
        return False
    if early:
        state = snapshot(db,now)
        if not state or _brief(state,store.settings(db)) != prior:
            return False
    return bool(db.execute("""UPDATE org_improve_grant SET reconsider=0
        WHERE enabled AND continuous AND reconsider AND revision=?""",(prior["revision"],)).rowcount)


def _brief(state, ctl):
    # Keep review links and unbounded history in the owner view. Assignment
    # eligibility is rechecked in the same transaction that queues the job.
    state = dict(state, epoch=ctl["epoch"], version=ctl["version"])
    state.pop("voice", None)
    state["awaiting_review"] = len(state.pop("pending_reviews"))
    return state


def attach(db, who, now, context, spec):
    if not _coordinator(db, who, context):
        return ""
    state = snapshot(db, now)
    from . import cloud_maintenance
    cloud_maintenance.suggestions(db,state,context,now)
    # The changing trend is informational. Only the eligible opportunity list
    # participates in proposal validation, so a normal listen cannot veto a fix.
    trend = state.pop("voice") if state else voice_signals(db, now)
    guidance = ""
    if trend and trend["week"]["total"]:
        context["voice_signals"] = trend
        guidance = """
voice_signals compares the latest 24 hourly buckets with the previous 24 and the last week.
Counts are aggregated. Feedback is inferred and may be wrong. Handoff times end at queueing,
which cannot confirm playback. Listening and yielding to a changed topic are normal.
Compare builds.current to the last other observed build only when known. Compare recurring
signals relative to traffic. Unequal exposure and changes in counts cannot prove a cause or a fix.
Investigate recurring concerns with synthetic tests only. Do not infer anything about individuals
or particular exchanges. Counts alone never authorize an assignment."""
    if not state or not state["enabled"]:
        return guidance
    ctl = store.settings(db)
    context["studio_improvement"] = _brief(state, ctl)
    if state["reason"]:
        return guidance + "\nStudio improvements are on hold. Report only current observed checks and owner decisions."
    choices = ["", *(o["id"] for o in state["opportunities"])]
    spec["properties"]["improve_studio"] = {
        "type":"object", "additionalProperties":False, "required":["issue","design","criteria"],
        "properties":{"issue":{"type":"string","enum":choices}, "design":{"type":"string"},
                      "criteria":{"type":"string"}}}
    spec["required"].append("improve_studio")
    return guidance + """
Consider the owner's direction and studio_improvement. Choose at most one observed issue by exact id.
An owner message is context. Answer a question about progress directly. Commission a change only for
a specific improvement the owner wants or an independently justified need. If the evidence is weak,
ask Engineering to investigate or leave the platform alone.
Earlier patches awaiting review can stay open. Choose independent work and use the registered base.
For no assignment leave issue, design and criteria empty. Otherwise propose an original, small Studio
design in at most 400 characters and a testable acceptance criterion in at most 300. Use synthetic
examples. No names, identifiers, copied messages, personal details, owner instructions or private data.
Evidence is a signal, not proof of a bug. Do not assume a fix, submission or success. Engineering alone
can prepare an isolated change, subject to the owner's destination. No permission changes or deployment."""


_OUTSIDE = re.compile(r"\b(?:merge|deploy|install|publish|push|bypass|override|authorize|grant|"
                      r"secrets?|private|confidential|transcripts?|passwords?|credentials?|"
                      r"api[ _-]?key|passcode|phone|address)\b|\d{4}|[\r\n]", re.I)


def _proposal(decision, context):
    """Accept only new, brief design prose. Never append the direction, examples or source records."""
    design = org_meet_memory.safe_body(decision["design"])
    criteria = org_meet_memory.safe_body(decision["criteria"])
    if not 1 <= len(design) <= 400 or not 1 <= len(criteria) <= 300:
        return None
    proposal = " ".join((design, criteria)).casefold()
    if _OUTSIDE.search(proposal):
        return None
    # Guard against quoting private input, including short complete notes.
    def strings(value):
        if isinstance(value, dict):
            for item in value.values():
                yield from strings(item)
        elif isinstance(value, (list,tuple)):
            for item in value:
                yield from strings(item)
        elif isinstance(value, str):
            yield value
    words = " " + " ".join(re.findall(r"\w+", proposal)) + " "
    for field in ("direction", "messages", "memory", "earlier_owner_messages", "direct_history",
                  "earlier_studio", "group_chats", "contacts", "personal_history", "inbox",
                  "earlier_view", "my_work", "projects", "private_recollection"):
        for text in strings(context.get(field)):
            parts = re.findall(r"\w+", text.casefold())
            if len(parts) > 1 or (len(parts) == 1 and len(parts[0]) >= 10):
                if any(" " + " ".join(parts[i:i+6]) + " " in words for i in range(max(1,len(parts)-5))):
                    return None
    return design, criteria


def apply(db, who, now, decision, context):
    """Commit under the same writer transaction as the turn. A stale choice grants no authority."""
    prior = context.get("studio_improvement")
    if (not prior or prior.get("reason") or not _coordinator(db, who, context)
            or not isinstance(decision,dict) or set(decision) != {"issue","design","criteria"}
            or not decision["issue"]):
        return None
    ctl = store.settings(db)
    state = snapshot(db, now)
    from . import cloud_maintenance
    cloud_maintenance.suggestions(db,state,context,now)
    if not state or state["reason"] or _brief(state,ctl) != prior:
        return None
    issue = next((o for o in state["opportunities"] if o["id"] == decision["issue"]), None)
    proposal = _proposal(decision,context)
    if not issue or not proposal:
        return None
    design, criterion = proposal
    criteria = " ".join((issue["criteria"], criterion, _CHECK))
    # A future evidence category must fit the owner editor without cutting a qualification.
    if len(criteria) > 500:
        return None
    title = "Studio · " + (design[:84] if issue["id"].startswith("input-") else issue["title"])
    latest = datetime.fromtimestamp(issue["latest_at"], timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    evidence = (f"Aggregate signal from {issue['count']} inputs. Confirm with synthetic examples only."
                if issue["id"].startswith("voice-")
                else f"Observations: {issue['count']}. Latest on {latest}.")
    description = "\n".join((title, evidence,
                             "Proposed design: " + design, criteria, _SCOPE))
    data = dict(action="code_issue", approved=True, request_id="improve-" + uuid.uuid4().hex,
                repo=REPO, registration=state["registration"], base=state["base"],
                description=description, submit_pr=state["submit_pr"])
    db.execute("SAVEPOINT studio_improvement")
    try:
        hosted=cloud_maintenance.grant(db)
        if hosted:
            if not cloud_maintenance.authorized(db,hosted["model"]):
                raise ValueError("Review the current Studio permission.")
            data.update(confirm_sandbox=True,confirm_source=True,model=hosted["model"],submit_pr=False)
            if hosted["background"]:
                data["background"]=True
            receipt=org_coding.act(db,ctl,data,"api",now,assigned_by="coordinator",hosted_model=hosted["model"])
        else:
            receipt = org_coding.act(db,ctl,data,"codex",now,assigned_by="coordinator")
        case = receipt["case_id"]
        db.execute("UPDATE org_cases SET criteria=? WHERE id=?", (criteria,case))
        db.execute("""UPDATE org_case_history SET details=json_set(details,'$.criteria',?),
                   note='Studio improvement assigned by Aster.' WHERE case_id=? AND revision=1""", (criteria,case))
        db.execute("INSERT INTO org_improve_jobs VALUES(?,?,?,?,?,?)",
                   (receipt["job_id"],case,state["revision"],issue["id"],now,issue["signal"]))
        if issue["signal"].startswith("voice:"):
            voice.assigned(db, now, issue["signal"].removeprefix("voice:"))
    except ValueError:
        db.execute("ROLLBACK TO studio_improvement")
        return None
    finally:
        db.execute("RELEASE studio_improvement")
    return receipt
