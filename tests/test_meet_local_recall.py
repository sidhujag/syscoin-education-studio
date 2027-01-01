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

from studio import agent_arrival, agent_call_memory, agent_context, agent_inference, agent_live, agent_live_sdk, agent_model_pool, client_live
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
        # This recall fixture substitutes the current signed live grant and its
        # dispatch. The file menu queries that same original local ready row.
        def ready_call(db,ticket):
            self.assertEqual(ticket,self.grant.ticket)
            return dict(request="fixture",state="ready",session="")
        self.enterContext(patch.object(agent_live,"_row",side_effect=ready_call))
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
        self.enterContext(patch.object(agent_live.Grant,"dispatch",return_value=("",None)))
        self.enterContext(patch.object(agent_live.Grant,"settle"))
        self.enterContext(patch.object(agent_live.Grant,"begin_observer"))
        self.enterContext(patch.object(agent_live.Grant,"end_observer"))

    def own_private_activity(self):
        return agent_context.activity_change(self.grant.self_status())

    def test_meet_offer_uses_existing_private_grant_but_opening_stays_empty(self):
        from studio import agent_notepad,agent_recall
        config,names=agent_live_sdk._profile(self.grant,packet(),True)
        self.assertEqual(set(names),{"search_studio","local_recall","write_notepad","local_file"})
        tools=config["delegation"]["responses"]["tools"]
        note=next(t for t in tools if t["name"]=="write_notepad")
        with self.agent.store() as db:
            expected,=agent_notepad.contract(db,self.agent.actor)
        self.assertEqual(note,expected)
        recall=next(t for t in tools if t["name"]=="local_recall")
        self.assertEqual(recall["parameters"],agent_recall.SELECTION_SCHEMA)
        self.assertIn(agent_recall.LOOKUP_GUIDE,recall["description"])
        self.assertIn(agent_recall.LOOKUP_GUIDE,agent_recall.READ_GUIDE)
        self.assertEqual(config["input"],[])
        self.assertNotIn(NOTE,str(config))
        self.assertNotIn("Private profile",str(config))
        self.assertIn("shared Meet conversation",config["delegation"]["responses"]["instructions"])
        self.assertEqual(self.grant.live_context(),"")
        self.agent.memory(enabled=False)
        config,names=agent_live_sdk._profile(self.grant,packet(),True)
        self.assertEqual(names,{"search_studio","local_file"})
        self.assertNotIn("local_recall",str(config))
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.revoke(db,self.agent.actor,ROUTE)
        self.assertFalse(self.grant.local_recall_allowed())

    def test_explicit_recall_keeps_corrected_history_out_of_current_context(self):
        from dataclasses import replace
        from studio import agent_messages, agent_recall
        from tests.test_agent_history_corrections import HistoryCorrections

        def current(grant, page):
            return grant.current_recall(page["result"], page["pins"], page["shared"])

        event = HistoryCorrections.event
        scope = ("studio", "reference", "worker")
        dm, room = "dm:worker", "group:5"
        with self.agent.store(write=True) as db:
            agent_arrival.seed(db)
            db.execute("UPDATE arrival_link SET workspace=?,reference=?,member=?,state='placed'", scope)
            agent_messages._store_observations(db, scope, [
                event(1, "message", dm), event(2, "group", room),
                dict(event(3, "progress", dm, reply_to=1), sender="worker", name="Worker")])
        ids = [item["id"] for item in self.agent.observations()["items"]]
        lookup = dict(query="", cursor="", open=ids)
        args = json.dumps(lookup)
        before = self.grant.local_recall(args)
        self.assertEqual(len(current(self.grant, before)["items"]), 3)
        with self.agent.store(write=True) as db:
            agent_messages._store_observations(db, scope, [
                event(4, "message", dm, supersedes=1), event(5, "group", room, supersedes=2)])
            recent, _ = agent_context.recent(db, self.agent, ("studio_chat",))
            self.assertEqual({row["source_id"] for row in recent}, {4, 5})
            expected = agent_recall.model_page(db, self.agent, lookup)
        self.assertFalse(current(self.grant, before)["items"])
        rows = expected["items"]
        self.assertCountEqual([r["audience"] for r in rows if r.get("superseded")], ["direct", "group"])
        self.assertEqual([r["superseded_sources"] for r in rows if "superseded_sources" in r], [[1]])
        grants = self.grant, replace(self.grant, context="private")
        pages = [(grant, grant.local_recall(args)) for grant in grants]
        for grant, page in pages:
            with self.subTest(context=grant.context):
                self.assertEqual(current(grant, page), expected)
                reply = next(row for row in rows if "superseded_sources" in row)
                wrong = dict(page, result=dict(expected, items=[dict(reply, superseded_sources=[2])]))
                self.assertFalse(current(grant, wrong)["items"])
        self.agent.consume_observations([ids[0]], retain=False)
        for grant, page in pages:
            self.assertEqual(current(grant, page)["items"], rows[1:])

    def test_same_second_work_result_follows_the_checkpoint_it_resolves(self):
        from dataclasses import replace
        from studio import agent_local, agent_models, agent_recall
        self.enterContext(patch.object(agent_local, "now", return_value=1_800_000_000))
        route = "llama:local-native"
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=route, private=True, calls=4)
        loop = dict(route=route, effort="low", steps=4, budget_micros=0)
        self.agent.prefer(route)
        self.agent.continuation(loop)
        goal = self.agent.goal("Compare the two readings.")
        pause = agent_models.NativeTurn("The second reading is still missing.",
            dict(id="pause", name="work_tool", arguments=dict(choice="pause", text="Check later.", next="keep")))
        answer = agent_models.NativeTurn("Both readings now confirm 33.")
        with patch.object(agent_models, "complete", side_effect=[(pause,(30,8)), (answer,(30,8))]):
            self.assertEqual(self.agent.run(goal=goal, steps=1)["state"], "ready")
            current = Agent(self.agent.path)
            self.assertEqual(current.run(goal=goal, steps=1)["state"], "completed")
        earlier = agent_recall.work_observation_id(goal, 0)
        with current.store() as db:
            recent, omitted = agent_context.recent(db, current, ("work",), limit=1)
            self.assertTrue(omitted)
            with self.subTest(view="one slot"):
                self.assertEqual([item["id"] for item in recent], [goal])
        for mode in ("meet", "private"):
            with self.subTest(view=mode):
                pins = agent_call_memory.ContextPins()
                replace(self.grant, context=mode).live_context(seen=pins)
                self.assertEqual([item["id"] for item in pins.bodies], [earlier, goal])
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Checked."),(30,8))) as model:
            next_goal = current.goal("Review the notes.")
            self.assertEqual(current.run(goal=next_goal, steps=1)["state"], "completed")
        text = json.loads(model.call_args.args[1])["your_memory"]["recent_observations"]
        with self.subTest(view="text"):
            self.assertEqual([item["id"] for item in text], [earlier, goal])

    def test_empty_filtered_window_warns_once_without_inventing_a_source(self):
        from dataclasses import replace
        from tests.anam_local import MEDIA
        async def check(renderer):
            grant=replace(self.grant,_media_json=json.dumps(MEDIA)) if renderer else self.grant
            frames=[]
            async def send(frame):
                self.assertEqual(frame["type"],"session.thinking.append")
                frames.append(frame["content"])
            live=NS(send=send)
            relay=agent_live_sdk._Relay(grant,live,None,{"local_recall"},"fixture")
            for gap,expected in ((False,0),(True,1),(True,1),(False,1),(True,2)):
                with patch.object(agent_context,"recent",return_value=([],gap)):
                    await relay.refresh_context()
                    if renderer:
                        _,_,admit=live.private_input_context("",set())
                        self.assertEqual(admit()[0].count(agent_context.HISTORY_HINT),int(gap))
                        self.assertFalse(frames)
                    else:
                        self.assertEqual("".join(frames).count(agent_context.HISTORY_HINT),expected)
                self.assertFalse(relay.context_seen)
            if renderer:
                self.agent.memory(enabled=False)
                self.assertNotIn(agent_context.HISTORY_HINT,admit()[0])
        for renderer in (False,True):
            with self.subTest(renderer=renderer):
                asyncio.run(check(renderer))

    def test_meet_without_memory_refreshes_own_current_work(self):
        import time
        self.agent.memory(enabled=False)
        _,names=agent_live_sdk._profile(self.grant,packet(),True)
        self.assertNotIn("local_recall",names)
        frames=[]
        async def run():
            changed=asyncio.Event()
            async def send(event):
                frames.append(event)
                changed.set()
            relay=agent_live_sdk._Relay(self.grant,NS(send=send),None,names,"fixture")
            await relay._refresh_self()
            first=len(frames)
            task=asyncio.create_task(relay.authorized())
            async def expect_status(expected,prior):
                try:
                    async with asyncio.timeout(3):
                        while len("".join(item["content"] for item in frames[prior:]).encode())<len(expected.encode()):
                            changed.clear()
                            await changed.wait()
                except TimeoutError:
                    self.fail("Current own activity did not refresh without private memory.")
                actual=frames[prior:]
                self.assertTrue(actual)
                self.assertEqual({item["type"] for item in actual},{"session.thinking.append"})
                self.assertTrue(all(0<len(item["content"].encode())<=client_live.HINT_BYTES for item in actual))
                self.assertEqual("".join(item["content"] for item in actual),expected)
                return len(frames)
            try:
                goal=self.agent.goal("Finish the separate current workshop task.")
                with self.agent.store(write=True) as db:
                    db.execute("UPDATE goals SET lease='other-process',deadline=? WHERE id=?",
                               (int(time.time())+300,goal))
                working=self.grant.self_status()
                self.assertIn('"status":"working"',working)
                self.assertIn("Finish the separate current workshop task.",working)
                second=await expect_status(working,first)
                with self.agent.store(write=True) as db:
                    db.execute("UPDATE goals SET state='completed',lease='',deadline=0 WHERE id=?",(goal,))
                idle=self.grant.self_status()
                self.assertIn('"status":"idle"',idle)
                self.assertNotIn("Finish the separate current workshop task.",idle)
                await expect_status(idle,second)
            finally:
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)
        asyncio.run(run())
        self.assertNotIn(NOTE,str(frames))
        self.assertFalse(self.proofs)
        self.grant.observer_current.assert_not_called()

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

    def test_queued_core_working_pad_rechecks_current_selection(self):
        from dataclasses import replace
        from studio import agent_notepad
        original="Fictional AmberPad selected working note."
        changed="Fictional CopperPad changed working note."
        for context in ("private","meet"):
            for case in ("same-recreated","changed","deleted","selected","withdrawn"):
                with self.subTest(context=context,case=case):
                    with self.agent.store(write=True) as db:
                        agent_notepad.write(db,self.agent.actor,dict(text=""),now=100)
                        agent_notepad.write(db,self.agent.actor,dict(text=original),now=101)
                    self.agent.memory(core=[self.key,agent_notepad.ID])
                    grant=replace(self.grant,context=context)
                    relay=agent_live_sdk._Relay(grant,NS(),None,set(),"fixture")
                    text,_,admit=relay._renderer_context("AmberPad",set())
                    self.assertIn(original,text)
                    if case in ("same-recreated","changed","deleted"):
                        with self.agent.store(write=True) as db:
                            if case=="changed":
                                agent_notepad.write(db,self.agent.actor,dict(text=changed),now=102)
                            else:
                                agent_notepad.write(db,self.agent.actor,dict(text=""),now=102)
                                if case=="same-recreated":
                                    agent_notepad.write(db,self.agent.actor,dict(text=original),now=103)
                    elif case=="withdrawn":
                        self.agent.memory(core=[self.key])
                    fresh,_,_=relay._renderer_context("AmberPad",set())
                    late,_=admit()
                    self.assertEqual(original in fresh,case=="selected")
                    self.assertEqual(original in late,case=="selected")
                    if case=="changed":
                        self.assertIn(changed,fresh)
                        self.assertNotIn(changed,late)
                    if case=="same-recreated":
                        # Explicit current local recall may still select the
                        # new body even though it is no longer a core card.
                        recalled=grant.local_recall(json.dumps(dict(query="",cursor="",open=[agent_notepad.ID])))
                        self.assertIn(original,str(recalled["result"]))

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
                    outputs={row["call_id"]:row["output"] for group in self.history for row in group
                             if row.get("type")=="function_call_output" and row["call_id"] in self.private_tools}
                    self_check=await asyncio.to_thread(check_context,"",self.private_tools,outputs=outputs)
                    self_outer.assertEqual(self_check[:2],(self_outer.own_private_activity(),{"private-note"}))
                    self_outer.assertEqual(self_check[2](),(self_outer.own_private_activity(),{"private-note"}))
                    self_outer.assertEqual(self.private_tools,{"private-note"})
                    self_outer.assertIn(NOTE,str(self.history))
                    self_outer.assertNotIn(NOTE,str(relay.recall_results))
                    self_outer.assertEqual(proofs,[expected]*2)
                    # Same local ID with changed body is not the admitted
                    # source; exact pins prevent reusing the old result.
                    with self_outer.agent.store(write=True) as db:
                        db.execute("UPDATE memories SET text=? WHERE id=?",
                                   ("Changed Cedar record.",self_outer.key))
                    self_outer.assertEqual((await asyncio.to_thread(check_context,"",self.private_tools,outputs=outputs))[2](),(self_outer.own_private_activity(),set()))
                    self_outer.assertEqual(proofs,[expected]*3)
                    with self_outer.agent.store(write=True) as db:
                        db.execute("UPDATE memories SET text=? WHERE id=?",(NOTE,self_outer.key))
                    self_outer.assertEqual((await asyncio.to_thread(check_context,"",self.private_tools,outputs=outputs))[2](),
                                           (self_outer.own_private_activity(),{"private-note"}))
                    # Even an unchanged personal note cannot be reused after
                    # the meeting's signed visit is withdrawn.
                    self_outer.cut=True
                    with self_outer.assertRaisesRegex(ValueError,"current call authority"):
                        await asyncio.to_thread(check_context,"",self.private_tools,outputs=outputs)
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
                    self.assertEqual(len(private),1)
                    self.assertEqual(json.loads(private[0]),{"error":agent_call_memory.RECALL_UNAVAILABLE})
                    self.assertNotIn(NOTE,private[0])
                    self.assertNotIn(self.key,private[0])

    def test_renderer_rechecks_at_request_admission_after_executor_return(self):
        from collections import deque
        from studio import agent_anam
        original=asyncio.to_thread
        for mode in ("healthy","permission","source"):
            with self.subTest(mode=mode):
                requests,completed,proofs=[],[],[]
                def snapshot(shared,native):
                    self.assertEqual((shared,native),({},[]))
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
                            self.assertEqual(result[:2],(self.own_private_activity(),{"private-note"}))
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

    def test_renderer_admission_uses_one_coherent_local_snapshot(self):
        from collections import deque
        from concurrent.futures import ThreadPoolExecutor
        from contextlib import closing
        import sqlite3
        from studio import agent_anam

        # WAL allows an independent writer to commit between two reads of a
        # still-open reader snapshot. Ordinary rollback journal would simply
        # delay the writer's commit; either mode must produce one coherent read.
        with closing(sqlite3.connect(self.agent.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode=WAL").fetchone()[0],"wal")
        second_text="Second independent Indigo note."
        second=self.agent.remember(second_text)
        original=agent_live.Grant.recall_current
        original_thread=asyncio.to_thread
        requests,proofs,final_reads=[],[],[]
        mode="healthy"
        final=False
        switched=False

        def replace_notes(a,b):
            with self.agent.store(write=True) as db:
                db.execute("UPDATE memories SET text=? WHERE id=?",(a,self.key))
                db.execute("UPDATE memories SET text=? WHERE id=?",(b,second))

        def snapshot(shared,native):
            self.assertEqual((shared,native),({},[]))
            proofs.append(shared)
            return {},set()

        async def run():
            renderer=object.__new__(agent_anam.Conversation)
            renderer.calls={}
            renderer.private_tools=set()
            renderer.turn=1
            renderer.closing=False
            renderer.speaker=None
            renderer.history=deque([[{"role":"user","content":"Keep the meeting question."}]],maxlen=96)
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

            for call,key in (("a-first",self.key),("b-second",second)):
                args=dict(query="",cursor="",open=[key])
                raw=self.grant.local_recall(json.dumps(args))
                value=self.grant.current_recall(raw["result"],raw["pins"],raw["shared"])
                self.assertEqual([item["id"] for item in value["items"]],[key])
                renderer.calls[call]=(1,tool("local_recall",call,args).event["item"])
                event=dict(type="response.item.create",item=dict(type="function_call_output",
                    call_id=call,output=json.dumps(value)))
                self.assertIsNot(await renderer.send_current_tool(event),False)
                relay.remember_recall(call,value,raw)

            async def held(fn,*args,**kwargs):
                nonlocal final
                result=await original_thread(fn,*args,**kwargs)
                if fn==relay.current_renderer_context and mode=="switch":
                    self.assertEqual(result[:2],(self.own_private_activity(),{"a-first","b-second"}))
                    # First final check must see A-current/B-replaced.
                    replace_notes(NOTE,"Changed Indigo note.")
                    final=True
                return result

            def observed(grant,value,pins,visible,**kwargs):
                nonlocal switched
                result=original(grant,value,pins,visible,**kwargs)
                if final:
                    key=value["items"][0]["id"]
                    final_reads.append((key,result==value,kwargs.get("db")))
                    if key==self.key and not switched:
                        switched=True
                        # Commit the exact opposite current view atomically,
                        # *after* the first actual group check has returned.
                        with ThreadPoolExecutor(max_workers=1) as writer:
                            writer.submit(replace_notes,"Changed Cedar note.",second_text).result(timeout=3)
                return result

            nonlocal mode,final
            with (patch.object(agent_live.Grant,"source_snapshot",side_effect=snapshot),
                  patch.object(agent_live.Grant,"recall_current",observed),
                  patch.object(asyncio,"to_thread",side_effect=held)):
                await renderer._reply(1)
                mode="switch"
                await renderer._reply(1)
                final=False
                mode="restored"
                replace_notes(NOTE,second_text)
                await renderer._reply(1)

        asyncio.run(run())
        self.assertTrue(switched)
        self.assertEqual(len(proofs),3) # One signed proof per fresh request.
        self.assertEqual(len(requests),3)
        healthy,changed,recovered=(str(request["input"]) for request in requests)
        self.assertIn(NOTE,healthy)
        self.assertIn(second_text,healthy)
        self.assertIn(NOTE,changed)
        self.assertNotIn(second_text,changed)
        self.assertIn("Original private tool result is no longer available.",changed)
        self.assertIn(NOTE,recovered)
        self.assertIn(second_text,recovered)
        self.assertEqual([(key,ok) for key,ok,_ in final_reads],[(self.key,True),(second,False)])
        self.assertIsNotNone(final_reads[0][2])
        self.assertIs(final_reads[0][2],final_reads[1][2])

    def test_notepad_pages_must_come_from_one_edit(self):
        from studio import agent_notepad as pad

        body="界"*4000
        def save(text):
            with self.agent.store(write=True) as db:
                pad.write(db,self.agent.actor,dict(text=text),now=100)
        def read(cursor=""):
            return self.grant.local_recall(json.dumps(dict(query="",cursor=cursor,open=[pad.ID])))["result"]
        with self.agent.store(write=True) as db:
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                VALUES(?,'call','live','private',100,'completed')""",(self.agent.actor,))
        self.enterContext(patch.object(agent_live,"_row",return_value=dict(request="call",state="open",session="fixture")))
        save(body)
        first=read()
        save("Temporary")
        save(body)
        read(first["cursor"])
        self.assertIn("error",self.grant.local_notepad("stale",'{"text":"Stale replacement"}')["result"])
        fresh=read()
        last=read(fresh["cursor"])
        self.assertEqual(fresh["items"][0]["text"]+last["items"][0]["text"],body)
        self.assertTrue(self.grant.local_notepad("replace",'{"text":"New decision"}')["result"]["updated"])

    def test_notepad_edit_waits_for_the_delivered_last_page(self):
        from studio import agent_notepad as pad

        body="界"*4000
        with self.agent.store(write=True) as db:
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                VALUES(?,'call','live','private',100,'completed')""",(self.agent.actor,))
            pad.write(db,self.agent.actor,dict(text=body),now=100)
        self.enterContext(patch.object(agent_live,"_row",return_value=dict(request="call",state="open",session="fixture")))
        outputs,discarded={},[]
        case=self

        async def run():
            advance=asyncio.Event()
            class Socket:
                def tool_current(self,call,**kw):
                    # The second page is withdrawn after its local and signed checks.
                    return not (call=="discard" and len(case.proofs)==2)
                def discard_tool(self,call,**kw):
                    discarded.append(call)
                    advance.set()
                async def __aiter__(self):
                    for call in ("first","partial","discard","stale","last","replace"):
                        if call in ("first","discard","last"):
                            cursor="" if call=="first" else outputs["first"]["cursor"]
                            yield tool("local_recall",call,dict(query="",cursor=cursor,open=[pad.ID]))
                        else:
                            yield tool(pad.NAME,call,dict(text="Deliberate replacement"))
                        await advance.wait()
                        advance.clear()
                        if call in ("partial","stale"):
                            case.assertIn("error",outputs[call],call)
                    yield NS(type="session.closed",reason="remote_hangup",session=NS(id="fixture"),usage=NS(seconds=3))
                async def send(self,event):
                    if item:=event.get("item"):
                        outputs[item["call_id"]]=json.loads(item["output"])
                    elif event["type"]=="response.create":
                        advance.set()
            async def notice(event):
                self.assertEqual(event["type"],"session.closed")
            relay=agent_live_sdk._Relay(self.grant,Socket(),notice,{"local_recall",pad.NAME},"fixture")
            await asyncio.wait_for(relay.outgoing(),5)

        asyncio.run(run())
        self.assertEqual(discarded,["discard"])
        self.assertNotIn("discard",outputs)
        self.assertEqual("".join(outputs[k]["items"][0]["text"] for k in ("first","last")),body)
        self.assertEqual(outputs["replace"],dict(id=pad.ID,updated=True))
        with self.agent.store() as db:
            saved=db.execute("SELECT text FROM memories WHERE id=?",(pad.ID,)).fetchone()[0]
        self.assertEqual(saved,"Deliberate replacement")

    def test_voice_revoked_after_read_discards_without_completion(self):
        sent,room,completed=[],[],[]
        cut=False
        original=asyncio.to_thread

        async def held(fn,*args,**kwargs):
            nonlocal cut
            result=await original(fn,*args,**kwargs)
            if getattr(fn,"__func__",None) is agent_live.Grant.current_recall:
                self.assertIn(NOTE,str(result))
                completed.append(result)
                cut=True
            return result

        async def run():
            discarded=asyncio.Event()
            class Socket:
                def discard_tool(self,call):
                    self_outer.assertEqual(call,"private-note")
                    discarded.set()
                async def __aiter__(self):
                    yield tool("local_recall","private-note",dict(query=QUERY,cursor="",open=[]))
                    await asyncio.wait_for(discarded.wait(),3)
                    yield NS(type="session.closed",reason="remote_hangup",session=NS(id="fixture"),
                             usage=NS(seconds=3))
                async def send(self,event):
                    sent.append(event)
            self_outer=self
            async def notice(event):
                room.append(event)
            relay=agent_live_sdk._Relay(self.grant,Socket(),notice,{"local_recall"},"fixture")
            with (patch.object(agent_live.Grant,"current",side_effect=lambda db=None,**kw:not cut),
                  patch.object(asyncio,"to_thread",side_effect=held)):
                await asyncio.wait_for(relay.outgoing(),5)
        asyncio.run(run())
        self.assertEqual(len(completed),1)
        self.assertEqual(self.proofs,[({},[])])
        self.assertEqual(sent,[])
        self.assertEqual([event["type"] for event in room],["session.closed"])

    def test_renderer_initial_local_recall_denial_completes_current_turn(self):
        from collections import deque
        from studio import agent_anam
        original=asyncio.to_thread
        for mode in ("healthy","permission","source"):
            with self.subTest(mode=mode):
                requests,proofs,room,completed=[],[],[],[]
                def snapshot(shared,native):
                    self.assertEqual(native,[])
                    self.assertEqual(shared,{})
                    proofs.append(shared)
                    return {},set()
                async def run():
                    continued=asyncio.Event()
                    request=tool("local_recall","private-note",dict(query=QUERY,cursor="",open=[]))
                    request.origin_turn=1

                    class Events:
                        async def __aenter__(self):return self
                        async def __aexit__(self,*args):pass
                        async def __aiter__(self):
                            yield NS(type="response.completed",response=NS(id="fresh",usage=None))
                    async def create(**kwargs):
                        requests.append(kwargs)
                        return Events()

                    class Renderer(agent_anam.Conversation):
                        def __init__(self):
                            self.calls={"private-note":(1,request.event["item"])}
                            self.private_tools=set()
                            self.turn=1
                            self.closing=False
                            self.speaker=None
                            self.history=deque(maxlen=96)
                            self.continue_turn=None
                            self.directed=False
                            self.image=None
                            self.runtime="Synthetic renderer"
                            self.config=packet()["session"]
                            self.preparing=1
                            self.client=NS(responses=NS(create=create))
                            self.next_reply=None
                        async def _event(self,*args,**kwargs):pass
                        def answer(self):
                            self_outer.assertIsNone(self.next_reply)
                            # Actual Conversation.send handles response.create,
                            # invoking one new real _reply on this same turn.
                            self.next_reply=asyncio.create_task(self._reply(self.turn))
                            continued.set()
                        async def __aiter__(self):
                            yield request
                            await asyncio.wait_for(continued.wait(),3)
                            await self.next_reply
                            yield NS(type="session.closed",reason="remote_hangup",session=NS(id="fixture"),
                                     usage=NS(seconds=3))

                    self_outer=self
                    renderer=Renderer()
                    async def notice(event):
                        room.append(event)
                    relay=agent_live_sdk._Relay(self.grant,renderer,notice,{"local_recall"},"fixture")
                    renderer.private_input_context=relay.current_renderer_context
                    async def held(fn,*args,**kwargs):
                        result=await original(fn,*args,**kwargs)
                        if getattr(fn,"__func__",None) is agent_live.Grant.current_recall:
                            self.assertIn(NOTE,str(result))
                            completed.append(result)
                            self.change_after_read(mode)
                        return result
                    with (patch.object(agent_live.Grant,"source_snapshot",side_effect=snapshot),
                          patch.object(asyncio,"to_thread",side_effect=held)):
                        await asyncio.wait_for(relay.outgoing(),5)
                    self.assertEqual(renderer.private_tools,{"private-note"} if mode=="healthy" else set())
                    self.assertEqual(set(relay.recall_results),{"private-note"} if mode=="healthy" else set())
                    self.assertEqual(relay.recalled,mode=="healthy")
                try:
                    asyncio.run(run())
                finally:
                    self.restore_read()
                self.assertEqual(len(completed),1)
                self.assertEqual(len(requests),1)
                self.assertEqual(proofs,[{},{}] if mode=="healthy" else [{}])
                self.assertEqual([event["type"] for event in room],["session.closed"])
                outputs=[row["output"] for row in requests[0]["input"] if row.get("type")=="function_call_output"]
                self.assertEqual(len(outputs),1)
                if mode=="healthy":
                    self.assertIn(NOTE,outputs[0])
                else:
                    self.assertEqual(json.loads(outputs[0]),{"error":agent_call_memory.RECALL_UNAVAILABLE})
                    self.assertNotIn(NOTE,outputs[0])
                    self.assertNotIn(self.key,outputs[0])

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
