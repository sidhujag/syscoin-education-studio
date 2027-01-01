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
from tests.local_result_fixture import local_status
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
    assert 'ZXQF signed-derived reflection only while its source qualifies.' not in prompt
    functions={f['name']:f['parameters'] for f in kwargs['functions']}
    assert set(functions)=={'remember_reflection','write_notepad','local_file'}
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
    assert (result['state'],result['text'],model.call_count)==('completed','',1),result
    assert local_status(result['local_results'])==dict(write_notepad=dict(ok=True))
    assert agent.run(goal=goal)==result
    assert model.call_count==1
cold=Agent(path)
reflections=cold.reflections()
assert any(r['insight']=='The Olivine calibration result is blue.' and
           set(r['provenance'])=={'note','work'} for r in reflections),reflections
history=cold.history('Olivine')['personal']['items']
assert any(r['id']=='working-notepad' and r['text']=='Olivine next: verify the blue result.' for r in history),history
assert not any(r['source']=='work' and 'The result is blue.' in r['text'] for r in history),history
assert 'The unverified SDK-source marker ZXQF 802' not in str(cold.history('ZXQF'))
assert 'ZXQF signed-derived reflection only while its source qualifies.' not in str(cold.history('ZXQF'))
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
        from uuid import uuid4
        from studio import agent_hiring,agent_live,agent_memory,agent_observation_turn as attention,agent_recall,agent_store,client_stream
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

        with agent.store() as db:
            items=attention.observations(db,agent,["studio_calls"],query="ZXQF")
            item,=[i for i in items if marker in i["body"]["text"]]
        agent.consume_observations([item["id"]],retain=True)
        local_id,derived_id=uuid4().hex,uuid4().hex
        local_insight="ZXQF independent local calibration reflection."
        derived_insight="ZXQF signed-derived reflection only while its source qualifies."
        with agent.store(write=True) as db:
            item,=[i for i in attention.observations(db,agent,["studio_calls"],query="ZXQF",retained=True)
                   if i["id"]==item["id"]]
            page=dict(source="mixed",scope=list(attention.scope(db)),items=[attention.pin_item(item)])
            observed=dict(observations={agent_store.digest(page):page})
            own=dict(notes={note:agent_store.digest(agent_memory._seed(db,note))})
            for ident,insight,origins in ((local_id,local_insight,own),(derived_id,derived_insight,observed)):
                self.assertTrue(agent_memory._valid(db,origins))
                self.assertTrue(agent_memory._remember(db,ident,"personal",
                    dict(topic="ZXQF calibration",insight=insight,summary="",importance=1,
                         origins=origins,parents=[]),int(time.time())))
        def selected_reflections():
            return {r["id"]:(r["insight"],r["provenance"],r.get("observations"))
                    for r in agent.reflections("ZXQF") if r["id"] in (local_id,derived_id)}
        expected={local_id:(local_insight,["note"],None),
                  derived_id:(derived_insight,["studio_calls"],[dict(source="studio_calls",count=1)])}
        self.assertEqual(selected_reflections(),expected)
        reflection_check="""
import sys
sys.path.insert(0,sys.argv[1])
from importlib.util import find_spec
from pathlib import Path
from studio.agent import Agent
assert find_spec('cryptography') is None
agent=Agent(Path(sys.argv[2]))
rows={r['id']:(r['insight'],r['provenance']) for r in agent.reflections('ZXQF')}
assert rows=={sys.argv[3]:('ZXQF independent local calibration reflection.',['note'])},rows
assert sys.argv[4] not in rows
assert 'studio.agent_arrival' not in sys.modules
print('BASE_LOCAL_REFLECTION_ONLY_WITHOUT_SIGNED_SDK',flush=True)
"""
        check=subprocess.run([sys.executable,'-I','-S','-B','-c',reflection_check,
                              str(Path(__file__).resolve().parents[1]),str(agent.path),
                              local_id,derived_id],capture_output=True,text=True,timeout=30)
        self.assertEqual(check.returncode,0,check.stdout+check.stderr)
        self.assertIn("BASE_LOCAL_REFLECTION_ONLY_WITHOUT_SIGNED_SDK",check.stdout)
        self.assertEqual(selected_reflections(),expected)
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
        self.assertEqual(selected_reflections(),expected)
        call.settle({'seconds':1},final=True)
        call.end_observer('s2',closed=True)
