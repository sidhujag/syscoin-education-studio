"""Local personal memory remains available without the optional signed SDK."""
from importlib.util import find_spec
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase, skipUnless
from unittest.mock import patch
import time


_CHECK = """
import sys
sys.path.insert(0,sys.argv[1])
from importlib.util import find_spec
from pathlib import Path
from studio.agent import Agent
from studio import agent_inference,agent_models,agent_observation_turn
from unittest.mock import patch
assert find_spec('cryptography') is None
path=Path(sys.argv[2])
if sys.argv[3]=='create':
    agent=Agent.create(path,'Base memory worker')
    note=agent.remember('Olivine local note: blue calibration.')
    agent.memory(enabled=True,core=[note])
else:
    agent=Agent(path)
assert agent.memory()['enabled']
route='llama:base-memory'
with agent.store(write=True) as db:
    agent_inference.grant(db,agent.actor,route=route,private=True,calls=3,payer='own')
    assert agent_observation_turn.scope(db) is None
    assert all(agent_observation_turn._source_scope(db,agent,s) is None
               for s in agent_observation_turn.SOURCES)
agent.prefer(route)
goal=agent.goal('Review the Olivine calibration and prior ZXQF result.')
def answer(model,prompt,**kwargs):
    assert 'Olivine local note: blue calibration.' in prompt
    assert 'The unverified SDK-source marker ZXQF 802' not in prompt
    functions={f['name']:f['parameters'] for f in kwargs['functions']}
    assert set(functions)=={'remember_reflection','write_notepad'}
    values=dict(topic='Olivine calibration',insight='The Olivine calibration result is blue.',
                summary='',importance='normal',feeling='',performance=None,used=[1],replaces=0)
    args={k:values[k] for k in functions['remember_reflection']['properties']}
    return agent_models.NativeTurn('The result is blue.',(
        dict(id='reflection',name='remember_reflection',arguments=args),
        dict(id='note',name='write_notepad',arguments=dict(text='Olivine next: verify the blue result.')))),(30,8)
with patch('socket.socket.connect',side_effect=AssertionError('Offline only.')), \\
     patch('socket.getaddrinfo',side_effect=AssertionError('Offline only.')), \\
     patch.object(agent_models,'complete',side_effect=answer) as model:
    result=agent.run(goal=goal,route=route)
    assert (result['state'],result['text'],model.call_count)==('completed','The result is blue.',1)
cold=Agent(path)
reflections=cold.reflections()
assert any(r['insight']=='The Olivine calibration result is blue.' and
           set(r['provenance'])=={'note','work'} for r in reflections),reflections
history=cold.history('Olivine')['personal']['items']
assert any(r['id']=='working-notepad' and r['text']=='Olivine next: verify the blue result.' for r in history),history
assert any(r['source']=='work' and 'The result is blue.' in r['text'] for r in history),history
assert 'The unverified SDK-source marker ZXQF 802' not in str(cold.history('ZXQF'))
assert 'studio.agent_arrival' not in sys.modules
print('BASE_MEMORY_LOCAL_NOTE_WORK_REFLECTION_AND_PAD',flush=True)
"""


def base_memory_run(path, *, create=False):
    return subprocess.run([sys.executable,'-I','-S','-B','-c',_CHECK,
                           str(Path(__file__).resolve().parents[1]),str(path),
                           'create' if create else 'reopen'],capture_output=True,text=True,timeout=30)


class BaseMemory(TestCase):
    def test_fresh_standalone_memory_private_turn_without_signed_sdk(self):
        with TemporaryDirectory() as directory:
            result=base_memory_run(Path(directory)/'worker',create=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('BASE_MEMORY_LOCAL_NOTE_WORK_REFLECTION_AND_PAD',result.stdout)

    @skipUnless(find_spec('cryptography'),'The prior signed receipt fixture requires the SDK.')
    def test_existing_signed_store_without_sdk_keeps_only_eligible_local_memory(self):
        from studio import agent_hiring,agent_live,agent_recall,client_stream
        from tests.borrowed_fixture import setup_fixture
        from tests.test_live_observer import EndedObserver
        fixture=setup_fixture(self,EndedObserver())
        agent=fixture.agent
        fixture.grant.settle({'seconds':1},final=True)
        fixture.grant.end_observer('s1',closed=True)
        note=agent.remember('Olivine local note: blue calibration.')
        agent.memory(enabled=True,core=[note])
        cfg=fixture.grant._cfg
        record=dict(fixture.grant._record,ticket='n'*32,nonce='b'*64,
                    expires=int(time.time())+300)
        with patch.object(agent_hiring,'_parent'):
            call=agent_live.reserve(SimpleNamespace(slot=lambda name:agent.path),cfg,record,
                                    binding=(cfg.parent,client_stream.snapshot(agent)))
        call.dispatch()
        call.settle({'session_id':'s2'},final=False)
        call.begin_observer('s2')
        marker='The unverified SDK-source marker ZXQF 802 must not be admitted.'
        call.remember_captions('s2',[dict(type='session.input_transcript.delta',
            event_id='protected-source',start_ms=1,end_ms=2,delta=marker)])
        def original():
            with agent.store() as db:
                items=agent_recall.model_page(db,agent,dict(query='ZXQF',cursor='',open=[]))['items']
                return next(i for i in items if marker in i['text'])
        before=original()
        self.assertEqual(before['source'],'studio_calls')
        self.assertTrue(call.current())
        result=base_memory_run(agent.path)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('BASE_MEMORY_LOCAL_NOTE_WORK_REFLECTION_AND_PAD',result.stdout)
        self.assertTrue(call.current())
        self.assertEqual(original(),before)
        call.settle({'seconds':1},final=True)
        call.end_observer('s2',closed=True)
