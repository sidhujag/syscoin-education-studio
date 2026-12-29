"""Actual signed group events, source-scoped actor-owned call context."""
import os
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch
from studio import agent_call_memory,agent_inference,agent_arrival,agent_messages,agent_live,agent_model_pool,client_dialogue
from tests.borrowed_fixture import setup_fixture
from tests import live_source_fixture
from tests import test_reference_events as fixture, test_agent_operator_accounts as accounts
from tests.test_agent_live import TERMS


class Context(TestCase):
    def setUp(self):
        self.f=fixture.LocalObservations()
        setup_fixture(self,self.f)
        self.agent=self.f.agent
        self.route=accounts.MODEL
        self.enterContext(patch.dict(os.environ,dict(zip(accounts.NAMES,accounts.KEYS)),
                          AGENT_MODEL_POOLS=accounts.config(accounts=accounts.NAMES)))
        grant=dict(TERMS,private=True)
        label=grant.pop("pool")
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,key_env=agent_model_pool.reference(label),**grant)
        self.agent.prefer(self.route)
        self.agent.memory(enabled=True)
        self.assertFalse(self.agent.continuation()["enabled"])
        self.grant=SimpleNamespace(context="private",media=True,_agent=self.agent,
            _cfg=SimpleNamespace(live_route=self.route,origin="",voice=True),
            _record=dict(member=self.f.actor),api_key=accounts.KEYS[0],anam_account=None,
            observer_current=lambda:True,current=lambda db=None:True)
        self.enterContext(patch.object(agent_arrival,"https",return_value=self.f.team.exchange))
        # These tests have a synthetic voice authority, but actual signed
        # Studio event selection. Actual combined voice/source exchange is
        # exercised in RemoteConsent and the SQLite/PG RTC fixtures.
        def source_snapshot(pins,native):
            if not self.grant.observer_current():
                raise ValueError("Check the current call authority.")
            visible=live_source_fixture.visible(self.grant,pins)
            if not self.grant.current():
                raise ValueError("Check the current call authority.")
            return visible,set()
        self.grant.source_snapshot=source_snapshot

    def test_multipart_chat_and_signed_history_present_one_whole_message(self):
        import asyncio
        from types import MethodType
        from unittest.mock import AsyncMock
        from studio import agent_live_sdk,cloud_live_chat
        self.grant.media=None
        self.grant.worker_media=True
        self.grant.context="meet"
        self.grant.context_access=MethodType(agent_live.Grant.context_access,self.grant)
        self.grant.context_fresh=MethodType(agent_live.Grant.context_fresh,self.grant)
        self.grant.live_context=MethodType(agent_live.Grant.live_context,self.grant)
        with self.agent.store() as db:
            self.grant._record=agent_live._seat(db,self.agent)
        body="First section "+"ABC"*158+" last section."
        key=self.f.dm(body)
        parts=cloud_live_chat._parts(body,"",owner=True)
        self.assertEqual(len(parts),2)
        frames=[dict(type="session.thinking.append",delegation_id=None,content=part,
                     event_id=f"chat-{key}-{kind}-"+"a"*32) for kind,part in zip(("more","end"),parts)]

        async def replay(order):
            live=SimpleNamespace(send=AsyncMock(return_value=None))
            relay=agent_live_sdk._Relay(self.grant,live,None,set(),"synthetic-session")
            async def events():
                if order=="shared":
                    await relay.refresh_context()
                yield frames[0]
                if order=="between":
                    await relay.refresh_context()
                if order!="incomplete":
                    yield frames[1]
            incoming=events()
            with self.assertRaises(StopAsyncIteration):
                await relay.incoming(incoming.__anext__)
            await relay.refresh_context()
            sent="".join(call.args[0]["content"] for call in live.send.await_args_list)
            self.assertEqual(sent.count("First section"),1)
            self.assertEqual(sent.count(" last section."),1)
            self.assertIn("".join(parts) if order=="direct" else body,sent)
        for order in ("direct","between","incomplete","shared"):
            with self.subTest(order=order):
                asyncio.run(replay(order))

    def test_direct_native_parts_preserve_only_current_input_and_a_valid_sibling(self):
        import asyncio
        from types import MethodType
        from unittest.mock import AsyncMock
        from studio import agent_live_sdk,agent_observation_turn as attention,cloud_live_chat
        self.grant.media=None
        self.grant.context="meet"
        self.grant.context_fresh=MethodType(agent_live.Grant.context_fresh,self.grant)
        with self.agent.store() as db:
            self.grant._record=agent_live._seat(db,self.agent)

        async def check(case):
            text="The library "+("区"*160)+" opens at noon."
            first=self.f.dm(text)
            other="Use the side entrance."
            second=self.f.dm(other)
            parts=cloud_live_chat._parts(text,"",owner=True)
            self.assertEqual(len(parts),2)
            def frame(key,kind,part):
                return dict(type="session.thinking.append",delegation_id=None,
                            event_id=f"chat-{key}-{kind}-"+"a"*32,content=part)
            sent=[]
            async def append(part):
                sent.append(part["content"])
                if case=="between" and len(sent)==1:
                    self.agent.consume_observations([ident],retain=False)
            live=SimpleNamespace(send=AsyncMock(side_effect=append))
            relay=agent_live_sdk._Relay(self.grant,live,None,set(),"synthetic-session")
            ident=attention.qualify("studio_chat",first,
                [self.grant._record[k] for k in ("workspace","reference","member")],{})
            signed=self.grant.source_snapshot
            def proof(pins,native):
                visible,valid=signed(pins,native)
                if ident in pins:
                    if case=="during":
                        self.agent.consume_observations([ident],retain=False)
                    if case=="denied":
                        visible.pop(ident,None)
                return visible,valid
            async def events():
                yield frame(first,"more",parts[0])
                self.assertFalse(sent)
                if case=="amendment":
                    new=self.f.act("message",member_id=self.f.actor,body="Open at ten.",supersedes=first)["event_id"]
                    page=agent_messages.events(self.agent,self.f.team.exchange,after=second)
                    with self.agent.store(write=True) as db:
                        scope=agent_messages._scope(db)
                        agent_messages._store_observations(db,scope,[r for r in page["events"] if r["id"]==new])
                        self.assertEqual(agent_messages._amendment(db,scope,first)[0],new)
                elif case!="before_copy":
                    agent_messages.catch_up(self.agent,self.f.team.exchange)
                if case=="discard":
                    self.agent.consume_observations([ident],retain=False)
                yield frame(first,"end",parts[1])
                yield frame(second,"end",cloud_live_chat._parts(other,"",owner=True)[0])
            with patch.object(self.grant,"source_snapshot",side_effect=proof), self.assertRaises(StopAsyncIteration):
                await relay.incoming(events().__anext__)
            attempted=case in ("current","before_copy","between")
            self.assertEqual(ident in relay._chat_inputs,attempted)
            self.assertEqual(sent[:-1],parts[:1] if case=="between" else parts if attempted else [])
            self.assertEqual(sent[-1],cloud_live_chat._parts(other,"",owner=True)[0])
        for case in ("before_copy","current","discard","denied","during","between","amendment"):
            with self.subTest(case=case):
                asyncio.run(check(case))

    def test_native_append_rechecks_exact_fresh_source_after_context_read(self):
        import asyncio
        from types import MethodType
        from studio import agent_live_sdk,agent_observation_turn as attention
        self.grant.media=None
        self.grant.worker_media=True
        self.grant.context_access=MethodType(agent_live.Grant.context_access,self.grant)
        self.grant.context_fresh=MethodType(agent_live.Grant.context_fresh,self.grant)
        event=self.f.dm("Exact private source for native call.")
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        with self.agent.store() as db:
            item=next(i for i in attention.observations(db,self.agent,["studio_chat"]) if i["source_id"]==event)
        changed=False
        def current(db=None):
            nonlocal changed
            if changed:
                # A real local source discard between the context read and
                # awaited provider dispatch must not leak a new fragment.
                self.agent.consume_observations([item["id"]],retain=False)
                changed=False
            return True
        self.grant.current=current
        def read(query,seen):
            nonlocal changed
            context=agent_call_memory.live_context(self.grant,query,seen)
            self.assertIn("Exact private source",context)
            changed=True
            return context
        self.grant.live_context=read
        sent=[]
        class Socket:
            async def send(self,packet): sent.append(packet)
        relay=agent_live_sdk._Relay(self.grant,Socket(),None,set(),"synthetic-session")
        asyncio.run(relay.refresh_context())
        self.assertEqual(sent,[])
        self.assertEqual(relay.context_seen,{})
        with self.agent.store() as db:
            self.assertFalse(attention.open_ids(db,self.agent,[item["id"]]))
        # A genuine newly admitted source is still eligible, and a later
        # discard emits a withdrawal notice without retransmitting its body.
        self.grant.live_context=lambda query,seen:agent_call_memory.live_context(self.grant,query,seen)
        event=self.f.dm("A new exact private source.")
        asyncio.run(relay.refresh_context())
        self.assertIn("A new exact private source.",str(sent))
        with self.agent.store() as db:
            item=next(i for i in attention.observations(db,self.agent,["studio_chat"]) if i["source_id"]==event)
        self.agent.consume_observations([item["id"]],retain=False)
        previous=len(sent)
        asyncio.run(relay.refresh_context())
        self.assertIn("corrected or withdrawn",str(sent[previous:]))
        self.assertNotIn("A new exact private source.",str(sent[previous:]))
        self.assertEqual(relay.context_seen[item["id"]],"withdrawn")

    def test_slow_signed_replay_keeps_one_context_read_until_authorized_send(self):
        import asyncio
        import time
        from types import MethodType
        from unittest.mock import AsyncMock
        from studio import agent_live_sdk
        self.f.dm("A live update despite network latency.")
        self.grant.media=None
        self.grant.worker_media=True
        self.grant.context_access=MethodType(agent_live.Grant.context_access,self.grant)
        self.grant.context_fresh=MethodType(agent_live.Grant.context_fresh,self.grant)
        calls=[]
        def observer():
            calls.append("observer")
            time.sleep(.08)
            return True
        self.grant.observer_current=observer
        self.grant.live_context=lambda query,seen:agent_call_memory.live_context(self.grant,query,seen)
        def signed(request):
            calls.append(request["action"])
            time.sleep(.08)
            return self.f.team.exchange(request)
        async def scenario():
            provider=SimpleNamespace(send=AsyncMock())
            relay=agent_live_sdk._Relay(self.grant,provider,None,set(),"fixture",worker=object())
            # Four ordinary checks take more than either optional wait.
            for _ in range(2):
                with self.assertRaises(TimeoutError):
                    async with asyncio.timeout(.10):
                        await relay.refresh_context()
                self.assertFalse(relay.context_seen)
                provider.send.assert_not_awaited()
            # The same in-flight scratch read continues, not a third replay.
            await relay.refresh_context()
            frames=[call.args[0] for call in provider.send.await_args_list]
            self.assertEqual(calls,["observer","events","observer","events"]+
                             ["observer","events"]*len(frames))
            self.assertTrue(frames)
            self.assertTrue(all(frame["type"]=="session.thinking.append" for frame in frames))
            joined="".join(frame["content"] for frame in frames)
            self.assertEqual(joined.count("A live update despite network latency."),1)
            self.assertEqual(len({frame["event_id"] for frame in frames}),len(frames))
            self.assertIsNone(relay._context_read)
            self.assertTrue(relay.context_seen)
            await relay.abort()
        with patch.object(agent_arrival,"https",return_value=signed):
            asyncio.run(scenario())

    def test_fresh_signed_group_body_cannot_cross_delayed_final_observer(self):
        import asyncio
        from types import MethodType
        from unittest.mock import AsyncMock
        from studio import agent_live_sdk
        room=self.f.room()
        self.f.post(room,"Workshop source before final observer.")
        self.grant.media=None
        self.grant.worker_media=True
        self.grant.context_access=MethodType(agent_live.Grant.context_access,self.grant)
        self.grant.context_fresh=MethodType(agent_live.Grant.context_fresh,self.grant)
        checks=[]
        def observer():
            checks.append(1)
            if len(checks)==3:
                self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
            return True
        self.grant.observer_current=observer
        self.grant.live_context=lambda query,seen:agent_call_memory.live_context(self.grant,query,seen)
        async def scenario():
            provider=SimpleNamespace(send=AsyncMock())
            relay=agent_live_sdk._Relay(self.grant,provider,None,set(),"fixture",worker=object())
            await relay.refresh_context()
            self.assertEqual(len(checks),3)
            provider.send.assert_not_awaited()
            self.assertEqual(relay.context_seen,{})
            self.f.dm("A newly authorized owner source.")
            await relay.refresh_context()
            output="".join(call.args[0]["content"] for call in provider.send.await_args_list)
            self.assertIn("A newly authorized owner source.",output)
            self.assertNotIn("Workshop source before final observer.",output)
        asyncio.run(scenario())

    def test_reused_signed_group_body_cannot_cross_later_removal(self):
        import asyncio
        import threading
        from types import MethodType
        from unittest.mock import AsyncMock
        from studio import agent_live_sdk
        room=self.f.room()
        self.f.post(room,"Workshop source before removal.")
        self.grant.media=None
        self.grant.worker_media=True
        self.grant.context_access=MethodType(agent_live.Grant.context_access,self.grant)
        self.grant.context_fresh=MethodType(agent_live.Grant.context_fresh,self.grant)
        completed=threading.Event()
        release=threading.Event()
        def read(query,seen):
            result=agent_call_memory.live_context(self.grant,query,seen)
            self.assertIn("Workshop source before removal.",result)
            completed.set()
            release.wait(2)
            return result
        self.grant.live_context=read
        async def scenario():
            provider=SimpleNamespace(send=AsyncMock())
            relay=agent_live_sdk._Relay(self.grant,provider,None,set(),"fixture",worker=object())
            try:
                with self.assertRaises(TimeoutError):
                    async with asyncio.timeout(.05):
                        await relay.refresh_context()
                self.assertTrue(await asyncio.to_thread(completed.wait,2))
                self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
                release.set()
                await relay.refresh_context()
                provider.send.assert_not_awaited()
                self.assertEqual(relay.context_seen,{})
                self.assertIsNone(relay._context_read)
                self.grant.live_context=lambda query,seen:agent_call_memory.live_context(self.grant,query,seen)
                self.f.dm("A newly authorized owner source.")
                await relay.refresh_context()
                output="".join(call.args[0]["content"] for call in provider.send.await_args_list)
                self.assertIn("A newly authorized owner source.",output)
                self.assertNotIn("Workshop source before removal.",output)
            finally:
                release.set()
        asyncio.run(scenario())

    def test_correction_withdraws_both_exposed_source_and_answer_once(self):
        source=self.f.dm("Use Magnolia.")
        transport=self.f.team.exchange
        incoming,=agent_messages.poll(self.agent,transport,observe=True)["result"]["messages"]
        answer=agent_messages.deliver(self.agent,source,"Magnolia selected.",transport,
                                      source=incoming["source"])["result"]["event"]
        seen={}
        self.assertIn("Magnolia selected.",agent_call_memory.live_context(self.grant,seen=seen))
        old=[next(key for key in seen if key.startswith(f"studio_chat:{event}:")) for event in (source,answer)]
        self.f.act("message",member_id=self.f.actor,body="Use Cherry instead.",reply_to=source,supersedes=source)
        update=agent_call_memory.live_context(self.grant,seen=seen)
        self.assertIn("Use Cherry instead.",update)
        self.assertNotIn("Magnolia",update)
        for key in old:
            self.assertEqual(seen[key],"withdrawn")
            self.assertIn(key,update)
        self.assertEqual(agent_call_memory.live_context(self.grant,seen=seen),"")
        self.assertNotIn("Magnolia",agent_call_memory.live_context(self.grant,"Magnolia"))

    def test_signed_current_group_context_and_authority(self):
        room=self.f.room()
        self.f.post(room,"Group source Atlas readiness.")
        self.f.dm("Owner source Walnut decision.")
        context=agent_call_memory.live_context(self.grant,"Atlas")
        self.assertIn("Group source Atlas readiness.",context)
        self.assertIn("Owner source Walnut decision.",context) # ordinary signed stream
        self.assertIn(client_dialogue.MEMORY_DISCRETION,context)
        self.assertIn('"audience":"group"',context)
        seen={}
        self.assertIn("Owner source Walnut decision.",agent_call_memory.live_context(self.grant,"",seen))
        self.assertEqual(agent_call_memory.live_context(self.grant,"",seen),"")
        self.assertNotIn("Group source Atlas readiness.",str(self.f.team.sent)) # signed requests, no content
        self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
        withdrawn=agent_call_memory.live_context(self.grant,"Atlas",seen)
        self.assertIn("corrected or withdrawn",withdrawn)
        self.assertNotIn("Group source Atlas readiness.",withdrawn)
        self.assertEqual(agent_call_memory.live_context(self.grant,"Atlas",seen),"")
        self.assertNotIn("Group source Atlas readiness.",agent_call_memory.live_context(self.grant,"Atlas"))
        self.f.act("add_group",members=[self.f.actor],group_id=room,revision=2)
        self.assertNotIn("Group source Atlas readiness.",agent_call_memory.live_context(self.grant,"Atlas"))
        self.f.act("group_message",group_id=room,revision=3,body="Current group source Juniper.")
        self.assertIn("Current group source Juniper.",agent_call_memory.live_context(self.grant,"Juniper"))
        self.grant.observer_current=lambda:False
        self.assertEqual(agent_call_memory.live_context(self.grant,"Juniper"),"")

    def test_revoked_personal_memory_or_route_cannot_read_private_context(self):
        room=self.f.room()
        self.f.post(room,"Group source Cedar readiness.")
        self.assertIn("Group source Cedar readiness.",agent_call_memory.live_context(self.grant,"Cedar"))
        self.agent.continuation(False)
        self.assertIn("Group source Cedar readiness.",agent_call_memory.live_context(self.grant,"Cedar"))
        self.agent.memory(enabled=False)
        self.assertEqual(agent_call_memory.live_context(self.grant,"Cedar"),"")
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,self.route)
        self.assertEqual(agent_call_memory.live_context(self.grant,"Cedar"),"")

    def test_streamed_input_and_unconfirmed_output_exact_current_seat_without_terminal(self):
        import time
        from studio import agent_store,client_live,agent_observation_turn as attention,agent_recall
        now=int(time.time())
        self.assertFalse(self.agent.continuation()["enabled"])
        with self.agent.store(write=True) as db:
            seat=agent_live._seat(db,self.agent)
            record=dict(seat,channel="Studio call",ticket="test-ticket")
            session="provider-session"
            agent_live._install(db)
            db.execute("""INSERT INTO agent_live_calls(ticket,request,binding,seat,approval,channel,model,expires,state,session)
                VALUES(?,?,?,?,?,?,?,?,?,?)""",(record["ticket"],"test-request",agent_store.digest(record),
                  agent_store.digest(seat),"test-approval",record["channel"],client_live.MODEL,now+100,"open",agent_store.digest(session)))
            agent_call_memory.begin_direct(db,record,session)
            def caption(kind,key,start,end,body):
                return dict(type=kind,event_id=key,start_ms=start,end_ms=end,delta=body)
            agent_call_memory.remember(db,record,session,[
                caption("session.input_transcript.delta","heard",1,10,"Real received input"),
                caption(client_live.OUTPUT_DRAFT,"draft",1,10,"Unconfirmed answer"),
                caption("session.input_transcript.delta","hint",0,0,"Not received speech")],now=now,keys=())
            items={item["body"]["speech"]:item for item in attention.observations(db,self.agent,["studio_calls"])}
            self.assertEqual(set(items),{"fragment","playback_unconfirmed"})
            item=items["fragment"]
            draft=items["playback_unconfirmed"]["id"]
            draft_pin=agent_recall.record_pin(db,draft,self.agent)
            self.assertTrue(draft_pin)
            self.assertIn("Real received input",str(item))
            key=item["id"]
            pin=agent_recall.record_pin(db,key,self.agent)
            # Ordinary retention is commentary state, not a new source stamp.
            agent_call_memory.consider(db,self.agent,"Studio call",item["source_id"],True)
            self.assertEqual(agent_recall.record_pin(db,key,self.agent),pin)
            for i in range(20):
                agent_call_memory.remember(db,record,session,[caption("session.input_transcript.delta",f"event-{i}-{j}",10,20,"New fragment") for j in range(16)],now=now,keys=())
            self.assertEqual(len(list(attention.iter_observations(db,self.agent,["studio_calls"]))),322)
            self.assertIn("New fragment",str(attention.observations(db,self.agent,["studio_calls"],limit=1)))
            self.assertEqual(agent_recall.record_pin(db,key,self.agent),pin)
            agent_call_memory.end_direct(db,record,session,closed=False)
            self.assertEqual(agent_recall.record_pin(db,key,self.agent),pin)
            self.assertEqual(agent_recall.record_pin(db,draft,self.agent),draft_pin)
            agent_call_memory.consider(db,self.agent,"Studio call",items["playback_unconfirmed"]["source_id"],False)
            self.assertFalse(db.execute("SELECT 1 FROM agent_private_captions WHERE role='draft' AND body!=''").fetchone())
            self.assertIsNone(agent_recall.record_pin(db,draft,self.agent))
            agent_call_memory.consider(db,self.agent,"Studio call",item["source_id"],False,discard_retained=True)
            self.assertIsNone(agent_recall.record_pin(db,key,self.agent))

    def test_auto_context_omits_current_ticket_before_limit_but_recall_keeps_it(self):
        import time
        from studio import agent_store,client_live,agent_observation_turn as attention
        now=int(time.time())
        with self.agent.store(write=True) as db:
            seat=agent_live._seat(db,self.agent)
            agent_live._install(db)
            for ticket,count in (("prior-ticket",1),("current-ticket",16)):
                record=dict(seat,channel="Studio call",ticket=ticket)
                session=ticket+"-session"
                db.execute("""INSERT INTO agent_live_calls(ticket,request,binding,seat,approval,channel,model,expires,state,session)
                    VALUES(?,?,?,?,?,?,?,?,?,?)""",(ticket,ticket,agent_store.digest(record),agent_store.digest(seat),
                    "approval","Studio call",client_live.MODEL,now+100,"open",agent_store.digest(session)))
                agent_call_memory.begin_direct(db,record,session)
                agent_call_memory.remember(db,record,session,[dict(type="session.input_transcript.delta",
                    event_id=f"part-{i}",start_ms=1,end_ms=2,delta=("Past speech" if count==1 else "Current provider speech"))
                    for i in range(count)],now=now+count,keys=())
            self.assertIn("Current provider speech",str(attention.observations(db,self.agent,["studio_calls"])))
        self.grant._record["ticket"]="current-ticket"
        context=agent_call_memory.live_context(self.grant,seen={})
        self.assertIn("Past speech",context)
        self.assertNotIn("Current provider speech",context)
        self.assertIn("Current provider speech",str(self.agent.history("Current provider speech")))

    def test_rotating_recheck_notices_old_discard_after_more_than_sixteen_sources(self):
        import time
        from studio import agent_store,client_live,agent_observation_turn as attention
        now=int(time.time())
        seen={}
        with self.agent.store(write=True) as db:
            seat=agent_live._seat(db,self.agent)
            record=dict(seat,channel="Studio call",ticket="prior")
            agent_live._install(db)
            db.execute("""INSERT INTO agent_live_calls(ticket,request,binding,seat,approval,channel,model,expires,state,session)
              VALUES(?,?,?,?,?,?,?,?,?,?)""",("prior","req",agent_store.digest(record),agent_store.digest(seat),
                  "approval","Studio call",client_live.MODEL,now+100,"open",agent_store.digest("old-session")))
            agent_call_memory.begin_direct(db,record,"old-session")
        for i in range(18):
            with self.agent.store(write=True) as db:
                agent_call_memory.remember(db,record,"old-session",[dict(type="session.input_transcript.delta",
                    event_id=f"old-{i}",start_ms=1,end_ms=2,delta=f"Observed context number {i}.")],now=now+i,keys=())
            self.assertIn(f"Observed context number {i}.",agent_call_memory.live_context(self.grant,seen=seen))
        self.assertEqual(len(seen),18)
        with self.agent.store() as db:
            first=next(item for item in attention.iter_observations(db,self.agent,["studio_calls"])
                       if item["body"]["text"]=="Observed context number 0.")
        self.agent.consume_observations([first["id"]],retain=False)
        updates=[agent_call_memory.live_context(self.grant,seen=seen) for _ in range(3)]
        notices=[value for value in updates if "corrected or withdrawn" in value]
        self.assertEqual(len(notices),1)
        self.assertIn(first["id"],notices[0])
        self.assertNotIn("Observed context number 0.",str(updates))
        self.assertEqual(seen[first["id"]],"withdrawn")
        self.assertEqual(agent_call_memory.live_context(self.grant,seen=seen),"")

    def test_old_sparse_group_withdrawal_does_not_block_new_owner_context(self):
        room=self.f.room()
        self.f.post(room,"Older group source Rowan.")
        seen={}
        self.assertIn("Older group source Rowan.",agent_call_memory.live_context(self.grant,seen=seen))
        group_key=next(iter(seen))
        for i in range(24):
            msg=f"Owner source number {i}."
            self.f.dm(msg)
            self.assertIn(msg,agent_call_memory.live_context(self.grant,seen=seen))
        self.assertGreater(len(seen),16)
        self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
        self.f.dm("New owner source after removal.")
        updates=[agent_call_memory.live_context(self.grant,seen=seen) for _ in range(6)]
        self.assertIn("New owner source after removal.",str(updates))
        notices=[value for value in updates if group_key in value and "corrected or withdrawn" in value]
        self.assertEqual(len(notices),1)
        self.assertEqual(seen[group_key],"withdrawn")
        self.assertNotIn("Older group source Rowan.",str(updates))

    def test_busy_fresh_context_does_not_starve_old_group_withdrawal(self):
        room=self.f.room()
        self.f.post(room,"Older group source Rowan.")
        seen={}
        self.assertIn("Older group source Rowan.",agent_call_memory.live_context(self.grant,seen=seen))
        group_key=next(iter(seen))
        for i in range(24):
            self.f.dm(f"Old DM {i}.")
            agent_call_memory.live_context(self.grant,seen=seen)
        self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
        notices=[]
        for i in range(10):
            for j in range(10):
                self.f.dm(f"Fresh message {i}-{j}.")
            update=agent_call_memory.live_context(self.grant,seen=seen)
            self.assertLessEqual(update.count("Fresh message"),8)
            self.assertNotIn("Older group source Rowan.",update)
            if group_key in update and "corrected or withdrawn" in update:
                notices.append(update)
        self.assertEqual(seen[group_key],"withdrawn")
        self.assertEqual(len(notices),1)

    def test_worker_uses_same_local_memory_query_and_exact_open(self):
        import json
        room=self.f.room()
        self.f.post(room,"Atlas launch readiness and timeline.")
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        grant=agent_live.Grant(accounts.KEYS[0],"model","","private","ticket",self.agent,self.agent,
                              self.grant._cfg,self.grant._record)
        with patch.object(agent_live.Grant,"observer_current",return_value=True),patch.object(agent_live.Grant,"current",return_value=True):
            self.assertTrue(grant.local_recall_allowed())
            self.assertTrue(grant.context_access({"studio_chat"}))
            self.assertTrue(grant.context_access({"studio_calls"}))
            self.assertFalse(grant.context_access({"personal_mail"})) # no local inbox grant
            page=grant.live_tool("local_recall","call",json.dumps(dict(query="Atlas",cursor="",open=[])))["result"]
            self.assertTrue(page["items"])
            key=page["items"][0]["id"]
            opened=grant.live_tool("local_recall","open",json.dumps(dict(query="",cursor="",open=[key])))["result"]
            self.assertEqual(opened["items"][0]["id"],key)
            self.assertIn("Atlas launch readiness",str(opened))
            self.assertNotIn("Atlas launch readiness",str(self.f.team.sent))
            self.agent.continuation(False)
            self.assertTrue(grant.local_recall_allowed())
            self.agent.memory(enabled=False)
            self.assertFalse(grant.local_recall_allowed())
            self.assertFalse(grant.context_access({"studio_chat"}))
            self.assertIsInstance(grant.live_tool("local_recall","denied",json.dumps(dict(query="Atlas",cursor="",open=[])))["result"],str)

    def test_recall_retains_received_source_when_group_removed_during_observer(self):
        import json
        room=self.f.room()
        event=self.f.post(room,"Birch source removed during voice observer.")
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        grant=agent_live.Grant(accounts.KEYS[0],"model","","private","ticket",self.agent,self.agent,
                               self.grant._cfg,self.grant._record)
        def snapshot(pins,native):
            if not grant.observer_current():
                raise ValueError("Check the current call authority.")
            return live_source_fixture.visible(grant,pins),set()
        self.enterContext(patch.object(agent_live.Grant,"source_snapshot",side_effect=snapshot))
        with patch.object(agent_live.Grant,"observer_current",return_value=True),patch.object(agent_live.Grant,"current",return_value=True):
            raw=grant.local_recall(json.dumps(dict(query="Birch",cursor="",open=[])))
            self.assertTrue(raw["result"]["items"])
            def observer():
                self.f.act("remove_group",members=[self.f.actor],group_id=room,revision=1)
                return True
            with patch.object(agent_live.Grant,"observer_current",side_effect=observer):
                value=grant.current_recall(raw["result"],raw["pins"],raw["shared"])
            self.assertEqual(value,raw["result"])
            self.assertNotIn(event,[item["id"] for item in agent_messages.events(
                self.agent,self.f.team.exchange,after=event-1)["events"]])
            key,=(item["id"] for item in raw["result"]["items"])
            self.agent.consume_observations([key],retain=False)
            self.assertEqual(grant.current_recall(raw["result"],raw["pins"],raw["shared"])["items"],[])

    def test_recall_result_pins_reopen_current_local_source_without_copying_body(self):
        import json
        from studio import agent_live_sdk
        self.f.dm("A retained Cedar source.")
        agent_messages.catch_up(self.agent,self.f.team.exchange)
        grant=agent_live.Grant(accounts.KEYS[0],"model","","private","ticket",self.agent,self.agent,
                               self.grant._cfg,self.grant._record)
        def snapshot(pins,native):
            if not grant.observer_current():
                raise ValueError("Check the current call authority.")
            return live_source_fixture.visible(grant,pins),set()
        self.enterContext(patch.object(agent_live.Grant,"source_snapshot",side_effect=snapshot))
        with patch.object(agent_live.Grant,"observer_current",return_value=True),patch.object(agent_live.Grant,"current",return_value=True):
            raw=grant.local_recall(json.dumps(dict(query="Cedar",cursor="",open=[])))
            value=grant.current_recall(raw["result"],raw["pins"],raw["shared"])
            self.assertEqual(len(value["items"]),1)
            relay=agent_live_sdk._Relay(grant,None,None,set(),"fixture",worker=object())
            relay.remember_recall("r1",value,raw)
            self.assertEqual(relay.current_tool_results({"r1"}),{"r1"})
            self.assertNotIn("A retained Cedar source.",str(relay.recall_results))
            self.agent.consume_observations([value["items"][0]["id"]],retain=False)
            self.assertEqual(relay.current_tool_results({"r1"}),set())
            # A current provider grant alone cannot restore a discarded raw source.
            with patch.object(agent_live.Grant,"current",return_value=False):
                with self.assertRaises(ValueError):
                    relay.current_tool_results({"r1"})


from unittest import IsolatedAsyncioTestCase


class WorkerLocalTool(IsolatedAsyncioTestCase):
    async def test_peer_disconnect_during_opening_cleanup_keeps_receipt_and_caption(self):
        import asyncio
        import json
        import sys
        from studio import agent_camera,agent_live_sdk
        class Peer(agent_camera.Peer):
            def __init__(self):
                self.connected=asyncio.Event()
                self.connected.set()
                self.stopped=asyncio.Event()
                self.inbox=asyncio.Queue()
                self.channel=SimpleNamespace(readyState="open",send=messages.append)
                self.pc=SimpleNamespace(getReceivers=lambda:[])
            def qualified(self): return True
        for delay,fail in ((.005,False),(.020,False),(.010,True)):
            with self.subTest(delay=delay,fail=fail):
                messages=[]; receipts=[]; observers=[]; captions=[]; writes=[]
                peer=Peer()
                async def opening():
                    try:
                        await asyncio.Event().wait()
                    finally:
                        await peer.stopped.wait()
                        await asyncio.sleep(.05)  # Slow cancellation of the optional opening append.
                class Socket:
                    async def __aiter__(self):
                        yield SimpleNamespace(type="session.input_transcript.delta",event_id="first",
                                              start_ms=1,end_ms=10,delta="Received speech")
                        asyncio.get_running_loop().call_later(delay,peer.stopped.set)
                        yield SimpleNamespace(type="session.closed",session=SimpleNamespace(id="s1"),
                                              reason="remote_hangup",usage=SimpleNamespace(seconds=7))
                    async def send(self,event): writes.append(event)
                def settle(usage,final):
                    receipts.append((usage,final))
                    if fail:
                        raise OSError("Final write failed")
                grant=SimpleNamespace(context="private",api_key="local-test-key",current=lambda:True,
                    observer_current=lambda **kw:True,end_observer=lambda sid,closed:observers.append((sid,closed)),
                    settle=settle,remember_captions=lambda sid,batch,**kw:captions.extend(batch))
                live=agent_live_sdk._PCM(Socket())
                relay=agent_live_sdk._Relay(grant,live,peer.send,set(),"s1",worker=peer)
                previous=asyncio.all_tasks()
                relay._opening_context=asyncio.create_task(opening())
                try:
                    with patch.dict(sys.modules,{"aiortc.mediastreams":SimpleNamespace(MediaStreamError=EOFError)}):
                        if fail:
                            with self.assertRaisesRegex(OSError,"Final write failed"):
                                await asyncio.wait_for(peer.run(live,relay),1)
                        else:
                            await asyncio.wait_for(peer.run(live,relay),1)
                finally:
                    await relay.finish_observer()
                self.assertEqual(receipts,[({"seconds":7},True)])
                self.assertEqual(relay.closed,not fail)
                self.assertEqual(observers,[("s1",False)])
                self.assertEqual([e["event_id"] for e in captions],["first"])
                self.assertEqual([json.loads(message) for message in messages],[dict(type="session.started")])
                self.assertEqual(writes,[])
                self.assertFalse(asyncio.all_tasks()-previous)

    async def test_disconnect_during_terminal_cleanup_finishes_only_the_received_receipt(self):
        import asyncio
        from studio import agent_live_sdk
        for sid,seconds,error in (("s1",9,None),("wrong",7,ValueError),("s1",-1,ValueError),("s1",4,OSError)):
            with self.subTest(sid=sid,seconds=seconds):
                started=asyncio.Event(); release=asyncio.Event()
                receipts=[]; observers=[]; notifications=[]
                async def context():
                    try:
                        await asyncio.Event().wait()
                    finally:
                        started.set()
                        await release.wait()
                class Socket:
                    async def __aiter__(self):
                        yield SimpleNamespace(type="session.closed",session=SimpleNamespace(id=sid),
                                              reason="remote_hangup",usage=SimpleNamespace(seconds=seconds))
                    async def send(self,event):
                        raise AssertionError("No second close after a receipt")
                def settle(usage,final):
                    receipts.append((usage,final))
                    if error is OSError:
                        raise OSError("Local write failed")
                async def notify(event): notifications.append(event)
                grant=SimpleNamespace(context="private",api_key="local-test-key",current=lambda:True,
                    observer_current=lambda **kw:True,end_observer=lambda sid,closed:observers.append((sid,closed)),
                    settle=settle,remember_captions=lambda *a,**kw:None)
                relay=agent_live_sdk._Relay(grant,Socket(),notify,set(),"s1",worker=object())
                relay._opening_context=asyncio.create_task(context())
                previous=asyncio.all_tasks()
                pump=asyncio.create_task(relay.pump(asyncio.Queue().get))
                try:
                    await asyncio.wait_for(started.wait(),1)
                    self.assertTrue(relay._terminal_received)
                    pump.cancel()  # Media stop and stream shutdown can both cancel this operation.
                    await asyncio.sleep(0)
                    pump.cancel()
                    release.set()
                    with self.assertRaises(error or asyncio.CancelledError):
                        await asyncio.wait_for(pump,1)
                finally:
                    release.set()
                    await relay.finish_observer()
                self.assertEqual(receipts,[] if error is ValueError else [({"seconds":seconds},True)])
                self.assertEqual(relay.closed,error is None)
                self.assertEqual(observers,[("s1",False)])
                self.assertEqual(len(notifications),int(error is None))
                self.assertFalse(asyncio.all_tasks()-previous)

    async def test_completed_receipt_ends_a_stalled_close_write(self):
        import asyncio
        from studio import agent_live_sdk
        for trigger in ("browser","leave_call","abort","withdraw"):
            with self.subTest(trigger=trigger):
                closing=asyncio.Event(); stopped=asyncio.Event()
                receipts=[]; notifications=[]; writes=[]
                class Socket:
                    async def __aiter__(self):
                        if trigger=="leave_call":
                            yield SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",
                                item=dict(type="function_call",name="leave_call",call_id="leave",arguments="{}")))
                        await closing.wait()
                        yield SimpleNamespace(type="session.closed",session=SimpleNamespace(id="s1"),
                                              reason="close_requested",usage=SimpleNamespace(seconds=5))
                    async def send(self,event):
                        writes.append(event)
                        closing.set()
                        try:
                            await asyncio.Event().wait()
                        finally:
                            stopped.set()
                async def receive():
                    if trigger=="browser":
                        return {"type":"session.close"}
                    await asyncio.Event().wait()
                async def notify(event): notifications.append(event)
                grant=SimpleNamespace(context="private",api_key="local-test-key",current=lambda:trigger!="withdraw",
                    live_tool=lambda *a:dict(result=dict(leaving=True)),observer_current=lambda **kw:True,
                    settle=lambda usage,final:receipts.append((usage,final)))
                relay=agent_live_sdk._Relay(grant,Socket(),notify,{"leave_call"},"s1",worker=object())
                await asyncio.wait_for(relay.abort() if trigger=="abort" else relay.pump(receive),1)
                self.assertTrue(stopped.is_set())
                self.assertEqual(writes,[dict(type="session.close")])
                self.assertEqual(receipts,[({"seconds":5},True)])
                self.assertEqual(relay.authority_lost,trigger=="withdraw")
                receipt=dict(type="session.closed",reason="close_requested",usage={"seconds":5})
                self.assertEqual(notifications,[] if trigger=="abort" else [receipt])

    async def test_rejected_close_preserves_buffered_final_behind_interim_usage(self):
        import asyncio
        import threading
        import time
        from studio import agent_live_sdk
        interim=asyncio.Event()
        attempted=threading.Event()
        loop=asyncio.get_running_loop()
        receipts=[]; writes=[]; notifications=[]
        class Socket:
            async def __aiter__(self):
                yield SimpleNamespace(type="session.usage.updated",usage=SimpleNamespace(seconds=3))
                yield SimpleNamespace(type="session.closed",session=SimpleNamespace(id="s1"),
                                      reason="remote_hangup",usage=SimpleNamespace(seconds=8))
            async def send(self,event):
                writes.append(event)
                attempted.set()
                raise ConnectionError("Already closed")
        def settle(usage,final):
            if not final:
                loop.call_soon_threadsafe(interim.set)
                self.assertTrue(attempted.wait(1))
                time.sleep(.05)
            receipts.append((usage,final))
        async def receive():
            await interim.wait()
            return {"type":"session.close"}
        async def notify(event): notifications.append(event)
        grant=SimpleNamespace(context="private",api_key="local-test-key",current=lambda:True,
            observer_current=lambda **kw:True,settle=settle)
        relay=agent_live_sdk._Relay(grant,Socket(),notify,set(),"s1",worker=object())
        await asyncio.wait_for(relay.pump(receive),1)
        self.assertEqual(writes,[dict(type="session.close")])
        self.assertEqual(receipts,[({"seconds":3},False),({"seconds":8},True)])
        self.assertEqual([e["type"] for e in notifications],["session.usage.updated","session.closed"])

    async def test_terminal_queued_before_the_worker_starts_reading_input(self):
        import asyncio
        from studio import agent_live_sdk
        for reason in ("remote_hangup","connection_lost",None):
            with self.subTest(reason=reason):
                writes=[]; receipts=[]; notifications=[]; observers=[]
                class Socket:
                    async def __aiter__(self):
                        if reason:
                            yield SimpleNamespace(type="session.closed",session=SimpleNamespace(id="s1"),
                                                  reason=reason,usage=SimpleNamespace(seconds=7))
                    async def send(self,event):
                        writes.append(event)
                        raise ConnectionError("Socket already closed")
                async def notify(event): notifications.append(event)
                grant=SimpleNamespace(context="private",api_key="local-test-key",current=lambda:True,
                    observer_current=lambda **kw:True,end_observer=lambda sid,closed:observers.append((sid,closed)),
                    settle=lambda usage,final:receipts.append((usage,final)))
                relay=agent_live_sdk._Relay(grant,Socket(),notify,set(),"s1",worker=object())
                # Cancelling the pending context yields while the reader owns the terminal.
                opening=relay._opening_context=asyncio.create_task(asyncio.Event().wait())
                try:
                    if reason:
                        await relay.pump(asyncio.Queue().get)
                    else:
                        with self.assertRaisesRegex(RuntimeError,"Missing Live receipt"):
                            await relay.pump(asyncio.Queue().get)
                finally:
                    await relay.finish_observer()
                self.assertTrue(opening.cancelled())
                # A terminal and a lost socket both retire writes. Only
                # the terminal can confirm usage below.
                self.assertEqual(writes,[])
                self.assertEqual(receipts,[({"seconds":7},True)] if reason else [])
                self.assertEqual(notifications,[dict(type="session.closed",reason=reason,usage=dict(seconds=7))] if reason else [])
                self.assertEqual(observers,[("s1",reason=="remote_hangup")])

    @staticmethod
    def _tool_socket(name,call,arguments,seconds,*,after=None):
        import asyncio
        received=asyncio.Event()
        class Socket:
            def __init__(self):
                self.sent=[]

            async def __aiter__(self):
                yield SimpleNamespace(type="response.event",event=dict(type="response.output_item.done",item=dict(
                    type="function_call",name=name,call_id=call,arguments=arguments)))
                # A preloaded end can interrupt the tool. In an open call,
                # the remote side closes only after it receives the reply.
                if after is not None:
                    await asyncio.wait_for(received.wait(),2)
                yield SimpleNamespace(type="session.closed",session=SimpleNamespace(id="s1"),reason="close_requested",
                                      usage=SimpleNamespace(seconds=seconds))

            async def send(self,event):
                self.sent.append(event)
                if event["type"]==after:
                    received.set()
        return Socket()

    async def test_leave_receipt_does_not_respeak_or_forward_tool(self):
        from studio import agent_live_sdk
        socket=self._tool_socket("leave_call","tool-leave","{}",4,after="session.close")
        sent=socket.sent; browser=[]; settled=[]
        async def control(event): browser.append(event)
        grant=SimpleNamespace(context="private",api_key="local-test-key",current=lambda:True,
             live_tool=lambda *args:dict(result=dict(leaving=True)),settle=lambda usage,final:settled.append((usage,final)))
        relay=agent_live_sdk._Relay(grant,socket,control,{"leave_call"},"s1",worker=object())
        await relay.outgoing()
        self.assertEqual(sent,[dict(type="session.close")])
        self.assertEqual([e["type"] for e in browser],["session.closed"])
        self.assertEqual(settled,[({"seconds":4},True)])

    async def test_append_only_context_stops_only_when_original_scope_is_revoked(self):
        from studio import agent_live_sdk
        checked=[]
        grant=SimpleNamespace(context="private",current=lambda:True,
                              context_access=lambda sources:(checked.append(sources) or False))
        relay=agent_live_sdk._Relay(grant,None,None,set(),"s1",worker=object())
        relay.context_seen={"studio_chat:1:opaque":"original"}
        await relay.authorized()
        self.assertEqual(checked,[{"studio_chat"}])

    async def test_display_result_never_confuses_intent_with_ui_acceptance(self):
        import json
        from studio import agent_live_sdk
        for delivery,accepted,expected in ((False,False,"unavailable"),(True,False,"unconfirmed"),(True,True,"ui_accepted")):
            socket=self._tool_socket("present_steps","display-one",'{"deck":""}',1,after="response.create")
            sent=socket.sent
            async def control(event): return delivery
            grant=SimpleNamespace(context="private",api_key="local-test-key",current=lambda:True,
                live_tool=lambda *args:dict(result=dict(status="Requested screen sharing."),
                    presentation_id="display-one",presentation=None),settle=lambda *args,**kw:None)
            worker=SimpleNamespace(display_accepted=lambda ident:accepted and ident=="display-one")
            await agent_live_sdk._Relay(grant,socket,control,{"present_steps"},"s1",worker=worker).outgoing()
            result=json.loads(sent[0]["item"]["output"])
            self.assertEqual(result["status"],"Requested screen sharing.")
            self.assertEqual(result["ui_delivery"],expected)
            self.assertEqual(sent[1],dict(type="response.create"))

    async def test_preloaded_terminal_suppresses_leave_and_display(self):
        from unittest.mock import Mock
        from studio import agent_live_sdk
        for name,call,arguments,seconds in (("leave_call","tool-leave","{}",4),
                                            ("present_steps","display-one",'{"deck":""}',1)):
            with self.subTest(name=name):
                socket=self._tool_socket(name,call,arguments,seconds)
                browser=[]; settled=[]
                async def control(event): browser.append(event)
                grant=SimpleNamespace(context="private",api_key="local-test-key",current=lambda:True,
                    live_tool=Mock(),settle=lambda usage,final:settled.append((usage,final)))
                await agent_live_sdk._Relay(grant,socket,control,{name},"s1",worker=object()).outgoing()
                grant.live_tool.assert_not_called()
                self.assertEqual(socket.sent,[])
                self.assertEqual(browser,[dict(type="session.closed",reason="close_requested",usage={"seconds":seconds})])
                self.assertEqual(settled,[({"seconds":seconds},True)])

    async def test_context_refresh_timeout_cannot_ack_unsent_observations(self):
        import asyncio
        import threading
        from studio import agent_live_sdk
        source="studio_chat:1:opaque"
        entered=threading.Event(); release=threading.Event(); completed=threading.Event()
        calls=[]; sent=[]
        def context(query,seen):
            calls.append(1)
            if source in seen:
                return ""
            if len(calls)==1:
                entered.set()
                release.wait(2)
            seen[source]="stamp"
            if len(calls)==1:
                completed.set()
            return "Current source context."
        class Socket:
            async def send(self,event): sent.append(event)
        grant=SimpleNamespace(context="private",current=lambda:True,live_context=context,
                              context_fresh=lambda pins:True,
                              context_access=lambda sources,*,pins=None:sources=={"studio_chat"})
        relay=agent_live_sdk._Relay(grant,Socket(),None,set(),"s1",worker=object())
        refresh=asyncio.create_task(relay.refresh_context())
        self.assertTrue(await asyncio.to_thread(entered.wait,1))
        with self.assertRaises(TimeoutError):
            async with asyncio.timeout(0):
                await refresh
        release.set()
        self.assertTrue(await asyncio.to_thread(completed.wait,1))
        self.assertEqual(relay.context_seen,{})
        self.assertEqual(sent,[])
        await relay.refresh_context()
        self.assertEqual(len(calls),1)
        self.assertEqual(relay.context_seen,{source:"stamp"})
        self.assertEqual([item["type"] for item in sent],["session.thinking.append"])
        await relay.refresh_context()
        self.assertEqual(len(sent),1)

    async def test_reused_local_context_needs_no_signed_source_reopen(self):
        import asyncio
        import threading
        from unittest.mock import AsyncMock,Mock
        from studio import agent_live_sdk
        entered=threading.Event()
        release=threading.Event()
        def read(query,seen):
            entered.set()
            release.wait(2)
            seen["personal_mail:1:opaque"]="stamp"
            return "Ordinary actor-local mail."
        grant=SimpleNamespace(context="private",current=lambda:True,live_context=read,
                              context_fresh=Mock(side_effect=AssertionError("No Studio call for local mail.")),
                              context_access=lambda sources,*,pins=None:sources=={"personal_mail"})
        provider=SimpleNamespace(send=AsyncMock())
        relay=agent_live_sdk._Relay(grant,provider,None,set(),"local",worker=object())
        try:
            refresh=asyncio.create_task(relay.refresh_context())
            self.assertTrue(await asyncio.to_thread(entered.wait,1))
            with self.assertRaises(TimeoutError):
                async with asyncio.timeout(0):
                    await refresh
            release.set()
            await relay.refresh_context()
            grant.context_fresh.assert_not_called()
            self.assertIn("Ordinary actor-local mail.",str(provider.send.await_args_list))
        finally:
            release.set()

    async def test_abandoned_context_read_cannot_send_after_call_closes(self):
        import asyncio
        import threading
        from studio import agent_live_sdk
        entered=threading.Event()
        release=threading.Event()
        completed=threading.Event()
        calls=[]
        sent=[]
        def read(query,seen):
            calls.append(1)
            entered.set()
            release.wait(2)
            seen["studio_chat:1:opaque"]="stamp"
            completed.set()
            return "Never expose this late result."
        class Socket:
            async def send(self,event): sent.append(event)
            async def __aiter__(self):
                if False:
                    yield
        grant=SimpleNamespace(context="private",current=lambda:True,live_context=read,
                              context_access=lambda sources,*,pins=None:True)
        relay=agent_live_sdk._Relay(grant,Socket(),None,set(),"close",worker=object())
        refresh=asyncio.create_task(relay.refresh_context())
        self.assertTrue(await asyncio.to_thread(entered.wait,1))
        with self.assertRaises(TimeoutError):
            async with asyncio.timeout(0):
                await refresh
        await relay.abort()
        self.assertIsNone(relay._context_read)
        release.set()
        self.assertTrue(await asyncio.to_thread(completed.wait,1))
        await relay.refresh_context()
        self.assertEqual(calls,[1])
        self.assertFalse(relay.context_seen)
        self.assertEqual(sent,[dict(type="session.close")])
