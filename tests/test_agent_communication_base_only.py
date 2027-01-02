"""A previously placed actor still runs its base-only private model."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase


CHECK=r"""
import json,sys
from importlib.util import find_spec
from unittest.mock import patch
sys.path.insert(0,sys.argv[1])
assert find_spec('cryptography') is None
from studio.agent import Agent
from studio import agent_models
agent=Agent(sys.argv[2])
goal=agent.goal("Ordinary private local work with standing communication.")
def choose(route,prompt,**kw):
    names={t['name'] for t in kw['functions']}
    assert 'studio_message' not in names,names
    assert 'local_file' in names,names
    assert not any(key.startswith('studio:') for key in json.loads(prompt).get('methods',{})),prompt
    return agent_models.NativeTurn("Local work remains available."),(30,8)
with patch('socket.socket.connect',side_effect=AssertionError('Offline only.')), \
     patch('socket.getaddrinfo',side_effect=AssertionError('Offline only.')), \
     patch.object(agent_models,'complete',side_effect=choose) as model:
    result=agent.run(goal=goal,steps=1)
    assert result['state']=='completed' and model.call_count==1,result
assert 'studio.agent_arrival' not in sys.modules and 'studio.agent_shared_files' not in sys.modules
"""


class BaseCommunication(TestCase):
    def test_prior_placed_standing_changes_needs_no_sdk_for_private_work(self):
        from studio.agent import Agent
        from studio import agent_arrival,agent_inference
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        route="llama:base-communication"
        with TemporaryDirectory() as directory:
            path=Path(directory)/"worker"
            agent=Agent.create(path,"Private worker")
            with agent.store(write=True) as db:
                agent_arrival.seed(db)
                db.execute("""UPDATE arrival_link SET workspace=?,reference=?,origin=?,id=1,
                    state='placed',member=?""",(agent_arrival._public(Ed25519PrivateKey.generate()),
                    "a"*32,"https://studio.example","worker"))
                agent_inference.grant(db,agent.actor,route=route,private=True,calls=4,payer="own")
            agent.prefer(route)
            agent.continuation(dict(route=route,effort="low",steps=4,budget_micros=0,
                studio_actions=["channels","changes"]))
            result=subprocess.run([sys.executable,"-I","-S","-B","-c",CHECK,
                str(Path(__file__).resolve().parents[1]),str(path)],capture_output=True,text=True,timeout=30)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
