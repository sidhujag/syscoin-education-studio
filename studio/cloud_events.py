"""OpenAI notifications only accelerate authorized observations of known IDs.

No provider API calls, credentials, results, tool arguments or URLs are accepted
from the delivery. The ordinary dispatcher owns retrieval and reconciliation.
"""
from hashlib import sha256
import base64
import json
import os
import re
import time

from . import cloud_sponsor, org_capacity, org_runtime, org_sessions, org_store as store

SESSION = "session"
RESPONSE = "response"
_TYPES = {
    **{"agent.session."+kind:SESSION for kind in ("created","in_progress","action_required","idle","failed")},
    **{"response."+kind:RESPONSE for kind in ("completed","failed","incomplete","cancelled")},
}
_ID = re.compile(r"[A-Za-z0-9_-]{1,196}")
_KEEP = 73*3600


def _secrets():
    from .cloud_vault import SLOTS
    configured={}
    for slot in SLOTS:
        suffix="" if slot=="openai" else "_"+slot.upper()
        value=os.environ.get("OPENAI_WEBHOOK_SECRET"+suffix,"")
        if (not 16<=len(value)<=512 or not value.isascii() or not value.isprintable()
                or " " in value or value.startswith("sk-")):
            continue
        if value.startswith("whsec_"):
            try:
                if not base64.b64decode(value[6:],validate=True):
                    continue
            except ValueError:
                continue
        configured[slot]=value
    return configured


def _slot(routes, sector):
    sector=cloud_sponsor.funding_sector(sector)
    if not sector or (sector!="studio" and sector not in routes):
        return
    if sector!="studio" and routes[sector].get("configured"):
        return sector
    return "openai" if routes.get("openai",{}).get("configured") else None


def route(vault, sector):
    """Only slow polling on the specific key route with a signing secret."""
    configured=_secrets()
    if not configured:
        return vault.metadata()["revision"],False
    routes=vault.routes()
    return routes["openai"]["revision"],_slot(routes,sector) in configured


def _installed(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='org_provider_wait'").fetchone())


def _install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_provider_wait(
        kind TEXT, local_id INTEGER, due INTEGER, pending INTEGER NOT NULL,
        PRIMARY KEY(kind,local_id)) WITHOUT ROWID""")
    db.execute("""CREATE TABLE IF NOT EXISTS org_provider_receipts(
        delivery BLOB PRIMARY KEY, event BLOB UNIQUE NOT NULL, received INTEGER NOT NULL) WITHOUT ROWID""")
    db.execute("CREATE INDEX IF NOT EXISTS org_provider_received ON org_provider_receipts(received)")


def status(db):
    routes=sorted(_secrets())
    last=db.execute("SELECT max(received) FROM org_provider_receipts").fetchone()[0] if _installed(db) else None
    return dict(configured_routes=routes, last_matched=last, polling=True)


def _verify(raw, headers, secrets):
    from openai import OpenAI, DefaultHttpxClient, InvalidWebhookSignatureError
    matched=set()
    # Signature verification is local. No model key or vault access is needed.
    with OpenAI(api_key="verification-only", webhook_secret="explicit-secret-required",
                base_url="https://api.openai.com/v1", max_retries=0,
                http_client=DefaultHttpxClient(trust_env=False,follow_redirects=False)) as client:
        for slot,secret in secrets.items():
            try:
                client.webhooks.verify_signature(raw,headers,secret=secret)
            except (InvalidWebhookSignatureError, ValueError, TypeError):
                continue
            matched.add(slot)
    return matched


def _match(db, kind, remote, now, swarm):
    """No inference from a creation event. An unknown POST retains its existing recovery path."""
    if kind==SESSION:
        policy=org_sessions.policy(db)
        if not policy or not policy["daily"]:
            return
        row=db.execute("""SELECT * FROM org_sessions
            WHERE session=? AND state='running' AND cancel=0 AND revision=? AND started>0""",
            (remote,policy["revision"])).fetchone()
        if row and org_sessions.valid(db,row,now,swarm):
            return row["id"],row["sector"],row["token"],row["due"],policy["key_revision"]
    else:
        from . import cloud_background
        if not cloud_background.installed(db):
            return
        row=db.execute("""SELECT * FROM org_response_steps
            WHERE remote=? AND status='poll'""",(remote,)).fetchone()
        if row and cloud_background._live(db,row,now):
            return row["turn"],"engineering",row["token"],row["due"],row["route_revision"]


def _accept(service, kind, remote, event, delivery, matched, now):
    with store.database(service.swarm.db_path,write=True) as db:
        target=_match(db,kind,remote,now,service.swarm)
        if not target or not org_runtime.api_authorized(db,service.swarm):
            return
        key,sector,token,due,revision=target
        routes=service.vault.routes()
        slot=_slot(routes,sector)
        if slot not in matched or routes[slot]["revision"]!=revision:
            return
        _install(db)
        db.execute("DELETE FROM org_provider_receipts WHERE received<?",(now-_KEEP,))
        def digest(value):
            return sha256((slot+"|"+value).encode()).digest()
        if not db.execute("INSERT OR IGNORE INTO org_provider_receipts VALUES(?,?,?)",
                          (digest(delivery),digest(event),now)).rowcount:
            return
        if token:
            # The lease remains intact. A successful observation may still
            # report 'running' if the state changed after its GET began.
            db.execute("INSERT OR REPLACE INTO org_provider_wait VALUES(?,?,NULL,1)",(kind,key))
            return
        # Accelerate only a deliberate routine sleep, never Retry-After,
        # cancellation, transport backoff, an active lease or a create.
        if org_capacity.status(db,now,service.swarm.org_parallelism)["retry_at"]:
            return
        if kind==RESPONSE and due<=now:
            # A just-bound response starts out due without a prior poll.
            # Hint the dispatcher without moving that deadline.
            db.execute("INSERT OR REPLACE INTO org_provider_wait VALUES(?,?,?,1)",(kind,key,due))
            return
        if not db.execute("""UPDATE org_provider_wait SET pending=1,due=min(due,?)
                WHERE kind=? AND local_id=? AND due=? AND pending=0""",(now,kind,key,due)).rowcount:
            return
        if kind==SESSION:
            db.execute("UPDATE org_sessions SET due=min(due,?) WHERE id=?",(now,key))
        else:
            db.execute("UPDATE org_response_steps SET due=min(due,?) WHERE turn=?",(now,key))


def _receive(get_service, host, headers, raw, secrets):
    from .cloud import _unique, _invalid
    matched=_verify(raw,headers,secrets)
    if not matched:
        return 400
    try:
        event=json.loads(raw.decode("utf-8"),object_pairs_hook=_unique,parse_constant=_invalid)
        kind=_TYPES.get(event["type"])
        if not kind:
            return 200
        remote=event["data"]["id"]
        now=int(time.time())
        if (event.get("object")!="event" or type(event["created_at"]) is not int or
                not now-_KEEP<=event["created_at"]<=now+300 or not _ID.fullmatch(event["id"])
                or not _ID.fullmatch(remote)):
            return 400
    except (ValueError,KeyError,TypeError,AttributeError,RecursionError):
        return 400
    service=get_service()
    if "https://"+host.lower() not in (service.config.origin,service.config.alias):
        return 403
    _accept(service,kind,remote,event["id"],headers["webhook-id"],matched,now)
    return 200


async def endpoint(request, get_service):
    """Separate from browser operations. Acknowledge only after the writer commits."""
    from starlette.concurrency import run_in_threadpool
    from .cloud import response
    secrets=_secrets()
    if not secrets:
        return response({"ok":False},404)
    h=request.headers
    required=("webhook-id","webhook-timestamp","webhook-signature")
    if (request.method!="POST" or list(request.query_params.multi_items())!=[("op","openai-events")]
            or any(k in h for k in ("cookie","authorization","origin","x-studio-request"))
            or any(len(h.getlist(k))!=1 for k in (*required,"host","content-type"))
            or not _ID.fullmatch(h["webhook-id"]) or not re.fullmatch(r"[0-9]{1,16}",h["webhook-timestamp"])
            or len(h["webhook-signature"])>1024):
        return response({"ok":False},400)
    if (h.getlist("content-encoding") not in ([],["identity"])
            or h["content-type"].split(";")[0].strip().lower()!="application/json"):
        return response({"ok":False},415)
    raw=bytearray()
    async for part in request.stream():
        if len(raw)+len(part)>32768:
            return response({"ok":False},413)
        raw.extend(part)
    try:
        code=await run_in_threadpool(_receive,get_service,h["host"],{k:h[k] for k in required},bytes(raw),secrets)
    except Exception:
        # Never log request contents, credentials or provider errors.
        code=503
    return response({"ok":code==200},code)


def ready(db, now):
    """At most one already-known wake per dispatcher per scheduling pass."""
    if not _installed(db):
        return {}
    due={}
    for kind,key in db.execute("""SELECT kind,local_id FROM org_provider_wait
                               WHERE pending=1 AND due<=? ORDER BY due,local_id""",(now,)):
        due.setdefault(kind,key)
    return due


def claim(db, kind, key):
    if _installed(db):
        db.execute("DELETE FROM org_provider_wait WHERE kind=? AND local_id=?",(kind,key))


def poll(db, kind, key, now, delay, started, deadline, active):
    """Mark only successful, unconstrained, nonterminal polls as interruptible."""
    if not active:
        # Retain fast discovery for new work and back off for long tasks.
        interval=30 if now-started>=300 else 10 if now-started>=60 else delay
        return min(deadline,now+max(delay,interval))
    _install(db)
    pending=db.execute("SELECT pending FROM org_provider_wait WHERE kind=? AND local_id=?",
                       (kind,key)).fetchone()
    wake=bool(pending and pending[0])
    due=now if wake else min(deadline,now+max(delay,30 if now-started>=5 else delay))
    db.execute("INSERT OR REPLACE INTO org_provider_wait VALUES(?,?,?,?)",(kind,key,due,int(wake)))
    return due
