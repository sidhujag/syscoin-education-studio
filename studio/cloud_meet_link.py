"""Hosted Meet. Keep Calendar, the workspace and Live credentials on the worker."""
import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from functools import partial
import json
import logging
import re
import secrets
import threading
import time

from . import cloud_calendar, cloud_meet, cloud_presentation, cloud_ssh
from .attendee import Attendee

_LEASE="python3 -ISB .local/share/syscoin-studio-meet/lease.py"
_LOCAL="127.0.0.1"
_ORIGIN="wss://studio-voice.internal:8443"
_RECHECK=5
_ALIVE=15
_PROBE=180
# Attendee edcbb5e BotEventManager.get_in_meeting_states_q_filter counts
# even leaving and post_processing against the project concurrency limit.
_OCCUPIED=("joining","joined_recording","joined_not_recording","waiting_room",
           "joined_recording_paused","joining_breakout_room","leaving_breakout_room",
           "joined_recording_permission_denied","leaving","post_processing",
           "connecting","connected","disconnecting")


class _Unavailable(Exception):
    """Only fixed status categories are returned to the owner."""


async def _read(proc):
    # One outstanding request at a time. Reject extra output, including banners.
    line=bytearray()
    while len(line)<4096:
        chunk=await proc.stdout.read(4096-len(line))
        if not chunk:
            break
        line.extend(chunk)
        if b"\n" in chunk:
            if line.count(b"\n")==1 and line.endswith(b"\n"):
                value=json.loads(line)
                if isinstance(value,dict):
                    return value
            break
    raise _Unavailable("transport")


def _lease(reply,user):
    if reply=={"busy":True}:
        raise _Unavailable("busy")
    path=f"/home/{user}/.local/share/syscoin-studio-meet/run/voice.sock"
    token,capacity=reply.get("token"),reply.get("capacity")
    if (set(reply)!={"token","socket","capacity"} or reply["socket"]!=path
            or not isinstance(token,str) or not re.fullmatch(r"[!-~]{16,512}",token)
            or type(capacity) is not int or not 1<=capacity<=42):
        raise _Unavailable("transport")
    return token,path,capacity


async def _probe(proc,lobby):
    """Challenge the actual private WSS reverse path without a bot, microphone or model."""
    try:
        async with asyncio.timeout(12), lobby.slot() as (address,ready):
            proc.stdin.write(json.dumps({"probe":address.removeprefix(_ORIGIN)}).encode()+b"\n")
            await proc.stdin.drain()
            peer=await ready
            if await peer.recv()!="studio-probe":
                raise ValueError()
            await peer.send("studio-ready")
            if (await _read(proc)).get("ok") is not True:
                raise ValueError()
    except Exception:
        raise _Unavailable("audio") from None


async def _keepalive(proc,lobby):
    """The host releases its participants if the owner of the lease disappears."""
    due=time.monotonic()+_PROBE
    while True:
        await asyncio.sleep(_ALIVE)
        async with asyncio.timeout(6):
            proc.stdin.write(b'{"alive":true}\n')
            await proc.stdin.drain()
            if (await _read(proc)).get("ok") is not True:
                raise _Unavailable("transport")
        if time.monotonic()>=due and not lobby.slots:
            await _probe(proc,lobby)
            due=time.monotonic()+_PROBE


def _authenticated(api):
    # A health endpoint alone cannot verify the project. Check without reading visits.
    try:
        page=api("?deduplication_key=studio-readiness-"+secrets.token_hex(16))
        if page.get("results")!=[] or page.get("next"):
            raise ValueError()
    except Exception:
        raise _Unavailable("participant") from None


def _openings(api,capacity,tickets):
    """Include in-flight creates and other occupants of this dedicated project."""
    try:
        page=api("?"+"&".join("states="+state for state in _OCCUPIED))
        rows=page["results"]
        if not isinstance(rows,list) or any(row["state"] not in _OCCUPIED for row in rows):
            raise ValueError()
        if page.get("next"):
            return 0
        # A local reservation may not have reached Attendee yet. Count it
        # once, even if it became visible while the request was in flight.
        pending={"studio-"+ticket for ticket in tickets}
        for row in rows:
            pending.discard(row.get("deduplication_key"))
        return max(0,capacity-len(rows)-len(pending))
    except Exception:
        raise _Unavailable("participant") from None


@asynccontextmanager
async def _host(info):
    from websockets.asyncio.server import serve
    lobby=cloud_meet.Lobby(_ORIGIN)
    # Transport diagnostics can contain commands, request paths or frame data.
    # Only filter this worker thread. The ordinary server monitor is independent.
    thread=threading.get_ident()
    ssh_log=logging.getLogger("asyncssh")
    def other_thread(row):
        return row.thread!=thread
    async with AsyncExitStack() as stack:
        ssh_log.addFilter(other_thread)
        stack.callback(ssh_log.removeFilter,other_thread)
        enter=stack.enter_async_context
        async def listen():
            server=await enter(serve(lobby.accept,_LOCAL,0,origins=[None],
                logger=logging.Logger("meet-socket",level=logging.CRITICAL+1),
                max_size=cloud_presentation.MAX_PACKET,max_queue=4,close_timeout=2))
            return server.sockets[0].getsockname()[1]
        async with asyncio.timeout(25):
            if info.get("operator") is True:
                from . import cloud_meet_operator
                proc=await enter(cloud_meet_operator.bridge(info["route"],await listen()))
                grant=await _read(proc)
                if grant=={"busy":True}:
                    raise _Unavailable("busy")
                capacity=grant.get("capacity")
                if set(grant)!={"capacity"} or type(capacity) is not int or not 1<=capacity<=42:
                    raise _Unavailable("transport")
                api=proc
            else:
                engine=cloud_ssh._library()
                user=info["username"]
                cloud_ssh.validate_options(user,"",False)
                host=cloud_ssh.address(info["host"])
                pin=engine.import_public_key(info["host_key"])
                if pin.get_fingerprint()!=info["fingerprint"]:
                    raise _Unavailable("transport")
                key=engine.import_private_key(info["private"])
                conn=await enter(engine.connect(host,cloud_ssh.PORT,username=user,
                    known_hosts=([pin],[],[]),config=None,client_keys=[key],agent_path=None,
                    agent_forwarding=False,password_auth=False,kbdint_auth=False,
                    preferred_auth="publickey",gss_kex=False,gss_auth=False,
                    connect_timeout=6,login_timeout=9,encoding=None,
                    keepalive_interval=5,keepalive_count_max=3))
                proc=await enter(conn.create_process(_LEASE,request_pty=False,stderr=engine.DEVNULL))
                token,path,capacity=_lease(await _read(proc),user)
                port=await listen()
                await enter(conn.forward_remote_path_to_port(path,_LOCAL,port))
                local=await enter(conn.forward_local_port(_LOCAL,0,_LOCAL,18765))
                api=Attendee(local.get_port(),token)
        await asyncio.to_thread(_authenticated,api)
        await _probe(proc,lobby)
        yield proc,lobby,api,capacity


async def check_host(info):
    """One preflight, with no Calendar read, participant request or Live connection."""
    try:
        async with _host(info) as (_,_,_,capacity):
            return {"state":"connected","capacity":capacity}
    except _Unavailable as exc:
        return {"state":exc.args[0],"capacity":0}
    except Exception:
        return {"state":"transport","capacity":0}


async def _linked(service,stop,current,observed,binding,proc,lobby,api,capacity):
    halt=asyncio.Event()
    released=threading.Event()
    loop=asyncio.get_running_loop()
    unavailable=loop.create_future()

    def fail(state):
        if not unavailable.done():
            unavailable.set_result(state)

    def valid():
        try:
            grant=current()
            if not grant or grant[0]!=binding or stop.is_set() or released.is_set():
                raise _Unavailable("stopped")
        except Exception as exc:
            state="stopped" if isinstance(exc,_Unavailable) else "transport"
            released.set()
            loop.call_soon_threadsafe(fail,state)
            raise _Unavailable(state) from None

    def health(_,ok):
        # The owner callback verifies the binding and publishes both receipts
        # atomically. A late Calendar response cannot revive an old grant.
        if not released.is_set():
            try:
                observed(binding,"connected" if ok else "calendar",released=released)
            except Exception:
                pass

    async def openings(tickets):
        try:
            return await asyncio.to_thread(_openings,api,capacity,tickets)
        except _Unavailable:
            fail("participant")
            return 0

    async def admit(*args):
        await asyncio.to_thread(valid)
        await cloud_meet.visit(*args,authorize=valid)

    async def guard():
        checked=time.monotonic()
        while not await asyncio.to_thread(stop.wait,_RECHECK):
            await asyncio.to_thread(valid)
            if time.monotonic()-checked>=20:
                await asyncio.to_thread(_authenticated,api)
                checked=time.monotonic()
        raise _Unavailable("stopped")

    await asyncio.to_thread(valid)
    try:
        if service.calendar_reader is None:
            raise ValueError()
        calendar=await asyncio.to_thread(cloud_calendar.Calendar,service.config.owner,
                                        service.swarm.db_path,reader=service.calendar_reader,config=service.config)
    except Exception:
        raise _Unavailable("calendar") from None

    # A Google error suspends participation through the regular watch. The
    # SSH lease stays open and the next scheduled poll can restore readiness.
    watcher=asyncio.create_task(cloud_meet.watch(service,calendar,api,lobby,halt,
                                               capacity=capacity,observe=health,attend=admit,
                                               openings=openings))
    lease=asyncio.create_task(proc.wait_closed())
    monitor=asyncio.create_task(guard())
    pulses=asyncio.create_task(_keepalive(proc,lobby))
    tasks=(monitor,watcher,lease,pulses)
    try:
        done,_=await asyncio.wait((*tasks,unavailable),return_when=asyncio.FIRST_COMPLETED)
        if unavailable in done:
            raise _Unavailable(unavailable.result())
        if monitor in done:
            monitor.result()
        if pulses in done:
            pulses.result()
        raise _Unavailable("transport")
    finally:
        released.set()
        unavailable.cancel()
        halt.set()
        # Tear down active visits while the authenticated departure path is
        # still available. Never let a replacement worker share the lease.
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks,return_exceptions=True)
        calendar.session.close()


async def run(service,stop,current,observed):
    """One approved server revision at a time, independent of ordinary work."""
    while not stop.is_set():
        binding=None
        state="transport"
        report=partial(observed,attempt=secrets.token_hex(16))
        try:
            grant=await asyncio.to_thread(current)
            if grant:
                binding,info=grant
                if stop.is_set():
                    break
                await asyncio.to_thread(report,binding,"connecting")
                async with _host(info) as host:
                    await _linked(service,stop,current,report,binding,*host)
        except _Unavailable as exc:
            state=exc.args[0]
        except Exception:
            pass
        if binding:
            try:
                await asyncio.to_thread(report,binding,state)
            except Exception:
                pass
        await asyncio.to_thread(stop.wait,15 if binding else 25)


def run_worker(service,stop,current,observed):
    asyncio.run(run(service,stop,current,observed))
