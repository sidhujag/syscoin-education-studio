"""Actual ordinary text and explicit local goal effects share one receipt."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_context, agent_inference, agent_models, agent_recall
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice
from tests.native_work_fixture import NativeMemoryFixture


class WorkEffectContext(TestCase):
    def check_effect(self, *, iterative, function, same=False, long=None):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"agent","Reader")
        agent.memory(enabled=True)
        with agent.store(write=True) as db:
            agent_inference.grant(db, agent.actor, route=practice.ROUTE, payer="own", calls=12, private=True)
        opts=dict(loop=dict(route=practice.ROUTE,effort="low",steps=3,budget_micros=0)) if iterative else {}
        goal=agent.goal("Check platform requirements",**opts)
        argkey,effect,kind=(("question","Which platform has ALDER-4498?","clarification") if function=="request_input"
                            else ("reason","Stop because source FIR-9527 is missing.","declined"))
        if long=="effect":
            effect="ALDER-4498-"+"q"*1000
        spoken=effect if same else ("CEDAR-1704-"+"n"*1000 if long=="private" else
                                    "Private narration about CEDAR-1704.")
        turn=agent_models.NativeTurn(spoken,dict(id="actual-call",name=function,arguments={argkey:effect}))
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(turn,(30,8))) as model:
            result=agent.run(goal=goal,steps=1) if iterative else agent.run(goal=goal,route=practice.ROUTE,decide=True)
            self.assertEqual(result["state"],"help")
            self.assertEqual(result.get("reason",result.get("text")),effect)
            model.assert_called_once()
        cold=Agent(agent.path)
        ident=f"work:{goal}:0"
        with cold.store() as db:
            exact=agent_recall.exact_record(db,ident,cold,current_work=True)
            self.assertEqual(exact["source_kind"],kind)
            for words in {spoken,effect}:
                self.assertEqual(exact["text"].count(words),1)
                if len(words.encode())<=1000:
                    page=agent_recall.page(db,words,agent=cold,current_work=True)
                    self.assertIn(ident,[r["id"] for r in page["items"]])
            recent,omitted=agent_context.recent(db,cold,agent_context.PRIVATE)
            self.assertEqual(omitted,bool(long))
            self.assertEqual(agent_context.recent(db,cold,agent_context.PRIVATE,exclude={ident}),([],False))
            row,=[agent_context.payload(r) for r in recent if r["id"]==ident]
            self.assertEqual(row["text"],"" if long=="effect" else effect)
            self.assertEqual(row.get("own_private_text"),None if same or long=="private" else spoken)
            self.assertEqual(bool(row.get("excerpt")),bool(long))
            self.assertEqual(row["audience"],"agent_private")
        independent=cold.goal("Fresh unrelated investigation")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
                          return_value=practice.response("answer","Checked.")) as model:
            self.assertEqual(cold.run(goal=independent,route=practice.ROUTE,decide=True)["state"],"completed")
            prompt=model.call_args.args[1]
            self.assertEqual(model.call_args.kwargs["instructions"].count(agent_context.HISTORY_HINT),int(bool(long)))
            row,=[r for r in json.loads(prompt)["your_memory"]["recent_observations"] if r["id"]==ident]
            self.assertEqual(row["text"],"" if long=="effect" else effect)
            self.assertEqual(bool(row.get("excerpt")),bool(long))
            for words in {spoken,effect}:
                self.assertEqual(prompt.count(words),0 if len(words.encode())>1000 else 1)
            if not same and long!="private":
                self.assertEqual(row["own_private_text"],spoken)

    def test_ordinary_request_and_prose(self):
        self.check_effect(iterative=False,function="request_input")

    def test_ordinary_stop_and_prose(self):
        self.check_effect(iterative=False,function="stop_goal")

    def test_iterative_request_and_prose(self):
        self.check_effect(iterative=True,function="request_input")

    def test_iterative_stop_and_prose(self):
        self.check_effect(iterative=True,function="stop_goal")

    def test_identical_prose_and_effect_is_not_duplicated(self):
        self.check_effect(iterative=False,function="request_input",same=True)


    def test_ordinary_effect_can_be_unexcerptable_without_hiding_private_text(self):
        self.check_effect(iterative=False,function="request_input",long="effect")

    def test_iterative_effect_can_be_unexcerptable_without_hiding_private_text(self):
        self.check_effect(iterative=True,function="stop_goal",long="effect")

    def test_private_text_can_be_unexcerptable_without_hiding_effect(self):
        self.check_effect(iterative=True,function="request_input",long="private")


class WorkPreviewGaps(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect","socket.getaddrinfo"):
            self.enterContext(patch(target,side_effect=AssertionError("Offline only.")))
        self.agent=Agent.create(Path(self.enterContext(TemporaryDirectory()))/"agent","Reader")
        self.agent.memory(enabled=True)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db,self.agent.actor,route=practice.ROUTE,payer="own",calls=12,private=True)

    def answer(self,words):
        goal=self.agent.goal("Check the delivery date")
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,
                          return_value=practice.response("answer",words)) as model:
            self.assertEqual(self.agent.run(goal=goal,route=practice.ROUTE,decide=True)["state"],"completed")
            model.assert_called_once()
        return goal,model.call_args

    def question(self,*,iterative=False):
        self.note="Private assessment "+"文"*340
        self.effect="Check platform "+"a"*1000+"?"
        turn=agent_models.NativeTurn(self.note,dict(id="request",name="request_input",
                                                    arguments=dict(question=self.effect)))
        opts=dict(loop=dict(route=practice.ROUTE,effort="low",steps=3,budget_micros=0)) if iterative else {}
        goal=self.agent.goal("Check local capacity",**opts)
        with patch.object(agent_models,"complete",new_callable=NativeMemoryFixture,return_value=(turn,(30,8))) as model:
            a=self.agent
            result=a.run(goal=goal,steps=1) if iterative else a.run(goal=goal,route=practice.ROUTE,decide=True)
            self.assertEqual(result["state"],"help")
            model.assert_called_once()
        self.agent=Agent(self.agent.path)
        return f"work:{goal}:0"

    def test_empty_preview_signals_history_without_substituting_the_brief(self):
        ident=self.question()
        with self.agent.store() as db:
            exact=agent_recall.exact_record(db,ident,self.agent,current_work=True)
            self.assertIn(self.note,exact["text"])
            self.assertIn(self.effect,exact["text"])
            self.assertEqual(agent_context.recent(db,self.agent,agent_context.PRIVATE),([],True))
            self.assertEqual(agent_recall.recent_work(db,self.agent,authored=True),[])
        _,request=self.answer("Friday.")
        self.assertIn(agent_context.HISTORY_HINT,str(request))
        for value in (self.note,self.effect,"Check local capacity",ident):
            self.assertNotIn(value,str(request))

    def test_missing_preview_does_not_displace_a_readable_answer(self):
        self.answer("We should check on Friday.")
        self.question(iterative=True)
        with self.agent.store() as db:
            rows,omitted=agent_context.recent(db,self.agent,agent_context.PRIVATE,limit=1)
            self.assertTrue(omitted)
            self.assertEqual([agent_context.payload(r)["text"] for r in rows],["We should check on Friday."])

    def test_excluded_already_covered_and_withdrawn_sources_leave_no_gap(self):
        ident=self.question()
        with self.agent.store(write=True) as db:
            def recent(**kw):
                return agent_context.recent(db,self.agent,agent_context.PRIVATE,**kw)
            self.assertEqual(recent(exclude={ident}),([],False))
            self.assertEqual(recent(prompt_ids={ident}),([],False))
            self.assertEqual(agent_context.recent(db,self.agent,[]),([],False))
            pin=agent_recall.record_pin(db,ident,self.agent)
            self.assertTrue(pin)
            card=dict(origins=dict(local_records={ident:pin}),view=dict(source_id=ident))
            self.assertEqual(recent(reminders=[card]),([],False))
            card["view"]["excerpt"]=True
            self.assertEqual(recent(reminders=[card]),([],True))
            db.execute("UPDATE agent_model_runs SET text='Changed.'")
            self.assertIsNone(agent_context.private_pin(db,self.agent,agent_context.PRIVATE,ident,authored=True))
            self.assertEqual(recent(),([],False))

    def test_work_page_bound_warns_for_uncovered_answers(self):
        for n in range(5):
            self.answer(f"Delivery {n}.")
        with self.agent.store() as db:
            rows,omitted=agent_context.recent(db,self.agent,agent_context.PRIVATE)
            self.assertTrue(omitted)
            self.assertEqual(len(rows),4)
