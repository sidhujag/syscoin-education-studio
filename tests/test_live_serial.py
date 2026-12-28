"""The worker must admit a signed tool reply before its own next event sweep."""
import asyncio
import json
from functools import partial
from threading import Event
from types import SimpleNamespace as NS
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival, agent_live_sdk, agent_messages, org_arrival_mail, org_arrivals, org_store
from tests import test_agent_live
from tests.borrowed_fixture import setup_fixture


def command(name="present_steps", arguments=None, call="one"):
    return NS(type="response.event", event=dict(type="response.output_item.done",
        item=dict(type="function_call", name=name, call_id=call,
                  arguments=json.dumps(arguments or {"deck":json.dumps({"camera":False})}))))


class Socket:
    def __init__(self):
        self.events = asyncio.Queue()
        self.sent = []

    async def __aiter__(self):
        while True:
            yield await self.events.get()

    async def send(self, event):
        self.sent.append(event)
        if event["type"] == "session.close":
            self.end()

    def end(self):
        self.events.put_nowait(NS(type="session.closed", session=NS(id="sid"),
                                  reason="close_requested", usage=NS(seconds=7)))


class Signed(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.fixture = f = setup_fixture(self, test_agent_live.Live())
        agent_arrival.voice(f.agent, f.f.send, enabled=True, worker=True)
        f.agent.memory(enabled=True, profile="Private call context")
        self.grant = f.reserve()
        self.grant.dispatch()
        self.grant.settle({"session_id":"sid"}, final=False)
        f.outside(self.grant.ticket, state="live", seconds=0, remote="sid")
        with f.f.db() as db:
            db.execute("INSERT INTO org_private_voice_calls SELECT id FROM org_calls WHERE ticket=%s", (self.grant.ticket,))
            db.execute("UPDATE org_calls SET sector=%s WHERE ticket=%s",
                       (org_store.member(db,self.grant._record["member"])["sector"],self.grant.ticket))
        service = NS(config=NS(deployment="test-build"), vault=NS(metadata=lambda:dict(revision=1)))
        self.entered, self.release, self.signed = Event(), Event(), []
        self.hold = "tool"

        def exchange(packet):
            action = "tool" if "tool" in packet["data"] else packet["action"]
            self.signed.append((action,packet["serial"]))
            with org_store.database(f.f.path, write=not org_arrivals.read_only(packet)) as db:
                reply = org_arrivals.exchange(db, f.now, packet, deployment="test-build",
                    handler=partial(org_arrival_mail.handle, service=service))
            if action == self.hold:
                self.entered.set()  # Committed at Studio, still in flight on the worker.
                if not self.release.wait(5):
                    raise TimeoutError("Signed response not released")
            return reply

        exchange.studio_origin = f.f.send.studio_origin
        self.enterContext(patch.object(agent_arrival, "https", return_value=exchange))
        self.browser = []
        async def deliver(event):
            self.browser.append(event)
            return True
        self.socket = Socket()
        self.relay = agent_live_sdk._Relay(self.grant, self.socket, deliver, {"present_steps"}, "sid", worker=object())
        self.reader = asyncio.create_task(self.relay.outgoing())
        self.addAsyncCleanup(self.stop)

    async def stop(self):
        self.release.set()
        self.socket.end()
        await asyncio.gather(self.reader, return_exceptions=True)
        await self.relay.abort()

    async def test_superseded_recall_observer_checks_current_approval_again(self):
        self.hold = "voice"
        self.relay.names.add("local_recall")
        self.socket.events.put_nowait(command("local_recall", dict(query="note", cursor="", open=[])))
        self.assertTrue(await asyncio.to_thread(self.entered.wait,3))
        try:
            # Another signed event page can advance the serial of a
            # read-only approval check without changing the approval.
            await asyncio.to_thread(agent_messages.events, self.fixture.agent,
                                    agent_arrival.https(self.fixture.cfg.origin))
        finally:
            self.release.set()
        self.socket.end()
        await asyncio.wait_for(self.reader,3)
        self.assertEqual([k for k,_ in self.signed], ["voice","events","voice"])
        self.assertEqual([e["type"] for e in self.socket.sent], ["response.item.create","response.create"])
