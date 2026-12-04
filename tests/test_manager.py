import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import attention, manager, manager_dispatch, triage
from studio.__main__ import Studio


class ManagerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        env = patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER":"api", "OPENAI_API_KEY":"test-placeholder"})
        env.start()
        self.addCleanup(env.stop)
        self.swarm = Studio(Path(directory.name), 1).swarm
        self.path = self.swarm.db_path
        manager.init(self.path)

    def ask(self, text, key):
        return manager.respond(self.swarm,text,"manager-test-"+key)

    def test_standup_uses_live_receipts_and_keeps_inbox_contents_private(self):
        self.swarm.create_run("Public live evidence brief", 1, "openai")
        self.swarm.create_run("Offline fixture separate from live status", 1, "demo")
        private = "Confidential owner inbox annotation only"
        ident = attention.enqueue(self.path,event_key="private-spot",title=private,body=private,category="owner_question")
        attention.act(self.path,ident,"reopen")
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Standup would spend")):
            turn = self.ask("Give me a daily standup", "standup")
        data = manager.state(self.path)
        self.assertEqual(data["standup"]["counts"]["campaigns_started"],1)
        self.assertEqual(data["standup"]["counts"]["open_attention"],1)
        self.assertNotIn(private,json.dumps(data))
        self.assertEqual(turn["reply"]["source"],"local")
        self.assertEqual(turn["reply"]["text"],data["standup"]["text"])

    def test_natural_message_queues_two_actual_desk_campaigns_with_idempotent_replay(self):
        prompt = "Have Core Watch check the mining claim and Tanenbaum Lab write a newcomer exercise"
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Named routing should be local")):
            first = self.ask(prompt, "multi")
            duplicate = self.ask(prompt, "multi")
        self.assertEqual(first,duplicate)
        self.assertEqual({c["desk_id"] for c in first["commissions"]},{"core-watch","tanenbaum-lab"})
        self.assertEqual(len(first["reply"]["commission_ids"]),2)
        self.assertEqual({c["status"] for c in first["commissions"]},{"queued"})
        with self.assertRaisesRegex(ValueError,"different message"):
            self.ask("Have Core Watch research something different", "multi")
        self.assertTrue(manager.process_one(self.swarm))
        self.assertTrue(manager.process_one(self.swarm))
        self.assertFalse(manager.process_one(self.swarm))
        current = self.ask(prompt,"multi")["commissions"]
        self.assertEqual({c["status"] for c in current},{"launched"})
        with self.swarm._connection() as db:
            hits = {(r[0],r[1]) for r in db.execute("SELECT owner_commission,json_extract(persona,'$.id') FROM runs")}
        self.assertEqual(hits,{(r["id"],r["desk_id"]) for r in current})

    def test_multi_desk_plan_is_atomic_if_any_target_is_unavailable(self):
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE personas SET enabled=0 WHERE id='tanenbaum-lab'")
        requested = "Have Core Watch inspect the claim and Tanenbaum Lab write a beginner exercise"
        # An unrecognized action in either clause also asks for clarification with no dispatch.
        uncertain = self.ask(requested,"ambiguous")
        self.assertEqual(uncertain["commissions"],[])
        known = self.ask(requested.replace("inspect", "review"),"paused")
        self.assertEqual(known["commissions"],[])
        self.assertIn("enabled live desk",known["reply"]["text"])
        self.assertEqual(manager.state(self.path)["commissions"],[])

    def test_unnamed_owner_directives_route_by_actual_beat_without_model(self):
        with patch.object(self.swarm,"model_available",return_value=False), \
                patch.object(self.swarm,"_request",side_effect=AssertionError("Routing spent")):
            core = self.ask("Research the assumptions behind post-quantum ChainLocks","unnamed-core")
            lab = self.ask("Have the team build a newcomer walkthrough for zkSYS wallets","unnamed-lab")
            inquiry = self.ask("What is Core Watch working on?", "question")
        self.assertEqual(core["commission"]["desk_id"],"core-watch")
        self.assertEqual(lab["commission"]["desk_id"],"tanenbaum-lab")
        self.assertIn("post-quantum ChainLocks",core["commission"]["topic"])
        self.assertEqual(inquiry["commissions"],[])
        self.assertEqual(inquiry["reply"]["links"][0]["id"],"core-watch")

    def test_targeted_lookup_and_followup_use_exact_live_failure_and_refs(self):
        run_id = self.swarm.create_run("AuxPoW reviewer walkthrough",1,"openai")
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET status='failed',error='Coordinator schema mismatch.',updated_at=? WHERE id=?",(1,run_id))
            db.execute("UPDATE tasks SET status='failed',error='Invalid research question.',model_tier='analyst' WHERE run_id=?",(run_id,))
        with patch.object(self.swarm,"_request",side_effect=AssertionError("Known fact spent")):
            initial = self.ask(f"What happened to {run_id}?","known-run")
            followed = self.ask("Why did that stall?","follow-run")
        self.assertIn("Coordinator schema mismatch",initial["reply"]["text"])
        self.assertNotIn("Invalid research question",initial["reply"]["text"])
        self.assertIn("Coordinator schema mismatch",followed["reply"]["text"])
        self.assertEqual(followed["reply"]["links"][0]["id"],run_id)
        self.assertEqual(followed["commissions"],[])

    def test_steering_saved_once_and_held_run_is_redacted(self):
        run_id = self.swarm.create_run("Run subject that should be hidden",1,"openai")
        prompt = f"Steer {run_id}: Distinguish the target check from Bitcoin chain inclusion."
        first = self.ask(prompt,"steer")
        self.assertIn("Direction saved",first["reply"]["text"])
        self.assertEqual(first,self.ask(prompt,"steer"))
        followup = self.ask("Steer that campaign to keep both tests visible.","steer-followup")
        self.assertIn("Direction saved",followup["reply"]["text"])
        self.assertEqual(followup["reply"]["links"][0]["id"],run_id)
        with self.swarm._connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_interjections WHERE run_id=?",(run_id,)).fetchone()[0],2)
        triage.flag(self.path,"Private report","Owner has a confidential observation to review.",run_id)
        hidden = manager.state(self.path)
        self.assertNotIn(run_id,json.dumps(hidden["conversation"]))
        self.assertNotIn("Run subject that should be hidden",json.dumps(hidden))
        denied = self.ask(prompt,"new-steer")
        self.assertIn("private hold",denied["reply"]["text"])
        self.assertNotIn(run_id,json.dumps(denied))

    def test_retry_after_dispatch_commit_reuses_same_campaign(self):
        receipt = manager.dispatch(self.swarm,desk_id="core-watch",topic="Explain Syscoin AuxPoW validation",
                                   count=2,mode="openai",request_id="detached-manager-receipt")
        run_id = manager_dispatch.dispatch_owner_commission(self.swarm, "core-watch", receipt["topic"],2,"openai",receipt["id"])
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE manager_commissions SET status='launching',deadline=? WHERE id=?",(time.time()-1,receipt["id"]))
        self.assertTrue(manager.process_one(self.swarm))
        row = manager.state(self.path)["commissions"][0]
        self.assertEqual((row["run_id"],row["status"]),(run_id,"launched"))
        with self.swarm._connection() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs WHERE owner_commission=?",(receipt["id"],)).fetchone()[0],1)

    def test_optional_model_cannot_turn_read_only_question_into_assignment(self):
        malicious = {"action":"commission","reply":"","desk_id":"core-watch","topic":"Should we make an episode?"}
        with patch.object(self.swarm,"_request",return_value=(malicious,(10,3))) as request:
            response = self.ask("Should we make an episode?","no-inferred-side-effect")
        request.assert_called_once()
        self.assertEqual(response["commissions"],[])
        self.assertEqual(manager.state(self.path)["commissions"],[])
