"""Site requests from managed browser tasks. Sign-in values never enter the workspace."""
import hashlib
import json
import re
import time

from . import cloud_agents, cloud_sponsor, org_sessions as tasks, org_store as store


_STALE = "The browser request changed or ended. Refresh Work."
_ORIGIN = re.compile(r"https://(?:[A-Za-z0-9][A-Za-z0-9-]{0,62}\.)+[A-Za-z0-9-]{2,63}(?::[0-9]{1,5})?")


def _label(text):
    if not isinstance(text,str) or not 1<=len(text)<=160 or not text.isprintable():
        raise ValueError()
    return text


def _prompt(action):
    request=action.request
    login=request.type=="browser_authentication"
    origin=request.credential_origin if login else request.origin
    if (request.type not in ("browser_authentication","browser_origin_access")
            or not isinstance(origin,str) or len(origin)>260 or not _ORIGIN.fullmatch(origin)):
        raise ValueError()
    view=dict(request=_label(action.request_id),turn=_label(action.turn_id),origin=origin,
              kind=request.type,reason=(request.reason or "")[:640])
    if login:
        attrs={_label(f.id): dict(label=_label(f.label),kind=_label(f.type),required=f.required)
               for f in request.fields}
        options={_label(o.id): dict(label=_label(o.label),fields=list(o.field_ids)) for o in request.options}
        if (len(attrs)!=len(request.fields) or len(options)!=len(request.options)
                or len(attrs)>32 or len(options)>16 or not options and len(attrs)>6
                or any(len(o["fields"])>6 or not set(o["fields"])<=attrs.keys() or
                       len(set(o["fields"]))!=len(o["fields"]) for o in options.values())):
            raise ValueError()
        view.update(fields=attrs,options=options)
    view["ticket"]=hashlib.sha256(store.compact([view]).encode()).hexdigest()
    return view


def pending(remote):
    try:
        items=tuple(_prompt(a) for a in remote.required_actions or () if a.type=="computer_use_approval_request")
        if len(items)<=16 and len({p["request"] for p in items})==len(items):
            return items
    except (AttributeError,ValueError,TypeError):
        pass
    return ()


def _exists(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='org_browser'").fetchone()


def update(db,job,report):
    """Persist provider requests only. Repeated polls never re-arm a submitted action."""
    if not report.browser and not _exists(db):
        return
    db.execute("""CREATE TABLE IF NOT EXISTS org_browser(
        job INTEGER, request TEXT, ticket TEXT, prompt TEXT, state TEXT, visible INTEGER,
        PRIMARY KEY(job,request))""")
    db.execute("UPDATE org_browser SET visible=0 WHERE job=?",(job["id"],))
    for p in report.browser:
        db.execute("""INSERT INTO org_browser VALUES(?,?,?,?,'pending',1)
                    ON CONFLICT(job,request) DO UPDATE SET visible=1 WHERE ticket=excluded.ticket""",
                   (job["id"],p["request"],p["ticket"],store.compact(p)))


def cards(db,visible,now):
    if not _exists(db):
        return
    for card in visible:
        if card["kind"]!="browser" or card["status"]!="running":
            continue
        row=db.execute("""SELECT b.prompt,b.state AS stage,s.* FROM org_browser b
            JOIN org_sessions s ON s.id=b.job JOIN org_control c ON c.enabled AND c.epoch=s.epoch
            JOIN org_members m ON m.id=s.actor AND m.active AND m.sector=s.sector
            JOIN org_session_policy p ON p.revision=s.revision AND p.daily>0
            WHERE b.job=? AND b.visible=1 AND NOT s.cancel
            ORDER BY b.state='pending' DESC,b.rowid LIMIT 1""",(card["id"],)).fetchone()
        if row and tasks.deadline(row)>now and tasks.can_continue(db,now,row):
            p=json.loads(row["prompt"])
            card["browser"]={k:v for k,v in p.items() if k not in ("request","turn")}
            card["browser"]["stage"]=row["stage"]


def _response(p,data):
    action=data.get("decision")
    envelope={"job","ticket","decision"}
    result=dict(type=p["kind"])
    if p["kind"]=="browser_origin_access":
        if set(data)!=envelope or action not in ("approve","deny"):
            raise ValueError("Choose whether to allow this website.")
        return dict(result,decision=action)
    if action=="cancel" and set(data)==envelope:
        return dict(result,action="cancel")
    if action!="submit" or set(data)!=envelope|{"method","fields"}:
        raise ValueError("Confirm the sign-in method and inputs.")
    method,fields=data["method"],data["fields"]
    active=p["fields"]
    if p["options"]:
        if not isinstance(method,str) or method not in p["options"]:
            raise ValueError("Choose a sign-in method.")
        active=p["options"][method]["fields"]
        result["selected_option"]=method
    elif method:
        raise ValueError("Unexpected sign-in method.")
    if (not isinstance(fields,dict) or not fields.keys()<=set(active)
            or any(not isinstance(value,str) or len(value)>2048 for value in fields.values())
            or any(p["fields"][k]["required"] and not fields.get(k) for k in active)):
        raise ValueError("Check the sign-in fields.")
    return dict(result,action="submit",fields=[dict(field_id=k,value=v) for k,v in fields.items() if v])


def _current(db,service,job,ticket):
    if not _exists(db):
        raise store.Conflict(_STALE)
    row=db.execute("""SELECT s.*,b.prompt,coalesce(m.memory,'') AS memory,coalesce(m.history,'') AS history
         FROM org_sessions s JOIN org_browser b ON s.id=b.job
         JOIN org_turns t ON t.id=s.turn AND t.member_id=s.actor
         LEFT JOIN org_member_stores m ON m.actor=s.actor
         WHERE s.kind='browser' AND s.state='running' AND s.id=? AND b.ticket=? AND b.visible
         AND b.state='pending'""",(job,ticket)).fetchone()
    now=int(time.time())
    if (not row or not row["session"] or service.swarm.org_shutdown.is_set()
            or not tasks.valid(db,row,now,service.swarm) or not tasks.can_continue(db,now,row)):
        raise store.Conflict(_STALE)
    return dict(row,key_revision=tasks.policy(db)["key_revision"])


def respond(service,data):
    """Confirm a fresh owner decision once against the exact pending site, member and session."""
    job=store.integer(data.get("job"),1,2**63-1,"task")
    ticket=data.get("ticket")
    if not isinstance(ticket,str) or not re.fullmatch("[0-9a-f]{64}",ticket):
        raise ValueError("Choose an active browser request.")
    path=service.swarm.db_path
    with store.database(path) as db:
        row=_current(db,service,job,ticket)
        p=json.loads(row["prompt"])
        response=_response(p,data)
    sent=False
    try:
        member=cloud_sponsor.Member(row["actor"],row["sector"])
        with cloud_agents.connection(cloud_sponsor.credential(member,service.vault.for_sector)) as api:
            if service.vault.metadata()["revision"]!=row["key_revision"]:
                raise store.Conflict(_STALE)
            remote=api.sessions.retrieve(row["session"])
            cloud_agents._identity(remote,row)
            spent=cloud_agents._usage(remote)["spent"]
            if spent is not None and spent>=row["cents"]:
                # The owner may observe an overrun before the worker. Persist
                # the high-water mark without claiming a final cost or result.
                with store.database(path,write=True) as db:
                    now=int(time.time())
                    tasks.record_peak(db,now,row,row["session"],spent)
                    db.execute("""UPDATE org_sessions SET due=min(due,?)
                        WHERE id=? AND session=? AND nonce=? AND state='running' AND token=''""",
                        (now,job,row["session"],row["nonce"]))
                raise store.Conflict(_STALE)
            if (service.vault.metadata()["revision"]!=row["key_revision"]
                    or remote.status!="requires_action" or not cloud_agents._capped(remote,row)
                    or not cloud_agents._stores(remote,row) or p not in pending(remote)):
                raise store.Conflict(_STALE)
            with store.database(path,write=True) as db:
                fresh=_current(db,service,job,ticket)
                if any(fresh[k]!=row[k] for k in ("session","nonce","actor","sector","turn","key_revision")):
                    raise store.Conflict(_STALE)
                db.execute("UPDATE org_browser SET state='sent' WHERE job=? AND ticket=?",(job,ticket))
            sent=True
            api.sessions.events.create(row["session"],events=[dict(
                type="agent.session.input.computer_use_approval_request_result",
                request_id=p["request"],response=response)])
    except store.Conflict:
        raise
    except Exception:
        message=("No receipt for the browser response. Check Work. Studio won’t resend it."
                 if sent else "Unable to verify the site request. Refresh Work.")
        raise store.Conflict(message) from None
    with store.database(path,write=True) as db:
        db.execute("UPDATE org_browser SET state='accepted' WHERE job=? AND ticket=?",(job,ticket))
        db.execute("UPDATE org_sessions SET due=min(due,?) WHERE id=? AND token='' AND state='running'",
                   (int(time.time())+1,job))
    return {"accepted":True}
