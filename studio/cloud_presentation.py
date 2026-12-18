"""Optional, transient Google Meet presentations scoped to one Attendee visit."""
import asyncio
from base64 import b64decode
import json
import re
import time

from .cloud_captions import _label

MAX_PACKET = 1024 * 1024
_FRAME_SECONDS = 3
_ROSTER_SECONDS = 5
_LIMIT = 10  # Google Meet's simultaneous presentation limit.
_EDGES = ("join", "leave", "screenshare_start", "screenshare_stop")
_UNEXPECTED_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7]")


def settings(url):
    # The adapter defaults *both* sources to 360p unless told otherwise.
    return {"url":url, "webcam_resolution":"none", "screenshare_resolution":"720p"}


def _jpeg(encoded):
    """Check the bounded, single-scan 1280x720 canvas JPEG envelope without rendering it."""
    if not isinstance(encoded,str) or not encoded.isascii():
        return False
    raw=b64decode(encoded,validate=True)
    if not raw.startswith(b"\xff\xd8") or not raw.endswith(b"\xff\xd9"):
        return False
    pos=2
    seen=set()
    for _ in range(64):
        if pos+4>=len(raw) or raw[pos]!=255:
            return False
        marker=raw[pos+1]
        size=int.from_bytes(raw[pos+2:pos+4],"big")
        end=pos+2+size
        if size<2 or end>len(raw)-2:
            return False
        if marker==0xc0:
            # Baseline, eight-bit colour at exactly the requested resolution.
            if marker in seen or size!=17 or raw[pos+4:pos+10]!=b"\x08\x02\xd0\x05\x00\x03":
                return False
        elif marker==0xda:
            return (size==12 and raw[pos+4]==3 and {0xc0,0xdb,0xc4}<=seen
                    and len(raw)-2-end>=3600 and not _UNEXPECTED_MARKER.search(raw,end,len(raw)-2))
        elif marker not in (0xc4,0xdb,0xdd,0xe0,0xe2):
            return False
        seen.add(marker)
        pos=end
    return False


def _active(events):
    """Use the most recent edges, regardless of cursor order or overlapping pages."""
    people={}
    latest=int(time.time()*1000)+5000
    for count,event in enumerate(events):
        if count>=32768 or not isinstance(event,dict):
            return
        kind=event.get("event_type")
        if kind not in _EDGES:
            continue
        uid,at=event.get("participant_uuid"),event.get("timestamp_ms")
        if (not isinstance(uid,str) or not 0<len(uid)<=255 or not uid.isprintable()
                or type(at)!=int or not 0<at<=latest or len(people)>1024):
            return
        person=people.setdefault(uid,{})
        if at>person.get(kind,0):
            person[kind]=at
            if kind=="screenshare_start":
                person["name"]=_label(event.get("participant_name"))
    active={}
    for uid,person in people.items():
        join,leave,start,stop=(person.get(kind,0) for kind in _EDGES)
        if start<=max(leave,stop):
            continue
        # JS emits UsersUpdate, then screenshare_start stamped with Date.now().
        # Python can stamp the initial join slightly later on receipt.
        if join<=leave or start<join-(0 if leave else 1000):
            return
        active[uid]=(join,start,person["name"])
    return active


def _unique(pairs):
    data=dict(pairs)
    if len(data)!=len(pairs):
        raise ValueError("Duplicate frame field.")
    return data


class _Share:
    def __init__(self,ref,edge):
        self.ref=ref
        self.edge=edge
        self.frame=self.expiry=None

    def discard(self):
        self.frame=None
        if self.expiry:
            self.expiry.cancel()
            self.expiry=None

    def update(self,encoded):
        token=self.frame[2] if self.frame else object()
        self.discard()
        # The wire payload has no capture timestamp. Bound the lifetime by
        # arrival even if both the roster and the socket then fall silent.
        self.frame=(time.monotonic(),"data:image/jpeg;base64,"+encoded,token)
        self.expiry=asyncio.get_running_loop().call_later(_FRAME_SECONDS,self.discard)


class Presentation:
    def __init__(self,bot):
        self._bot=bot
        self._shares={}
        self._sequence=0
        self._checked=0

    def _discard(self):
        for share in self._shares.values():
            share.discard()

    def clear(self):
        self._discard()
        self._shares.clear()
        self._checked=0

    def roster(self,events):
        active=_active(events)
        if not active:
            self.clear()
            return
        self._expire()
        # Keep existing references until that presenter stops or restarts.
        # A delayed selection must never refer to a different presentation.
        for uid,share in tuple(self._shares.items()):
            if active.get(uid)!=share.edge:
                share.discard()
                del self._shares[uid]
        for uid,edge in active.items():
            if len(self._shares)>=_LIMIT:
                break
            if uid not in self._shares:
                self._sequence+=1
                self._shares[uid]=_Share(self._sequence,edge)
        self._checked=time.monotonic()

    def _expire(self):
        now=time.monotonic()
        if now-self._checked>=_ROSTER_SECONDS:
            self.clear()
        for share in self._shares.values():
            if share.frame and now-share.frame[0]>=_FRAME_SECONDS:
                share.discard()

    def available(self):
        """Only call-local references. Names are labels, never proof of identity."""
        self._expire()
        return {s.ref:s.edge[2] or f"Presenter {s.ref}" for s in self._shares.values() if s.frame}

    def _current(self,ref):
        self._expire()
        for share in self._shares.values():
            if share.frame and ((ref is None and len(self._shares)==1)
                                or (type(ref) is int and ref==share.ref)):
                return share

    def image(self,ref=None):
        if share:=self._current(ref):
            return share.frame[1]

    def presenter(self,ref=None):
        if share:=self._current(ref):
            return share.edge[2] or None

    def pin(self,ref=None):
        """A new opaque identity after a gap, revocation or presenter change."""
        if share:=self._current(ref):
            return share.frame[2]

    def _accept(self,raw):
        self._expire()
        if not self._shares:
            return
        if not isinstance(raw,(str,bytes)) or len(raw)>MAX_PACKET or not raw.isascii():
            raise ValueError()
        event=json.loads(raw,object_pairs_hook=_unique)
        if (not isinstance(event,dict) or set(event)!={"bot_id","trigger","data"}
                or event["bot_id"]!=self._bot or event["trigger"]!="realtime_video.per_participant"):
            raise ValueError()
        data=event["data"]
        if (not isinstance(data,dict) or set(data)!={"source","participant_uuid","format","frame"}
                or data["source"]!="screenshare" or not isinstance(data["participant_uuid"],str)
                or data["format"]!="jpeg"):
            raise ValueError()
        share=self._shares.get(data["participant_uuid"])
        if share is None:
            if len(self._shares)<_LIMIT:
                self._discard()
        elif _jpeg(data["frame"]):
            share.update(data["frame"])
        else:
            share.discard()

    async def receive(self,socket):
        try:
            async for raw in socket:
                try:
                    self._accept(raw)
                except (ValueError,RecursionError):
                    self._discard()
                del raw
                await asyncio.sleep(0)
        except Exception:
            # Video is optional. A transport error must not end the audio relay.
            pass
        finally:
            self.clear()
