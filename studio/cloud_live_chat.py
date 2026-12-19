"""Deliver a new DM as silent context for the same member's active Meet visit."""
import asyncio
from bisect import bisect_right
from itertools import count
import secrets
import time
from weakref import WeakValueDictionary

from . import cloud_live_screen, org_meet_chat, org_store as store, org_voice_access


# The relay observes both kinds of Live events on one loop. Their database
# writes can finish in either order. Only the in-process relay can tag a
# segment, never the JSON transcript API. No clock or network timestamps.
_order=count(1)


class Segment(dict):
    def observed(self,bot,actor):
        self.source=(bot,actor)
        self.order=next(_order)


def speech_cursors(service,call,lines):
    guide=getattr(service,"_meet_guidance",{}).get(call["ticket"])
    if not guide or guide.visit!=call["id"]:
        return {}
    # The recorder runs on a separate thread from observe().
    timeline=tuple(guide.timeline)
    return {i:timeline[bisect_right(timeline,line.order,key=lambda pair:pair[0])-1][1]
            for i,line in enumerate(lines) if isinstance(line,Segment)
            and line.source==(guide.bot,call["actor"])}


def _parts(text,name,*,owner):
    """Keep each append under 500 tokens even with entirely multibyte text."""
    sender="Your private Studio reply to the owner, already sent"
    if owner:
        sender="Private Studio DM from owner (meeting organizer"
        if name and len(name)<=56:
            sender+=", public display label "+store.compact(name)
        sender+=")"
    # One UTF-8 byte per token is a conservative bound. The suffix reserves
    # room for part numbers. Never cut a codepoint or drop the message tail.
    budget=500-len(sender.encode())-20
    raw=text.encode()
    parts=[]
    while raw:
        piece=raw[:budget].decode(errors="ignore")
        parts.append(piece)
        raw=raw[len(piece.encode()):]
    return [f"[{sender} {i}/{len(parts)}]\n{piece}" for i,piece in enumerate(parts,1)]


class Guidance:
    """Keep the voice provider acknowledgement separate from a normal chat answer."""

    def __init__(self,service,invite,bot,authorized,organizer):
        self.service=service
        self.invite=invite
        self.bot=bot
        self.authorized=authorized
        self.organizer=organizer
        self.ready=asyncio.Event()
        self.submitted={}
        self.writes=set()
        self.timeline=[]

    def _claim(self):
        # Reserve the message before checking the connection for each send.
        revision=self.service.vault.metadata()["revision"]
        with store.database(self.service.swarm.db_path,write=True) as db:
            if not org_voice_access.connected(db,self.invite.ticket,self.service.config.deployment):
                return None
            item=org_meet_chat.claim(db,int(time.time()),self.invite,self.bot,
                                     self.service.config.deployment,revision,config=self.service.config)
            if item and not self.timeline:
                self.visit,cursor=db.execute("SELECT id,dm_cursor FROM org_calls WHERE ticket=?",
                                             (self.invite.ticket,)).fetchone()
                self.timeline.append((0,cursor))
                # Keep only this active visit's integer ordering markers.
                visits=vars(self.service).setdefault("_meet_guidance",WeakValueDictionary())
                visits[self.invite.ticket]=self
            return item

    def _current(self,message):
        # A hosted write can commit and spend time returning its receipt.
        # Revalidate both the external lease and the owner's latest direction.
        if not self.authorized():
            return False
        with store.database(self.service.swarm.db_path) as db:
            return (org_voice_access.connected(db,self.invite.ticket,self.service.config.deployment)
                    and org_meet_chat.current(db,self.invite,message,int(time.time())))

    def _unsent(self,message,retry):
        with store.database(self.service.swarm.db_path,write=True) as db:
            org_meet_chat.unsent(db,self.invite.ticket,message,retry=retry)

    def _received(self,message):
        with store.database(self.service.swarm.db_path,write=True) as db:
            org_meet_chat.received(db,self.invite.ticket,message,int(time.time()))

    async def _save(self,message):
        try:
            await asyncio.to_thread(self._received,message)
        except Exception:
            # Leave an uncertain receipt intact. Never resend to repair it.
            pass

    async def flush(self):
        if self.writes:
            await asyncio.wait(tuple(self.writes),timeout=1.5)

    def observe(self,event):
        # Frames can be acknowledged out of order, including during another
        # message. Only this session has the original keys. Keep no DM text.
        key=getattr(event,"client_event_id",None)
        if event.type!="session.thinking.appended" or not isinstance(key,str):
            return
        item=self.submitted.pop(key,None)
        if not item:
            return
        message,pending=item
        pending.remove(key)
        if not pending:
            if self.timeline and message>self.timeline[-1][1]:
                self.timeline.append((next(_order),message))
            task=asyncio.create_task(self._save(message))
            self.writes.add(task)
            task.add_done_callback(self.writes.discard)

    async def run(self,live,active):
        while True:
            await self.ready.wait()
            self.ready.clear()
            unsent=None
            retry=False
            try:
                item=await asyncio.to_thread(self._claim)
                if not item:
                    continue
                message,deadline=item
                unsent=message
                if not active():
                    continue
                entry=await asyncio.to_thread(self._current,message)
                if not entry or not active():
                    continue
                sender,text=entry
                parts=_parts(text,self.organizer(),owner=sender=="owner")
                keys=[secrets.token_hex(16) for _ in parts]
                pending=set(keys)
                for key,part in zip(keys,parts):
                    # An earlier frame could have waited on the socket while
                    # the member left, the host changed or permission ended.
                    if key!=keys[0] and (not active() or
                            await asyncio.to_thread(self._current,message)!=entry):
                        break
                    if not active() or time.time()>=deadline:
                        break
                    self.submitted[key]=message,pending
                    unsent=None
                    async with asyncio.timeout(5):
                        await live.send(dict(type="session.thinking.append",delegation_id=None,
                                             event_id=key,content=part))
                # A missing acknowledgement must not block a later correction.
                await asyncio.shield(self.flush())
            except (cloud_live_screen.StatusUnavailable,org_meet_chat.AwaitingHeartbeat):
                # Only a completely unsent DM can return to the queue. Keep
                # its original visit and deadline even if the ping recovers.
                retry=True
            except Exception:
                # Optional delivery cannot stop audio. An uncertain send remains
                # visibly unconfirmed and will never be replayed into another session.
                pass
            finally:
                if unsent is not None:
                    try:
                        await asyncio.to_thread(self._unsent,unsent,retry)
                    except Exception:
                        pass
