"""An authenticated wakeup channel. All work still requires its own signed request."""
import asyncio
from contextlib import suppress
from secrets import token_hex
import time

from starlette.concurrency import run_in_threadpool
from starlette.websockets import WebSocketDisconnect

from . import agent_arrival as wire, client_stream as stream
from .agent_store import digest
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


def _seat(db, link):
    key = _active(db)
    row = db.execute("SELECT * FROM org_arrivals WHERE reference=%s", (link["reference"],)).fetchone()
    if (wire._public(key) != link["workspace"] or not row or org_arrivals._state(db, row) != "placed"
            or any(row[k] != link[k] for k in _PLACEMENT)):
        raise ValueError
    store.member(db, row["member"])
    return key, row


def _current(service, link):
    with store.database(service.swarm.db_path) as db:
        _seat(db, link)


def _authenticate(service, challenge, proof):
    if not wire._hex(proof.get("public_key"), 64):
        raise ValueError
    link = wire._verify(proof["public_key"], stream.PROOF, proof)
    if (set(link) - {"capabilities"} != {"type", "nonce", "workspace", "origin", *_PLACEMENT}
            or link["type"] != "proof" or type(link["id"]) is not int
            or not wire._hex(link["reference"], 32)
            or any(link[k] != challenge[k] for k in ("nonce", "workspace", "origin"))):
        raise ValueError
    if "capabilities" in link:
        if not link["capabilities"] or stream.capabilities(link["capabilities"]) != link["capabilities"]:
            raise ValueError
        link["proof"] = digest(proof)
    _current(service, link)
    return link


def _context(db, now, applicant, first, media):
    """Use the normal scoped owner recall for this one question, never a speculative search."""
    from . import org_arrival_context
    if first.get("conversation_only") or not stream.simple_owner(first):
        return None
    try:
        who = store.member(db, applicant["member"])
        return org_arrival_context.recall(db, now, who, applicant, first, [first["id"]], media=media)
    except ValueError:
        return None


def _changed(service, link, area, sequence):
    """Read the same mailbox as a signed poll. A hint alone always permits an ordinary refresh."""
    from . import org_arrival_mail, org_arrival_media
    hint = dict(type="changed", area=area)
    path = service.swarm.db_path
    with store.database(path,current_media=True) as db:
        # The current-media transaction has the global gate already. Match
        # participant replay's frontier before reading its mailbox/serial.
        from . import pg_org
        pg_org.event_audience(db._pg, link["member"], shared=True)
        key, applicant = _seat(db, link)
        options = link.get("capabilities", ())
        if (area not in ("chat", "all") or "inbox" not in options or applicant["sponsor"]
                or not 0 < applicant["serial"] < 2**63
                or applicant["batch"] != cloud_assembly.current(db)["batch"]):
            return hint
        try:
            # The native workspace projection is a read-only transaction.
            now = int(time.time())
            media = org_arrival_media.Previews(path, {})
            poll = org_arrival_mail.handle(db, now, applicant, "poll", {}, media=media)
            if not poll["enabled"] or poll["busy"] or not poll["messages"]:
                return hint
            context = None
            if "context" in options:
                context = _context(db, now, applicant, poll["messages"][0], media)
            fields = dict(proof=link["proof"], sequence=sequence, issued=now, area=area,
                          serial=applicant["serial"], poll=poll, context=context)
            inbox = wire._signed(key, stream.INBOX, fields)
            wire._packet(inbox, wire._RESPONSE)
            return dict(hint, inbox=inbox)
        except Exception:
            # A missing optional table, preview, or oversized message must not
            # take down regular signed requests or send a partial conversation.
            return hint


def _exchange(service, link, message):
    _current(service, link)
    try:
        if not stream.matches(link, message):
            raise ValueError
        wire._packet(message)
        return 200, cloud_assembly.exchange(service, message)
    except wire.StaleSequence:
        return 409, {"error": "Check the signed request and original application.",
                     "code": wire.STALE_SEQUENCE}
    except store.Conflict:
        return 409, {"error": "Check your current Studio placement."}
    except (ValueError, RecursionError, PermissionError, TypeError):
        return 403, {"error": "Check the signed request and original application."}
    except Exception:
        return 503, {"error": "Studio is unavailable."}


async def _send(socket, frame, *, codec=stream):
    await asyncio.wait_for(socket.send_text(codec.encode(frame)), 10)


async def _receive(socket, codec=stream):
    event = await socket.receive()
    if event["type"] == "websocket.disconnect":
        raise WebSocketDisconnect()
    if event.get("bytes") is not None:
        raise ValueError
    return codec.decode(event.get("text"), limit=stream.REQUEST_FRAME)


async def _request(send, service, link, frame, last):
    if (set(frame) != {"type", "id", "message"} or frame["type"] != "request"
            or type(frame["id"]) is not int or not last < frame["id"] < 2**53):
        raise ValueError
    status, data = await run_in_threadpool(_exchange, service, link, frame["message"])
    await send(dict(type="reply", id=frame["id"], status=status, data=data))
    return frame["id"] if status != 200 or data["state"] == "placed" else None


async def _voice(service, link, router):
    from . import cloud_operator_live, cloud_ring

    async def open_call(identity, profile, sdp, *, worker_turn=None):
        return await cloud_operator_live._private(identity, profile, sdp, channel=router.open(),worker_turn=worker_turn)

    delay = 1
    while not router.exhausted:
        try:
            await cloud_ring.listen(service, link, open_call,stop_after=lambda:router.exhausted)
            break
        except ConnectionError:
            # Reconnect only the listener. A claimed ticket never re-enters the queue.
            if not router.exhausted:
                await asyncio.sleep(delay)
                delay = min(30, 2 * delay)
    if router.exhausted:
        # The last claim is finished or its outcome remains unknown. Stop
        # claiming; the worker renews only after actual media/reads drain.
        await router.send({"type":"renew"})


async def _run(socket, service, link, updates):
    # Subscribe before ready, then recheck after LISTEN so a departure in that
    # gap cannot create a live subscription. Never ring before ready.
    await run_in_threadpool(_current, service, link)
    await _send(socket, {"type": "ready"})
    if "voice" not in link.get("capabilities", ()):
        return await _pump(socket, service, link, updates, lambda frame: _send(socket, frame))

    from . import client_ring
    writer = asyncio.Lock()

    async def send(frame):
        async with writer:
            await _send(socket, frame, codec=client_ring)

    async with client_ring.Router(send) as router:
        listener = asyncio.create_task(_voice(service, link, router))
        try:
            await _pump(socket, service, link, updates, send, codec=client_ring, router=router,listener=listener)
        finally:
            listener.cancel()
            await asyncio.shield(asyncio.gather(listener, return_exceptions=True))


async def _pump(socket, service, link, updates, send, *, codec=stream, router=None,listener=None):
    last = 0
    sequence = 0
    waiting = False
    clock = asyncio.get_running_loop().time
    heartbeat = clock() + _PING_INTERVAL
    incoming = asyncio.create_task(_receive(socket, codec))
    change = asyncio.create_task(updates.get())
    try:
        while True:
            done, _ = await asyncio.wait((incoming,change,*((listener,) if listener else ())),
                                         timeout=max(0,heartbeat-clock()),return_when=asyncio.FIRST_COMPLETED)
            if listener in done:
                # Normal renewal has stopped claims but the worker still
                # owns its media drain. An actual failed send is a broken
                # transport, not a permanently saturated healthy socket.
                listener.result()
                listener=None
            if incoming in done:
                frame = incoming.result()
                if router is not None and router.message(frame):
                    pass
                elif frame == {"type": "pong"} and waiting:
                    waiting = False
                    heartbeat = clock() + _PING_INTERVAL
                elif frame == {"type": "ping"}:
                    await send({"type": "pong"})
                else:
                    last = await _request(send, service, link, frame, last)
                    if last is None:
                        return
                incoming = asyncio.create_task(_receive(socket, codec))
            if change in done:
                area = change.result()
                if area not in ("chat", "work", "all"):
                    raise ConnectionError
                frame = await run_in_threadpool(_changed, service, link, area, sequence + 1)
                if "inbox" in frame:
                    sequence += 1
                await send(frame)
                change = asyncio.create_task(updates.get())
            if clock() >= heartbeat:
                if waiting:
                    raise TimeoutError
                await send({"type": "ping"})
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
        if link.get("capabilities") == ["screen-request"]:
            from . import cloud_screen
            await _send(socket, await run_in_threadpool(cloud_screen.request, service, link))
            return await socket.close()
        if link.get("capabilities") == ["screen"]:
            from . import cloud_screen
            return await cloud_screen.publish(socket, service, link)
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
