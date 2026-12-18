"""Advance one managed assignment at a time, with no network under a database lock."""

import secrets
import time
from hashlib import sha256
import logging

from . import (cloud_agents, cloud_events, cloud_memory, cloud_provider, cloud_session_api, cloud_session_services,
               cloud_sponsor, cloud_tools, org_capacity, org_lineage, org_runtime,
               org_sessions as tasks, org_steering, org_store as store)

LOG = logging.getLogger(__name__)


def configure(service, data):
    key = service.vault.metadata()
    if data.get("daily") and (not key["configured"] or not service.presence()[1]):
        raise store.Conflict("The worker or key is unavailable.")
    with store.database(service.swarm.db_path,write=True) as db:
        return tasks.configure(db,int(time.time()),data,model=service.config.model,key_revision=key["revision"])


def pending(db,until):
    # Include unknown launches and outstanding cancellations even after Stop.
    return bool(tasks.policy(db) and db.execute(f"""SELECT 1 FROM org_sessions
        WHERE state IN {tasks.OPEN} AND due<=? LIMIT 1""",(until,)).fetchone())


def _select(db, now, hint=None):
    owned="""SELECT s.* FROM org_sessions s JOIN org_turns t ON t.id=s.turn AND t.member_id=s.actor"""
    if hint is not None:
        if cloud_events.ready(db,now).get(cloud_events.SESSION)!=hint:
            return
        return db.execute(owned+""" WHERE s.id=? AND due<=? AND state='running'
                                AND session!='' AND token='' AND cancel=0""",(hint,now)).fetchone()
    return db.execute(owned+f""" WHERE state IN {tasks.OPEN} AND due<=?
        ORDER BY cancel DESC, due, s.id LIMIT 1""",(now,)).fetchone()


def _fits(db,swarm,job,now):
    """A ready conversation gets the same priority at reservation and launch."""
    free=org_capacity.available(db,now,swarm.org_parallelism)
    ctl=store.settings(db)
    if org_runtime.provider_hold(ctl,now) or free<job["helpers"]+1:
        return False
    waiting=set(org_runtime._priority_recipients(db,now,private_only=bool(ctl["reserve"])))
    waiting.difference_update(org_runtime._active_slots(db).values())
    return free>=job["helpers"]+1+len(waiting)


def _allowance(db, job, now):
    if tasks.within_budget(db,now,job):
        return True
    db.execute("UPDATE org_sessions SET state='limit',updated=?,token='' WHERE id=?",(now,job["id"]))
    tasks.finish(db,job,now,"allowance","")
    return False


def _claim(swarm, clock, hint=None):
    with store.database(swarm.db_path) as db:
        if not tasks.policy(db) or not _select(db,int(clock()),hint):
            return
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        # The scheduler may have planned this tick before the owner changed deployments.
        if not org_runtime.maintenance_allowed(db,swarm):
            return
        row=_select(db,now,hint)
        if not row:
            return
        job=dict(row)
        from . import org_quality
        job.update(org_quality.assignment(db,row))
        from . import org_skills
        job["skills"]=org_skills.session_tools(db,job)
        job["managed_services"]=bool(cloud_session_services.inventory(db,job,now))
        cloud_events.claim(db,cloud_events.SESSION,row["id"])
        job["expected"]=org_steering.expected(db,job)
        job["directions"]=len(job["expected"])
        job["cancel"]=bool(job["cancel"] or not tasks.valid(db,job,now,swarm))
        if not job["cancel"]:
            from . import org_method_cases
            org_method_cases.attach(db,job,now)
        if job["started"] and job["cancel"] and now>=max(job["started"]+store.DAY,tasks.deadline(job)+3600):
            _unresolved(db,row,now)
            return
        retry=org_capacity.status(db,now,swarm.org_parallelism)["retry_at"]
        if retry and not job["cancel"]:
            db.execute("UPDATE org_sessions SET due=? WHERE id=?",(retry,job["id"]))
            return
        if job["state"]=="queued":
            if job["cancel"]:
                db.execute("UPDATE org_sessions SET state='cancelled',updated=? WHERE id=?",(now,job["id"]))
                return
            if not _allowance(db,job,now):
                return
            if not _fits(db,swarm,job,now):
                db.execute("UPDATE org_sessions SET due=? WHERE id=?",(now+10,job["id"]))
                return
        else:
            # A GET can still reconcile costs or a final result after exhaustion.
            job["exhausted"]=not tasks.can_continue(db,now,job)
        stores=db.execute("SELECT memory,history FROM org_member_stores WHERE actor=?",(job["actor"],)).fetchone()
        job.update(memory=stores[0] if stores else "", history=stores[1] if stores else "",
                   token=secrets.token_hex(16), key_revision=tasks.policy(db)["key_revision"])
        if stores:
            job["known"]=cloud_memory.known(db,job["actor"])
        db.execute("UPDATE org_sessions SET due=?,token=? WHERE id=?",(now+120,job["token"],job["id"]))
        return job


def _begin(service, job, clock):
    """Cross the once-only boundary immediately before asking for a new session."""
    swarm=service.swarm
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        row=db.execute("SELECT * FROM org_sessions WHERE id=? AND token=? AND state='queued' AND due>?",
                       (job["id"],job["token"],now)).fetchone()
        if row and not org_runtime.maintenance_allowed(db,swarm,epoch=row["epoch"]):
            return False
        if row and (not tasks.valid(db,row,now,swarm)
                    or any(row[k]!=job[k] for k in ("actor","sector","turn","nonce"))):
            db.execute("UPDATE org_sessions SET state='cancelled',updated=? WHERE id=?",(now,job["id"]))
            return False
        if row and not _allowance(db,row,now):
            return False
        if not row or swarm.org_shutdown.is_set():
            return False
        if not _fits(db,swarm,job,now):
            db.execute("UPDATE org_sessions SET due=?,token='' WHERE id=?",(now+5,job["id"]))
            return False
        actor = store.member(db,row["actor"])
        cloud_memory.check_stores(db,job["actor"],now)
        if not db.execute("SELECT 1 FROM org_member_stores WHERE actor=?",(job["actor"],)).fetchone():
            job.update(memory="",history="",known={})
        job["identity"] = cloud_memory.identity(db,actor,now,managed=True)
        from . import org_skills
        job["skills"]=org_skills.session_tools(db,job,start=now)
        job["managed_services"]=bool(cloud_session_services.inventory(db,job,now))
        files = cloud_memory.workspace(db,actor,now) if job["kind"]=="check" else []
        if files:
            job["files"] = [item for _,item in files]
        refs = [r["id"] for r in job["identity"].get("priorities",())] + [key for key,_ in files]
        if refs:
            db.execute("INSERT INTO org_session_lookups VALUES(?,?,?,?)",
                       (job["id"],"@initial","",store.compact(refs)))
        db.execute("UPDATE org_sessions SET state='starting',started=?,updated=? WHERE id=?",(now,now,row["id"]))
        return True


def _meter(swarm,job,session,usage,clock):
    """Save the authenticated session totals before retrieving outcomes, history or helpers."""
    if job["session"]==session and all(job[k]==v for k,v in usage.items()):
        return
    with store.database(swarm.db_path,write=True) as db:
        if db.execute("""UPDATE org_sessions SET session=?,spent=?,inputs=?,outputs=?,cached=?,
                peak_cents=max(peak_cents,coalesce(spent,0),coalesce(?,0))
                WHERE id=? AND nonce=? AND token=? AND session IN ('',?) AND started>0""",
                (session,usage["spent"],usage["inputs"],usage["outputs"],usage["cached"],usage["spent"],
                 job["id"],job["nonce"],job["token"],session)).rowcount:
            return
        tasks.record_peak(db,int(clock()),job,session,usage["spent"])
    raise ValueError("Session lease changed.")


def _record(swarm, job, report, clock):
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        row=db.execute("SELECT * FROM org_sessions WHERE id=? AND token=?",(job["id"],job["token"])).fetchone()
        if not row or row["state"] not in ("queued","starting","running","unknown","stopping"):
            if report:
                tasks.record_peak(db,now,job,report.session,report.spent)
            return
        if job.get("pause"):
            org_capacity.signal(db,now,job["observed_at"],job["pause"])
        if report is None:
            # A lost creation acknowledgment can only be resolved by looking it up.
            status="unknown" if row["state"]=="starting" else row["state"]
            delay=min(300,10*2**min(5,row["lookup_count"]))
            delay=max(delay,job.get("pause",0),org_capacity.status(db,now,swarm.org_parallelism)["retry_at"]-now)
            if row["started"] and now-row["started"]>=store.DAY:
                _unresolved(db,row,now)
                return
            db.execute("""UPDATE org_sessions SET state=?,token='',due=?,lookup_count=lookup_count+1
                        WHERE id=?""",(status,now+delay,row["id"]))
            return
        if row["kind"]=="browser":
            from . import cloud_browser
            cloud_browser.update(db,row,report)
        if report.memory and report.history:
            db.execute("INSERT OR IGNORE INTO org_member_stores(actor,memory,history,first_job) VALUES(?,?,?,?)",
                       (job["actor"],report.memory,report.history,job["id"]))
        linked=db.execute("SELECT 1 FROM org_member_stores WHERE actor=? AND memory=? AND history=?",
                          (job["actor"],report.memory,report.history)).fetchone()
        state=report.state
        if state=="unknown" and row["started"] and now-row["started"]>=store.DAY:
            _unresolved(db,row,now)
            return
        answer=""
        pending=state=="cancel_pending"
        cancel=pending or state=="stopping" or not tasks.valid(db,row,now,swarm)
        if state=="completed":
            if cancel:
                state="cancelled"
            elif not linked:
                state="failed"
            else:
                try:
                    answer=store.clean(report.text,2400,"task result")
                except ValueError:
                    state="failed"
        if answer and job.get("sync"):
            cloud_memory.sync(db,job["actor"],now,job["sync"],job["id"],tasks.references(db,job))
            if not tasks.sources_current(db,job,now,org_lineage.Inputs()):
                # The provider finished, but removed a workflow the answer
                # depended on. Retain the receipt alone, never quote the result.
                answer=""
                store.event(db,now,"studio","session","Task result withheld",
                            f"Task #{job['id']} used a workflow that is no longer current.")
        if report.assessment:
            from . import org_quality
            receipt=report.assessment
            if cancel and receipt["status"]!="invalid":
                receipt=dict(receipt,status="cancelled")
            elif report.state=="completed" and not answer:
                receipt=dict(receipt,status="invalid")
            org_quality.save_assessment(db,job,receipt)
        delay=60 if state=="unknown" else 5
        if state=="running" and row["effort"]=="persistent" and now-row["started"]>300:
            delay=min(30,max(1,tasks.deadline(row)-now))
        if state=="running" and db.execute("""SELECT 1 FROM org_steers WHERE job=?
                AND state IN ('queued','sending')""",(row["id"],)).fetchone():
            delay=5
        elif state=="running" and not cancel and not job.get("pause") and report.session:
            # Notifications that race a slow create cannot match a saved ID.
            # Probe promptly once that ID is durably bound.
            delay=cloud_events.poll(db,cloud_events.SESSION,row["id"],now,delay,
                                    row["started"] if row["session"] else now,
                                    tasks.deadline(row),job.get("provider_events"))-now
        if cancel and state=="running":
            # A local stop can race a creation. Only the provider cancel
            # acknowledgment can move this row to 'stopping'.
            delay=0
        delay=max(delay,job.get("pause",0))
        if state=="rejected":
            db.execute("UPDATE org_sessions SET started=0 WHERE id=?",(job["id"],))
        # Cancel is a second remote operation. First durably bind the session,
        # spend and intent. Keep this lease until the cancel receipt or timeout.
        if pending:
            state="running"
            delay=max(120,delay)
        db.execute("""UPDATE org_sessions SET updated=?,token=?,due=?,lookup_count=?,state=?,cancel=?,
            session=CASE WHEN session='' THEN ? ELSE session END,answer=?,
            spent=?,peak_cents=max(peak_cents,coalesce(spent,0),coalesce(?,0)),
            inputs=?,outputs=?,cached=?,
            helper_count=?,turn_count=?,searches=?,commands=? WHERE id=?""",
            (now,job["token"] if pending else "",now+delay,row["lookup_count"] if pending else 0,
             state,cancel,report.session,answer,report.spent,report.spent,report.inputs,report.outputs,
             report.cached,report.helpers,report.turns,report.searches,report.commands,job["id"]))
        if pending:
            return True
        if state in ("completed","cancelled","failed","limit","rejected"):
            cloud_events.claim(db,cloud_events.SESSION,job["id"])
            org_steering.confirm(db,job,report.messages)
            org_steering.finish(db,job["id"],cancel or state=="cancelled")
            tasks.finish(db,job,now,"cancelled" if cancel else state,answer)
            if answer and getattr(report,"evidence",None):
                from . import org_evidence
                org_evidence.save(db,job["id"],report.evidence)
            if answer and report.checks:
                from . import org_quality
                org_quality.checks(db,job["id"],report.checks)
            if state in ("cancelled","failed","limit") and row["started"]:
                cloud_memory.detach(db,job["actor"])


def _unresolved(db,row,now):
    """Free the worker, keep the unknown spend held and never recreate the task."""
    cloud_events.claim(db,cloud_events.SESSION,row["id"])
    db.execute("""UPDATE org_sessions SET state='unresolved',cancel=1,updated=?,token='',due=0
                  WHERE id=?""",(now,row["id"]))
    cloud_memory.detach(db,row["actor"])
    org_steering.finish(db,row["id"],True)
    store.event(db,now,"studio","session",f"Check task #{row['id']} with the provider",
                "No final receipt after a day. The allowance stays reserved. Studio will not resend this job.")


def _lookup_owner(db,swarm,job,now,remote,*,service=False):
    row=db.execute("SELECT * FROM org_sessions WHERE id=? AND token=? AND due>?",
                   (job["id"],job["token"],now)).fetchone()
    if (not row or swarm.org_shutdown.is_set() or not tasks.valid(db,row,now,swarm)
            or row["actor"]!=job["actor"] or not tasks.can_continue(db,now,row)):
        return None
    if remote:
        if (row["state"]!="running" or not row["session"] or not (row["helpers"] or service)
                or any(row[k]!=job[k] for k in ("session","nonce","helpers","epoch","revision","cents"))
                or not db.execute("SELECT 1 FROM org_member_stores WHERE actor=? AND memory=? AND history=?",
                                  (row["actor"],job["memory"],job["history"])).fetchone()):
            return None
        if job.get("pause") or org_capacity.status(db,now,swarm.org_parallelism)["retry_at"]:
            raise ValueError("Wait for the shared provider allowance.")
    return row


def _can_send(swarm,row,clock):
    # The local lease may outlive the task. Search or a workspace commit can cross either cutoff.
    return not swarm.org_shutdown.is_set() and int(clock())<min(row["due"],tasks.deadline(row))


def _service(swarm,job,clock,call,api,authorized):
    """A helper cannot spend the parent's allowance by claiming the parent's turn."""
    if not api or not authorized or not authorized() or not job.get("managed_services"):
        return None
    def current(db):
        return _lookup_owner(db,swarm,job,int(clock()),True,service=True)
    with store.database(swarm.db_path) as db:
        row=current(db)
        if not row or cloud_session_api.conflicts(db,row,[call]):
            return None
        fresh=cloud_session_services.check(db,row,call)
    if fresh is None or fresh and not cloud_session_services.parent(api,call[0],call[2]):
        return None
    if not authorized():
        return None
    with store.database(swarm.db_path,write=True) as db:
        row=current(db)
        if not row:
            return None
        output=cloud_session_services.lookup(db,row,job,call,int(clock()))
    if output is cloud_session_services.WAIT or not output:
        return output
    if not authorized():
        return None
    with store.database(swarm.db_path) as db:
        return output if current(db) and _can_send(swarm,row,clock) else None


def _lookup(swarm,job,clock,calls,*,api=None,authorized=None):
    """Read as the task owner. No SDK call or key access while the workspace is locked."""
    if any(isinstance(q,cloud_session_services.Call) for _,_,q in calls):
        return _service(swarm,job,clock,calls[0],api,authorized) if len(calls)==1 else None
    remote=any(isinstance(q,cloud_session_api.Request) for _,_,q in calls)
    if remote:
        if not api or not authorized:
            return None
        with store.database(swarm.db_path,write=True) as db:
            row=_lookup_owner(db,swarm,job,int(clock()),True)
            if not row or (results:=cloud_session_api.reserve(db,row,calls)) is None:
                return None

        def current():
            if not authorized():
                return False
            with store.database(swarm.db_path) as db:
                return bool(_lookup_owner(db,swarm,job,int(clock()),True))

        try:
            results=cloud_session_api.fetch(api,calls,results,current)
        except PermissionError:
            return None
        if results is None or not authorized():
            return None
    with store.database(swarm.db_path,write=True) as db:
        now = int(clock())
        row=_lookup_owner(db,swarm,job,now,remote)
        if not row or (not remote and cloud_session_api.conflicts(db,row,calls)):
            return None
        member = store.member(db,row["actor"])
        index = getattr(swarm,"org_index",None)
        inputs = org_lineage.Inputs()
        from .cloud_toolkit import lookup
        output, refs, receipts = [], [], []
        for turn, call, query in calls:
            note_ids = []
            if isinstance(query,cloud_session_api.Request):
                result=results[call]
            elif isinstance(query,dict):
                from . import cloud_skill_tools, org_skills
                pinned=org_skills.session_tools(db,row)
                tool=next((t for t in pinned if (t["id"],t["revision"])==
                           (query["id"],query["revision"])),None)
                if not tool:
                    return None
                result=cloud_skill_tools.execute(db,row["actor"],now,query,-row["id"],call)
                if result["artifact_sha256"]:
                    receipts.append((row["id"],call,store.compact(result)))
                    if tool["field"].startswith("lookup_"):
                        note_ids=[r[0] for r in db.execute("""SELECT note FROM org_compute
                            WHERE note>0 AND id IN (SELECT value FROM json_each(?))""",
                            (store.compact(query["refs"]),))]
            else:
                result = lookup(call, query, lambda q: cloud_tools.search(db,member,q,index,inputs,[],now))
                note_ids = inputs.note_ids
            payload = store.compact(result)
            digest = sha256(store.compact([turn,query,payload]).encode()).hexdigest()
            old = db.execute("SELECT digest FROM org_session_lookups WHERE job=? AND call_id=?",
                             (row["id"],call)).fetchone()
            if old and old[0]!=digest:
                return None
            refs.append((row["id"],call,digest,store.compact(note_ids)))
            output.append(payload)
        if not _can_send(swarm,row,clock):
            return None
        from . import org_guides
        org_guides.remember(db,row["id"],inputs.guides)
        db.executemany("INSERT OR IGNORE INTO org_session_lookups VALUES(?,?,?,?)",refs)
        if remote:
            db.executemany("UPDATE org_session_reads SET output=? WHERE job=? AND call_id=?",
                           [(store.compact(result),row["id"],call) for call,result in results.items()])
        if receipts:
            db.executemany("INSERT OR IGNORE INTO org_skill_outputs VALUES(?,?,?)",receipts)
    if remote and not current():
        return None
    return output if _can_send(swarm,row,clock) else None


def _steer(swarm, job, api, session, clock):
    """One writer, one saved idempotency key per owner or manager update."""
    with store.database(swarm.db_path,write=True) as db:
        now=int(clock())
        row=db.execute("""SELECT * FROM org_sessions WHERE id=? AND session=? AND token=?
            AND state='running' AND due>?""",(job["id"],session,job["token"],now)).fetchone()
        if (not row or swarm.org_shutdown.is_set() or not tasks.valid(db,row,now,swarm)
                or not tasks.can_continue(db,now,row) or org_runtime.provider_hold(store.settings(db),now)):
            return
        update=org_steering.claim(db,row,now)
    if not update:
        return
    if not _can_send(swarm,row,clock):
        state="unconfirmed" if update["retry"] else "cancelled"
    else:
        try:
            api.events.create(session,idempotency_key=update["key"],events=[
                dict(type="agent.session.input.message",input=[
                    dict(role="user",content=[dict(type="input_text",text=update["text"])])])])
            state="accepted"
        except Exception as exc:
            if getattr(exc,"status_code",None) not in (400,401,403,404,422):
                # Only retry this exact key, while the original job remains live.
                raise
            state="unconfirmed" if update["retry"] else "declined"
    with store.database(swarm.db_path,write=True) as db:
        db.execute("""UPDATE org_steers SET state=? WHERE event=? AND state='sending'
            AND job IN (SELECT id FROM org_sessions WHERE id=? AND token=?)""",
            (state,update["event"],job["id"],job["token"]))


def tick(service, clock=time.time, *, hint=None):
    """Poll only known sessions or recover a lost response by the saved request nonce."""
    swarm=service.swarm
    job=_claim(swarm,clock,hint)
    if not job:
        return False
    report=None
    phase="prepare"
    job["observed_at"]=int(clock())
    def headers(response):
        delay=cloud_provider._delay(response.headers)
        if delay:
            job["pause"]=max(delay,job.get("pause",0))
    def authorized_key():
        metadata=service.vault.metadata()
        return metadata["revision"]==job["key_revision"] and metadata.get("configured",True)
    try:
        # _claim verified the turn's owner and active grant. After revocation
        # only reconciliation under the original member and team is permitted.
        member=cloud_sponsor.Member(job["actor"],job["sector"])
        revision,job["provider_events"]=cloud_events.route(service.vault,member.sector)
        current_key=revision==job["key_revision"]
        if not current_key:
            # A wake does not authorize looking up the old session with a new key.
            if job["state"]=="queued":
                report=cloud_agents.Observation("cancelled")
        else:
            key=cloud_sponsor.credential(member,service.vault.for_sector)
            with cloud_agents.connection(key,observe_headers=headers) as client:
                api = client.sessions
                if job["state"]=="queued":
                    if job.get("outcome") and not hasattr(api,"outcome_evaluations"):
                        report=cloud_agents.Observation("rejected")
                        LOG.warning("Scored managed sessions need OpenAI SDK outcome support.")
                    elif not authorized_key():
                        report=cloud_agents.Observation("cancelled")
                    elif _begin(service,job,clock):
                        phase="create"
                        report=cloud_agents.create(api,job)
                        phase="created"
                else:
                    phase="observe"
                    if not authorized_key():
                        raise ValueError("Session authorization changed.")
                    report=cloud_agents.observe(api,job,cancel=job["cancel"],
                        meter=lambda session,usage: _meter(swarm,job,session,usage,clock),
                        steer=lambda session: _steer(swarm,job,api,session,clock) if authorized_key() else None,
                        lookup=lambda calls: _lookup(swarm,job,clock,calls,api=api,authorized=authorized_key)
                            if authorized_key() else None)
                    if report.state=="completed" and report.memory and not job["cancel"]:
                        try:
                            job["sync"]=cloud_memory.fetch(client.memory_stores.notes,
                                                           report.memory,job.get("known",{}))
                        except Exception:
                            LOG.warning("Workflow notes could not be refreshed from this assignment.")
                if report and report.state=="cancel_pending":
                    pending,report=report,None
                    if not _record(swarm,job,pending,clock):
                        return True
                    phase="cancel"
                    report=cloud_agents.cancel(api,job,pending)
    except Exception as exc:
        # An explicit rejection of a new request has no running session. A timeout or
        # a failure after creation needs reconciliation, never another create.
        status=getattr(exc,"status_code",None)
        if status==429 or (phase=="create" and status in (401,403)):
            now=int(clock())
            with store.database(swarm.db_path,write=True) as db:
                if getattr(exc,"code",None) in cloud_provider.QUOTA_CODES or status in (401,403):
                    org_capacity.block(db,job["epoch"],now,
                        cloud_provider._QUOTA if status==429 else cloud_provider._AUTH)
                else:
                    fields=getattr(getattr(exc,"response",None),"headers",{})
                    job["pause"]=max(job.get("pause",0),cloud_provider._delay(fields) or 60)
        if phase=="create" and status in (400,401,403,404,422,429):
            report=cloud_agents.Observation("rejected")
            LOG.warning("Managed assignment declined by provider (%d).",exc.status_code)
        elif phase=="prepare":
            LOG.warning("Managed assignment could not be prepared.")
        else:
            LOG.warning("Managed assignment awaiting a provider receipt.")
    _record(swarm,job,report,clock)
    return True
