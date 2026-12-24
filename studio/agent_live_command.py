"""One authorized connection from the Studio worker over the dedicated command channel."""
import asyncio
import contextlib
import os
import secrets
import sys
from threading import Lock

from . import agent_arrival as wire, agent_cloud, agent_hiring
from .agent import Agent
from .agent_store import digest
from .client_live import LABEL, MAX_FRAME, _decode, _encode


# Bound retained warm images in a multi-slot worker; surplus calls stay
# fully functional but cold. No global data cache or provider concurrency gate.
_CACHE_LOCK=Lock()
_CACHE_MAX_BYTES=80*1024*1024
_cache_slots=0
_cache_reserved=0


def _reserve_cache(size):
    global _cache_slots,_cache_reserved
    with _CACHE_LOCK:
        if _cache_slots>=5 or _cache_reserved+size>_CACHE_MAX_BYTES:
            return False
        _cache_slots+=1
        _cache_reserved+=size
        return True


def _release_cache(size):
    global _cache_slots,_cache_reserved
    with _CACHE_LOCK:
        _cache_slots-=1
        _cache_reserved-=size


def _cache_bytes():
    """Optional local call optimization. Missing/invalid values leave storage cold."""
    value=os.getenv("AGENT_LIVE_SNAPSHOT_CACHE_MIB","0")
    if value.isascii() and value.isdecimal() and len(value)<=2 and 0<=int(value)<=64:
        return int(value)*1024*1024
    return 0


@contextlib.contextmanager
def _warm_call(grant):
    from .agent_postgres import Postgres
    cache=_cache_bytes()
    store=grant._agent.path
    if not cache or not isinstance(store,Postgres) or not _reserve_cache(cache):
        yield
        return
    try:
        store.warm_cache(cache)
        yield
    finally:
        try:
            store.warm_cache(0)
        finally:
            _release_cache(cache)


def _authorize(fleet, cfg, packet, nonce, binding=None):
    from . import agent_live
    # Verify against the workspace that this particular operator joined.
    # The other end cannot supply a different trust root or choose a slot.
    agent = Agent(fleet.slot(cfg.parent))
    with agent.store() as db:
        link = wire._link(db)
        if not link or link["origin"] != cfg.origin or link["state"] != "placed":
            raise ValueError()
        workspace = link["workspace"]
    if set(packet) != {"type","authorization","packet"} or packet["type"] != "open":
        raise ValueError()
    record = wire._verify(workspace, LABEL, packet["authorization"])
    body = packet["packet"]
    if (set(record) != {"workspace","reference","identity","public_key","member","ticket",
                        "channel","expires","nonce","content"}
            or record["workspace"] != workspace or record["nonce"] != nonce
            or record["content"] != digest(body) or not isinstance(body, dict)
            or (record["channel"],body.get("type")) not in (
                ("Studio call","private"), ("Meet","session.start"))):
        raise ValueError()
    if (binding is None) == (record["channel"] == "Studio call"):
        raise ValueError()  # Private outbound ring or paired Meet command; never a fallback.
    return agent_live.reserve(fleet, cfg, record, packet=body, binding=binding)


async def _finish(cleanup):
    """A hangup and a stream shutdown may both cancel the same ring."""
    task = asyncio.create_task(cleanup)
    stopped = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            stopped = True
    task.result()
    if stopped:
        raise asyncio.CancelledError


async def _admit(fleet, cfg, packet, nonce, binding):
    if binding is None:
        return await asyncio.to_thread(_authorize, fleet, cfg, packet, nonce)
    # A remote hangup can cancel the ring while a database worker commits.
    # Reconcile exactly this reservation before releasing its pool. No SDK
    # operation has received the grant at this boundary.
    pending = asyncio.create_task(asyncio.to_thread(_authorize, fleet, cfg, packet, nonce, binding))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        async def release():
            with contextlib.suppress(Exception):
                grant = await pending
                await asyncio.to_thread(grant.unstarted)
        await _finish(release())
        raise


async def session(fleet,cfg,receive,send,*,binding=None):
    from . import agent_live_sdk
    sent = False
    try:
        nonce = secrets.token_hex(32)
        # The outbound private ring has a narrower, fixed handshake.
        ready = dict(type="ready", nonce=nonce, displays=True)
        if binding is None:
            ready["handoffs"] = True
        await send(ready)
        async with asyncio.timeout(12):
            packet = await receive()
        grant = await _admit(fleet,cfg,packet,nonce,binding)
        first = packet["packet"]
        async def incoming():
            nonlocal first
            if first is not None:
                data,first = first,None
                return data
            return await receive()
        sent = True
        with _warm_call(grant):
            await agent_live_sdk.run(grant,incoming,send)
    except Exception:
        # Only a failure before the SDK was handed the grant proves no dispatch.
        with contextlib.suppress(Exception):
            await send(dict(type="error",status="unknown" if sent else "refused"))


async def _command():
    """Read one bounded line at a time. EOF cancels the stream."""
    reader = asyncio.StreamReader(limit=MAX_FRAME)
    loop = asyncio.get_running_loop()
    transport,_ = await loop.connect_read_pipe(lambda:asyncio.StreamReaderProtocol(reader),
                                                sys.stdin.buffer)
    write_lock = asyncio.Lock()

    async def receive():
        return _decode(await reader.readline())

    async def send(data):
        async with write_lock:
            line = _encode(data)
            await asyncio.to_thread(sys.stdout.buffer.write,line)
            await asyncio.to_thread(sys.stdout.buffer.flush)

    try:
        cfg = agent_hiring.config("/run/operator/team.json")
        with agent_cloud.deployment() as fleet:
            # The same session checks the grant and hangup on both transports.
            await session(fleet,cfg,receive,send)
    finally:
        transport.close()


def main():
    try:
        if len(sys.argv) != 1 or sys.stdin.isatty() or sys.stdout.isatty():
            return 2
        if "AGENT_KEY" not in os.environ:
            from pathlib import Path
            os.environ["AGENT_KEY"] = Path("/run/operator/agent.key").read_text().strip()
        asyncio.run(_command())
        return 0
    except Exception:
        return 1


if __name__ == "__main__":
    sys.exit(main())
