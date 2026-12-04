import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock,patch

from studio import attention, editorial, owner_alerts, triage
from studio.__main__ import Studio,Handler


class OwnerWorkflowTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.app=Studio(Path(temp.name),1)
        self.path=self.app.swarm.db_path
        self.srv=ThreadingHTTPServer(("127.0.0.1",0),Handler)
        self.srv.app=self.app
        threading.Thread(target=self.srv.serve_forever,daemon=True).start()
        self.addCleanup(self.srv.server_close)
        self.addCleanup(self.srv.shutdown)

    def api(self,route,payload=None,*,owner=False,manager_client=False):
        headers={"Content-Type":"application/json"}
        if owner: headers["Authorization"]="Bearer "+self.app.owner_token
        elif manager_client: headers["Authorization"]="Bearer "+self.app.manager_token
        conn=HTTPConnection("127.0.0.1",self.srv.server_port)
        conn.request("POST" if payload is not None else "GET",route,
                     body=None if payload is None else json.dumps(payload),headers=headers)
        res=conn.getresponse();code=res.status;body=json.loads(res.read());conn.close()
        return code,body

    def test_manager_history_and_actions_require_owner_access(self):
        base = "/api/private/manager"
        standup = {"request_id": "private-standup-0001", "text": "Daily standup"}
        commission = {"request_id": "private-work-0001", "desk_id": "core-watch",
                      "mode": "openai", "count": 2, "topic": "Explain a Syscoin release."}
        self.assertEqual(403, self.api(base)[0])
        self.assertEqual(403, self.api(base + "/message", standup)[0])
        self.assertEqual(403, self.api(base + "/commission", commission)[0])
        with patch.object(self.app.swarm, "_request", side_effect=AssertionError("Standup must be local")):
            code, reply = self.api(base + "/message", standup, owner=True)
            self.assertEqual(200, code, reply)
            state_code, state = self.api(base, owner=True)
            self.assertEqual(200, state_code, state)
            self.assertTrue(state["conversation"])
        public = json.dumps(self.api("/api/state")[1])
        self.assertNotIn(standup["request_id"], public)
        self.assertNotIn(self.app.owner_token, public)

    def test_manager_standup_counts_live_work_and_links_to_private_detail(self):
        swarm = self.app.swarm
        demo = swarm.create_run("Demo-only tutorial", 1, "demo")
        with patch.object(swarm, "model_configured", return_value=True):
            live = swarm.create_run("Review the Syscoin AuxPoW commitment", 2, "openai")
        root = "/api/private/manager"
        code, state = self.api(root, owner=True)
        self.assertEqual(200, code, state)
        standup = state["standup"]
        self.assertEqual("live", standup["scope"])
        self.assertEqual(1, standup["counts"]["campaigns_started"])
        self.assertIn(live, [run["id"] for run in standup["active"]])
        self.assertNotIn(demo, [run["id"] for run in standup["campaigns"]])
        self.assertIn("AuxPoW commitment", standup["text"])
        self.assertEqual(403, self.api(root + "/runs/" + live)[0])
        self.assertEqual(200, self.api(root + "/runs/" + live, owner=True)[0])
        self.assertEqual(200, self.api(root + "/desks/core-watch", owner=True)[0])

    def test_manager_client_can_add_and_read_but_cannot_dispose_of_owner_inbox(self):
        api = "/api/private"
        args = {"action":"add_owner_item", "request_id":"manager-inbox-preservation-check",
                "arguments":{"title":"Unresolved scope question", "body":"This release question needs the owner's judgment."}}
        status, receipt = self.api(api + "/manager/admin", args, manager_client=True)
        self.assertEqual(200, status, receipt)
        _, inbox = self.api(api + "/manager/inbox", manager_client=True)
        item = next(item for item in inbox["items"] if item["title"] == args["arguments"]["title"])
        self.assertTrue(item["unread"])
        self.assertEqual("open", item["status"])
        route = api + "/manager/inbox/" + str(item["id"])
        self.assertEqual(200, self.api(route, manager_client=True)[0])
        for action in ("acknowledge", "resolve", "delete"):
            self.assertEqual(403, self.api(api+"/attention/action", {"id":item["id"],"action":action}, manager_client=True)[0])
        after = self.api(route, manager_client=True)[1]
        self.assertEqual("open", after["status"])
        self.assertTrue(after["unread"])
        self.assertEqual(403, self.api(api+"/voice", manager_client=True)[0])

    def test_model_handoff_private_alert_and_reversible_distribution_hold(self):
        swarm=self.app.swarm
        with patch.dict(os.environ,{"OPENAI_API_KEY":"mock"}):
            run=swarm.create_run("Syscoin merge mining",1,"openai")
            def infer(task,context):
                raw=swarm._local(task,context)
                if task["role"]=="researcher":
                    raw["owner_handoff"]={"category":"personal_voice","question":"Does Jag personally endorse the proposal?",
                                          "reason":"No owner-approved source establishes this position."}
                return raw,(1,1)
            with patch.object(swarm,"_openai",side_effect=infer),patch("studio.attention._enrich_one",return_value=False):
                while swarm.tick(): pass
                self.assertTrue(attention.process_one(swarm))
        self.assertIsNotNone(self.app.packet(run))
        with patch.object(editorial,"records",return_value={run:{"decision":"release","status":"complete"}}):
            self.assertEqual(self.app.packet(run)["editorial"]["decision"],"withheld")
        self.assertTrue(attention.blocks_release(self.path,run))
        self.assertEqual(self.api("/api/private/attention")[0],403)
        _,public=self.api("/api/state")
        self.assertGreater(public["attention"]["unread"],0)
        self.assertNotIn("Does Jag personally",json.dumps(public))
        _,private=self.api("/api/private/attention",owner=True)
        ident=private["items"][0]["id"]
        _,detail=self.api("/api/private/attention/"+str(ident),owner=True)
        self.assertIn("endorse",detail["title"])
        self.assertEqual(detail["speaker"],"researcher")
        self.api("/api/private/attention/action",{"id":ident,"action":"acknowledge"},owner=True)
        self.assertTrue(attention.blocks_release(self.path,run))
        self.api("/api/private/attention/action",{"id":ident,"action":"resolve","note":"I will evaluate the trade-offs."},owner=True)
        self.assertFalse(attention.blocks_release(self.path,run))

    def test_private_followup_is_scoped_idempotent_and_auth_required(self):
        report=triage.flag(self.path,"Review deployment claim","The operator has a discrepancy in the stated release status.")
        body={"id":report,"question":"Which tagged release supports that statement?"}
        self.assertEqual(self.api("/api/private/followup",body)[0],403)
        c,first=self.api("/api/private/followup",body,owner=True)
        self.assertEqual(c,201)
        _,again=self.api("/api/private/followup",body,owner=True)
        self.assertEqual(first,again)
        detail=triage.get_item(self.path,first["id"])
        self.assertIn(body["question"],detail["evidence"])
        self.assertIn("discrepancy",detail["evidence"])
        self.assertEqual(triage.get_item(self.path,report)["followups"][0]["child_id"],first["id"])

    def test_desktop_alert_coalesces_and_persists_without_private_content(self):
        send=Mock(return_value=CompletedProcess([],0))
        older={"unread":1,"revision":1};newer={"unread":2,"revision":2}
        self.assertTrue(owner_alerts.notify(self.path,older,clock=lambda:1000,run=send,platform="darwin"))
        self.assertFalse(owner_alerts.notify(self.path,older,clock=lambda:1600,run=send,platform="darwin"))
        self.assertFalse(owner_alerts.notify(self.path,newer,clock=lambda:1010,run=send,platform="darwin"))
        self.assertTrue(owner_alerts.notify(self.path,newer,clock=lambda:1600,run=send,platform="darwin"))
        self.assertEqual(send.call_count,2)
        self.assertEqual(send.call_args_list[0],send.call_args_list[1])
