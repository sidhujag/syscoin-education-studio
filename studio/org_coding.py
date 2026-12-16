"""Owner-approved checkouts and revision-bound engineering assignments.

Registration is local. The web client can select a pinned repository, never
supply paths, commands, credentials, Git remotes or a proposed patch.
"""
import argparse
from hashlib import sha256
from pathlib import Path
import json
import re
import time
import uuid

from . import org_engineering as eng, org_store as store
from .org_store import Conflict, compact


MAX_CALLS = 5
ACTIVE = ("queued", "working", "testing", "submitting")
SCHEMA = """
CREATE TABLE IF NOT EXISTS org_repositories(
 name TEXT PRIMARY KEY, path TEXT NOT NULL, identity TEXT NOT NULL,
 base TEXT NOT NULL, target TEXT NOT NULL, can_submit INTEGER NOT NULL, registration TEXT NOT NULL, runner TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS org_coding(
 id INTEGER PRIMARY KEY, case_id INTEGER NOT NULL REFERENCES org_cases(id),
 revision INTEGER NOT NULL, lead TEXT NOT NULL, engineer_id TEXT NOT NULL REFERENCES org_members(id),
 epoch INTEGER NOT NULL, repo TEXT NOT NULL, registration TEXT NOT NULL,
 base TEXT NOT NULL, target TEXT NOT NULL, branch TEXT NOT NULL UNIQUE,
 description TEXT NOT NULL, submit_pr INTEGER NOT NULL, request_id TEXT NOT NULL,
 status TEXT NOT NULL, detail TEXT NOT NULL, updated_at INTEGER NOT NULL,
 calls INTEGER NOT NULL DEFAULT 0, receipt_id INTEGER, head TEXT NOT NULL DEFAULT '',
 summary TEXT NOT NULL DEFAULT '', drafts TEXT NOT NULL DEFAULT '[]', patch TEXT NOT NULL DEFAULT '',
 pr_url TEXT NOT NULL DEFAULT '', lease TEXT NOT NULL DEFAULT '', deadline INTEGER NOT NULL DEFAULT 0,
 turn_id INTEGER REFERENCES org_turns(id), attempt INTEGER NOT NULL DEFAULT 0,
 marketing_requested INTEGER NOT NULL DEFAULT 0, marketing_project INTEGER REFERENCES org_projects(id),
 failure_event_id INTEGER REFERENCES org_events(id)
);
CREATE TABLE IF NOT EXISTS org_code_reviews(
 job_id INTEGER PRIMARY KEY REFERENCES org_coding(id), head TEXT NOT NULL,
 decision TEXT NOT NULL, note TEXT NOT NULL, at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS org_coding_cases ON org_coding(case_id,id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS org_coding_active ON org_coding(case_id)
 WHERE status IN ('queued','working','testing','submitting');
CREATE INDEX IF NOT EXISTS org_coding_queue ON org_coding(status,id);
"""


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='org_coding'").fetchone())


def upgrade(db):
    columns = {r[1] for r in db.execute("PRAGMA table_info(org_coding)")}
    for name, definition in (("marketing_requested","INTEGER NOT NULL DEFAULT 0"),
                             ("marketing_project","INTEGER REFERENCES org_projects(id)"),
                             ("failure_event_id","INTEGER REFERENCES org_events(id)")):
        if name not in columns:
            db.execute(f"ALTER TABLE org_coding ADD COLUMN {name} {definition}")


def register(path, repo, name, *, target="main", allow_pr=False, native=None):
    from . import org_pull
    plan = ""
    if native is not None:
        from .org_native_ci import validate
        plan = compact(validate(native))
    repo = Path(repo).resolve(strict=True)
    org_pull._check_repo(name)
    if not org_pull._TARGET.fullmatch(target):
        raise ValueError("Choose a Git branch to review against.")
    identity = eng._repository(repo)
    eng._git(repo, "check-ref-format", "--branch", target)
    base = eng._head(repo)
    if allow_pr:
        org_pull.verify_origin(repo, name)
        if len(base) != 40:
            raise ValueError("GitHub PRs require SHA-1 Git repositories.")
    with store.database(path,write=True) as db:
        if not installed(db):
            raise ValueError("Open the integrated Studio first.")
        existing = db.execute("SELECT * FROM org_repositories WHERE name=?", (name,)).fetchone()
        row = (name,str(repo),identity,base,target,int(allow_pr))
        # Enabling submission alone must not orphan a local patch. Origin and
        # the pinned checkout were checked above. No work is queued here:
        # retry_pr still requires explicit approval of the exact tested head.
        if (existing and allow_pr and not existing["can_submit"]
                and tuple(existing)[:5] == row[:5] and existing["runner"]==plan):
            db.execute("UPDATE org_repositories SET can_submit=1 WHERE name=?", (name,))
        elif not existing or tuple(existing)[:6] != row or existing["runner"]!=plan:
            db.execute("INSERT OR REPLACE INTO org_repositories VALUES(?,?,?,?,?,?,?,?)",(*row,uuid.uuid4().hex,plan))
            expire(db,int(time.time()))
        return dict(name=name, base=base, target=target, can_submit=bool(allow_pr))


def main():
    from . import credentials
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--db",type=Path,default=credentials.default_data()/"studio.sqlite")
    actions = cli.add_subparsers(dest="action", required=True)
    add = actions.add_parser("register",help="Allow isolated coding on the checkout's committed HEAD")
    add.add_argument("--repo",type=Path,required=True)
    add.add_argument("--name",required=True,help="owner/repository")
    add.add_argument("--target",default="main")
    add.add_argument("--allow-pr",action="store_true",help="Allow the owner to request a GitHub PR on a specific issue")
    add.add_argument("--native",type=Path,help="Owner-provided build and test plan for a pinned local toolchain image")
    remove = actions.add_parser("remove",help="Revoke a checkout and invalidate pending assignments")
    remove.add_argument("--name",required=True)
    actions.add_parser("list")
    opt = cli.parse_args()
    if not opt.db.is_file():
        cli.error("Select the existing integrated Studio database with --db.")
    try:
        if opt.action=="register":
            native = json.loads(eng._read(opt.native),object_pairs_hook=eng._unique) if opt.native else None
            if opt.native and not isinstance(native,dict):
                raise ValueError("Choose a valid native plan.")
            result = register(opt.db,opt.repo,opt.name,target=opt.target,allow_pr=opt.allow_pr,native=native)
        else:
            with store.database(opt.db,write=opt.action=="remove") as db:
                if not installed(db):
                    raise ValueError("Open the integrated Studio first.")
                if opt.action=="remove":
                    db.execute("DELETE FROM org_repositories WHERE name=?",(opt.name,))
                    expire(db,int(time.time()))
                result = repositories(db)
        print(json.dumps(result))
    except (OSError, ValueError) as exc:
        cli.error(str(exc))


def repositories(db):
    return [dict(r,can_submit=bool(r["can_submit"])) for r in db.execute(
        "SELECT name,base,target,can_submit,registration,CASE WHEN runner='' THEN 'python' ELSE 'native' END AS runner FROM org_repositories ORDER BY name")]


def _latest(db, case_id):
    return db.execute("SELECT * FROM org_coding WHERE case_id=? ORDER BY id DESC LIMIT 1",(case_id,)).fetchone()


def applicable(db, job):
    return bool(db.execute("""SELECT 1 FROM org_cases c
        JOIN org_members m ON m.id=c.lead_id AND m.active
        JOIN org_members e ON e.id=:engineer_id AND e.active AND e.sector='engineering'
        JOIN org_repositories r ON r.name=:repo AND r.registration=:registration AND r.base=:base
        WHERE c.id=:case_id AND c.revision=:revision AND c.lead_id=:lead AND (c.status!='answered' OR :status='accepted')
        AND c.decision='' AND (NOT :submit_pr OR r.can_submit)
        AND (SELECT max(id) FROM org_engineering_receipts WHERE case_id=c.id) IS :receipt_id""",
        dict(job)).fetchone())


def previous(db,job):
    # A retry of a failed revision still needs the last reviewed proposal.
    # Never carry source into a new checkout or a reassigned case.
    prior = db.execute("""SELECT j.id,j.head,j.patch,j.drafts,r.note AS review_note
           FROM org_coding j JOIN org_code_reviews r ON j.id=r.job_id AND r.head=j.head
           WHERE j.case_id=? AND j.id<? AND j.status='revision_requested'
             AND j.revision=? AND j.lead=? AND j.registration=? AND r.decision='revise'
           ORDER BY j.id DESC LIMIT 1""",
           (job["case_id"], job["id"], job["revision"], job["lead"], job["registration"])).fetchone()
    if prior:
        return dict(prior,drafts=json.loads(prior["drafts"]))


def view(db, case_id, *, private=False):
    if not installed(db):
        return None
    job = _latest(db,case_id)
    if not job:
        return None
    out = {k:job[k] for k in ("id","case_id","revision","status","detail","repo","base","head","branch",
                               "pr_url","calls","updated_at","target")}
    out.update(current=applicable(db,job) and job["status"]!="stale",
               engineer=store.member(db,job["engineer_id"],active=False)["name"])
    if private:
        project = job["marketing_project"]
        phase = db.execute("SELECT phase FROM org_briefs_workflow WHERE project_id=?", (project,)).fetchone() if project else None
        out.update(marketing_requested=bool(job["marketing_requested"]), marketing_project=project,
                   marketing_phase=phase[0] if phase else None)
        filename = db.execute("PRAGMA database_list").fetchone()[2]
        directory = Path(filename).parent
        case_dir = directory / "coding" / job["branch"].split("/")[1] / str(job["attempt"])
        repo = db.execute("SELECT runner FROM org_repositories WHERE registration=?",(job["registration"],)).fetchone()
        review = db.execute("SELECT at,note FROM org_code_reviews WHERE job_id=?",(job["id"],)).fetchone()
        if not job["head"]:
            out["previous"] = previous(db,job)
        out.update(reviewed_at=review["at"] if review else None,review_note=review["note"] if review else "",
                   description=job["description"], artifacts=str(case_dir) if filename and job["attempt"] else "",
                   runner=("native" if repo[0] else "python") if repo else "",
                   summary=job["summary"], patch=job["patch"], drafts=json.loads(job["drafts"]),
                   submit_pr=bool(job["submit_pr"]), max_calls=MAX_CALLS,request_id=job["request_id"])
    return out


def unconfirmed(job):
    # An approved push can lose its acknowledgement even if the *next*
    # reconciliation request is cancelled before it runs.
    return bool(job["submit_pr"] and job["head"] and not job["pr_url"])


def expire(db, now):
    if not installed(db):
        return
    ctl = store.settings(db)
    for job in db.execute("SELECT * FROM org_coding WHERE status IN ('queued','working','testing','submitting')").fetchall():
        valid = ctl["enabled"] and ctl["epoch"]==job["epoch"] and applicable(db,job)
        if valid and (job["status"]=="queued" or job["deadline"]>now):
            continue
        if unconfirmed(job):
            status, detail = "uncertain", "GitHub handoff interrupted. Verify this branch before retrying."
        elif valid:
            status, detail = "failed", "The engineer stopped responding. Review the attempt before starting again."
        else:
            status, detail = "stale", "Assignment, repository or organization changed. Review before restarting."
        # An outstanding push may still have a reply in flight. A retry cannot
        # claim its branch until that worker exits or its original lease lapses.
        db.execute("UPDATE org_coding SET status=?,detail=?,updated_at=?,lease=? WHERE id=?",
                   (status,detail,now,job["lease"] if status=="uncertain" else "",job["id"]))
        from . import cloud_background
        cloud_background.clear(db)


def _new_case(db, now, data, description, lead):
    title = description.splitlines()[0][:120]
    key = db.execute("""INSERT INTO org_cases(revision,lead_id,title,criteria,next_action,due_at,
        call_budget,remaining_calls,status,created_at,updated_at)
        VALUES(1,?,?,?,?,?,?,?,'unanswered',?,?)""",
        (lead,title,"Reproduce the reported issue and verify the change with a regression test.",
         "Prepare a tested patch for owner review.",now+86400,MAX_CALLS,MAX_CALLS,now,now)).lastrowid
    case = db.execute("SELECT * FROM org_cases WHERE id=?",(key,)).fetchone()
    db.execute("""INSERT INTO org_case_history(case_id,revision,operation,note,evidence,at,lead_id,
        status,request_id,details) VALUES(?,1,'create','Assigned an engineering issue.','',?,?,'unanswered',?,?)""",
        (key,now,lead,data["request_id"],compact(dict(case))))
    return case


def _engineer(db, lead):
    from . import org_reviews
    skill=("(SELECT coalesce(max(level),0) FROM org_advances WHERE actor=m.id)"
           if org_reviews.installed(db) else "0+0")
    row = db.execute(f"""SELECT m.id FROM org_members m WHERE active AND sector='engineering'
        ORDER BY (m.id=? AND rank='staff') DESC,
        NOT EXISTS(SELECT 1 FROM org_coding WHERE engineer_id=m.id AND status IN ('working','testing','queued')) DESC,
        (rank='staff') DESC,{skill} DESC,
        (SELECT count(*) FROM org_milestones WHERE member_id=m.id AND kind IN ('accepted','owner_accept','repair','verified')) DESC,
        (m.id='engineering-tools') DESC,(m.id=?) DESC,m.id LIMIT 1""",(lead,lead)).fetchone()
    if not row:
        raise ValueError("Assign an active engineer first.")
    return row[0]


def _start(db, now, ctl, data, case, prior, *, assigned_by="owner"):
    if data.get("approved") is not True or type(data.get("submit_pr")) is not bool:
        raise ValueError("Confirm this coding assignment and its destination.")
    if data.get("marketing") and not data["submit_pr"]:
        raise ValueError("Marketing needs a confirmed pull request. Open it first or choose GitHub submission.")
    name = store.clean(data.get("repo"),140,"repository")
    repo = db.execute("SELECT * FROM org_repositories WHERE name=?",(name,)).fetchone()
    if not repo or data.get("base")!=repo["base"]:
        raise Conflict("The approved checkout changed. Select it again.")
    if (data["submit_pr"] or repo["runner"] or "registration" in data) and data.get("registration")!=repo["registration"]:
        raise Conflict("The GitHub destination changed. Review it again.")
    if data["submit_pr"] and not repo["can_submit"]:
        raise ValueError("GitHub submission is disabled for this checkout.")
    description = store.clean(data.get("description",""),4000,"issue",optional=case is not None)
    if case is None:
        # Two tabs may produce different request IDs for the same owner intent.
        # A prior deployment’s patch is read-only history. An independently
        # authorized deployment can handle a fresh incident on the same SHA.
        deployment=assigned_by=="coordinator" and repo["path"]=="deployment"
        existing = db.execute("""SELECT j.case_id FROM org_coding j JOIN org_cases c ON c.id=j.case_id
             WHERE j.repo=? AND j.base=? AND j.description=? AND (c.status!='answered' OR j.pr_url!='')
               AND j.status IN ('queued','working','testing','submitting','uncertain','ready','opened','accepted')
               AND (NOT ? OR j.registration=? OR j.status!='ready' OR j.pr_url!='')
               AND j.id=(SELECT max(id) FROM org_coding WHERE case_id=c.id) LIMIT 1""",
             (name,repo["base"],description,deployment,repo["registration"])).fetchone()
        if existing:
            raise Conflict(f"This issue is already assigned. Open case #{existing[0]} to review it.")
        manager = db.execute("""SELECT id FROM org_members WHERE active AND sector='engineering'
            AND parent_id='coordinator' AND rank='manager'""").fetchone()
        case = _new_case(db,now,data,description,manager[0] if manager else _engineer(db,""))
    if case["decision"] or case["status"]=="answered":
        raise Conflict("Use an open case with no pending decision.")
    store.member(db,case["lead_id"])
    if prior and (prior["status"] in ACTIVE or prior["status"]=="uncertain" or prior["pr_url"] or
                  prior["id"]!=data.get("previous_job_id") or
                  (prior["status"] in ("ready","opened") and applicable(db,prior))):
        raise Conflict("Review the current engineering assignment first.")
    if not prior and data.get("previous_job_id",0)!=0:
        raise Conflict("The prior job changed. Refresh this case.")
    if prior and prior["status"]=="revision_requested":
        review = db.execute("SELECT note FROM org_code_reviews WHERE job_id=?",(prior["id"],)).fetchone()
        description = store.clean("\n".join([prior["description"],"Owner review: "+review["note"],description]),
                                  12000,"combined instructions")
    elif prior and not description:
        description = prior["description"]
    elif (prior and prior["repo"]==name and prior["revision"]==case["revision"]
          and description!=prior["description"]):
        description = store.clean(prior["description"]+"\nAdditional instructions: "+description,
                                  12000,"combined instructions")
    receipt = eng._latest(db,case["id"])
    engineer = _engineer(db,case["lead_id"])
    branch = f"codex/studio-{case['id']}-{uuid.uuid4().hex[:16]}"
    job_id = db.execute("""INSERT INTO org_coding(case_id,revision,lead,engineer_id,epoch,repo,registration,
         base,target,branch,description,submit_pr,request_id,status,detail,updated_at,receipt_id,marketing_requested)
         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,'queued','Waiting for Engineering.',?,?,?)""",
         (case["id"],case["revision"],case["lead_id"],engineer,ctl["epoch"],name,repo["registration"],
          repo["base"],repo["target"],branch,description,int(data["submit_pr"]),data["request_id"],now,
          receipt["id"] if receipt else None,int(data.get("marketing",False)))).lastrowid
    store.event(db,now,assigned_by,"case",f"Engineering assigned case #{case['id']}",peer=engineer)
    return dict(case_id=case["id"],revision=case["revision"],job_id=job_id)


def act(db, ctl, data, provider, now, *, assigned_by="owner", hosted_model=None):
    if not installed(db):
        raise ValueError("Open the integrated Studio to assign engineers.")
    expire(db,now)
    action = data["action"]
    if "marketing" in data and type(data["marketing"]) is not bool:
        raise ValueError("Choose whether to request Marketing drafts.")
    if hosted_model:
        if assigned_by=="coordinator":
            from . import cloud_maintenance, cloud_snapshot
            if (action!="code_issue" or data.get("repo")!=cloud_snapshot.REPO
                    or not cloud_maintenance.authorized(db,hosted_model)):
                raise Conflict("No matching Studio maintenance permission.")
        if provider!="api" or assigned_by not in ("owner","coordinator") or action not in ("code_issue","review_code","cancel_coding"):
            raise Conflict("Choose an owner-approved cloud assignment.")
        if action=="code_issue" and (
                not ctl["enabled"] or data.get("model")!=hosted_model or data.get("confirm_source") is not True
                or data.get("confirm_sandbox") is not True or data.get("submit_pr") is not False
                or not db.execute("""SELECT 1 FROM org_repositories WHERE name=? AND registration=?
                    AND path IN ('cloud','deployment') AND can_submit=0 AND runner=''""",
                    (data.get("repo"),data.get("registration"))).fetchone()):
            raise Conflict("Review the cloud repository, source access and test costs before assigning.")
    elif action not in ("cancel_coding","review_code","brief_code") and (not ctl["enabled"] or provider!="codex"):
        raise Conflict("Start the organization with Codex before assigning work.")
    case = prior = None
    if action!="code_issue" or "case_id" in data:
        key = store.integer(data.get("case_id"),1,2**63-1,"case")
        case = db.execute("SELECT * FROM org_cases WHERE id=?",(key,)).fetchone()
        if not case or case["revision"]!=store.integer(data.get("revision"),1,2**63-1,"revision"):
            raise Conflict("Review the latest case revision.")
        prior = _latest(db,key)
    if action=="code_issue":
        result = _start(db,now,ctl,data,case,prior,assigned_by=assigned_by)
        if hosted_model:
            db.execute("""CREATE TABLE IF NOT EXISTS org_cloud_jobs(
                job_id INTEGER PRIMARY KEY, registration TEXT NOT NULL, repo TEXT NOT NULL,
                base TEXT NOT NULL, prior_turn INTEGER NOT NULL, sandbox_starts INTEGER NOT NULL DEFAULT 0)""")
            db.execute("""INSERT INTO org_cloud_jobs(job_id,registration,repo,base,prior_turn)
                       VALUES(?,?,?,?,(SELECT coalesce(max(id),0) FROM org_turns))""",
                       (result["job_id"],data["registration"],data["repo"],data["base"]))
            if data.get("background") is True:
                from . import cloud_background
                cloud_background.enable(db,result["job_id"])
        return result
    if not prior or prior["id"]!=store.integer(data.get("job_id"),1,2**63-1,"job"):
        raise Conflict("Review the latest job.")
    if action=="review_code":
        return _review(db,now,data,case,prior)
    if action=="brief_code":
        if data.get("approved") is not True or data.get("head")!=prior["head"]:
            raise Conflict("Confirm the tested commit before briefing Marketing.")
        key = brief_marketing(db,now,prior)
        db.execute("UPDATE org_coding SET request_id=? WHERE id=?",(data["request_id"],prior["id"]))
        return dict(case_id=case["id"],revision=case["revision"],job_id=prior["id"],project_id=key)
    if action=="cancel_coding":
        if prior["status"] not in ("queued","working","testing"):
            raise Conflict("This job is no longer cancellable.")
        if unconfirmed(prior):
            db.execute("""UPDATE org_coding SET status='uncertain',detail='Retry cancelled. Check this branch on GitHub.',
                updated_at=?,request_id=? WHERE id=?""",(now,data["request_id"],prior["id"]))
        else:
            db.execute("""UPDATE org_coding SET status='cancelled',lease='',detail='Cancelled by owner.',
                updated_at=?,request_id=? WHERE id=?""",(now,data["request_id"],prior["id"]))
        from . import cloud_background
        cloud_background.clear(db)
    elif action=="retry_pr":
        if (data.get("approved") is not True or prior["head"]!=data.get("head") or
                prior["status"] not in ("ready","uncertain") or not applicable(db,prior)
                or not db.execute("SELECT 1 FROM org_repositories WHERE name=? AND can_submit",
                                  (prior["repo"],)).fetchone()):
            raise Conflict("Confirm a current tested change on an approved GitHub repository.")
        db.execute("""UPDATE org_coding SET status='queued',epoch=?,submit_pr=1,detail='Waiting to check GitHub.',
            updated_at=?,request_id=?,marketing_requested=max(marketing_requested,?) WHERE id=?""",
            (ctl["epoch"],now,data["request_id"],int(data.get("marketing",False)),prior["id"]))
    return dict(case_id=case["id"],revision=case["revision"],job_id=prior["id"])


def pr_proof(url,number,head):
    # Keep the historical org_pull receipt order independent of the transport.
    return sha256(compact(dict(url=url,number=number,head=head)).encode()).hexdigest()


def verified_delivery(db, case_id, now, *, job_id=None, after=0, since=0):
    # Verify a historical success against that job's own receipt. A later
    # checkout registration or case revision can change the current head.
    rows = db.execute("""SELECT r.*,j.status,j.submit_pr,j.pr_url,j.repo
        FROM org_coding j JOIN org_engineering_receipts r ON r.id=j.receipt_id
        WHERE j.case_id=? AND j.id>? AND (? IS NULL OR j.id=?) AND j.status IN ('ready','opened','accepted')
          AND r.case_id=j.case_id AND r.case_revision=j.revision AND r.lead_id=j.lead
          AND r.phase='tested' AND r.base=j.base AND r.head=j.head
          AND r.at BETWEEN ? AND j.updated_at AND j.updated_at<=?
        ORDER BY j.id""", (case_id,after,job_id,job_id,since,now))
    for row in rows:
        try:
            receipt = eng._receipt(row,eng._case(db,row["case_id"]),detail=True,latest=False)
            if not receipt:
                continue
            checks = receipt["recorded_evidence"]
            if not all(checks.get(k,{}).get("status")=="passed" for k in eng._LOCAL):
                continue
            evidence = json.loads(row["evidence"])
            if evidence.get("automated") is not True:
                continue
            if row["submit_pr"] or row["status"]=="opened":
                match = re.fullmatch(r"https://github\.com/"+re.escape(row["repo"])+r"/pull/([1-9][0-9]{0,17})",
                                     row["pr_url"], re.I)
                pr = checks.get("draft_pr",{})
                if (not match or not row["submit_pr"] or row["status"]=="ready" or pr.get("status")!="open"
                        or pr["record_sha256"]!=pr_proof(row["pr_url"],int(match[1]),row["head"])):
                    continue
            return True
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError):
            continue
    return False


def _recovered(db, failed, now):
    return verified_delivery(db, failed["case_id"], now, after=failed["job_id"], since=failed["created_at"])


def reconcile_failures(db, now, *, case_id=None):
    """Resolve only superseded coding failures in the caller's transaction."""
    if not installed(db) or not db.execute("""SELECT 1 FROM org_events
            WHERE attention=1 AND resolved_at IS NULL AND kind='case' AND title GLOB 'Case #* · failed'
            LIMIT 1""").fetchone():
        return 0
    # Legacy notices have no job link. Require an unambiguous one-to-one
    # match even if an owner already handled one same-second lookalike.
    matches = db.execute("""SELECT * FROM (
        SELECT e.id,e.created_at,e.resolved_at,j.id AS job_id,j.case_id,j.failure_event_id,
            count(*) OVER (PARTITION BY j.id) AS events,count(*) OVER (PARTITION BY e.id) AS jobs
        FROM org_events e JOIN org_coding j
          ON e.title='Case #'||j.case_id||' · failed' AND e.created_at=j.updated_at
         AND e.member_id=j.engineer_id AND e.peer_id=j.lead AND e.body=j.detail
        WHERE e.attention=1 AND e.kind='case'
          AND e.work_id IS NULL AND e.reply_to IS NULL AND e.sources='[]'
          AND j.status='failed' AND (j.failure_event_id IS NULL OR j.failure_event_id=e.id)
          AND (? IS NULL OR j.case_id=?)) WHERE resolved_at IS NULL""", (case_id,case_id)).fetchall()
    count = 0
    for row in matches:
        if row["failure_event_id"] is None and (row["events"]!=1 or row["jobs"]!=1):
            continue
        if _recovered(db,row,now):
            count += db.execute("UPDATE org_events SET resolved_at=? WHERE id=? AND resolved_at IS NULL",
                                (now,row["id"])).rowcount
    return count


def marketing_payload(db,job):
    """Use only PR facts bound to the exact GitHub and local verification receipts."""
    receipt = eng.summary(db,job["case_id"])
    row = eng._latest(db,job["case_id"])
    url,head = job["pr_url"],job["head"]
    match = re.fullmatch(r"https://github\.com/"+re.escape(job["repo"])+r"/pull/([1-9][0-9]{0,17})",url)
    if (not match or not job["submit_pr"] or job["status"] not in ("opened","accepted")
            or _latest(db,job["case_id"])["id"]!=job["id"] or not applicable(db,job)
            or not receipt or not receipt["current"] or receipt["phase"]!="tested"
            or receipt["id"]!=job["receipt_id"] or receipt["head"]!=head or receipt["base"]!=job["base"]
            or receipt["draft_pr"]!="open" or not all(receipt[k]=="passed" for k in eng._LOCAL)):
        raise Conflict("Review the latest confirmed pull request and its local checks first.")
    number = int(match[1])
    proof = json.loads(row["evidence"])
    if (not proof.get("automated") or
            proof["draft_pr"]["record_sha256"]!=pr_proof(url,number,head)):
        raise Conflict("The pull request no longer matches the engineering receipt.")
    # Never pass the original issue, patch, private review, local drafts or test logs.
    title = f"Announcement brief · {job['repo'].split('/')[-1][:65]} #{number} · {head[:10]}"
    intro = (f"Engineering submitted {url} for review. Tested commit {head}. "
             "The regression failed on the base and passed with the patch. Only the configured local checks are verified. "
             "Describe it as proposed. Do not imply a merge, release or deployment. "
             "Marketing, choose the angle and channels that fit the audience. One channel is enough. "
             "If this is a routine fix with no announcement value, explain why to Aster instead. "
             "Otherwise, label each draft by channel in one deliverable. Explain the user benefit in plain language and link the PR. "
             "Send drafts to Aster for private review. Only the owner can approve publication. No posting.\nEngineering summary\n")
    summary = " ".join(job["summary"].split())
    room = 1200-len(intro)
    if len(summary)>room:
        summary = summary[:room-1].rsplit(" ",1)[0]+"…"
    return dict(track="marketing",title=title,body=store.clean(intro+summary,1200,"marketing brief"))


def brief_marketing(db,now,job):
    from . import org_coordination
    payload = marketing_payload(db,job)
    if job["marketing_project"]:
        return job["marketing_project"]
    key = org_coordination.create(db,now,payload,True)["project_id"]
    db.execute("""UPDATE org_coding SET marketing_requested=1,marketing_project=?,updated_at=?,
                  detail=CASE WHEN status='opened' THEN 'GitHub confirmed the tested commit. Awaiting your review.'
                              ELSE detail END
                  WHERE id=?""",(key,now,job["id"]))
    return key


def reschedule(db,previous,case):
    """Carry the existing test result across bookkeeping edits, never a change in scope."""
    metadata = {"updated_at","revision","due_at","call_budget","remaining_calls","evidence"}
    if not installed(db) or any(previous[k]!=case[k] for k in previous if k not in metadata):
        return
    job = _latest(db,case["id"])
    if (not job or job["revision"]!=previous["revision"] or job["status"] not in
            ("ready","opened","revision_requested","uncertain")):
        return
    check = dict(job,revision=case["revision"])
    if not applicable(db,check):
        return
    receipt = eng._latest(db,case["id"])
    if (not receipt or receipt["case_revision"]!=previous["revision"] or receipt["phase"]!="tested"
            or receipt["lead_id"]!=job["lead"] or receipt["base"]!=job["base"] or receipt["head"]!=job["head"]):
        return
    rid = db.execute("""INSERT INTO org_engineering_receipts
          (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
          SELECT case_id,?,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence
          FROM org_engineering_receipts WHERE id=?""",(case["revision"],job["receipt_id"])).lastrowid
    db.execute("UPDATE org_coding SET revision=?,receipt_id=? WHERE id=?",(case["revision"],rid,job["id"]))


def report(db,now,job,status,detail,*,owner=False):
    """Keep the audit trail but deliver only the latest outcome of this job."""
    title = f"Engineering case #{job['case_id']} · job #{job['id']} · "
    db.execute("""UPDATE org_events SET unread=0 WHERE kind='case' AND unread=1
                  AND member_id IN (?, 'owner') AND peer_id=? AND substr(title,1,?)=?""",
               (job["engineer_id"],job["lead"],len(title),title))
    store.event(db,now,"owner" if owner else job["engineer_id"],"case",
                title+status,detail,peer=job["lead"],notify=True)
    if status in ("ready","opened","accepted"):
        reconcile_failures(db,now,case_id=job["case_id"])
    if status in ("ready","opened"):
        from . import org_improve
        org_improve.reconsider(db,job["case_id"])


def _review(db,now,data,case,job):
    decision = data.get("decision")
    accept = decision=="accept"
    if (data.get("approved") is not True or data.get("head")!=job["head"]
            or decision not in ("accept","revise") or job["status"] not in ("ready","opened")
            or (not accept and job["status"]=="opened") or not applicable(db,job)
            or db.execute("SELECT 1 FROM org_case_threads WHERE case_id=?",(case["id"],)).fetchone()):
        raise Conflict("Review the current tested commit on a private case.")
    note = store.clean(data.get("note",""),800,"review note",optional=accept)
    receipt = eng._latest(db,case["id"])
    proof = json.loads(receipt["evidence"])
    checks = eng.summary(db,case["id"])
    if (receipt["head"]!=job["head"] or receipt["phase"]!="tested" or not proof.get("automated")
            or not all(checks[k]=="passed" for k in eng._LOCAL)):
        raise Conflict("Review the latest engineering evidence.")
    db.execute("INSERT INTO org_code_reviews VALUES (?,?,?,?,?)",(job["id"],job["head"],decision,note,now))
    if accept:
        from . import org_reviews
        org_reviews.owner_accept(db,job,now)
    status = "accepted" if accept else "revision_requested"
    detail = "Accepted locally by owner." if accept else "Owner requested changes. Assign the revision when ready."
    revision = case["revision"]+1
    db.execute("""UPDATE org_cases SET revision=?,updated_at=?,status=?,answered_at=?,remaining_calls=?,next_action=?
                  WHERE id=?""",(revision,now,"answered" if accept else "reopened",now if accept else None,
                                 0 if accept else MAX_CALLS,detail,case["id"]))
    fresh = db.execute("SELECT * FROM org_cases WHERE id=?",(case["id"],)).fetchone()
    db.execute("""INSERT INTO org_case_history(case_id,revision,operation,note,evidence,at,lead_id,status,request_id,details)
                 VALUES(?,?,?,?,?,?,?,?,?,?)""",(case["id"],revision,status,note or detail,job["head"],now,
                       fresh["lead_id"],fresh["status"],data["request_id"],compact(dict(fresh))))
    proof["local_review"] = decision
    rid = db.execute("""INSERT INTO org_engineering_receipts
          (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
          SELECT case_id,?,lead_id,?,repo_digest,base,head,patch_sha256,plan_sha256,phase,?
          FROM org_engineering_receipts WHERE id=?""",(revision,now,compact(proof),receipt["id"])).lastrowid
    db.execute("""UPDATE org_coding SET status=?,detail=?,revision=?,updated_at=?,receipt_id=?,request_id=?
                 WHERE id=?""",(status,detail,revision,now,rid,data["request_id"],job["id"]))
    report(db,now,job,status,detail+" "+job["head"],owner=True)
    db.execute("UPDATE org_minds SET focus=? WHERE id=? AND focus LIKE ?",
               (f"Case #{case['id']} · "+detail,job["engineer_id"],f"Case #{case['id']} · %"))
    if job["lead"]!=job["engineer_id"]:
        store.event(db,now,"owner","case",f"Case #{case['id']} · {detail}",note,peer=job["engineer_id"])
    return dict(case_id=case["id"],revision=revision,job_id=job["id"])


if __name__ == "__main__":
    main()
