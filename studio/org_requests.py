"""Granted calls to provisioned services. Only a worker may dispatch a queued plan."""
from hashlib import sha256

from . import cloud_services, org_chat, org_grants, org_readers, org_reference_sources, org_store as store, org_work


def installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_service_requests'").fetchone())


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_service_requests(
        id INTEGER PRIMARY KEY, request TEXT NOT NULL UNIQUE, actor TEXT NOT NULL REFERENCES org_members(id),
        role TEXT NOT NULL, epoch INTEGER NOT NULL, question INTEGER REFERENCES org_events(id),
        connection TEXT NOT NULL, target TEXT NOT NULL, action TEXT NOT NULL, operation TEXT NOT NULL,
        claim INTEGER NOT NULL UNIQUE REFERENCES org_grant_claims(id), digest TEXT NOT NULL, plan TEXT NOT NULL,
        state TEXT NOT NULL DEFAULT 'queued', created INTEGER NOT NULL, updated INTEGER NOT NULL,
        deadline INTEGER, receipt TEXT, response TEXT, work INTEGER REFERENCES org_work(id),
        report INTEGER REFERENCES org_events(id),notice INTEGER REFERENCES org_events(id))""")
    db.execute("CREATE INDEX IF NOT EXISTS org_service_due ON org_service_requests(state,deadline,id)")
    db.execute("CREATE INDEX IF NOT EXISTS org_service_recent ON org_service_requests(actor,role,updated DESC,id DESC)")


def _key(*parts):
    return sha256(store.compact(parts).encode()).hexdigest()


def role(who):
    return _key(*(who[k] for k in ("id","role","rank","sector","parent_id")))


def _private(context):
    return not any(context.get(k) for k in ("simulation","group_request","team_result","reading_project")) and (
        "huddle" not in context and all(not context.get(k) or context[k].get("source")=="Studio call"
                                      for k in ("voice_request","voice_followup")))


def question_current(db,actor,now,key):
    return not key or (not org_chat._held(db,now,[key]) and db.execute("""SELECT 1 FROM org_events e
        JOIN org_chat_log l ON l.event_id=e.id WHERE e.member_id='owner' AND e.kind='message'
        AND e.id=? AND e.peer_id=? AND l.thread=? AND e.body!=''""",(key,actor,"dm:"+actor)).fetchone())


def discover(db,actor,now,target=None,*,seat_grant=None):
    """Project local operations and balances from a current grant.

    Hosted tasks require a running workspace. Independent seats use only
    shared connections and an approval bound to their seat and deployment.
    """
    if not org_grants.installed(db):
        return []
    if seat_grant is None:
        if not store.settings(db)["enabled"]:
            return []
        who=store.member(db,actor,active=False)
        if not who["active"] or org_readers.reading(who):
            return []
        actions, owner = org_grants.SERVICE_ACTIONS, actor
    else:
        # Empty owner excludes every dedicated member credential.
        actions, owner = org_grants.MANAGED_SERVICES, ""
    choices=[]
    # Only the signed inventory (its seat filter is read-only) can reuse
    # this transaction's path. Exact target and other callers check fresh.
    path = None
    inventory = seat_grant is not None and target is None and db.in_transaction and type(now) is int
    for row in cloud_services.catalogue(db,owner).values():
        if row["action"] not in actions or target is not None and target!=row["target"]:
            continue
        if inventory:
            if path is None:
                try:
                    path = org_grants._path(db,actor)
                except ValueError:
                    return []
            grant=org_grants._find_on_path(db,now,actor,row["action"],row["target"],path)
        else:
            grant=org_grants.find(db,now,actor,row["action"],row["target"])
        if not grant or (seat_grant is not None and not seat_grant(grant)):
            continue
        ops=[op for op in row["operations"] if op["max_micros"]<=grant["max_micros"]]
        if not ops:
            continue
        spent,held,used=org_grants._usage(db,now,grant["id"])
        choices.append(dict(row,operations=ops,grant_id=grant["id"],revision=grant["revision"],
            remaining=max(0,grant["day_limit"]-used),available_micros=max(0,grant["limit_micros"]-spent-held),
            expires_at=grant["expires_at"],evidence=grant["evidence"],remedy=grant["remedy"]))
    return choices


def source_current(db,request):
    # Inputs are immutable for a request, even once the plan has been cleared.
    return not org_reference_sources.hidden(db,"service",dict(id=request,revision=1))


SERVICE_FIELDS = ("target", "connection", "action", "grant_id", "revision", "remaining",
                  "available_micros", "expires_at", "evidence", "remedy")


def prepare(selected,name,args):
    """Match the exact offered operation and price."""
    target=selected["target"]
    plan=cloud_services.prepare(target,name,args)
    op,=[m for m in selected["operations"] if m["operation"]==plan["operation"]]
    if (plan["target"]!=target or plan["action"]!=selected["action"] or
            plan["version"]!=selected["version"] or plan["max_micros"]!=op["max_micros"]):
        raise ValueError
    return plan,store.clean(store.compact(plan),8192,"plan")


def enqueue(db,now,live,selected,plan,encoded,request,question=None):
    """Reserve through the member's original grant. The ordinary worker owns all dispatch."""
    target,actor=selected["target"],live["id"]
    claim=org_grants.claim(db,now,actor,selected["action"],target,request,max_micros=plan["max_micros"],
                           evidence=plan["digest"],grant_id=selected["grant_id"])
    if not claim:
        return None
    # Independent requests have no hosted turn. A worker from before the
    # signed service adapter must never mistake one for its current epoch.
    epoch = -1 if request.startswith("peer:") else store.settings(db)["epoch"]
    return db.execute("""INSERT INTO org_service_requests(request,actor,role,epoch,question,connection,
        target,action,operation,claim,digest,plan,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (request,actor,role(live),epoch,question,selected["connection"],target,selected["action"],
         plan["operation"],claim,plan["digest"],encoded,now,now)).lastrowid


def report(db,row,now,state,*,spent=None,receipt="",response=None):
    """Commit settlement and delivery together. A late receipt may close an unknown spend."""
    outcome={"held":"failed","withheld":"succeeded"}.get(state,state)
    if not org_grants.finish(db,now,row["claim"],outcome,spent_micros=spent,receipt=receipt):
        return
    work=answer=None
    # A lease expiry may already have notified the requester. Reconcile the
    # receipt on that same notice without waking them a second time.
    notice=row["notice"]
    title=f"Service request #{row['id']}"
    if state=="succeeded":
        # Work is visible in the sector gallery. Only the proof belongs there.
        proof=f"Verified {row['connection']} · {row['operation']}. Receipt {receipt}."
        proof+=f" Cost {spent} USD micros." if spent is not None else " Cost unconfirmed."
        who=store.member(db,row["actor"])
        spec=org_work.prepare(dict(kind="brief",title=title,body=proof,code="",revision_of=0),None)
        work=org_work.save(db,now,who,spec,[])
        if row["question"]:
            body=proof+"\n"+response
            answer=store.event(db,now,row["actor"],"owner",title,body,reply_to=row["question"])
            org_chat.answer(db,row["actor"],answer,[dict(id=row["question"],body=body)])
    if notice is None and state in ("succeeded","failed","unknown","held") and db.execute(
            "SELECT 1 FROM org_members WHERE id=? AND active",(row["actor"],)).fetchone():
        notice=store.event(db,now,"studio","service",title,
            {"succeeded":"Verified. See your private service receipt.","failed":"The request failed.",
             "unknown":"Unconfirmed. Check before any further action. Do not repeat.",
             "held":"Held before dispatch."}[state],peer=row["actor"],notify=True)
    db.execute("""UPDATE org_service_requests SET state=?,updated=?,plan='',receipt=?,response=?,
        work=?,report=?,notice=? WHERE id=?""",(state,now,receipt,response,work,answer,notice,row["id"]))
