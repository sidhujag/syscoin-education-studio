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
