"""Explicit native lessons use their own actual step, not a terminal work gate."""
from tests.provide_fixture import current_question
import json
from dataclasses import replace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_memory, agent_recall, agent_reflection, agent_local
from studio.agent import Agent
from studio.agent_connector import Binding
from tests import test_agent_native_ordinary as native

ROUTE,DOUBLE,CASES=native.ROUTE,native.DOUBLE,native.CASES


class NativeSteps(TestCase):
    setUp=native.Ordinary.setUp
    respond=native.Ordinary.respond
    reflection=native.Ordinary.reflection
    def setup_sources(self):
        self.agent.memory(enabled=True)
        self.agent.author(dict(name="double",purpose="Double one digit.",contract=dict(input="integer",output="integer"),
                            source=DOUBLE,tests=CASES),objective="Double the value")
        self.selected=set()
        original_personal,original_recent=agent_memory.personal,agent_reflection._recent
        self.original=(original_personal,original_recent)
        def no_cards(db,key,now):
            frame=original_personal(db,key,now)
            return replace(frame,cards=()) if frame else frame
        def only_selected(*args,**kwargs):
            if result:=original_recent(*args,**kwargs):
                rows,pins,omitted=result
                return tuple(r for r in rows if r['id'] in self.selected),{k:v for k,v in pins.items() if k in self.selected},omitted
        self.enterContext(patch.object(agent_memory,'personal',side_effect=no_cards))
        self.enterContext(patch.object(agent_reflection,'_recent',side_effect=only_selected))

    def lesson(self,functions,topic,text,importance='high'):
        name,args=self.reflection(functions,topic,text)
        args['importance']=importance
        return name,args

    def result(self,text,reflection=None):
        goal=self.agent.goal('Independent calibration source')
        self.respond(lambda payload,functions:(text,self.lesson(functions,*reflection) if reflection else None))
        self.assertEqual(self.agent.run(goal=goal,route=ROUTE,decide=True)['text'],text)
        return goal

    def first_step(self,goal,source,marker,lesson):
        self.selected={source} if source else set()
        def model(payload,functions):
            packet=json.loads(payload['messages'][-1]['content'])
            if source:
                self.assertEqual({r['id'] for r in packet['your_memory']['recent_observations']},{source})
            choice=next(k for k,v in packet['methods'].items() if v['name']=='double')
            return marker,[('work_tool',dict(choice=choice,text='',next='keep')),
                    self.lesson(functions,'Calibration',lesson,'low')]
        self.respond(model)
        self.assertEqual(self.agent.run(goal=goal,steps=1)['state'],'ready')
        self.assertEqual(self.agent.run(goal=goal,steps=1)['state'],'ready')
        return next(r for r in self.agent.reflections() if r['insight']==lesson)

    def finish_step(self,goal,source,marker,lesson):
        self.selected={source} if source else set()
        def model(payload,functions):
            packet=json.loads(payload['messages'][-1]['content'])
            if source:
                self.assertIn(source,{r['id'] for r in packet['your_memory']['recent_observations']})
            self.assertIn(marker,str(packet['observations']))
            return 'Final distinct measurement.',self.lesson(functions,'Calibration',lesson,'low')
        self.respond(model)
        self.assertEqual(self.agent.run(goal=goal,steps=1)['text'],'Final distinct measurement.')
        return next(r for r in self.agent.reflections() if r['insight']==lesson)

    def withdraw(self,goal):
        self.agent._binding=Binding('fictional-offline-workspace',self.agent.actor,self.agent.identity,1)
        op=self.agent.share('result',goal)
        cold=Agent(self.path)
        self.assertFalse(cold.withdraw(op))
        return cold

    def test_later_source_withdrawal_keeps_earlier_independent_native_lesson(self):
        self.setup_sources()
        seed=self.result('Independent second source CEDAR-81272.')
        goal=self.agent.goal('Double the independent calibration.',args=4,
                   loop=dict(route=ROUTE,effort='low',steps=3,budget_micros=0))
        first=self.first_step(goal,None,'First measurement ALDER-8822.','Initial independent learned method ALDER-8822.')
        second=self.finish_step(goal,seed,'First measurement ALDER-8822.','Second learned source CEDAR-81272.')
        cold=self.withdraw(seed)
        self.assertEqual(cold.run(goal=goal)['text'],'Final distinct measurement.')
        self.assertEqual({r['id'] for r in cold.reflections()},{first['id']})
        with cold.store() as db:
            self.assertTrue(agent_recall.exact_record(db,'reflection:'+first['id']))
            self.assertIsNone(agent_recall.exact_record(db,'reflection:'+second['id']))
        cold=self.withdraw(goal)
        self.assertFalse(cold.reflections())

    def test_earlier_source_withdrawal_crosses_native_step_and_aged_reflection(self):
        self.setup_sources()
        marker='Original CEDAR-94272.'
        seed=self.result(marker)
        goal=self.agent.goal('Double the calibration.',args=4,
                  loop=dict(route=ROUTE,effort='low',steps=3,budget_micros=0))
        first=self.first_step(goal,seed,marker,'Initial learned '+marker)
        second=self.finish_step(goal,None,marker,'Second learned '+marker)
        self.selected={'reflection:'+second['id']}
        def derive(payload,functions):
            self.assertIn(second['insight'],str(payload))
            return 'Independent final text.',self.lesson(functions,'Calibration','Orchard learned '+marker)
        child=self.agent.goal('Recall the calibration')
        self.respond(derive)
        self.assertEqual(self.agent.run(goal=child,route=ROUTE,decide=True)['text'],'Independent final text.')
        retained=next(r for r in self.agent.reflections() if r['insight']=='Orchard learned '+marker)
        with self.agent.store(write=True) as db:
            at=db.execute('SELECT max(created) FROM agent_insights').fetchone()[0]+30*agent_memory.DAY
            agent_memory.compact(db,at)
            self.assertFalse(db.execute('SELECT 1 FROM agent_insights WHERE id IN (?,?)',(first['id'],second['id'])).fetchone())
            self.assertTrue(agent_recall.exact_record(db,'reflection:'+retained['id']))
        cold=self.withdraw(seed)
        self.assertEqual(cold.run(goal=child)['text'],'Independent final text.')
        self.assertFalse(any(marker in r['insight'] for r in cold.reflections()))
        with cold.store() as db:
            self.assertIsNone(agent_recall.exact_record(db,'reflection:'+retained['id']))
        # Named historical audit stays, but a fresh normal inference does not
        # gain retired prose through current recall, even without test filters.
        def fresh(payload,functions):
            self.assertNotIn(marker,str(payload))
            return 'Unrelated answer.',None
        self.respond(fresh)
        with patch.object(agent_memory,'personal',self.original[0]),patch.object(agent_reflection,'_recent',self.original[1]):
            self.assertEqual(cold.run(goal=cold.goal('Recheck the calibration'),route=ROUTE,decide=True)['text'],'Unrelated answer.')

    def test_explicit_forget_crosses_native_step_without_retiring_unrelated_memory(self):
        self.setup_sources()
        marker='Retained original CEDAR-34621.'
        self.result('Source measurement.',('Calibration',marker))
        source=next(r for r in self.agent.reflections() if r['insight']==marker)
        self.result('Unrelated orchard measurement.',('Orchard','Keep independent ORIOLE-6441.'))
        goal=self.agent.goal('Double the calibration.',args=4,
                  loop=dict(route=ROUTE,effort='low',steps=3,budget_micros=0))
        first=self.first_step(goal,'reflection:'+source['id'],marker,'Initial learned '+marker)
        second=self.finish_step(goal,None,marker,'Second learned '+marker)
        self.assertGreaterEqual(self.agent.forget_reflection(source['id']),3)
        cold=Agent(self.path)
        self.assertEqual(cold.run(goal=goal)['text'],'Final distinct measurement.')
        with cold.store() as db:
            for key in (source,first,second):
                self.assertIsNone(agent_recall.exact_record(db,'reflection:'+key['id']))
        self.assertEqual([r['insight'] for r in cold.reflections()],['Keep independent ORIOLE-6441.'])

    def test_ordinary_native_help_and_later_answer_keep_distinct_producers(self):
        self.setup_sources()
        seed=self.result('Later independent source BIRCH-24571.')
        goal=self.agent.goal('Measure unknown calibration.')
        marker='Earlier independent thought ASH-9291.'
        self.selected.clear()
        self.respond(lambda payload,functions:('',[('request_input',dict(question='What was measured?')),
            self.lesson(functions,'Calibration',marker)]))
        self.assertEqual(self.agent.run(goal=goal,route=ROUTE,decide=True)['state'],'help')
        first=next(r for r in Agent(self.path).reflections() if r['insight']==marker)
        self.agent.provide(goal,'Measured eight.', question_id=current_question(self.agent, goal))
        self.selected={seed}
        def finish(payload,functions):
            self.assertIn('BIRCH-24571',str(payload))
            return 'Later answer.',self.lesson(functions,'Calibration','Later derived BIRCH-24571.')
        self.respond(finish)
        self.assertEqual(self.agent.run(goal=goal,route=ROUTE)['text'],'Later answer.')
        second=next(r for r in self.agent.reflections() if r['insight']=='Later derived BIRCH-24571.')
        cold=self.withdraw(seed)
        self.assertEqual(cold.run(goal=goal)['text'],'Later answer.')
        self.assertEqual([r['id'] for r in cold.reflections()],[first['id']])
        with cold.store() as db:
            self.assertTrue(agent_recall.exact_record(db,'reflection:'+first['id']))
            self.assertIsNone(agent_recall.exact_record(db,'reflection:'+second['id']))
        self.assertFalse(self.withdraw(goal).reflections())

    def test_earlier_ordinary_source_ages_without_retiring_independent_final_lesson(self):
        self.setup_sources()
        marker='Original BIRCH-34720.'
        seed=self.result(marker)
        goal=self.agent.goal('Measure unknown calibration.')
        self.selected={seed}
        def first_reply(payload,functions):
            self.assertIn(marker,str(payload))
            return '',[('request_input',dict(question='What was measured?')),
                       self.lesson(functions,'Calibration','Initial learned '+marker,'low')]
        self.respond(first_reply)
        self.assertEqual(self.agent.run(goal=goal,route=ROUTE,decide=True)['state'],'help')
        first=next(r for r in self.agent.reflections() if r['insight']=='Initial learned '+marker)
        self.agent.provide(goal,'An independent eight.', question_id=current_question(self.agent, goal))
        self.selected.clear()
        def finish(payload,functions):
            self.assertNotIn(marker,str(payload))
            return 'Eight independently measured.',self.lesson(functions,'Calibration','Independent newer ORIOLE-9321.')
        self.respond(finish)
        self.assertEqual(self.agent.run(goal=goal,route=ROUTE)['text'],'Eight independently measured.')
        independent=next(r for r in self.agent.reflections() if r['insight']=='Independent newer ORIOLE-9321.')
        self.selected={'reflection:'+first['id']}
        def derive(payload,functions):
            self.assertIn(first['insight'],str(payload))
            return 'Separate worksheet result.',self.lesson(functions,'Calibration','Derived '+marker)
        downstream=self.agent.goal('Recall initial calibration learning.')
        self.respond(derive)
        self.assertEqual(self.agent.run(goal=downstream,route=ROUTE,decide=True)['text'],'Separate worksheet result.')
        retained=next(r for r in self.agent.reflections() if r['insight']=='Derived '+marker)
        with self.agent.store(write=True) as db:
            at=db.execute('SELECT max(created) FROM agent_insights').fetchone()[0]+30*agent_memory.DAY
            agent_memory.compact(db,at)
            self.assertFalse(db.execute('SELECT 1 FROM agent_insights WHERE id=?',(first['id'],)).fetchone())
            self.assertTrue(agent_recall.exact_record(db,'reflection:'+retained['id']))
        cold=self.withdraw(seed)
        with cold.store() as db:
            self.assertTrue(agent_recall.work_pin(db,goal,cold,authored=True))
            self.assertIsNone(agent_recall.work_pin(db,downstream,cold,authored=True))
        self.assertEqual([r['id'] for r in cold.reflections()],[independent['id']])
        self.assertEqual(cold.run(goal=downstream)['text'],'Separate worksheet result.')
