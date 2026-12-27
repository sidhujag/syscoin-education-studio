"""Encrypted, single-claim private WebRTC setup across Studio processes.

Only the setup packets cross this mailbox. The normal call ledger owns the
ticket, grant and accounting. No database connection waits on a peer.
"""
import asyncio
from contextlib import contextmanager, suppress
import re
from secrets import token_bytes, token_hex
import time
from types import SimpleNamespace

from . import agent_arrival as wire, cloud_operator_live as live, cloud_updates, org_arrivals, org_store
from .agent_store import digest
from .client_live import _decode, _encode, _UNAVAILABLE


_WAIT = 5
_CALL = 20


def _ticket(service, ticket):
    return digest(["ring",service.swarm.db_path.record_namespace,ticket])


def _target(service, link):
    return digest(["voice",service.swarm.db_path.record_namespace,service.config.deployment,
                   *(link[k] for k in ("workspace","member","id","reference","identity","public_key"))])


def _opening(identity):
    """Reconstruct the exact authorized inbox without accepting a remote destination."""
    from . import cloud_voice
    service = identity.service
    revision = service.vault.metadata()["revision"]
    with org_store.database(service.swarm.db_path) as db:
        call, who = cloud_voice.current(db,service,identity.ticket,int(time.time()),
                                        revision=revision,status="opening")
        if (identity.channel!="Studio call" or identity.route!="worker-stream" or call["room"]
                or call["remote"]!="pending" or live.binding(db,call,who,service)!=identity):
            raise ValueError()
        row = db.execute("""SELECT id,member,reference,identity,public_key FROM org_arrivals
                         WHERE id=%s AND member=%s""",(identity.pin[0],identity.actor)).fetchone()
        link = dict(row,workspace=wire._public(org_arrivals._signer(db)))
        return _target(service,link), call["expires"]


def _packet(service, key, purpose, *, seal=None, data=None):
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    from .cloud_vault import _material
    ticket, target, attempt = key
    secret = HKDF(algorithm=hashes.SHA256(), length=32, salt=bytes.fromhex(attempt),
                  info=b"studio/private-webrtc/v1").derive(_material(service.config.encryption))
    aad = (ticket + target + purpose).encode("ascii")
    if seal is not None:
        nonce = token_bytes(12)
        return nonce + AESGCM(secret).encrypt(nonce,_encode(seal),aad)
    return _decode(AESGCM(secret).decrypt(data[:12],data[12:],aad))


@contextmanager
def _db(service, *, install=False):
    with service.pool.connection() as pg:
        pg.execute("SET LOCAL statement_timeout = '2s'")
        if install:
            if pg.execute("SELECT to_regclass('studio_live_ring')").fetchone()[0] is None:
                pg.execute("SELECT pg_advisory_xact_lock(hashtext(current_schema()),hashtext('studio_live_ring'))")
                pg.execute("""CREATE TABLE IF NOT EXISTS studio_live_ring(
                    ticket text PRIMARY KEY, target text, attempt text, state text NOT NULL,
                    deadline timestamptz, purge timestamptz NOT NULL, packet bytea)""")
            pg.execute("DELETE FROM studio_live_ring WHERE purge<=clock_timestamp()")
            pg.execute("""UPDATE studio_live_ring SET packet=NULL
                          WHERE packet IS NOT NULL AND deadline<=clock_timestamp()""")
        yield pg


def _hint(pg, service, target):
    cloud_updates.publish(pg,service.swarm.db_path.record_namespace,"",{"ring:"+target:"all"})


def _submit(service, key, until, packet):
    with _db(service, install=True) as pg:
        saved = pg.execute("""INSERT INTO studio_live_ring VALUES(%s,%s,%s,'waiting',
            least(clock_timestamp()+%s*interval '1 second',to_timestamp(%s)),to_timestamp(%s),%s)
            ON CONFLICT(ticket) DO NOTHING""", (*key,_WAIT,until,until,packet)).rowcount
        if saved:
            _hint(pg,service,key[1])
        return saved


def _claim(service, target, first):
    with _db(service, install=first) as pg:
        row = pg.execute("""SELECT ticket,attempt,packet FROM studio_live_ring WHERE target=%s
            AND state='waiting' AND deadline>clock_timestamp()
            ORDER BY deadline LIMIT 1 FOR UPDATE SKIP LOCKED""",(target,)).fetchone()
        if row:
            ticket, attempt, packet = row
            if pg.execute("""UPDATE studio_live_ring SET state='claimed',packet=NULL,
                    deadline=least(clock_timestamp()+%s*interval '1 second', purge)
                    WHERE ticket=%s AND deadline>clock_timestamp()""",(_CALL,ticket)).rowcount:
                return (ticket,target,attempt), packet


def _active(service, key):
    with _db(service) as pg:
        return bool(pg.execute("""SELECT 1 FROM studio_live_ring WHERE ticket=%s AND target=%s
            AND attempt=%s AND state='claimed' AND deadline>clock_timestamp()""",key).fetchone())


def _finish(service, key, result):
    packet = _packet(service,key,"answer",seal=result)
    with _db(service) as pg:
        if pg.execute("""UPDATE studio_live_ring SET state='answered',packet=%s WHERE ticket=%s
                AND target=%s AND attempt=%s AND state='claimed' AND deadline>clock_timestamp()""",
                (packet,*key)).rowcount:
            _hint(pg,service,key[2])


def _take(service, key, *, abort=False):
    """Atomically retire or observe a claim. Only an unclaimed timeout proves no send."""
    with _db(service) as pg:
        row = pg.execute("""SELECT state,packet,extract(epoch FROM deadline-clock_timestamp())
            FROM studio_live_ring WHERE ticket=%s AND target=%s AND attempt=%s FOR UPDATE""",key).fetchone()
        if not row:
            raise RuntimeError(_UNAVAILABLE)
        state, packet, left = row
        if not abort and left>0 and state in ("waiting","claimed"):
            return float(left), None
        # Keep only the replay marker until this call could no longer open.
        pg.execute("""UPDATE studio_live_ring SET state='closed',packet=NULL,target=NULL,
                      attempt=NULL,deadline=NULL WHERE ticket=%s""",(key[0],))
        if state=="claimed":
            _hint(pg,service,key[1])
    if state=="waiting":
        return 0, dict(type="refused")
    if state=="answered" and packet and left>0 and not abort:
        return 0, _packet(service,key,"answer",data=packet)
    return 0, dict(type="unknown")


def _result(reply):
    if reply=={"type":"refused"}:
        raise live.Refused(_UNAVAILABLE)
    sid, sdp, sources = reply.get("id"), reply.get("sdp"), reply.get("sources")
    if (reply.get("type")!="private" or not isinstance(sid,str) or not sid.strip()
            or not isinstance(sdp,str) or not sdp.startswith("v=0")
            or sources is not None and (not isinstance(sources,dict) or not 1<=len(sources)<=7
                or not all(re.fullmatch(r"[1-9][0-9]{0,18}",k) and wire._hex(v,64)
                           for k,v in sources.items()))):
        raise RuntimeError(_UNAVAILABLE)
    return SimpleNamespace(transport=SimpleNamespace(type="webrtc",sdp=sdp),
                           session=SimpleNamespace(id=sid),owner_sources=sources)


async def request(identity, profile, sdp, *, worker_turn=None):
    service = identity.service
    attempted = False
    try:
        target, until = await asyncio.to_thread(_opening,identity)
        key = _ticket(service,identity.ticket), target, token_hex(24)
        data=dict(type="private",ticket=identity.ticket,actor=identity.actor,pin=identity.pin,profile=profile,sdp=sdp)
        if worker_turn is not None:
            data["turn"]=worker_turn
        packet = _packet(service,key,"offer",seal=data)
        async with cloud_updates.listen(service,"ring:"+key[2]) as updates:
            attempted = True
            submit = asyncio.create_task(asyncio.to_thread(_submit,service,key,until,packet))
            try:
                if not await asyncio.shield(submit):
                    raise RuntimeError(_UNAVAILABLE)
                delay = _WAIT
                while delay:
                    with suppress(TimeoutError):
                        await asyncio.wait_for(updates.get(),delay)
                    delay, reply = await asyncio.to_thread(_take,service,key)
            except BaseException:
                # A cancelled thread can still commit. Wait for that exact insert
                # before revoking it, never an overlapping caller's attempt.
                with suppress(Exception):
                    await submit
                with suppress(Exception):
                    await asyncio.to_thread(_take,service,key,abort=True)
                raise
        result = _result(reply)
        if await asyncio.to_thread(_opening,identity)!=(target,until):
            raise RuntimeError(_UNAVAILABLE)
        return result
    except live.Refused:
        raise
    except Exception:
        if not attempted:
            raise live.Refused(_UNAVAILABLE) from None
        raise RuntimeError(_UNAVAILABLE) from None


async def _serve(service, updates, serve, key, packet):
    try:
        data = _packet(service,key,"offer",data=packet)
        identity = live.Binding(service,data["ticket"],data["actor"],"Studio call","worker-stream",tuple(data["pin"]))
        if (data["type"]!="private" or _ticket(service,identity.ticket)!=key[0]
                or not isinstance(data["profile"],dict) or not isinstance(data["sdp"],str)
                or not data["sdp"].startswith("v=0") or (await asyncio.to_thread(_opening,identity))[0]!=key[1]
                or not await asyncio.to_thread(_active,service,key)):
            raise ValueError()
    except Exception:
        raise live.Refused(_UNAVAILABLE) from None

    async def cancelled():
        while True:
            await updates.get()
            if not await asyncio.to_thread(_active,service,key):
                return

    options={"worker_turn":data["turn"]} if "turn" in data else {}
    call = asyncio.create_task(serve(identity,data["profile"],data["sdp"],**options))
    stop = asyncio.create_task(cancelled())
    try:
        done, _ = await asyncio.wait((call,stop),timeout=_CALL,return_when=asyncio.FIRST_COMPLETED)
        if stop in done or not done:
            raise RuntimeError(_UNAVAILABLE)
        reply = call.result()
        if reply.transport.type!="webrtc":
            raise RuntimeError(_UNAVAILABLE)
        result = dict(type="private",id=reply.session.id,sdp=reply.transport.sdp,
                      sources=getattr(reply,"owner_sources",None))
        _result(result)
        _encode(result)
        return result
    finally:
        call.cancel()
        stop.cancel()
        await asyncio.gather(call,stop,return_exceptions=True)


async def listen(service, link, serve, *, stop_after=None):
    """Wait on this verified placement, including a first check after subscription."""
    from .cloud_vault import _material
    try:
        if ("voice" not in link.get("capabilities",()) or not service.config.deployment
                or not service.swarm.db_path.record_namespace):
            raise ValueError()
        _material(service.config.encryption)
        target = _target(service,link)
    except Exception:
        raise ValueError(_UNAVAILABLE) from None
    try:
        async with cloud_updates.listen(service,"ring:"+target) as updates:
            first = True
            while True:
                job = await asyncio.to_thread(_claim,service,target,first)
                first = False
                if not job:
                    await updates.get()
                    continue
                key, packet = job
                result = dict(type="unknown")
                try:
                    result = await _serve(service,updates,serve,key,packet)
                except live.Refused:
                    result = dict(type="refused")
                except Exception:
                    pass
                finally:
                    await asyncio.to_thread(_finish,service,key,result)
                if stop_after and stop_after():
                    return
    except Exception:
        raise ConnectionError(_UNAVAILABLE) from None
