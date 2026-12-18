"""Restartable Responses steps for approved engineering jobs.

An admission and the charged turn are one local transaction. The HTTP creation
itself is never retried. Only a known response id permits retrieval. Between
steps the worker reconstructs the pinned source and replays verified *results*,
never a previous POST or a completed set of checks.
"""
from copy import deepcopy
from hashlib import sha256
import json
import re
import time
import uuid

from . import (cloud_agents, cloud_events, cloud_provider as api, cloud_sponsor, org_capacity,
               org_coding, org_runtime, org_store as store)
from .org_engineering import Refused
from .model import StepError, MAX_REQUEST_BYTES, MAX_RESPONSE_BYTES


WINDOW = 30 * 60
MAX_TOKENS = 16000
REMOTE = re.compile(r"resp_[a-zA-Z0-9_-]{1,180}")
UNKNOWN = "No confirmed response. Check provider usage before requesting another attempt."


class Deferred(Exception):
    """The daemon, rather than the submitting thread, now owns the receipt."""


def enable(db, job):
    db.execute("""CREATE TABLE IF NOT EXISTS org_async_jobs(
        job INTEGER PRIMARY KEY REFERENCES org_coding(id), attempt INTEGER NOT NULL DEFAULT 1,
        feedback TEXT NOT NULL DEFAULT '')""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_response_steps(
        turn INTEGER PRIMARY KEY REFERENCES org_turns(id), job INTEGER NOT NULL REFERENCES org_async_jobs(job),
        attempt INTEGER NOT NULL, ordinal INTEGER NOT NULL, digest TEXT NOT NULL, spec TEXT NOT NULL,
        route_revision INTEGER NOT NULL, deadline INTEGER NOT NULL, due INTEGER NOT NULL,
        status TEXT NOT NULL, token TEXT NOT NULL DEFAULT '', remote TEXT, result TEXT,
        cancels INTEGER NOT NULL DEFAULT 0,
        UNIQUE(job,attempt,ordinal), UNIQUE(remote))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_response_due ON org_response_steps(status,due)")
    db.execute("INSERT INTO org_async_jobs(job) VALUES(?)",(job,))


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_async_jobs'").fetchone())


def assignment(db, job):
    return installed(db) and db.execute("SELECT * FROM org_async_jobs WHERE job=?",(job,)).fetchone()


def checkpoint(db, job, feedback):
    """A repair restarts at the second attempt. No sandbox suite is repeated on replay."""
    db.execute("UPDATE org_async_jobs SET feedback=?,attempt=2 WHERE job=?",(feedback,job))
    db.execute("UPDATE org_response_steps SET result=NULL WHERE job=? AND attempt=1",(job,))


def clear(db):
    if installed(db):
        db.execute("""UPDATE org_response_steps SET result=NULL WHERE result IS NOT NULL AND job IN
            (SELECT id FROM org_coding WHERE status NOT IN ('queued','working','testing'))""")
        db.execute("""UPDATE org_async_jobs SET feedback='' WHERE feedback!='' AND job IN
            (SELECT id FROM org_coding WHERE status NOT IN ('queued','working','testing'))""")


class Step:
    def __init__(self, assignment, context, schema, instructions, effort):
        self.job=assignment.key
        self.attempt=assignment.attempt
        self.ordinal=assignment.ordinal
        self.worker=assignment
        spec=deepcopy(schema)
        api._strict(spec)
        self.payload=dict(model=assignment.hosted_model,background=True,store=False,stream=False,
                          max_output_tokens=MAX_TOKENS,reasoning=dict(effort=effort),
                          instructions=instructions,input=api._json(context),
                          text=dict(format=dict(type="json_schema",name="engineering_issue",
                                                strict=True,schema=spec)))
        raw=api._json(self.payload).encode()
        if len(raw)>MAX_REQUEST_BYTES:
            raise StepError(api._SIZE,unspent=True)
        self.digest=sha256(assignment.repo["base"].encode()+raw).hexdigest()
        self.spec=store.compact(spec)

    def cached(self,db):
        row=db.execute("""SELECT digest,result FROM org_response_steps
                     WHERE job=? AND attempt=? AND ordinal=?""",(self.job,self.attempt,self.ordinal)).fetchone()
        if row:
            if row["digest"]!=self.digest or not row["result"]:
                raise Refused("The assignment changed or the previous result is unconfirmed. Check the receipt.")
            return json.loads(row["result"])

    def reserve(self,db,turn,now):
        # Called only under the existing send authorization and budget guard.
        db.execute("""INSERT INTO org_response_steps
            (turn,job,attempt,ordinal,digest,spec,route_revision,deadline,due,status)
            VALUES(?,?,?,?,?,?,?,?,?,'creating')""",
            (turn,self.job,self.attempt,self.ordinal,self.digest,self.spec,self.revision,now+WINDOW,now+90))
        db.execute("UPDATE org_turns SET deadline=? WHERE id=?",(now+WINDOW+60,turn))
        db.execute("UPDATE org_coding SET deadline=? WHERE id=?",(now+WINDOW+60,self.job))

    def start(self,turn,request,before_send):
        from openai import APIStatusError
        self.revision=self.worker.swarm.org_route_revision()
        credential=request.credential()
        with cloud_agents.client_for(credential,timeout=45) as client:
            before_send()
            try:
                raw=client.responses.with_raw_response.create(**self.payload).http_response
                ident=_body(raw)["id"]
                if not isinstance(ident,str) or not REMOTE.fullmatch(ident):
                    raise ValueError
            except APIStatusError as exc:
                raw=exc.response
                ident=None
            except Exception:
                raw=ident=None
        now=self.worker.now()
        # Persist the remote handle even when a cancellation raced the POST.
        with store.database(self.worker.path,write=True) as db:
            delay=api._delay(raw.headers) if raw is not None else 0
            if delay:
                org_capacity.observe(db,turn,now,delay)
            if not ident:
                _failed_creation(db,turn,now,raw)
            else:
                db.execute("""UPDATE org_response_steps SET remote=?,status='poll',due=?
                             WHERE turn=? AND status='creating'""",(ident,now+delay,turn))
                db.execute("""UPDATE org_coding SET detail='Waiting for the engineering response.',updated_at=?
                           WHERE turn_id=? AND status='working'""",(now,turn))
        raise Deferred()


def _body(raw):
    if len(raw.content)>MAX_RESPONSE_BYTES:
        raise ValueError
    return json.loads(raw.content.decode("utf-8"),object_pairs_hook=api._unique)


def _failed_creation(db,turn,now,raw):
    step=db.execute("SELECT * FROM org_response_steps WHERE turn=?",(turn,)).fetchone()
    if not step or step["status"]!="creating":
        return
    error=None
    if raw is not None:
        try:
            api._reply(raw.status_code,raw.headers,raw.content,json.loads(step["spec"]),MAX_TOKENS)
        except StepError as exc:
            error=exc
    _close(db,step,now,error=error)


def _live(db,step,now):
    job=db.execute("SELECT * FROM org_coding WHERE id=? AND turn_id=?",
                   (step["job"],step["turn"])).fetchone()
    ctl=store.settings(db)
    return bool(job and job["status"]=="working" and job["lease"] and ctl["enabled"]
                and ctl["epoch"]==job["epoch"] and now<step["deadline"] and org_coding.applicable(db,job)
                and db.execute("SELECT 1 FROM org_turns WHERE id=? AND status='working' AND finished_at IS NULL",
                               (step["turn"],)).fetchone())


def _close(db,step,now,*,answer=None,usage=None,error=None):
    turn=step["turn"]
    cloud_events.claim(db,cloud_events.RESPONSE,turn)
    job=db.execute("SELECT * FROM org_coding WHERE id=?",(step["job"],)).fetchone()
    live=_live(db,step,now)
    if error:
        usage=error.usage
        if str(error) in (api._AUTH,api._QUOTA):
            org_capacity.block(db,job["epoch"],now,str(error))
        if str(error)==api._RATE:
            org_capacity.observe(db,turn,now,error.wait or 60)
    keep=live and answer is not None
    status="completed" if keep else ("interrupted" if not live else "failed")
    org_runtime._receipt(db,turn,now,usage,status,f"Engineering case #{job['case_id']}")
    db.execute("""UPDATE org_response_steps SET result=?,status=?,token='',spec='' WHERE turn=?""",
               (store.compact(answer) if keep else None,status,turn))
    if keep:
        db.execute("""UPDATE org_coding SET status='queued',updated_at=?,lease='',deadline=0,
                      detail='Response received. Resuming the pinned assignment.' WHERE id=?""",(now,step["job"]))
    elif job["status"]=="working" and job["turn_id"]==turn:
        detail=(str(error) if error and str(error) in api.SAFE_ERRORS else UNKNOWN)
        if not live:
            detail="The assignment stopped or expired. No response applied."
        notice=store.event(db,now,job["engineer_id"],"case",f"Case #{job['case_id']} needs review",
                           detail,peer=job["lead"],attention=True)
        db.execute("""UPDATE org_coding SET status=?,lease='',deadline=0,updated_at=?,detail=?,
                   failure_event_id=? WHERE id=?""",("failed" if live else "stale",now,detail,notice,job["id"]))
    clear(db)


def pending(db,until):
    return installed(db) and bool(db.execute("""SELECT 1 FROM org_response_steps
        WHERE status IN ('creating','poll') AND due<=? LIMIT 1""",(until,)).fetchone())


def _claim(service,clock,hint=None):
    with store.database(service.swarm.db_path,write=True) as db:
        now=int(clock())
        if not installed(db) or not org_runtime.maintenance_allowed(db,service.swarm):
            return
        owned="""SELECT s.*, t.member_id AS actor FROM org_response_steps s
                 JOIN org_turns t ON t.id=s.turn
                 JOIN org_coding j ON j.id=s.job AND j.engineer_id=t.member_id"""
        if hint is not None:
            if cloud_events.ready(db,now).get(cloud_events.RESPONSE)!=hint:
                return
            row=db.execute(owned+""" WHERE s.status='poll' AND s.turn=?
                                    AND s.token='' AND s.due<=?""",(hint,now)).fetchone()
        else:
            row=db.execute(owned+""" WHERE s.status IN ('creating','poll')
                                   AND s.due<=? ORDER BY s.due,s.turn LIMIT 1""",(now,)).fetchone()
        if not row:
            return
        cloud_events.claim(db,cloud_events.RESPONSE,row["turn"])
        if row["status"]=="creating":
            _close(db,row,now)
            return
        # Wakeups are not guarantees. A restart after our local deadline must
        # still try to cancel a known response under its original key route.
        if "cancels" not in row.keys():
            db.execute("ALTER TABLE org_response_steps ADD COLUMN cancels INTEGER NOT NULL DEFAULT 0")
        elif row["cancels"]>=3:
            _close(db,row,now)
            return
        cancel=not _live(db,row,now)
        if not cancel:
            # Another dispatcher may have observed a shared provider hold
            # after the notification arrived but before this claim.
            retry=org_capacity.status(db,now,service.swarm.org_parallelism)["retry_at"]
            if retry:
                db.execute("UPDATE org_response_steps SET due=?,token='' WHERE turn=?",
                           (min(retry,row["deadline"]),row["turn"]))
                return
        token=uuid.uuid4().hex
        db.execute("UPDATE org_response_steps SET due=?,token=?,cancels=cancels+? WHERE turn=?",
                   (now+45,token,int(cancel),row["turn"]))
        return row,token,cancel


def tick(service,clock=time.time,*,hint=None):
    """An ordinary dispatcher tick performs at most one idempotent GET or cancel."""
    path=service.swarm.db_path
    with store.database(path) as db:
        if not pending(db,int(clock())):
            return False
    claimed=_claim(service,clock,hint)
    if not claimed:
        return False
    step,token,cancel=claimed
    raw=None
    active=False
    try:
        from openai import APIStatusError
        # Even after retirement, a cancel belongs to the original turn's engineer.
        member=cloud_sponsor.Member(step["actor"],"engineering")
        revision,active=cloud_events.route(service.vault,member.sector)
        if revision==step["route_revision"]:
            key=cloud_sponsor.credential(member,service.vault.for_sector)
            with cloud_agents.client_for(key) as client:
                if service.vault.metadata()["revision"]!=revision:
                    raise ValueError("Engineering authorization changed.")
                api_call=client.responses.with_raw_response
                method=api_call.cancel if cancel else api_call.retrieve
                raw=method(step["remote"]).http_response
    except APIStatusError as exc:
        raw=exc.response
    except Exception:
        pass  # A missing poll is never a reason to repeat creation.
    with store.database(path,write=True) as db:
        now=int(clock())
        if not db.execute("SELECT 1 FROM org_response_steps WHERE status='poll' AND turn=? AND token=?",
                          (step["turn"],token)).fetchone():
            return True
        delay=5
        if raw is not None:
            hold=api._delay(raw.headers)
            if raw.status_code==429:
                try:
                    api._reply(429,raw.headers,raw.content,{},MAX_TOKENS)
                except StepError as error:
                    if str(error)==api._QUOTA:
                        _close(db,step,now,error=error)
                        return True
                hold=hold or 60
            if hold:
                org_capacity.observe(db,step["turn"],now,hold)
            delay=max(delay,hold)
            if raw.status_code<500 and raw.status_code not in (408,429):
                _receive(db,step,now,raw,delay,routine=active if not hold and not cancel else None)
                return True
        db.execute("UPDATE org_response_steps SET token='',due=? WHERE turn=?",
                   (now+delay,step["turn"]))
    return True


def _receive(db,step,now,raw,delay,*,routine=None):
    if raw.status_code==200:
        try:
            body=_body(raw)
            if body["id"]!=step["remote"]:
                raise ValueError
            if body["status"] in ("queued","in_progress"):
                due=now+delay
                if routine is not None:
                    due=cloud_events.poll(db,cloud_events.RESPONSE,step["turn"],now,delay,
                                          step["deadline"]-WINDOW,step["deadline"],routine)
                db.execute("UPDATE org_response_steps SET token='',due=? WHERE turn=?",
                    (due,step["turn"]))
                return
        except (ValueError,KeyError,TypeError,RecursionError):
            _close(db,step,now)
            return
    try:
        answer,usage=api._reply(raw.status_code,raw.headers,raw.content,json.loads(step["spec"]),MAX_TOKENS)
    except StepError as exc:
        _close(db,step,now,error=exc)
        return
    _close(db,step,now,answer=answer,usage=usage)
