"""An authenticated wakeup channel. All work still requires its own signed request."""
import asyncio
from contextlib import suppress
from secrets import token_hex

from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketDisconnect

from . import agent_arrival as wire, client_stream as stream
from . import cloud_assembly, cloud_updates, org_arrivals, org_store as store


_PING_INTERVAL = 60
_PONG_TIMEOUT = 30
_PLACEMENT = ("id", "member", "identity", "public_key", "reference")


def _origin(socket):
    headers = socket.headers
    if (socket.scope["scheme"] != "wss" or socket.scope["path"] != "/api/studio"
            or socket.scope["query_string"] != b"op=agent-stream"
            or len(headers.getlist("host")) != 1 or "/" in headers["host"]
            or any(h in headers for h in ("cookie", "authorization", "origin", "x-studio-request",
                                           "sec-fetch-site", "sec-websocket-protocol"))):
        raise ValueError
    return wire.https("https://" + headers["host"].lower()).studio_origin


def _active(db):
    team = cloud_assembly.current(db)
    if not team or team["state"] != "active":
        raise ValueError
    return org_arrivals._signer(db)


def _challenge(service, origin):
    with store.database(service.swarm.db_path) as db:
        key = _active(db)
        return wire._signed(key, stream.CHALLENGE, dict(type="challenge", nonce=token_hex(16),
                                                       workspace=wire._public(key), origin=origin))


def _current(service, link):
    with store.database(service.swarm.db_path) as db:
        if wire._public(_active(db)) != link["workspace"]:
            raise ValueError
        row = db.execute("""SELECT a.* FROM org_arrivals a JOIN org_members m ON a.member=m.id
                            WHERE a.reference=? AND a.state='placed' AND m.active=1""",
                         (link["reference"],)).fetchone()
        if not row or any(row[k] != link[k] for k in _PLACEMENT):
            raise ValueError


def _authenticate(service, challenge, proof):
    if not wire._hex(proof.get("public_key"), 64):
        raise ValueError
    link = wire._verify(proof["public_key"], stream.PROOF, proof)
    if (set(link) != {"type", "nonce", "workspace", "origin", *_PLACEMENT}
            or link["type"] != "proof" or type(link["id"]) is not int
            or not wire._hex(link["reference"], 32)
            or any(link[k] != challenge[k] for k in ("nonce", "workspace", "origin"))):
        raise ValueError
    _current(service, link)
    return link


def _exchange(service, link, message):
    _current(service, link)
    try:
        if not stream.matches(link, message):
            raise ValueError
        wire._packet(message)
        return 200, cloud_assembly.exchange(service, message)
    except store.Conflict:
        return 409, {"error": "Check your current Studio placement."}
    except (ValueError, RecursionError, PermissionError, TypeError):
        return 403, {"error": "Check the signed request and original application."}
    except Exception:
        return 503, {"error": "Studio is unavailable."}


async def _send(socket, frame):
    await asyncio.wait_for(socket.send_text(stream.encode(frame)), 10)


async def _receive(socket):
    event = await socket.receive()
    if event["type"] == "websocket.disconnect":
        raise WebSocketDisconnect()
    if event.get("bytes") is not None:
        raise ValueError
    return stream.decode(event.get("text"), limit=stream.REQUEST_FRAME)


async def _request(socket, service, link, frame, last):
    if (set(frame) != {"type", "id", "message"} or frame["type"] != "request"
            or type(frame["id"]) is not int or not last < frame["id"] < 2**53):
        raise ValueError
    status, data = await run_in_threadpool(_exchange, service, link, frame["message"])
    await _send(socket, dict(type="reply", id=frame["id"], status=status, data=data))
    return frame["id"] if status != 200 or data["state"] == "placed" else None


async def _run(socket, service, link, updates):
    # Subscribe before ready, then recheck after LISTEN so a departure in that
    # gap cannot create a live subscription. A reconnecting worker polls once.
    await run_in_threadpool(_current, service, link)
    await _send(socket, {"type": "ready"})
    last = 0
    waiting = False
    clock = asyncio.get_running_loop().time
    heartbeat = clock() + _PING_INTERVAL
    incoming = asyncio.create_task(_receive(socket))
    change = asyncio.create_task(updates.get())
    try:
        while True:
            done, _ = await asyncio.wait((incoming, change), timeout=max(0, heartbeat - clock()),
                                         return_when=asyncio.FIRST_COMPLETED)
            if incoming in done:
                frame = incoming.result()
                if frame == {"type": "pong"} and waiting:
                    waiting = False
                    heartbeat = clock() + _PING_INTERVAL
                elif frame == {"type": "ping"}:
                    await _send(socket, {"type": "pong"})
                else:
                    last = await _request(socket, service, link, frame, last)
                    if last is None:
                        return
                incoming = asyncio.create_task(_receive(socket))
            if change in done:
                area = change.result()
                if area not in ("chat", "work", "all"):
                    raise ConnectionError
                await run_in_threadpool(_current, service, link)
                await _send(socket, dict(type="changed", area=area))
                change = asyncio.create_task(updates.get())
            if clock() >= heartbeat:
                if waiting:
                    raise TimeoutError
                await _send(socket, {"type": "ping"})
                waiting = True
                heartbeat = clock() + _PONG_TIMEOUT
    finally:
        incoming.cancel()
        change.cancel()
        await asyncio.shield(asyncio.gather(incoming, change, return_exceptions=True))


async def serve(socket, get_service):
    code = 1000
    try:
        origin = _origin(socket)
        service = await run_in_threadpool(get_service)
        if not any(host and origin == wire.https(host).studio_origin
                   for host in (service.config.origin, getattr(service.config, "alias", ""))):
            raise ValueError
        challenge = await run_in_threadpool(_challenge, service, origin)
        await socket.accept()
        await _send(socket, challenge)
        proof = await asyncio.wait_for(_receive(socket), 10)
        link = await run_in_threadpool(_authenticate, service, challenge, proof)
        async with cloud_updates.listen(service, link["member"]) as updates:
            await _run(socket, service, link, updates)
    except WebSocketDisconnect:
        return
    except (ValueError, RecursionError):
        code = 1008
    except Exception:
        code = 1013
    with suppress(RuntimeError, WebSocketDisconnect):
        await socket.close(code=code)
