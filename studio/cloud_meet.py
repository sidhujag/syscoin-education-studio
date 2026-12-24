"""Optional dedicated voice host. Attendee and the audio listener stay on loopback.

Run one worker on trusted infrastructure, separate from the Vercel web function.
Invited members each have a distinct participant, Live socket and notebook.
"""
import asyncio
import contextlib
from base64 import b64decode, b64encode
from bisect import bisect_left, bisect_right
from collections import deque
from contextlib import asynccontextmanager
from dataclasses import replace
from fractions import Fraction
import json
import logging
import os
import re
import secrets
import signal
import time

from . import (cloud_calendar, cloud_live_chat, cloud_live_screen, cloud_meet_stage, cloud_presentation, cloud_voice,
               org_attendance, org_invited, org_meet_chat, org_store as store, org_voice_access)
from .attendee import Attendee, participants
from . import client_live, cloud_meet_handoff
from .client_live import meeting_sdk as sdk

LOG=logging.getLogger(__name__)
_DEPART=object()
_SENTENCE_END=re.compile(r"(?<!\d)[.!?。？！]\s*$")


class Lobby:
    """A single-use local socket address per bot. An event ID is never an access token."""
    def __init__(self, origin):
        if not re.fullmatch(r"(?:wss://[a-zA-Z0-9.-]+|ws://127\.0\.0\.1)(?::\d{1,5})?",origin):
            raise ValueError("Use a private WSS origin or loopback.")
        self.origin=origin
        self.stage_ready=False
        self.slots={}

    @asynccontextmanager
    async def slot(self, *, stage=False):
        path=("/studio-stage/" if stage else "/studio-audio/")+secrets.token_urlsafe(32)
        connected=asyncio.get_running_loop().create_future()
        self.slots[path]=connected
        try:
            yield (self.origin.replace("wss://","https://") if stage else self.origin)+path,connected
        finally:
            self.slots.pop(path,None)
            if connected.done() and not connected.cancelled():
                await connected.result().close()

    async def accept(self, socket):
        # Retain the occupied slot through teardown. The completed future
        # rejects a second socket and keeps idle probes out of live calls.
        pending=self.slots.get(socket.request.path)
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


# Prefer whole words, but bound unspaced scripts by code point. Never split
# an amount across updates, even when it touches text or uses a decimal comma.
_CAPTION_TOKEN=re.compile(
    r"[+−-]?[.,]?\d+(?:[.,'’_٬٫\u202f\u00a0]\d+| \d{3}\b)*(?:[eE][+−-]?\d+)?(?:[%‰]| [A-Z]{2,8}\b)?"
    r"|[^\W\d_]{1,24}|.",re.S)


def _caption_messages(update):
    """Frame one accepted utterance for Live. Count the prefix and escaped JSON as well."""
    if "said" in update:
        field,prefix="said","Studio member in this Meet: "
    else:
        field,prefix="heard","Meet speaker update (display label only): "
    content=prefix+store.compact(update)
    if len(content.encode())<=500:
        yield content
        return

    # A transcript is at most 2400 characters. Leave space for part numbers
    # and the same display label on every append.
    head={**update,field:"","part":"2400/2400"}
    budget=500-len((prefix+store.compact(head)).encode())
    if budget<96:  # Invalid metadata. Names have at most 60 characters.
        return
    parts=[]
    line=""
    size=0
    for word in _CAPTION_TOKEN.findall(update[field]):
        cost=len(store.compact(word).encode())-2
        if cost>budget:
            word="[value omitted]"
            cost=len(word)
        if size+cost>budget:
            parts.append(line)
            line=""
            size=0
        line+=word
        size+=cost
    if line:
        parts.append(line)
    for i,part in enumerate(parts,1):
        yield prefix+store.compact({**update,field:part,"part":f"{i}/{len(parts)}"})


class _RoomUpdates:
    """Bounded per-visit mailbox. Neither audio loop waits for the model."""
    def __init__(self):
        self.pending=deque(maxlen=10)
        self.ready=asyncio.Event()

    def append(self,update):
        self.pending.append(update)
        self.ready.set()

    async def receive(self):
        await self.ready.wait()
        item=self.pending.popleft()
        if not self.pending:
            self.ready.clear()
        return item


class Floor:
    """Shared room state. Track each attendee's window and give one member the floor."""
    def __init__(self, recheck=None):
        self.recheck=recheck
        self.speaker=None
        self.speech_epoch=0
        self.until=0
        self.limits={}
        # Only the speech clock spans separate appointments on the same link.
        self.appointments={}
        self.organizers={}
        self.check_owner={}
        self.reserved=set()
        self.listeners={}
        self.seats={}
        self.admitted={}
        self.opened=False

    def organizer(self,invite):
        return self.organizers.get(invite.ticket,invite.organizer)

    def heard(self,actor,name,words,started):
        """Supply the caption of audio suppressed on other Studio tiles, without replaying audio."""
        for listener,inbox in self.listeners.items():
            if (listener!=actor and self.admitted[listener]<=started
                    and self.appointments.get(actor)==self.appointments.get(listener)):
                inbox.append(dict(name=name,said=words.strip()))

    def opening(self,actor,quiet_ms):
        if self.opened or self.speaker or quiet_ms<1800 or actor!=next(iter(self.listeners),None):
            return None
        self.opened=True
        return dict(type="session.instructions.append",delegation_id=None,event_id=secrets.token_hex(12),
            content="There is a quiet opening now. If appropriate, briefly greet the room in your own way. "
            "Introduce yourself only if new to them. If someone starts, yield. This opportunity is just for now.")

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
        if self.speaker!=actor or now>=self.until:
            self.speech_epoch+=1
        self.speaker=actor
        self.until=max(now,self.until-.18)+len(frame)/48000+.18
        return True


class _ForwardedAudio:
    """Measure what reached this tile, on the session clock rather than the network clock."""
    PAUSE_MS=400
    FRAME_MS=20  # One WebRTC audio frame, independent of the provider packet size.

    def __init__(self):
        self.started=time.monotonic()
        self.cursor=0
        self.windows=[]
        self.sent=0
        self.prior=None
        self.input_end=0
        self.muted=False
        self.queued_until=self.started
        self.origin=self.started
        self.playout=deque()
        self.unplaced=0
        self.anchored=False
        self.suppressed=None

    def _resumed(self,start):
        # Input is evidence of another speaker, never of the start of our
        # next reply. Only a later output timestamp can establish that.
        return start>=self.cursor+self.PAUSE_MS or self.cursor<self.input_end<=start

    async def events(self,live):
        """A packet stall cannot turn the end of a suppressed reply into a new one."""
        pending=deque()
        buffered=0
        lost=0
        restart=[]
        at_caption=0

        def keep(limit=0):
            # Caption boundaries are sample offsets, not packet boundaries.
            nonlocal buffered
            while pending and buffered>limit:
                packet,pcm=pending.popleft()
                count=min(buffered-limit,len(pcm))
                buffered-=count
                if count<len(pcm):
                    pending.appendleft((packet,pcm[count:]))

        def speech():
            return sum((part.end_ms-part.start_ms)*48 for part in restart)

        def covered():
            # Some transports omit quiet frames between captions.
            return restart and (speech()==buffered or
                at_caption<=(restart[-1].end_ms-restart[0].start_ms)*48<=buffered)

        def resume():
            # After a question an unlabeled prefix can still be the tail of
            # the interrupted reply. Resolve the *range* of the new speech,
            # independent of how it was divided into packets or captions.
            nonlocal lost
            start=restart[0].start_ms
            duration=(restart[-1].end_ms-start)*48
            if self.cursor<self.input_end:
                keep(duration + buffered - at_caption)
            if lost and duration>buffered:
                self.cursor=restart[-1].end_ms
            elif pending and duration>0:
                self.cursor=start
                self.muted=False
                # When quiet frames were omitted, advance the source clock
                # at the exact sample separating the two caption intervals.
                if buffered==speech()<duration:
                    parts=iter(restart)
                    remaining=0
                    for packet,pcm in pending:
                        while pcm:
                            if not remaining:
                                part=next(parts)
                                remaining=(part.end_ms-part.start_ms)*48
                            size=min(len(pcm),remaining)
                            yield packet,pcm[:size],part.end_ms-Fraction(remaining,48)
                            pcm,remaining=pcm[size:],remaining-size
                else:
                    for packet,pcm in pending:
                        yield packet,pcm,self.cursor if buffered>=duration else None
            keep()
            lost=0
            for part in restart:
                yield part,None,None
            restart.clear()

        received=set()
        async for event in live:
            if event.type in ("session.input_transcript.delta","session.output_transcript.delta",client_live.OUTPUT_DRAFT):
                if not event.delta or event.event_id in received:
                    continue
                received.add(event.event_id)
            if restart:
                # A pause inside a buffered utterance is part of its audio.
                # The turn-taking delay is not a limit on a speaker's pauses.
                if (event.type=="session.output_transcript.delta"
                        and event.start_ms>=restart[-1].end_ms
                        and (event.start_ms-restart[0].start_ms)*48<=buffered):
                    restart.append(event)
                    if len(restart)>=32 or covered():
                        for item in resume():
                            yield item
                    continue
                # Untimed packets can arrive between two labels for the
                # original buffer. Only its prefix can belong to the old turn.
                continuation=(event.type=="session.output_audio.delta" and getattr(event,"start_ms",None) is None
                              and buffered+len(event.delta)*3//4<=48000)
                if not continuation and event.type!="session.usage.updated":
                    for item in resume():
                        yield item
            if self.muted:
                if event.type=="session.input_transcript.delta":
                    keep()
                    lost=0
                elif event.type=="session.output_audio.delta":
                    start=getattr(event,"start_ms",None)
                    if start is not None:
                        keep()
                        lost=0
                        self.muted=not self._resumed(start)
                    elif pending or self.cursor<self.input_end or time.monotonic()>=self.queued_until+self.PAUSE_MS/1000:
                        # Primary audio carries no timestamps. At a possible
                        # restart wait briefly for a caption proving a gap on
                        # the source clock. Retain at most one second of PCM.
                        pcm=b64decode(event.delta,validate=True)
                        if pcm and len(pcm)%2==0:
                            pending.append((event,pcm))
                            buffered+=len(pcm)
                            lost+=max(0,buffered-48000)
                            keep(48000)
                            if covered():
                                for item in resume():
                                    yield item
                        continue
                elif event.type=="session.output_transcript.delta":
                    # The first caption locates even withheld PCM. A thinking
                    # pause before that audio is not a pause inside it.
                    if self.suppressed is not None and event.start_ms>=self.suppressed:
                        self.cursor+=event.start_ms-self.suppressed
                        self.suppressed=None
                    duration=(event.end_ms-event.start_ms)*48
                    if pending and self._resumed(event.start_ms):
                        at_caption=buffered
                        restart.append(event)
                        if self.cursor>=self.input_end or duration>=buffered:
                            for item in resume():
                                yield item
                        continue
                    elif event.end_ms>self.cursor:
                        # A delayed label for the muted prefix accounts for
                        # only its own samples, not an entire later response.
                        keep(buffered-max(0,duration-lost))
                        lost=max(0,lost-duration)
                        self.cursor=event.end_ms
            yield event,None,None
        if restart:
            for item in resume():
                yield item

    def play(self,floor,actor,frame):
        if not frame or not any(frame):
            return False
        if not self.muted and floor.claim_frame(actor,frame):
            return True
        if not self.muted:
            floor.listeners[actor].append(
                "The meeting audio channel was busy. Some of your speech was not sent.")
            self.suppressed=max(self.input_end,self.cursor)
        self.muted=True
        return False

    def heard(self,start,end):
        self.input_end=max(self.input_end,end)
        if self.input_end>self.cursor:
            # A late caption can still label sound sent before the question.
            # None of those samples can belong to an answer after the question.
            if self.unplaced:
                self.prior=(self.cursor-self.unplaced,start,self.sent-self.unplaced,self.unplaced,
                            self.playout)
                self.playout=deque()
            self.unplaced=0
            self.anchored=False

    def _locate(self,start,end,offset):
        # A silence advances the source clock without changing the order
        # of delivered samples. Keep that mapping through delayed captions.
        if self.windows:
            a,b,at=self.windows[-1]
            if b==start and at+b-a==offset:
                self.windows[-1]=(a,end,at)
                return
        self.windows.append((start,end,offset))

    def position(self,start):
        for left,right,offset in self.windows:
            if left<=start<right:
                return offset+start-left
        return None

    def record(self,event,size,sent,arrived,anchor,*,silent=False):
        # A packet may contain a fractional millisecond of 24 kHz mono.
        # Combining packets must neither create nor lose a sample.
        duration=Fraction(size,48)
        start,end=getattr(event,"start_ms",None),getattr(event,"end_ms",None)
        if anchor is not None:
            start,end=anchor,anchor+duration
        timed=start is not None and end is not None
        if self.anchored and not self.unplaced:
            # The last settled sample relates the provider clock to actual
            # playout, including transport delay. A stall cannot update it.
            self.origin=max(self.started,self.queued_until-float(self.cursor)/1000)
        if not sent or arrived>self.queued_until:
            self.anchored=False
        onset=max(arrived,self.queued_until)
        if sent and not timed:
            if not self.unplaced:
                self.playout.clear()
            if not self.playout or arrived>self.queued_until:
                self.playout.append((self.sent,onset))
        self.queued_until=onset+duration/1000
        if timed or not self.muted:
            self.suppressed=None
        if silent and not timed and self.unplaced:
            # A quiet packet consumes playout time, but neither supplies
            # spoken samples nor revokes the samples before the pause.
            return False
        if timed or not sent:
            self.unplaced=0
        if timed:
            end=min(end,start+duration)
            if sent:
                self._locate(start,end,self.sent)
                self.anchored=True
        else:
            end=max(self.cursor,self.input_end)+duration
            if sent:
                self.unplaced+=duration
        self.cursor=max(self.cursor,end)
        if sent:
            self.sent+=duration
        return timed

    def _precedes(self,end,offset,bursts,*,provisional=False):
        # Never use a previous burst's arrival to validate a later one.
        while len(bursts)>1 and bursts[1][0]<=offset:
            bursts.popleft()
        # A previous burst's delay can support a late label at settlement,
        # but cannot prove it while another label may still arrive.
        origin=self.started if provisional and not self.anchored else self.origin
        if not bursts:
            return False
        at, onset = bursts[0]
        return at <= offset and onset + float(offset-at)/1000 >= origin + end/1000

    def precedes_audio(self,end,*,provisional=False):
        return self.unplaced>0 and self._precedes(end,self.sent-self.unplaced,self.playout,provisional=provisional)

    def _placement(self,left,start,end,offset,remaining,bursts):
        """Map the full range, including a possible unused tail before a pause."""
        length=end-start
        if start<left or length>remaining:
            return
        if self.windows and start>left:
            for at,onset in bursts:
                if at<=offset:
                    continue
                if at>=offset+length:
                    break
                # After a break, leftover samples cannot carry a caption
                # across a burst that started after the entire caption.
                if onset>=self.origin+end/1000:
                    return
                if at-offset<=min(start-left,remaining-length):
                    remaining-=at-offset
                    left+=at-offset
                    offset=at
        return offset

    def covers(self,start,end):
        """Inspect already forwarded ranges without claiming any samples."""
        return any(left<=start<end<=right for left,right,_ in reversed(self.windows))

    def includes(self,start,end,reserve=0,*,settled=False):
        """Only samples sent to this room can cover words on the source clock."""
        if end<=start:
            return False
        if self.covers(start,end):
            return True
        if self.prior:
            left,limit,offset,remaining,bursts=self.prior
            at=self._placement(left,start,end,offset,remaining,bursts)
            if at is not None and end<=limit and not self._precedes(end,at,bursts):
                self._locate(start,end,at)
                after=at+end-start
                self.prior=(end,limit,after,offset+remaining-after,bursts)
                return True
        # Primary audio has no timestamp. One caption can cover many packets
        # and one packet can cover many words. A pause can move unused samples
        # forward, never change a committed interval or create more samples.
        # If an untimed packet and its label are far apart, wait for
        # adjacent labels before committing a possibly older response.
        if not settled and self.precedes_audio(end,provisional=True):
            return False
        at=self._placement(self.cursor-self.unplaced,start,end,self.sent-self.unplaced,
                           self.unplaced-reserve,self.playout)
        if at is None:
            return False
        self._locate(start,end,at)
        self.unplaced=self.sent-at-(end-start)
        self.cursor=end+self.unplaced
        self.anchored=True
        return True

    def _match_phrases(self,ranges):
        """Keep only placements shared by all complete accounts of the audio."""
        # A caption may be split anywhere inside a word. A gap between
        # captions, unlike a packet cut, can separate independent phrases.
        phrases=[]
        for left,right in ranges:
            if phrases and phrases[-1][1]==left:
                left=phrases.pop()[0]
            phrases.append((left,right))

        # Map both edges of a proposed sample span onto the room clock.
        # The end belongs to the preceding burst if a pause starts there.
        offsets,onsets=zip(*self.playout)
        def played(at,search):
            i=search(offsets,at)-1
            return (onsets[i]-self.started)*1000+float(at-offsets[i])

        # A delayed word can account for sound. Only agreement at both
        # boundaries to within one playout frame can displace a rival.
        # For each reachable offset keep only the placements shared by
        # every equally supported path to it. Never break a tie by order.
        possible={self.sent-self.unplaced:(0,set())}
        for left,right in phrases:
            for at,(covered,known) in sorted(possible.items()):
                end=at+right-left
                if end>self.sent:
                    continue
                first,last=played(at,bisect_right),played(end,bisect_left)
                if left>=last:
                    continue  # The sound was over before this caption began.
                if max(abs(first-left),abs(last-right))<min(self.FRAME_MS,right-left):
                    covered+=right-left
                best,common=possible.get(end,(-1,None))
                if covered>=best:
                    placed=known|{(left,right,at)}
                    possible[end]=(covered,placed if covered>best else placed & common)
        if self.sent in possible:
            return sorted(possible[self.sent][1])

    def resolve(self, waiting, following, contiguous, *, finishing_phrase=False):
        """Only spend the unplaced samples once their captions are supported."""
        if not waiting:
            return
        pending=[(event.start_ms,event.end_ms) for event,_,_ in waiting]
        ranges=pending+([following] if following else [])
        start=ranges[0][0]
        offset=self.sent-self.unplaced
        # A label can arrive on either side of its packet. Across a pause,
        # count just the durations of the words. Do not spend silence as speech.
        ordered=all(left<right for left,right in ranges) and all(
            prev[1]<=part[0] for prev,part in zip(ranges,ranges[1:]))
        duration=sum(right-left for left,right in ranges)
        compatible=ordered and start>=self.cursor-self.unplaced
        complete=compatible and duration==self.unplaced
        # After a stall a touching label may also be a cancelled continuation.
        # Keep the samples available for a better timestamp until the stream ends.
        continuation=False
        if finishing_phrase and self.windows and waiting[0][2]<self.queued_until:
            a,b,at=self.windows[-1]
            continuation=b==start and at+b-a==offset
        spans_audio=following is not None or waiting[-1][1]>offset
        leading=waiting[0][1]<=offset and (spans_audio or not self.precedes_audio(ranges[-1][1]))
        delayed=compatible and self.precedes_audio(pending[0][1],provisional=True)
        corroborated=False
        if delayed:
            if following:
                return
            # Only a complete sequence can displace a possible earlier label.
            # Reserve the final continuous phrase in full. A packet boundary
            # is never evidence of a pause or of a completed word.
            last=len(ranges)-1
            while last and ranges[last-1][1]==ranges[last][0]:
                last-=1
            remaining=self.unplaced-(ranges[-1][1]-ranges[last][0])
            if duration>self.unplaced:
                if contiguous:
                    return
                agreed=self._match_phrases(ranges)
                if agreed is not None:
                    # Retire disputed samples too. A subsequent caption
                    # cannot reuse them or turn a guess into a receipt.
                    for left,right,at in agreed:
                        self._locate(left,right,at)
                    self.unplaced=0
                    self.anchored=False
                    if agreed:
                        left,right,at=agreed[-1]
                        self.anchored=at+right-left==self.sent
                        self.cursor=right+self.sent-(at+right-left)
                    for left,right in pending:
                        yield any(a<=left and right<=b for a,b,_ in agreed)
                    return
            # The end of the last phrase must reach the first sample left
            # for it. This comparison is independent of how PCM was chunked.
            ready=complete and not self.precedes_audio(ranges[-1][1]-remaining,provisional=True)
            if not ready and contiguous:
                return
            corroborated=waiting[0][1]<self.sent and not self.precedes_audio(ranges[-1][1])
        elif following and compatible and duration<self.unplaced and waiting[0][1]<=offset:
            return
        if complete and (continuation or leading or corroborated):
            # The leading label and the matching total establish the whole
            # sequence. Resolve it atomically, independent of packet cuts.
            for left,right in ranges:
                self._locate(left,right,offset)
                offset+=right-left
            self.unplaced=0
            self.cursor=ranges[-1][1]
            self.anchored=True
            for span in pending:
                yield span in ranges
            return
        reserve=0
        if following and following[0]>=self.cursor-self.unplaced:
            duration=following[1]-following[0]
            if 0<duration<=self.unplaced:
                reserve=duration
        index=0
        while index<len(pending):
            # Account for adjacent captions as one interval. If the
            # beginning is uncertain, a shorter suffix cannot spend its audio.
            start,end=pending[index]
            stop=index+1
            while stop<len(pending) and pending[stop][0]==pending[stop-1][1]:
                stop+=1
            tail=pending[stop-1][1]
            linked=following and tail==following[0]
            if linked:
                tail=following[1]
            contested=stop<len(pending) or bool(following and not linked)
            uncertain=(self.precedes_audio(end,provisional=contested)
                       and (self.precedes_audio(tail,provisional=contested) or tail-start>self.unplaced))
            if uncertain and (contiguous or linked):
                return
            if contiguous:
                if self.anchored or self.windows:
                    if start!=self.cursor-self.unplaced:
                        return
                elif tail-start!=self.unplaced:
                    return
            skip=uncertain or (following and not self.anchored and tail<following[0])
            separate=0 if linked else reserve
            for left,right in pending[index:stop]:
                if skip:
                    yield False
                    continue
                accepted=self.includes(left,right,separate,settled=True)
                if not accepted and not separate and right>self.cursor:
                    return
                yield accepted
            index=stop

async def _finish(action):
    """A second cancellation must not tear down a bounded receipt drain."""
    task=asyncio.ensure_future(action)
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        await asyncio.gather(task,return_exceptions=True)
        raise


async def _first(*actions):
    jobs=[asyncio.create_task(f) for f in actions]
    try:
        finished,_=await asyncio.wait(jobs,return_when=asyncio.FIRST_COMPLETED)
        for task in finished:
            task.result()
    finally:
        for task in jobs:
            task.cancel()
        await _finish(asyncio.gather(*jobs,return_exceptions=True))


async def relay(socket,live,bot,actor,floor,record,*,confirmed=None,name=None,captions=None,boundary=None,
                on_exit=None,screens=None,guidance=None,stage=None,permitted=None,handoff=None,observe=None):
    """Check each direction at forwarding. Only non-speech receipts are persisted."""
    queue=asyncio.Queue(maxsize=32)
    forwarded=_ForwardedAudio()
    # A caption can arrive after its audio, even after departure. Bind each
    # new listener to the first frame actually sent during their admission.
    audiences=[]
    played_end=0
    lines=[]
    seen=set()
    draining=False
    clean_close=False
    leaving=asyncio.Event()
    sentence=asyncio.Event()
    last_output=None
    last_input=None
    announced=False
    inbox=floor.listeners[actor]=_RoomUpdates()
    floor.admitted[actor]=forwarded.started
    seat=cloud_meet_handoff.Seat(floor,actor,name,live,handoff,
                active=lambda:not draining and not leaving.is_set()) if handoff else None
    quiet_ms=0

    async def may_send():
        if not draining and not leaving.is_set() and permitted and not await asyncio.to_thread(permitted):
            leaving.set()
        return not draining and not leaving.is_set()

    async def forward(event):
        # An idle listener can receive new information before its next
        # heartbeat. Check that listener at the last handoff, for every source.
        if not await may_send():
            return False
        await live.send(event)
        return True

    async def input_audio():
        nonlocal quiet_ms
        async for raw in socket:
            if draining:
                return
            if len(raw)>131072:
                raise ValueError("Unexpected audio packet size.")
            chunk=audio(json.loads(raw),bot)
            if floor.other(actor):
                # Keep the input clock continuous while suppressing another tile's echo.
                chunk=b64encode(bytes(len(b64decode(chunk)))).decode("ascii")
            elif not floor.opened and not floor.speaker:
                samples=memoryview(b64decode(chunk)).cast("h")
                if any(abs(v)>400 for v in samples):
                    floor.opened=True
                else:
                    quiet_ms+=len(samples)/24
            if not await forward({"type":"session.input_audio.append","audio":chunk}):
                return

    def playback(batch):
        # Freeze eligibility before a receipt can yield to a room change. An
        # open untimed audio window alone cannot prove an unplayed tail.
        if name:
            for index,line in enumerate(batch):
                if line["role"]=="assistant" and line["to"]<=played_end:
                    position=forwarded.position(line["from"])
                    for offset,stamp in reversed(audiences):
                        if position is not None and offset<=position:
                            yield index,min(stamp,forwarded.started+line["from"]/1000)
                            break

    def submit(tools=None,*,force=False,**usage):
        nonlocal announced
        # A heartbeat or a metering event isn't the end of a speaker's
        # sentence. Keep just the unfinished tail until the next delta or
        # a brief pause, including a decimal point split across packets.
        tail=None
        if (lines and not draining and not force and not tools
                and not usage.get("terminal") and not _SENTENCE_END.search(lines[-1]["text"])
                and (time.monotonic()-last_input<2.25 if lines[-1]["role"]=="user"
                     else waiting or time.monotonic()<forwarded.queued_until)):
            tail=lines.pop()
        batch=[r for r in lines if r["text"].strip()]
        lines.clear()
        if tail:
            lines.append(tail)
        if last_output is not None and not draining:
            talking=time.monotonic()-last_output<1.5
            if talking or announced:
                usage["speaking"]=talking
                announced=talking
        if batch or tools or usage:
            queue.put_nowait((dict(lines=batch,tools=tools or [],**usage),tuple(playback(batch))))

    async def send_caption(update):
        for content in ((update,) if isinstance(update,str) else _caption_messages(update)):
            if draining:
                return
            await forward(dict(type="session.thinking.append",delegation_id=None,content=content))

    async def room_updates():
        while True:
            await send_caption(await inbox.receive())

    async def checkpoint():
        # Share finished, actually heard speech promptly in this room only.
        # Coalesce nearby endings. Leave partial words and unplayed audio to
        # the usual heartbeat and final receipt drain.
        while True:
            await sentence.wait()
            await asyncio.sleep(.2)
            settle(contiguous=True)
            sentence.clear()
            if (not draining and lines and queue.empty() and _SENTENCE_END.search(lines[-1]["text"])
                    and all(row["role"]=="user" or row["to"]<=played_end for row in lines)):
                submit()

    async def heartbeat():
        pulse=time.monotonic()+12
        while True:
            await asyncio.sleep(2)
            if not draining:
                if opener:=floor.opening(actor,quiet_ms):
                    await forward(opener)
            settle(contiguous=True)
            if time.monotonic()>=pulse:
                pulse=time.monotonic()+12
                submit(responses=[])
            else:
                submit()

    def append(event,role):
        """Private drafts stay separate from lines eligible for room playback."""
        part=lines[-1] if lines else None
        if (not part or role=="draft" or part["role"]!=role or len(part["text"])+len(event.delta)>1800
                or event.start_ms<part["from"] or event.start_ms-part["to"]>900
                # Keep completed sentences independent if the next
                # caption crosses a newly shortened meeting cutoff.
                or (role=="assistant" and event.start_ms>=part["to"]
                    and part["text"].rstrip().endswith((".","?","!","。","？","！"))
                    and not (part["text"].endswith(".") and event.delta[0].isdigit()))
                # Preserve every pause, including a short reply and a split
                # decimal. Only speaker evidence can bridge a pause later.
                or (role=="user" and (event.start_ms!=part["to"]
                        or part["text"].rstrip().endswith((".","?","!","。","？","！"))
                        or re.search(r"\d,$",part["text"]) and event.delta[0].isdigit()))):
            if len(lines)>=12:
                submit(force=True)
            part=cloud_live_chat.Segment({"id":event.event_id,"role":role,"text":"",
                                          "from":event.start_ms,"to":event.end_ms})
            lines.append(part)
        elif role=="user" and boundary:
            # Two Live deltas can share a timestamp. Retain the real offset,
            # without treating a token boundary as a new speaker.
            boundary(part["id"],len(part["text"].lstrip()),event.start_ms)
        part["text"]+=event.delta
        part["to"]=max(part["to"],event.end_ms)
        part.observed(bot,actor)
        if _SENTENCE_END.search(part["text"]):
            sentence.set()

    # Transcripts may lead their PCM. Keep at most one short stream of
    # pending deltas. Never attach a previous turn's words to later audio.
    waiting=deque(maxlen=32)

    def settle(following=None,*,contiguous=False,final=False):
        nonlocal played_end
        if contiguous and draining:
            return
        unfinished=(final and lines and lines[-1]["role"]=="assistant"
                    and not _SENTENCE_END.search(lines[-1]["text"]))
        for accepted in forwarded.resolve(waiting,following,contiguous,finishing_phrase=unfinished):
            caption,_,_=waiting.popleft()
            if accepted:
                played_end=max(played_end,caption.end_ms)
                append(caption,"assistant")

    async def output_audio():
        nonlocal clean_close,last_output,announced,last_input,played_end
        async for event,pcm,anchor in forwarded.events(live):
            if seat:
                seat.observe(event)
            if guidance:
                guidance.observe(event)
            if event.type=="session.output_video.delta":
                # The stage pairs images only with its own current visit/grant.
                if stage and not draining and not leaving.is_set():
                    stage.image(event.delta)
            elif event.type=="session.output_audio.delta":
                arrived=time.monotonic()
                frame=pcm if pcm is not None else b64decode(event.delta,validate=True)
                allowed=await may_send()
                sent=allowed and forwarded.play(floor,actor,frame)
                silent=allowed and not sent and not forwarded.muted and not any(frame)
                if sent:
                    until=floor.until
                    chunk=event.delta if pcm is None else b64encode(frame).decode()
                    await socket.send(json.dumps(dict(bot_id=bot,trigger="realtime_audio.bot_output",
                        data=dict(chunk=chunk,sample_rate=24000)),separators=(",",":")))
                    last_output=time.monotonic()
                    if stage:
                        stage.played(until,frame)
                    if not announced and not queue.full():
                        queue.put_nowait((dict(lines=[],tools=[],speaking=True),()))
                        announced=True
                position=forwarded.sent
                timed=forwarded.record(event,len(frame),sent,arrived,anchor,silent=silent)
                if sent:
                    if not audiences or any(t>audiences[-1][1] for t in floor.admitted.values()):
                        # Bind admission to the first sample sent after join.
                        # A later caption may move its session timestamp.
                        audiences.append((position,arrived))
                    played_end=max(played_end,forwarded.cursor)
                    if timed:
                        settle()
                    elif waiting:
                        sentence.set()
                elif not silent:
                    waiting.clear()
            elif event.type==client_live.OUTPUT_DRAFT:
                # This member's private context only. Never use a draft to
                # establish delivery, reopen the floor or inform a peer.
                if not draining and forwarded.covers(event.start_ms,event.end_ms):
                    append(event,"draft")
            elif event.type in ("session.input_transcript.delta","session.output_transcript.delta"):
                role="user" if event.type=="session.input_transcript.delta" else "assistant"
                if not draining:
                    settle((event.start_ms,event.end_ms) if role=="assistant" else None)
                if role=="user":
                    waiting.clear()
                    last_input=time.monotonic()
                    floor.opened=True
                    forwarded.heard(event.start_ms,event.end_ms)
                    if stage:
                        stage.listening()
                elif (waiting
                      or not forwarded.includes(event.start_ms,event.end_ms) or (draining and event.end_ms>played_end)):
                    if not draining and not forwarded.muted and (
                            waiting or event.end_ms>max(forwarded.cursor,forwarded.input_end)
                            or forwarded.precedes_audio(event.end_ms,provisional=True)):
                        waiting.append((event,forwarded.sent,time.monotonic()))
                        sentence.set()
                    continue
                else:
                    played_end=max(played_end,event.end_ms)
                append(event,role)
            elif event.type=="response.event" and event.event.get("type")=="response.output_item.done":
                item=event.event["item"]
                if not draining and item["type"]=="function_call" and item["call_id"] not in seen:
                    seen.add(item["call_id"])
                    if item.get("name")==cloud_live_screen.NAME and screens:
                        submit(view=screens.request(item),force=True)
                    elif item.get("name")==cloud_meet_handoff.NAME and seat:
                        submit(handoff=seat.request(item),force=True)
                    else:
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
                if not draining:
                    settle(contiguous=not final,final=final)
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
        if not draining:
            settle(final=True)

    def heard_lines(lines,played,result):
        cutoff=result.get("relay_until")
        # A self-directed leave can share words already played during the
        # same authorized batch. Revoked/ended admissions return no cutoff.
        if type(cutoff) is not int or cutoff<0:
            return
        # The recorder authorized only the current time window. Validate
        # transient spoken segments locally, not by saving them to a notebook.
        heard={}
        for index,line in enumerate(lines):
            if (line["role"] not in ("user","assistant") or
                    type(line["from"]) is not int or type(line["to"]) is not int or
                    not 0<=line["from"]<=line["to"]<=cutoff):
                continue
            try:
                text=store.clean(line["text"],2400,"caption")
            except ValueError:
                continue
            heard[index]=dict(line,text=text)
        if observe:
            # Preserve spacing for speaker matching; the cleaned value above
            # is only the text safe to forward to another admitted listener.
            observe([dict(lines[i]) for i in sorted(heard)])
        for index,stamp in played:
            if index in heard:
                floor.heard(actor,name,heard[index]["text"],stamp)

    async def persist():
        nonlocal draining
        progress={}
        while True:
            batch,played=await queue.get()
            try:
                view=batch.pop("view",None)
                request=batch.pop("handoff",None)
                if draining:
                    batch["tools"]=[]
                # This queue is visit-local memory. No transcript or draft
                # enters the Studio receipt writer or a shared event store.
                speech=batch.pop("lines",[])
                result=await asyncio.to_thread(record,batch)
                heard_lines(speech,played,result)
                if result.get("leaving"):
                    draining=True
                    leaving.set()
                    continue
                if stage and not draining and "agent_camera" in result:
                    stage.show_camera(result["agent_camera"],result["agent_camera_id"],result.get("agent_gesture"))
                if stage and not draining and "presentation" in result:
                    stage.show(result["presentation"], result["presentation_id"])
                for event in result["events"]:
                    if draining:
                        break
                    await forward(event)
                if request and await may_send():
                    if await forward(await seat.answer(request)):
                        await forward(dict(type="response.create"))
                if view and not draining:
                    # The picture goes straight to the already-open Responses delegation.
                    # Neither pixels nor their data URLs enter the workspace or retries.
                    answer=await screens.answer(view)
                    if not draining and not screens.ended:
                        await forward(answer)
                    del answer
                    # Leave can arrive while refreshing the roster or sending the tool item.
                    # Drain the original receipt without starting a fresh delegated response.
                    if draining or not await screens.current(voice_only=True):
                        draining=True
                        leaving.set()
                        continue
                    if not draining:
                        await forward(dict(type="response.create"))
                for key,content in result.get("progress",{}).items():
                    if not draining and progress.get(key)!=content:
                        progress[key]=content
                        await forward(dict(type="session.thinking.append",delegation_id=None,content=content))
            finally:
                queue.task_done()

    async def identify():
        while True:
            for update in await captions():
                await send_caption(update)
            await asyncio.sleep(2)

    async def presentations():
        # Signal a change in available screens, not each slide or frame.
        while True:
            if not draining and (content:=screens.notice()):
                await send_caption(content)
            await screens.source.changed.wait()
            screens.source.changed.clear()

    async def drain():
        try:
            if not reader.done() and not recorder.done():
                with contextlib.suppress(TimeoutError,ConnectionError,RuntimeError):
                    async with asyncio.timeout(1.5):
                        await live.send(dict(type="session.close"))
                        await asyncio.shield(reader)
            reader.cancel()
            await asyncio.gather(reader,*sources,return_exceptions=True)
            if guidance:
                await guidance.flush()
            submit()
            if not recorder.done():
                async with asyncio.timeout(4):
                    await queue.join()
            if recorder.done() and not recorder.cancelled():
                recorder.result()
            if clean_close and confirmed is not None:
                confirmed.set()
            if captions:
                with contextlib.suppress(TimeoutError):
                    async with asyncio.timeout(1.6):
                        await captions()
        finally:
            reader.cancel()
            recorder.cancel()
            await asyncio.gather(recorder,reader,*sources,return_exceptions=True)

    recorder=asyncio.create_task(persist())
    reader=asyncio.create_task(output_audio())
    sources=[asyncio.create_task(fn()) for fn in (input_audio,heartbeat,checkpoint,room_updates,leaving.wait)]
    if captions:
        sources.append(asyncio.create_task(identify()))
        if screens:
            sources.append(asyncio.create_task(presentations()))
    if guidance:
        sources.append(asyncio.create_task(guidance.run(live,lambda:not draining)))
    disruption=False
    try:
        done,_=await asyncio.wait([reader,recorder,*sources],return_when=asyncio.FIRST_COMPLETED)
        for task in done:
            task.result()
        disruption=not leaving.is_set() and (sources[0] in done or reader in done and not clean_close)
    except Exception as error:
        # WebSocket closure is separate from invalid PCM, bad identity or a
        # failed tool. The latter do not justify a fresh paid session.
        from websockets.exceptions import ConnectionClosed
        disruption=isinstance(error,(ConnectionClosed,ConnectionError,EOFError,TimeoutError))
        raise
    finally:
        # Stop transmitting audio immediately, even on cancellation by the
        # invitation watcher. Keep the reader alive for the last receipt.
        draining=True
        if seat:
            seat.close()
        floor.listeners.pop(actor,None)
        floor.admitted.pop(actor,None)
        for task in sources:
            task.cancel()
        if stage:
            stage.stop()
        if on_exit:
            on_exit(disruption)
        await _finish(drain())


async def _status(api,bot,joined):
    while True:
        state=await asyncio.to_thread(api.status,bot)
        if state=="failed":
            raise RuntimeError("The participant service reported a failure.")
        if state in ("leaving","ended"):
            return
        if state=="joined":
            joined.set()
        elif joined.is_set():
            return
        await asyncio.sleep(2 if joined.is_set() else .6)


def _bot(service,ticket,bot):
    with store.database(service.swarm.db_path,write=True) as db:
        db.execute("UPDATE org_attendance SET bot=? WHERE ticket=?",(bot,ticket))
        deployment=getattr(getattr(service,"config",None),"deployment","")
        active=org_attendance.allowed(db,ticket,int(time.time())) and org_voice_access.connected(db,ticket,deployment)
    if not active:
        raise store.Conflict("Meet attendance changed.")


def _leave(api,bot,disruption):
    # A media stream going quiet alone says nothing about host removal.
    # Only a still-admitted participant can offer an agent a recovery choice.
    dropped=False
    if disruption:
        with contextlib.suppress(Exception):
            dropped=api.status(bot)=="joined"
    return dropped,api.leave(bot)=="ended"


def _access(service,ticket,chat=False):
    with store.database(service.swarm.db_path) as db:
        now=int(time.time())
        deployment=getattr(getattr(service,"config",None),"deployment","")
        return (org_attendance.allowed(db,ticket,now) and org_voice_access.connected(db,ticket,deployment),
                chat and org_meet_chat.pending(db,ticket,now))


async def _control(service,ticket,ready=None):
    """Listen for a privacy stop even in the lobby or during a quiet call."""
    while True:
        allowed,pending=await asyncio.to_thread(_access,service,ticket,ready is not None)
        if not allowed:
            return
        if pending:
            ready.set()
        await asyncio.sleep(1)


async def _close_start(live,service,ticket,remote):
    # A change during the paid handshake forbids all media and tools. Read
    # only the closing receipt, just as we would after a normal departure.
    seconds=None
    with contextlib.suppress(Exception):
        async with asyncio.timeout(1.5):
            await live.send(dict(type="session.close"))
            async for event in live:
                if event.type=="session.closed":
                    seconds=getattr(getattr(event,"usage",None),"seconds",None)
                    break
    await asyncio.to_thread(cloud_voice.declined_start,service,ticket,remote,seconds)


def _can_view(service,api,invite,bot,authorize):
    """The attendee, workspace, owner grant and invitation must still agree at lookup."""
    from http.client import HTTPException
    try:
        status=participants(api).status(bot,timeout=.8)
    except (OSError,HTTPException,RuntimeError):
        # A transport error isn't evidence of departure. Check the lease and
        # workspace *after* this read, even if it failed while someone left.
        status=None
    else:
        if status!="joined":
            return False
    if authorize:
        authorize()
    revision=service.vault.metadata()["revision"]
    with store.database(service.swarm.db_path) as db:
        allowed=cloud_meet_stage.current_visit(db,service,invite,bot,revision) is not None
    if allowed and status is None:
        raise cloud_live_screen.StatusUnavailable
    return allowed


async def _watch_screen(presentation,ready):
    # Attendee opens this second socket lazily. Do not delay or interrupt audio.
    try:
        await presentation.receive(await asyncio.shield(ready))
    except Exception:
        presentation.clear()


async def visit(service, api, lobby, invite, floor, *, connect=sdk, authorize=None):
    """Wait for real admission before opening a paid Live session."""
    api=participants(api)
    bot=None
    normal=False
    opened=False
    confirmed=asyncio.Event()
    organizer_left=asyncio.Event()
    # The connector must have a finite cleanup horizon if the watcher dies.
    # An active visit still needs the checked, shorter attendance lease each second.
    maximum=invite.start+cloud_voice.LENGTH if api.supports_roster else invite.end
    maximum=max(invite.end,maximum)
    departure=None
    def leave(disruption):
        nonlocal departure
        if bot and not departure:
            departure=asyncio.create_task(asyncio.to_thread(_leave,api,bot,disruption))
    claim=asyncio.create_task(asyncio.to_thread(cloud_voice.reserve,service,invite.actor,invite.ticket,
                                              room=invite.room,expiry=maximum,invitation=invite))
    try:
        await asyncio.shield(claim)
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
        track=api.supports_roster
        video=track and api.supports_presentations
        slot=lobby.slot() if video else contextlib.nullcontext()
        async with (lobby.slot() as (address,connected),slot as incoming,
                    cloud_meet_stage.open_stage(api,lobby,invite) as stage):
            remaining=floor.limits.get(invite.ticket,maximum)-int(time.time())
            if remaining<=0 or time.time()>=invite.end:
                return
            def create_bot():
                if authorize:
                    authorize()
                # Recheck Leave and mark possible dispatch only after the host check.
                name=_name(service,invite,stage=stage)
                output={"stage":stage.url} if stage and (stage.camera or stage.present) else {}
                ref=api.create(ticket=invite.ticket,link=invite.link,name=name,remaining=remaining,
                               audio=address,presentation=incoming[0] if incoming else None,**output)
                if not api.owns(ref):
                    raise ValueError("Missing participant ID.")
                return ref,name
            async def request_admission():
                nonlocal bot
                bot,name=await asyncio.to_thread(create_bot)
                await asyncio.to_thread(_bot,service,invite.ticket,bot)
                return name
            # A cancelled coroutine cannot undo an in-flight HTTP POST. Recover
            # the issued participant ID before the outer cleanup runs.
            request=asyncio.create_task(request_admission())
            try:
                name=await asyncio.shield(request)
            except asyncio.CancelledError:
                await asyncio.gather(request,return_exceptions=True)
                raise
            joined=asyncio.Event()
            guidance=cloud_live_chat.Guidance(service,invite,bot,
                lambda:_can_view(service,api,invite,bot,authorize),lambda:"")
            async def media():
                nonlocal opened
                async with asyncio.timeout(305):
                    await joined.wait()
                    socket=await connected
                if time.time()>=floor.limits.get(invite.ticket,invite.end):
                    return
                key=await asyncio.to_thread(cloud_voice.credential,service,invite.ticket,address=invite.address)
                if authorize:
                    await asyncio.to_thread(authorize)
                identity=await asyncio.to_thread(cloud_voice.preflight,service,invite.ticket,address=invite.address)
                operator=cloud_voice.operator_binding(key)
                if operator:
                    from . import cloud_operator_live
                    if key!=identity:
                        raise store.Conflict("The operator binding changed.")
                    session=cloud_operator_live.meeting(key,authorize=authorize)
                else:
                    # Do not instantiate an avatar provider in the Studio
                    # process. A paired actor-local renderer owns its session.
                    if await asyncio.to_thread(cloud_voice.media_for,service,invite.actor,meeting=True):
                        raise store.Conflict("The agent's own renderer connection changed.")
                    session=connect(key)
                async with session as live:
                    if authorize:
                        await asyncio.to_thread(authorize)
                    profile=await asyncio.to_thread(cloud_voice.preflight,service,invite.ticket,
                                                    address=invite.address,admitted=True,
                                                    **({"expected":key} if operator else {}))
                    if incoming:
                        cloud_live_screen.offer(profile)
                    handoff=None
                    if floor.appointments.get(invite.actor) and (not operator or live.handoffs):
                        cloud_meet_handoff.offer(profile)
                        handoff=guidance.authorized
                    if stage and (not operator or live.displays):
                        stage.offer(profile)
                    remote=None
                    try:
                        async with asyncio.timeout(10):
                            # Cancellation after this send can race the acknowledgement.
                            # A confirmed exit from an empty lobby is no longer sufficient.
                            opened=True
                            await live.send(dict(type="session.start",session=profile))
                            first=await live.recv()
                        if operator and first.type=="error" and getattr(first,"status",None)=="refused":
                            raise cloud_operator_live.Refused("The operator declined this session.")
                        if first.type!="session.started":
                            raise RuntimeError("Missing Live acknowledgement.")
                        remote=first.session.id
                        await asyncio.to_thread(cloud_voice.mark_live,service,invite.ticket,remote)
                    except (Exception,asyncio.CancelledError) as error:
                        if operator and isinstance(error,cloud_operator_live.Refused):
                            await _finish(asyncio.to_thread(cloud_voice.refused_start,service,invite.ticket,"Meet"))
                        else:
                            await _finish(_close_start(live,service,invite.ticket,remote))
                        raise
                    if stage and (stage.camera or stage.present):
                        stage.start(service,bot,name,authorize)
                    revisions=0
                    def record(batch):
                        terminal=batch.pop("terminal",False)
                        return cloud_voice.process(service,invite.ticket,batch,meeting=True,terminal=terminal,
                                                   **({"stage_ready":stage.permitted} if stage else {}))
                    def observe(lines):
                        nonlocal revisions
                        if track and any(line["role"]=="user" for line in lines):
                            speakers.observe(lines)
                            revisions+=1
                    if invite.attempt or time.time()-invite.start>45:
                        floor.opened=True
                    if track:
                        from .cloud_captions import Captions
                        from .cloud_meet_presence import Attendance
                        owner=Attendance()
                        speakers=Captions(api,bot,int(time.time()*1000),transient=True)
                        guidance.organizer=lambda:(speakers.present(floor.organizer(invite))
                            if speakers.watermark and 0<=time.time()*1000-speakers.watermark<5000 else "")
                    reconciled=0
                    presentation=cloud_presentation.Presentation(bot) if incoming else None
                    poll=asyncio.Lock()
                    evidence_lock=asyncio.Lock()
                    async def check_owner(*, fresh=False):
                        async with evidence_lock:
                            owner.update(speakers.events,floor.organizer(invite))
                            if owner.left:
                                # Close the authority for tools and speech while
                                # the relay is still able to drain final usage.
                                try:
                                    await asyncio.to_thread(_host_departed,service,invite.ticket)
                                finally:
                                    organizer_left.set()
                                return
                            if owner.checked is not None and not owner.confirmed:
                                await asyncio.to_thread(_observed_host,service,invite.ticket,None)
                                owner.checked=None
                            # A recent, unambiguous host is needed to run over.
                            # No writes during the rest of an ordinary meeting.
                            clock=time.time()
                            if (fresh and owner.confirmed and maximum>invite.end and int(clock)+org_attendance.FRESH>invite.end
                                    and 0<=clock*1000-speakers.watermark<5000
                                    and (owner.checked is None or clock-owner.checked>=7)):
                                await asyncio.to_thread(_observed_host,service,invite.ticket,int(clock))
                                # The first eligible observation may come after
                                # the last scheduled poll. Only the watcher can
                                # revalidate the invitation and renew admission.
                                if owner.checked is None and floor.recheck is not None:
                                    floor.recheck.set()
                                owner.checked=clock
                    async def refresh():
                        async with poll:
                            evidence=await asyncio.to_thread(speakers.fetch,int(time.time()*1000))
                            speakers.ingest(*evidence)
                            await check_owner(fresh=True)
                            if presentation and not owner.left:
                                presentation.roster(speakers.events.values())
                    async def identify():
                        nonlocal reconciled
                        try:
                            await refresh()
                            if speakers.speech:
                                floor.opened=True
                            version=revisions
                            if speakers.captions and (speakers.changed or version!=reconciled):
                                updates=speakers.reconcile_live()
                                speakers.changed=False
                                reconciled=version
                                return updates
                        except Exception:
                            # Speaker data is optional. Keep audio, tools and receipts working.
                            if presentation:
                                presentation.clear()
                        return []
                    screens=stream=None
                    if presentation:
                        screens=cloud_live_screen.Screens(presentation,refresh,
                            lambda:_can_view(service,api,invite,bot,authorize))
                        stream=asyncio.create_task(_watch_screen(presentation,incoming[1]))
                    if track:
                        floor.check_owner[invite.ticket]=check_owner
                    try:
                        await relay(socket,live,bot,invite.actor,floor,record,confirmed=confirmed,
                                    name=name,captions=identify if track else None,
                                    boundary=speakers.boundary if track else None,on_exit=leave,screens=screens,
                                    guidance=guidance,stage=stage,handoff=handoff,observe=observe,
                                    permitted=lambda:_access(service,invite.ticket)[0])
                    finally:
                        floor.check_owner.pop(invite.ticket,None)
                        if stream:
                            stream.cancel()
                            presentation.clear()
                            await asyncio.gather(stream,return_exceptions=True)
            deadline=asyncio.timeout(max(.01,maximum-time.time()))
            try:
                async with deadline:
                    await _first(_status(api,bot,joined),media(),_control(service,invite.ticket,guidance.ready),
                                 organizer_left.wait())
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
        # A Calendar cancellation can race a participant that is already
        # closing. Keep its slot until the final database write has finished.
        async def settle():
            dropped=departed=False
            try:
                leave(False)
                if departure:
                    dropped,departed=await departure
            finally:
                try:
                    await asyncio.to_thread(cloud_voice.end,service,invite.ticket,failed=not normal,
                                            disrupted=dropped,departed=departed)
                finally:
                    floor.reserved.discard(invite.ticket)
        await _finish(settle())


def _name(service,invite,*,stage=None):
    with store.database(service.swarm.db_path,write=True) as db:
        cloud_calendar.verify(db,invite.actor,invite.address,config=service.config)
        now=int(time.time())
        cloud_voice.current(db,service,invite.ticket,now,status="opening")
        org_attendance.check(db,invite.ticket,now)
        # A lost create receipt has an unknown outcome. Never POST again.
        if not db.execute("""UPDATE org_attendance SET bot='?' WHERE ticket=?
                         AND state='active' AND bot=''""",(invite.ticket,)).rowcount:
            raise store.Conflict("This visit is already pending or has ended.")
        if stage:
            stage.permission(db)
        return store.member(db,invite.actor)["name"]


def _abandoned(workspace,ticket,now):
    """Recheck the creation marker under the same lock as _name before releasing a slot."""
    with store.database(workspace,write=True) as db:
        row=db.execute("""SELECT a.state,a.bot,a.attempt,c.expires FROM org_attendance a
                    JOIN org_calls c USING(ticket) WHERE a.ticket=? AND c.status='opening'
                    AND a.bot IN ('','?') AND (c.start<=? OR c.expires<=?)""",
                    (ticket,now-325,now-cloud_voice.FINAL_RECEIPT_GRACE)).fetchone()
        if not row:
            return
        db.execute("UPDATE org_calls SET status='interrupted',finished=? WHERE ticket=?",(now,ticket))
        if row["state"]=="active":
            # An empty marker proves no create could have left this process.
            # An unknown receipt retains its marker and cannot authorize a return.
            retry=(not row["bot"] and row["attempt"]<org_attendance.MAX_RETURNS and row["expires"]>now+15)
            org_attendance.leaving(db,ticket,now,returning=retry)


def _reconcile(service,api,now,running):
    """Finish a named participant after a delayed exit or a connector restart."""
    workspace=service.swarm.db_path
    with store.database(workspace) as db:
        if not org_attendance.installed(db):
            return False
        waiting=db.execute("""SELECT a.ticket,a.bot,a.state,c.status,coalesce(c.last_ping,c.start),c.expires
                      FROM org_attendance a JOIN org_calls c ON c.ticket=a.ticket
                      WHERE a.cleanup_until>? AND (a.bot!='' OR c.status='opening')""",(now,)).fetchall()
    api=participants(api)
    for ticket,bot,intent,status,seen,expires in waiting:
        if ticket in running:
            continue
        active=status in ("opening","live")
        if active and now<expires+cloud_voice.FINAL_RECEIPT_GRACE and (
                intent!="active" or now-seen<(325 if status=="opening" else 45)):
            continue
        if bot in ("","?"):
            if status=="opening":
                _abandoned(workspace,ticket,now)
            continue
        # A second watcher leaves healthy connections alone. A stopped one
        # may have left its participant in the room without an audio relay.
        if not api.owns(bot):
            # An old provider's outstanding departure is never transferable.
            continue
        try:
            state=api.status(bot)
            dropped=False
            if state not in ("leaving","ended"):
                dropped=status=="live" and state=="joined"
                state=api.leave(bot)
            if active:
                cloud_voice.end(service,ticket,failed=True,disrupted=dropped,departed=state=="ended")
            elif state=="ended":
                with store.database(workspace,write=True) as db:
                    org_attendance.cleared(db,ticket,now)
        except Exception:
            LOG.warning("Could not confirm a prior Meet exit. Return remains on hold.")
    return True


class _Retained(dict):
    """A superseded poll may keep current visits but cannot publish health."""


def _poll(service,calendar,api,now,running):
    workspace=service.swarm.db_path
    # Allocate the ordering fence before external I/O. An empty Calendar is
    # just as authoritative as a populated one, including on first startup.
    with store.database(workspace,write=True) as db:
        db.execute("""CREATE TABLE IF NOT EXISTS org_calendar_poll(
                    id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL)""")
        generation=db.execute("""INSERT INTO org_calendar_poll VALUES(1,1)
                    ON CONFLICT(id) DO UPDATE SET generation=generation+1 RETURNING generation""").fetchone()[0]
        following=org_attendance.following(db,now)
    _reconcile(service,api,now,running)
    error=None
    replies=[]
    try:
        events=calendar.poll(now,replies=replies,**({"following":following} if following else {}))
        if time.time()-now>=org_attendance.FRESH:
            raise store.Conflict("The calendar check took too long.")
    except Exception as exc:
        error=exc
        events={}
    with store.database(workspace,write=True) as db:
        stamp=int(time.time())
        if db.execute("SELECT generation FROM org_calendar_poll").fetchone()[0]!=generation:
            # A superseded read may neither authorize admission nor tear down
            # another watcher's confirmed connection. Use only persisted limits.
            retained=_Retained()
            for ticket in running:
                if org_attendance.installed(db) and org_attendance.allowed(db,ticket,stamp):
                    row=db.execute("SELECT expires FROM org_attendance WHERE ticket=?",(ticket,)).fetchone()
                    if row:
                        invite=running[ticket]
                        retained[invite.actor]=replace(invite,end=min(invite.end,row[0]))
            return retained
        # A slow Calendar response must not backdate a departure into the
        # receipt grace period. Explicit owner holds still have their own cutoff.
        choices=org_attendance.sync(db,cloud_calendar.approved(db,service,events),stamp)
        org_invited.sync(db,getattr(getattr(service,"config",None),"owner",None),
                         generation,now,stamp,() if error else replies)
        # Never schedule an active ticket belonging to a different watcher.
        for actor,invite in list(choices.items()):
            if invite.ticket not in running and db.execute(
                    "SELECT 1 FROM org_calls WHERE ticket=?",(invite.ticket,)).fetchone():
                del choices[actor]
    if error is not None:
        raise error
    return choices


def _host_departed(service,ticket):
    with store.database(service.swarm.db_path,write=True) as db:
        if org_attendance.allowed(db,ticket,int(time.time())):
            org_attendance.leaving(db,ticket,int(time.time()))


def _observed_host(service,ticket,now):
    with store.database(service.swarm.db_path,write=True) as db:
        org_attendance.observe_host(db,ticket,now)


def _observed(service,ok):
    # Record actual Calendar reads, even on days with no invitations. A
    # missing receipt conveys no assurance of participant or audio readiness.
    if observe:=getattr(service,"calendar_checked",None):
        try:
            observe(ok)
        except Exception:
            LOG.warning("Could not save Calendar check status.")


async def watch(service,calendar,api,lobby,stop,*,interval=20,attend=visit,
                capacity=None,observe=_observed,openings=None):
    running={}
    observation=None
    recheck=asyncio.Event()
    floors={}
    finished={}
    shortened={}
    def depart(task,reason):
        if not task.done() and not task.cancelling():
            task.cancel(reason)
    try:
        while not stop.is_set():
            recheck.clear()
            now=int(time.time())
            verified=True
            try:
                attached={i.ticket:i for i,t in running.values() if not t.done()}
                events=await asyncio.to_thread(_poll,service,calendar,api,now,attached)
            except Exception:
                LOG.warning("Could not verify current invitations. Suspending participation.")
                verified=False
                events={}
            departing=[]
            for actor,(invite,task) in tuple(running.items()):
                current=events.get(actor)
                # A change to a shorter event or cancellation still takes
                # effect immediately. Only a live, rechecked host can extend it.
                same=current and replace(current,end=invite.end)==invite
                if same:
                    # Labels are ephemeral and may change without a new ticket.
                    # A superseded poll carries no fresh identity information.
                    floor=floors[invite.physical]
                    name="" if isinstance(events,_Retained) else current.organizer
                    if name!=floor.organizer(invite):
                        floor.organizers[invite.ticket]=name
                        # Recheck the existing roster immediately, even while
                        # another request for participants is in flight.
                        if check:=floor.check_owner.get(invite.ticket):
                            await check()
                scheduled=invite.scheduled or invite.end
                if (same and not task.done() and (current.end<invite.end
                        or current.scheduled==scheduled and current.end>invite.end)):
                    # A rechecked host can restore a renewal before expiry.
                    # Replace the timer. Only a Calendar cut to the original
                    # appointment also reduces the hard limit.
                    if timer:=shortened.pop(actor,None):
                        timer.cancel()
                    if current.end<invite.end:
                        shortened[actor]=asyncio.get_running_loop().call_later(
                            max(0,current.end-time.time()),depart,task,_DEPART)
                    invite=current
                    running[actor]=(invite,task)
                    if invite.end<scheduled:
                        floor.limits[invite.ticket]=invite.end
                        if invite.ticket in floor.reserved:
                            await asyncio.to_thread(cloud_voice.shorten,service,invite.ticket,invite.end)
                if task.done() or not same or time.time()>=invite.end:
                    floors[invite.physical].organizers.pop(invite.ticket,None)
                    if timer:=shortened.pop(actor,None):
                        timer.cancel()
                    depart(task,_DEPART if verified else None)
                    departing.append((actor,task))
                    finished[invite.ticket]=invite.start+cloud_voice.LENGTH
            if departing:
                outcomes=await asyncio.gather(*(t for _,t in departing),return_exceptions=True)
                for (actor,_),outcome in zip(departing,outcomes):
                    if isinstance(outcome,store.Conflict):
                        # A private reservation may have won before claim().
                        # The durable ticket itself excludes a repeated POST.
                        finished.pop(running[actor][0].ticket,None)
                    if isinstance(outcome,Exception):
                        LOG.warning("A voice call was interrupted. Return requires a separate decision.")
                    ended,_=running.pop(actor)
                    floors[ended.physical].appointments.pop(actor,None)
            waiting=[(a,i) for a,i in events.items() if a not in running and i.ticket not in finished]
            if waiting:
                # Count the old ticket until its requested return is eligible.
                # A remote departure between polls must not free that seat twice.
                seats={i.ticket for i,_ in running.values()}
                if isinstance(events, org_attendance.Admissions):
                    seats.update(events.returning)
                available=len(waiting) if capacity is None else max(0,capacity-len(seats))
                if available and openings and not stop.is_set():
                    available=min(available,await openings(tuple(sorted(seats))))
                waiting.sort(key=lambda pair: not pair[1].attempt)
                waiting=waiting[:available]
            for actor,invite in waiting:
                if stop.is_set():
                    break
                floor=floors.setdefault(invite.physical,Floor(recheck))
                floor.appointments[actor]=invite.room
                running[actor]=(invite,asyncio.create_task(attend(service,api,lobby,invite,floor)))
            finished={k:v for k,v in finished.items() if v>now}
            floors={e.physical:floors[e.physical] for e,_ in running.values()}
            # A health write is optional and can block. Depart and save final
            # usage before attempting it, including on Calendar failure.
            if (not isinstance(events,_Retained) and hasattr(service,"calendar_checked")
                    and (not observation or observation.done())):
                # Keep at most one health write outstanding. The next Calendar
                # poll must still be able to withdraw a guest while it waits.
                observation=asyncio.create_task(asyncio.to_thread(observe,service,verified))
            wake=[asyncio.create_task(e.wait()) for e in (stop,recheck)]
            try:
                # Renewals and transfers both need a fresh Calendar decision.
                await asyncio.wait([*wake,*(t for _,t in running.values())],
                                   timeout=interval,return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in wake:
                    task.cancel()
                await asyncio.gather(*wake,return_exceptions=True)
    finally:
        if observation and not observation.done():
            observation.cancel()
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
                                         os.environ["CLOUD_CALENDAR_KEYFILE"],config=service.config)
        api=Attendee(int(os.getenv("STUDIO_ATTENDEE_PORT","8000")),os.environ["STUDIO_ATTENDEE_KEY"])
        port=int(os.getenv("CLOUD_MEET_PORT","8164"))
        lobby=Lobby(os.getenv("CLOUD_MEET_SOCKET_ORIGIN",f"ws://127.0.0.1:{port}"))
        stop=asyncio.Event()
        for sig in (signal.SIGTERM,signal.SIGINT):
            asyncio.get_running_loop().add_signal_handler(sig,stop.set)
        async with serve(lobby.accept,"127.0.0.1",port,origins=[None],
                         max_size=cloud_presentation.MAX_PACKET,max_queue=4,close_timeout=2):
            await watch(service,calendar,api,lobby,stop)
    finally:
        service.pool.close()


if __name__=="__main__":
    asyncio.run(main())
