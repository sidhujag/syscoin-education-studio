"""Private phone and attended Meet observations stay on the original local worker."""
import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from studio import agent_anam_account, agent_call_memory, agent_live, agent_live_sdk, client_live
from studio.agent_store import digest
from tests.test_agent_live import Live, fixture, ROUTE, TERMS
from tests.test_agent_anam_account import profile


class CallMemory(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.f=Live()
        self.f.setUp()
        self.addCleanup(self.f.doCleanups)
        self.agent=self.f.agent
        agent_anam_account.configure(self.agent,"renderer","test-org",
            value="synthetic-local-renderer-key",media=profile(0))

    def open(self,agent=None,media=None,channel="Studio call",cfg=None):
        agent=agent or self.agent
        media=media or profile(0)
        packet=dict(type="private" if channel=="Studio call" else "session.start",
                    session=dict(model="anam",audio={"output":{"voice":client_live.media_id(media)}}))
        record=self.f.record(agent,channel=channel,content=digest(packet))
        return agent_live.reserve(self.f.f.fleet,cfg or self.f.cfg,record,packet=packet)

    async def test_private_direct_captions_reopen_local_context_without_duplicate_or_meet_upload(self):
        grant=self.open()
        grant.dispatch()
        grant.settle({"session_id":"actual-private-session"},final=False)
        first=SimpleNamespace(type="session.input_transcript.delta",event_id="user-1",
                         start_ms=0,end_ms=400,delta="My private call reference")
        draft=SimpleNamespace(type=client_live.OUTPUT_DRAFT,event_id="draft-1",
                         start_ms=400,end_ms=900,delta="The private answer remains a draft.")
        terminal=SimpleNamespace(type="session.closed",session=SimpleNamespace(id="actual-private-session"),
                                 reason="close_requested",usage=SimpleNamespace(seconds=3))
        class Stream:
            async def __aiter__(self):
                for event in (first,first,draft,terminal):
                    yield event
            async def send(self,packet):
                return None
        delivered=[]
        async def send(data):
            delivered.append(data)
        receive=asyncio.Queue()
        relay=agent_live_sdk._Relay(grant,Stream(),send,set(),"actual-private-session")
        await relay.pump(receive.get)
        self.assertEqual(sum(d["type"]=="session.input_transcript.delta" for d in delivered),2)
        with self.agent.store() as db:
            rows=db.execute("SELECT event,role,body FROM agent_private_captions ORDER BY rowid").fetchall()
            self.assertEqual([tuple(r) for r in rows],
                 [("user-1","user",first.delta),("draft-1","draft",draft.delta)])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
        again=self.open()
        self.assertEqual(again.instructions.count(first.delta),1)
        self.assertIn(draft.delta,again.instructions)
        self.assertIn("Draft means playback was not confirmed",again.instructions)
        again.unstarted()
        meeting=self.open(channel="Meet")
        self.assertNotIn(first.delta,meeting.instructions)
        meeting.unstarted()
        # No raw local call words went through any signed Studio transport.
        self.assertNotIn(first.delta,str(self.f.f.sent))
        self.assertNotIn(draft.delta,str(self.f.f.sent))

    async def test_bound_caption_receipt_and_scope(self):
        grant=self.open()
        grant.dispatch()
        grant.settle({"session_id":"exact"},final=False)
        line=dict(type="session.input_transcript.delta",event_id="private-line",
                  start_ms=0,end_ms=1,delta="Original authorized private voice.")
        with self.assertRaises(ValueError):
            grant.remember_captions("another-session",[line])
        grant.remember_captions("exact",[line])
        grant.remember_captions("exact",[line])
        with self.assertRaises(ValueError):
            grant.remember_captions("exact",[dict(line,delta="Changed event")])
        grant.settle({"seconds":1},final=True)
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions").fetchone()[0],1)
        # A new placement/signature would not inherit the old local captions.
        from studio import agent_call_memory
        with self.agent.store() as db:
            other=dict(grant._record,reference="new-placement",ticket="new-ticket")
            self.assertEqual(agent_call_memory.context(db,other,keys=()),"")

    async def test_meet_rendered_and_audio_relays_keep_only_own_observations(self):
        for rendered in (True,False):
            with self.subTest(rendered=rendered):
                grant=self.open(channel="Meet") if rendered else self.f.reserve("Meet")
                self.assertEqual(grant.instructions,"")
                grant.dispatch()
                sid="meet-video" if rendered else "meet-audio"
                grant.settle({"session_id":sid},final=False)
                speech=SimpleNamespace(type="session.input_transcript.delta",event_id="same",
                    start_ms=0,end_ms=400,delta=sid+" actual speech")
                draft=SimpleNamespace(type=client_live.OUTPUT_DRAFT,event_id="draft",
                    start_ms=400,end_ms=900,delta=sid+" draft only")
                terminal=SimpleNamespace(type="session.closed",session=SimpleNamespace(id=sid),
                    reason="close_requested",usage=SimpleNamespace(seconds=3))
                keyed=dict(type="session.thinking.append",delegation_id=None,event_id="same",
                           content=sid+" direct colleague text")
                unkeyed=dict(type="session.thinking.append",delegation_id=None,
                             content=sid+" repeated room text")
                invitation=dict(type="session.instructions.append",delegation_id=None,event_id="invitation",
                                content="Ephemeral floor invitation")
                sent=[]
                ready=asyncio.Event()
                class Stream:
                    async def __aiter__(self):
                        await ready.wait()
                        for event in (speech,speech,draft,terminal):
                            yield event
                    async def send(self,packet):
                        sent.append(packet)
                        if len(sent)==5:
                            ready.set()
                delivered=[]
                async def send(data):
                    delivered.append(data)
                incoming=asyncio.Queue()
                for event in (keyed,keyed,unkeyed,unkeyed,invitation):
                    incoming.put_nowait(event)
                await agent_live_sdk._Relay(grant,Stream(),send,set(),sid).pump(incoming.get)
                self.assertEqual(sent,[keyed,keyed,unkeyed,unkeyed,invitation])
                self.assertEqual(sum(d["type"]=="session.input_transcript.delta" for d in delivered),2)
                with self.agent.store() as db:
                    rows=db.execute("""SELECT event,role,body FROM agent_private_captions
                                         WHERE ticket=? ORDER BY rowid""",(grant.ticket,)).fetchall()
                    self.assertEqual(len(rows),5)
                    self.assertIn(("same","user",speech.delta),[tuple(r) for r in rows])
                    self.assertIn(("text:same","context",keyed["content"]),[tuple(r) for r in rows])
                    self.assertIn(("draft","draft",draft.delta),[tuple(r) for r in rows])
                    repeated=[r["event"] for r in rows if r["body"]==unkeyed["content"]]
                    self.assertEqual(len(set(repeated)),2)
                    self.assertNotIn(invitation["content"],str([tuple(r) for r in rows]))
                with self.assertRaises(ValueError):
                    grant.remember_captions("other-session",[dict(type=agent_call_memory.MEET_TEXT,
                        event_id="same",start_ms=0,end_ms=0,delta=keyed["content"])])
                grant.remember_captions(sid,[dict(type=agent_call_memory.MEET_TEXT,
                    event_id="secret",start_ms=0,end_ms=0,delta="synthetic-local-renderer-key")])
                with self.agent.store() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM agent_private_captions WHERE ticket=?",
                        (grant.ticket,)).fetchone()[0],5)
        private=self.open()
        self.assertNotIn("actual speech",private.instructions)
        with self.agent.store() as db:
            chosen=agent_call_memory.context(db,private._record,keys=(),source="Meet")
            self.assertIn("Recent local Meet observations",chosen)
            for sid in ("meet-video","meet-audio"):
                self.assertEqual(chosen.count(sid+" actual speech"),1)
                self.assertIn(sid+" draft only",chosen)
                self.assertEqual(chosen.count(sid+" direct colleague text"),1)
                self.assertEqual(chosen.count(sid+" repeated room text"),2)
            self.assertNotIn("floor invitation",chosen)
            self.assertEqual(agent_call_memory.context(db,private._record,keys=()),"")
            for field in ("workspace","reference","identity","public_key","member"):
                self.assertEqual(agent_call_memory.context(db,dict(private._record,**{field:"other"}),
                    keys=(),source="Meet"),"")
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],2)
        private.unstarted()
        future_meet=self.open(channel="Meet")
        self.assertEqual(future_meet.instructions,"")
        future_meet.unstarted()
        self.assertNotIn("actual speech",str(self.f.f.sent))
        self.assertNotIn("direct colleague text",str(self.f.f.sent))

    async def test_failed_meet_text_send_and_private_source_are_not_retained(self):
        grant=self.f.reserve("Meet")
        grant.dispatch()
        grant.settle({"session_id":"meet"},final=False)
        class Stream:
            async def send(self,packet):
                raise OSError("send lost")
        relay=agent_live_sdk._Relay(grant,Stream(),None,set(),"meet")
        async def incoming():
            return dict(type="session.thinking.append",delegation_id=None,event_id="not-sent",
                        content="Unsent meeting text")
        with self.assertRaises(OSError):
            await relay.incoming(incoming)
        self.assertTrue(relay.captions.empty())
        grant.settle({"seconds":1},final=True)
        private=self.open()
        private.dispatch()
        private.settle({"session_id":"phone"},final=False)
        with self.assertRaises(ValueError):
            private.remember_captions("phone",[dict(type=agent_call_memory.MEET_TEXT,
                event_id="foreign",start_ms=0,end_ms=0,delta="Not a phone caption")])
        private.settle({"seconds":1},final=True)
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_private_captions'").fetchone())

    async def test_meet_renderer_closing_noop_is_not_a_sent_observation(self):
        from studio.agent_anam import Conversation
        grant=self.open(channel="Meet")
        grant.dispatch()
        grant.settle({"session_id":"closed-renderer"},final=False)
        # Exercise the actual adapter's terminal transition without needing
        # an optional provider package or any live media. The terminal event
        # is queued, but the relay's reader hasn't consumed it yet.
        live=Conversation.__new__(Conversation)
        live.closing=False
        live.turn=0
        live.reply=None
        live.ready=asyncio.Event()
        live.queue=asyncio.Queue()
        live.history=[]
        live._finish("connection_lost")
        relay=agent_live_sdk._Relay(grant,live,None,set(),"closed-renderer")
        self.assertFalse(relay.draining)
        pending=asyncio.Queue()
        pending.put_nowait(dict(type="session.thinking.append",delegation_id=None,event_id="late",
                                content="Text too late for this meeting"))
        pending.put_nowait(dict(type="session.close"))
        await relay.incoming(pending.get)
        self.assertTrue(relay.captions.empty())
        self.assertEqual(live.history,[])
        self.assertEqual((await live.recv()).type,"session.closed")
        grant.settle({"seconds":1},final=True)
        with self.agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_private_captions'").fetchone())
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
