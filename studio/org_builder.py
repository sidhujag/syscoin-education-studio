"""Execute one engineering assignment. Release database locks before Git, inference or CI."""
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import uuid

from . import model as contract, org_coding as jobs, org_coder, org_patch
from . import org_engineering as eng, org_runtime as runtime, org_store as store
from . import cloud_background as background, org_pods
from .org_store import compact, database
from .model import StepError


def _sha(data):
    return sha256(data).hexdigest()


def _budget_full(db, ctl, now, job, *, sending=False):
    if not ctl["budget"]:
        return False
    used = runtime.allowance(db,now)["calls"] + ctl["reserve"]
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
    if not runtime.api_model(swarm):
        return
    from . import org_capacity
    ceiling = getattr(swarm,"org_parallelism",1)
    if (getattr(swarm,"org_cloud_engineering",False) is not True
            or not runtime.api_authorized(db,swarm)
            or not org_capacity.available(db,now,ceiling=ceiling,job_id=job["id"])):
        return None
    limit = org_capacity.status(db,now,ceiling)["effective"]
    slots = org_capacity.SLOTS
    if (not ctl["enabled"] or runtime.provider_hold(ctl,now)
            or job["engineer_id"] in active.values()
            or (active and (limit==1 or any(k not in slots for k in active)))
            or (not resume and _budget_full(db,ctl,now,job))):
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
        self.claim=None
        self.max_attempts=2
        self.private=False

    def now(self):
        return int(self.clock())

    def live(self, db):
        row = db.execute("SELECT * FROM org_coding WHERE id=? AND lease=?",(self.key,self.lease)).fetchone()
        ctl = store.settings(db)
        if (not row or row["status"] not in ("working","testing","submitting") or row["deadline"]<=self.now()
                or not runtime._provider_current(db,self.swarm,self.hosted_model) or runtime._shutdown(self.swarm)
                or not ctl["enabled"] or row["epoch"]!=ctl["epoch"] or not jobs.applicable(db,row)):
            raise runtime.Interrupted()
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
        from . import org_initiative
        self.max_attempts=org_initiative.attempts(db,self.now(),row)
        if not self.max_attempts or row["attempt"]>self.max_attempts:
            raise eng.Refused("The private engineering permission is no longer current.")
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
        from . import cloud_source
        cloud_source.verify(self.repo,self.source)

    def current(self, db, now):
        # Also runs inside the final provider authorization transaction.
        job = self.live(db)
        ctl = store.settings(db)
        if (self.claim!=(job["turn_id"],job["engineer_id"]) or
                runtime.provider_hold(ctl,now) or job["calls"]>=jobs.MAX_CALLS or
                _budget_full(db,ctl,now,job,sending=True)):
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
                slot=slot, model=self.hosted_model)
            pod=org_pods.open_turn(db,self.swarm,key,actor,"engineering",model,self.clock)
            identity=pod.identity
            self.claim=key,actor
            db.execute("UPDATE org_reasoning SET effort=?,reason='Engineering issue' WHERE turn_id=?",(effort,key))
            db.execute("""UPDATE org_coding SET turn_id=?,detail='Reading source and preparing the change.',
                          deadline=?,updated_at=? WHERE id=?""",(key,now+600,now,self.key))
        def before_send():
            self.verify_source()
            options = dict(hosted_model=self.hosted_model,coding=True)
            runtime._sending(self.path,key,self.clock,identity=identity,turn_model=model,
                             inputs=self,swarm=self.swarm,**options)
        usage, status, unspent = None,"interrupted",False
        try:
            request = pod.request(key)
            if self.step:
                self.step.start(key,request,before_send)
            result,usage = request("engineering_issue",model,context,schema,instructions,
                output_tokens=16000, timeout=260, effort=effort,before_send=before_send)
            with database(self.path) as db:
                runtime._live(db,key,self.now(),identity=identity,model=model)
                self.live(db)
            if not contract._matches(result,schema):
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
            from . import org_initiative
            self.private=bool(org_initiative.private_case(db,job["case_id"]))
            self.repo = db.execute("SELECT * FROM org_repositories WHERE name=?",(job["repo"],)).fetchone()
            case = db.execute("SELECT * FROM org_cases WHERE id=?",(job["case_id"],)).fetchone()
            source = db.execute("SELECT url FROM org_case_threads WHERE case_id=? ORDER BY rowid LIMIT 1",
                                (case["id"],)).fetchone()
            engineer = store.member(db,job["engineer_id"])
            issue = dict(title=case["title"],criteria=case["criteria"],next_action=case["next_action"],
                         description=job["description"],url=source[0] if source else "",
                         engineer=engineer["name"]+" · "+engineer["role"]+" · "+engineer["personality"])
            issue["previous"] = jobs.previous(db,job)
            if self.private and not issue["previous"]:
                from . import org_ci_followup
                issue["previous"]=org_ci_followup.previous(db,job)
            self.progress=background.assignment(db,job["id"])
        if self.repo["can_submit"] or job["head"]:
            raise eng.Refused("Hosted checks require a fresh patch with submission disabled.")
        from . import cloud_profiles, cloud_source
        self.native=cloud_profiles.decode(self.repo["runner"]) if self.repo["runner"] else None
        if self.native:
            issue["native"]=cloud_profiles.guidance(self.native)
            issue["checks"]=cloud_profiles.scope(self.native)
        # Both the source and all build artifacts are scoped to this job.
        # Only the screened patch, drafts and receipts outlive the worker.
        options={}
        if self.repo["path"]=="deployment":
            options["unpack"]=getattr(self.swarm,"org_deployment_source",None)
            issue["checks"]="Only standard-library Python regression and core organization suites run. Use isolated fixtures."
        with cloud_source.checkout(self.repo,**options) as source, TemporaryDirectory(prefix="studio-build-") as tmp:
            self.source = source
            self.verify_source()
            self.build(job,issue,Path(tmp).resolve())

    def build(self, job, issue, root):
        feedback = self.progress["feedback"] if self.progress else ""
        for attempt in range(self.progress["attempt"] if self.progress else 1,self.max_attempts+1):
            self.attempt,self.ordinal=attempt,0
            with database(self.path,write=True) as db:
                self.live(db)
                db.execute("""UPDATE org_coding SET attempt=?,status='working',deadline=?,updated_at=?
                            WHERE id=?""",(attempt,self.now()+600,self.now(),self.key))
            folder = root/str(attempt)
            folder.mkdir(mode=0o700)
            work = folder/"checkout"
            from . import cloud_ci
            org_patch.checkout(self.source,job["base"],work)
            if attempt==1:
                cloud_ci.preflight(work,studio=self.repo["path"]=="deployment",
                                   **({"native":True} if self.native else {}))
            proposal = org_coder.solve(work,issue,ask=self.ask,feedback=feedback)
            self.guard()
            head = org_patch.commit(work,job["base"],proposal["changes"],subject=proposal["title"])
            self.advance=None
            if self.private and (issue.get("previous") or {}).get("pull"):
                from . import cloud_revision
                with database(self.path) as db:
                    revision=cloud_revision.prepare(db,self.now(),job)
                if revision:
                    head=cloud_revision.parent(work,job["base"],head,revision)
                    self.advance=revision[2]
            patch = eng._diff(work,job["base"],head)
            previous = issue.get("previous")
            if previous and previous.get("pull") and patch==previous["patch"].encode():
                raise eng.Refused("This patch is unchanged from the draft that failed CI.")
            profile=self.native or ("studio-regression-v1" if self.repo["path"]=="deployment" else "isolated-unittest")
            plan = compact(dict(tests=proposal["tests"],runner=profile)).encode()
            eng._write(folder/"change.patch",patch)
            eng._write(folder/"plan.json",plan)
            with database(self.path,write=True) as db:
                self.live(db)
                db.execute("""UPDATE org_coding SET status='testing',deadline=?,updated_at=?,
                    detail='Checking the regression on the original code and the proposed fix.' WHERE id=?""",
                           (self.now()+(2400 if self.native else 600),self.now(),self.key))
            evidence = cloud_ci.run(work,job["base"],head,proposal["tests"],[],folder,self.guard,
                                    on_start=self.sandbox_start,studio=self.repo["path"]=="deployment",
                                    **({"native":self.native} if self.native else {}))
            self.verify_source()
            passed = self.record(work,head,patch,plan,proposal,evidence)
            if passed:
                return
            if attempt<self.max_attempts:
                if self.private and any(evidence[phase].get("status") not in ("passed","failed")
                                        or type(evidence[phase].get("exit")) is not int for phase in eng._LOCAL):
                    raise eng.Refused("Checks were inconclusive. Review the receipt before another attempt.")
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
        if self.max_attempts==1:
            raise eng.Refused("Checks did not pass. The owner authorized one attempt.")
        raise eng.Refused("Checks did not pass after repair. Inspect the failed receipt.")

    def record(self,work,head,patch,plan,proposal,evidence):
        identity = self.repo["identity"]
        if eng._diff(work,self.repo["base"],head)!=patch:
            raise eng.Refused("The tested commit changed.")
        for step in eng._LOCAL:
            item = evidence[step]
            if _sha((work.parent/(step+".log")).read_bytes())!=item["log_sha256"]:
                raise eng.Refused("The local test evidence changed.")
        evidence["automated"] = True
        from . import cloud_pull
        raw = cloud_pull.capture(work,head) if not self.private or self.advance else None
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
            self.finish(db,"ready", "Hosted checks passed. Review the patch.")
            if not self.private:
                cloud_pull.record(db,job,now,head,raw)
            elif self.advance:
                from . import cloud_revision
                cloud_revision.record(db,now,job,head,raw,self.advance)
            return True

    def finish(self,db,status,detail,url=""):
        job = self.live(db)
        now = self.now()
        db.execute("""UPDATE org_coding SET status=?,detail=?,updated_at=?,lease='',deadline=0,pr_url=? WHERE id=?""",
                   (status,detail,now,url,self.key))
        jobs.report(db,now,job,status,detail+" "+(url or job["head"]))
        db.execute("UPDATE org_minds SET last_at=?,focus=? WHERE id=?",
                   (now,f"Case #{job['case_id']} · "+detail,job["engineer_id"]))

    def fail(self,exc):
        with database(self.path,write=True) as db:
            now = self.now()
            jobs.expire(db,now)
            row = db.execute("SELECT * FROM org_coding WHERE id=? AND lease=?",(self.key,self.lease)).fetchone()
            if not row or row["status"] in ("uncertain","queued"):
                return
            status, detail = "failed","Engineering could not verify this change. Review the issue and retry."
            if isinstance(exc,org_coder.NeedsInput):
                detail = "Engineering needs clarification. See the private job summary."
                db.execute("UPDATE org_coding SET summary=? WHERE id=?",(str(exc),self.key))
            elif isinstance(exc,eng.Refused):
                detail = str(exc)
            elif isinstance(exc,StepError):
                detail = "The hosted engineering turn was interrupted. Review usage and retry."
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
