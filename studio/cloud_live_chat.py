"""One-way, visit-bound cues from an owner's DM to an admitted voice session."""
import asyncio
import secrets
import time

from . import cloud_live_screen, org_meet_chat, org_store as store


class Guidance:
    """Keep the voice provider acknowledgement separate from a normal chat answer."""

    def __init__(self,service,invite,bot,authorized,organizer):
        self.service=service
        self.invite=invite
        self.bot=bot
        self.authorized=authorized
        self.organizer=organizer
        self.ready=asyncio.Event()
        self.ack=asyncio.Event()
        self.waiting=None
        self.submitted={}
        self.writes=set()

    def _claim(self):
        # Reserve only the locally bound message. Check the connector and
        # attendee once, after this transaction and just before transmission.
        revision=self.service.vault.metadata()["revision"]
        with store.database(self.service.swarm.db_path,write=True) as db:
            return org_meet_chat.claim(db,int(time.time()),self.invite,self.bot,
                                       self.service.config.deployment,revision)

    def _current(self,message):
        # A hosted write can commit and spend time returning its receipt.
        # Revalidate both the external lease and the owner's latest direction.
        if not self.authorized():
            return False
        with store.database(self.service.swarm.db_path) as db:
            return org_meet_chat.current(db,self.invite,message,int(time.time()))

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
        # The five-second wait paces submissions. It is not an ACK deadline.
        # Only this visit holds the original client IDs, even after a timeout.
        key=getattr(event,"client_event_id",None)
        if event.type!="session.commentary.appended" or not isinstance(key,str):
            return
        message=self.submitted.pop(key,None)
        if message is None:
            return
        task=asyncio.create_task(self._save(message))
        self.writes.add(task)
        task.add_done_callback(self.writes.discard)
        if key==self.waiting:
            self.ack.set()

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
                if not active() or not await asyncio.to_thread(self._current,message) or not active():
                    continue
                name=self.organizer()
                subject="the meeting organizer"
                if name:
                    subject+=" (public display label "+store.compact(name)+")"
                if time.time()>=deadline:
                    continue
                self.ack.clear()
                self.waiting=secrets.token_hex(16)
                async with asyncio.timeout(5):
                    self.submitted[self.waiting]=message
                    unsent=None
                    await live.send(dict(type="session.commentary.append",delegation_id=None,
                        event_id=self.waiting,content="At the next natural pause, invite "+subject+
                        " to weigh in on the current discussion. Ask one brief question, then listen. "
                        "Do this once. Do not mention private messages or repeat this prompt."))
                    await self.ack.wait()
                await asyncio.shield(self.flush())
            except cloud_live_screen.StatusUnavailable:
                retry=True
            except Exception:
                # Optional delivery cannot stop audio. An uncertain send remains
                # visibly unconfirmed and will never be replayed into another session.
                pass
            finally:
                self.waiting=None
                if unsent is not None:
                    try:
                        await asyncio.to_thread(self._unsent,unsent,retry)
                    except Exception:
                        pass
