"""Private authored work and reflections join the next eligible actor-local turn."""
import asyncio
from dataclasses import replace
import json
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_call_memory, agent_context, agent_inference, agent_live_sdk, agent_memory
from studio import agent_models, agent_observation_turn as attention, agent_recall, agent_store
from studio.agent import Agent
from tests import test_meet_local_recall as meet
from tests.anam_local import MEDIA
from tests.borrowed_fixture import setup_fixture
from tests.test_agent_personal_reflections import LLAMA, lesson
from tests.native_work_fixture import NativeMemoryFixture


ANSWER="The northern tray has sprouted."
THOUGHT="I check for a second leaf before transplanting."
BRIEF="Private nursery worksheet."


class PrivateTurn(TestCase):
    def seed(self,agent,route=LLAMA):
        self.agent=agent
        response=dict(text=ANSWER,reflection=lesson("Seedlings",THOUGHT))
        self.model=self.enterContext(patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
            return_value=(agent_store.encode(response),(30,8))))
        self.goal=agent.goal("Survey the nursery.",text=BRIEF)
        result=agent.run(goal=self.goal,route=route)
        self.assertEqual(result["text"],ANSWER)
        self.model.assert_called_once()
        with agent.store() as db:
            (row,pin),=agent_recall.recent_work(db,agent,authored=True)
            self.assertEqual((row["id"],pin),(self.goal,agent_recall.record_pin(db,self.goal,agent)))
            card,=agent_memory.recent_reflections(db)
            self.assertEqual(card["scope"],"personal")
            self.memo=card["view"]["source_id"]
            self.assertTrue(agent_recall.record_pin(db,self.memo,agent))

    def check_private(self,rows):
        private=[r for r in rows if r["source"] in ("work","reflection")]
        self.assertCountEqual([(r["id"],r["source"],r["audience"]) for r in private],
            [(self.goal,"work","agent_private"),(self.memo,"reflection","agent_private")])
        by_id={row["id"]:row for row in private}
        self.assertEqual(by_id[self.goal]["text"],ANSWER)
        self.assertIn(THOUGHT,str(by_id[self.memo]))
        self.assertNotIn(BRIEF,str(private))


class Standalone(PrivateTurn):
    def setUp(self):
        # No placement, shared messages, peer work or owner conversation.
        f=setup_fixture(self,meet.Recall())
        f.agent.memory(enabled=True,core=[])
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=LLAMA,private=True,calls=4,payer="own")
        self.seed(f.agent)
        self.grant=f.grant
        self.recent=self.enterContext(patch.object(agent_context,"recent",wraps=agent_context.recent))

    def text_turn(self,subject,*,enabled=True):
        fresh=Agent(self.agent.path)
        answer="Ready."
        reply=dict(text=answer,reflection=lesson("",""))
        self.model.return_value=(agent_store.encode(reply) if enabled else answer,(24,4))
        result=fresh.run(goal=fresh.goal(subject,text="Ordinary request."),route=LLAMA)
        self.assertEqual(result["text"],answer)
        self.assertEqual(self.model.call_count,2)
        return self.model.call_args.args[1]

    def test_next_unrelated_text_turn_reuses_private_experience(self):
        prompt=self.text_turn("Plan a ferry crossing.")
        self.recent.assert_called()
        self.check_private(json.loads(prompt)["your_memory"].get("recent_observations",[]))

    def test_existing_reminder_is_not_repeated_in_recent_context(self):
        prompt=self.text_turn("Seedlings")
        memory=json.loads(prompt)["your_memory"]
        self.assertEqual([r["source_id"] for r in memory["reminders"]],[self.memo])
        self.assertIn(self.memo,self.recent.call_args.kwargs["prompt_ids"])
        self.assertEqual(prompt.count(THOUGHT),1)
        self.assertEqual([r["id"] for r in memory.get("recent_observations",[])],[self.goal])

    async def voice(self,renderer):
        grant=self.grant
        if renderer:
            grant=replace(grant,context="private",_media_json=json.dumps(MEDIA))
            self.assertTrue(grant.local_recall_allowed())
            names={"local_recall"}
        else:
            opening,names=agent_live_sdk._profile(grant,meet.packet(),True)
            self.assertEqual(opening["input"],[])
            self.assertIn("local_recall",names)
        frames=[]
        async def append(frame):
            self.assertEqual(frame["type"],"session.thinking.append")
            frames.append(frame["content"])
        async def publish(event):
            self.fail("A private observation reached the room.")
        live=SimpleNamespace(send=append)
        relay=agent_live_sdk._Relay(grant,live,publish,names,"fixture")
        await relay.prime_context()
        await relay._opening_context
        if renderer:
            self.assertFalse(frames)
            _,_,admit=live.private_input_context("",set())
            text,tools=admit()
            self.assertFalse(tools)
        else:
            text="".join(frames)
        self.recent.assert_called()
        self.model.assert_called_once()
        self.check_private(json.loads(text[text.index("[{"):]) if text else [])

    def test_current_spoken_question_selects_the_same_private_reminder_as_text(self):
        grant=replace(self.grant,context="private",_media_json=json.dumps(MEDIA))
        live=SimpleNamespace()
        relay=agent_live_sdk._Relay(grant,live,None,{"local_recall"},"fixture")
        asyncio.run(relay.refresh_context())
        ask=live.private_input_context
        ordinary=ask("",set())[0]
        self.assertEqual(ordinary.count(THOUGHT),1)
        with self.agent.store() as db:
            expected=agent_memory.conversation(db,dict(message="Seedlings"),0)
        self.assertEqual(expected.cards[0]["view"]["source_id"],self.memo)
        initial,_,admit=ask("Seedlings",set())
        self.assertIn(('"source_id":"'+self.memo+'"'),initial)
        self.assertEqual(initial.count(THOUGHT),1)
        self.assertEqual(initial,admit()[0])
        self.assertEqual(ask("Ferry timetables",set())[0],ordinary)
        self.model.assert_called_once()
        self.agent.memory(enabled=False)
        # Current authorized activity is independent of the memory opt-out.
        # All recalled work and reflection must still retire from this turn.
        status=agent_context.activity_change(grant.self_status())
        self.assertEqual(admit(),(status,set()))
        self.assertNotIn(ANSWER,status)
        self.assertNotIn(THOUGHT,status)
        self.assertNotIn(THOUGHT,ask("Seedlings",set())[0])

    def test_query_before_first_refresh_needs_no_new_turn_or_publication(self):
        grant=replace(self.grant,_media_json=json.dumps(MEDIA))
        def publish(*args):
            self.fail("A question or reminder reached the room.")
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(),publish,{"local_recall"},"fixture")
        value,allowed,admit=relay.current_renderer_context("Seedlings",set())
        self.assertIn(THOUGHT,value)
        self.assertFalse(allowed)
        self.assertEqual(value,admit()[0])
        self.model.assert_called_once()

    def test_fresh_meet_input(self):
        asyncio.run(self.voice(False))

    def test_fresh_private_renderer_admission(self):
        asyncio.run(self.voice(True))

    def test_disabled_memory_does_not_select_or_offer_private_history(self):
        self.agent.memory(enabled=False)
        _,names=agent_live_sdk._profile(self.grant,meet.packet(),True)
        self.assertNotIn("local_recall",names)
        self.assertEqual(self.grant.live_context(),"")
        prompt=self.text_turn("Seedlings",enabled=False)
        self.recent.assert_not_called()
        for value in ("your_memory",ANSWER,THOUGHT,self.goal,self.memo):
            self.assertNotIn(value,prompt)


class SpokenTurn(PrivateTurn):
    def opening(self,grant,context):
        grant=replace(grant,context=context,_media_json=json.dumps(MEDIA))
        relay=agent_live_sdk._Relay(grant,SimpleNamespace(),None,{"local_recall"},"fixture")
        asyncio.run(relay.refresh_context())
        return relay

    def test_first_commit_reaches_next_question_without_a_poll(self):
        f=setup_fixture(self,meet.Recall())
        f.agent.memory(enabled=True,core=[])
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=LLAMA,private=True,calls=4,payer="own")
        relays=[self.opening(f.grant,kind) for kind in ("private","meet")]
        for relay in relays:
            self.assertEqual(relay.renderer_context[0],"")
        self.seed(Agent(f.agent.path))
        pending=[]
        with patch.object(type(f.grant),"live_context",side_effect=AssertionError("Extra event sweep")):
            for relay in relays:
                with self.subTest(kind=relay.grant.context):
                    view,_,admit=relay.current_renderer_context("Anything new?",set())
                    self.assertEqual(view.count(ANSWER),1)
                    self.assertEqual(view.count(THOUGHT),1)
                    self.assertNotIn(BRIEF,view)
                    self.assertEqual(admit(),(view,set()))
                    self.assertEqual(relay.renderer_context[0],"")
                    pending.append(admit)
            self.agent.memory(enabled=False)
            for admit in pending:
                current,_=admit()
                self.assertNotIn(ANSWER,current)
                self.assertNotIn(THOUGHT,current)
        self.model.assert_called_once()

    def test_new_call_input_shares_one_proof_with_existing_signed_sources(self):
        from studio import agent_arrival,agent_messages
        from tests.test_agent_practice_history_provenance import seed_messages
        from tests.received_speech_fixture import received,SPEECH
        f=setup_fixture(self,meet.Recall())
        first,second=seed_messages(f.agent)
        with (patch.object(agent_arrival,"https",return_value=object()),
              patch.object(agent_messages,"catch_up",return_value="caught_up") as poll,
              patch.object(type(f.grant),"source_snapshot",side_effect=lambda pins,checks:(pins,set())) as proof):
            relay=self.opening(f.grant,"meet")
            self.assertIn(first,relay.renderer_context[0])
            self.assertIn(second,relay.renderer_context[0])
            key=received(Agent(f.agent.path))
            poll.reset_mock()
            proof.reset_mock()
            proof.side_effect=lambda pins,checks:({second:pins[second]},set())
            view,_,admit=relay.current_renderer_context("Is there an update?",set())
            self.assertEqual(view.count(SPEECH),1)
            self.assertNotIn(first,view)
            self.assertIn(second,view)
            f.agent.consume_observations([key],retain=False)
            final,_=admit()
            self.assertNotIn(SPEECH,final)
            self.assertIn(second,final)
            proof.assert_called_once()
            self.assertEqual(set(proof.call_args.args[0]),{first,second})
            poll.assert_not_called()

    def test_failed_check_stops_pending_response_before_the_loop_resumes(self):
        from threading import Event
        from studio import agent_arrival,agent_messages
        from tests.test_agent_practice_history_provenance import seed_messages
        f=setup_fixture(self,meet.Recall())
        seed_messages(f.agent)

        async def busy(relay,admit):
            checked,release=Event(),Event()
            read=agent_call_memory.live_context
            def hold(*args):
                view=read(*args)
                checked.set()
                self.assertTrue(release.wait(4))
                return view
            with patch.object(agent_call_memory,"live_context",new=hold):
                task=asyncio.create_task(relay.refresh_context())
                try:
                    self.assertTrue(await asyncio.to_thread(checked.wait,2))
                    with self.assertRaisesRegex(ValueError,"current call authority"):
                        admit()
                finally:
                    release.set()
                    await task

        with (patch.object(agent_arrival,"https",return_value=object()),
              patch.object(agent_messages,"catch_up",return_value="caught_up"),
              patch.object(type(f.grant),"source_snapshot") as proof):
            for kind in ("private","meet"):
                for outcome in (ValueError,TimeoutError):
                    for sweep in (True,False):
                        with self.subTest(kind=kind,outcome=outcome,sweep=sweep):
                            proof.side_effect=lambda pins,checks:(pins,set())
                            relay=self.opening(f.grant,kind)
                            _,_,admit=relay.current_renderer_context("",set())
                            proof.side_effect=outcome
                            if sweep:
                                asyncio.run(busy(relay,admit))
                            else:
                                with self.assertRaises(outcome):
                                    relay.current_renderer_context("",set())
                                with self.assertRaisesRegex(ValueError,"current call authority"):
                                    admit()

    def test_newer_proof_retires_only_the_checked_source_for_a_pending_turn(self):
        from itertools import product
        from studio import agent_arrival,agent_messages
        from tests.test_agent_practice_history_provenance import seed_messages
        from tests.received_speech_fixture import received,SPEECH
        f=setup_fixture(self,meet.Recall())
        first,second=seed_messages(f.agent)
        allow=lambda pins,checks:(pins,set())
        with (patch.object(agent_arrival,"https",return_value=object()),
              patch.object(agent_messages,"catch_up",return_value="caught_up") as poll,
              patch.object(type(f.grant),"source_snapshot",side_effect=allow) as proof):
            relays=[self.opening(f.grant,kind) for kind in ("private","meet")]
            received(Agent(f.agent.path))
            for relay in relays:
                for change,sweep in product(("omitted","corrected"),(True,False)):
                    with self.subTest(kind=relay.grant.context,change=change,sweep=sweep):
                        view,_,admit=relay.current_renderer_context("Anything new?",set())
                        self.assertIn(first,view)
                        self.assertIn(second,view)
                        self.assertIn(SPEECH,view)
                        proof.side_effect=lambda pins,checks:(
                            {second:pins[second],**({first:"revised"} if change=="corrected" else {})},set())
                        if sweep:
                            asyncio.run(relay.refresh_context())
                        else:
                            relay.current_renderer_context("",set())
                        # A later approval permits fresh turns, never a stale selection.
                        proof.side_effect=allow
                        asyncio.run(relay.refresh_context())
                        proof.reset_mock()
                        poll.reset_mock()
                        final,_=admit()
                        self.assertNotIn(first,final)
                        self.assertIn(second,final)
                        self.assertIn(SPEECH,final)
                        proof.assert_not_called()
                        poll.assert_not_called()
                        _,_,new=relay.current_renderer_context("Again?",set())
                        self.assertIn(first,new()[0])
                        proof.assert_called_once()

    def test_next_question_reselects_after_temporary_shared_snapshot_loss(self):
        from studio import agent_arrival, agent_messages
        from tests.test_agent_practice_history_provenance import seed_messages
        from tests.received_speech_fixture import received, SPEECH

        f=setup_fixture(self,meet.Recall())
        first,second=seed_messages(f.agent)
        with (patch.object(agent_arrival,"https",return_value=object()),
              patch.object(agent_messages,"catch_up",return_value="caught_up") as poll,
              patch.object(type(f.grant),"source_snapshot",side_effect=lambda pins,checks:(pins,set())) as proof):
            relays=[self.opening(f.grant,kind) for kind in ("private","meet")]
            proof.side_effect=OSError("Temporary source snapshot loss.")
            for relay in relays:
                self.assertIn(first,relay.renderer_context[0])
                asyncio.run(relay.refresh_context())
                self.assertFalse(relay.renderer_context[0])
            received(Agent(f.agent.path))
            poll.reset_mock()
            for relay in relays:
                proof.reset_mock()
                proof.side_effect=lambda pins,checks:({second:pins[second]},set())
                view,_,admit=relay.current_renderer_context("Anything new?",set())
                self.assertEqual(admit(),(view,set()))
                self.assertEqual(view.count(SPEECH),1)
                self.assertIn(second,view)
                self.assertNotIn(first,view)
                proof.assert_called_once()
            # Losing both shared rows must not skip the visit check on recovery.
            f.agent.consume_observations([first,second],retain=False)
            for relay in relays:
                proof.reset_mock()
                proof.side_effect=ValueError("Visit ended.")
                with self.assertRaises(ValueError):
                    relay.current_renderer_context("Anything new?",set())
                proof.assert_called_once_with({},[])
            poll.assert_not_called()

    def test_discarding_every_source_does_not_settle_an_interrupted_read(self):
        from studio import agent_arrival,agent_messages
        from tests.test_agent_practice_history_provenance import seed_messages

        f=setup_fixture(self,meet.Recall())
        first,second=seed_messages(f.agent)
        f.agent.memory(profile="",core=[])
        with (patch.object(agent_arrival,"https",return_value=object()),
              patch.object(agent_messages,"catch_up",return_value="caught_up") as poll,
              patch.object(type(f.grant),"source_snapshot",side_effect=lambda pins,checks:(pins,set())) as proof):
            relays=[self.opening(f.grant,kind) for kind in ("private","meet")]
            proof.side_effect=OSError("Temporary source snapshot loss.")
            for relay in relays:
                self.assertIn(first,relay.renderer_context[0])
                for _ in range(2):
                    asyncio.run(relay.refresh_context())
            f.agent.consume_observations([first,second],retain=False)
            poll.reset_mock()
            for relay in relays:
                with self.subTest(kind=relay.grant.context):
                    proof.reset_mock()
                    proof.side_effect=ValueError("Visit ended.")
                    with self.assertRaises(ValueError):
                        relay.current_renderer_context("Anything new?",set())
                    proof.assert_called_once_with({},[])
            poll.assert_not_called()

    def test_rejected_background_proof_does_not_authorize_reselection(self):
        from studio import agent_arrival,agent_messages
        from tests.test_agent_practice_history_provenance import seed_messages
        from tests.received_speech_fixture import received,SPEECH

        f=setup_fixture(self,meet.Recall())
        first,second=seed_messages(f.agent)
        with (patch.object(agent_arrival,"https",return_value=object()),
              patch.object(agent_messages,"catch_up",return_value="caught_up"),
              patch.object(type(f.grant),"source_snapshot",side_effect=lambda pins,checks:(pins,set())) as proof):
            relay=self.opening(f.grant,"private")
            self.assertIn(first,relay.renderer_context[0])
            proof.side_effect=agent_arrival.ResponseRejected("Visit rejected.")
            asyncio.run(relay.refresh_context())
            received(Agent(f.agent.path))
            proof.reset_mock()
            with self.assertRaisesRegex(ValueError,"current call authority"):
                relay.current_renderer_context("Anything new?",set())
            self.assertFalse(relay.renderer_context[0])
            proof.assert_not_called()
            # A successful new sweep reopens the visit on current sources only.
            proof.side_effect=lambda pins,checks:({second:pins[second]},set())
            asyncio.run(relay.refresh_context())
            view,_,admit=relay.current_renderer_context("Anything new?",set())
            self.assertEqual(admit(),(view,set()))
            self.assertIn(second,view)
            self.assertNotIn(first,view)
            self.assertIn(SPEECH,view)

    def test_either_visit_read_can_recover_or_stop_a_prepared_turn(self):
        f=setup_fixture(self,meet.Recall())
        f.agent.memory(enabled=True,core=[])
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=LLAMA,private=True,calls=4,payer="own")
        relays=[self.opening(f.grant,kind) for kind in ("private","meet")]
        empty=[relay.current_renderer_context("",set())[2] for relay in relays]
        self.seed(Agent(f.agent.path))
        for relay,admit_empty in zip(relays,empty):
            for before in ([],[True]):
                with self.subTest(kind=relay.grant.context,check=1+len(before)):
                    with patch.object(type(f.grant),"observer_current",side_effect=[*before,OSError()]):
                        asyncio.run(relay.refresh_context())
                    self.assertFalse(relay.renderer_context[0])
                    with patch.object(type(f.grant),"source_snapshot",return_value=({},set())) as proof:
                        view,_,admit=relay.current_renderer_context("Anything new?",set())
                        self.assertEqual(view.count(ANSWER),1)
                        self.assertEqual(admit(),(view,set()))
                        proof.assert_called_once_with({},[])
                        _,_,pending=relay.current_renderer_context("Anything new?",set())
                    with patch.object(type(f.grant),"observer_current",side_effect=[*before,False]):
                        asyncio.run(relay.refresh_context())
                    for prepare in (admit_empty,pending,lambda:relay.current_renderer_context("Again?",set())):
                        with self.assertRaisesRegex(ValueError,"current call authority"):
                            prepare()
                    asyncio.run(relay.refresh_context())
                    self.assertIn(ANSWER,relay.renderer_context[0])

    def test_tool_visit_refusal_stops_prepared_and_new_responses(self):
        f=setup_fixture(self,meet.Recall())
        f.agent.memory(enabled=True,profile="",core=[])
        for kind in ("private","meet"):
            for tool in ("local_file","local_recall","write_notepad","schedule_reminder","recall result"):
                with self.subTest(kind=kind,tool=tool):
                    relay=self.opening(f.grant,kind)
                    grant=relay.grant
                    _,_,pending=relay.current_renderer_context("",set())
                    with (patch.object(type(grant),"observer_current",return_value=False),
                          patch.object(type(grant),"source_snapshot",side_effect=ValueError("Visit ended"))):
                        if tool=="recall result":
                            self.assertIsNone(grant.current_recall({}, {}, {}))
                        else:
                            self.assertIsNone(grant.live_tool(tool,"blocked","{}"))
                        for attempt in (pending,lambda:relay.current_renderer_context("",set())):
                            with self.assertRaisesRegex(ValueError,"current call authority"):
                                attempt()
                    asyncio.run(relay.refresh_context())
                    with self.assertRaisesRegex(ValueError,"current call authority"):
                        pending()
                    # A local tool error under an approved visit leaves speech available.
                    self.assertIsNotNone(grant.live_tool("local_recall","malformed","{}"))
                    _,_,fresh=relay.current_renderer_context("",set())
                    self.assertEqual(fresh()[1],set())

    def test_later_visit_approval_cannot_admit_a_waiting_local_write(self):
        from studio import agent_live,agent_reminders
        f=setup_fixture(self,meet.Recall())
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=LLAMA,private=True,calls=4,payer="own")
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                VALUES(?,'voice','live','private',0,'unknown')""",(f.agent.actor,))
        f.agent.continuation(dict(route=LLAMA,effort="low",steps=3,budget_micros=0))
        with f.agent.store() as db:
            grant=replace(f.grant,_reminder_generation=agent_reminders.approval(db,f.agent.actor)[0],
                          _reminder_tools=agent_reminders.contract(db,f.agent.actor,0))
        self.enterContext(patch.object(agent_live,"_row",return_value=dict(
            state="open",session="session",request="voice")))
        tools={"write_notepad":dict(text="Read the report."),
               "local_file":dict(action="create",id="",sha256="",offset=0,name="report.txt",text="Report"),
               "schedule_reminder":dict(after_seconds=60,reason="Check the report.")}

        def renew():
            relay._check_visit(lambda:False)
            relay._check_visit(lambda:True)
        def approved():
            if stage=="observer":
                renew()
            return True
        store=Agent.store
        def acquire(actor,write=False):
            if write:
                self.assertEqual(stage,"writer")
                renew()
            return store(actor,write=write)

        # A tool may already have left the queue when a context refresh runs.
        # Starting its first local read must not adopt the replacement visit.
        async def queued(relay,name,args):
            relay.names.add(name)
            relay.live.send=self.fail
            async def stream():
                yield meet.tool(name,"paused",args)
            start=relay._begin_tool
            def taken(*args):
                accepted=start(*args)
                self.assertTrue(accepted)
                renew()
                return accepted
            with patch.object(relay,"_begin_tool",side_effect=taken) as started:
                await relay._read(stream(),None)
                started.assert_called_once()

        for kind in ("private","meet"):
            for name,args in tools.items():
                with self.subTest(kind=kind,name=name,stage="queued"):
                    relay=self.opening(grant,kind)
                    asyncio.run(queued(relay,name,args))
        for kind in ("private","meet"):
            relay=self.opening(grant,kind)
            for name,args in tools.items():
                for stage in ("observer","writer"):
                    with (self.subTest(kind=kind,name=name,stage=stage),
                          patch.object(type(grant),"observer_current",side_effect=approved) as proof,
                          patch.object(Agent,"store",new=acquire)):
                        self.assertIsNone(relay.grant.live_tool(name,"waiting",json.dumps(args)))
                        proof.assert_called_once_with()
        with Agent(f.agent.path).store() as db:
            self.assertFalse(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id='voice'").fetchone()[0])
            self.assertFalse(agent_reminders.pending(db))
        for name,args in tools.items():
            self.assertNotIn("error",relay.grant.live_tool(name,"fresh-"+name,json.dumps(args))["result"])

    def test_returned_tool_and_continuation_belong_to_the_original_visit(self):
        f=setup_fixture(self,meet.Recall())
        events=["response.item.create","response.create"]
        async def exercise(relay,stage,answer):
            sent=[]
            async def send(event):
                sent.append(event)
            async def tool(call):
                yield meet.tool("local_recall",call,dict(query="",cursor="",open=[f.key]))
            relay.live.send=send
            deliver=relay._send_tool
            async def delayed(send,event,call,**kwargs):
                if event["type"]==events[stage]:
                    # A separate context check finishes while this result
                    # or its continuation is waiting for the event loop.
                    with patch.object(type(f.grant),"observer_current",side_effect=[answer,True]):
                        await relay.refresh_context()
                    await relay.refresh_context()
                return await deliver(send,event,call,**kwargs)

            with patch.object(relay,"_send_tool",new=delayed):
                await relay._read(tool("prior"),None)
            self.assertEqual([event["type"] for event in sent],events if answer is True else events[:stage])
            sent.clear()
            await relay._read(tool("fresh"),None)
            self.assertEqual([event["type"] for event in sent],events)
            self.assertIn(meet.NOTE,sent[0]["item"]["output"])

        for kind in ("private","meet"):
            for stage in range(2):
                for answer in (True,False,OSError("No current visit proof")):
                    with self.subTest(kind=kind,stage=stage,answer=answer):
                        asyncio.run(exercise(self.opening(f.grant,kind),stage,answer))

    def test_started_tool_keeps_original_reservation_after_reapproval(self):
        from studio import agent_live
        f=setup_fixture(self,meet.Recall())
        f.agent.memory(enabled=True)
        with f.agent.store(write=True) as db:
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,kind,scope,started,state)
                VALUES(?,'voice','live','private',0,'unknown')""",(f.agent.actor,))
        self.enterContext(patch.object(agent_live,"_row",return_value=dict(
            state="open",session="session",request="voice")))
        tools={"write_notepad":dict(text="Read the report."),
               "local_file":dict(action="create",id="",sha256="",offset=0,name="report.txt",text="Report")}
        original=agent_live._tool_visit
        for kind in ("private","meet"):
            relay=self.opening(f.grant,kind)
            for name,args in tools.items():
                for stage in ("worker","observer"):
                    with self.subTest(kind=kind,name=name,stage=stage):
                        key="waiting-"+name+"-"+stage
                        reservation=agent_live_sdk._Reservation(None,relay._visit_check)
                        relay.seen[key]=reservation
                        relay.pending[key]=name
                        def renew():
                            self.assertTrue(relay.seen[key].started)
                            relay._check_visit(lambda:False)
                            relay._check_visit(lambda:True)
                        def old_worker():
                            if stage=="worker":
                                renew()
                            return relay.grant.live_tool(name,key,json.dumps(args))
                        def visit(*args,**kwargs):
                            if stage=="observer":
                                renew()
                            return original(*args,**kwargs)
                        with (patch.object(type(f.grant),"observer_current",return_value=True) as proof,
                              patch.object(agent_live,"_tool_visit",side_effect=visit)):
                            self.assertIsNone(relay._run_current(key,reservation,old_worker))
                            proof.assert_not_called()
                        self.assertFalse(relay._can_deliver(key))
        with Agent(f.agent.path).store() as db:
            self.assertFalse(db.execute("SELECT proposed FROM agent_model_runs WHERE request_id='voice'").fetchone()[0])
            self.assertIsNone(db.execute("SELECT text FROM memories WHERE id='working-notepad'").fetchone())
        self.assertEqual(f.agent.file("list")["files"],[])

    def test_retired_read_leaves_one_slot_for_next_visit(self):
        from studio import agent_studio_turn as studio
        f=setup_fixture(self,meet.Recall())
        for kind in ("private","meet"):
            for stage in ("started","observing"):
                with self.subTest(kind=kind,stage=stage):
                    grant=replace(f.grant,context=kind,_media_json=json.dumps(MEDIA))
                    def renew():
                        relay._check_visit(lambda:False)
                        relay._check_visit(lambda:True)
                    def observe():
                        if stage=="observing" and "fresh" not in relay.seen:
                            renew()
                        return True
                    reader=studio.NativeReader(f.agent,None,dict(steps=3),current=lambda db:True,
                        observer=observe,snapshot=grant.source_snapshot,ticket=grant.ticket)
                    relay=agent_live_sdk._Relay(grant,SimpleNamespace(),None,{"studio_native"},"fixture",native=reader)
                    def read(call):
                        entry=agent_live_sdk._Reservation(None,relay._visit_check)
                        relay.seen[call]=entry
                        relay.pending[call]="studio_native"
                        def choose():
                            self.assertTrue(relay.seen[call].started)
                            if stage=="started" and call=="pending":
                                renew()
                            return reader.choose("catalog",call)
                        return relay._run_current(call,entry,choose)
                    with (patch.object(reader,"_menu",return_value={"catalog":dict(studio="catalog")}),
                          patch("studio.agent_apps.Client") as client,
                          patch.object(studio,"recheck")):
                        fetch=client.return_value.catalog
                        fetch.return_value={"items":[]}
                        read("pending")
                        fetch.assert_not_called()
                        self.assertEqual(reader.records,[])
                        self.assertEqual(read("fresh")["state"],"read")
                        fetch.assert_called_once()
                        self.assertEqual([r["call_id"] for r in reader.records],["fresh"])

    def test_native_observer_and_snapshot_refusals_stop_pending_speech(self):
        from studio.agent_studio_turn import NativeReader
        f=setup_fixture(self,meet.Recall())
        for kind in ("private","meet"):
            for snapshot in (False,True):
                with self.subTest(kind=kind,snapshot=snapshot):
                    grant=replace(f.grant,context=kind,_media_json=json.dumps(MEDIA))
                    with (patch.object(type(grant),"observer_current",return_value=False),
                          patch.object(type(grant),"source_snapshot",side_effect=ValueError("Visit ended"))):
                        reader=NativeReader(f.agent,None,dict(steps=3),current=grant.current,
                            observer=grant.observer_current,snapshot=grant.source_snapshot,ticket=grant.ticket)
                        relay=agent_live_sdk._Relay(grant,SimpleNamespace(),None,{"studio_native"},"fixture",native=reader)
                        _,_,pending=relay.current_renderer_context("",set())
                        if snapshot:
                            with self.assertRaisesRegex(ValueError,"Visit ended"):
                                reader.current_results({"read"})
                        else:
                            with patch.object(reader,"_menu",return_value={"catalog":dict(studio="catalog")}):
                                self.assertIsNone(reader.choose("catalog","read"))
                        with self.assertRaisesRegex(ValueError,"current call authority"):
                            pending()

    def test_pause_during_status_formatting_stops_prepared_response(self):
        f=setup_fixture(self,meet.Recall())
        f.agent.memory(enabled=True,profile="",core=[])
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=LLAMA,private=True,calls=4,payer="own")
        relays=[self.opening(f.grant,kind) for kind in ("private","meet")]
        format_status=agent_context.activity_change
        def pause(status):
            current.return_value=False
            return format_status(status)
        for populated in (False,True):
            if populated:
                self.seed(Agent(f.agent.path))
            for relay in relays:
                with self.subTest(kind=relay.grant.context,populated=populated):
                    view,_,admit=relay.current_renderer_context("Anything new?" if populated else "",set())
                    self.assertEqual(ANSWER in view,populated)
                    with (patch.object(type(f.grant),"current",return_value=True) as current,
                          patch.object(agent_context,"activity_change",side_effect=pause),
                          self.assertRaisesRegex(ValueError,"current call authority")):
                        admit()
                    self.assertFalse(current.return_value)

    def test_pending_empty_turn_needs_current_visit_proof_after_timeout(self):
        f=setup_fixture(self,meet.Recall())
        f.agent.memory(enabled=True,profile="",core=[])
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=LLAMA,private=True,calls=4,payer="own")
        for kind in ("private","meet"):
            with self.subTest(kind=kind), patch.object(type(f.grant),"source_snapshot",return_value=({},set())) as proof:
                relay=self.opening(f.grant,kind)
                _,_,empty=relay.current_renderer_context("",set())
                _,_,waiting=relay.current_renderer_context("",set())
                with patch.object(type(f.grant),"observer_current",side_effect=OSError()):
                    asyncio.run(relay.refresh_context())
                    with self.assertRaisesRegex(ValueError,"current call authority"):
                        empty()
                    proof.assert_not_called()
                    _,_,proved=relay.current_renderer_context("",set())
                    self.assertEqual(proved()[1],set())
                    _,_,stale=relay.current_renderer_context("",set())
                    asyncio.run(relay.refresh_context())
                    with self.assertRaisesRegex(ValueError,"current call authority"):
                        stale()
                self.assertEqual(proof.call_count,2)
                proof.reset_mock()
                asyncio.run(relay.refresh_context())
                self.assertEqual(waiting()[1],set())
                proof.assert_not_called()

    def test_skipping_recall_does_not_approve_a_refused_visit(self):
        f=setup_fixture(self,meet.Recall())
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=LLAMA,private=True,calls=4,payer="own")
        for kind in ("private","meet"):
            with self.subTest(kind=kind), patch.object(type(f.grant),"observer_current",return_value=True) as observer:
                f.agent.memory(enabled=True,core=[])
                relay=self.opening(f.grant,kind)
                _,_,pending=relay.current_renderer_context("",set())
                observer.return_value=False
                asyncio.run(relay.refresh_context())
                # A timeout is not a newer approval, even for an empty turn.
                with patch.object(type(f.grant),"observer_current",side_effect=OSError()):
                    asyncio.run(relay.refresh_context())
                with self.assertRaisesRegex(ValueError,"current call authority"):
                    pending()
                # An already queued refresh now has no local sources to read.
                f.agent.memory(enabled=False)
                observer.reset_mock()
                for _ in range(2):
                    asyncio.run(relay.refresh_context())
                observer.assert_not_called()
                self.assertFalse(relay.renderer_context[0])
                for prepare in (pending,lambda:relay.current_renderer_context("Again?",set())):
                    with self.assertRaisesRegex(ValueError,"current call authority"):
                        prepare()
                # A fresh signed watchdog approval works with recall still off.
                observer.return_value=True
                async def approve():
                    wake=asyncio.Event()
                    task=asyncio.create_task(relay._remote_authority(asyncio.get_running_loop().time()+5,wake))
                    try:
                        await asyncio.wait_for(wake.wait(),1)
                        await relay.refresh_context()
                    finally:
                        task.cancel()
                        await asyncio.gather(task,return_exceptions=True)
                asyncio.run(approve())
                observer.assert_called_once_with()
                with patch.object(type(f.grant),"source_snapshot") as proof:
                    view,_,admit=relay.current_renderer_context("Again?",set())
                    self.assertEqual(view,"")
                    self.assertEqual(admit()[1],set())
                    proof.assert_not_called()

    def test_refusal_retires_inflight_approval_and_prepared_turn(self):
        from threading import Event
        from studio import agent_stream
        f=setup_fixture(self,meet.Recall())
        with f.agent.store(write=True) as db:
            agent_inference.grant(db,f.agent.actor,route=LLAMA,private=True,calls=4,payer="own")

        async def overlap(relay):
            loop=asyncio.get_running_loop()
            ready,wake,hint=asyncio.Event(),asyncio.Event(),asyncio.Event()
            release=Event()
            _,_,old=relay.current_renderer_context("",set())
            def approved():
                loop.call_soon_threadsafe(ready.set)
                self.assertTrue(release.wait(3))
                return True
            with (patch.object(agent_stream,"context_changed",return_value=hint),
                  patch.object(type(f.grant),"observer_current",side_effect=approved) as watchdog):
                task=asyncio.create_task(relay._remote_authority(loop.time()+5,wake))
                try:
                    await asyncio.wait_for(ready.wait(),2)
                    current=relay._current
                    def recheck():
                        # The refusal already applies while the local check runs.
                        self.assertIs(relay._visit,False)
                        return current()
                    with (patch.object(type(f.grant),"observer_current",return_value=False),
                          patch.object(relay,"_current",new=recheck)):
                        await relay.refresh_context()
                    f.agent.memory(enabled=False)
                    release.set()
                    await asyncio.wait_for(wake.wait(),2)
                    wake.clear()
                    await relay.refresh_context()
                    with self.assertRaisesRegex(ValueError,"current call authority"):
                        relay.current_renderer_context("Again?",set())
                    # Only a check begun after refusal can admit a new turn.
                    hint.set()
                    await asyncio.wait_for(wake.wait(),2)
                    await relay.refresh_context()
                    self.assertEqual(watchdog.call_count,2)
                    _,_,new=relay.current_renderer_context("Again?",set())
                    self.assertEqual(new()[1],set())
                    with self.assertRaisesRegex(ValueError,"current call authority"):
                        old()
                finally:
                    release.set()
                    task.cancel()
                    await asyncio.gather(task,return_exceptions=True)
        for kind in ("private","meet"):
            with self.subTest(kind=kind):
                f.agent.memory(enabled=True,core=[])
                asyncio.run(overlap(self.opening(f.grant,kind)))


class MixedSources(PrivateTurn):
    def test_private_sources_share_the_bounded_window_with_each_observation_source(self):
        from tests import test_agent_unified_experience as experience
        f=setup_fixture(self,experience.UnifiedExperience())
        self.seed(f.agent,experience.ROUTE)
        f.seed_callback()
        f.seed_mail(second_message=False)
        call,sid=f.seed_call()
        call.settle({"seconds":3},final=True)
        call.end_observer(sid,closed=True)
        meeting=f.live.reserve("Meet")
        meeting.dispatch()
        sid="fresh-private-meeting"
        meeting.settle({"session_id":sid},final=False)
        meeting.remember_captions(sid,[dict(type="session.input_transcript.delta",
            event_id="meeting",start_ms=1,end_ms=20,delta="The next review is Friday.")])
        meeting.settle({"seconds":2},final=True)
        room=f.owner("create_group",title="Workshop",members=["coordinator"])["group_id"]
        for n in range(13):
            f.owner("group_message",group_id=room,revision=1,body=f"Agenda change {n}.")
        f.catch()
        with f.agent.store() as db:
            _,approved=agent_call_memory.natural_authority(db,f.agent,experience.ROUTE)
            self.assertEqual(agent_context.recent(db,f.agent,[]),([],False))
            rows,omitted=agent_context.recent(db,f.agent,approved)
            self.assertTrue(omitted)
            self.assertEqual(len(rows),12)
            self.assertEqual({r["source"] for r in rows},{*attention.SOURCES,"work","reflection"})
            self.check_private([agent_context.payload(item) for item in rows])
        self.model.assert_called_once()
