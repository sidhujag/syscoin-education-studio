"""Default host discovers local connection allowances, not unrelated work flags."""
import asyncio
from contextlib import nullcontext,redirect_stdout
from io import StringIO
import json
from pathlib import Path
import runpy
from threading import Event,Timer
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival,agent_cloud,agent_models,agent_stream
from tests import test_agent_mailbox as fixture
from tests import test_agent_stream as stream_fixture
from tests.test_agent_hiring import PARENT


class Host(TestCase):
    def setUp(self):
        self.f=fixture.Mailbox()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.agent=self.f.agent
        self.fleet=self.f.f.f.fleet
        self.serve=runpy.run_path(str(Path(__file__).resolve().parents[1]/"ops/agent/worker_host.py"))["serve"]
        self.stop=Event()
        timer=Timer(4,self.stop.set)
        timer.start()
        self.addCleanup(timer.cancel)
        self.enterContext(patch.object(agent_cloud,"deployment",side_effect=lambda:nullcontext(self.fleet)))
        self.enterContext(patch.object(agent_arrival,"https",return_value=self.f.f.f.send))
        self.enterContext(patch.dict("os.environ",{"AGENT_REALTIME":"1"}))
        self.enterContext(redirect_stdout(StringIO()))
        self.model=self.enterContext(patch.object(agent_models,"complete"))

    def test_default_personal_mailbox_uses_provider_hint_without_studio_or_inference(self):
        self.f.configure(recipients=[],daily=0)
        first_poll=Event()
        socket_closed=Event()
        test=self
        class Socket:
            async def __aenter__(self):
                return self
            async def __aexit__(self,*args):
                socket_closed.set()
            async def send(self,raw):
                test.assertEqual(json.loads(raw),dict(type="subscribe",inbox_ids=[fixture.INBOX],event_types=["message.received"]))
            async def recv(self):
                if not first_poll.is_set():
                    while not first_poll.is_set():
                        await asyncio.sleep(.01)
                if not hasattr(self,"sent"):
                    self.sent=True
                    test.f.f.now+=11
                    test.f.native=dict(inbox_id=fixture.INBOX,message_id="native",thread_id="thread-1",
                        timestamp=test.f.f.now,labels=["received"],to=[fixture.INBOX],subject="Incoming",
                        text="Actual private mail.",authentication_results={"dmarc":"pass","dmarc_domain":"example.org"},
                        **{"from":fixture.CONTACT})
                    return json.dumps(dict(type="subscribed",inbox_ids=[fixture.INBOX]))
                await asyncio.Future()
        poll=fixture.local.Tools.poll
        def capture(tool,**kw):
            result=poll(tool,**kw)
            first_poll.set()
            if result=="observed":
                self.stop.set()
            return result
        with patch.object(agent_stream,"_connect_mailbox",return_value=Socket()) as mail, \
                patch.object(agent_stream,"_connect") as studio, \
                patch.object(fixture.local.Tools,"poll",capture),patch.object(Path,"write_text"):
            self.assertEqual(self.serve([PARENT],60,self.stop),0)
        mail.assert_called_once_with(fixture.KEY)
        studio.assert_not_called()
        self.assertTrue(socket_closed.is_set())
        with self.agent.store() as db:
            (_,item),=fixture.local.pending(db,self.agent)
            self.assertEqual(item["preview"],"Actual private mail.")
            self.assertEqual(item["text"],"")
        # Only the pending preview carries this excerpt. Once considered,
        # the source still reopens the original through the approved mailbox.
        message, = self.agent.history("Incoming")["personal"]["items"]
        self.assertEqual(message["source"],"personal_mail")
        self.agent.consume_observations([message["id"]],retain=True)
        retained, = self.agent.open_observations([message["id"]])["items"]
        self.assertNotIn("Actual private mail.",str(retained))
        fixture.assert_original(self,message["id"],"incoming","Actual private mail.")
        self.assertFalse(self.f.sent)
        self.model.assert_not_called()

    def test_default_natural_memory_opens_only_signed_listener(self):
        self.agent.memory(enabled=True)
        service=SimpleNamespace(swarm=SimpleNamespace(db_path=self.f.f.f.path),
                                config=SimpleNamespace(deployment="test-build",encryption=None))
        peers=[]
        def connect(origin):
            peer=stream_fixture.Peer(service,origin)
            peers.append(peer)
            return peer
        with patch.object(agent_stream,"_connect",side_effect=connect) as studio, \
                patch.object(agent_stream,"_connect_mailbox") as mail,patch.object(Path,"write_text"):
            # A stop from the existing authenticated wake, after successful proof.
            original=agent_stream.Connections._read
            async def read(manager,slot,session,handler):
                self.stop.set()
                await original(manager,slot,session,handler)
            with patch.object(agent_stream.Connections,"_read",read):
                self.assertEqual(self.serve([PARENT],60,self.stop),0)
        studio.assert_called_once()
        mail.assert_not_called()
        self.assertEqual(len(peers),1)
        self.assertEqual(peers[0].proof["identity"],self.agent.identity)
        self.assertTrue(peers[0].closed.is_set())
        self.model.assert_not_called()

    def test_default_local_and_explicit_poll_only_do_not_dial(self):
        for realtime in ("1","0"):
            with self.subTest(realtime=realtime):
                stop=Event()
                if realtime=="0":
                    self.agent.memory(enabled=True)
                    self.f.configure(recipients=[],daily=0)
                with patch.dict("os.environ",{"AGENT_REALTIME":realtime}), \
                        patch.object(agent_stream,"_connect") as studio, \
                        patch.object(agent_stream,"_connect_mailbox") as mail, \
                        patch.object(Path,"write_text",side_effect=lambda *a,**kw:stop.set()) as heartbeat:
                    self.assertEqual(self.serve([PARENT],60,stop),0)
                studio.assert_not_called()
                mail.assert_not_called()
                heartbeat.assert_called_once()
        self.model.assert_not_called()
