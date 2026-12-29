"""Use an operator's Live connection without accepting a provider key.

Only an operator-configured host can be called. Its SSH key runs one fixed
command, with no shell, port forwards or login session. The operator challenges
each opening and authenticates the workspace, ticket and exact first packet
before any account is selected. A reconnect never starts another session.
"""
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from functools import lru_cache
import json
import os
import re
import time
from types import SimpleNamespace

from . import agent_arrival as wire, cloud_ssh, org_arrivals, org_peer_access, org_store, org_voice_access
from .agent_store import digest
from .client_live import (BACKGROUND, BACKGROUND_CHECKS, DISPATCH, LABEL, MAX_FRAME, RECALL,
                          _UNAVAILABLE, _decode, _encode)

COMMAND = "studio-live"
WORKER = "worker-stream"


@dataclass(frozen=True, repr=False)
class Binding:
    service: object = field(compare=False)
    ticket: str
    actor: str
    channel: str
    route: str
    pin: tuple
    address: str | None = None


@lru_cache(maxsize=1)
def _settings(raw):
    """Validate explicit settings, without DNS, account access or network calls."""
    try:
        if not raw or len(raw) > 20000:
            raise ValueError()
        config = json.loads(raw)
        if (not isinstance(config,dict) or set(config) != {"host","username","host_key","private","operator"}
                or not all(isinstance(v,str) for v in config.values())
                or not re.fullmatch(r"[a-f0-9]{64}",config["operator"])):
            raise ValueError()
        host = cloud_ssh.address(config["host"])
        user = config["username"]
        cloud_ssh.validate_options(user,"",False)
        ssh = cloud_ssh._library()
        pin = ssh.import_public_key(config["host_key"])
        key = ssh.import_private_key(config["private"])
        if key.get_algorithm() != "ssh-ed25519" or pin.get_algorithm() not in cloud_ssh._ALGORITHMS:
            raise ValueError()
        return (config["operator"], digest([config["operator"],host,user,pin.get_fingerprint(),
                                            key.get_fingerprint()]), host, user, pin, key)
    except Exception:
        raise ValueError(_UNAVAILABLE) from None


def operator():
    config = os.getenv("STUDIO_LIVE_OPERATOR")
    return _settings(config)[0] if config else ""


def route():
    config = os.getenv("STUDIO_LIVE_OPERATOR")
    try:
        return _settings(config)[1] if config else ""
    except ValueError:
        # Malformed operator settings can never select a vault fallback.
        return "unavailable"


def available(db, applicant, service):
    return bool(route() not in ("","unavailable") and applicant and not applicant["sponsor"]
                and applicant["state"] == "placed" and applicant["public_key"] and applicant["identity"])


def binding(db, call, who, service, *, address=None):
    pin = org_voice_access.pinned(db,call)
    if not pin or not org_voice_access.current(db,call,service.config.deployment):
        raise org_store.Conflict(_UNAVAILABLE)
    applicant = db.execute("SELECT * FROM org_arrivals WHERE id=%s AND member=%s", (pin[0],who["id"])).fetchone()
    outbound = (call["channel"] == "Studio call" and applicant
                and org_voice_access.worker(db, who["id"], service.config.deployment))
    if not outbound and (call["channel"]=="Studio call" or not available(db,applicant,service)):
        raise org_store.Conflict(_UNAVAILABLE)
    return Binding(service,call["ticket"],who["id"],call["channel"],WORKER if outbound else route(),pin,address)


def receipt(db, applicant, ticket, *, observer=False, deployment=None):
    """An original signer can settle usage, never obtain history or resume a call."""
    if (not isinstance(ticket,str) or not re.fullmatch(r"[a-zA-Z0-9_-]{20,96}",ticket)
            or not org_peer_access.installed(db,"org_operator_voice_calls")):
        raise ValueError(_UNAVAILABLE)
    row = db.execute("""SELECT c.id,c.actor,c.deployment,c.channel,c.status,c.remote,c.live_seconds,
            c.usage_final,c.expires,g.applicant AS grant_applicant,g.revision AS grant_revision
        FROM org_calls c JOIN org_voice_call_grants g ON c.id=g.call
        JOIN org_operator_voice_calls o ON o.call=g.call
        WHERE c.ticket=%s AND g.applicant=%s""", (ticket, applicant["id"])).fetchone()
    if row is None:
        raise ValueError(_UNAVAILABLE)
    status,remote,seconds,terminal,expires,channel=(row[k] for k in
        ("status","remote","live_seconds","usage_final","expires","channel"))
    opened = status in ("opening","live") and int(time.time()) < expires
    known = bool(remote and remote != "pending")
    final = (known and seconds is not None and
             (bool(terminal) if channel == "Meet" else status == "ended"))
    result=dict(state="open" if opened else "ended" if known else "unknown",
                seconds=seconds,final=bool(final))
    if observer:
        pin = row["grant_applicant"], row["grant_revision"]
        result["authorized"]=bool(org_voice_access.connected_call(db, row, deployment, pin))
    return result


def source_receipt(db,service,applicant,now,data):
    """One coherent signed workspace snapshot for voice and every selected source."""
    from . import agent_messages, client_live, cloud_apps, org_arrival_mail, org_agent_chat
    if applicant["sponsor"]:
        raise ValueError("Use the original independent worker.")
    checks=client_live.source_checks(data["sources"])
    ticket=data["ticket"]
    def observer():
        return receipt(db,applicant,ticket,observer=True,deployment=service.config.deployment)
    result=observer()
    empty=dict(events={},authored={},native=[])
    if result["state"]!="open" or not result["authorized"]:
        return dict(result,sources=empty)
    ids=checks["events"]
    if checks.get("ambient") and ids:
        # Explicit sends are reserved when the originating DM or reply is
        # saved. A pending, partial or unconfirmed send still owns this visit.
        from . import org_meet_chat
        if org_meet_chat._installed(db):
            routed={row[0] for row in db.execute("""SELECT c.message FROM org_meet_chat c
                JOIN org_calls v ON v.id=c.call WHERE v.ticket=%s AND v.actor=%s
                AND c.message=ANY(%s::bigint[])""",(ticket,applicant["member"],ids))}
            ids=[key for key in ids if key not in routed]
    events={}
    if ids:
        try:
            events=org_arrival_mail.handle(db,now,applicant,"events",dict(ids=ids))["stamps"]
        except (ValueError,PermissionError):
            pass
    authored={}
    if checks["authored"]:
        scope=(wire._public(org_arrivals._signer(db)),applicant["reference"],applicant["member"])
    for key,parent,checksum in checks["authored"]:
        if key not in ids:
            continue
        try:
            if parent=="chat-post":
                reply=org_agent_chat.exchange(db,now,applicant,dict(action="receipt",operation=checksum))
                confirmed=(reply.get("receipt") or {}).get("event_id")
            else:
                reply=org_arrival_mail.handle(db,now,applicant,"poll",dict(receipt=parent,checksum=checksum))
                confirmed=reply.get("event")
            original=reply.get("observation")
            if (confirmed==key and isinstance(original,dict) and original.get("id")==key
                    and original.get("sender")==scope[2] and (parent=="chat-post" or original.get("reply_to")==parent)):
                authored[str(key)]=agent_messages.event_body_stamp(scope,original)
        except (ValueError,PermissionError,KeyError,TypeError):
            continue
    native=cloud_apps.current_native_sources(db,now,service,applicant,checks["native"])
    # The already locked snapshot also fences concurrent source/voice edits.
    # Recheck the existing final wall-clock voice expiry, no separate RPC.
    result=observer()
    return dict(result,sources=dict(events=events,authored=authored,native=native)
                if result["state"]=="open" and result["authorized"] else empty)


def _witness(db, now, actor, ids):
    """Attest only to current, exact owner sources for the member on this call."""
    from . import agent_history, agent_memory, org_agent_history, org_spoken
    if (not isinstance(ids, list) or len(ids) >= agent_history.MAX_REFERENCES
            or db.execute("""SELECT 1 FROM org_turns WHERE member_id=%s AND deadline>%s
               AND status IN ('preparing','working')""", (actor,now)).fetchone()):
        raise ValueError(_UNAVAILABLE)
    page = org_agent_history.page(db,now,actor,"",direct_only=True,direction="received",limit=1)
    latest, = page["items"]
    event = latest["id"]
    # A quoted owner reply has a rendered prefix in Live. Rebuild it from
    # the same DM and require it to still be the latest typed owner line.
    originals = []
    org_spoken.history(db,actor,now,origins=originals)
    typed = [(msg["id"],body) for msg,body in originals if msg["member_id"]=="owner"]
    if not typed or typed[-1][0] != event:
        raise ValueError(_UNAVAILABLE)
    items = org_agent_history.sources(db,now,actor,event,ids)
    checks = {str(item["id"]):agent_memory.stamp(item) for item in items
              if item["thread"]=="dm:"+actor and item["sender"]=="owner"}
    return dict(ids=ids,topic=digest(typed[-1][1]),events=checks)


def _signed(identity, nonce, packet, *, challenge=None, recall=None, approved=None):
    """Recheck this exact opening for preparation, provider dispatch and recall."""
    from . import cloud_voice, cloud_calendar, org_attendance
    service = identity.service
    revision = service.vault.metadata()["revision"]
    with org_store.database(service.swarm.db_path) as db:
        now = int(time.time())
        call, who = cloud_voice.current(db,service,identity.ticket,now,revision=revision,status="opening")
        if (call["remote"] != "pending" or binding(db,call,who,service,address=identity.address) != identity
                or (call["channel"] == "Meet") != (packet["type"] == "session.start")):
            raise org_store.Conflict(_UNAVAILABLE)
        if call["room"]:
            org_attendance.check(db,identity.ticket,now)
            cloud_calendar.verify(db,who["id"],identity.address,config=service.config)
        applicant = db.execute("SELECT * FROM org_arrivals WHERE id=%s", (identity.pin[0],)).fetchone()
        signer = org_arrivals._signer(db)
        record = dict(workspace=wire._public(signer),reference=applicant["reference"],
                      identity=applicant["identity"],public_key=applicant["public_key"],
                      member=identity.actor,ticket=identity.ticket,channel=identity.channel,
                      expires=call["expires"], nonce=nonce,content=digest(packet))
        if challenge is not None:
            if (set(challenge)!={"type","nonce"} or challenge["type"] not in ("dispatch","background")
                    or challenge["type"]=="background" and identity.channel!="Studio call"
                    or not isinstance(challenge["nonce"],str) or not re.fullmatch("[0-9a-f]{64}",challenge["nonce"])):
                raise ValueError(_UNAVAILABLE)
            purpose = DISPATCH if challenge["type"]=="dispatch" else BACKGROUND
            fields = dict(binding=digest(record),nonce=challenge["nonce"])
            if approved and purpose == BACKGROUND:
                from . import org_voice_followup
                fields["events"] = org_voice_followup.current_sources(db,call,now,approved)
            return wire._signed(signer, purpose, fields)
        if recall is not None:
            if org_voice_access.private_transcript(db,call) or identity.channel!="Studio call" or set(recall)!={"type","ids"} or recall["type"]!="recall":
                raise ValueError(_UNAVAILABLE)
            check = _witness(db,now,identity.actor,recall["ids"])
            return wire._signed(signer, RECALL, dict(binding=digest(record),**check))
        return wire._signed(signer, LABEL,record)


class Refused(RuntimeError):
    """A known refusal, never raised for an ambiguous send."""


@asynccontextmanager
async def connection(expected_route):
    """Pin the operator host before invoking either fixed command."""
    _, tag, host, user, pin, key = _settings(os.getenv("STUDIO_LIVE_OPERATOR",""))
    if tag != expected_route:
        raise Refused(_UNAVAILABLE)
    engine = cloud_ssh._library()
    async with engine.connect(host,cloud_ssh.PORT,username=user,known_hosts=([pin],[],[]),
            config=None,client_keys=[key],agent_path=None,agent_forwarding=False,password_auth=False,
            kbdint_auth=False,preferred_auth="publickey",gss_kex=False,gss_auth=False,
            login_timeout=6,connect_timeout=5,encoding=None,keepalive_interval=10,
            keepalive_count_max=3) as conn:
        yield conn


@asynccontextmanager
async def _channel(identity):
    async with connection(identity.route) as conn:
        engine = cloud_ssh._library()
        async with conn.create_process(COMMAND,request_pty=False,stderr=engine.DEVNULL) as proc:
            async def receive():
                return _decode(await proc.stdout.readuntil(b"\n", max_separator_len=1))
            async def send(packet):
                proc.stdin.write(_encode(packet))
                await proc.stdin.drain()
            yield receive,send


def _event(data):
    # Match the SDK shape. Responses events keep the original nested dict.
    return SimpleNamespace(**{key:(SimpleNamespace(**value) if key in ("usage","error","session")
                                    and isinstance(value,dict) else value)
                               for key,value in data.items()})


class _Stream:
    def __init__(self, identity, receive, send, nonce, authorize, *, displays=False, handoffs=False):
        self.displays = displays
        self.handoffs = handoffs
        self.identity,self.read,self.write,self.nonce = identity,receive,send,nonce
        self.authorize = authorize
        self.started = False

    async def confirm(self,data,challenge,approved=None):
        try:
            if self.authorize:
                await asyncio.to_thread(self.authorize)
            proof = await asyncio.to_thread(_signed,self.identity,self.nonce,data,
                                            challenge=challenge,approved=approved)
        except Exception:
            proof = None
        await self.write(dict(type=challenge["type"],authorization=proof))
        return (proof or {}).get("events",{})

    async def send(self,data):
        if not self.started:
            if data.get("type") not in ("private","session.start"):
                raise Refused(_UNAVAILABLE)
            try:
                signed = await asyncio.to_thread(_signed,self.identity,self.nonce,data)
            except Exception:
                raise Refused(_UNAVAILABLE) from None
            self.started = True
            await self.write(dict(type="open",authorization=signed,packet=data))
            # The worker asks again after setting up the SDK. A failed check
            # lets the worker release its unused ticket and report a refusal.
            challenge = await self.read()
            if challenge == {"type":"error","status":"refused"}:
                raise Refused(_UNAVAILABLE)
            if challenge.get("type") != "dispatch":
                raise RuntimeError(_UNAVAILABLE)
            await self.confirm(data,challenge)
        elif data.get("type") not in ("private","session.start"):
            await self.write(data)
        else:
            raise RuntimeError(_UNAVAILABLE)

    async def recv(self):
        return _event(await self.read())

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.recv()


@asynccontextmanager
async def meeting(identity, *, authorize=None, channel=None):
    if (identity.route == WORKER) != (channel is not None):
        raise Refused(_UNAVAILABLE)
    async with (channel if channel is not None else _channel(identity)) as (receive,send):
        async with asyncio.timeout(6):
            hello = await receive()
        nonce = hello.get("nonce")
        if (hello.get("type") != "ready" or not isinstance(nonce,str)
                or not re.fullmatch("[0-9a-f]{64}",nonce)):
            raise Refused(_UNAVAILABLE)
        yield _Stream(identity,receive,send,nonce,authorize,displays=hello.get("displays") is True,
                      handoffs=hello.get("handoffs") is True)


async def _private(identity,profile,sdp,*,channel,worker_turn=None):
    stream = None
    try:
        async with asyncio.timeout(18):
            async with meeting(identity,channel=channel) as stream:
                # The internal offer crosses only the Studio mailbox. Select
                # tools before signing so a voice-only installation can answer.
                if "_display" in profile:
                    from copy import deepcopy
                    from . import call_media
                    profile = deepcopy(profile)
                    display = profile.pop("_display")
                    if stream.displays:
                        call_media.offer(profile, camera=display["camera"], worker=True)
                packet = dict(type="private",session=profile,sdp=sdp)
                if worker_turn is not None:
                    if identity.route!=WORKER:
                        raise Refused(_UNAVAILABLE)
                    packet["turn"]=worker_turn
                await stream.send(packet)
                result = await stream.read()
                owner_sources = None
                # A recall or background request already proves creation.
                # Only a refusal before either can clear a pending expense.
                if result == {"type":"error","status":"refused"}:
                    raise Refused(_UNAVAILABLE)
                approved = {}
                if result.get("type")=="recall":
                    # One optional exchange on this same pinned channel, after
                    # creation. Unavailable evidence must not interrupt audio.
                    try:
                        async with asyncio.timeout(.6):
                            check = await asyncio.to_thread(_signed,identity,stream.nonce,packet,recall=result)
                    except Exception:
                        check = None
                    # The worker may confirm fewer sources than requested,
                    # but it cannot add to Studio's attestation for this call.
                    approved = check["events"].copy() if check else {}
                    await stream.send(dict(type="recall",authorization=check))
                    result = await stream.read()
                # Recheck before attaching, before each private fragment and
                # after the final acknowledgement. A retired source stays out.
                for _ in range(BACKGROUND_CHECKS):
                    if result.get("type")!="background":
                        break
                    approved = await stream.confirm(packet,result,approved)
                    result = await stream.read()
                if approved:
                    sources = result.get("sources")
                    if (isinstance(sources,list) and 0 < len(sources) <= len(approved)
                            and all(type(k) is int and str(k) in approved for k in sources)
                            and len(set(sources)) == len(sources)):
                        owner_sources = {str(k):approved[str(k)] for k in sources}
                if (result.get("type") != "private" or result.get("voice_transport")!="worker_relay" or not isinstance(result.get("id"),str)
                        or not result["id"].strip() or not isinstance(result.get("sdp"),str)
                        or not result["sdp"].startswith("v=0")):
                    raise RuntimeError(_UNAVAILABLE)
                answer = SimpleNamespace(transport=SimpleNamespace(type="webrtc",sdp=result["sdp"]),
                                         session=SimpleNamespace(id=result["id"]),owner_sources=owner_sources)
                return answer
    except Refused:
        raise
    except Exception:
        if stream is None or not stream.started:
            raise Refused(_UNAVAILABLE) from None
        raise RuntimeError(_UNAVAILABLE) from None


def private(identity,profile,sdp,*,worker_turn=None):
    if identity.route != WORKER:
        raise Refused(_UNAVAILABLE)
    from . import cloud_ring
    return asyncio.run(cloud_ring.request(identity,profile,sdp,worker_turn=worker_turn))
