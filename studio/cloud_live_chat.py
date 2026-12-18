"""One-way, visit-bound cues from an owner's DM to an admitted voice session."""
import asyncio
import secrets
import time

from . import org_meet_chat, org_store as store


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

    def _claim(self):
        if not self.authorized():
            return
        revision=self.service.vault.metadata()["revision"]
        with store.database(self.service.swarm.db_path,write=True) as db:
            return org_meet_chat.claim(db,int(time.time()),self.invite,self.bot,
                                       self.service.config.deployment,revision)

    def _received(self,message):
        with store.database(self.service.swarm.db_path,write=True) as db:
            org_meet_chat.received(db,self.invite.ticket,message,int(time.time()))

    def observe(self,event):
        if self.waiting and event.type=="session.commentary.appended" and (
                getattr(event,"client_event_id",None)==self.waiting):
            self.ack.set()

    async def run(self,live,active):
        while True:
            await self.ready.wait()
            self.ready.clear()
            try:
                item=await asyncio.to_thread(self._claim)
                if not item or not active():
                    continue
                message,deadline=item
                name=self.organizer()
                subject="the meeting organizer"
                if name:
                    subject+=" (public display label "+store.compact(name)+")"
                if time.time()>=deadline:
                    continue
                self.ack.clear()
                self.waiting=secrets.token_hex(16)
                async with asyncio.timeout(5):
                    await live.send(dict(type="session.commentary.append",delegation_id=None,
                        event_id=self.waiting,content="At the next natural pause, invite "+subject+
                        " to weigh in on the current discussion. Ask one brief question, then listen. "
                        "Do this once. Do not mention private messages or repeat this prompt."))
                    await self.ack.wait()
                await asyncio.to_thread(self._received,message)
            except Exception:
                # Optional delivery cannot stop audio. An uncertain send remains
                # visibly unconfirmed and will never be replayed into another session.
                pass
            finally:
                self.waiting=None
