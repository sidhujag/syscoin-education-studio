"""The next native refresh must distinguish an empty selection from a failed read."""
from contextlib import nullcontext
from types import MethodType, SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_call_memory as memory, agent_live
from studio import agent_live_sdk, agent_messages, agent_observation_turn as attention, client_live


class ContextRefresh(IsolatedAsyncioTestCase):
    async def test_explicit_chat_and_shared_input_keep_other_sources_and_retryable_content(self):
        from contextlib import closing
        import sqlite3
        from unittest.mock import AsyncMock
        seat=dict(workspace="workspace",reference="reference",member="member")
        # The visit precedes its local history copy. Exercise the real native
        # source check on an empty store using the fixture's current placement.
        agent=SimpleNamespace(store=lambda:closing(sqlite3.connect(":memory:")))
        self.enterContext(patch.object(attention,"_source_scope",return_value=tuple(seat.values())))
        grant=SimpleNamespace(context="meet",media=None,api_key="fixture-key",
                              current=lambda db=None:True,_record=seat,_agent=agent)
        provider=SimpleNamespace(send=AsyncMock(return_value=False))
        relay=agent_live_sdk._Relay(grant,provider,None,set(),"session")
        def ident(key):
            return attention.qualify("studio_chat",key,list(seat.values()),{})
        async def send(key):
            event=dict(type="session.thinking.append",delegation_id=None,
                       content="Same text",event_id=f"chat-{key}-end-"+"a"*32)
            with self.assertRaises(StopAsyncIteration):
                await relay.incoming(AsyncMock(side_effect=[event,StopAsyncIteration()]))
        # A frame already submitted on the native path is not sent again.
        relay.context_seen[ident(1)]="a"
        await send(1)
        provider.send.assert_not_awaited()
        # A rejected frame never suppresses the same signed observation.
        await send(3)
        self.assertNotIn(ident(3),relay._chat_inputs)
        provider.send.return_value=None
        await send(3)
        await send(3)
        self.assertIn(ident(3),relay._chat_inputs)
        self.assertEqual(provider.send.await_count,2)
        # An unrepresentable id cannot pass as an early history copy.
        await send(2**63)
        self.assertNotIn(ident(2**63),relay._chat_inputs)
        self.assertEqual(provider.send.await_count,2)

    async def check(self, obstacle, *, newer=True):
        phase="opening"
        frames=[]
        scope=("workspace","reference","member")
        def message(key,text):
            return dict(id=key,kind="message",sender="owner",name="Owner",thread="dm:member",
                        title="Member",at=100+key,text=text)
        rows=[message(1,"A"*client_live.HINT_BYTES+"Use the west entrance.")]
        update=message(2,"Use the east entrance instead.")
        def items(*args,**kwargs):
            return [attention._item("studio_chat",scope,row["id"],row,row["at"]) for row in rows]
        def retained(db,agent,keys):
            return [item for item in items() if item["id"] in keys]
        def sweep(*args):
            if phase=="resume":
                if obstacle=="sweep":
                    raise OSError()
                if obstacle in ("off","more"):
                    return obstacle
            return "caught_up"
        def snapshot(pins,native):
            if not observer() or phase=="resume" and obstacle=="page":
                raise wire.ResponseRejected()
            return dict(pins),set()
        observers=0
        def observer():
            nonlocal observers
            if phase=="resume":
                observers+=1
                if obstacle=="observer" and observers==2:
                    return False
            return True
        async def send(frame):
            frames.append(frame["content"])

        grant=SimpleNamespace(context="private",worker_media=True,current=lambda db=None:True,observer_current=observer,
            source_snapshot=snapshot,
            _cfg=SimpleNamespace(live_route="private",origin="fixture"),_record={},api_key="fixture-key",
            _agent=SimpleNamespace(store=lambda:nullcontext(object())),
            context_fresh=lambda pins:None if len(frames)>=2 and phase=="opening" else True)
        grant.live_context=MethodType(agent_live.Grant.live_context,grant)
        grant.context_access=MethodType(agent_live.Grant.context_access,grant)
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(send=send),None,set(),"session",worker=object())
        with (patch.object(memory,"natural_authority",return_value=("private",("studio_chat",))),
              patch.object(memory,"_own_replies",return_value={}),
              patch.object(attention,"observations",items),patch.object(attention,"open_ids",retained),
              patch.object(agent_messages,"catch_up",sweep),
              patch.object(wire,"https",return_value=object()),
              patch.object(agent_live,"_source",return_value=(None,[grant.api_key]))):
            await relay.refresh_context()
            # Interrupt the first actual record after the header-only frame.
            self.assertEqual(len(frames),2)
            self.assertIn(items()[0]["id"],"".join(frames))
            phase="resume"
            if newer:
                rows.append(update)
            await relay.refresh_context()
            if obstacle=="observer":
                self.assertEqual(observers,2)
            if obstacle and not (newer and obstacle=="sweep"):
                self.assertEqual(len(frames),2)
            else:
                self.assertGreater(len(frames),2)
            phase="healthy"
            if not newer:
                rows.append(update)
            await relay.refresh_context()
            await relay.refresh_context()
        text="".join(frames)
        self.assertEqual(text.count("Use the west entrance."),int(not obstacle))
        if not obstacle:
            self.assertLess(text.index("Use the west entrance."),text.index(update["text"]))
        self.assertEqual(text.count(update["text"]),1)

    async def test_failed_selection_cannot_resume_a_previous_message(self):
        for obstacle in ("observer","page"):
            with self.subTest(obstacle=obstacle):
                await self.check(obstacle)

    async def test_incomplete_sweep_cannot_establish_an_empty_refresh(self):
        for obstacle in ("sweep","off","more"):
            with self.subTest(obstacle=obstacle):
                await self.check(obstacle,newer=False)

    async def test_clean_refresh_and_independently_verified_new_input(self):
        await self.check(None,newer=False)
        await self.check(None)
        await self.check("sweep")
