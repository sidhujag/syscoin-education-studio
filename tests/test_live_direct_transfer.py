"""An unattempted direct DM suffix can finish on the next signed call refresh."""
import asyncio
from types import MethodType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from studio import agent_live, agent_live_sdk, agent_messages, cloud_live_chat
from tests import test_live_context_private as fixture


class DirectTransfer(IsolatedAsyncioTestCase):
    def setUp(self):
        fixture.Context.setUp(self)
        self.grant.media=None
        self.grant.worker_media=True
        self.grant.context="meet"
        for name in ("context_access","context_fresh","live_context"):
            setattr(self.grant,name,MethodType(getattr(agent_live.Grant,name),self.grant))
        with self.agent.store() as db:
            self.grant._record=agent_live._seat(db,self.agent)
        self.live=SimpleNamespace(send=AsyncMock(return_value=None))
        self.relay=agent_live_sdk._Relay(self.grant,self.live,None,set(),"native")
        self.parts=self.message("Room number "+("木火"*156)+" ends at noon.")
        self.assertEqual(len(self.parts),3)

    def message(self,text):
        key=self.f.dm(text)
        parts=cloud_live_chat._parts(text,"",owner=True)
        return [dict(type="session.thinking.append",delegation_id=None,content=part,
                     event_id=f"chat-{key}-{'end' if i==len(parts) else 'more'}-{i:032x}")
                for i,part in enumerate(parts,1)]

    async def direct(self,frames):
        with self.assertRaises(StopAsyncIteration):
            await self.relay.incoming(AsyncMock(side_effect=[*frames,StopAsyncIteration()]))

    def issued(self):
        return [call.args[0] for call in self.live.send.await_args_list]

    def catch_up(self):
        self.assertEqual(agent_messages.catch_up(self.agent,self.f.team.exchange),"caught_up")

    async def pause(self):
        self.catch_up()
        proof=self.grant.context_fresh
        def unavailable(pins):
            self.assertTrue(proof(pins))
            return None if self.issued() else True
        with patch.object(self.grant,"context_fresh",side_effect=unavailable):
            await self.direct(self.parts)
        self.assertEqual(self.issued(),self.parts[:1])

    async def pause_pair(self):
        second=self.message("Changed route "+("Été "*91)+" via the east gate.")
        healthy=self.message("Bring water.")
        self.catch_up()
        proof=self.grant.context_fresh
        checks={}
        def unavailable(pins):
            self.assertTrue(proof(pins))
            ident,=pins
            checks[ident]=checks.get(ident,0)+1
            return None if checks[ident]==2 else True
        with patch.object(self.grant,"context_fresh",side_effect=unavailable):
            await self.direct(self.parts+second+healthy)
        prefix=self.parts[:1]+second[:1]+healthy
        self.assertEqual(self.issued(),prefix)
        return prefix,second

    async def handoff(self):
        original=asyncio.to_thread
        async def boundary(*args,**kwargs):
            result=await original(*args,**kwargs)
            if self.issued() and result==(next(iter(self.relay._chat_inputs)),None):
                self.catch_up()
            return result
        with patch.object(asyncio,"to_thread",side_effect=boundary):
            await self.direct(self.parts)

    async def test_history_arriving_during_check_is_proved_without_waiting_for_a_wake(self):
        with patch.object(self.grant,"context_fresh",wraps=self.grant.context_fresh) as proof:
            await self.handoff()
            self.assertEqual(proof.call_count,len(self.parts)-1)
        self.assertEqual(self.issued(),self.parts)
        await self.relay.refresh_context()
        self.assertEqual(self.issued(),self.parts)

    async def test_denial_of_a_newly_arrived_copy_stops_the_message(self):
        with patch.object(self.grant,"context_fresh",return_value=False) as proof:
            await self.handoff()
            proof.assert_called_once()
        await self.relay.refresh_context()
        self.assertEqual(self.issued(),self.parts[:1])

    async def test_temporary_proof_loss_preserves_only_the_unsent_suffix(self):
        siblings=self.message("Side entrance.")+self.message("Bring a map.")
        await self.pause()
        await self.direct(siblings)
        self.assertEqual(self.issued(),self.parts[:1]+siblings)
        await self.relay.refresh_context()
        await self.direct(self.parts)
        await self.relay.refresh_context()
        self.assertEqual(self.issued(),self.parts[:1]+siblings+self.parts[1:])

    async def finish_on_visit(self,second):
        complete=asyncio.Event()
        def sent(part):
            if part==second[-1]:
                complete.set()
        self.live.send.side_effect=sent
        with patch.object(self.grant,"live_context") as history:
            watcher=asyncio.create_task(self.relay.authorized())
            try:
                await asyncio.wait_for(complete.wait(),4)
                await self.direct(self.parts+second)
                self.assertFalse(watcher.done())
            finally:
                watcher.cancel()
                await asyncio.gather(watcher,return_exceptions=True)
            history.assert_not_called()

    async def test_active_visit_finishes_each_direct_input_without_opening_history(self):
        self.agent.memory(enabled=False)
        self.assertFalse(agent_live.Grant.local_recall_allowed(self.grant))
        prefix,second=await self.pause_pair()
        await self.finish_on_visit(second)
        self.assertEqual(self.issued(),prefix+self.parts[1:]+second[1:])

    async def test_correction_stops_only_the_superseded_direct_input(self):
        self.agent.memory(enabled=False)
        prefix,second=await self.pause_pair()
        first=int(self.parts[0]["event_id"].split("-")[1])
        self.f.act("message",member_id=self.f.actor,body="Moved to Friday.",supersedes=first)
        self.catch_up()
        await self.finish_on_visit(second)
        self.assertEqual(self.issued(),prefix+second[1:])

    async def test_ambiguous_resume_does_not_consume_another_unattempted_input(self):
        prefix,second=await self.pause_pair()
        self.live.send.side_effect=OSError("Provider send outcome unknown")
        with self.assertRaises(OSError):
            await self.relay.refresh_context()
        self.live.send.side_effect=None
        await self.relay.refresh_context()
        self.assertEqual(self.issued(),prefix+self.parts[1:2]+second[1:])

    async def test_local_withdrawal_still_stops_a_waiting_direct_proof(self):
        await self.pause()
        waiting=asyncio.Event()
        original=asyncio.to_thread
        async def stalled(fn,*args,**kwargs):
            if fn==self.relay._probe:
                waiting.set()
                await asyncio.Future()
            return await original(fn,*args,**kwargs)
        self.grant.current=lambda db=None:not waiting.is_set()
        with patch.object(asyncio,"to_thread",side_effect=stalled):
            await asyncio.wait_for(self.relay.authorized(),4)
        self.assertTrue(waiting.is_set())
        self.assertFalse(self.relay._can_deliver())
        self.assertEqual(self.issued(),self.parts[:1])

    async def test_lost_provider_response_never_replays_the_attempt_or_remainder(self):
        await self.pause()
        self.live.send.side_effect=OSError("Provider send outcome unknown")
        with self.assertRaises(OSError):
            await self.relay.refresh_context()
        self.live.send.side_effect=None
        await self.relay.refresh_context()
        self.assertEqual(self.issued(),self.parts[:2])

    async def test_denied_proof_ends_the_attempt(self):
        await self.pause()
        with patch.object(self.grant,"context_fresh",return_value=False):
            await self.relay.refresh_context()
        await self.relay.refresh_context()
        self.assertEqual(self.issued(),self.parts[:1])

    async def test_second_unavailable_proof_does_not_keep_retrying(self):
        await self.pause()
        with patch.object(self.grant,"context_fresh",return_value=None):
            await self.relay.refresh_context()
        await self.relay.refresh_context()
        self.assertEqual(self.issued(),self.parts[:1])

    async def test_discard_after_resumed_proof_suppresses_all_remaining_parts(self):
        await self.pause()
        ident,=self.relay._chat_inputs
        proof=self.grant.context_fresh
        def discard(pins):
            result=proof(pins)
            if ident in pins:
                self.assertTrue(result)
                self.agent.consume_observations([ident],retain=False)
            return result
        with patch.object(self.grant,"context_fresh",side_effect=discard):
            await self.relay.refresh_context()
        await self.relay.refresh_context()
        sent=self.issued()
        self.assertEqual([p for p in sent if p["event_id"].startswith("chat-")],self.parts[:1])
        self.assertEqual("".join(p["content"] for p in sent).count("corrected or withdrawn"),1)
