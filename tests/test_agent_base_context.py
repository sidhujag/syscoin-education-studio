"""Private ordinary inference is available in the dependency-free base package."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase


_CHECK = """
import json
import sys
from importlib.util import find_spec
from unittest.mock import patch
sys.path.insert(0, sys.argv[1])
assert find_spec('cryptography') is None
from studio.agent import Agent
from studio import agent_inference, agent_local, agent_models
agent = Agent.create(sys.argv[2], 'Base worker') if sys.argv[3]=='create' else Agent(sys.argv[2])
route='llama:base-only'
with agent.store(write=True) as db:
    prior=db.execute("SELECT count(*) FROM agent_model_runs WHERE actor=? AND route=? AND state='completed'",(agent.actor,route)).fetchone()[0]
    agent_inference.grant(db,agent.actor,route=route,private=True,calls=4,payer='own')
agent.prefer(route)
# Real actor-local files remain usable without the optional signed SDK, even
# when this is a reopened worker retaining its prior placement and receipts.
local=agent.file('create',name='Base notes.txt',text='Private base-only notes.')
assert agent.file('read',id=local['id'],sha256=local['sha256'])['text']=='Private base-only notes.'
sibling=agent.goal('Healthy independent active task.')
with agent.store(write=True) as db:
    db.execute('UPDATE goals SET lease=?,deadline=? WHERE id=?',
               ('synthetic-sibling-lease',agent_local.now()+300,sibling))
goal=agent.goal('Review the base-only ordinary result.')
seen=[]
def answer(model,prompt,**kwargs):
    status=json.JSONDecoder().raw_decode(kwargs['instructions'].split('Current own local activity: ',1)[1])[0]
    seen.append(status)
    tool,=tuple(f for f in kwargs['functions'] if f['name']=='local_file')
    assert 'import' not in tool['parameters']['properties']['action']['enum'],tool
    assert 'source' not in tool['parameters']['properties'],tool
    assert not any(f['name']=='reply_file' for f in kwargs['functions'])
    return agent_models.NativeTurn('Independent actual result.'),(30,8)
with patch('socket.socket.connect',side_effect=AssertionError('Offline only.')), \\
     patch('socket.getaddrinfo',side_effect=AssertionError('Offline only.')), \\
     patch.object(agent_models,'complete',side_effect=answer) as model:
    result=agent.run(goal=goal,route=route)
    assert (result['state'],result['text'],model.call_count)==('completed','Independent actual result.',1)
assert len(seen)==1 and seen[0]['status']=='working',seen
assert seen[0]['active_objectives']==[dict(text='Healthy independent active task.')],seen
assert seen[0]['allowance']=={route:dict(remaining_calls=4-prior,remaining_micros=None,state='ready')},seen
assert 'local_live_session' not in seen[0] and 'studio.agent_live' not in sys.modules,seen
assert 'studio.agent_arrival' not in sys.modules and 'studio.agent_shared_files' not in sys.modules
with agent.store(write=True) as db:
    db.execute("UPDATE goals SET state='completed',lease='',deadline=0 WHERE id=?",(sibling,))
print('BASE_ONLY_STATUS',json.dumps(seen[0]),flush=True)
"""


def base_actor_run(path, *, create=False):
    return subprocess.run([sys.executable,'-I','-S','-B','-c',_CHECK,
                           str(Path(__file__).resolve().parents[1]),str(path),
                           'create' if create else 'reopen'],capture_output=True,text=True,timeout=30)


class BaseContext(TestCase):
    def test_fresh_ordinary_private_turn_needs_no_signed_sdk(self):
        with TemporaryDirectory() as directory:
            result=base_actor_run(Path(directory)/'worker',create=True)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)
        self.assertIn('BASE_ONLY_STATUS',result.stdout)
