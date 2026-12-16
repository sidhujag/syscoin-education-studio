"""Execute one engineering assignment. Release database locks before Git, inference or CI."""
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
import uuid

from . import codex_runner, org_coding as jobs, org_coder, org_ci, org_patch, org_pull
from . import org_engineering as eng, org_runtime as runtime, org_store as store
from . import cloud_background as background
from .org_store import compact, database
from .swarm import StepError


def _sha(data):
    return sha256(data).hexdigest()


def _budget_full(db, ctl, now, job, hosted, *, sending=False):
    if not ctl["budget"]:
        return False
    used = runtime.allowance(db,now)["calls"] + ctl["reserve"]
    if hosted:
        from . import org_capacity
        # Older assignments retain their remaining allowance even while
        # fetching source or testing. Their preparations count only once.
        used += org_capacity.reserved_calls(db,before=job["id"],now=now)
        used += db.execute("""SELECT count(*) FROM org_turns WHERE epoch=? AND status='preparing'
                              AND charged=0 AND deadline>? AND id!=?""",
                           (ctl["epoch"],now,job["turn_id"] if sending else -1)).fetchone()[0]
    return used >= ctl["budget"]


def _capacity(db, swarm, now, job, *, resume=False):
    ctl = store.settings(db)
    active = runtime._active_slots(db)
    hosted = runtime.api_model(swarm)
    if hosted:
        from . import org_capacity
        ceiling = getattr(swarm,"org_parallelism",1)
        if (getattr(swarm,"org_cloud_engineering",False) is not True
                or not runtime.api_authorized(db,swarm)
                or not org_capacity.available(db,now,ceiling=ceiling,job_id=job["id"])):
            return None
        limit = org_capacity.status(db,now,ceiling)["effective"]
        slots = org_capacity.SLOTS
    else:
        if not runtime._provider_current(db,swarm,None):
            return None
        limit = runtime._parallelism(swarm)
        slots = runtime.WORKER_SLOTS
    if (not ctl["enabled"] or runtime.provider_hold(ctl,now) or runtime._interactive_work(db,swarm.model_provider)
            or runtime.org_room.pending(db) or job["engineer_id"] in active.values()
            or (active and (limit==1 or any(k not in (*slots,runtime.VOICE_SLOT) for k in active)))
            or (not resume and _budget_full(db,ctl,now,job,hosted))):
        return None
    return next((s for s in slots[:limit] if s not in active),None)


def _claim(db, swarm, now):
    jobs.expire(db,now)
    runtime._expire_turns(db,now)
    for job in db.execute("""SELECT j.* FROM org_coding j WHERE status='queued' AND deadline<=?
            AND NOT EXISTS(SELECT 1 FROM org_coding b WHERE b.engineer_id=j.engineer_id
              AND b.status IN ('working','testing','submitting')) ORDER BY j.id""",(now,)):
        resume=job["calls"] and background.assignment(db,job["id"])
        if not _capacity(db,swarm,now,job,resume=resume):
            continue
        lease = uuid.uuid4().hex
        db.execute("""UPDATE org_coding SET status='working',lease=?,deadline=?,updated_at=?,
                     detail='Inspecting the pinned checkout.' WHERE id=?""",(lease,now+600,now,job["id"]))
        return job["id"],lease


class Assignment:
    def __init__(self, swarm, clock, key, lease):
        self.swarm, self.path, self.clock = swarm, swarm.db_path, clock
        self.hosted_model = runtime.api_model(swarm)
        self.key, self.lease = key, lease
        self.progress=self.step=None

    def now(self):
        return int(self.clock())

    def live(self, db):
        row = db.execute("SELECT * FROM org_coding WHERE id=? AND lease=?",(self.key,self.lease)).fetchone()
        ctl = store.settings(db)
        if (not row or row["status"] not in ("working","testing","submitting") or row["deadline"]<=self.now()
                or not runtime._provider_current(db,self.swarm,self.hosted_model) or runtime._shutdown(self.swarm)
                or not ctl["enabled"] or row["epoch"]!=ctl["epoch"] or not jobs.applicable(db,row)):
            raise runtime.Interrupted()
        if self.hosted_model:
            from . import cloud_source
            if getattr(self.swarm,"org_cloud_engineering",False) is not True:
                raise runtime.Interrupted()
            if row["submit_pr"] or row["pr_url"] or row["marketing_requested"] or row["marketing_project"] is not None:
                raise eng.Refused("Hosted assignments support private patch review only.")
            repo = db.execute("""SELECT r.* FROM org_repositories r JOIN org_cloud_jobs h
                    ON h.repo=r.name AND h.base=r.base AND h.registration=r.registration
                    WHERE h.job_id=:id AND h.repo=:repo AND h.base=:base AND h.registration=:registration
                    AND r.target=:target""",dict(row)).fetchone()
            if not repo or not cloud_source.allowed(repo):
                raise eng.Refused("Review the hosted repository and authorize a fresh assignment.")
        return row

    def guard(self):
        with database(self.path) as db:
            self.live(db)

    def sandbox_start(self, phase):
        """Persist each authorized VM creation attempt, even on a lost reply."""
        with database(self.path,write=True) as db:
            row = self.live(db)
            if not self.hosted_model or row["status"]!="testing" or row["attempt"] not in (1,2):
                raise runtime.Interrupted()
            prior = (row["attempt"]-1)*len(eng._LOCAL) + eng._LOCAL.index(phase)
            if db.execute("""UPDATE org_cloud_jobs SET sandbox_starts=sandbox_starts+1
                              WHERE job_id=? AND sandbox_starts=?""",(self.key,prior)).rowcount != 1:
                raise runtime.Interrupted()

    def verify_source(self):
        self.guard()
        if self.hosted_model:
            from . import cloud_source
            cloud_source.verify(self.repo,self.source)
            return
        if (eng._repository(self.source)!=self.repo["identity"] or
                eng._head(self.source)!=self.repo["base"]):
            raise eng.Refused("The original checkout changed. Register the new base and review the issue again.")

    def current(self, db, now):
        # Also runs inside the final provider authorization transaction.
        job = self.live(db)
        ctl = store.settings(db)
        if (runtime.provider_hold(ctl,now) or job["calls"]>=jobs.MAX_CALLS or
                _budget_full(db,ctl,now,job,self.hosted_model,sending=True)):
            return False
        db.execute("UPDATE org_coding SET calls=calls+1,updated_at=? WHERE id=?",(now,self.key))
        if self.step:
            self.step.reserve(db,job["turn_id"],now)
        return True

    def ask(self, context, schema, instructions):
        with database(self.path,write=True) as db:
            job = self.live(db)
            now = self.now()
            actor=job["engineer_id"]
            effort="high"
            if self.hosted_model:
                from . import org_reviews
                if org_reviews.level(db,actor)>=3:
                    effort="xhigh"
            if self.progress:
                self.ordinal+=1
                self.step=background.Step(self,context,schema,instructions,effort)
                cached=self.step.cached(db)
                if cached is not None:
                    return cached
            if job["calls"]>=jobs.MAX_CALLS:
                raise eng.Refused("The assignment used its model allowance. Review the issue and earlier attempt.")
            slot = _capacity(db,self.swarm,now,job)
            if slot is None:
                raise eng.Refused("No background capacity is available. Retry when the organization has capacity.")
            key,_,model = runtime._reserve(db,store.settings(db),actor,now,
                slot=slot if self.hosted_model or runtime._parallelism(self.swarm)>1 else "",
                model=self.hosted_model or runtime.org_growth.MODEL)
            db.execute("UPDATE org_reasoning SET effort=?,reason='Engineering issue' WHERE turn_id=?",(effort,key))
            db.execute("""UPDATE org_coding SET turn_id=?,detail='Reading source and preparing the change.',
                          deadline=?,updated_at=? WHERE id=?""",(key,now+600,now,self.key))
        def before_send():
            self.verify_source()
            options = dict(hosted_model=self.hosted_model,coding=True) if self.hosted_model else {}
            runtime._sending(self.path,key,self.clock,inputs=self,swarm=self.swarm,**options)
        usage, status, unspent = None,"interrupted",False
        try:
            request = (runtime.api_request(self.swarm,"engineering",key=key,clock=self.clock)
                       if self.hosted_model else codex_runner.request)
            if self.step:
                self.step.start(key,request,before_send)
            result,usage = request("engineering_issue",model,context,schema,instructions,
                output_tokens=16000, timeout=260, effort=effort,before_send=before_send)
            with database(self.path) as db:
                runtime._live(db,key,self.now())
                self.live(db)
            if not codex_runner._matches(result,schema):
                raise eng.Refused("The engineering response was incomplete.")
            status = "completed"
            return result
        except background.Deferred:
            status=None
            raise
        except StepError as exc:
            usage,unspent = exc.usage,exc.unspent
            status = "failed"
            raise
        finally:
            if status:
                with database(self.path,write=True) as db:
                    # Match the turn refund only if this send reserved a job call.
                    if unspent and usage in (None, (0, 0)):
                        db.execute("""UPDATE org_coding SET calls=calls-1
                               WHERE id=? AND turn_id=? AND calls>0 AND head=''
                               AND EXISTS (SELECT 1 FROM org_turns WHERE id=? AND charged=1
                                           AND finished_at IS NULL)""", (self.key,key,key))
                    runtime._receipt(db,key,self.now(),usage,status,f"Engineering case #{job['case_id']}",unspent=unspent)

    def run(self):
        with database(self.path) as db:
            job = self.live(db)
            self.repo = db.execute("SELECT * FROM org_repositories WHERE name=?",(job["repo"],)).fetchone()
            case = db.execute("SELECT * FROM org_cases WHERE id=?",(job["case_id"],)).fetchone()
            source = db.execute("SELECT url FROM org_case_threads WHERE case_id=? ORDER BY rowid LIMIT 1",
                                (case["id"],)).fetchone()
            engineer = store.member(db,job["engineer_id"])
            issue = dict(title=case["title"],criteria=case["criteria"],next_action=case["next_action"],
                         description=job["description"],url=source[0] if source else "",
                         engineer=engineer["name"]+" · "+engineer["role"]+" · "+engineer["personality"])
            issue["previous"] = jobs.previous(db,job)
            if self.hosted_model:
                self.progress=background.assignment(db,job["id"])
        if self.hosted_model:
            if self.repo["runner"] or self.repo["can_submit"] or job["head"]:
                raise eng.Refused("Hosted assignments require a new Python patch with submission disabled.")
            from . import cloud_source
            # Both the source and all build artifacts are scoped to this job.
            # Only the screened patch, drafts and receipts outlive the worker.
            options={}
            if self.repo["path"]=="deployment":
                options["unpack"]=getattr(self.swarm,"org_deployment_source",None)
                issue["checks"]="Only standard-library Python regression and core organization suites run. Use isolated fixtures."
            with cloud_source.checkout(self.repo,**options) as source, TemporaryDirectory(prefix="studio-build-") as tmp:
                self.source = source
                self.verify_source()
                self.build(job,issue,None,Path(tmp).resolve())
            return
        self.source = Path(self.repo["path"])
        native = json.loads(self.repo["runner"]) if self.repo["runner"] else None
        if native:
            issue["native"] = {k:native[k] for k in ("guidance","test_pattern")}
        self.verify_source()
        root = Path(self.path).resolve().parent / "coding" / job["branch"].split("/")[1]
        root.mkdir(mode=0o700,parents=True,exist_ok=True)
        if root.is_symlink() or root.parent.is_symlink() or root.stat().st_mode & 0o077:
            raise eng.Refused("Choose a private Studio coding directory.")
        if job["head"]:
            self.submit(root/str(job["attempt"])/"checkout")
            return
        self.build(job,issue,native,root)

    def build(self, job, issue, native, root):
        feedback = self.progress["feedback"] if self.progress else ""
        for attempt in range(self.progress["attempt"] if self.progress else 1,3):
            self.attempt,self.ordinal=attempt,0
            with database(self.path,write=True) as db:
                self.live(db)
                db.execute("""UPDATE org_coding SET attempt=?,status='working',deadline=?,updated_at=?
                            WHERE id=?""",(attempt,self.now()+600,self.now(),self.key))
            folder = root/str(attempt)
            folder.mkdir(mode=0o700)
            work = folder/"checkout"
            org_patch.checkout(self.source,job["base"],work)
            if self.hosted_model and attempt==1:
                from . import cloud_ci
                cloud_ci.preflight(work,studio=self.repo["path"]=="deployment")
            proposal = org_coder.solve(work,issue,ask=self.ask,feedback=feedback)
            self.guard()
            head = org_patch.commit(work,job["base"],proposal["changes"],subject=proposal["title"])
            patch = eng._diff(work,job["base"],head)
            profile="studio-regression-v1" if self.hosted_model and self.repo["path"]=="deployment" else "isolated-unittest"
            plan = compact(dict(tests=proposal["tests"],runner=native or profile)).encode()
            eng._write(folder/"change.patch",patch)
            eng._write(folder/"plan.json",plan)
            with database(self.path,write=True) as db:
                self.live(db)
                db.execute("""UPDATE org_coding SET status='testing',deadline=?,updated_at=?,
                    detail='Checking the regression on the original code and the proposed fix.' WHERE id=?""",
                           (self.now()+600,self.now(),self.key))
            if self.hosted_model:
                from . import cloud_ci
                evidence = cloud_ci.run(work,job["base"],head,proposal["tests"],[],folder,self.guard,
                                        on_start=self.sandbox_start,studio=self.repo["path"]=="deployment")
            elif native:
                from . import org_native_ci
                evidence = org_native_ci.run(work,job["base"],head,proposal["tests"],native,folder,self.guard)
            else:
                evidence = org_ci.run(work,job["base"],head,proposal["tests"],[],folder,self.guard)
            self.verify_source()
            passed = self.record(work,head,patch,plan,proposal,evidence)
            if passed:
                if job["submit_pr"]:
                    self.submit(work)
                return
            if attempt==1:
                # Give the same engineer bounded, screened failure evidence. Never feed
                # stack traces into manager chats, PR bodies or general memory.
                feedback = "Previous proposal (regenerate against original base):\n"+compact(proposal["changes"])[:5000]
                for step in eng._LOCAL:
                    if evidence[step]["status"]!="passed":
                        log = (folder/(step+".log")).read_bytes()[-1700:].decode(errors="replace")
                        feedback += "\n"+step+" failed. "+("Output withheld." if org_coder._private(log) else log)
                if self.progress:
                    with database(self.path,write=True) as db:
                        self.live(db)
                        background.checkpoint(db,self.key,feedback)
        if self.hosted_model:
            raise eng.Refused("Checks did not pass after repair. Inspect the failed receipt.")
        raise eng.Refused("Checks did not pass after repair. Inspect the failed receipt and local logs.")

    def record(self,work,head,patch,plan,proposal,evidence):
        identity = self.repo["identity"] if self.hosted_model else eng._repository(work)
        if eng._diff(work,self.repo["base"],head)!=patch:
            raise eng.Refused("The tested commit changed.")
        for step in eng._LOCAL:
            item = evidence[step]
            if _sha((work.parent/(step+".log")).read_bytes())!=item["log_sha256"]:
                raise eng.Refused("The local test evidence changed.")
        evidence["automated"] = True
        with database(self.path,write=True) as db:
            job = self.live(db)
            now = self.now()
            key = db.execute("""INSERT INTO org_engineering_receipts
                (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
                VALUES(?,?,?,?,?,?,?,?,?,'tested',?)""",
                (job["case_id"],job["revision"],job["lead"],now,identity,job["base"],head,
                 _sha(patch),_sha(plan),compact(evidence))).lastrowid
            receipt = eng.summary(db,job["case_id"])
            passed = receipt["current"] and all(receipt[k]=="passed" for k in eng._LOCAL)
            if not passed:
                db.execute("UPDATE org_coding SET receipt_id=? WHERE id=?",(key,self.key))
                return False
            if len(patch)>200000:
                raise eng.Refused("Narrow this assignment so its full patch fits the review pane.")
            text = patch.decode()
            if org_coder._private(text) or org_coder._private(compact(proposal["drafts"])):
                raise eng.Refused("Review sensitive material locally. It cannot enter the case or a pull request.")
            summary = store.clean(proposal["summary"],4000,"engineering summary")
            db.execute("""UPDATE org_coding SET receipt_id=?,head=?,patch=?,summary=?,drafts=?,updated_at=?
                      WHERE id=?""",(key,head,text,summary,compact(proposal["drafts"]),now,self.key))
            if not job["submit_pr"]:
                self.finish(db,"ready", "Hosted checks passed. Review the patch." if self.hosted_model
                            else "Local checks passed. Review the patch.")
            return True

    def finish(self,db,status,detail,url=""):
        job = self.live(db)
        now = self.now()
        db.execute("""UPDATE org_coding SET status=?,detail=?,updated_at=?,lease='',deadline=0,pr_url=? WHERE id=?""",
                   (status,detail,now,url,self.key))
        jobs.report(db,now,job,status,detail+" "+(url or job["head"]))
        db.execute("UPDATE org_minds SET last_at=?,focus=? WHERE id=?",
                   (now,f"Case #{job['case_id']} · "+detail,job["engineer_id"]))

    def submit(self,work):
        if self.hosted_model:
            raise eng.Refused("Hosted submissions are disabled.")
        self.verify_source()
        org_pull.verify_origin(self.source,self.repo["name"])
        with database(self.path,write=True) as db:
            job = self.live(db)
            receipt = eng.summary(db,job["case_id"])
            if (not job["submit_pr"] or not self.repo["can_submit"] or not receipt or not receipt["current"]
                    or receipt["id"]!=job["receipt_id"] or job["head"]!=receipt["head"]
                    or not all(receipt[k]=="passed" for k in eng._LOCAL)):
                raise eng.Refused("Submission requires the latest tested revision.")
            db.execute("""UPDATE org_coding SET status='submitting',deadline=?,updated_at=?,
                        detail='Verifying the tested commit and GitHub branch.' WHERE id=?""",
                       (self.now()+900,self.now(),self.key))
        def confirm():
            self.verify_source()
            org_pull.verify_origin(self.source,job["repo"])
            if (eng._diff(work,job["base"],job["head"])!=job["patch"].encode()
                    or receipt["patch_sha256"]!=_sha(job["patch"].encode())
                    or receipt["plan_sha256"]!=_sha((work.parent/"plan.json").read_bytes())):
                raise eng.Refused("Review the original patch and test plan again.")
            self.guard()
        confirm()
        title = eng._git(work,"log","-1","--format=%s",job["head"]).decode().strip()
        suite = "the registered native suite" if self.repo["runner"] else "Python unittest discovery"
        body = ("## Local verification\n\n"
                "The new regression failed on the base. Compilation, regression, focused tests and "
                f"{suite} passed on the proposed commit.\n\n"
                f"Base `{job['base']}`\n\nTested head `{job['head']}`\n\n"
                "## Engineering proposal before testing\n\n"+job["summary"])
        result = org_pull.submit(work,repo=job["repo"],branch=job["branch"],target=job["target"],
                   base=job["base"],head=job["head"],title=title,body=body,guard=confirm)
        if (result["head"]!=job["head"] or type(result["number"]) is not int or result["number"]<=0 or
                result["url"].lower()!=f"https://github.com/{job['repo']}/pull/{result['number']}".lower()):
            raise eng.Refused("Unconfirmed pull request.")
        with database(self.path,write=True) as db:
            self.live(db)
            now = self.now()
            proof = jobs.pr_proof(result["url"], result["number"], result["head"])
            row = eng._latest(db,job["case_id"])
            evidence = json.loads(row["evidence"])
            evidence["draft_pr"] = dict(status="open",at=now,record_sha256=proof,evidence_sha256=proof)
            key = db.execute("""INSERT INTO org_engineering_receipts
                (case_id,case_revision,lead_id,at,repo_digest,base,head,patch_sha256,plan_sha256,phase,evidence)
                SELECT case_id,case_revision,lead_id,?,repo_digest,base,head,patch_sha256,plan_sha256,phase,?
                FROM org_engineering_receipts WHERE id=?""",(now,compact(evidence),row["id"])).lastrowid
            db.execute("UPDATE org_coding SET receipt_id=? WHERE id=?",(key,self.key))
            self.finish(db,"opened","GitHub confirmed the tested commit. Awaiting your review.",result["url"])
            if job["marketing_requested"]:
                # A confirmed external submission stays confirmed even when
                # Aster cannot accept a new local brief yet.
                db.execute("SAVEPOINT marketing_handoff")
                try:
                    jobs.brief_marketing(db,now,jobs._latest(db,job["case_id"]))
                except (ValueError, sqlite3.Error):
                    db.execute("ROLLBACK TO marketing_handoff")
                    db.execute("""UPDATE org_coding SET detail=? WHERE id=?""",
                               ("PR open. Marketing handoff pending. Choose Send to Marketing to retry.",self.key))
                finally:
                    db.execute("RELEASE marketing_handoff")

    def fail(self,exc):
        with database(self.path,write=True) as db:
            now = self.now()
            jobs.expire(db,now)
            row = db.execute("SELECT * FROM org_coding WHERE id=? AND lease=?",(self.key,self.lease)).fetchone()
            if not row or row["status"] in ("uncertain","queued"):
                return
            status, detail = "failed","Engineering could not verify this change. Review the issue and retry."
            if not self.hosted_model and jobs.unconfirmed(row):
                status,detail = "uncertain","GitHub did not confirm the PR. Check this branch before retrying."
            elif isinstance(exc,org_coder.NeedsInput):
                detail = "Engineering needs clarification. See the private job summary."
                db.execute("UPDATE org_coding SET summary=? WHERE id=?",(str(exc),self.key))
            elif isinstance(exc,eng.Refused):
                detail = str(exc)
            elif isinstance(exc,StepError):
                detail = ("The hosted engineering turn was interrupted. Review usage and retry."
                          if self.hosted_model else "The Codex turn was interrupted. Review usage and retry.")
            elif isinstance(exc,runtime.Interrupted):
                detail = "Assignment interrupted. Check the team, checkout and allowance before retrying."
            notice = store.event(db,now,row["engineer_id"],"case",f"Case #{row['case_id']} · {status}",detail,
                                 peer=row["lead"],attention=True)
            db.execute("""UPDATE org_coding SET status=?,detail=?,updated_at=?,lease='',deadline=0,
                          failure_event_id=? WHERE id=?""", (status,detail,now,notice,self.key))


def process(swarm,clock):
    with database(swarm.db_path,write=True) as db:
        claimed = _claim(db,swarm,int(clock()))
    if not claimed:
        return False
    assignment = Assignment(swarm,clock,*claimed)
    try:
        assignment.run()
    except background.Deferred:
        return True
    except Exception as exc:
        runtime.LOG.warning("Engineering job %s ended (%s).",assignment.key,type(exc).__name__)
        assignment.fail(exc)
    finally:
        with database(swarm.db_path,write=True) as db:
            if assignment.progress:
                background.clear(db)
            db.execute("""UPDATE org_coding SET deadline=0,lease='' WHERE id=? AND lease=?
                          AND status IN ('uncertain','queued')""",claimed)
    return True
