"""Owner portal stream. Hints invalidate views. Only the HTTP handler reads or writes them."""
import asyncio
import json
import logging
import time
from urllib.parse import urlencode

from fastapi import Request, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool

from . import cloud


_FRAME_LIMIT = 16384
_PING_INTERVAL = 20
_PONG_TIMEOUT = 15
_SEND_TIMEOUT = 10
_COALESCE = .05


class _Close(Exception):
    def __init__(self, code):
        self.code = code


def _session(socket):
    headers = socket.headers
    origin = "https://" + headers.get("host","").lower()
    cookies = headers.getlist("cookie")
    names = [part.split("=",1)[0].strip() for line in cookies for part in line.split(";")]
    token = socket.cookies.get(cloud.SESSION)
    if (socket.scope["scheme"]!="wss" or socket.scope["path"]!="/api/studio"
            or socket.scope["query_string"]!=b"op=stream"
            or "authorization" in headers or "sec-websocket-protocol" in headers
            or len(headers.getlist("host"))!=1 or headers.getlist("origin")!=[origin]
            or names.count(cloud.SESSION)!=1 or names.count(cloud.NONCE)>1 or not token):
        raise _Close(1008)
    return origin,token


def _frame(message, last):
    raw = message.get("text")
    if not isinstance(raw,str) or message.get("bytes") is not None:
        raise _Close(1008)
    try:
        if len(raw)>_FRAME_LIMIT or len(raw.encode())>_FRAME_LIMIT:
            raise _Close(1009)
        frame = json.loads(raw,parse_constant=cloud._invalid,object_pairs_hook=cloud._unique)
    except (ValueError,RecursionError):
        raise _Close(1008) from None
    if frame=={"type":"pong"}:
        return frame
    if (not isinstance(frame,dict) or frame.get("type")!="request"
            or type(frame.get("id")) is not int or not last<frame["id"]<2**53):
        raise _Close(1008)
    return frame


async def _request(socket, handle, frame):
    """Recreate the same-origin request, with no client control over headers or routing."""
    op = frame.get("op")
    query = {"op":op}
    raw = b""
    headers = [(k,v) for k,v in socket.headers.raw if k in (b"host",b"origin",b"cookie")]
    headers.append((b"x-studio-request",b"1"))
    extra = frame.keys()-{"type","id","op"}
    write = op in ("message","group-message","channel-post")
    if write:
        body = frame.get("body")
        if (extra!={"body"} or not isinstance(body,dict) or "media" in body or "analyze" in body
                or body.get("direct",False) is not False):
            return cloud.error(400,"Invalid request.")
        try:
            raw = json.dumps(body,ensure_ascii=False,allow_nan=False,separators=(",",":")).encode()
        except (ValueError,RecursionError):
            return cloud.error(400,"Invalid request.")
        headers.append((b"content-type",b"application/json"))
    elif op in ("messages","conversation","session","snapshot","channel-list","channel-read"):
        allowed = {"member","before"} if op in ("messages","conversation","channel-read") else set()
        if op in ("conversation","channel-read"):
            allowed.add("root")
        if extra-allowed or any(not isinstance(frame[key],str) for key in extra):
            return cloud.error(400,"Invalid query.")
        query.update((k,frame[k]) for k in extra)
    else:
        return cloud.error(404,"Unknown operation.")
    try:
        params = urlencode(query).encode("ascii")
    except UnicodeError:
        return cloud.error(400,"Invalid query.")

    async def receive():
        return {"type":"http.request","body":raw,"more_body":False}

    scope = dict(type="http",scheme="https",path="/api/studio",method="POST" if write else "GET",
                 headers=headers,query_string=params)
    return await handle(Request(scope,receive))


async def _stream(socket, handle, updates, validate):
    loop = asyncio.get_running_loop()

    async def send(frame):
        await validate()
        async with asyncio.timeout(_SEND_TIMEOUT):
            if frame["type"]=="ready":
                await socket.accept()
            await socket.send_json(frame)

    await send({"type":"ready"})
    # Serialize requests and sends. Keep only one receive, one notification
    # and a merged hint, including while a database operation is in progress.
    last = 0
    awaiting = False
    heartbeat = loop.time()+_PING_INTERVAL
    area = None
    flush = float("inf")
    incoming = asyncio.create_task(socket.receive())
    change = asyncio.create_task(updates.get())
    try:
        while True:
            timeout = max(0,min(heartbeat,flush)-loop.time())
            done,_ = await asyncio.wait((incoming,change),timeout=timeout,
                                        return_when=asyncio.FIRST_COMPLETED)
            if incoming in done:
                event = incoming.result()
                if event["type"]=="websocket.disconnect":
                    return
                frame = _frame(event,last)
                await validate()
                if frame["type"]=="pong":
                    if not awaiting:
                        raise _Close(1008)
                    awaiting = False
                    heartbeat = loop.time()+_PING_INTERVAL
                else:
                    last = frame["id"]
                    response = await _request(socket,handle,frame)
                    await send(dict(type="reply",id=last,status=response.status_code,
                                    data=json.loads(response.body)))
                incoming = asyncio.create_task(socket.receive())
            if change in done:
                value = change.result()
                if value not in ("chat","work","all"):
                    raise _Close(1011)
                if not area:
                    flush = loop.time()+_COALESCE
                area = value if area in (None,value) else "all"
                change = asyncio.create_task(updates.get())
            if loop.time()>=heartbeat:
                if awaiting:
                    raise _Close(1001)
                await send({"type":"ping"})
                awaiting = True
                heartbeat = loop.time()+_PONG_TIMEOUT
            if loop.time()>=flush:
                await send(dict(type="changed",area=area))
                area,flush = None,float("inf")
    finally:
        incoming.cancel()
        change.cancel()
        await asyncio.shield(asyncio.gather(incoming,change,return_exceptions=True))


async def serve(socket: WebSocket, get_service, handle):
    """A socket belongs to one validated account and one deployment for its entire life."""
    from . import cloud_updates
    try:
        origin,token = _session(socket)
        service = await run_in_threadpool(get_service)

        def principal():
            if get_service() is not service or origin not in (service.config.origin,service.config.alias):
                raise _Close(1008)
            user = service.identity.validate(token)
            if not user or user.expires_at<=time.time():
                raise _Close(4401)
            actor = None
            if user.role != "owner":
                from . import cloud_people
                actor = cloud_people.actor(user,service)
                if not actor:
                    raise _Close(4401)
            return user.email,user.role,user.expires_at,user.fresh_until,actor

        original = await run_in_threadpool(principal)

        async def validate():
            if await run_in_threadpool(principal)!=original:
                raise _Close(4401)

        async with cloud_updates.listen(service,original[-1]) as updates:
            await _stream(socket,handle,updates,validate)
        return
    except WebSocketDisconnect:
        return
    except _Close as stop:
        code = stop.code
    except (ConnectionError,TimeoutError):
        # The client can resume with HTTP and reconnect to a new listener.
        code = 1011
    except Exception:
        logging.getLogger(__name__).error("Portal stream unavailable.")
        code = 1011
    try:
        await asyncio.wait_for(socket.close(code),_SEND_TIMEOUT)
    except (WebSocketDisconnect,OSError):
        pass
