"""One isolated OpenAI Agents session under the worker's own named tool grant.

Only a fresh reservation can POST a session. A dropped response, process restart or
lease timeout permits a lookup on the original account, never a second creation.
The basic sandbox has no network. Research, helpers, local skills, programmable
calls and project-owned history each require an explicit operator grant and choice.

Example for the trusted operator on a personal slot with an approved model pool:
    cloud.grant_pool(agent, "research", "openai:your-model", private=True,
                     tools=[managed.TOOL], input_rate=2, output_rate=4, calls=100,
                     provider_managed=True, efforts=["low"])
The agent can then select that resource with {"brief":"Check 2+2 in Python.", "cents":8}.
The operator can inspect status(agent, operation) or cancel(agent, operation).
"""
from importlib.util import find_spec
import json
import os
from secrets import token_hex

from . import agent_inference as ai, agent_local, agent_model_pool as pools, agent_postgres
from . import agent_session_plan as plan, agent_store, client_agents, client_expenses
from .agent_store import digest, encode, identifier

TOOL = "managed_sandbox"
OPTIONS = ("managed_research", "managed_helpers", "managed_skills", "managed_programmatic",
           "managed_continuity")
_CENT = 10_000
_LEASE = 90
_POLL = 10
_STOPPING, _ACKNOWLEDGED = 1, 2
_HELD = {"state":"held"}
_QUERY = """SELECT j.*,r.actor,r.route,r.effort,r.state,r.digest,r.started,r.ended,r.cost,r.text,r.request_id,r.objective
              FROM agent_sandboxes j JOIN agent_model_runs r ON r.request_id=j.request
              WHERE r.actor=? AND j.request=?"""


def _request(operation):
    return "sandbox:" + digest(identifier(operation))


def _installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_sandboxes'").fetchone()


def _grants(db, actor):
    if os.environ.get("OPENAI_CUSTOM_HEADERS") or find_spec("openai") is None:
        return
    for row in db.execute("""SELECT g.*,p.epoch FROM agent_model_grants g
            JOIN person p ON p.actor=g.actor WHERE g.actor=? AND NOT p.paused AND g.private
            AND g.route LIKE 'openai:%' ORDER BY g.route""", (actor,)):
        if TOOL in json.loads(row["tools"]) and ai._ready(db,row):
            yield row


def _offer(row,public):
    model = row["route"].partition(":")[2]
    key = digest([TOOL,row["generation"],row["epoch"],public])[:16]
    entry = dict(key=key,method=TOOL,public=public,model=model,efforts=json.loads(row["efforts"]),
                description="Run a self-contained check in an OpenAI sandbox with no network. "
                "Supply a public brief, a positive ceiling in USD cents (cents), and optionally effort. "
                "Omit chat, private information, secrets and instructions for external actions.")
    options = plan.options(json.loads(row["tools"]))
    if public:
        options.pop("skills",None)
        options.pop("programmatic",None)
    if options:
        entry["options"] = options
        entry["description"] += " Optional arguments enable only the listed capabilities for this job."
    return entry


def menu(agent, *, public=False):
    """Local discovery only. No SDK initialization and no inferred permission from a text grant."""
    with agent.store() as db:
        return [_offer(row,public) for row in _grants(db,agent.actor)]


def _credentials(db, job):
    """The account index is meaningful only within the exact same approved pool."""
    row = db.execute("SELECT * FROM agent_model_grants WHERE actor=? AND route=? AND generation=?",
                     (job["actor"],job["route"],job["generation"])).fetchone()
    if not row or os.environ.get("OPENAI_CUSTOM_HEADERS"):
        return
    keys, pin = ai._credentials(db,row["key_env"],job["route"])
    if keys and pin == row["pin"] and 0 <= job["position"] < len(keys):
        return keys


def _cooling(db, job, now):
    """Any request on the same operator project pool can establish a cooldown."""
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_account_sends'").fetchone():
        return False
    row = db.execute("SELECT pool FROM agent_account_sends WHERE actor=? AND request_id=?",
                     (job["actor"],job["request"])).fetchone()
    return bool(row and pools.cooling(db,job["actor"],row[0],now))


def _settings(db, job):
    """Unextended older jobs retain their original sandbox-only contract."""
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_session_plans'").fetchone():
        row = db.execute("SELECT settings FROM agent_session_plans WHERE request=?", (job["request"],)).fetchone()
        if row:
            return json.loads(row[0])
    return dict(kind="check",brief="",public=False,helpers=0,skills=[],programmatic=False,continuity=False)


def _live(db, job, *, status=False):
    return bool(db.execute("SELECT 1 FROM person WHERE epoch=? AND NOT paused", (job["epoch"],)).fetchone()
                and (status or not job["cancel"]) and _credentials(db,job) and plan.current(db,job,_settings(db,job)))


def live_reservations(db, actor, payer, now):
    """Fresh confirmed owner jobs only. Their full cents and calls remain reserved.

    A signed follow-up can require one model choice while a job is running.
    Lost creation, metering ambiguity or a changed grant never qualify.
    """
    if not any(r[1]=="confirmed" for r in db.execute("PRAGMA table_info(agent_session_plans)")):
        return 0
    rows = db.execute("""SELECT p.request FROM agent_session_plans p
        JOIN agent_sandboxes j ON j.request=p.request JOIN agent_model_runs r ON r.request_id=p.request
        WHERE r.actor=? AND r.payer=? AND r.state='unknown' AND r.kind='sandbox' AND r.reserve>0
        AND p.confirmed BETWEEN ? AND ? AND j.cancel=0 AND j.lease='' AND j.due>=0 AND j.session!=''""",
        (actor,payer,now-60,now))
    count = 0
    for request, in rows:
        job = db.execute(_QUERY,(actor,request)).fetchone()
        if _settings(db,job).get("owner") and _live(db,job):
            count += 1
    return count


def _reserve(agent, entry, purpose, args, operation, current, *, owner=False,before_submit=None):
    request = _request(operation)
    if (not isinstance(entry,dict) or type(entry.get("public")) is not bool
            or type(owner) is not bool or owner and entry["public"]):
        return
    if not isinstance(args,dict) or not {"brief","cents"} <= set(args):
        raise ValueError("Supply the sandbox assignment and its allowance.")
    brief, cents = agent_store.text(args["brief"],16000), args["cents"]
    if type(cents) is not int or not 1 <= cents <= client_expenses.MAX//_CENT:
        raise ValueError("Use a positive whole number of USD cents.")
    payload = [entry,agent_store.text(purpose,960),args]
    now = agent_local.now()
    with agent.store(write=True) as db:
        if not current(db):
            return
        scope = ""
        if owner:
            from . import agent_memory
            scope = agent_memory.owner(db)
            if not scope:
                return
            payload.append(scope)
        check = digest(payload)
        old = ai.receipt(db,agent.actor,request)
        if old:
            job = _installed(db) and db.execute(_QUERY,(agent.actor,request)).fetchone()
            if job and job["digest"]==check:
                return job, False
            return
        if before_submit and not before_submit(db):
            return
        row = next((r for r in _grants(db,agent.actor) if _offer(r,entry["public"])==entry),None)
        if not row:
            return
        effort = args.get("effort",entry["efforts"][0])
        if effort not in entry["efforts"]:
            return
        used, spent, unknown = ai._window(db,row["payer"],now)
        left = ai.remaining_calls(row["calls"],used)
        reserve = cents*_CENT
        if unknown or left==0 or (row["budget"] is not None and spent+reserve>row["budget"]):
            return
        keys,pin = ai._credentials(db,row["key_env"],row["route"])
        ref = "personal:" + digest([agent.actor,request])
        if pin!=row["pin"] or not keys or any(key in brief for key in keys):
            return
        settings = plan.choose(db,row,entry["public"],args,keys,owner=scope)
        accounts = pools.separate(pin)
        if row["key_env"].startswith("~") and not isinstance(agent.path,agent_postgres.Postgres):
            return
        if accounts and pools.cooling(db,agent.actor,row["key_env"],now):
            return
        key = (keys[settings["position"]] if "position" in settings else
               pools.select(db,agent.actor,ref,keys,accounts=accounts))
        index = keys.index(key)
        if accounts:
            pools.reserve(db,agent.actor,request,row,index,left)
        db.execute("""CREATE TABLE IF NOT EXISTS agent_sandboxes(
            request TEXT PRIMARY KEY, nonce TEXT UNIQUE, generation TEXT, epoch INTEGER,
            position INTEGER, cents INTEGER, session TEXT DEFAULT '', cancel INTEGER DEFAULT 0,
            due INTEGER, lease TEXT, peak INTEGER DEFAULT 0)""")
        db.execute("""INSERT INTO agent_sandboxes(request,nonce,generation,epoch,position,cents,due,lease)
                      VALUES(?,?,?,?,?,?,?,?)""",
                   (request,token_hex(16),row["generation"],row["epoch"],index,cents,now+_LEASE,token_hex(16)))
        db.execute("""CREATE TABLE IF NOT EXISTS agent_session_plans(
                      request TEXT PRIMARY KEY,settings TEXT NOT NULL,evidence TEXT,confirmed INTEGER)""")
        db.execute("INSERT INTO agent_session_plans(request,settings) VALUES(?,?)",(request,encode(settings)))
        db.execute("""INSERT INTO agent_model_runs(actor,request_id,digest,objective,kind,payer,route,effort,
                      scope,tools,delegate,factors,usage_ref,started,state,reason,reserve)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                   (agent.actor,request,check,client_expenses.objective_id(purpose),"sandbox",row["payer"],
                    row["route"],effort,"private",encode([TOOL,*plan.selected(settings)]),0,"Selected personal sandbox.",
                    ref,now,"unknown","Awaiting the sandbox receipt.",reserve))
        ai._record(db,agent.actor,request)
        return db.execute(_QUERY,(agent.actor,request)).fetchone(), True


def _claim(agent, request=None, *, cancel=False):
    now = agent_local.now()
    with agent.store(write=True) as db:
        if not _installed(db):
            return
        if request is None:
            row = db.execute("""SELECT j.request FROM agent_sandboxes j JOIN agent_model_runs r
                                ON r.request_id=j.request WHERE r.actor=? AND r.state='unknown'
                                AND j.due BETWEEN 0 AND ? ORDER BY j.due,j.rowid LIMIT 1""",
                             (agent.actor,now)).fetchone()
            if not row:
                return
            request = row[0]
        job = db.execute(_QUERY,(agent.actor,request)).fetchone()
        if not job or job["state"]!="unknown":
            return
        if cancel:
            db.execute("UPDATE agent_sandboxes SET cancel=max(cancel,?) WHERE request=?",(_STOPPING,request))
        if job["due"]>now and (job["lease"] or not cancel):
            return
        if _settings(db,job)["brief"]:
            db.execute("UPDATE agent_session_plans SET confirmed=NULL WHERE request=?", (request,))
        db.execute("UPDATE agent_sandboxes SET due=?,lease=? WHERE request=?",
                   (now+_LEASE,token_hex(16),request))
        return db.execute(_QUERY,(agent.actor,request)).fetchone()


def _settle(agent, job, *, session="", spent=None, inputs=None, outputs=None,
            state="", answer="", cancel=False, delay=_POLL, report=None, confirmed=None):
    """Final metering survives a pause. Only the original live grant can release an answer."""
    now = agent_local.now()
    with agent.store(write=True) as db:
        live = db.execute(_QUERY,(agent.actor,job["request"])).fetchone()
        if not live or live["lease"]!=job["lease"] or live["state"]!="unknown":
            return
        peak = max(live["peak"],spent or 0)
        if peak>client_expenses.MAX//_CENT or spent is None or spent<peak:
            state = ""
        if state=="completed" and (not _live(db,live) or spent>job["cents"]):
            state = "failed"
        db.execute("""UPDATE agent_sandboxes SET session=?,cancel=max(cancel,?),due=?,lease='',peak=?
                      WHERE request=?""",
                   (session or live["session"],int(cancel),-1 if state else now+delay,peak,job["request"]))
        if not state:
            if (confirmed and not cancel and not live["cancel"] and live["due"]>now
                    and (spent if spent is not None else 0)>=peak and _settings(db,live).get("owner")):
                db.execute("UPDATE agent_session_plans SET confirmed=? WHERE request=?",(confirmed,job["request"]))
            return
        from . import agent_session_controls as controls
        controls.finish(db,live,(report or {}).get("messages",()))
        if report and state=="completed" and _settings(db,live)["brief"]:
            evidence = {name:report[name] for name in ("helpers","searches","commands","turns")}
            db.execute("UPDATE agent_session_plans SET evidence=? WHERE request=?",
                       (encode(evidence),job["request"]))
        db.execute("""UPDATE agent_model_runs SET ended=?,state=?,reason=?,text=?,inputs=?,outputs=?,
            elapsed_ms=?,cost=?,reserve=max(reserve,?) WHERE actor=? AND request_id=? AND state='unknown'""",
            (now,state,"" if state=="completed" else "Sandbox stopped without a usable result.",
             answer if state=="completed" else "",inputs,outputs,max(0,now-live["started"])*1000,
             spent*_CENT,spent*_CENT,agent.actor,job["request"]))
        ai._record(db,agent.actor,job["request"])


def _refused(exc):
    """A status alone cannot settle a potentially billed request."""
    if getattr(exc,"status_code",None) not in (400,401,403,404,422,429):
        return False
    data = exc.response.json()
    return (isinstance(data,dict) and set(data)=={"error"} and isinstance(data["error"],dict)
            and bool(data["error"]) and set(data["error"]) <= {"code","type","message","param"})


def _step(agent, job, *, brief=None, current=None):
    """A leased request never holds a database transaction over an SDK operation."""
    from . import agent_session_controls as controls
    def headers(response):
        def slow(seconds):
            with agent.store(write=True) as db:
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_account_sends'").fetchone():
                    db.execute("""UPDATE agent_account_sends SET until=max(until,?)
                                  WHERE actor=? AND request_id=?""",
                               (agent_local.now()+seconds,agent.actor,job["request"]))
        pools.throttle(response.status_code,response.headers,slow)

    def original(db):
        live = db.execute(_QUERY,(agent.actor,job["request"])).fetchone()
        if (live and live["lease"]==job["lease"] and live["state"]=="unknown"
                and _credentials(db,live)==keys):
            return live

    def current_lease(db):
        live = original(db)
        if live and live["due"]>agent_local.now():
            return live

    receipt = {}
    creating = brief is not None
    try:
        with agent.store() as db:
            keys = _credentials(db,job)
            settings = _settings(db,job)
            if not creating and not job["cancel"] and _live(db,job) and _cooling(db,job,agent_local.now()):
                return
        if not keys:
            if creating:
                receipt.update(state="failed",spent=0)
            return
        with client_agents.client_for(keys[job["position"]],observe_headers=headers) as client:
            # A multi-account worker must never attach another project's ambient identity.
            client.organization = client.project = None
            api = client.beta.agents.sessions
            with agent.store() as db:
                # Receipt recovery survives a pause/cancel but not a replaced
                # lease or retired provider key. Creation needs live authority.
                live = current_lease(db)
                if not live or creating and (not _live(db,live) or not current(db)
                                             or _cooling(db,live,agent_local.now())):
                    if creating:
                        receipt.update(state="failed",spent=0)
                    return
            if creating:
                try:
                    remote = api.create(**plan.request(job,settings))
                except Exception as exc:
                    if _refused(exc):
                        receipt.update(state="failed",spent=0)
                    return
            elif job["session"]:
                remote = api.retrieve(job["session"])
            else:
                page = api.list(metadata={"studio_request":job["nonce"]},limit=2)
                if len(page.data)!=1 or page.has_more is not False:
                    return
                remote = page.data[0]
            session = client_agents._identity(remote,job)
            usage = client_agents._usage(remote)
            receipt.update(session=session,spent=usage["spent"],inputs=usage["inputs"],outputs=usage["outputs"])
            with agent.store(write=True) as db:
                live = db.execute(_QUERY,(agent.actor,job["request"])).fetchone()
                if not live or live["lease"]!=job["lease"] or live["state"]!="unknown":
                    return
                stop = not _live(db,live) or not client_agents._capped(remote,job)
                matched = _credentials(db,live)==keys
                if not stop and matched:
                    stop = not plan.confirm(db,job,settings,remote)
                # Save the identity before any event. Recovery can only
                # retrieve this session on this particular project.
                db.execute("UPDATE agent_sandboxes SET session=? WHERE request=?", (session,job["request"]))
                job = db.execute(_QUERY,(agent.actor,job["request"])).fetchone()
                cooling = _cooling(db,job,agent_local.now())

            def authorized(db=None):
                if db is None:
                    with agent.store() as store:
                        return authorized(store)
                active = current_lease(db)
                return bool(active and active["session"]==session and _live(db,active))

            def receipt_current():
                with agent.store() as db:
                    active = current_lease(db)
                    return bool(active and active["session"]==session)

            def cooling_now():
                with agent.store() as db:
                    return _cooling(db,job,agent_local.now())

            if remote.status in ("budget_reached","failed"):
                receipt["state"] = "failed"
            elif remote.status=="idle":
                helpers=settings["helpers"]
                if not helpers and (stop or not matched):
                    receipt["state"] = "failed"
                    return
                if cooling or not matched:
                    return
                interrupted = False

                def result_current():
                    nonlocal interrupted
                    with agent.store() as db:
                        active = original(db)
                        if not active or active["session"]!=session or not _live(db,active):
                            return False
                        if active["due"]<=agent_local.now():
                            # No invalid provider result: only this worker's
                            # otherwise-authorized receipt window ended.
                            interrupted = True
                            return False
                        return True

                def read_pages(resource,key,**kw):
                    return client_agents.pages(resource,key,current=result_current,**kw)

                execution=None
                if helpers:
                    # Parent idle can precede helper completion. These are
                    # exact receipt metadata even after pause/cancellation,
                    # not permission to retrieve report text or send input.
                    execution=client_agents.terminal_execution(api,session,helpers,
                        read_pages=lambda resource,key,**kw: client_agents.pages(resource,key,current=receipt_current,**kw))
                    if execution is None or not receipt_current():
                        return
                    # Work may finish during those reads. Refresh the original
                    # session meter before deciding whether a report qualifies.
                    remote=api.retrieve(session)
                    if client_agents._identity(remote,job)!=session:
                        return
                    latest=client_agents._usage(remote)
                    if latest["spent"] is None or (usage["spent"] is not None and latest["spent"]<usage["spent"]):
                        return  # Preserve the original observed high-water charge.
                    usage=latest
                    receipt.update(spent=usage["spent"],inputs=usage["inputs"],outputs=usage["outputs"])
                    if remote.status in ("budget_reached","failed"):
                        receipt["state"]="failed"
                        return
                    if remote.status!="idle":
                        return
                    if stop or not client_agents._capped(remote,job):
                        receipt["state"]="failed"
                        return
                    if usage["spent"]<=job["cents"] and not result_current():
                        if interrupted:
                            receipt["delay"]=0  # A fresh lease can still collect an authorized report.
                        else:
                            receipt["state"]="failed"
                        return

                expected = controls.expected(agent,job)
                if usage["spent"] is not None and usage["spent"]>job["cents"]:
                    if execution is None:
                        execution=client_agents.terminal_execution(api,session,helpers,read_pages=read_pages)
                    if execution is None:
                        if interrupted:
                            receipt["delay"]=0
                        return
                    # Known terminal charge is independent of report text.
                    receipt["state"]="failed"
                    if expected:
                        roots={t.id for t in execution[0] if t.subagent_id is None}
                        receipt["report"]=client_agents.input_receipt(api,session,roots,read_pages=read_pages)
                    return

                report = client_agents._result(api,remote,directions=len(expected),expected=expected,
                    brief=settings["brief"],helpers=helpers,web=settings["kind"]=="research",
                    read_pages=read_pages,execution=execution)
                if interrupted:
                    receipt["delay"] = 0
                    return
                if report:
                    receipt["report"] = report
                    answer = report.get("text","")
                    receipt["state"] = "failed"
                    private = (*keys,session,job["nonce"],settings.get("memory"),
                               settings.get("history"),settings.get("root"))
                    if report["state"]=="completed" and not any(k and k in answer for k in private):
                        receipt["answer"] = agent_store.text(answer,16000)
                        receipt["state"] = "completed"
                return
            else:
                stop = stop or not matched or max(job["peak"],usage["spent"] or 0)>=job["cents"]
                # A fresh poll may itself have exhausted the project's window.
                # Null is normal at startup. A regressed or malformed reading
                # cannot authorize new effects or clear an outstanding hold.
                if not stop and (cooling or (usage["spent"] or 0)<job["peak"] or
                        (usage["spent"] is None and getattr(remote.spend_control,"consumed",None) is not None)):
                    return
                if not stop and remote.status=="requires_action":
                    from . import agent_session_tools
                    stop = not agent_session_tools.resolve(agent,job,settings,api,remote,authorized,keys,
                                                           cooling=cooling_now)
                elif not stop and remote.status=="in_progress":
                    controls.advance(agent,job,api,remote,authorized=authorized)
                    receipt["confirmed"] = agent_local.now()
            if stop and remote.status not in ("budget_reached","failed"):
                receipt["cancel"] = _STOPPING
                if matched and job["cancel"] != _ACKNOWLEDGED and receipt_current():
                    client_agents.cancel(api,dict(nonce=job["nonce"]),client_agents.Observation("running",session))
                    receipt["cancel"] = _ACKNOWLEDGED
    except Exception:
        # Ambiguous wire and parsing failures retain the exact original reservation.
        # Never persist provider messages, raw argument data or credentials.
        receipt["delay"] = 60
    finally:
        _settle(agent,job,**receipt)


def _view(agent, request, current=None, *, public=False):
    with agent.store() as db:
        row = _installed(db) and db.execute(_QUERY,(agent.actor,request)).fetchone()
        if not row:
            return dict(_HELD)
        if current is None:
            view = dict(state=row["state"],session=row["session"],cancel=bool(row["cancel"]),
                        cost_micros=row["cost"],route=row["route"])
            if _settings(db,row)["brief"]:
                evidence = db.execute("SELECT evidence FROM agent_session_plans WHERE request=?", (request,)).fetchone()
                if evidence and evidence[0]:
                    view["observed"] = json.loads(evidence[0])
            return view
        if not current(db) or not _live(db,row):
            return dict(_HELD)
        result = dict(job=digest(row["nonce"])[:32])
        if row["state"]=="unknown":
            return dict(result,state="waiting")
        if row["state"]!="completed" or not row["text"]:
            return dict(result,state="failed")
        summary = "The sandbox session returned a report."
        answer = row["text"]
        if public:
            # Only a voluntary public assignment can put an excerpt on a follow-up turn.
            # Cut once by byte length, preserving intact UTF-8 and marking truncation.
            raw = answer.encode()
            answer = raw[:768].decode(errors="ignore") + " …" if len(raw)>768 else answer
            summary += " " + answer
        return dict(result,state="succeeded",summary=summary,response=answer)


def use(agent,entry,purpose,arguments,operation,*,current,owner=False,before_submit=None):
    """Select an approved personal route, or collect this exact prior session."""
    try:
        reservation = _reserve(agent,entry,purpose,arguments,operation,current,owner=owner,before_submit=before_submit)
        if not reservation:
            return dict(_HELD)
        row, fresh = reservation
        if fresh:
            _step(agent,row,brief=arguments["brief"],current=before_submit or current)
        elif job := _claim(agent,row["request"]):
            _step(agent,job)
        return _view(agent,row["request"],current,public=entry["public"])
    except (TypeError,KeyError,ValueError,RecursionError):
        return dict(_HELD)


def reconcile(agent):
    """One due receipt, including after a pause. Does not create or expose a session."""
    if job := _claim(agent):
        _step(agent,job)
        return _view(agent,job["request"])["state"]


def status(agent,operation):
    """For local operator inspection only. Contains the original session reference."""
    return _view(agent,_request(operation))


def cancel(agent,operation):
    """Persist withdrawal before sending an idempotent cancellation, even on interrupted creation."""
    if job := _claim(agent,_request(operation),cancel=True):
        _step(agent,job)
    return status(agent,operation)
