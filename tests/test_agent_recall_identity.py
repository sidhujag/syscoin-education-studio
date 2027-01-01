"""Signed local history keeps distinct actors and conversations with identical prose."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_inference, agent_memory, agent_messages
from studio import agent_models, agent_recall as recall, agent_store as store
from studio import agent_context, agent_local, agent_observation_turn as attention
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice
from tests.native_work_fixture import NativeMemoryFixture


IDENTITY=("sender","thread","name","kind")


class ConversationIdentity(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(method,side_effect=AssertionError("Offline only.")))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Reader")
        self.signer=wire.Ed25519PrivateKey.generate()
        self.reference="f"*32
        self.origin="https://studio.invalid:443"
        with self.agent.store(write=True) as db:
            self.device=wire.seed(db)
            db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin=?,serial=1,id=1,
                          state='placed',member='reader'""",(wire._public(self.signer),self.reference,self.origin))
        self.events=[dict(id=k,at=1800000000+k,kind="handoff" if k<3 else "group",
            thread=thread,sender=sender,name="Alex",title="Workshop",text="Inspect the crate.")
            for k,(sender,thread) in enumerate((("ari","pair:ari:reader"),("ben","pair:ben:reader"),
                                               ("ari","group:4"),("ari","group:8")),1)]
        self.replay(self.events)
        self.agent=Agent(self.agent.path)
        self.exact={row["id"]:row for row in self.agent.observations()["items"]}
        self.assertEqual(len(self.exact),4)

    def replay(self,records):
        def exchange(request):
            wire._verify(self.device,b"request",request)
            self.assertEqual(request["action"],"events")
            cursor=agent_messages.issue_event_cursor(self.signer,self.reference,"reader",
                request["data"]["after"],records[-1]["id"],records)
            return wire._signed(self.signer,b"reply",dict(request=store.digest(request),id=1,state="placed",
                member="reader",result=dict(events=records,cursor=cursor,more=False)))
        exchange.studio_origin=self.origin
        self.assertEqual(agent_messages.catch_up(self.agent,exchange),"caught_up")

    def check(self,rows):
        self.assertCountEqual([row["id"] for row in rows],self.exact)
        for row in rows:
            original=self.exact[row["id"]]
            for key in (*IDENTITY,"direction","audience"):
                self.assertEqual(row.get(key),original[key],key)

    def linked_report(self, ids):
        self.agent.memory(enabled=True)
        self.agent.consume_observations(ids)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=practice.ROUTE,payer="own",calls=6,private=True)
            rows=attention.open_ids(db,self.agent,ids)
            page=attention.pin(dict(source="mixed",scope=rows[0]["scope"],items=rows))
            for key in ("report","review"):
                agent_memory._remember(db,key,"personal",dict(topic="Inspect the crate",insight=key,
                    importance=1,summary="",parents=[],origins=dict(observations={store.digest(page):page})),
                    agent_local.now())

    def test_shared_quote_appears_once_and_exact_open_keeps_both_lessons(self):
        first,second=list(self.exact)[:2]
        self.linked_report([first,second])
        goal=self.agent.goal("Inspect the crate",loop=dict(route=practice.ROUTE,effort="low",steps=2,budget_micros=0))
        packets=[]
        def decide(route,prompt,**kw):
            packets.append(json.loads(prompt)["your_memory"])
            if len(packets)==1:
                return practice.response("reconsider",dict(query="",cursor="",open=[first]))
            return practice.response("answer","Checked.")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,side_effect=decide) as model:
            self.assertEqual(self.agent.run(goal=goal,steps=1)["state"],"ready")
            result=Agent(self.agent.path).run(goal=goal)
            self.assertEqual(result["state"],"completed")
            self.assertEqual(Agent(self.agent.path).run(goal=goal),result)
            self.assertEqual(model.call_count,2)
        for n,packet in enumerate(packets):
            cards=packet["reminders"]
            self.assertEqual([c["number"] for c in cards],list(range(1,5+n)))
            self.assertCountEqual([c["thought"] for c in cards if c["kind"]=="reminder"],["report","review"])
            self.assertEqual([c["source_id"] for c in cards if c["kind"]=="history"],[first]*n)
            sources=[s["id"] for c in cards for s in c.get("sources",())]
            self.assertCountEqual(sources,[second] if n else [first,second])
            # Matching pending sources are ranked directly. They keep their
            # original identities and do not reappear in the recent window.
            pending=[c for c in cards if c["kind"]=="observation"]
            self.assertCountEqual([c["source_id"] for c in pending],set(self.exact)-{first,second})
            self.assertFalse(packet.get("recent_observations"))
            for card in pending:
                self.assertTrue(card["pending"])
                for key in IDENTITY:
                    self.assertEqual(card["record"][key],self.exact[card["source_id"]][key])
        with self.agent.store() as db:
            self.assertCountEqual(recall.context_evidence(db,goal,self.agent,authored=True)[1],self.exact)
            retained=recall.exact_record(db,second,self.agent)
            self.assertEqual(retained,dict(self.exact[second],pending=False))
        self.agent.consume_observations([first],retain=False)
        with Agent(self.agent.path).store() as db:
            self.assertFalse(recall.context_evidence(db,goal,self.agent,authored=True)[0])
            self.assertEqual(recall.exact_record(db,second,self.agent),retained)

    def test_recent_original_supersedes_linked_excerpt_and_signals_real_gaps(self):
        self.agent.consume_observations(list(self.exact),retain=False)
        ending="The loading gate is closed."
        for i,count in enumerate((16,56),5):
            text="Inspect the crate. "+"A numbered packing slip and the checklist are attached to each case. "*count+ending
            self.replay([dict(self.events[-1],id=i,at=1800000000+i,text=text)])
            item,=self.agent.observations()["items"]
            self.linked_report([item["id"]])
            goal=self.agent.goal("Inspect the crate")
            with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=practice.response("answer","Checked.")) as model:
                result=self.agent.run(goal=goal,route=practice.ROUTE,decide=True)
                self.assertEqual(result["state"],"completed")
            packet=json.loads(model.call_args.args[1])["your_memory"]
            record,=[r for r in packet.get("recent_observations",()) if r["id"]==item["id"]]
            self.assertEqual(len(packet["reminders"]),2)
            self.assertFalse(any(c.get("sources") for c in packet["reminders"]))
            self.assertEqual(record.get("excerpt",False),count==56)
            self.assertEqual(agent_context.HISTORY_HINT in model.call_args.kwargs["instructions"],count==56)
            self.assertTrue(record["text"].endswith(ending))
            if count==16:
                self.assertEqual(record["text"],text)
            with Agent(self.agent.path).store() as db:
                self.assertEqual(recall.exact_record(db,item["id"],self.agent)["text"],text)
            self.agent.consume_observations([item["id"]],retain=False)

    def test_call_quote_yields_only_to_an_admitted_record(self):
        from types import MethodType, SimpleNamespace
        from studio import agent_call_memory, agent_live, agent_live_sdk
        ending="The loading gate is closed."
        opening="Inspect the crate before boarding."
        text=opening+" "+"Every crate has a separate numbered packing slip. "*24+ending
        self.replay([dict(self.events[-1],id=5,at=1800000005,text=text)])
        key=next(r["id"] for r in self.agent.observations()["items"] if r["text"]==text)
        self.linked_report([key])
        with self.agent.store() as db:
            current,other=attention.open_ids(db,self.agent,[key,next(iter(self.exact))])
        grant=SimpleNamespace(_agent=self.agent,_cfg=SimpleNamespace(live_route=practice.ROUTE),
            _anam=None,current=lambda db=None:True,source_snapshot=lambda batch,checks:({key:current["body_stamp"]},set()))
        grant.turn_reminders=MethodType(agent_live.Grant.turn_reminders,grant)
        grant.context_access=MethodType(agent_live.Grant.context_access,grant)
        with patch.object(agent_live,"_private_keys",return_value=()):
            for channel in ("private","meet"):
                grant.context=channel
                relay=agent_live_sdk._Relay(grant,None,None,set(),"local")
                # The second event lacks signed proof. The independently
                # valid original is still shown in full, once.
                for rows in ((current,), (current,other)):
                    pins=agent_call_memory.ContextPins({r["id"]:r["body_stamp"] for r in rows})
                    pins.bodies=tuple(agent_context.payload(r) for r in rows)
                    relay.renderer_context=pins.renderer_view(store.encode(pins.bodies))
                    prompt,_,admit=relay._renderer_context("Inspect the crate",set())
                    self.assertEqual(admit()[0],prompt)
                    self.assertEqual(prompt.count(opening),1)
                    self.assertIn(ending,prompt)
                    self.assertNotIn(agent_context.HISTORY_HINT,prompt)
                    self.assertNotIn(other["id"],prompt)
        self.agent.consume_observations([key],retain=False)
        self.assertEqual(admit()[0],"")

    def test_direct_call_input_deduplicates_only_quote_not_distinct_linked_reflection(self):
        from types import MethodType, SimpleNamespace
        from studio import agent_live, agent_live_sdk
        first,second=list(self.exact)[:2]
        self.linked_report([first,second])
        with self.agent.store() as db:
            rows=attention.open_ids(db,self.agent,list(self.exact))
            verified={row["id"]:row["body_stamp"] for row in rows}
            seat=dict(zip(("workspace","reference","member"),rows[0]["scope"]))
        grant=SimpleNamespace(_agent=self.agent,_cfg=SimpleNamespace(live_route=practice.ROUTE),
            _record=seat,_anam=None,current=lambda db=None:True,source_snapshot=lambda batch,checks:(verified,set()))
        grant.turn_reminders=MethodType(agent_live.Grant.turn_reminders,grant)
        grant.context_access=MethodType(agent_live.Grant.context_access,grant)
        with patch.object(agent_live,"_private_keys",return_value=()):
            for channel in ("private","meet"):
                with self.subTest(channel=channel):
                    grant.context=channel
                    relay=agent_live_sdk._Relay(grant,None,None,set(),"local")
                    # The exact handoff is already in the live conversation.
                    relay._chat_inputs.add(first)
                    frame,pins=grant.turn_reminders("Inspect the crate",{first})
                    self.assertCountEqual([c["view"]["thought"] for c in frame.cards if c.get("key")],
                                          ["report","review"])
                    for key in ("reflection:report","reflection:review"):
                        self.assertEqual(dict(pins[key].parents),{first:verified[first],second:verified[second]})
                    prompt,_,admit=relay._renderer_context("Inspect the crate",set(),{int(first.split(":")[1])})
                    projection=json.loads(prompt[prompt.index('{"profile"'):])
                    self.assertCountEqual([c["thought"] for c in projection["reminders"] if c["kind"]=="reminder"],
                                          ["report","review"])
                    self.assertEqual([source["id"] for c in projection["reminders"] for source in c.get("sources",())],
                                     [second])
                    self.assertNotIn(first,prompt)
                    self.assertEqual(admit()[0],prompt)
                    # A primary card that was itself already presented is
                    # still excluded, not repeated under its linked source.
                    remaining,_=grant.turn_reminders("Inspect the crate",{first,"reflection:report"})
                    self.assertEqual([c["view"]["thought"] for c in remaining.cards if c.get("key")],["review"])
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],0)
        # The omitted duplicate quote remains an exact source of both
        # thoughts, and deliberate forgetting still retires those lessons.
        self.agent.consume_observations([first],retain=False)
        surviving=json.loads(admit()[0].split("\n")[-1])["reminders"]
        self.assertEqual(surviving,[card for card in projection["reminders"] if card["kind"]=="observation"])
        self.assertNotIn(first,store.encode(surviving))

    def test_signed_budget_keeps_current_and_preceding_call_inputs(self):
        from types import MethodType, SimpleNamespace
        from studio import agent_live, agent_live_sdk

        first,second,source,_=self.exact
        self.linked_report([source])
        with self.agent.store() as db:
            rows=attention.open_ids(db,self.agent,list(self.exact))
            events={item["id"]:item["source_id"] for item in rows}
            scope=rows[0]["scope"]
        previous,current=events[first],events[second]
        seat=dict(zip(("workspace","reference","member"),scope))
        grant=SimpleNamespace(_agent=self.agent,_record=seat,_anam=None,context="private",
            current=lambda db=None:True,ticket="test-signed-call",
            _cfg=SimpleNamespace(live_route=practice.ROUTE,origin=self.origin))
        for method in ("context_access","turn_reminders","source_snapshot"):
            setattr(grant,method,MethodType(getattr(agent_live.Grant,method),grant))
        relay=agent_live_sdk._Relay(grant,None,None,set(),"local")
        relay._chat_inputs.update((first,second))
        sent=[]
        def exchange(request):
            sent.append(wire._verify(self.device,b"request",request)["data"]["sources"]["events"])
            event=previous if len(sent)==1 else current
            stamp=agent_messages.event_body_stamp(scope,self.events[event-1])
            result=dict(state="open",authorized=True,seconds=0,final=False,
                        sources=dict(events={str(event):stamp},authored={},native=[]))
            return wire._signed(self.signer,b"reply",dict(request=store.digest(request),
                id=1,state="placed",member="reader",result=result))
        exchange.studio_origin=self.origin
        with (patch.object(agent_messages,"_EVENT_STAMP_LIMIT",2),
              patch.object(agent_live,"_private_keys",return_value=()),
              patch.object(wire,"https",return_value=exchange)):
            _,_,initial=relay._renderer_context("",{previous},history=[previous])
            self.assertEqual(initial()[1],{previous})
            prompt,allowed,admit=relay._renderer_context("Inspect the crate",{current},history=[current])
            self.assertEqual(admit(),(prompt,allowed))
        self.assertEqual([sorted(ids) for ids in sent],[[previous],sorted([previous,current])])
        self.assertEqual(allowed,{current})
        self.assertIn(first,prompt)
        self.assertNotIn("reflection:report",prompt)
        self.assertEqual(prompt.count(agent_context.HISTORY_HINT),1)

    def test_cached_reflection_never_survives_a_denied_or_changed_parent(self):
        from types import MethodType, SimpleNamespace
        from studio import agent_call_memory, agent_live, agent_live_sdk

        first,second=list(self.exact)[:2]
        self.linked_report([first])
        with self.agent.store() as db:
            _,approved=agent_call_memory.natural_authority(db,self.agent,practice.ROUTE)
            rows,_=agent_context.recent(db,self.agent,approved)
            pins=agent_call_memory.ContextPins({r["id"]:r["body_stamp"] for r in rows})
            pins.bodies=tuple(agent_context.payload(r) for r in rows)
            verified=agent_context.shared(pins)
            for key in ("reflection:report","reflection:review"):
                self.assertEqual(dict(pins[key].parents),{first:verified[first]})
        original=pins.renderer_view(store.encode(pins.bodies))
        proof_count=[]
        denied=set()
        def snapshot(batch,checks):
            proof_count.append(batch)
            return ({k:v for k,v in verified.items() if k not in denied},set())
        grant=SimpleNamespace(_agent=self.agent,_cfg=SimpleNamespace(live_route=practice.ROUTE),
            _anam=None,current=lambda db=None:True,source_snapshot=snapshot,context="private")
        grant.context_access=MethodType(agent_live.Grant.context_access,grant)
        grant.turn_reminders=MethodType(agent_live.Grant.turn_reminders,grant)
        relay=agent_live_sdk._Relay(grant,None,None,set(),"local")
        relay.renderer_context=original
        with patch.object(agent_live,"_private_keys",return_value=()):
            denied.add(first)
            prompt,_,admit=relay._renderer_context("",set())
            self.assertEqual(admit()[0],prompt)
            self.assertNotIn(first,prompt)
            self.assertNotIn("reflection:report",prompt)
            self.assertNotIn("reflection:review",prompt)
            self.assertIn(second,prompt)
            denied.clear()
            initial,_,admit=relay._renderer_context("",set())
            self.assertIn(first,initial)
            self.assertIn("reflection:report",initial)
            self.assertIn("reflection:review",initial)
            self.assertIn(second,initial)
            # A newer signed correction changes A between exact shared proof
            # and final local admission. Do not add its unqualified replacement.
            self.replay([dict(self.events[0],id=5,at=1800000005,
                              text="A new corrected instruction",supersedes=1)])
            final,remaining=admit()
            self.assertNotIn(first,final)
            self.assertNotIn("reflection:report",final)
            self.assertNotIn("reflection:review",final)
            self.assertNotIn("A new corrected instruction",final)
            self.assertEqual(json.loads(final),[r for r in json.loads(initial)
                                                 if r["id"] not in (first,"reflection:report","reflection:review")])
            self.assertIn(second,final)
            self.assertFalse(remaining)
            self.assertEqual(len(proof_count),2)

    def test_direct_quote_uses_actual_packed_renderer_history_not_lifetime_queue(self):
        import asyncio
        from collections import deque
        from types import MethodType, SimpleNamespace
        from unittest.mock import AsyncMock
        from studio import agent_anam, agent_call_memory, agent_live, agent_live_sdk

        text="Direct C: Inspect the crate. "+"C"*300
        event=dict(self.events[-1],id=5,at=1800000005,text=text)
        self.replay([event])
        first=next(row["id"] for row in self.agent.observations()["items"] if row["text"]==text)
        second=next(iter(self.exact))
        self.linked_report([first,second])
        with self.agent.store() as db:
            rows=attention.open_ids(db,self.agent,[first,*self.exact])
            verified={row["id"]:row["body_stamp"] for row in rows}
            seat=dict(zip(("workspace","reference","member"),rows[0]["scope"]))

        class Stream:
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def __aiter__(self): return self
            async def __anext__(self):
                return SimpleNamespace(type="response.completed",
                    response=SimpleNamespace(id="synthetic",usage=None))

        async def run(channel,count,size,expected,*,multipart=False,repeat=False,interleave=False,lookup=None):
            grant=SimpleNamespace(_agent=self.agent,_cfg=SimpleNamespace(live_route=practice.ROUTE),
                _record=seat,_anam=None,current=lambda db=None:True,
                source_snapshot=lambda batch,checks:(verified,set()),context=channel,
                media=True,api_key="synthetic-only")
            grant.turn_reminders=MethodType(agent_live.Grant.turn_reminders,grant)
            grant.context_access=MethodType(agent_live.Grant.context_access,grant)
            captured=[]
            async def create(**kwargs):
                captured.append(kwargs)
                return Stream()
            # Run the actual history, send and response assembly; only media
            # startup and the provider's synthetic response are substituted.
            live=object.__new__(agent_anam.Conversation)
            live.client=SimpleNamespace(responses=SimpleNamespace(create=create))
            live.config=dict(input=[],instructions="Identity",delegation=dict(
                responses=dict(model="synthetic",instructions="Guide")))
            live.history=deque(maxlen=96)
            live.turn=0; live.closing=False; live.speaker=None; live.image=None
            live.directed=False; live.runtime="fixture"; live.private_tools=set()
            live.stream=live.heard=live.onset=live.continue_turn=live.reply=None
            live.calls={}; live._enqueue=AsyncMock()
            relay=agent_live_sdk._Relay(grant,live,None,set(),"fixture")
            live.private_input_context=relay.current_renderer_context
            parts=[text[:160],text[160:]] if multipart else [text]
            direct=[dict(type="session.thinking.append",delegation_id=None,content=part,
                event_id=f"chat-5-{'end' if i==len(parts)-1 else 'more'}-"+"a"*32)
                for i,part in enumerate(parts)]
            updates=[dict(type="session.thinking.append",delegation_id=None,content=str(i)+"X"*size)
                     for i in range(count)]
            def check(request, visible):
                body=request["input"]
                self.assertLessEqual(len(store.encode(body).encode()),64000)
                shown=[row["content"].removeprefix("[Call context] ") for row in body
                       if row.get("content","").removeprefix("[Call context] ") in parts]
                self.assertEqual(shown,parts if visible else [])
                self.assertNotIn("_chat_event",str(body))
                self.assertNotIn("_chat_source",str(body))
                self.assertNotIn("_chat_complete",str(body))
                instructions=request["instructions"]
                projection=json.loads(instructions[instructions.index('{"profile"'):])
                self.assertCountEqual([c["thought"] for c in projection["reminders"] if c["kind"]=="reminder"],
                                      ["report","review"])
                links=[s["id"] for c in projection["reminders"] for s in c.get("sources",())]
                self.assertEqual(first in links,not visible)
                self.assertIn(second,links)
            async def reply(query="Inspect the crate"):
                live.question=query
                live._request=[dict(role="user",content=live.question)]
                live._remember(live._request)
                await live._reply(0)
            async def eager_ack(event):
                if (event.type=="session.thinking.appended"
                        and event.client_event_id==direct[0]["event_id"] and not captured):
                    # A genuine first-fragment acknowledgement yields while
                    # the user starts a reply, then enough context arrives to
                    # evict this message before the second acknowledgement.
                    await reply()
                    check(captured[0],True)
                    for _ in range(96):
                        await live.send(dict(type="session.thinking.append",content="Later context."))
                    await reply()
                    check(captured[1],False)
            if interleave:
                live._enqueue=eager_ack
            with patch.object(relay,"_pending_chat",wraps=relay._pending_chat) as pending:
                with self.assertRaises(StopAsyncIteration):
                    await relay.incoming(AsyncMock(side_effect=[*direct,*updates,StopAsyncIteration()]))
                self.assertIn(first,relay._chat_inputs)
                if interleave:
                    self.assertEqual(len(captured),2)
                    self.assertFalse(any(row.get("_chat_event")==5 or row.get("_chat_source")==5
                                         for group in live.history for row in group))
                    return
                await reply()
                self.assertEqual(len(captured),1)
                check(captured[0],expected)
                if lookup:
                    grant.observer_current=lambda:True
                    for name in ("local_recall_allowed","local_recall","recall_current"):
                        setattr(grant,name,MethodType(getattr(agent_live.Grant,name),grant))
                    args=store.encode(dict(query="",cursor="",open=[lookup]))
                    result=grant.local_recall(args)
                    page=result["result"]
                    self.assertEqual([row["id"] for row in page["items"]],[lookup])
                    live.calls["open"]=(0,dict(type="function_call",name="local_recall",call_id="open",arguments=args))
                    await live.send_current_tool(dict(type="response.item.create",item=dict(
                        type="function_call_output",call_id="open",output=store.encode(page))))
                    relay.remember_recall("open",page,result)
                    # Only a still-present historical source or its lesson
                    # needs the current limitation on the following request.
                    with patch.dict(verified):
                        del verified[first]
                        notice=store.encode(agent_call_memory.unavailable([first]))
                        for warn in (True,lookup!=second):
                            await reply()
                            self.assertIn(store.encode(page),[row.get("output") for row in captured[-1]["input"]])
                            self.assertEqual(notice in captured[-1]["instructions"],warn)
                    await reply()
                    self.assertNotIn("corrected or withdrawn",captured[-1]["instructions"])
                    # Evict just the direct row. The later lookup must survive
                    # each question, even when its source is outside the read.
                    for _ in range(live.history.maxlen-len(live.history)+1):
                        await live.send(dict(type="session.thinking.append",content="Later context."))
                    self.assertFalse(any("_chat_source" in row for group in live.history for row in group))
                    scope=rows[0]["scope"]
                    other=attention.qualify("studio_chat",5,[*scope[:-1],"other"],{})
                    grant._cfg.origin=self.origin
                    grant.ticket="fixture"
                    def snapshot(batch,checks):
                        if phase=="trimmed" and batch:
                            raise wire.RequestTooLarge("Optional context does not fit")
                        return agent_live.Grant.source_snapshot(grant,batch,checks)
                    grant.source_snapshot=snapshot
                    def exchange(request):
                        wire._verify(self.device,b"request",request)
                        self.assertEqual(request["action"],"voice")
                        reads.append(request["data"]["sources"]["events"])
                        events={"5":agent_messages.event_body_stamp(scope,event)} if phase=="restore" else {}
                        result=dict(state="open",authorized=True,seconds=0,final=False,
                                    sources=dict(events=events,authored={},native=[]))
                        return wire._signed(self.signer,b"reply",dict(request=store.digest(request),id=1,
                            state="placed",member="reader",result=result))
                    exchange.studio_origin=self.origin
                    checked=("lost","denied","restore","lost again","denied again")
                    with patch.object(wire,"https",return_value=exchange):
                        for phase in (*checked,"private","other scope","stale","trimmed"):
                            reads=[]
                            key=other if phase=="other scope" else first
                            pins={key:"0"*64 if phase=="stale" else verified[first]}
                            relay.renderer_context=None if phase=="private" else (text,{"studio_chat"},pins,pins)
                            before=len(captured)
                            await reply("Anything new?")
                            request=captured[-1]
                            self.assertEqual(len(captured),before+1)
                            self.assertEqual(reads,[[5] if phase in checked else []])
                            self.assertIn(store.encode(page),[row.get("output") for row in request["input"]])
                            self.assertFalse(any(text in row.get("content","") for row in request["input"]))
                            self.assertEqual(text in request["instructions"],phase=="restore")
                            warn=phase in ("lost","lost again") or phase.startswith("denied") and lookup!=second
                            with self.subTest(phase=phase):
                                self.assertEqual(notice in request["instructions"],warn)
                                self.assertEqual(request["instructions"].count("corrected or withdrawn"),int(warn))
                if repeat:
                    before=pending.call_count
                    await reply()
                    self.assertEqual(len(captured),2)
                    check(captured[1],True)
                    self.assertEqual(pending.call_count,before)
                    for _ in range(96):
                        await live.send(dict(type="session.thinking.append",content="Later context."))
                    await reply()
                    self.assertEqual(len(captured),3)
                    check(captured[2],False)
                    self.assertEqual(pending.call_count,before)

        with patch.object(agent_live,"_private_keys",return_value=()):
            for channel in ("private","meet"):
                for count,size,expected in ((94,8,True),(95,8,False),(34,1775,True),(35,1775,False)):
                    with self.subTest(channel=channel,count=count,size=size):
                        asyncio.run(run(channel,count,size,expected))
                with self.subTest(channel=channel,multipart=True):
                    asyncio.run(run(channel,94,8,True,multipart=True))
                    asyncio.run(run(channel,95,8,False,multipart=True))
                with self.subTest(channel=channel,repeat=True):
                    asyncio.run(run(channel,1,8,True,repeat=True))
                for lookup in (first,"reflection:report",second):
                    with self.subTest(channel=channel,lookup=lookup):
                        asyncio.run(run(channel,16,8,True,lookup=lookup))
                with self.subTest(channel=channel,interleave=True):
                    asyncio.run(run(channel,0,8,True,multipart=True,interleave=True))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],0)

    def test_admitted_single_fragment_retains_excerpt_outside_ambient_window(self):
        import asyncio
        from collections import deque
        from types import MethodType, SimpleNamespace
        from unittest.mock import AsyncMock
        from studio import agent_anam, agent_live, agent_live_sdk

        start="Inspect the crate before boarding."
        end="The loading gate is closed."
        text=start+" "+"Every crate has a separate numbered packing slip. "*16+end
        self.replay([dict(self.events[-1],id=5,at=1800000005,text=text)])
        key=next(row["id"] for row in self.agent.observations()["items"] if row["text"]==text)
        self.linked_report([key])
        # An older admitted call input is outside the bounded ambient read.
        for first_id in (6,26):
            self.replay([dict(self.events[-1],id=i,at=1800000000+i,text=f"Unrelated delivery {i}.")
                         for i in range(first_id,first_id+20)])
        with self.agent.store() as db:
            rows=attention.observations(db,self.agent,["studio_chat"],limit=128)
            verified={row["id"]:row["body_stamp"] for row in rows}
            seat=dict(zip(("workspace","reference","member"),rows[0]["scope"]))
        self.assertIn(key,verified)
        def exchange(request):
            wire._verify(self.device,b"request",request)
            self.assertEqual(request["action"],"events")
            after=request["data"]["after"]
            cursor=agent_messages.issue_event_cursor(self.signer,self.reference,"reader",after,after,[])
            return wire._signed(self.signer,b"reply",dict(request=store.digest(request),id=1,
                state="placed",member="reader",result=dict(events=[],cursor=cursor,more=False)))
        exchange.studio_origin=self.origin

        class Stream:
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def __aiter__(self): return self
            async def __anext__(self):
                return SimpleNamespace(type="response.completed",response=SimpleNamespace(id="synthetic",usage=None))

        async def run(channel):
            grant=SimpleNamespace(_agent=self.agent,
                _cfg=SimpleNamespace(live_route=practice.ROUTE,origin=self.origin),
                _record=seat,_anam=None,current=lambda db=None:True,observer_current=lambda:True,
                source_snapshot=lambda batch,checks:(verified,set()),context=channel,
                media=True,api_key="synthetic-only")
            for name in ("live_context","turn_reminders","context_access"):
                setattr(grant,name,MethodType(getattr(agent_live.Grant,name),grant))
            captured=[]
            async def create(**kwargs):
                captured.append(kwargs)
                return Stream()
            live=object.__new__(agent_anam.Conversation)
            live.client=SimpleNamespace(responses=SimpleNamespace(create=create))
            live.config=dict(input=[],instructions="Identity",delegation=dict(
                responses=dict(model="synthetic",instructions="Guide")))
            live.history=deque(maxlen=96)
            live.turn=0; live.closing=False; live.speaker=None; live.image=None
            live.directed=False; live.runtime="fixture"; live.private_tools=set()
            live.stream=live.heard=live.onset=live.continue_turn=live.reply=None
            live.calls={}; live._enqueue=AsyncMock(); live.private_input_context=None
            relay=agent_live_sdk._Relay(grant,live,None,set(),"fixture")
            direct=dict(type="session.thinking.append",delegation_id=None,content=text,
                event_id="chat-5-end-"+"a"*32)
            with self.assertRaises(StopAsyncIteration):
                await relay.incoming(AsyncMock(side_effect=[direct,StopAsyncIteration()]))
            await relay.refresh_context()
            cached,_,pins,_=relay.renderer_context
            self.assertNotIn(key,{row.get("id") for row in pins.bodies})
            self.assertNotIn(start,cached)
            def request_row(query):
                return dict(role="user",content=query or "What is happening?")
            async def reply(query):
                live.question=query
                live._request=[request_row(query)]
                live._remember(live._request)
                await live._reply(0)
                packet=captured[-1]
                self.assertLessEqual(len(store.encode(packet["input"]).encode()),64000)
                self.assertNotIn("_chat_",str(packet["input"]))
                return packet
            def linked(packet):
                projection=json.loads(packet["instructions"][packet["instructions"].index('{"profile"'):].split("\n",1)[0])
                return [source for card in projection["reminders"] for source in card.get("sources",())]
            first=await reply("Inspect the crate")
            self.assertIn(dict(role="user",content="[Call context] "+text),first["input"])
            self.assertNotIn(key,{source["id"] for source in linked(first)})
            admitted=live.history[0][0]
            self.assertEqual(admitted["_chat_source"],5)
            self.assertTrue(admitted["_chat_complete"])
            for i in range(34):
                await live.send(dict(type="session.thinking.append",content=str(i)+"X"*1775))
            # Fit the same real provider rows within 700 bytes of the cap.
            # The original is larger; its word-safe excerpt is not.
            other=[row for group in list(live.history)[1:] for row in group]
            remainder=64000-700-len(store.encode([*other,request_row(""),
                       dict(role="user",content="[Call context] ")]).encode())
            self.assertTrue(0<remainder<2000)
            await live.send(dict(type="session.thinking.append",content="X"*remainder))
            second=await reply("")
            excerpts=[row["content"] for row in second["input"] if start in row.get("content","")]
            self.assertEqual(len(excerpts),1,"The admitted historical passage must leave a safe excerpt.")
            short,=excerpts
            self.assertIn(" … ",short)
            self.assertTrue(short.endswith(end))
            self.assertNotIn(start,second["instructions"])
            self.assertIn(agent_context.HISTORY_HINT,second["instructions"])
            third=await reply("Inspect the crate")
            self.assertTrue(any(row.get("content")==short for row in third["input"]))
            quote,=[source for source in linked(third) if source["id"]==key]
            self.assertEqual(quote["text"],"Alex\nWorkshop\n"+text)
            self.assertFalse(quote.get("excerpt"))
            self.assertEqual(admitted["content"],"[Call context] "+text)
            self.assertTrue(admitted["_chat_complete"])

        with patch.object(agent_live,"_private_keys",return_value=()), \
             patch.object(wire,"https",return_value=exchange):
            for channel in ("private","meet"):
                with self.subTest(channel=channel):
                    asyncio.run(run(channel))
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],0)

    def test_renderer_cache_deduplicates_only_against_actual_history_without_a_reflection(self):
        import asyncio
        from collections import deque
        from types import MethodType, SimpleNamespace
        from unittest.mock import AsyncMock
        from studio import agent_anam, agent_call_memory, agent_live, agent_live_sdk

        text="Unique Cedar delivery status arrived. "+"C"*300
        self.replay([dict(self.events[-1],id=5,at=1800000005,text=text)])
        key=next(row["id"] for row in self.agent.observations()["items"] if row["text"]==text)
        self.agent.memory(enabled=True)
        self.assertFalse(self.agent.reflections())
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=practice.ROUTE,payer="own",calls=6,private=True)
            rows=attention.open_ids(db,self.agent,[key,*self.exact])
            verified={row["id"]:row["body_stamp"] for row in rows}
            seat=dict(zip(("workspace","reference","member"),rows[0]["scope"]))
        def exchange(request):
            wire._verify(self.device,b"request",request)
            self.assertEqual(request["action"],"events")
            after=request["data"]["after"]
            cursor=agent_messages.issue_event_cursor(self.signer,self.reference,"reader",after,after,[])
            return wire._signed(self.signer,b"reply",dict(request=store.digest(request),id=1,
                state="placed",member="reader",result=dict(events=[],cursor=cursor,more=False)))
        exchange.studio_origin=self.origin

        class Stream:
            async def __aenter__(self): return self
            async def __aexit__(self,*args): pass
            def __aiter__(self): return self
            async def __anext__(self):
                return SimpleNamespace(type="response.completed",
                    response=SimpleNamespace(id="synthetic",usage=None))

        def grant_for(channel,media):
            grant=SimpleNamespace(_agent=self.agent,
                _cfg=SimpleNamespace(live_route=practice.ROUTE,origin=self.origin),
                _record=seat,_anam=None,current=lambda db=None:True,observer_current=lambda:True,
                source_snapshot=lambda batch,checks:(verified,set()),context=channel,
                media=media,api_key="synthetic-only")
            for name in ("live_context","turn_reminders","context_access"):
                setattr(grant,name,MethodType(getattr(agent_live.Grant,name),grant))
            return grant

        async def run(channel,count,size,visible,*,withdraw=False,source=None,sibling=None,
                      change=None,cache_first=False):
            ident,words,event=source or (key,text,5)
            grant=grant_for(channel,True)
            captured=[]
            async def create(**kwargs):
                captured.append(kwargs)
                return Stream()
            live=object.__new__(agent_anam.Conversation)
            live.client=SimpleNamespace(responses=SimpleNamespace(create=create))
            live.config=dict(input=[],instructions="Identity",delegation=dict(
                responses=dict(model="synthetic",instructions="Guide")))
            live.history=deque(maxlen=96)
            live.turn=0; live.closing=False; live.speaker=None; live.image=None
            live.directed=False; live.runtime="fixture"; live.private_tools=set()
            live.stream=live.heard=live.onset=live.continue_turn=live.reply=None
            live.calls={}; live._enqueue=AsyncMock(); live.private_input_context=None
            relay=agent_live_sdk._Relay(grant,live,None,set(),"fixture")
            direct=dict(type="session.thinking.append",delegation_id=None,content=words,
                event_id=f"chat-{event}-end-"+"a"*32)
            updates=[dict(type="session.thinking.append",delegation_id=None,content=str(i)+"X"*size)
                     for i in range(count)]
            if change=="switch":
                item=self.events[-1]
                other=attention.qualify("studio_chat",item["id"],rows[0]["scope"],{})
                updates.insert(0,dict(direct,content=item["text"],event_id=f"chat-{item['id']}-end-"+"b"*32))
            if cache_first:
                await relay.refresh_context()
            with self.assertRaises(StopAsyncIteration):
                await relay.incoming(AsyncMock(side_effect=[direct,*updates,StopAsyncIteration()]))
            if not cache_first:
                await relay.refresh_context()
            cached,_,pins,_=relay.renderer_context
            self.assertIn(words,cached)
            self.assertEqual(pins[ident],verified[ident])
            self.assertEqual(set(pins),{row["id"] for row in pins.bodies if "id" in row})
            if sibling:
                self.assertIn(sibling,cached)
            if change=="discard":
                self.agent.consume_observations([ident],retain=False)
            elif change=="correct":
                self.replay([dict(self.events[-1],id=event+2,at=1800000000+event+2,
                                  text="Corrected status",supersedes=event)])
            elif change in ("deny","during"):
                def snapshot(batch,checks):
                    if change=="during":
                        self.agent.consume_observations([ident],retain=False)
                    return ({k:v for k,v in verified.items() if change!="deny" or k!=ident},set())
                grant.source_snapshot=snapshot
            elif change in ("queued","queued_correct"):
                original=live.private_input_context
                def qualified(*args,**kw):
                    result=original(*args,**kw)
                    self.assertIn(words,result[0])
                    self.assertIn(sibling,result[0])
                    if change=="queued":
                        self.agent.consume_observations([ident],retain=False)
                    else:
                        self.replay([dict(self.events[-1],id=event+2,at=1800000000+event+2,
                                          text="Corrected status",supersedes=event)])
                    return result
                live.private_input_context=qualified
            async def reply(query=""):
                live.question=query
                live._request=[dict(role="user",content=query or "What is happening?")]
                live._remember(live._request)
                await live._reply(0)
            await reply()
            self.assertEqual(len(captured),1)
            request=captured[0]
            self.assertLessEqual(len(store.encode(request["input"]).encode()),64000)
            self.assertEqual(words in str(request["input"]),visible)
            self.assertEqual(words in request["instructions"],not visible and not change)
            if sibling:
                self.assertEqual(str(request).count(sibling),1)
                self.assertNotIn("Corrected status",str(request))
            if change=="switch":
                # Each question evicts one direct message. The first loses
                # authority just as it leaves the previous request's history.
                for i in range(live.history.maxlen-len(live.history)):
                    await live.send(dict(type="session.thinking.append",content=str(i)))
                stamp=verified.pop(ident)
                await reply("What changed?")
                verified[ident]=stamp
                self.assertNotIn(words,str(captured[-1]))
                self.assertIn(store.encode(agent_call_memory.unavailable([ident])),captured[-1]["instructions"])
                await reply("What changed?")
                self.assertNotIn("corrected or withdrawn",captured[-1]["instructions"])
                self.assertIn(ident,captured[-1]["instructions"])
                self.assertIn(other,captured[-1]["instructions"])
                # The sweep and the actual request disagree on which one was withdrawn.
                stamp=verified.pop(ident)
                await relay.refresh_context()
                verified[ident]=stamp
                stamp=verified.pop(other)
                await reply("What changed?")
                self.assertEqual(str(captured[-1]).count(words),1)
                notice=agent_call_memory.unavailable([other])
                self.assertIn(store.encode(notice),captured[-1]["instructions"])
                await relay.refresh_context()
                await reply("What changed?")
                self.assertNotIn("corrected or withdrawn",captured[-1]["instructions"])
                verified[other]=stamp
            if change=="restore":
                stamp=verified.pop(ident)
                await relay.refresh_context()
                await reply("What changed?")
                self.assertNotIn(words,str(captured[-1]))
                self.assertIn(ident,captured[-1]["instructions"])
                verified[ident]=stamp
                for refresh in (False,True):
                    if refresh:
                        await relay.refresh_context()
                    await reply("What changed?")
                    self.assertEqual(str(captured[-1]).count(words),1)
                    self.assertNotIn("corrected or withdrawn",captured[-1]["instructions"])
                verified.pop(ident)
                await relay.refresh_context()
                await reply("What changed?")
                self.assertIn(ident,captured[-1]["instructions"])
                for i in range(live.history.maxlen):
                    await live.send(dict(type="session.thinking.append",content=str(i)))
                await reply("What changed?")
                self.assertNotIn(ident,captured[-1]["instructions"])
                verified[ident]=stamp
            if withdraw:
                self.agent.consume_observations([key],retain=False)
                await relay.refresh_context()
                cached,_,pins,_=relay.renderer_context
                self.assertNotIn(text,cached)
                self.assertNotIn(key,pins)
                self.assertIn("corrected or withdrawn",cached)
                await reply()
                self.assertEqual(len(captured),2)
                self.assertNotIn(text,captured[1]["instructions"])
                self.assertIn("corrected or withdrawn",captured[1]["instructions"])

        with patch.object(agent_live,"_private_keys",return_value=()), \
             patch.object(wire,"https",return_value=exchange):
            for channel in ("private","meet"):
                with self.subTest(channel=channel,change="switch"):
                    asyncio.run(run(channel,0,8,True,change="switch"))
                asyncio.run(run(channel,0,8,True,change="restore"))
                for count,size,visible in ((94,8,True),(95,8,False),(34,1775,True),(35,1775,False)):
                    with self.subTest(channel=channel,count=count,size=size):
                        asyncio.run(run(channel,count,size,visible))
            # Native streaming still treats an already presented direct
            # event as delivered, rather than re-streaming its raw text.
            seen=agent_call_memory.ContextPins()
            seen.presented=frozenset({key})
            native=grant_for("private",False).live_context("",seen)
            self.assertNotIn(text,native)
            self.assertNotIn(key,{row.get("id") for row in seen.bodies})
            self.assertIn(key,seen)
            asyncio.run(run("private",95,8,False,withdraw=True))
            # An aged-out direct source can still be present in the initial
            # cache. Denial in either local snapshot must trim only that source.
            event=6
            for channel in ("private","meet"):
                for cache_first in (True,False):
                    for change in (None,"deny","discard","during","correct","queued","queued_correct"):
                        with self.subTest(channel=channel,cache_first=cache_first,change=change):
                            words=f"Specific alder status {event}."
                            sibling=f"Independent oak status {event}."
                            self.replay([dict(self.events[-1],id=event,at=1800000000+event,text=words),
                                         dict(self.events[-1],id=event+1,at=1800000001+event,text=sibling)])
                            with self.agent.store() as db:
                                records=attention.observations(db,self.agent,["studio_chat"])
                                records=[row for row in records if row["source_id"] in (event,event+1)]
                                verified.update({row["id"]:row["body_stamp"] for row in records})
                            ident=next(row["id"] for row in records if row["source_id"]==event)
                            asyncio.run(run(channel,95,8,False,source=(ident,words,event),
                                            sibling=sibling,change=change,cache_first=cache_first))
                            with self.agent.store() as db:
                                remaining=[row["id"] for row in attention.observations(db,self.agent,["studio_chat"])
                                           if row["source_id"] in (event,event+1,event+2)]
                            if remaining:
                                self.agent.consume_observations(remaining,retain=False)
                        event+=3
        self.assertFalse(self.agent.reflections())
        with self.agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],0)

    def test_same_names_and_text_survive_recent_ranked_and_exact_restore(self):
        with self.agent.store() as db:
            for key,row in self.exact.items():
                stamp=recall.record_pin(db,key,self.agent)
                self.assertEqual(stamp,store.digest(row))
                for field in (*IDENTITY,"direction"):
                    self.assertNotEqual(stamp,recall._record_stamp(dict(row,**{field:"different"})))
            for query,ids in (("",[]),("crate",[]),("",list(self.exact))):
                selector=dict(query=query,cursor="",open=ids)
                with self.subTest(selector=selector):
                    page,pin=recall.capture_page(db,self.agent,selector)
                    self.check(page["items"])
                    self.assertEqual(recall.restore_page(db,self.agent,selector,pin),page)
                    if not ids:
                        self.assertEqual(self.agent.history(query)["personal"],page)

    def test_ranked_views_page_whole_identities_and_reject_missing_fields(self):
        with self.agent.store() as db:
            for query in ("","crate"):
                selector=dict(query=query,cursor="",open=[])
                page,pin=recall.capture_page(db,self.agent,selector)
                for field in IDENTITY:
                    incomplete=dict(page,items=[{k:v for k,v in row.items() if k!=field} for row in page["items"]])
                    with self.subTest(field=field),patch.object(recall,"model_page",return_value=incomplete):
                        _,invalid=recall.capture_page(db,self.agent,selector)
                        with self.assertRaises(ValueError):
                            recall.restore_page(db,self.agent,selector,invalid)
                limit=len(store.encode(page).encode())-1
                with patch.object(recall,"_BUDGET",limit):
                    with self.assertRaises(ValueError):
                        recall.restore_page(db,self.agent,selector,pin)
                    rows=[]
                    for _ in self.exact:
                        partial=recall.model_page(db,self.agent,selector)
                        self.assertLessEqual(len(store.encode(partial).encode()),limit)
                        rows.extend(partial["items"])
                        selector["cursor"]=partial.get("cursor","")
                        if not selector["cursor"]:
                            break
                    self.assertFalse(selector["cursor"])
                    self.check(rows)

    def corrected_sources(self):
        cases=[(5,self.events[-1],"Inspect the corrected blue crate label."),
               (6,self.events[0],"Check the corrected amber inventory code.")]
        self.replay([dict(original,id=event,at=1800000000+event,text=text,supersedes=original["id"])
                     for event,original,text in cases])
        with self.agent.store() as db:
            items=attention.observations(db,self.agent,["studio_chat"],limit=20)
        return [(next(item["id"] for item in items if item["source_id"]==event),
                 next(row["id"] for row in self.exact.values() if row["id"].startswith(f"studio_chat:{original['id']}:")),
                 original["thread"],text) for event,original,text in cases]

    def test_sparse_progress_lookup_checks_the_matching_receipt(self):
        a=self.agent
        a.memory(enabled=True)
        a.consume_observations(list(self.exact),retain=False)
        with a.store(write=True) as db:
            agent_inference.grant(db,a.actor,route=practice.ROUTE,payer="own",calls=8,private=True)
        a.continuation(dict(route=practice.ROUTE,effort="low",steps=2,budget_micros=0))
        keys=[]
        for i in range(8):
            goal=a.goal("Check Málaga." if i==0 else f"Review delivery {i}.")
            turn=agent_models.NativeTurn("Checked café/42." if i==0 else "Pending.",dict(id="wait",
                name="work_tool",arguments=dict(choice="pause",text="Resume later.",next="keep")))
            with patch.object(agent_models,"complete",return_value=(turn,(30,8))):
                self.assertEqual(a.run(goal=goal)["state"],"ready")
            keys.append(recall.work_observation_id(goal,0))
        with a.store() as db:
            for query in ("malaga","cafe/42"):
                with patch.object(recall,"_work_response",wraps=recall._work_response) as check:
                    page=recall.model_page(db,a,dict(query=query,cursor="",open=[]))
                self.assertEqual([row["id"] for row in page["items"]],keys[:1])
                self.assertEqual(check.call_count,1)
            first=recall.model_page(db,a,dict(query="Review",cursor="",open=[]))
            last=recall.model_page(db,a,dict(query="Review",cursor=first["cursor"],open=[]))
            self.assertEqual([row["id"] for row in first["items"]+last["items"]],keys[:0:-1])
        self.assertEqual([row["id"] for row in Agent(a.path).history("Café/42")["personal"]["items"]],keys[:1])

    def test_model_history_validates_only_competitive_decisions(self):
        a=self.agent
        a.memory(enabled=True)
        a.consume_observations(list(self.exact),retain=False)
        with a.store(write=True) as db:
            agent_inference.grant(db,a.actor,route=practice.ROUTE,payer="own",calls=18,private=True)
        goals=[]
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            for i in range(18):
                goal=a.goal(f"Review cargo {i}.")
                model.return_value=practice.response("answer","Cormorant checked." if i==0 else "Manifest checked.")
                self.assertEqual(a.run(goal=goal,route=practice.ROUTE,decide=True)["state"],"completed")
                goals.append(goal)
        with a.store() as db:
            def read(query="",cursor=""):
                with patch.object(recall,"_work_candidates",wraps=recall._work_candidates) as check:
                    page=recall.model_page(db,a,dict(query=query,cursor=cursor,open=[]))
                # The selected decisions still recheck their own dependencies.
                direct=[call.kwargs["ident"] for call in check.call_args_list if call.kwargs.get("memo") is None]
                self.assertLessEqual(len(direct),len(page["items"])+bool(page.get("cursor")))
                return [row["id"] for row in page["items"]],page.get("cursor","")
            self.assertEqual(read("Cormorant"),([goals[0]],""))
            first,cursor=read()
            self.assertEqual(first,goals[-6:][::-1])
            self.assertEqual(read(cursor=cursor)[0],goals[-12:-6][::-1])

    def test_corrected_context_retires_ordinary_answers_from_model_history_only(self):
        a=self.agent
        a.memory(enabled=True)
        a.consume_observations(list(self.exact),retain=True)
        with a.store(write=True) as db:
            agent_inference.grant(db,a.actor,route=practice.ROUTE,payer="own",calls=4,private=True)
        note=a.remember("Read the manifest.")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            def finish(*,decide=False,**options):
                goal=a.goal("Check the crate.",text="Check shipping.",**options)
                text="Cormorant manifest reviewed."
                model.return_value=practice.response("answer",text) if decide else (text,(30,8))
                self.assertEqual(a.run(goal=goal,route=practice.ROUTE,decide=decide)["state"],"completed")
                return goal
            independent=[finish(context="minimal"),finish(memories=[note])]
            dependent=[finish(),finish(decide=True)]
        selectors=[dict(query="Cormorant",cursor="",open=[]),dict(query="",cursor="",open=independent+dependent)]
        with a.store() as db:
            pages=[recall.capture_page(db,a,s) for s in selectors]
            for page,_ in pages:
                self.assertCountEqual([row["id"] for row in page["items"]],independent+dependent)
        self.corrected_sources()
        cold=Agent(a.path)
        with cold.store() as db:
            for goal in dependent:
                self.assertTrue(recall.record_pin(db,goal))
                self.assertIsNone(recall.record_pin(db,goal,current_work=True))
            for selector,(_,pin) in zip(selectors,pages):
                self.assertCountEqual([row["id"] for row in recall.model_page(db,cold,selector)["items"]],independent)
                with self.assertRaises(ValueError):
                    recall.restore_page(db,cold,selector,pin)

    def test_signed_correction_predecessor_survives_ranked_and_exact_history(self):
        for ident,prior,thread,text in self.corrected_sources():
            with self.subTest(thread=thread),self.agent.store() as db:
                exact=recall.exact_record(db,ident,self.agent)
                self.assertEqual((exact["thread"],exact.get("supersedes")),(thread,prior))
                selector=dict(query=text,cursor="",open=[])
                page,pin=recall.capture_page(db,self.agent,selector)
                ranked=next(row for row in page["items"] if row["id"]==ident)
                self.assertEqual((ranked["thread"],ranked.get("supersedes")),(thread,prior))
                self.assertEqual(recall.restore_page(db,self.agent,selector,pin),page)
                self.assertIn(ident,pin["linked"])
                self.assertEqual(next(stamp for key,stamp in pin["rows"] if key==ident),
                                 recall.record_pin(db,ident,self.agent))

    def test_saved_mixed_page_never_adds_another_rows_predecessor(self):
        direct=dict(self.events[0],id=5,at=1800000005,text="Check the first inventory.")
        group=dict(self.events[-1],id=6,at=1800000006,text="Inspect the amended sapphire crate.",supersedes=4)
        plain=dict(self.events[0],id=7,at=1800000007,text="Inspect the amended emerald crate.")
        self.replay([direct,group,plain])
        with self.agent.store() as db:
            items=attention.observations(db,self.agent,["studio_chat"],limit=20)
            keys={item["source_id"]:item["id"] for item in items}
            selectors=[dict(query="amended",cursor="",open=[]),
                       dict(query="",cursor="",open=[keys[6],keys[7]])]
            selections=[recall.capture_page(db,self.agent,selector) for selector in selectors]
            for page,pin in selections:
                rows={row["id"]:row for row in page["items"]}
                self.assertEqual(set(rows),{keys[6],keys[7]})
                self.assertEqual(rows[keys[6]]["supersedes"],keys[4])
                self.assertNotIn("supersedes",rows[keys[7]])
        # A genuine verified historical reread can add metadata absent from
        # the earlier observation. It must not change another row's saved view.
        def reread(item):
            def exchange(request):
                wire._verify(self.device,b"request",request)
                self.assertEqual(request["action"],"events")
                cursor=agent_messages.issue_event_cursor(self.signer,self.reference,"reader",
                    request["data"]["after"],item["id"],[item])
                return wire._signed(self.signer,b"reply",dict(request=store.digest(request),id=1,state="placed",
                    member="reader",result=dict(events=[item],cursor=cursor,more=False)))
            exchange.studio_origin=self.origin
            verified=agent_messages.events(self.agent,exchange,after=item["id"]-1)["events"]
            with self.agent.store(write=True) as db:
                agent_messages.capture_history(self.agent,db,verified)
            self.agent=Agent(self.agent.path)
        reread(dict(plain,supersedes=5))
        fresh_selections=[]
        for selector,(old,pin) in zip(selectors,selections):
            with self.subTest(selector=selector),self.agent.store() as db:
                fresh,new_pin=recall.capture_page(db,self.agent,selector)
                fresh_selections.append((fresh,new_pin))
                self.assertEqual(next(row for row in fresh["items"] if row["id"]==keys[7])["supersedes"],keys[5])
                self.assertEqual(recall.restore_page(db,self.agent,selector,pin),old)
                self.assertEqual(recall.restore_page(db,self.agent,selector,new_pin),fresh)
        # An already displayed derived value cannot change silently either,
        # even when the underlying source pin intentionally excludes it.
        reread(dict(plain,supersedes=1))
        for selector,(fresh,new_pin) in zip(selectors,fresh_selections):
            with self.subTest(selector=selector),self.agent.store() as db:
                with self.assertRaises(ValueError):
                    recall.restore_page(db,self.agent,selector,new_pin)
                updated=recall.model_page(db,self.agent,selector)
                self.assertEqual(next(row for row in updated["items"] if row["id"]==keys[7])["supersedes"],keys[1])

    def test_late_predecessor_keeps_direct_lesson_and_child_until_correction(self):
        from tests.test_agent_personal_reflections import lesson
        a=self.agent
        a.consume_observations(list(self.exact),retain=False)
        a.memory(enabled=True)
        with a.store(write=True) as db:
            agent_inference.grant(db,a.actor,route=practice.ROUTE,payer="own",calls=6,private=True)
        a.continuation(dict(route=practice.ROUTE,effort="low",steps=3,budget_micros=0,
                            observation_sources=["studio_chat"],observation_wake=True))
        # The inbox can omit a hidden question. Replay can identify it when
        # this placement already answered it, without disclosing its text.
        event=dict(id=7,at=1800000007,kind="message",thread="dm:reader",sender="owner",
                   name="Owner",title="Reader",text="Confirm the tide schedule.")
        def exchange(request):
            wire._verify(self.device,b"request",request)
            self.assertEqual(request["action"],"poll")
            msg=dict(id=7,kind="message",sender="owner",subject="",body=event["text"],
                     source=store.digest(event),can_reply=True,
                     observation=dict(at=event["at"],name="Owner",title="Reader"))
            return wire._signed(self.signer,b"reply",dict(request=store.digest(request),id=1,state="placed",
                member="reader",result=dict(messages=[msg],contacts=[])))
        exchange.studio_origin=self.origin
        agent_messages.poll(a,exchange,observe=True)
        item,=a.observations()["items"]
        self.assertNotIn("supersedes",item)
        def answer(topic,insight):
            return json.dumps(dict(action="answer",text="Reviewed.",next="keep",
                reflection=lesson(topic,insight,importance="high"))),(25,8)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture) as model:
            model.return_value=answer("Ferry","Check the tide before booking.")
            self.assertEqual(attention.wake(a),"ready")
            self.assertEqual(Agent(a.path).run()["state"],"completed")
            retained,=a.open_observations([item["id"]])["items"]
            self.assertFalse(retained["pending"])
            parent,=Agent(a.path).reflections()
            goal=practice.selected_goal(a,dict(query="",cursor="",open=["reflection:"+parent["id"]]))
            model.return_value=answer("Crossing","Review the ferry schedule with the crew.")
            self.assertEqual(Agent(a.path).run(goal=goal)["state"],"completed")
        child,=Agent(a.path).reflections("Crossing")
        self.assertIn(parent["id"],child["parents"])
        ids=["reflection:"+row["id"] for row in (parent,child)]
        expected=Agent(a.path).open_observations(ids)["items"]
        self.assertEqual(len(expected),2)
        self.replay([dict(event,supersedes=5)])
        linked,=Agent(a.path).open_observations([item["id"]])["items"]
        self.assertTrue(linked["supersedes"].startswith("studio_chat:5:"))
        self.assertEqual(Agent(a.path).open_observations(ids)["items"],expected)
        self.replay([dict(event,id=8,at=1800000008,text="The crossing is cancelled.",supersedes=7)])
        self.assertEqual(Agent(a.path).reflections(),[])
        self.assertEqual(Agent(a.path).open_observations(ids)["items"],[])

    def test_saved_page_only_allows_pending_to_become_considered(self):
        ident=next(iter(self.exact))
        selector=dict(query="",cursor="",open=[ident])
        with self.agent.store() as db:
            old,pin=recall.capture_page(db,self.agent,selector)
            self.assertTrue(old["items"][0]["pending"])
            self.assertEqual(recall.restore_page(db,self.agent,selector,pin),old)
        self.agent.consume_observations([ident],retain=True)
        self.agent=Agent(self.agent.path)
        with self.agent.store() as db:
            current,new_pin=recall.capture_page(db,self.agent,selector)
            self.assertFalse(current["items"][0]["pending"])
            restored=recall.restore_page(db,self.agent,selector,pin)
            self.assertEqual(restored,current)
            self.assertEqual(recall.selected_page(restored,pin),old)
            for invalid in ([],[ident,ident],["unknown"]):
                with self.assertRaises(ValueError):
                    recall.restore_page(db,self.agent,selector,dict(pin,pending=invalid))
        # Directly synthesize an impossible reverse state to verify that the
        # page pin does not treat any pending difference as equivalent.
        with self.agent.store(write=True) as db:
            db.execute("UPDATE arrival_observations SET pending=1 WHERE event=1")
        with self.agent.store() as db:
            with self.assertRaises(ValueError):
                recall.restore_page(db,self.agent,selector,new_pin)

    def test_signed_correction_predecessor_reaches_ordinary_model_reminder(self):
        cases=self.corrected_sources()
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=practice.ROUTE,payer="own",calls=6,private=True)
        for ident,prior,thread,text in cases:
            with self.subTest(thread=thread):
                goal=self.agent.goal(text)
                with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=practice.response("answer","Checked.")) as model:
                    self.assertEqual(Agent(self.agent.path).run(goal=goal,route=practice.ROUTE,decide=True)["state"],"completed")
                    model.assert_called_once()
                memory=json.loads(model.call_args.args[1])["your_memory"]
                card,=[row for row in memory["reminders"] if row.get("source_id")==ident]
                self.assertEqual((card["record"]["thread"],card.get("supersedes")),(thread,prior))
                self.assertEqual(card["audience"],"group" if thread.startswith("group:") else "direct")
                self.assertEqual(card["direction"],"incoming")
                self.assertFalse(any(row["id"]==ident for row in memory.get("recent_observations",())))

    def test_signed_correction_predecessor_reaches_linked_source_detail(self):
        cases=self.corrected_sources()
        self.agent.consume_observations([ident for ident,_,_,_ in cases],retain=True)
        with self.agent.store() as db:
            for ident,prior,thread,text in cases:
                with self.subTest(thread=thread):
                    row,=attention.open_ids(db,self.agent,[ident])
                    page=attention.pin(dict(source="mixed",scope=row["scope"],items=[row]))
                    terms=recall._terms(text)
                    detail,=agent_memory._observation_detail(db,dict(observations={store.digest(page):page}),terms,set(),terms)
                    self.assertEqual((detail["id"],detail["thread"],detail.get("supersedes")),(ident,thread,prior))
                    self.assertEqual(detail["audience"],"group" if thread.startswith("group:") else "direct")
                    self.assertEqual(detail["direction"],"incoming")

    def test_explicit_history_can_reopen_a_labelled_superseded_record(self):
        key=next(k for k,v in self.exact.items() if v["thread"]=="group:8")
        selector=dict(query="",cursor="",open=[key])
        approved=("studio_chat",)
        with self.agent.store() as db:
            original,=recall.model_page(db,self.agent,selector)["items"]
            before=agent_context.recall_pin(db,self.agent,approved,original)
            self.assertTrue(before)
        self.replay([dict(self.events[-1],id=5,at=1800000005,text="Inspect another crate.",supersedes=4)])
        with self.agent.store() as db:
            old,=recall.model_page(db,self.agent,selector)["items"]
            self.assertTrue(old["superseded"])
            self.assertIsNone(agent_context.recall_pin(db,self.agent,approved,original))
            self.assertIsNone(agent_context.private_pin(db,self.agent,approved,key))
            self.assertIsNone(agent_context.recall_pin(db,self.agent,(),old))
            pin=agent_context.recall_pin(db,self.agent,approved,old)
            self.assertEqual(pin,recall.record_pin(db,key,self.agent))
            self.assertNotEqual(before,pin)
        self.agent.consume_observations([key],retain=False)
        with self.agent.store() as db:
            self.assertIsNone(agent_context.recall_pin(db,self.agent,approved,old))

    def test_correction_then_withdrawal_keeps_the_other_room_distinct(self):
        selector=dict(query="crate",cursor="",open=[])
        with self.agent.store() as db:
            _,pin=recall.capture_page(db,self.agent,selector)
        self.replay([dict(self.events[-1],id=5,at=1800000005,text="Inspect another crate.",supersedes=4)])
        with self.agent.store() as db:
            with self.assertRaises(ValueError):
                recall.restore_page(db,self.agent,selector,pin)
            page,corrected=recall.capture_page(db,self.agent,selector)
            changed,old,other=page["items"][:3]
            self.assertTrue(old["superseded"])
            self.assertEqual([r.get("thread") for r in (changed,old,other)],["group:8","group:8","group:4"])
        self.agent.consume_observations([changed["id"]],retain=False)
        with self.agent.store() as db:
            with self.assertRaises(ValueError):
                recall.restore_page(db,self.agent,selector,corrected)
            self.assertEqual(recall.model_page(db,self.agent,selector)["items"],page["items"][1:])

    def test_unthreaded_handoff_keeps_attention_lesson_after_poll(self):
        from tests.test_agent_personal_reflections import lesson
        a=self.agent
        event=self.events[0]
        ident=next(key for key in self.exact if key.startswith("studio_chat:1:"))
        a.consume_observations([key for key in self.exact if key!=ident],retain=False)
        a.memory(enabled=True)
        with a.store(write=True) as db:
            agent_inference.grant(db,a.actor,route=practice.ROUTE,payer="own",calls=6,private=True)
        a.continuation(dict(route=practice.ROUTE,effort="low",steps=2,budget_micros=0,
                            observation_sources=["studio_chat"],observation_wake=True))
        response=dict(action="answer",text="Reviewed.",next="keep",
                      reflection=lesson("Shipment","Check the crate before dispatch."))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
                          return_value=(json.dumps(response),(25,8))) as model:
            self.assertEqual(attention.wake(a),"ready")
            self.assertEqual(Agent(a.path).run()["state"],"completed")
            model.assert_called_once()
        original,=Agent(a.path).reflections()
        # The signed event omits reply_to. The direct inbox includes SQL NULL.
        def exchange(request):
            wire._verify(self.device,b"request",request)
            self.assertEqual(request["action"],"poll")
            msg=dict(id=event["id"],kind=event["kind"],sender=event["sender"],subject="",body=event["text"],
                     source=store.digest(event),can_reply=True,reply_to=None,
                     observation={k:event[k] for k in ("at","name","title")})
            return wire._signed(self.signer,b"reply",dict(request=store.digest(request),id=1,state="placed",
                member="reader",result=dict(messages=[msg],contacts=[])))
        exchange.studio_origin=self.origin
        agent_messages.poll(Agent(a.path),exchange,observe=True)
        for stage in ("after poll","after catch-up"):
            if stage=="after catch-up":
                self.replay([dict(self.events[-1],id=5,at=1800000005,text="Another delivery.")])
            with self.subTest(stage=stage):
                fresh=Agent(a.path)
                self.assertEqual(fresh.open_observations([ident])["items"],[dict(self.exact[ident],pending=False)])
                self.assertEqual(fresh.reflections(),[original])

    def test_model_reminders_and_original_details_keep_the_same_identity(self):
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=practice.ROUTE,payer="own",calls=6,private=True)
        selector=dict(query="crate",cursor="",open=[])
        goal=practice.selected_goal(self.agent,selector)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=practice.response("answer","Checked.")) as model:
            self.assertEqual(Agent(self.agent.path).run(goal=goal)["state"],"completed")
            model.assert_called_once()
            cards=json.loads(model.call_args.args[1])["your_memory"]["reminders"]
            self.check([card["record"] for card in cards if card["kind"]=="history"])
        self.agent.consume_observations(list(self.exact),retain=True)
        self.agent.continuation(dict(route=practice.ROUTE,effort="low",steps=2,budget_micros=0,
                                     observation_sources=["studio_chat"]))
        with self.agent.store() as db:
            terms={"crate"}
            cards=agent_memory._matched_sources(db,"crate",terms,set(),terms,{},4)
            self.assertEqual(len(cards),4)
            for card in cards:
                view=card["view"]
                detail,=agent_memory._observation_detail(db,card["origins"],terms,set(),terms)
                self.assertEqual(view["kind"],"observation")
                for key in IDENTITY:
                    expected=self.exact[view["source_id"]][key]
                    self.assertEqual(detail.get(key),expected)
                    self.assertEqual(view["record"].get(key),expected)
