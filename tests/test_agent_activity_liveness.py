"""Actor-local execution liveness, no provider or Studio calls."""
import json,os,subprocess,sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from studio import agent_activity
from studio.agent import Agent
from studio.agent_store import Slot

PROBE = """
import json,sys
from pathlib import Path
from studio import agent_activity
print(json.dumps(agent_activity._ofd(Path(sys.argv[1]))))
"""
HOLD = """
import sys
from pathlib import Path
from studio import agent_activity
with agent_activity.working(key=Path(sys.argv[1])):
    print('held',flush=True)
    sys.stdin.read()
"""

class ActorLiveness(TestCase):
    def test_reference_linux_parallel_observers_holders_crash_and_actor_scope(self):
        if not (sys.platform=="linux" and os.uname().machine in ("x86_64","aarch64") and sys.maxsize>2**32):
            self.skipTest("Exact Linux reference-worker OFD ABI only.")
        with TemporaryDirectory() as directory:
            slot=Slot(Path(directory),"actor",bytes(range(32)))
            agent=Agent.create(slot,"Synthetic actor")
            key=agent_activity.agent_key(agent)
            unrelated=agent_activity._execution_key(slot,agent.actor,"different")
            with agent.store() as db:
                self.assertEqual(agent_activity.execution_key(db,agent.actor),key)
                self.assertIsNone(agent_activity.execution_key(db,"other-actor"))
            def probe(path=key):
                result=subprocess.run([sys.executable,"-B","-c",PROBE,str(path)],
                    capture_output=True,text=True,timeout=10)
                self.assertEqual(result.returncode,0,result.stderr)
                return json.loads(result.stdout)
            def many(expected):
                with ThreadPoolExecutor(max_workers=4) as pool:
                    self.assertEqual(list(pool.map(lambda _:probe(),range(12))),[expected]*12)
            many(False)
            self.assertFalse(key.exists())
            holder=None
            try:
                with agent_activity.working(agent.actor,key=key):
                    many(True)
                    self.assertFalse(probe(unrelated))
                    self.assertFalse(unrelated.exists())
                    note=agent.remember("A fictional source while work is active.")
                    with agent.store() as db:
                        self.assertEqual(db.execute("SELECT text FROM memories WHERE id=?",(note,)).fetchone()[0],
                                         "A fictional source while work is active.")
                    holder=subprocess.Popen([sys.executable,"-B","-c",HOLD,str(key)],stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True)
                    self.assertEqual(holder.stdout.readline().strip(),"held")
                    many(True)
                    agent.pause()
                    with agent.store() as db:
                        self.assertEqual(agent_activity.local_status(db,agent.actor,0),"paused")
                    agent.resume()
                    self.assertEqual(agent_activity.agent_key(agent),key)
                many(True)
                another=agent.remember("Independent sibling work.")
                holder.kill();holder.wait(timeout=10)
                many(False)
                self.assertEqual(key.stat().st_size,0)
                with agent.store() as db:
                    self.assertEqual(db.execute("SELECT count(*) FROM memories WHERE id IN (?,?)",(note,another)).fetchone()[0],2)
                print("ACTUAL_ACTOR_ACTIVITY_LOCK free active active free, actor isolated, zero content",flush=True)
            finally:
                if holder is not None:
                    if holder.poll() is None: holder.kill();holder.wait(timeout=10)
                    holder.stdin.close();holder.stdout.close();holder.stderr.close()

    def test_unsupported_or_unavailable_lock_never_gates_actual_work(self):
        with TemporaryDirectory() as directory:
            slot=Slot(Path(directory),"actor",bytes(range(32)))
            agent=Agent.create(slot,"Synthetic actor")
            key=agent_activity.agent_key(agent)
            with patch("sys.platform","unsupported"):
                self.assertIsNone(agent_activity._ofd(key))
                with agent_activity.working(agent.actor,key=key):
                    self.assertTrue(agent.remember("Work proceeds."))
                self.assertFalse(key.exists())
            if sys.platform=="linux" and os.uname().machine in ("x86_64","aarch64") and sys.maxsize>2**32:
                with patch("fcntl.fcntl",side_effect=OSError("Synthetic filesystem does not support OFD locks.")):
                    self.assertIsNone(agent_activity._ofd(key,hold=True))
                    with agent_activity.working(agent.actor,key=key):
                        self.assertTrue(agent.remember("Work also proceeds on unavailable lock."))
                    self.assertIsNone(agent_activity._ofd(key))
                self.assertEqual(key.stat().st_size,0)
                self.assertFalse(agent_activity._ofd(key))
