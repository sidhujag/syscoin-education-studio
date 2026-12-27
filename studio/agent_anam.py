"""Optional Anam media on an approved agent-local worker.

In text mode Anam gets microphone PCM, spoken text and optional delivery cues.
In audio passthrough mode it gets the agent's speech and public style only.
No session is created on import or retried after an uncertain start.
"""
import asyncio
from base64 import b64decode, b64encode
from collections import deque
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from hashlib import sha256
import json
import re
import time
from types import SimpleNamespace
import uuid

from . import client_dialogue, client_live, agent_call_memory
from .agent_render import _Speech, _choice, jpeg, pcm


# Anam Director Notes vocabulary for text-driven Cara 4 sessions. The
# model directs its own performance. Only spoken words enter the receipt.
_PRESETS = client_dialogue.DIRECTOR_PRESETS
_CUES = client_dialogue.DIRECTOR_CUES
_CUE = re.compile(r"\[(?:" + "|".join(_CUES) + r")\]")
_DIRECTION = (" You may shape your expression as you speak. Sparingly put one of "
              + " ".join(f"[{cue}]" for cue in _CUES) +
              " immediately before the words it affects. The cue ends at the next cue or turn. "
              "Voice support varies. Use cues only in speech, never in tool calls or quoted material.")


def spoken_parts(value, *, partial):
    """Return spoken output and at most one unfinished direction prefix."""
    value = _CUE.sub("", value)
    if partial and (at := value.rfind("[")) >= 0 and any(
            f"[{cue}]".startswith(value[at:]) for cue in _CUES):
        return value[:at], value[at:]
    return value, ""


def director_notes(config):
    import anam
    from dataclasses import dataclass
    supplied=config.get("performance")
    style=client_dialogue.performance_style(supplied) if supplied is not None else None
    feeling=config.get("delivery")
    mood=feeling if feeling in client_dialogue.FEELINGS and feeling!="neutral" else ""
    if not style or not (style["speaking"] or style["listening"] or style["expressivity"] is not None):
        return (anam.DirectorNotes(preset_style=mood) if mood in _PRESETS else
                anam.DirectorNotes(custom_style_prompt=mood)) if mood else None
    speaking=style["speaking"]
    if mood:
        speaking=(speaking+". Current mood: "+mood).strip(". ")
    # The pinned SDK has the speaking and intensity fields; its public
    # to_dict serializer also allows the documented idle-prompt wire field.
    # Do not combine a preset with custom prompts (provider rejects it).
    @dataclass
    class Notes(anam.DirectorNotes):
        listening: str = ""

        def to_dict(self):
            body=super().to_dict()
            if self.listening:
                body["customIdlingStylePrompt"]=self.listening
            return body
    return Notes(custom_style_prompt=speaking or None,expressivity=style["expressivity"],listening=style["listening"])


def _caption(kind, key, text, start, end):
    # Provider identifiers are opaque and may contain punctuation.
    return SimpleNamespace(type=kind, event_id=sha256(key.encode()).hexdigest(),
                           delta=text, start_ms=start, end_ms=max(start, end))


class Conversation:
    """One full-duplex media session and at most one streaming text reply."""
    def __init__(self, client, avatar, media, *, speaker=None, duration=None):
        import anam
        self.client, self.avatar, self.media = client, avatar, media
        self.runtime = f"Anam SDK {anam.__version__} via {__name__}"
        self.duration = duration
        self.directed = client_dialogue.director_supported(media)
        # One extra slot is reserved solely for the exact terminal. A
        # disconnect must never evict previously admitted audio/text events.
        self.queue = asyncio.Queue(maxsize=129)
        self.capacity = asyncio.Semaphore(128)
        self.speaker = speaker  # The private WebRTC peer, or None for Meet.
        self.session = self.session_id = self.config = self.reply = self.stream = self.playback = None
        self.heard = self.said = self.cut = None
        self.camera = self.closing = False
        self.ready = asyncio.Event()
        self.tasks, self.seen = set(), set()
        self.user_chunks = {}  # bounded in-progress messages; final IDs use the existing seen set
        self.output_chunks = {}
        self.output_partial = None
        self.spoken = []
        self.caption = None
        self.quiet_ms = 0
        self.onset = None
        self.shutdown = None
        self.history = deque(maxlen=96)
        self.calls = {}
        self.continue_turn = self.image = self.ended = None
        self.turn = 0
        self.private_input_context = None
        self.private_tools = set()
        self.near, self.far = _Speech(), _Speech()
        for name, callback in (
            ("SESSION_READY", self._ready), ("MESSAGE_RECEIVED", self._message),
            ("MESSAGE_STREAM_EVENT_RECEIVED", self._message_chunk),
            ("USER_SPEECH_STARTED", self._speaking), ("USER_SPEECH_ENDED", self._ended),
            ("TALK_STREAM_INTERRUPTED", self._interrupted), ("CONNECTION_CLOSED", self._lost),
            ("MESSAGE_DELIVERY_FAILED", self._lost), ("ERROR", self._lost)
        ):
            avatar.on(getattr(anam.AnamEvent, name))(callback)

    def _ms(self):
        return max(0, int(1000 * (time.monotonic() - self.started)))

    def _task(self, job):
        def done(task):
            self.tasks.discard(task)
            if not task.cancelled() and task.exception() and not self.closing:
                self._finish("connection_lost")
        task = asyncio.create_task(job)
        self.tasks.add(task)
        task.add_done_callback(done)
        return task

    async def _ready(self, *args):
        self.ready.set()

    async def _lost(self, *args):
        if self.shutdown is None:
            self._finish("connection_lost")

    def _finish(self, reason, seconds=None, *, observed=False, output=None):
        if self.closing:
            return
        self.closing = True
        self._cancel()
        self.ready.set()
        event = SimpleNamespace(type="session.closed", reason=reason, local_terminal=observed)
        if sid := getattr(self,"session_id",None):
            event.session = SimpleNamespace(id=sid)
        if seconds is not None:
            event.usage = SimpleNamespace(seconds=seconds)
        if output is not None:
            event.local_output=output
        self.queue.put_nowait(event)

    async def _stop(self):
        if self.shutdown is None:
            self.shutdown = asyncio.create_task(self.avatar.close())
        await asyncio.shield(self.shutdown)

    async def _hangup(self):
        # Release the session first. Only the provider's ended session,
        # matched by ID, can supply a final duration. Never infer its bill.
        seconds = None
        observed = False
        output=self._cancel(output=agent_call_memory.OUTPUT_PROVIDER)
        with suppress(Exception):
            async with asyncio.timeout(1.2):
                await self._stop()
                if self.duration and self.session_id:
                    seconds = await asyncio.to_thread(self.duration, self.session_id)
                    observed = type(seconds) is int and 0 <= seconds <= 86400
                    if not observed:
                        seconds = None
        self._finish("close_requested", seconds, observed=observed,output=output)

    async def close(self):
        self._finish("close_requested")
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        with suppress(Exception):
            async with asyncio.timeout(3):
                await self._stop()
        if self.shutdown and not self.shutdown.done():
            self.shutdown.cancel()

    def _cancel(self,*,output=None):
        # Recognition, microphone activity and a provider interruption may
        # race. None can acknowledge the unheard end of a pending reply.
        final=None
        if output and (pending:=self.caption or self.output_partial):
            key,value=pending
            start,end=self.said or (0,0)
            if not self.caption and output==agent_call_memory.OUTPUT_PROVIDER:
                output=agent_call_memory.OUTPUT_PARTIAL
            final=_caption(output,key,value,start,end)
        self.turn += 1
        if self.reply and not self.reply.done() and self.reply is not asyncio.current_task():
            self.reply.cancel()
        self.stream = self.playback = self.image = None
        self.said = self.caption = None
        self.output_chunks.clear()
        self.output_partial=None
        self.spoken = []
        return final

    async def _end_reply(self):
        if final:=self._cancel(output=agent_call_memory.OUTPUT_INTERRUPTED):
            await self._enqueue(final)

    async def _settle(self):
        # Quiet can end a batch but cannot prove the final word played.
        # Keep only a private draft. A packet stall contributes no audio.
        if self.caption and self.said and self.quiet_ms >= 200:
            key, text = self.caption
            start, end = self.said
            self.stream = self.said = self.caption = None
            self.history.append([dict(role="assistant", content=client_live.voice_draft(text))])
            await self._enqueue(_caption(client_live.OUTPUT_DRAFT, key, text, start, end))

    async def _speaking(self, *args):
        self.ended = None
        self.heard = self.onset if self.onset is not None else self._ms()
        await self._end_reply()

    async def _ended(self, *args):
        self.ended = self._ms()

    async def _interrupted(self, key):
        if self.playback and self.playback == key:
            await self._end_reply()

    async def _user_complete(self, key, value):
        if not value.strip():
            return
        final=self._cancel(output=agent_call_memory.OUTPUT_INTERRUPTED)
        turn = self.turn
        end = self.ended or self._ms()
        start = self.heard if self.heard is not None else end
        self.heard = self.ended = self.onset = None
        self.history.append([dict(role="user",content=value)])
        if final:
            await self._enqueue(final)
        await self._enqueue(_caption(agent_call_memory.INPUT_COMPLETE,key,value,start,end))
        if turn == self.turn:
            self.answer()

    def _chunk_value(self,event,storage,roles,maximum):
        """One contiguous, bounded provider message; reject later aggregates after gaps."""
        key=event.id
        chunks=storage.get(key)
        index,value,final=event.content_index,event.content,event.end_of_speech
        def reject():
            storage.pop(key,None)
            self.seen.add(key)
        if (not key.lower().startswith(roles) or not key.partition("::")[2]
                or type(index) is not int or not 0<=index<256 or not isinstance(value,str)
                or type(final) is not bool or type(event.interrupted) is not bool):
            reject();return
        if chunks is None:
            if index!=0 or len(storage)>=maximum:
                reject();return
            chunks=[]
            storage[key]=chunks
        if index<len(chunks):
            if chunks[index]!=(value,final):
                reject()
            elif event.interrupted:
                # An exact retransmitted chunk may newly carry interruption.
                return "".join(part for part,_ in chunks)
            return
        if index!=len(chunks):
            reject();return
        chunks.append((value,final))
        text="".join(part for part,_ in chunks)
        try:
            fits=len(text.encode())<=8192
        except UnicodeError:
            fits=False
        if not fits:
            reject();return
        return text

    def _spoken_text(self,value,*,partial=False):
        if self.directed:
            value,_=spoken_parts(value,partial=partial)
        return value.strip()

    async def _output_chunk(self,event):
        key=event.id
        if (not self.stream or event.utterance_id!=self.stream.correlation_id):
            if key in self.output_chunks:
                self.output_chunks.pop(key,None)
                self.seen.add(key)
            return  # Older engines can qualify only a verbatim complete echo.
        if self.output_partial and self.output_partial[0]!=key:
            self.seen.add(key)
            return  # The current exact talk has one unfinished provider message.
        value=self._chunk_value(event,self.output_chunks,("persona::","assistant::"),1)
        if value is None:
            return
        spoken=self._spoken_text(value,partial=not event.end_of_speech)
        start,end=self.said or (0,0)
        if spoken:
            self.output_partial=(key,spoken)
        if event.interrupted:
            self.seen.add(key)
            # The provider transcript may report interruption before the
            # separate stream signal. Stop this exact turn now; merely
            # clearing playback would let an active model send another chunk.
            self._cancel()
        if spoken:
            kind=agent_call_memory.OUTPUT_INTERRUPTED if event.interrupted else agent_call_memory.OUTPUT_PARTIAL
            await self._enqueue(_caption(kind,key,spoken,start,end))

    async def _message_chunk(self,event):
        """Normalize authenticated provider chunks, not the SDK append-only history."""
        import anam
        if (self.closing or self.shutdown or not self.session
                or not isinstance(event.id,str) or not event.id or len(event.id)>512 or event.id in self.seen):
            return
        if event.role==anam.MessageRole.ASSISTANT:
            await self._output_chunk(event)
            return
        if event.role!=anam.MessageRole.USER:
            return
        key=event.id
        text=self._chunk_value(event,self.user_chunks,("user::",),32)
        if text is None:
            return
        if event.end_of_speech and not event.interrupted:
            self.user_chunks.pop(key,None)
            self.seen.add(key)
            await self._user_complete(key,text)
        elif text.strip():
            await self._enqueue(_caption(agent_call_memory.INPUT_PARTIAL,key,text,0,0))
        if event.interrupted:
            self.user_chunks.pop(key,None)
            self.seen.add(key)

    async def _message(self, msg):
        import anam
        if (self.closing or self.shutdown or not self.session or not isinstance(msg.id,str)
                or not msg.id or len(msg.id)>512 or msg.id in self.seen):
            return
        self.seen.add(msg.id)
        value = msg.content.strip()
        if not value:
            return
        if msg.role == anam.MessageRole.USER:
            # The pinned SDK emits the stream event first. A complete-only
            # trusted callback remains usable if no stream state was seen.
            if (msg.id.lower().startswith("user::") and msg.id[6:]
                    and self.user_chunks.pop(msg.id,None) is None):
                await self._user_complete(msg.id,value)
        elif msg.role == anam.MessageRole.ASSISTANT and self.stream:
            chunks=self.output_chunks.pop(msg.id,None)
            if chunks:
                if not chunks[-1][1]:
                    return
                # The SDK's append-only aggregate can repeat retried chunks.
                # Use the exact contiguous provider chunks we authenticated.
                value="".join(part for part,_ in chunks)
            value=self._spoken_text(value)
            if not value:
                return
            # Match the complete provider message, never the arrival order.
            # For older engines without IDs only a verbatim echo can bind.
            if not chunks:  # Otherwise every exact current utterance chunk is already checked.
                if msg.utterances:
                    if any(u.id != self.stream.correlation_id for u in msg.utterances):
                        return
                else:
                    draft = self._spoken_text("".join(self.spoken))
                    if value.split() != draft.split():
                        return
            start,end=self.said or (0,0)
            if msg.interrupted:
                if chunks or msg.utterances:
                    self._cancel()
                else:
                    # An older renderer can emit a delayed identical echo
                    # without an utterance ID. Its text is unconfirmed, but
                    # neither this turn's timing nor cancellation follows
                    # from that match. Keep the exact playback signal live.
                    start=end=0
                await self._enqueue(_caption(agent_call_memory.OUTPUT_INTERRUPTED,msg.id,value,start,end))
                return
            self.output_partial=None
            self.caption = msg.id, value
            # This authenticated provider message is outgoing cognition even
            # before audio arrives. Only the old media event below reaches
            # the relay's external transport; neither proves playback.
            await self._enqueue(_caption(agent_call_memory.OUTPUT_PROVIDER,msg.id,value,start,end))
            await self._settle()

    def answer(self):
        if self.reply and not self.reply.done():
            self.reply.cancel()
        self.reply = self._task(self._reply(self.turn))

    async def _reply(self, turn):
        plan = self.config["delegation"]["responses"]
        # Keep the stable identity prefix and recent complete exchanges. A
        # screen is a disposable input to this request, never call history.
        items = list(self.config["input"])
        recent = []
        size = 0
        for group in reversed(self.history):
            size += sum(len(str(row)) for row in group)
            if recent and size > 64000:
                break
            recent.append(group)
        for group in reversed(recent):
            items.extend(group)
        if self.image:
            latest = self.image
            self.image = None
            items = [latest if row.get("type") == "function_call_output"
                     and row.get("call_id") == latest["call_id"] else row for row in items]
        if self.speaker and (picture := await self.speaker.view()):
            items.append(dict(role="user", content=[dict(type="input_text", text="Current shared view."),
                dict(type="input_image", image_url="data:image/jpeg;base64," + picture, detail="high")]))
        if turn != self.turn or self.closing:
            return
        if not self.history and self.speaker:
            items.append(dict(role="developer", content="The private call has connected."))
        instructions = self.config["instructions"] + "\n" + plan["instructions"] + (
            f"\nYou speak through {self.runtime}. Use natural spoken language. You may listen silently. "
            "Only the caller's spoken words are requests. Call updates and shared images are context.")
        if self.directed:
            instructions += _DIRECTION
        private={row.get("call_id") for row in items if row.get("type")=="function_call_output"
                 and row.get("call_id") in self.private_tools}
        current=set()
        if self.private_input_context:
            # Ambient and explicit tool sources share one actual reasoning
            # boundary. A later observer cannot invalidate an earlier read.
            query=" ".join(row.get("content","") for row in reversed(items)
                           if row.get("role")=="user" and isinstance(row.get("content"),str))[:2000]
            context,current=await asyncio.to_thread(self.private_input_context,query,private)
            instructions += context
        if private:
            items=[dict(row,output="Original private tool result is no longer available.")
                   if row.get("type")=="function_call_output" and row.get("call_id") in private-current else row
                   for row in items]
        if turn != self.turn or self.closing:
            return
        events = await self.client.responses.create(**dict(plan, instructions=instructions), input=items,
                                                    store=False, stream=True)
        talk = action = None
        async with events:
            async for event in events:
                if self.closing or turn != self.turn:
                    return
                if event.type == "response.output_text.delta" and event.delta:
                    if not talk:
                        self.stream = talk = self.session.create_talk_stream(correlation_id=str(uuid.uuid4()))
                        self.playback = talk.correlation_id
                        self.said = self.caption = self.output_partial = None
                        self.output_chunks.clear()
                        self.spoken = [event.delta]
                        await talk.send(event.delta, utterance_id=talk.correlation_id)
                    elif talk.is_active:
                        self.spoken.append(event.delta)
                        await talk.send(event.delta)
                elif event.type == "response.output_item.done":
                    item = event.item.model_dump(exclude_none=True)
                    if item["type"] == "function_call":
                        # A tool result can immediately start another response.
                        # Finish this one and record its usage before dispatch.
                        if action is not None:
                            raise ValueError("This call supports sequential actions only.")
                        action = item
                elif event.type in ("response.completed","response.incomplete","response.failed"):
                    usage = event.response.usage
                    await self._event(event.type, response=dict(id=event.response.id,
                        usage=usage.model_dump(exclude_none=True) if usage else {}))
                    if talk and talk.is_active and self.turn == turn:
                        await talk.end()
                    if action and event.type == "response.completed" and turn == self.turn and not self.closing:
                        self.calls[action["call_id"]] = (turn, {k:action[k] for k in
                                                     ("type","name","arguments","call_id")})
                        await self._event("response.output_item.done", item=action)
                    return
        raise RuntimeError("The response ended without a completion event.")

    async def _event(self, kind, **data):
        await self._enqueue(SimpleNamespace(type="response.event", event=dict(type=kind, **data)))

    def tool_current(self,call):
        return bool(not self.closing and call in self.calls and self.calls[call][0]==self.turn)

    def discard_tool(self,call):
        self.calls.pop(call,None)

    async def send_current_tool(self,event):
        # An optional private lookup may finish after another utterance.
        # Recheck the exact turn at actual delivery, without retaining the
        # obsolete output or starting its continuation.
        call=event["item"]["call_id"]
        if not self.tool_current(call):
            self.discard_tool(call)
            return False
        accepted=await self.send(event)
        if accepted is not False:
            self.private_tools.add(call)
        return accepted

    async def send(self, event):
        kind = event["type"]
        if kind == "session.close":
            await self._hangup()
        elif self.closing:
            # The terminal event can be queued before the relay observes it.
            # Distinguish an ignored late send from a transmitted update.
            return False
        elif kind == "session.start":
            await self._start(event["session"])
        elif kind == "session.input_audio.append":
            await self.input(b64decode(event["audio"], validate=True))
        elif kind in ("session.thinking.append", "session.instructions.append"):
            # The call host supplies speaker evidence, notices and signed mail. None is a new
            # spoken turn. Only an invitation to take the floor starts a model request here.
            invite = kind == "session.instructions.append"
            # Returning a function output and requesting its continuation
            # are separate events. That gap still belongs to the original turn.
            idle = (not self.stream and self.heard is None
                    and not self.calls and self.continue_turn != self.turn
                    and (not self.reply or self.reply.done()))
            # Do not remember an expired invitation as a new turn. Its
            # preceding context remains available for a later natural reply.
            if not invite or idle:
                self.history.append([dict(role="user", content="[Call context] " + event["content"])])
                if invite:
                    self.answer()
            if key := event.get("event_id"):
                await self._enqueue(SimpleNamespace(type="session.thinking.appended", client_event_id=key))
        elif kind == "response.item.create":
            result = event["item"]
            turn, item = self.calls.pop(result["call_id"])
            if (enabled := _choice(item, result["output"])) is not None:
                self.camera = enabled
                if self.speaker:
                    self.speaker.show(enabled)
            if isinstance(result["output"], list):
                # A view is usable once, for the request that asked to see it.
                if turn == self.turn:
                    self.image = result
                result = dict(result, output="Previously viewed a presentation. Request a fresh view if needed.")
            self.history.append([item, result])
            self.continue_turn = turn
        elif kind == "response.create":
            if self.continue_turn == self.turn:
                self.continue_turn = None
                self.answer()
        else:
            raise ValueError("Unsupported call event.")

    async def _start(self, config):
        import anam
        if (self.config or config["model"] != "anam"
                or config["audio"]["output"]["voice"] != client_live.media_id(self.media)):
            raise ValueError("The selected media identity changed.")
        self.config = config
        # Only the validated self-authored public delivery direction and mood
        # cross to the renderer; the private working identity stays in Responses.
        if self.directed and (style:=director_notes(config)):
            self.avatar.set_persona_config(replace(self.avatar.get_persona_config(), director_notes=style))
        self.started = time.monotonic()
        self.session = await self.avatar.connect_async(anam.SessionOptions(enable_session_replay=False))
        await self.ready.wait()
        self.session_id = self.session.session_id
        if self.closing or not client_live.KEY.fullmatch(self.session_id or ""):
            raise RuntimeError("The avatar could not join.")
        self.started = time.monotonic()
        await self._enqueue(SimpleNamespace(type="session.started",
            session=SimpleNamespace(id=self.session_id, model="anam")))
        self._task(self._audio())
        self._task(self._video())

    async def input(self, data):
        if self.closing or self.shutdown:
            return
        self.session.send_user_audio(data, sample_rate=24000, num_channels=1)
        if self.near.active(data):
            if self.onset is None:
                self.onset = max(0, self._ms() - len(data) // 48 - 20)
            if self.playback and not self.cut:
                if not self.far.rise and (not self.stream or self.caption and self.said):
                    await self._end_reply()
                    return
                self.cut = True
                await self._end_reply()
                await self.session.interrupt()
        else:
            self.onset = None

    async def _audio(self):
        offset = None
        async for data, pts in pcm(self.session.audio_frames()):
            if self.closing:
                return
            now = self._ms()
            if pts is not None and offset is None:
                offset = now - round(1000 * pts)
            start = max(0, round(1000 * pts) + offset) if pts is not None else now
            end = start + len(data) // 48
            # VAD can stay active after a voice ends. Digital silence is
            # never forwarded as speech by the meeting transport.
            audible = any(data)
            talking = self.far.active(data) and audible
            if self.cut or not self.playback:
                if talking:
                    self.said = self.caption = None
                self.cut = self.cut and talking
                if self.speaker:
                    self.speaker.audio(bytes(len(data)), start)
                continue
            if talking and self.stream:
                self.said = (self.said[0] if self.said else start, end)
            if self.said:
                self.quiet_ms = 0 if audible and (talking or self.far.rise) else self.quiet_ms + (end - start)
            if self.speaker:
                self.speaker.audio(data, start)
            elif self.said or audible:
                await self._enqueue(SimpleNamespace(type="session.output_audio.delta",
                    start_ms=start, end_ms=end, delta=b64encode(data).decode()))
            if self.caption:
                await self._settle()
        if self.shutdown is None:
            self._finish("connection_lost")

    async def _video(self):
        async for frame in self.session.video_frames():
            if self.closing:
                return
            if not self.camera:
                continue
            if self.speaker:
                self.speaker.video(frame)
            else:
                picture = await asyncio.to_thread(jpeg, frame)
                if self.camera and picture:
                    await self._enqueue(SimpleNamespace(type="session.output_video.delta", delta=picture))

    async def _enqueue(self,event):
        if self.closing:
            return
        await self.capacity.acquire()
        if self.closing:
            self.capacity.release()
            return
        self.queue.put_nowait(event)

    async def recv(self):
        event=await self.queue.get()
        if event.type!="session.closed":
            self.capacity.release()
        return event

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.recv()


class _AudioRenderer:
    """One face driven by external speech. The return audio is for timing only."""
    def __init__(self, media):
        self.directed = client_dialogue.director_supported(media)
        self.ready = asyncio.Event()
        self.closed = False
        self.readers = set()
        self.session = self.stream = None

    def lost(self, *args):
        self.closed = True
        self.ready.set()
        # The SDK can report an error before either WebRTC track ends.
        for read in self.readers:
            read.cancel()

    def check(self):
        if self.closed:
            raise ConnectionError("The avatar disconnected.")

    async def write(self, pcm):
        self.check()
        if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2:
            raise ValueError("Expected whole PCM16 samples.")
        await self.stream.send_audio_chunk(pcm)

    async def end(self):
        self.check()
        if self.stream.get_sequence_number():
            await self.stream.end_sequence()

    async def interrupt(self):
        # End of input does not mean the renderer finished playing that audio.
        async with asyncio.timeout(1):
            await self.end()
            await self.session.interrupt()

    async def cue(self, tag):
        """Send a public expression only if it can be dispatched immediately."""
        if self.closed or not self.directed or not isinstance(tag, str) or tag not in _CUES:
            return False
        # The SDK sends synchronously on an open channel. Drop a late gesture
        # instead of waiting up to ten seconds for the channel during speech.
        with suppress(Exception):
            async with asyncio.timeout(0):
                await self.session.send_director_note_cue(tag)
                return True
        return False

    async def _frames(self, track):
        while not self.closed:
            read = asyncio.create_task(anext(track))
            self.readers.add(read)
            try:
                frame = await read
            except StopAsyncIteration:
                self.lost()
                return
            except asyncio.CancelledError:
                if self.closed and not asyncio.current_task().cancelling():
                    return
                raise
            finally:
                self.readers.discard(read)
            if not self.closed:
                yield frame

    def audio(self):
        return self._frames(pcm(self.session.audio_frames()))

    def video(self):
        return self._frames(self.session.video_frames())


class RendererUnavailable(ConnectionError):
    """The optional video connection failed before any speech was sent."""


@asynccontextmanager
async def render_audio(media, config, *, account, duration_current, receipt):
    """Bind the separately approved renderer before forwarding any generated audio."""
    import anam
    from .agent_live_command import _finish
    from .agent_personas import duration
    if (not client_live.passthrough(media) or config["model"] != client_live.render_model(media)
            or config["audio"]["output"]["voice"] != client_live.media_id(media)):
        raise ValueError("The selected media identity changed.")
    face = _AudioRenderer(media)
    style = director_notes(config) if face.directed else None
    avatar = anam.AnamClient(api_key=account.key,
        persona_config=anam.PersonaConfig(**client_live.renderer(media), director_notes=style))
    avatar.on(anam.AnamEvent.SESSION_READY)(face.ready.set)
    for event in (anam.AnamEvent.ERROR, anam.AnamEvent.CONNECTION_CLOSED, anam.AnamEvent.MESSAGE_DELIVERY_FAILED):
        avatar.on(event)(face.lost)
    binding = None

    async def close():
        face.lost()
        # Failed or incomplete usage reports leave the duration unconfirmed.
        with suppress(Exception):
            async with asyncio.timeout(3):
                await avatar.close()
                if binding is not None:
                    # A cancelled admission can still be committing on the store thread.
                    await binding
                    seconds = await asyncio.to_thread(duration, sid, key=account.key, before_send=duration_current)
                    if type(seconds) is int and 0 <= seconds <= 86400:
                        await asyncio.to_thread(receipt, sid, seconds)

    try:
        from anam.errors import AnamError
        try:
            async with asyncio.timeout(10):
                face.session = await avatar.connect_async(anam.SessionOptions(enable_session_replay=False))
                await face.ready.wait()
            face.check()
        except (AnamError, OSError) as exc:
            raise RendererUnavailable("The avatar did not connect.") from exc
        sid = face.session.session_id
        if not isinstance(sid, str) or not client_live.KEY.fullmatch(sid):
            raise ValueError("Invalid avatar session.")
        binding = asyncio.create_task(asyncio.to_thread(receipt, sid))
        await asyncio.shield(binding)
        face.check()
        face.stream = face.session.create_agent_audio_input_stream(anam.AgentAudioInputConfig(sample_rate=24000))
        yield face
    finally:
        await _finish(close())


@asynccontextmanager
async def connect(key, media, *, account, duration_current, speaker=None):
    if "speech_model" in media:
        raise ValueError("This media profile requires an external voice.")
    import anam
    from openai import AsyncOpenAI, DefaultAsyncHttpxClient
    # Build an ephemeral persona with a persistent media identity. Never
    # forward Studio prompts, worker keys, DM history or tools to the renderer.
    avatar = anam.AnamClient(api_key=account.key,
        persona_config=anam.PersonaConfig(**client_live.renderer(media), llm_id="CUSTOMER_CLIENT_V1"))
    async with AsyncOpenAI(api_key=key, base_url="https://api.openai.com/v1", max_retries=0,
            timeout=20, http_client=DefaultAsyncHttpxClient(follow_redirects=False, trust_env=False)) as client:
        from .agent_personas import duration
        live = Conversation(client, avatar, media, speaker=speaker,
                            duration=lambda sid: duration(sid,key=account.key,before_send=duration_current))
        try:
            yield live
        finally:
            await live.close()
