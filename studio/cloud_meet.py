"""Optional dedicated voice host. Attendee and the audio listener stay on loopback.

Run one worker on trusted infrastructure, separate from the Vercel web function.
Invited members each have a distinct participant, Live socket and notebook.
"""
import asyncio
import contextlib
from base64 import b64decode, b64encode
from contextlib import asynccontextmanager
from dataclasses import replace
import json
import logging
import os
import re
import secrets
import signal
import time

from . import cloud_calendar, cloud_voice, org_store as store
from .attendee import Attendee

LOG=logging.getLogger(__name__)
_JOINED=("joined_recording","joined_not_recording")
_DONE=("leaving","post_processing","ended","data_deleted")
_DEPART=object()


@asynccontextmanager
async def sdk(key):
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient
    async with AsyncOpenAI(api_key=key,base_url="https://api.openai.com/v1",timeout=10,max_retries=0,
                          http_client=DefaultAsyncHttpxClient(follow_redirects=False,trust_env=False)) as client:
        # The SDK can reconnect the same session. Never create a second participant
        # or replay a delegated task to recover missing audio.
        async with client.live.connect(max_retries=2,initial_delay=.25,max_delay=1,
                websocket_connection_options={"proxy":None,"open_timeout":7,"close_timeout":2}) as live:
            yield live


class Lobby:
    """A single-use local socket address per bot. An event ID is never an access token."""
    def __init__(self, origin):
        if not re.fullmatch(r"(?:wss://[a-zA-Z0-9.-]+|ws://127\.0\.0\.1)(?::\d{1,5})?",origin):
            raise ValueError("Use a private WSS origin or loopback.")
        self.origin=origin
        self.slots={}

    @asynccontextmanager
    async def slot(self):
        path="/studio-audio/"+secrets.token_urlsafe(32)
        connected=asyncio.get_running_loop().create_future()
        self.slots[path]=connected
        try:
            yield self.origin+path,connected
        finally:
            self.slots.pop(path,None)
            if connected.done() and not connected.cancelled():
                await connected.result().close()

    async def accept(self, socket):
        pending=self.slots.pop(socket.request.path,None)
        if not pending or pending.done():
            await socket.close(code=1008)
            return
        pending.set_result(socket)
        await socket.wait_closed()


def audio(event, bot):
    if (event.get("trigger")!="realtime_audio.mixed" or event.get("bot_id")!=bot
            or event.get("data",{}).get("sample_rate")!=24000):
        raise ValueError("Unexpected participant stream.")
    chunk=event["data"]["chunk"]
    raw=b64decode(chunk,validate=True)
    if not raw or len(raw)>48000 or len(raw)%2 or raw.startswith(b"RIFF"):
        raise ValueError("Expected raw PCM16.")
    return chunk


class Floor:
    """Shared room state. Track each attendee's window and give one member the floor."""
    def __init__(self):
        self.speaker=None
        self.until=0
        self.limits={}
        self.reserved=set()

    def other(self,actor):
        return self.speaker!=actor and time.monotonic()<self.until

    def claim(self,actor,chunk):
        return self.claim_frame(actor,b64decode(chunk,validate=True))

    def claim_frame(self,actor,frame):
        if self.other(actor):
            return False
        if not frame or len(frame)%2:
            return False
        if not any(frame):
            return False
        now=time.monotonic()
        self.speaker=actor
        self.until=max(now,self.until-.18)+len(frame)/48000+.18
        return True


class _ForwardedAudio:
    """Per-participant speech windows. Never infer delivery from the current speaker."""
    def __init__(self):
        self.started=time.monotonic()
        self.cursor=0
        self.windows=[]
        self.input_end=0

    def heard(self,event):
        # Input and output transcripts share the Live session clock. An
        # intervening question separates replies even when PCM arrives late.
        self.input_end=max(self.input_end,event.end_ms)

    def record(self,event,size,sent,arrived):
        start,end=getattr(event,"start_ms",None),getattr(event,"end_ms",None)
        timed=start is not None and end is not None
        if not timed:
            # Primary PCM is untimed. Prefer a session boundary, otherwise
            # estimate from arrival and queued 24 kHz mono PCM16 duration.
            start=self.cursor
            if self.input_end>self.cursor:
                start=self.input_end
            elif self.cursor:
                start=max(self.cursor,int((arrived-self.started)*1000))
            end=start+size/48
        self.cursor=end
        if self.windows and self.windows[-1][1] is None:
            if sent and not timed:
                return
            self.windows[-1][1]=start
        if sent:
            # Timestamped chunks prove only their own range. An untimed run
            # remains open until the first suppressed chunk of this stream.
            until=end if timed else None
            if self.windows and self.windows[-1][1]==start:
                self.windows[-1][1]=until
            else:
                self.windows.append([start,until])

    def includes(self,event):
        if event.end_ms<=event.start_ms:
            return False
        for start,end in reversed(self.windows):
            if start<=event.start_ms:
                return end is None or event.end_ms<=end
        return False


async def _first(*actions):
    jobs=[asyncio.create_task(f) for f in actions]
    try:
        finished,_=await asyncio.wait(jobs,return_when=asyncio.FIRST_COMPLETED)
        for task in finished:
            task.result()
    finally:
        for task in jobs:
            task.cancel()
        await asyncio.gather(*jobs,return_exceptions=True)


async def relay(socket,live,bot,actor,floor,record,*,confirmed=None):
    """Forward audio immediately. Database and tool I/O run off the media path."""
    queue=asyncio.Queue(maxsize=32)
    forwarded=_ForwardedAudio()
    lines=[]
    seen=set()
    draining=False
    clean_close=False
    last_output=None
    announced=False
    async def input_audio():
        async for raw in socket:
            chunk=audio(json.loads(raw),bot)
            if floor.other(actor):
                # Keep the input clock continuous while suppressing another tile's echo.
                chunk=b64encode(bytes(len(b64decode(chunk)))).decode("ascii")
            await live.send({"type":"session.input_audio.append","audio":chunk})

    def submit(tools=None,**usage):
        nonlocal announced
        batch=[r for r in lines if r["text"].strip()]
        lines.clear()
        if last_output is not None and not draining:
            talking=time.monotonic()-last_output<1.5
            if talking or announced:
                usage["speaking"]=talking
                announced=talking
        if batch or tools or usage:
            queue.put_nowait(dict(lines=batch,tools=tools or [],**usage))

    async def heartbeat():
        pulse=time.monotonic()+12
        while True:
            await asyncio.sleep(2)
            if time.monotonic()>=pulse:
                pulse=time.monotonic()+12
                submit(responses=[])
            else:
                submit()

    async def output_audio():
        nonlocal clean_close,last_output,announced
        async for event in live:
            if event.type=="session.output_audio.delta":
                arrived=time.monotonic()
                frame=b64decode(event.delta,validate=True)
                sent=not draining and floor.claim_frame(actor,frame)
                if sent:
                    await socket.send(json.dumps(dict(bot_id=bot,trigger="realtime_audio.bot_output",
                        data=dict(chunk=event.delta,sample_rate=24000)),separators=(",",":")))
                    last_output=time.monotonic()
                    if not announced and not queue.full():
                        queue.put_nowait(dict(lines=[],tools=[],speaking=True))
                        announced=True
                forwarded.record(event,len(frame),sent,arrived)
            elif event.type in ("session.input_transcript.delta","session.output_transcript.delta"):
                if event.event_id in seen or not event.delta:
                    continue
                seen.add(event.event_id)
                role="user" if event.type=="session.input_transcript.delta" else "assistant"
                if role=="user":
                    forwarded.heard(event)
                elif not forwarded.includes(event):
                    continue
                part=lines[-1] if lines else None
                if (not part or part["role"]!=role or len(part["text"])+len(event.delta)>1800
                        or event.start_ms<part["from"] or event.start_ms-part["to"]>900):
                    if len(lines)>=12:
                        submit()
                    part={"id":event.event_id,"role":role,"text":"","from":event.start_ms,"to":event.end_ms}
                    lines.append(part)
                part["text"]+=event.delta
                part["to"]=max(part["to"],event.end_ms)
            elif event.type=="response.event" and event.event.get("type")=="response.output_item.done":
                item=event.event["item"]
                if not draining and item["type"]=="function_call" and item["call_id"] not in seen:
                    seen.add(item["call_id"])
                    submit([item])
            elif event.type=="response.event" and event.event.get("type") in (
                    "response.completed","response.incomplete","response.failed"):
                response=event.event.get("response") or {}
                usage=response.get("usage") or {}
                if response.get("id"):
                    submit(responses=[dict(id=response["id"],inputs=usage.get("input_tokens"),
                        outputs=usage.get("output_tokens"),
                        cached=(usage.get("input_tokens_details") or {}).get("cached_tokens"))])
            elif event.type in ("session.usage.updated","session.closed"):
                final=event.type=="session.closed"
                seconds=getattr(getattr(event,"usage",None),"seconds",None)
                if seconds is not None:
                    submit(seconds=seconds,terminal=final)
                if final:
                    clean_close=getattr(event,"reason","close_requested") in (
                        "close_requested","remote_hangup","expired")
                    return
            elif event.type=="error":
                detail=getattr(event,"error",None)
                if (getattr(detail,"type",None)=="invalid_request_error" or
                        getattr(detail,"code",None)=="responses_validation_failed"):
                    continue
                raise RuntimeError("Live could not continue the conversation.")

    async def persist():
        while True:
            batch=await queue.get()
            try:
                if draining:
                    batch["tools"]=[]
                result=await asyncio.to_thread(record,batch)
                for event in result["events"]:
                    if draining:
                        break
                    await live.send(event)
            finally:
                queue.task_done()

    recorder=asyncio.create_task(persist())
    reader=asyncio.create_task(output_audio())
    sources=[asyncio.create_task(fn()) for fn in (input_audio,heartbeat)]
    try:
        done,_=await asyncio.wait([reader,recorder,*sources],return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
    finally:
        # Stop transmitting audio immediately, even on cancellation by the
        # invitation watcher. Keep the reader alive for the last receipt.
        draining=True
        for task in sources:
            task.cancel()
        try:
            if not reader.done() and not recorder.done():
                with contextlib.suppress(TimeoutError,ConnectionError,RuntimeError):
                    async with asyncio.timeout(1.5):
                        await live.send(dict(type="session.close"))
                        await asyncio.shield(reader)
            reader.cancel()
            await asyncio.gather(reader,*sources,return_exceptions=True)
            submit()
            if not recorder.done():
                async with asyncio.timeout(4):
                    await queue.join()
            if recorder.done() and not recorder.cancelled():
                recorder.result()
            if clean_close and confirmed is not None:
                confirmed.set()
        finally:
            reader.cancel()
            recorder.cancel()
            await asyncio.gather(recorder,reader,*sources,return_exceptions=True)


async def _status(api,path,joined):
    while True:
        current=await asyncio.to_thread(api,path)
        state=current["state"]
        if state=="fatal_error":
            raise RuntimeError("The participant service reported a failure.")
        if state in _DONE:
            return
        if state in _JOINED:
            joined.set()
        elif joined.is_set():
            return
        await asyncio.sleep(2 if joined.is_set() else .6)


async def visit(service, api, lobby, invite, floor, *, connect=sdk):
    """Wait for real admission before opening a paid Live session."""
    path=None
    normal=False
    opened=False
    confirmed=asyncio.Event()
    claim=asyncio.create_task(asyncio.to_thread(cloud_voice.reserve,service,invite.actor,invite.ticket,
                                              room=invite.room,expiry=invite.end))
    try:
        _,sector=await asyncio.shield(claim)
    except asyncio.CancelledError as exc:
        await asyncio.gather(claim,return_exceptions=True)
        if not claim.cancelled() and claim.exception() is None:
            await asyncio.to_thread(cloud_voice.end,service,invite.ticket,failed=exc.args!=(_DEPART,))
        raise
    try:
        # An edit can arrive while the reservation is still waiting for the
        # database. Once registered, later edits update the same row directly.
        floor.reserved.add(invite.ticket)
        if floor.limits.get(invite.ticket,invite.end)<invite.end:
            invite=replace(invite,end=floor.limits[invite.ticket])
            await asyncio.to_thread(cloud_voice.shorten,service,invite.ticket,invite.end)
        async with lobby.slot() as (address,connected):
            remaining=floor.limits.get(invite.ticket,invite.end)-int(time.time())
            if remaining<=0:
                return
            plan=dict(meeting_url=invite.link,bot_name=await asyncio.to_thread(_name,service,invite),
                      deduplication_key="studio-"+invite.ticket,
                      recording_settings={"format":"none"},
                      websocket_settings={"audio":{"url":address,"sample_rate":24000}},
                      automatic_leave_settings={"max_uptime_seconds":remaining,
                          "waiting_room_timeout_seconds":min(300,remaining),
                          "only_participant_in_meeting_timeout_seconds":120})
            async def request_admission():
                nonlocal path
                bot=(await asyncio.to_thread(api,"",plan))["id"]
                if not re.fullmatch(r"bot_[a-zA-Z0-9_-]+",bot):
                    raise ValueError("Missing participant ID.")
                path="/"+bot
                return bot
            # A cancelled coroutine cannot undo an in-flight HTTP POST. Recover
            # the issued participant ID before the outer cleanup runs.
            request=asyncio.create_task(request_admission())
            try:
                bot=await asyncio.shield(request)
            except asyncio.CancelledError:
                await asyncio.gather(request,return_exceptions=True)
                raise
            joined=asyncio.Event()
            async def media():
                nonlocal opened
                async with asyncio.timeout(305):
                    await joined.wait()
                    socket=await connected
                if time.time()>=floor.limits.get(invite.ticket,invite.end):
                    return
                key=await asyncio.to_thread(service.vault.for_sector,sector)
                await asyncio.to_thread(cloud_voice.preflight,service,invite.ticket,address=invite.address)
                async with connect(key) as live:
                    profile=await asyncio.to_thread(cloud_voice.preflight,service,invite.ticket,
                                                    address=invite.address,admitted=True)
                    async with asyncio.timeout(10):
                        await live.send(dict(type="session.start",session=profile))
                        first=await live.recv()
                    if first.type!="session.started":
                        raise RuntimeError("Missing Live acknowledgement.")
                    await asyncio.to_thread(cloud_voice.mark_live,service,invite.ticket,first.session.id)
                    opened=True
                    def record(batch):
                        terminal=batch.pop("terminal",False)
                        return cloud_voice.process(service,invite.ticket,batch,meeting=True,terminal=terminal)
                    await relay(socket,live,bot,invite.actor,floor,record,confirmed=confirmed)
            deadline=asyncio.timeout(max(.01,invite.end-time.time()))
            try:
                async with deadline:
                    await _first(_status(api,path,joined),media())
            except TimeoutError:
                if not deadline.expired():
                    raise
            normal=not opened or confirmed.is_set()
    except asyncio.CancelledError as exc:
        # The watcher intentionally withdrew this guest or stopped the
        # connector. Keep cancellation semantics after the bounded drain.
        normal=exc.args==(_DEPART,) and (not opened or confirmed.is_set())
        raise
    finally:
        try:
            if path:
                await asyncio.to_thread(api,path+"/leave",{})
        finally:
            floor.reserved.discard(invite.ticket)
            await asyncio.to_thread(cloud_voice.end,service,invite.ticket,failed=not normal)


def _name(service,invite):
    with store.database(service.swarm.db_path) as db:
        cloud_calendar.verify(db,invite.actor,invite.address)
        return store.member(db,invite.actor)["name"]


async def watch(service,calendar,api,lobby,stop,*,interval=20,attend=visit):
    running={}
    floors={}
    finished={}
    shortened={}
    def depart(task,reason):
        if not task.done() and not task.cancelling():
            task.cancel(reason)
    try:
        while not stop.is_set():
            now=int(time.time())
            verified=True
            try:
                events=await asyncio.to_thread(calendar.poll,now)
            except Exception:
                LOG.warning("Could not verify current invitations. Suspending participation.")
                verified=False
                events={}
            for actor,(invite,task) in tuple(running.items()):
                current=events.get(actor)
                # A duration edit alone can shorten the current authorization.
                # Never extend the original window or wait for the next poll to leave.
                same=current and replace(current,end=invite.end)==invite
                if same and current.end<invite.end and not task.done():
                    invite=current
                    running[actor]=(invite,task)
                    floor=floors[invite.room]
                    floor.limits[invite.ticket]=invite.end
                    if timer:=shortened.pop(actor,None):
                        timer.cancel()
                    shortened[actor]=asyncio.get_running_loop().call_later(
                        max(0,invite.end-time.time()),depart,task,_DEPART)
                    if invite.ticket in floor.reserved:
                        await asyncio.to_thread(cloud_voice.shorten,service,invite.ticket,invite.end)
                if task.done() or not same or time.time()>=invite.end:
                    if timer:=shortened.pop(actor,None):
                        timer.cancel()
                    depart(task,_DEPART if verified else None)
                    outcome,=await asyncio.gather(task,return_exceptions=True)
                    if isinstance(outcome,Exception):
                        LOG.warning("A voice call was interrupted. No automatic redial.")
                    finished[invite.ticket]=invite.start+cloud_voice.LENGTH
                    del running[actor]
            for actor,invite in events.items():
                if actor not in running and invite.ticket not in finished and not stop.is_set():
                    floor=floors.setdefault(invite.room,Floor())
                    running[actor]=(invite,asyncio.create_task(attend(service,api,lobby,invite,floor)))
            finished={k:v for k,v in finished.items() if v>now}
            floors={e.room:floors[e.room] for e,_ in running.values()}
            try:
                await asyncio.wait_for(stop.wait(),interval)
            except TimeoutError:
                pass
    finally:
        for timer in shortened.values():
            timer.cancel()
        for _,task in running.values():
            depart(task,_DEPART if stop.is_set() else None)
        await asyncio.gather(*(task for _,task in running.values()),return_exceptions=True)


async def main():
    from websockets.asyncio.server import serve
    from .cloud import configured_service
    if os.environ.get("CLOUD_MEET_APPROVED")!="yes":
        raise SystemExit("Meeting attendance is disabled.")
    service=configured_service()
    try:
        from .cloud_daemon import _memory_index
        service.swarm.org_index=_memory_index()
        calendar=cloud_calendar.Calendar(service.config.owner,service.swarm.db_path,
                                         os.environ["CLOUD_CALENDAR_KEYFILE"])
        api=Attendee(int(os.getenv("STUDIO_ATTENDEE_PORT","8000")),os.environ["STUDIO_ATTENDEE_KEY"])
        port=int(os.getenv("CLOUD_MEET_PORT","8164"))
        lobby=Lobby(os.getenv("CLOUD_MEET_SOCKET_ORIGIN",f"ws://127.0.0.1:{port}"))
        stop=asyncio.Event()
        for sig in (signal.SIGTERM,signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig,stop.set)
        async with serve(lobby.accept,"127.0.0.1",port,origins=[None],max_size=131072,close_timeout=2):
            await watch(service,calendar,api,lobby,stop)
    finally:
        service.pool.close()


if __name__=="__main__":
    asyncio.run(main())
