"""An attended peer caption stays on the listening worker as meeting context."""
import asyncio
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase

from studio import agent_context, agent_live_sdk, agent_recall, agent_reflection, cloud_meet
from tests import test_agent_unified_experience as experience
from tests.borrowed_fixture import setup_fixture


class MeetPeerContext(IsolatedAsyncioTestCase):
    async def test_closed(self):
        await self.check_peer(closed=True)

    async def test_unknown_close(self):
        await self.check_peer(closed=False)

    async def check_peer(self,*,closed):
        fixture=setup_fixture(self,experience.UnifiedExperience())
        agent=fixture.agent
        grant=fixture.live.reserve("Meet")
        sid="listening-worker"
        grant.dispatch()
        grant.settle({"session_id":sid},final=False)
        grant.begin_observer(sid)

        # Studio suppresses this audio on the other tile. Deliver the actual
        # room update through the same relay input used for that listener.
        floor=cloud_meet.Floor()
        floor.listeners={"peer":[],"listener":[],"late":[],"elsewhere":[]}
        floor.admitted={"peer":1,"listener":2,"late":4,"elsewhere":1}
        floor.appointments={"peer":1,"listener":1,"late":1,"elsewhere":2}
        floor.heard("peer","Nia","The review is ready.",3)
        self.assertEqual([key for key,rows in floor.listeners.items() if rows],["listener"])
        caption,=cloud_meet._caption_messages(floor.listeners["listener"][0])
        sent=[]
        async def send(event):
            sent.append(event)
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=send),None,set(),sid)
        queue=asyncio.Queue()
        update=dict(type="session.thinking.append",delegation_id=None,content=caption)
        queue.put_nowait(update)
        queue.put_nowait(dict(type="session.close"))
        await relay.incoming(queue.get)
        await relay._close_write
        self.assertEqual(sent,[update,dict(type="session.close")])
        relay.captions.put_nowait(None)
        await relay._remember()

        def check():
            item,=agent.observations()["items"]
            self.assertEqual((item["source"],item["audience"],item["role"],item["direction"],item["speech"]),
                             ("meet_calls","meeting","context","context","context_received"))
            self.assertEqual((item["text"],item["start"],item["end"]),(caption,0,0))
            self.assertNotIn("delivery",item)
            with agent.store() as db:
                pin=agent_recall.record_pin(db,item["id"],agent)
                self.assertTrue(pin)
                self.assertEqual(agent_reflection._recent(db,experience.ROUTE),
                                 ((item,),{item["id"]:pin},False))
                self.assertEqual(agent_context.recent(db,agent,["meet_calls"],exclude_ticket=grant.ticket),([],False))
                self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
            return item,pin

        active,pin=check()
        if closed:
            grant.settle({"seconds":1},final=True)
        grant.end_observer(sid,closed=closed)
        self.assertEqual(check(),(active,pin))
        agent.consume_observations([active["id"]],retain=False)
        with agent.store() as db:
            self.assertIsNone(agent_reflection._recent(db,experience.ROUTE))
            self.assertIsNone(agent_recall.record_pin(db,active["id"],agent))
        self.assertNotIn(caption,str(fixture.team.sent))
