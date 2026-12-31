"""Owner-only, bounded short-lived TURN REST grants, not a provider payer."""
from base64 import b64encode
from hashlib import sha256
import hmac
import json
import os
import re
import time

from . import client_turn, client_live, org_store as store, org_voice_access, org_peer_access
from .agent_store import digest, encode

_WINDOW=90
_ALLOCATION=300
_LIMIT=4
_ERROR="Check the approved private-call media relay."


def _settings():
    data=json.loads(os.getenv("STUDIO_TURN","{}"))
    if not isinstance(data,dict) or set(data)!={"urls","ip","first","last","secret"} or not (
            isinstance(data["secret"],str) and re.fullmatch(r"[a-f0-9]{64}",data["secret"])):
        raise ValueError(_ERROR)
    return client_turn.Relay.read({k:data[k] for k in ("urls","ip","first","last")}),data["secret"]


def available():
    try:
        _settings()
        return True
    except (ValueError,TypeError,KeyError):
        return False


def _ticket(ticket):
    if not isinstance(ticket,str) or not re.fullmatch(r"[A-Za-z0-9_-]{20,96}",ticket):
        raise ValueError(_ERROR)
    return ticket


def _terms(db,service,actor,ticket,relay,session_end,session_scope):
    from . import cloud_voice, org_appearance
    store.member(db,actor)
    org_appearance.require_renderer(db,actor)
    media=org_appearance.persona(db,actor)
    pin=org_voice_access._grant(db,actor,service.config.deployment)
    funding=org_voice_access.funding(db,actor,service)
    cloud_voice._worker_media(db,actor,service,funding,pin)
    if not pin or funding!="operator" or not org_voice_access.worker(
            db,actor,service.config.deployment):
        raise ValueError(_ERROR)
    return digest([service.config.deployment,actor,ticket,pin,(client_live.media_id(media) if media else "audio"),relay.public(),session_end,session_scope])


def install(db):
    db.execute("""CREATE TABLE IF NOT EXISTS org_turn_preparation(
        ticket TEXT PRIMARY KEY,actor TEXT NOT NULL,terms TEXT NOT NULL,
        issued BIGINT NOT NULL,expires BIGINT NOT NULL,credential_end BIGINT NOT NULL,
        used INTEGER NOT NULL DEFAULT 0)""")


def _proof(secret,row):
    return hmac.new(secret.encode(),encode(["studio-turn-proof/v1",row["ticket"],row["terms"],
        row["issued"],row["expires"],row["credential_end"]]).encode(),sha256).hexdigest()


def _quota(secret,workspace,actor,leg):
    # Coturn strips the timestamp before applying its per-user allocation
    # quota. Keep a stable opaque actor bucket across tickets and
    # owner sessions; existing authenticated allocations may outlive expiry.
    return hmac.new(secret.encode(),encode(["studio-turn-quota/v1",workspace,actor,leg]).encode(),
                    sha256).hexdigest()[:32]


def _ice(relay,secret,row,workspace,leg):
    username=str(row["credential_end"])+":studio:"+_quota(secret,workspace,row["actor"],leg)
    password=b64encode(hmac.new(secret.encode(),username.encode(),"sha1").digest()).decode()
    return dict(urls=relay.public()["urls"],username=username,credential=password)


def _reply(relay,secret,row,workspace):
    # Coturn REST authentication: HMAC-SHA1 over an expiring username.
    # No issuer secret, agent credential or provider data in the reply.
    proof=_proof(secret,row)
    return dict(relay=relay.public(),ice=_ice(relay,secret,row,workspace,"browser"),
                proof=proof,expires=row["expires"],voice_transport="worker_relay")


def _session(session_end,session_scope):
    if type(session_end) is not int or not isinstance(session_scope,str) or not re.fullmatch(
            r"[a-f0-9]{64}",session_scope):
        raise ValueError(_ERROR)


def prepare(service,data,*,session_end,session_scope):
    if set(data)!={"action","ticket","member"}:
        raise ValueError(_ERROR)
    _session(session_end,session_scope)
    ticket,actor=_ticket(data["ticket"]),data["member"]
    now=int(time.time())
    if session_end-now<90:
        raise ValueError(_ERROR)
    relay,secret=_settings()
    with store.database(service.swarm.db_path,write=True) as db:
        terms=_terms(db,service,actor,ticket,relay,session_end,session_scope)
        from . import agent_arrival as wire, org_arrivals
        workspace=wire._public(org_arrivals._signer(db))
        # Retain grants through the bearer credential lifetime, not merely
        # its shorter admission proof, to bound outstanding allocations.
        db.execute("DELETE FROM org_turn_preparation WHERE credential_end<=%s",(now,))
        from . import cloud_voice
        # Match the existing reserve() reclamation conditions without
        # mutating an old call merely by asking for transport credentials.
        if org_peer_access.installed(db,"org_calls") and db.execute("""SELECT 1 FROM org_calls
                WHERE ticket=%s OR (actor=%s AND status IN ('opening','live') AND NOT
                ((channel='Meet' AND expires<=%s) OR (channel='Studio call' AND
                 (expires<=%s OR coalesce(last_ping,start)<%s))))""",
                (ticket,actor,now-cloud_voice.FINAL_RECEIPT_GRACE,now,now-120)).fetchone():
            raise store.Conflict(_ERROR)
        row=db.execute("SELECT * FROM org_turn_preparation WHERE ticket=%s",(ticket,)).fetchone()
        if row:
            if row["terms"]!=terms or row["used"] or row["expires"]<=now:
                raise store.Conflict(_ERROR)
            return _reply(relay,secret,row,workspace)
        if db.execute("SELECT count(*) FROM org_turn_preparation WHERE actor=%s",(actor,)).fetchone()[0]>=_LIMIT:
            raise store.Conflict("Wait briefly before preparing another call.")
        expiry=min(now+_ALLOCATION,session_end-30)
        db.execute("INSERT INTO org_turn_preparation(ticket,actor,terms,issued,expires,credential_end) VALUES(%s,%s,%s,%s,%s,%s)",
                   (ticket,actor,terms,now,min(now+_WINDOW,expiry),expiry))
        return _reply(relay,secret,db.execute("SELECT * FROM org_turn_preparation WHERE ticket=%s",(ticket,)).fetchone(),workspace)


def validate(service,data,*,session_end,session_scope):
    relay,_=_settings()
    if not isinstance(data.get("relay"),str) or not re.fullmatch(r"[a-f0-9]{64}",data["relay"]):
        raise ValueError(_ERROR)
    _session(session_end,session_scope)
    clean,_=client_turn.sanitize(data["sdp"],relay,strip=False)
    return relay,clean


def retire(db,ticket):
    """Close admission once. Keep the grant counted until its credential expires."""
    return db.execute("UPDATE org_turn_preparation SET used=1 WHERE ticket=%s AND used=0",(ticket,)).rowcount==1


def consume(db,service,actor,ticket,proof,session_end,session_scope,relay):
    configured,secret=_settings()
    if relay!=configured or not org_peer_access.installed(db,"org_turn_preparation"):
        raise ValueError(_ERROR)
    now=int(time.time())
    terms=_terms(db,service,actor,ticket,relay,session_end,session_scope)
    row=db.execute("SELECT * FROM org_turn_preparation WHERE ticket=%s",(ticket,)).fetchone()
    if not row or row["used"] or row["actor"]!=actor or row["terms"]!=terms or now>=row["expires"] or not (
            hmac.compare_digest(proof,_proof(secret,row))):
        raise ValueError(_ERROR)
    if not retire(db,ticket):
        raise store.Conflict(_ERROR)
    # Credential expiry forbids *new* allocations; existing authenticated
    # TURN allocations refresh independently. The call itself keeps the
    # original owner/session horizon, never a longer one.
    return min(session_end-30,now+client_live.LENGTH)



def worker_grant(service,actor,ticket,proof,session_end,session_scope,relay):
    """Issue the other transport leg only for this consumed, current opening.

    This is an ephemeral ring payload, never a provider credential or a
    separately callable grant endpoint. The exact signed call packet binds it
    to its authorized worker. No bearer is stored alongside the preparation.
    """
    from . import cloud_voice, agent_arrival as wire, org_arrivals
    configured,secret=_settings()
    _session(session_end,session_scope)
    if relay!=configured:
        raise ValueError(_ERROR)
    revision=service.vault.metadata()["revision"]
    with store.database(service.swarm.db_path) as db:
        now=int(time.time())
        call,_=cloud_voice.current(db,service,ticket,now,revision=revision,status="opening")
        if call["actor"]!=actor or call["channel"]!="Studio call" or call["remote"]:
            raise ValueError(_ERROR)
        terms=_terms(db,service,actor,ticket,relay,session_end,session_scope)
        row=db.execute("SELECT * FROM org_turn_preparation WHERE ticket=%s",(ticket,)).fetchone()
        if not row or not row["used"] or row["actor"]!=actor or row["terms"]!=terms or now>=row["credential_end"] or not (
                hmac.compare_digest(proof,_proof(secret,row))):
            raise ValueError(_ERROR)
        workspace=wire._public(org_arrivals._signer(db))
        return dict(ticket=ticket,relay=relay.public(),ice=_ice(relay,secret,row,workspace,"worker"),
                    expires=row["credential_end"])
