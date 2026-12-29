"""Meet room and speaker context reaches the attending worker before provider delivery."""
import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock

from studio import agent_inference, agent_live_sdk, agent_reflection, cloud_meet
from tests import test_agent_unified_experience as experience
from tests.borrowed_fixture import setup_fixture


async def room_frames():
    """Exercise the real room_updates and identify paths with an idle local audio stream."""
    floor=cloud_meet.Floor()
    room=asyncio.Event()
    ready=asyncio.Event()
    frames=[]

    class Audio:
        async def __aiter__(self):
            await asyncio.Future()
            yield

    class Bridge:
        async def __aiter__(self):
            floor.heard("peer","Nia","The review is ready.",floor.admitted["listener"])
            await ready.wait()
            yield SimpleNamespace(type="session.closed",reason="remote_hangup",usage=SimpleNamespace(seconds=1))

        async def send(self,event):
            frames.append(event)
            room.set()
            if len(frames)==2:
                ready.set()

    async def captions():
        await room.wait()
        return [] if ready.is_set() else [dict(display="Sam",heard="I will take a look.")]

    async with asyncio.timeout(3):
        await cloud_meet.relay(Audio(),Bridge(),"bot","listener",floor,lambda batch:dict(events=[]),
                               captions=captions,permitted=lambda:True)
    return frames


class MeetIngress(IsolatedAsyncioTestCase):
    def setUp(self):
        self.f=setup_fixture(self,experience.UnifiedExperience())
        self.grant=self.f.live.reserve("Meet")
        self.grant.dispatch()
        self.sid="listening-worker"
        self.grant.settle({"session_id":self.sid},final=False)
        self.grant.begin_observer(self.sid)
        self.provider=SimpleNamespace(send=AsyncMock())
        self.relay=agent_live_sdk._Relay(self.grant,self.provider,None,set(),self.sid)

    async def check_history(self,frames,*,closed):
        self.assertEqual(self.relay.captions.qsize(),len(frames))
        self.relay.captions.put_nowait(None)
        await self.relay._remember()
        texts=[frame["content"] for frame in frames]
        agent=self.f.agent
        with agent.store() as db:
            rows=db.execute("SELECT body FROM agent_private_captions WHERE ticket=? ORDER BY rowid",
                            (self.grant.ticket,)).fetchall()
            self.assertEqual([row[0] for row in rows],texts)
            recent=agent_reflection._recent(db,experience.ROUTE)
            self.assertCountEqual([item["text"] for item in recent[0]],texts)
            self.assertEqual(len(recent[1]),len(frames))
            for item in recent[0]:
                self.assertEqual((item["source"],item["audience"],item["role"],item["direction"],item["speech"]),
                                 ("meet_calls","meeting","context","context","context_received"))
                self.assertEqual((item["start"],item["end"]),(0,0))
                self.assertNotIn("delivery",item)
        if closed:
            self.grant.settle({"seconds":1},final=True)
        self.grant.end_observer(self.sid,closed=closed)
        with agent.store() as db:
            self.assertEqual(agent_reflection._recent(db,experience.ROUTE),recent)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
        for text in texts:
            self.assertNotIn(text,str(self.f.team.sent))

    async def test_peer_handoff_arrival_is_independent_of_send_result(self):
        frames=[dict(type="session.thinking.append",delegation_id=None,event_id=f"peer-{i}",
                     content=f"Handoff number {i} to the active listener.") for i in range(3)]
        self.provider.send.side_effect=[True,False,OSError("connection lost")]
        with self.assertRaises(OSError):
            await self.relay.incoming(AsyncMock(side_effect=frames))
        await self.check_history(frames,closed=False)
        with self.f.agent.store() as db:
            keys=[r[0] for r in db.execute(
                "SELECT event FROM agent_private_captions WHERE ticket=? ORDER BY rowid",(self.grant.ticket,))]
        self.assertEqual(keys,["text:"+f["event_id"] for f in frames])

    async def test_replayed_handoff_has_one_local_event_after_a_cut(self):
        update=dict(type="session.thinking.append",delegation_id=None,
                    event_id="handoff-retry",content="New assembly location.")
        self.provider.send.side_effect=[False,OSError("connection lost")]
        with self.assertRaises(OSError):
            await self.relay.incoming(AsyncMock(side_effect=[update,update]))
        self.relay.captions.put_nowait(None)
        await self.relay._remember()
        with self.f.agent.store() as db:
            rows=[tuple(r) for r in db.execute(
                "SELECT event,body FROM agent_private_captions WHERE ticket=?",(self.grant.ticket,))]
        self.assertEqual(rows,[("text:handoff-retry",update["content"])])

    async def test_noop_and_accepted_frames_keep_each_admission_once_in_order(self):
        room,speaker=await room_frames()
        self.assertIn("The review is ready.",room["content"])
        self.assertIn("I will take a look.",speaker["content"])
        frames=[room,speaker,room]
        self.provider.send.side_effect=[False,None,True,None]
        await self.relay.incoming(AsyncMock(side_effect=[*frames,dict(type="session.close")]))
        await self.relay._close_write
        self.assertEqual([call.args[0] for call in self.provider.send.await_args_list],frames+[dict(type="session.close")])
        await self.check_history(frames,closed=True)

    async def test_provider_error_keeps_the_received_speaker_update(self):
        room,speaker=await room_frames()
        self.provider.send.side_effect=[None,OSError("provider unavailable")]
        with self.assertRaises(OSError):
            await self.relay.incoming(AsyncMock(side_effect=[room,speaker]))
        await self.check_history([room,speaker],closed=False)

    async def test_cancel_during_send_keeps_only_the_received_room_update(self):
        room,speaker=await room_frames()
        entered=asyncio.Event()
        async def send(event):
            entered.set()
            await asyncio.Future()
        self.provider.send.side_effect=send
        task=asyncio.create_task(self.relay.incoming(AsyncMock(side_effect=[room,speaker])))
        try:
            await asyncio.wait_for(entered.wait(),3)
            self.assertEqual(self.relay.captions.qsize(),1)
        finally:
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
        self.provider.send.assert_awaited_once_with(room)
        await self.check_history([room],closed=False)

    async def rejected(self,frame):
        with self.assertRaises(ValueError):
            await self.relay.incoming(AsyncMock(side_effect=[frame]))
        self.provider.send.assert_not_awaited()
        self.assertTrue(self.relay.captions.empty())

    async def test_invalid_or_withdrawn_visit_cannot_admit_room_context(self):
        room,speaker=await room_frames()
        await self.rejected(dict(room,delegation_id="other"))
        await self.rejected(dict(room,event_id=""))
        await self.rejected(dict(room,content=self.grant.api_key))
        self.f.agent.pause()
        self.f.agent.resume()
        await self.rejected(speaker)

    async def test_withdrawn_voice_model_cannot_admit_room_context(self):
        room,_=await room_frames()
        with self.f.agent.store(write=True) as db:
            agent_inference.revoke(db,self.f.agent.actor,self.f.live.cfg.live_route)
        await self.rejected(room)
