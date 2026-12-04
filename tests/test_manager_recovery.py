from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
from threading import Event
import time
import unittest
from unittest.mock import patch

from studio import attention, manager, manager_admin
from studio.__main__ import Studio


class ManagerRecoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        environment = patch.dict("os.environ",{"STUDIO_MODEL_PROVIDER":"api","OPENAI_API_KEY":"test-placeholder"})
        environment.start()
        self.addCleanup(environment.stop)
        self.swarm = Studio(Path(directory.name),1).swarm
        self.path = self.swarm.db_path

    def test_slow_model_reserves_first_and_replays_its_exact_reply_only_once(self):
        entered, release = Event(), Event()
        request_id = "request-with-model-in-progress"
        text = "What would make today's report more useful to a protocol engineer?"

        def inference(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return {"action":"reply","reply":"Include the status of the reviewed drafts.","topic":"","desk_id":""},(17,8)

        with patch.object(self.swarm,"_request",side_effect=inference) as model, ThreadPoolExecutor(max_workers=1) as pool:
            running = pool.submit(manager.respond,self.swarm,text,request_id)
            try:
                self.assertTrue(entered.wait(5))
                live = manager.request_status(self.path,"message",request_id)
                self.assertEqual(live["status"],"responding")
                self.assertEqual(live["result"],manager.respond(self.swarm,text,request_id))
                self.assertEqual(live["result"]["owner"]["text"],text)
            finally:
                release.set()
            reply = running.result(timeout=5)
            self.assertEqual(manager.request_status(self.path,"message",request_id)["result"],reply)
            self.assertEqual(manager.respond(self.swarm,text,request_id),reply)
            model.assert_called_once()
        self.assertEqual(reply["reply"]["status"],"done")
        self.assertEqual(reply["reply"]["text"],"Include the status of the reviewed drafts.")

    def test_expired_unplanned_reply_has_stable_read_only_status_and_is_not_reissued(self):
        text, request_id = "What could tomorrow's standup emphasize?", "interrupted-manager-123"
        manager._reserve_turn(self.path,text,request_id)
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE manager_turns SET deadline=? WHERE request_id=?",(time.time()-1,request_id))
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Replay called the model")), \
                patch("studio.manager.model_status",side_effect=AssertionError("Status probed the provider")):
            status = manager.request_status(self.path,"message",request_id)
            self.assertEqual(status["status"],"done")
            self.assertIn("interrupted", status["result"]["reply"]["text"])
            with self.swarm._connection() as db:
                self.assertEqual(db.execute("SELECT status FROM manager_turns WHERE request_id=?",(request_id,)).fetchone()[0],"responding")
            self.assertEqual(manager.respond(self.swarm,text,request_id),status["result"])

    def test_local_chat_and_exact_receipt_skip_provider_probes(self):
        with patch("studio.manager.model_status",side_effect=AssertionError("Unexpected snapshot probe")), \
                patch.object(self.swarm,"model_available",side_effect=AssertionError("Unexpected capacity check")):
            standup = manager.respond(self.swarm,"Daily standup","deterministic-standup")
            note = manager.respond(self.swarm,"Pause Core Watch","deterministic-setting")
            self.assertEqual(standup["reply"]["source"],"local")
            self.assertEqual(note["admin_receipts"][0]["status"],"done")
            self.assertEqual(manager.request_status(self.path,"message","deterministic-setting")["result"],note)

    def test_exact_status_covers_old_turns_and_each_direct_ledger(self):
        old = manager.respond(self.swarm,"Daily standup","older-than-overview")
        for index in range(25):
            manager.respond(self.swarm,"Daily standup",f"newer-standup-{index}")
        self.assertFalse(any(row["request_id"]==old["request_id"] for row in manager.state(self.path)["conversation"]))
        self.assertEqual(manager.request_status(self.path,"message",old["request_id"])["result"],old)
        commission = manager.dispatch(self.swarm,desk_id="core-watch",topic="Explain Syscoin merged mining",
                                      count=1,mode="openai",request_id="direct-research-receipt")
        self.assertEqual(manager.request_status(self.path,"commission",commission["request_id"])["result"],commission)
        admin = manager_admin.execute(self.swarm,"configure_desk",{"desk_id":"core-watch","hours":8},"admin.v1:8")
        self.assertEqual(manager.request_status(self.path,"admin",admin["request_id"])["result"],admin)
        self.assertIsNone(manager.request_status(self.path,"message",admin["request_id"]))

    def test_admin_lookup_distinguishes_pending_receipt_from_completed_effect(self):
        entered, release = Event(), Event()
        request_id = "in-progress-inbox-add"
        enqueue = attention.enqueue

        def delayed_enqueue(*args, **kwargs):
            entered.set()
            self.assertTrue(release.wait(5))
            return enqueue(*args,**kwargs)

        with patch.object(attention,"enqueue",side_effect=delayed_enqueue) as add, ThreadPoolExecutor(max_workers=1) as pool:
            future = pool.submit(manager_admin.execute,self.swarm,"add_owner_item",{
                "title":"Owner reminder", "body":"Inspect the rollout assumptions."},request_id)
            try:
                self.assertTrue(entered.wait(5))
                pending = manager.request_status(self.path,"admin",request_id)
                self.assertEqual(pending["status"],"pending")
                self.assertNotIn("item_id",pending["result"])
            finally:
                release.set()
            receipt = future.result(timeout=5)
            self.assertEqual(manager.request_status(self.path,"admin",request_id)["result"],receipt)
            add.assert_called_once()
