import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer

from studio import capabilities, learning, personas
from studio.__main__ import ROOT, Handler, Studio
from studio.local_tools import installed


class PersonalStudioTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app = Studio(Path(self.temp.name), 2)
        self.swarm = self.app.swarm
        self.path = self.swarm.db_path

    def test_desk_can_write_stay_idle_then_choose_an_assignment(self):
        first = personas.check(self.swarm,"core-watch","demo")
        second = personas.check(self.swarm,"core-watch","demo")
        self.assertEqual(("field_note", "idle"),(first["action"],second["action"]))
        personas.add_note(self.path,"core-watch","How can a reader check the auxiliary commitment?",mode="demo")
        third = personas.check(self.swarm,"core-watch","demo")
        self.assertEqual("research",third["action"])
        while self.swarm.tick(): pass
        run = next(r for r in self.swarm.snapshot()["runs"] if r["id"] == third["run_id"])
        self.assertEqual("done", run["status"])
        self.assertEqual("core-watch",run["persona"]["id"])
        self.assertTrue(run["result"]["slides"][0]["interaction"]["states"])
        restarted = Studio(Path(self.temp.name), 1)
        desk, lab = personas.state(restarted.swarm.db_path)["personas"]
        self.assertEqual(3,len(desk["decisions"]))
        self.assertEqual([],lab["decisions"])

    def test_followup_uses_reader_question_and_respects_interval(self):
        self.swarm.create_run("How do miners share work?",2,"demo")
        while self.swarm.tick(): pass
        future = "How does the parent coinbase bind the child candidate?"
        capabilities.add_note(self.path, "operator","Merge mining", future)
        self.assertEqual(future,capabilities.planning_context(self.path,"demo","coinbase")["feedback"][0]["note"])
        learning.configure(self.path,True,24,"demo")
        launched = learning.launch_followup(self.swarm)
        self.assertIsNotNone(launched)
        while self.swarm.tick(): pass
        self.assertIsNone(learning.launch_followup(self.swarm))

    def test_verified_adapter_discovery_and_tamper_check(self):
        self.assertIn("git_refs",capabilities.manifest())
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            for source in (ROOT/"adapters").iterdir():
                if source.is_file(): (root/source.name).write_bytes(source.read_bytes())
            (root/"git_refs.py").write_text("print('changed adapter')")
            self.assertNotIn("git_refs",installed(root))

    def test_http_live_key_gate_and_cross_origin(self):
        server=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        server.app=self.app
        thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
        self.addCleanup(server.server_close);self.addCleanup(server.shutdown)
        def send(method,path,data=None,headers=None):
            con=HTTPConnection("127.0.0.1",server.server_port)
            con.request(method,path,body=json.dumps(data) if data is not None else None,
                        headers={"Content-Type":"application/json",**(headers or {})})
            response=con.getresponse();body=response.read();con.close()
            return response.status,body
        self.assertEqual(200,send("GET","/episodes/one-hash/")[0])
        self.assertEqual(403,send("POST","/api/runs",{},{"Origin":"https://example.org"})[0])
        with patch.dict(os.environ,{"OPENAI_API_KEY":""}):
            self.assertEqual(400,send("POST","/api/runs",{"topic":"Release","count":2,"mode":"openai"})[0])
        self.assertEqual(400,send("POST","/api/learning/notes",{"body":"A long note","run_id":[]})[0])
        status, started=send("POST","/api/runs",{"topic":"Trace the Merkle branches","count":3,"mode":"demo"})
        self.assertEqual(201,status)
        while self.swarm.tick(): pass
        ident=json.loads(started)["id"]
        self.assertEqual(200,send("GET","/api/runs/"+ident+"/packet")[0])
        self.assertEqual(200,send("GET","/runs/"+ident+"/episode/")[0])
