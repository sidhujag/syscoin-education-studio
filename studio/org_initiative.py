"""Private, independently reviewed engineering proposals for one pinned project.

The permission uses an opaque target disjoint from every GitHub repository
name. No publication claim, checkout, provider call or Sandbox starts here.
"""
from hashlib import sha256
import json
import os
import re
import unicodedata

from . import cloud_ci, cloud_github, cloud_profiles, cloud_snapshot, cloud_source
from . import model, org_capacity, org_ci_followup, org_coding, org_engineering, org_grants, org_requests
from . import org_store as store

_CATEGORIES = ("Correctness", "Reliability", "Accessibility", "Performance")


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_patch_scopes'").fetchone()


def _key(*parts):
    return sha256(store.compact(parts).encode()).hexdigest()


def _linked(db):
    return db.execute("SELECT 1 FROM pragma_table_info('org_patch_proposals') WHERE name='predecessor'").fetchone()


def _links(db):
    # Existing grants can still be used without another owner action. Migrate
    # on a grant or first successor write, never in a read-only worker packet.
    if not _linked(db):
        db.execute("ALTER TABLE org_patch_proposals ADD COLUMN predecessor INTEGER REFERENCES org_patch_proposals(id)")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS org_patch_child ON org_patch_proposals(predecessor) WHERE predecessor IS NOT NULL")
    db.execute("CREATE INDEX IF NOT EXISTS org_patch_author ON org_patch_proposals(actor,id) WHERE job IS NULL")


def targets(db, now):
    """One separate choice per active registration. Source access never implies a draft write."""
    from . import org_runtime
    ctl = store.settings(db)
    plan = org_capacity._row(db)
    pin = org_runtime._api_pin(db)
    if (not ctl["enabled"] or not plan or not pin or not cloud_ci.configured()
            or not plan["deployment"] or plan["deployment"] != os.getenv("VERCEL_DEPLOYMENT_ID")
            or (pin["epoch"],pin["budget"]) != (ctl["epoch"],ctl["budget"])):
        return
    # The reviewer cannot build the patch. The shortlist is bound to the
    # grant, while a separate builder must be available at each check.
    engineers = org_coding.hosted_engineers(db)
    if len(engineers)<2:
        return
    reviewers = [r[0] for r in db.execute("""SELECT id FROM org_members
        WHERE rank='manager' AND id IN (SELECT value FROM json_each(?))
        AND id NOT IN (SELECT member_id FROM org_reading)
        ORDER BY (parent_id='coordinator') DESC,id LIMIT 2""",
        (store.compact(sorted(engineers)),))]
    if not reviewers:
        return
    for r in db.execute("SELECT * FROM org_repositories WHERE path='cloud' ORDER BY name"):
        name = r["name"]
        if name.lower()==cloud_snapshot.REPO.lower() or not cloud_source.allowed(r):
            continue
        try:
            policy = cloud_github.fingerprint(name)
        except org_engineering.Refused:
            continue
        checks = cloud_profiles.scope(cloud_profiles.decode(r["runner"])) if r["runner"] else "Isolated Python tests"
        spec = dict(repo=name,base=r["base"],registration=r["registration"],checks=checks,
                    model=pin["model"],epoch=pin["epoch"],budget=pin["budget"],reviewers=reviewers,
                    calls=org_coding.MAX_CALLS,phases=len(org_engineering._LOCAL),categories=list(_CATEGORIES))
        key = "private-patch:"+_key(spec,policy,plan["deployment"],plan["ceiling"])
        yield (dict(action="draft_pr",target=key,label=name+" · "+r["base"][:12],
                    minimum_micros=0,initiative=spec),key)


def grant(db, now, data, target):
    """An explicit fresh choice. Never infer this permission from an existing grant."""
    spec = target["initiative"]
    scope = {key:data.pop(key,None) for key in ("category","goal","proposals","attempts","confirm_source","confirm_sandbox")}
    if (data.pop("initiative",None) is not True or scope["category"] not in _CATEGORIES or scope["confirm_source"] is not True
            or scope["confirm_sandbox"] is not True or data.get("max_micros")!=0 or data.get("limit_micros")!=0):
        raise ValueError("Confirm the private source, category, model calls and isolated test costs.")
    goal = store.clean(scope["goal"],240,"engineering goal")
    count = store.integer(scope["proposals"],1,10,"proposal limit")
    attempts = store.integer(scope["attempts"],1,2,"attempts per proposal")
    if not any(r!=data["actor"] for r in spec["reviewers"]) and not data["team"]:
        raise ValueError("Choose a member with an independent engineering reviewer.")
    result = org_grants.manage(db,now,data,[target])
    db.execute("""CREATE TABLE IF NOT EXISTS org_patch_scopes(
        grant_id INTEGER PRIMARY KEY REFERENCES org_grants(id), repo TEXT NOT NULL,
        base TEXT NOT NULL, registration TEXT NOT NULL, epoch INTEGER NOT NULL,
        category TEXT NOT NULL, goal TEXT NOT NULL, proposals INTEGER NOT NULL, attempts INTEGER NOT NULL,
        terms TEXT NOT NULL, retired INTEGER NOT NULL DEFAULT 0)""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_patch_proposals(
        id INTEGER PRIMARY KEY, grant_id INTEGER NOT NULL REFERENCES org_patch_scopes(grant_id),
        actor TEXT NOT NULL, reviewer TEXT NOT NULL, issue TEXT NOT NULL, evidence TEXT NOT NULL,
        regression TEXT NOT NULL, digest TEXT NOT NULL UNIQUE, proposed INTEGER NOT NULL UNIQUE REFERENCES org_turns(id),
        decision TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', reviewed INTEGER UNIQUE REFERENCES org_turns(id),
        job INTEGER UNIQUE REFERENCES org_coding(id), case_id INTEGER UNIQUE REFERENCES org_cases(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_patch_review ON org_patch_proposals(grant_id,id)")
    _links(db)
    terms = (f"{spec['checks']} · {spec['model']} · up to {spec['calls']} coding calls and "
             f"{attempts*spec['phases']} Sandbox starts per job")
    db.execute("""INSERT INTO org_patch_scopes(grant_id,repo,base,registration,epoch,category,goal,proposals,attempts,terms)
                  VALUES(?,?,?,?,?,?,?,?,?,?)""",(result["id"],spec["repo"],spec["base"],spec["registration"],
                                                 spec["epoch"],scope["category"],goal,count,attempts,terms))
    return result


def annotate(db, grants, now):
    if not installed(db):
        return
    by_id = {g["id"]:g for g in grants}
    for row in db.execute("""SELECT s.*,(SELECT count(*) FROM org_patch_proposals p
                             WHERE p.grant_id=s.grant_id) AS used FROM org_patch_scopes s"""):
        item = by_id[row["grant_id"]]
        item["initiative"] = {k:row[k] for k in ("repo","base","category","goal","proposals","attempts","terms","used")}
        latest,hold = _queue(db,row["grant_id"],now)
        if latest:
            eligible = item["available"] and item["status"]=="active" and not row["retired"]
            item["initiative"]["pending"] = bool(eligible and _pending(latest,hold))
            status = (f"Case #{latest['case_id']} · {latest['status']}" if latest["case_id"]
                      else "declined" if latest["decision"]=="decline"
                      else "permission unavailable" if not eligible
                      else hold or "awaiting review")
            lineage = f"Proposal #{latest['id']}"
            if "predecessor" in latest.keys() and latest["predecessor"]:
                lineage += f" revises #{latest['predecessor']}"
            item["initiative"]["latest"] = " · ".join(filter(None,(lineage,
                latest["issue"],latest["actor"]+" → "+latest["reviewer"],status,latest["reason"])))
        if row["retired"]:
            item["available"] = False


def retire(db, changed):
    if installed(db):
        db.executemany("UPDATE org_patch_scopes SET retired=1 WHERE repo=?",[(name,) for name in changed])


def private_case(db, case):
    return installed(db) and db.execute("SELECT reviewer FROM org_patch_proposals WHERE case_id=?",(case,)).fetchone()


def _pending(row,hold):
    return row["status"] in (*org_coding.ACTIVE,"ready","uncertain","revision_requested") or (
        not row["decision"] and not hold)


def _queue(db,key,now):
    """Pick the same actionable item for the worker, Learning and @access.

    A temporarily stale CI review can become current after another proposal.
    Keep its place behind a newer open review or job. Held submissions still
    count against the original limit, but cannot strand the remaining slots.
    """
    latest = None
    for row in db.execute("""SELECT p.*,j.status,s.retired,s.epoch,g.target,t.status AS submitted
            FROM org_patch_proposals p JOIN org_patch_scopes s USING(grant_id)
            JOIN org_grants g ON g.id=p.grant_id JOIN org_turns t ON t.id=p.proposed
            LEFT JOIN org_coding j ON j.id=(SELECT max(id) FROM org_coding WHERE case_id=p.case_id)
            WHERE p.grant_id=? ORDER BY p.id DESC""",(key,)):
        hold = ""
        if not row["decision"]:
            if not _permitted(db,now,row,row["actor"]):
                hold = "author no longer eligible"
            elif row["submitted"]!="completed":
                hold = "submission incomplete"
            elif failure:=org_ci_followup.linked(db,row["id"]):
                hold = org_ci_followup.review_hold(db,failure,now)
        if _pending(row,hold):
            return row,hold
        if latest is None:
            latest = row,hold
    return latest or (None,"")


def _prior(row):
    return dict(id=row["id"],issue=row["issue"],observation=row["evidence"],regression=row["regression"],
                status=row["decision"] or "retired",reason=row["reason"])


def _returns(db, actor, scope, now):
    # Only the original author can revisit an unassigned issue on the same pin.
    # Pausing alone is not retirement. Never reopen a job, even if its grant ended.
    leaf = ("AND NOT EXISTS (SELECT 1 FROM org_patch_proposals n WHERE n.predecessor=p.id)"
            if _linked(db) else "")
    if org_ci_followup.installed(db):
        leaf += " AND NOT EXISTS (SELECT 1 FROM org_ci_followups f WHERE f.proposal=p.id)"
    rows = list(db.execute(f"""SELECT p.* FROM org_patch_proposals p JOIN org_patch_scopes s USING(grant_id)
        JOIN org_grants g ON g.id=p.grant_id
        WHERE p.actor=? AND s.repo=? COLLATE NOCASE AND s.base=? AND p.case_id IS NULL AND p.job IS NULL
        AND (p.decision='decline' OR (p.decision='' AND
          (s.retired OR s.epoch!=? OR g.status='revoked' OR g.expires_at<=?)))
        {leaf} ORDER BY p.id DESC""",(actor,scope["repo"],scope["base"],scope["epoch"],now)))
    if rows:
        blocked = _open_subjects(db,scope["repo"],scope["base"])
        rows = [r for r in rows if _subject(r["issue"]) not in blocked]
    # Keep the most recent response visible and rotate older candidates.
    if len(rows)>2:
        turns = db.execute("SELECT turns FROM org_minds WHERE id=?",(actor,)).fetchone()[0]
        rows = [rows[0],rows[1+turns%(len(rows)-1)]]
    return [_prior(row) for row in rows]


def _permitted(db, now, scope, actor):
    current = org_grants.find(db,now,actor,"draft_pr",scope["target"])
    return (not scope["retired"] and current and current["id"]==scope["grant_id"]
            and current["revision"]==1 and scope["epoch"]==store.settings(db)["epoch"])


def attempts(db, now, job, *, check_source=True):
    """Recheck the original permission at every provider and Sandbox boundary."""
    if not installed(db):
        return 2
    row = db.execute("""SELECT s.*,p.actor,p.reviewer,p.id AS proposal,g.target FROM org_patch_proposals p
        JOIN org_patch_scopes s USING(grant_id) JOIN org_grants g ON g.id=s.grant_id
        WHERE p.job=?""",(job["id"],)).fetchone()
    if not row:
        return 2  # separately commissioned owner job, including an explicit revision
    if (not _permitted(db,now,row,row["actor"]) or job["engineer_id"]==row["reviewer"]
            or any(row[k]!=job[k] for k in ("epoch","repo","base","registration"))
            or not org_ci_followup.current(db,row["proposal"],now)
            or (check_source and not any(t["target"]==row["target"] for t,_ in targets(db,now)))):
        return 0
    return row["attempts"]


def _available(db, actor, now):
    offered = {item["target"]:item["initiative"] for item,_ in targets(db,now)}
    for scope in db.execute("""SELECT s.*,g.target,g.evidence,g.remedy,g.day_limit FROM org_patch_scopes s
             JOIN org_grants g ON s.grant_id=g.id WHERE g.status='active' AND NOT s.retired AND g.expires_at>?
             ORDER BY s.grant_id""",(now,)):
        spec = offered.get(scope["target"])
        if not spec:
            continue
        key = scope["grant_id"]
        brief = {k:scope[k] for k in ("grant_id","repo","base","category","goal","evidence","remedy","attempts")}
        latest,hold = _queue(db,key,now)
        if latest and _pending(latest,hold):
            if not latest["decision"] and latest["reviewer"]==actor:
                review = dict(id=latest["id"],author=latest["actor"],issue=latest["issue"],
                              observation=latest["evidence"],regression=latest["regression"])
                if failure:=org_ci_followup.linked(db,latest["id"]):
                    review["failed_draft"]=json.loads(failure["proof"])
                if "predecessor" in latest.keys() and latest["predecessor"]:
                    previous = db.execute("SELECT * FROM org_patch_proposals WHERE id=?",(latest["predecessor"],)).fetchone()
                    review["previous"] = _prior(previous)
                yield dict(brief,review=review)
            continue
        if not _permitted(db,now,scope,actor):
            continue
        reviewer = next((r for r in spec["reviewers"] if r!=actor),None)
        used = db.execute("SELECT count(*) FROM org_patch_proposals WHERE grant_id=?",(key,)).fetchone()[0]
        if reviewer and used<scope["proposals"] and org_grants._usage(db,now,key)[2]<scope["day_limit"]:
            if previous:=_returns(db,actor,scope,now):
                brief["reconsider"] = previous
            if failure:=org_ci_followup.offer(db,actor,key,now):
                brief["failed_draft"]=failure
            yield dict(brief,reviewer=reviewer)


def _choice(offers):
    options = [{"type":"null"}]
    for review,fields in ((False,("issue","observation","regression")),(True,("decision","reason"))):
        ids = [item["review"]["id"] if review else item["grant_id"] for item in offers if ("review" in item)==review]
        if not ids:
            continue
        props = {"proposal" if review else "grant_id":dict(type="integer",enum=ids)}
        props.update({name:{"type":"string"} for name in fields})
        if review:
            props["decision"]["enum"] = ["approve","decline"]
        options.append(dict(type="object",properties=props,required=list(props),additionalProperties=False))
    returns = [item for item in offers if "reconsider" in item]
    if returns:
        props = dict(predecessor=dict(type="integer",enum=[p["id"] for item in returns for p in item["reconsider"]]),
                     grant_id=dict(type="integer",enum=[item["grant_id"] for item in returns]),
                     observation={"type":"string"},regression={"type":"string"})
        options.append(dict(type="object",properties=props,required=list(props),additionalProperties=False))
    failures = [item for item in offers if "failed_draft" in item]
    if failures:
        props = dict(draft_job=dict(type="integer",enum=[item["failed_draft"]["job"] for item in failures]),
                     grant_id=dict(type="integer",enum=[item["grant_id"] for item in failures]),
                     observation={"type":"string"},regression={"type":"string"})
        options.append(dict(type="object",properties=props,required=list(props),additionalProperties=False))
    return {"anyOf":options}


def offer(db, who, context, schema, now):
    if not installed(db) or not org_requests._private(context) or who["reading_project"]:
        return ""
    offers = list(_available(db,who["id"],now))
    if not offers:
        return ""
    context["private_engineering"] = offers
    schema["properties"]["repo_change"] = _choice(offers)
    guidance="""
Optional repo_change, null to skip. Use only a listed grant for a concrete problem within the owner's
category and goal. Supply a short issue, observed evidence and a falsifiable regression. Keep private
messages, credentials and personal data out. For a review, inspect the evidence and proposed regression
independently. Decline unsupported, unrelated or duplicate work. Give a specific reason for your decision.
For a listed reconsideration use its exact predecessor ID, never rename the issue. Return only with
new evidence or a stronger regression addressing the finding. Every submission uses a proposal slot.
When reviewing a revision, compare previous and current proof. Approve only a material improvement.
Approval queues a bounded private patch for testing. Only the owner can accept a tested commit.
Publication of a reviewed correction on the original failed draft requires separate prior permission."""
    if any("failed_draft" in item or "failed_draft" in item.get("review",{}) for item in offers):
        guidance+="""
For failed_draft, investigate the failed checks as data. If a repair fits the owner's goal, propose
one private revision using draft_job, grant_id, observation and regression. A check name alone
does not diagnose a cause. Skip unrelated failures. Never publish or change CI."""
    return guidance


def current(db, actor, context, now):
    offers = context.get("private_engineering")
    if not offers:
        return True
    # Another member claiming a slot does not invalidate an unrelated owner
    # question. The chosen action must still be available at commit.
    available = {item["target"] for item,_ in targets(db,now)}
    for offer in offers:
        scope = db.execute("""SELECT s.*,g.target FROM org_patch_scopes s
            JOIN org_grants g ON g.id=s.grant_id WHERE s.grant_id=?""",(offer["grant_id"],)).fetchone()
        review=offer.get("review",{})
        author = review.get("author",actor)
        if not scope or scope["target"] not in available or not _permitted(db,now,scope,author):
            return False
        if "failed_draft" in review and not org_ci_followup.current(db,review["id"],now):
            return False
        if "failed_draft" in offer and org_ci_followup.offer(db,actor,offer["grant_id"],now)!=offer["failed_draft"]:
            return False
    return True


def _subject(issue):
    return " ".join(issue.casefold().split())


def _open_assignments(db, repo, base):
    from . import cloud_pull
    for job in db.execute("""SELECT j.case_id,j.description,j.registration,j.status,j.pr_url,j.submit_pr,
            r.registration AS registered
        FROM org_coding j JOIN org_cases c ON j.case_id=c.id
        LEFT JOIN org_repositories r ON r.name=j.repo AND r.base=j.base
        WHERE j.repo=? COLLATE NOCASE AND j.base=? AND c.status!='answered'
          AND j.status IN ('queued','working','testing','submitting','ready','uncertain','opened','revision_requested')
          AND j.id=(SELECT max(id) FROM org_coding WHERE case_id=c.id)""",(repo,base)):
        # A local patch from a superseded registration is history. An
        # unresolved or published draft still blocks either arrival order.
        if (job["registered"] and job["registration"]!=job["registered"]
                and job["status"] in ("ready","revision_requested") and not job["pr_url"]
                and not job["submit_pr"] and not cloud_pull.claimed(db,job["case_id"])):
            continue
        yield job


def _open_subjects(db, repo, base):
    return {_subject(j["description"].partition("\n")[0]) for j in _open_assignments(db,repo,base)}


def pending_private_case(db, repo, description, case_id):
    # A proposal prepends the title to its evidence. Match that title in both
    # arrival orders without merging unrelated owner tickets with a common header.
    if installed(db):
        private = private_case(db,case_id)
        title = _subject(description.partition("\n")[0])
        for job in _open_assignments(db,repo["name"],repo["base"]):
            if job["case_id"]==case_id:
                continue
            if title==_subject(job["description"].partition("\n")[0]) and (private or private_case(db,job["case_id"])):
                return job["case_id"]


def _assignment(db, now, ident, author):
    """Reconstruct the only permissible job from the review being committed."""
    from . import org_runtime
    p = db.execute("""SELECT p.*,s.*,g.target,g.evidence AS required FROM org_patch_proposals p
        JOIN org_patch_scopes s USING(grant_id) JOIN org_grants g ON g.id=s.grant_id
        JOIN org_turns t ON t.id=p.reviewed AND t.member_id=p.reviewer AND t.epoch=s.epoch
        JOIN org_turns a ON a.id=p.proposed AND a.member_id=p.actor AND a.epoch=s.epoch
        WHERE p.id=? AND p.actor=? AND p.actor!=p.reviewer AND p.decision='approve' AND p.job IS NULL
          AND t.charged AND t.status='working' AND t.deadline>? AND a.charged AND a.status='completed'""",
        (ident,author,now)).fetchone()
    if (not p or not _permitted(db,now,p,author) or not org_ci_followup.current(db,ident,now)
            or not any(t["target"]==p["target"] for t,_ in targets(db,now))
            or _subject(p["issue"]) in _open_subjects(db,p["repo"],p["base"])):
        raise store.Conflict("Review the current private engineering permission.")
    description = "\n".join((p["issue"],f"Owner scope · {p['category']} · {p['goal']}",
        "Required evidence · "+p["required"],"Observation · "+p["evidence"],
        "Regression · "+p["regression"],"Engineering review · "+p["reason"]))
    data = dict(action="code_issue",repo=p["repo"],base=p["base"],registration=p["registration"],
                approved=True,confirm_sandbox=True,confirm_source=True,submit_pr=False,description=description,
                request_id=f"private-proposal-{ident}",model=org_runtime._api_pin(db)["model"])
    return data,p["reviewer"]


def authorize(db, now, ident, author, data):
    expected, reviewer = _assignment(db,now,ident,author)
    if expected!=data:
        raise store.Conflict("The proposal changed.")
    return reviewer


def _proof(observation, regression):
    # Ignore cosmetic differences and rearranged text. The independent reviewer
    # still decides whether new evidence actually addresses the prior finding.
    text = unicodedata.normalize("NFKC",observation+" "+regression).casefold()
    # A negative amount is a distinct input. Treat the Unicode minus and
    # keyboard minus as the same sign without counting stray punctuation.
    return set(re.findall(r"(?<!\w)[+-]?\d+(?:\.\d+)?(?!\w)|[^\W_]+",text.replace("−","-")))


def _submit(db, who, now, turn, brief, choice):
    predecessor = choice.get("predecessor")
    draft = choice.get("draft_job")
    if draft is not None:
        evidence = brief.get("failed_draft")
        if not evidence or evidence["job"]!=draft:
            raise store.Conflict("Choose the failed draft on this grant.")
        issue = f"Private revision of draft #{evidence['pull']} at {evidence['head']}"
    elif predecessor is not None:
        previous, = [p for p in brief.get("reconsider",()) if p["id"]==predecessor]
        issue = previous["issue"]
    else:
        issue = store.clean(choice["issue"],160,"issue")
    observation = store.clean(choice["observation"],600,"observation")
    regression = store.clean(choice["regression"],500,"regression")
    subject = _key(brief["repo"].lower(),brief["base"],_subject(issue))
    digest = subject
    if predecessor is not None:
        proof = _proof(observation,regression)
        root = db.execute("SELECT evidence,regression FROM org_patch_proposals WHERE digest=?",(subject,)).fetchone()
        if (not root or proof <= _proof(previous["observation"],previous["regression"])
                or proof <= _proof(*root)):
            raise store.Conflict("New evidence required.")
        # No cycling back to a previously reviewed revision on a new permission.
        digest = _key(subject,sorted(proof))
    if ("\n" in issue or _subject(issue) in _open_subjects(db,brief["repo"],brief["base"])
            or db.execute("SELECT 1 FROM org_patch_proposals WHERE digest=? OR proposed=?",(digest,turn)).fetchone()):
        raise store.Conflict("Already proposed.")
    key, reviewer, actor = brief["grant_id"],brief["reviewer"],who["id"]
    target = db.execute("SELECT target FROM org_grants WHERE id=?",(key,)).fetchone()[0]
    claim = org_grants.claim(db,now,actor,"draft_pr",target,digest,evidence=subject,grant_id=key)
    if not claim:
        raise store.Conflict("Permission unavailable.")
    ident = db.execute("""INSERT INTO org_patch_proposals(grant_id,actor,reviewer,issue,evidence,regression,digest,proposed)
        VALUES(?,?,?,?,?,?,?,?)""",(key,actor,reviewer,issue,observation,regression,digest,turn)).lastrowid
    if predecessor is not None:
        _links(db)
        db.execute("UPDATE org_patch_proposals SET predecessor=? WHERE id=?",(predecessor,ident))
    if draft is not None:
        org_ci_followup.link(db,key,draft,ident)
    # This claim meters proposal submissions only. Paid work uses the Start call
    # budget and a separate fixed number of Sandbox starts, never a GitHub write.
    if not org_grants.finish(db,now,claim,"succeeded",spent_micros=0,receipt=f"proposal-{ident}"):
        raise store.Conflict("Missing proposal receipt.")
    store.event(db,now,actor,"case",f"Review private proposal #{ident}",
                "Check its scope, evidence and proposed regression.",peer=reviewer,notify=True)
    db.execute("UPDATE org_minds SET next_at=min(next_at,?) WHERE id=?",(now,reviewer))
    lineage = f" revising #{predecessor}" if predecessor is not None else ""
    return f"Private proposal #{ident}{lineage} sent to Engineering for independent review."


def _review(db, who, now, turn, brief, choice):
    from . import org_runtime
    review = brief["review"]
    ident, author = review["id"],review["author"]
    decision = choice["decision"]
    reason = store.clean(choice["reason"],500,"review finding")
    if (author==who["id"] or reason.casefold() in {s.casefold() for s in
            (review["issue"],review["observation"],review["regression"])}):
        raise ValueError("Check the proposal independently.")
    if decision=="approve" and (previous:=review.get("previous")) and reason.casefold() in {
            previous[k].casefold() for k in ("reason","observation","regression")}:
        raise ValueError("Check the revised evidence independently.")
    if not db.execute("""UPDATE org_patch_proposals SET decision=?,reviewed=?,reason=?
            WHERE id=? AND reviewer=? AND decision='' AND job IS NULL""",(decision,turn,reason,ident,who["id"])).rowcount:
        raise store.Conflict("Review already closed.")
    if decision=="decline":
        receipt = f"Engineering declined private proposal #{ident}. {reason}"
    else:
        ctl = store.settings(db)
        preparing = db.execute("""SELECT count(*) FROM org_turns WHERE status='preparing'
                                  AND charged=0 AND deadline>?""",(now,)).fetchone()[0]
        used = org_runtime.allowance(db,now)["calls"]+ctl["reserve"]+preparing+org_capacity.reserved_calls(db,now=now)
        if used+org_coding.MAX_CALLS>ctl["budget"]:
            raise store.Conflict("Not enough calls left.")
        data,_ = _assignment(db,now,ident,author)
        job = org_coding.act(db,ctl,data,"api",now,hosted_model=data["model"],assigned_by=author,initiative=ident)
        db.execute("UPDATE org_patch_proposals SET job=?,case_id=? WHERE id=?",(job["job_id"],job["case_id"],ident))
        receipt = f"Engineering approved private proposal #{ident}. Case #{job['case_id']} is queued for testing."
    store.event(db,now,who["id"],"case",f"Private proposal #{ident}",receipt,peer=author,notify=True)
    return receipt


def apply(db, who, context, result, now, turn):
    choice = result.get("repo_change")
    if choice is None:
        return
    db.execute("SAVEPOINT patch_proposal")
    try:
        offers = context.get("private_engineering",[])
        if (not offers or not org_requests._private(context) or not model._matches(choice,_choice(offers))
                or not db.execute("""SELECT 1 FROM org_turns WHERE id=? AND member_id=? AND status='working'
                    AND charged AND deadline>? AND epoch=(SELECT epoch FROM org_control)""",
                    (turn,who["id"],now)).fetchone()):
            raise ValueError
        current = list(_available(db,who["id"],now))
        review = "proposal" in choice
        brief, = [row for row in offers if row in current and (
            row.get("review",{}).get("id")==choice["proposal"] if review else
            "review" not in row and row["grant_id"]==choice["grant_id"])]
        return (_review if review else _submit)(db,who,now,turn,brief,choice)
    except ValueError:
        db.execute("ROLLBACK TO patch_proposal")
        return store.Held("Engineering proposal held. Recheck the permission, evidence, open review and remaining budget.")
    finally:
        db.execute("RELEASE patch_proposal")
