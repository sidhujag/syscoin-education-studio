"""Meet uses the same actor-owned memory tool without forwarding private data."""
import asyncio
from contextlib import asynccontextmanager
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as NS
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_inference, agent_live, agent_live_sdk, agent_model_pool, client_live
from studio.agent import Agent


SECRET = "synthetic-meet-model-key"
ROUTE = "openai:test-chat"
NOTE = "Confidential Cedar memory belongs only to this worker."
QUERY = "Cedar memory"
ROOM_QUERY = "Current shared release plan"
SOURCE_SNAPSHOT = agent_live.Grant.source_snapshot


def tool(name, call, args):
    return NS(type="response.event", event=dict(type="response.output_item.done", item=dict(
        type="function_call", name=name, call_id=call, arguments=json.dumps(args))))


def packet():
    schema=dict(type="object", additionalProperties=False, required=["query"],
                properties=dict(query=dict(type="string")))
    tools=[dict(type="function", name="search_studio", description="Search shared information.",
                parameters=schema, strict=True)]
    return dict(type="session.start",session=dict(model=client_live.MODEL,store=False,
        speech_eagerness="low",instructions="Speak to the current meeting.",input=[],
        audio=dict(output=dict(voice="marin"),format=dict(type="audio/pcm",rate=24000)),
        delegation=dict(type="responses",acknowledgement_delay_ms=600,responses=dict(
            model="untrusted-model",instructions="Use the shared room context.",
            parallel_tool_calls=False,reasoning=dict(effort="low"),tools=tools))))


class Recall(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch("socket.getaddrinfo",side_effect=AssertionError("Offline only.")))
        self.enterContext(patch.dict(os.environ,MEET_FIXTURE_KEY=SECRET,
            AGENT_MODEL_POOLS=json.dumps({"meet-fixture":dict(provider="openai",keys=["MEET_FIXTURE_KEY"])})))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"worker","Meet agent")
        self.key=self.agent.remember(NOTE)
        self.agent.memory(enabled=True,profile="Private profile",core=[self.key])
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=ROUTE,private=True,
                key_env=agent_model_pool.reference("meet-fixture"),provider_managed=True,
                input_rate=2,output_rate=4,efforts=["low"])
        cfg=NS(live_route=ROUTE,voice=True,origin="")
        self.grant=agent_live.Grant(SECRET,"test-chat","","meet","fixture",self.agent,self.agent,cfg,{})
        self.enterContext(patch.object(agent_live.Grant,"current",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"observer_current",return_value=True))
        self.proofs=[]
        self.cut=False
        self.retire=False
        def proof(shared,native):
            self.assertEqual((shared,native),({},[]))
            self.proofs.append((shared,native))
            if self.cut:
                raise ValueError("Synthetic withdrawn visit.")
            if self.retire:
                self.agent.memory(enabled=False)
            return {},set()
        self.enterContext(patch.object(agent_live.Grant,"source_snapshot",side_effect=proof))
        self.enterContext(patch.object(agent_live.Grant,"native_reader",return_value=None))
        self.enterContext(patch.object(agent_live.Grant,"confirm",return_value=True))
        self.enterContext(patch.object(agent_live.Grant,"dispatch",return_value=None))
        self.enterContext(patch.object(agent_live.Grant,"settle"))
        self.enterContext(patch.object(agent_live.Grant,"begin_observer"))
        self.enterContext(patch.object(agent_live.Grant,"end_observer"))

    def test_meet_offer_uses_existing_private_grant_but_opening_stays_empty(self):
        config,names=agent_live_sdk._profile(self.grant,packet(),True)
        self.assertEqual(set(names),{"search_studio","local_recall"})
        self.assertEqual(config["input"],[])
        self.assertNotIn(NOTE,str(config))
        self.assertNotIn("Private profile",str(config))
        self.assertIn("shared Meet conversation",config["delegation"]["responses"]["instructions"])
        self.assertEqual(self.grant.live_context(),"")
        self.agent.memory(enabled=False)
        config,names=agent_live_sdk._profile(self.grant,packet(),True)
        self.assertEqual(names,{"search_studio"})
        self.assertNotIn("local_recall",str(config))
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,ROUTE)
        self.assertFalse(self.grant.local_recall_allowed())

    def exercise(self):
        provider,room=[],[]
        async def run():
            inbound,outbound=asyncio.Queue(),asyncio.Queue()
            inbound.put_nowait(packet())
            # The ordinary Meet tool follows the private one, in the same call.
            outbound.put_nowait(tool("local_recall","private-note",dict(query=QUERY,cursor="",open=[])))
            outbound.put_nowait(tool("search_studio","room-search",dict(query=ROOM_QUERY)))
            terminal=NS(type="session.closed",reason="remote_hangup",session=NS(id="fixture"),
                        usage=NS(seconds=3))
            class Socket:
                async def recv(self):
                    return NS(type="session.started",session=NS(id="fixture",model=client_live.MODEL))
                async def __aiter__(self):
                    while True:
                        yield await outbound.get()
                async def send(self,command):
                    provider.append(command)
                    if command["type"]=="response.create" and any(
                            c.get("item",{}).get("call_id")=="room-search" for c in provider):
                        outbound.put_nowait(terminal)
                    elif command["type"]=="session.close":
                        outbound.put_nowait(terminal)
            @asynccontextmanager
            async def connect(key):
                self.assertEqual(key,SECRET)
                yield Socket()
            async def send(event):
                room.append(event)
                if event.get("event",{}).get("type")=="response.output_item.done":
                    self.assertEqual(event["event"]["item"]["call_id"],"room-search")
                    inbound.put_nowait(dict(type="response.item.create",item=dict(
                        type="function_call_output",call_id="room-search",output="Shared plan receipt.")))
                    inbound.put_nowait(dict(type="response.create"))
            with patch.object(client_live,"meeting_sdk",connect):
                await asyncio.wait_for(agent_live_sdk.run(self.grant,inbound.get,send),5)
        asyncio.run(run())
        self.assertEqual(provider[0]["type"],"session.start")
        self.assertEqual(provider[0]["session"]["input"],[])
        self.assertNotIn(NOTE,str(provider[0]))
        self.assertNotIn(NOTE,str(room))
        self.assertNotIn(QUERY,str(room))
        self.assertNotIn("private-note",str(room))
        self.assertNotIn(SECRET,str(room))
        self.assertFalse(any(event["type"]=="error" for event in room),room)
        self.assertEqual([event["event"]["item"] for event in room if "event" in event],
            [dict(type="function_call",name="search_studio",call_id="room-search",
                  arguments=json.dumps(dict(query=ROOM_QUERY)))])
        self.assertEqual([event["type"] for event in room],
            ["session.started","response.event","session.closed"])
        self.assertEqual([event["type"] for event in provider if event.get("item",{}).get("call_id")=="room-search"],
            ["response.item.create"])
        private=[event["item"]["output"] for event in provider if event.get("item",{}).get("call_id")=="private-note"]
        self.assertEqual(sum(event["type"]=="response.create" for event in provider),1+len(private))
        return private

    def test_meet_transport_cannot_submit_a_private_local_recall_result(self):
        sent=[]
        async def send(event):
            sent.append(event)
        async def run():
            relay=agent_live_sdk._Relay(self.grant,NS(send=send),None,{"local_recall"},"fixture")
            relay.pending["private-note"]="local_recall"
            async def receive():
                return dict(type="response.item.create",item=dict(type="function_call_output",
                    call_id="private-note",output="Not an actor-local result."))
            with self.assertRaises(ValueError):
                await relay.incoming(receive)
            self.assertEqual(relay.pending,{"private-note":"local_recall"})
            self.assertEqual(relay.ready,set())
        asyncio.run(run())
        self.assertEqual(sent,[])

    def test_explicit_local_recall_only_reaches_own_model_and_meet_tool_stays_remote(self):
        (result,)=self.exercise()
        self.assertEqual(self.proofs,[({},[])])
        self.assertIn(NOTE,result)
        self.assertIn(self.key,result)
        self.assertNotIn(SECRET,result)

    def test_renderer_meet_note_is_rechecked_on_each_reasoning_request(self):
        from collections import deque
        from dataclasses import replace
        from studio import agent_anam

        proofs,room=[],[]
        self.grant=replace(self.grant,_record={"member":"fixture-member"})
        expected={"ticket":"fixture","observer":True,"sources":{"events":[],"authored":[],"native":[]}}
        def snapshot(agent,action,data,transport):
            # Run the real source receipt parser over a synthetic signed
            # transport response. No local IDs, text or query cross the wire.
            self.assertIs(agent,self.agent)
            self.assertEqual(action,"voice")
            self.assertEqual(data,expected)
            proofs.append(data)
            return dict(state="placed",member="fixture-member",result=dict(
                state="open",seconds=0,final=False,authorized=not self.cut,
                sources={"events":{},"authored":{},"native":[]}))

        async def run():
            continued=asyncio.Event()
            request=tool("local_recall","private-note",dict(query=QUERY,cursor="",open=[]))
            request.origin_turn=1

            class Renderer(agent_anam.Conversation):
                # Exercise the actual renderer tool delivery, continuation
                # and private-tool admission methods without its network SDK.
                def __init__(self):
                    self.calls={"private-note":(1,request.event["item"])}
                    self.private_tools=set()
                    self.turn=1
                    self.closing=False
                    self.speaker=None
                    self.history=deque(maxlen=96)
                    self.continue_turn=None
                    self.private_input_context=None

                def answer(self):
                    continued.set()

                async def __aiter__(self):
                    yield request
                    await asyncio.wait_for(continued.wait(),3)
                    check_context=self.private_input_context
                    # Follow the same fresh request boundary that the actual
                    # renderer uses before it calls Responses. The result
                    # body remains in its private history, not in relay pins.
                    self_check=await asyncio.to_thread(check_context,"",self.private_tools)
                    self_outer.assertEqual(self_check[:2],("",{"private-note"}))
                    self_outer.assertEqual(self_check[2](),("",{"private-note"}))
                    self_outer.assertEqual(self.private_tools,{"private-note"})
                    self_outer.assertIn(NOTE,str(self.history))
                    self_outer.assertNotIn(NOTE,str(relay.recall_results))
                    self_outer.assertEqual(proofs,[expected]*2)
                    # Same local ID with changed body is not the admitted
                    # source; exact pins prevent reusing the old result.
                    with self_outer.agent.store(write=True) as db:
                        db.execute("UPDATE memories SET text=? WHERE id=?",
                                   ("Changed Cedar record.",self_outer.key))
                    self_outer.assertEqual((await asyncio.to_thread(check_context,"",self.private_tools))[2](),("",set()))
                    self_outer.assertEqual(proofs,[expected]*3)
                    with self_outer.agent.store(write=True) as db:
                        db.execute("UPDATE memories SET text=? WHERE id=?",(NOTE,self_outer.key))
                    self_outer.assertEqual((await asyncio.to_thread(check_context,"",self.private_tools))[2](),
                                           ("",{"private-note"}))
                    # Even an unchanged personal note cannot be reused after
                    # the meeting's signed visit is withdrawn.
                    self_outer.cut=True
                    with self_outer.assertRaisesRegex(ValueError,"current call authority"):
                        await asyncio.to_thread(check_context,"",self.private_tools)
                    yield NS(type="session.closed",reason="remote_hangup",session=NS(id="fixture"),
                             usage=NS(seconds=3))

            self_outer=self
            renderer=Renderer()
            async def notice(event):
                room.append(event)
            relay=agent_live_sdk._Relay(self.grant,renderer,notice,{"local_recall"},"fixture")
            renderer.private_input_context=relay.current_renderer_context
            await asyncio.wait_for(relay.outgoing(),5)

        with (patch.object(agent_live.Grant,"source_snapshot",SOURCE_SNAPSHOT),
              patch.object(agent_arrival,"https",return_value=object()),
              patch.object(agent_arrival,"call",side_effect=snapshot)):
            asyncio.run(run())
        self.assertEqual(proofs,[expected]*5)
        self.assertEqual([event["type"] for event in room],["session.closed"])
        for private in (NOTE,QUERY,"private-note",self.key):
            self.assertNotIn(private,str(room))

    def change_after_read(self,mode):
        if mode=="permission":
            self.agent.memory(enabled=False)
        elif mode=="source":
            with self.agent.store(write=True) as db:
                db.execute("UPDATE memories SET text=? WHERE id=?",("Changed Cedar note.",self.key))

    def restore_read(self):
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            db.execute("UPDATE memories SET text=? WHERE id=?",(NOTE,self.key))

    def test_native_recall_rechecks_at_admission_after_executor_return(self):
        original=asyncio.to_thread
        for mode in ("healthy","permission","source"):
            with self.subTest(mode=mode):
                completed=[]
                async def held(fn,*args,**kwargs):
                    result=await original(fn,*args,**kwargs)
                    if getattr(fn,"__func__",None) is agent_live.Grant.current_recall:
                        self.assertIn(NOTE,str(result))
                        completed.append(result)
                        self.change_after_read(mode)
                    return result
                try:
                    with patch.object(asyncio,"to_thread",side_effect=held):
                        private=self.exercise()
                    proof_count=len(self.proofs)
                finally:
                    self.restore_read()
                    self.proofs.clear()
                self.assertEqual(len(completed),1)
                self.assertEqual(proof_count,1) # No repeat signed proof.
                if mode=="healthy":
                    self.assertEqual(len(private),1)
                    self.assertIn(NOTE,private[0])
                else:
                    self.assertEqual(private,[])

    def test_renderer_rechecks_at_request_admission_after_executor_return(self):
        from collections import deque
        from studio import agent_anam
        original=asyncio.to_thread
        for mode in ("healthy","permission","source"):
            with self.subTest(mode=mode):
                requests,completed,proofs=[],[],[]
                def snapshot(shared,native):
                    self.assertEqual((shared,native),([{},{}],[]))
                    proofs.append(shared)
                    return {},set()
                async def run():
                    raw=self.grant.local_recall(json.dumps(dict(query=QUERY,cursor="",open=[])))
                    value=self.grant.current_recall(raw["result"],raw["pins"],raw["shared"])
                    self.assertIn(NOTE,str(value))
                    renderer=object.__new__(agent_anam.Conversation)
                    renderer.calls={"private-note":(1,tool("local_recall","private-note",
                        dict(query=QUERY,cursor="",open=[])).event["item"])}
                    renderer.private_tools=set()
                    renderer.turn=1
                    renderer.closing=False
                    renderer.speaker=None
                    renderer.history=deque([[{"role":"user","content":"Keep this meeting question."}]],maxlen=96)
                    renderer.continue_turn=None
                    renderer.image=None
                    renderer.directed=False
                    renderer.runtime="Synthetic renderer"
                    renderer.config=packet()["session"]
                    renderer.preparing=1
                    class Events:
                        async def __aenter__(self):return self
                        async def __aexit__(self,*args):pass
                        async def __aiter__(self):
                            yield NS(type="response.completed",response=NS(id="fresh",usage=None))
                    async def create(**kwargs):
                        requests.append(kwargs)
                        return Events()
                    async def record(*args,**kwargs):pass
                    renderer.client=NS(responses=NS(create=create))
                    renderer._event=record
                    relay=agent_live_sdk._Relay(self.grant,renderer,None,{"local_recall"},"fixture")
                    renderer.private_input_context=relay.current_renderer_context
                    event=dict(type="response.item.create",item=dict(type="function_call_output",
                        call_id="private-note",output=json.dumps(value)))
                    self.assertIsNot(await renderer.send_current_tool(event),False)
                    relay.remember_recall("private-note",value,raw)
                    self.assertNotIn(NOTE,str(relay.recall_results))
                    async def held(fn,*args,**kwargs):
                        result=await original(fn,*args,**kwargs)
                        if fn==relay.current_renderer_context:
                            self.assertEqual(result[:2],("",{"private-note"}))
                            completed.append(result)
                            self.change_after_read(mode)
                        return result
                    with (patch.object(agent_live.Grant,"source_snapshot",side_effect=snapshot),
                          patch.object(asyncio,"to_thread",side_effect=held)):
                        await renderer._reply(1)
                try:
                    asyncio.run(run())
                finally:
                    self.restore_read()
                    self.proofs.clear()
                self.assertEqual(len(completed),1)
                self.assertEqual(len(proofs),1) # No repeat signed proof.
                self.assertEqual(len(requests),1)
                request=requests[0]
                self.assertIn("Keep this meeting question.",str(request["input"]))
                if mode=="healthy":
                    self.assertIn(NOTE,str(request["input"]))
                else:
                    self.assertNotIn(NOTE,str(request["input"]))
                    self.assertIn("Original private tool result is no longer available.",str(request["input"]))

    def test_signed_visit_revoke_during_recall_never_sends_private_result(self):
        self.cut=True
        self.assertEqual(self.exercise(),[])
        self.assertEqual(self.proofs,[({},[])])

    def test_local_memory_revoked_after_signed_read_withholds_source(self):
        self.retire=True
        (result,)=self.exercise()
        self.assertNotIn(NOTE,result)
        self.assertNotIn(self.key,result)
        self.assertEqual(self.proofs,[({},[])])
