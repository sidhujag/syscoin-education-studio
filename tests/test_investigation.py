"""Exercise the research lifecycle at the provider boundary using literal source passages."""
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from studio import investigation, operations, outreach
from studio.__main__ import Handler, Studio
from studio.swarm import INVESTIGATION, StepError

QUESTION = "Does Syscoin merge mining establish Bitcoin inclusion?"
ANSWER = "Check the parent block against the Bitcoin chain separately."


class Investigation(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict("os.environ", {"STUDIO_MODEL_PROVIDER": "api", "HOME": str(self.root)}, clear=True))
        self.enterContext(patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("No live requests")))
        self.app = Studio(self.root, 3)
        self.swarm = self.app.swarm
        self.swarm.model_configured = self.swarm.model_available = lambda: True
        self.swarm.model_status = lambda: {"provider": "api", "configured": True, "available": True}
        self.swarm._planning = lambda _: {}
        self.swarm._request = self.model
        self.calls = []
        self.objections = []
        self.outcome = "supported"

    def model(self, role, model, context, *args, **kwargs):
        self.calls.append((role, context))
        if role == "coordinator":
            raw = {"mission": {"decision": "proceed", "reason": "Explain Syscoin."},
                   "objective": QUESTION, "lenses": [
                       {"title": text, "question": text, "source_ids": ["auxpow-core"],
                        "tool": "source_lookup", "model_tier": "worker", "model_reason": "One source."}
                       for text in ("Check work", "Check inclusion")]}
        elif role == "researcher":
            raw = {"finding": ANSWER, "caveat": "Check Bitcoin independently.",
                   "evidence_id": next(iter(context["evidence_spans"])), "source_ids": ["auxpow-core"],
                   "needs_private_review": False, "owner_handoff": None, "followup": None}
        elif role in ("analyst", "revision_analyst"):
            passage = next(e for e in context["evidence"] if e["id"].startswith("P") and e["source_id"] == "auxpow-core")
            raw = {"outcome": self.outcome, "answer": ANSWER, "counterpoint": "Both checks can pass.",
                   "steps": [{"kind": "fact", "text": "Syscoin checks work.", "evidence_ids": ["E1"]},
                             {"kind": "inference", "text": ANSWER, "evidence_ids": [passage["id"]]}],
                   "limit": "A valid proof of work does not establish inclusion.", "next_check": ANSWER}
        elif role == "reviewer":
            note = self.objections.pop(0) if self.objections else None
            raw = {"verdict": "revise" if note else "approve", "note": note or "The limit is explicit."}
        else:
            raise AssertionError(role)
        return raw, (21, 8)

    def start(self, topic=QUESTION, key=None):
        return self.swarm.create_run(topic, 4, "openai", presentation_format=INVESTIGATION, client_request=key)

    def row(self, ident):
        with self.swarm._connection() as db:
            return dict(db.execute("SELECT * FROM runs WHERE id=?", (ident,)).fetchone())

    def settle(self, ident):
        for _ in range(20):
            if not self.swarm.tick():
                break
        row = self.row(ident)
        return row["status"], json.loads(row["result"] or "{}")

    def test_bitcoin_and_syscoin_target_checks_survive_source_selection(self):
        topic = "Can one miner earn both BTC and SYS with the same hashing work?"
        run = self.swarm.create_run(topic, 3, "openai", presentation_format=INVESTIGATION)
        with self.swarm._connection() as db:
            entries = json.loads(db.execute("SELECT catalog FROM runs WHERE id=?", (run,)).fetchone()[0])
        self.assertLessEqual(len(entries), 12)
        for key in ("auxpow-core", "auxpow-target", "auxpow-validation", "bitcoin-payment", "bitcoin-mining"):
            self.assertIn(key, entries)
        self.assertIn("getParentBlockHash", entries["auxpow-target"]["excerpt"])
        self.assertIn("in_active_chain", entries["bitcoin-payment"]["excerpt"])

    def test_results_only_use_cited_frozen_passages_and_prior_limits(self):
        ident = self.start()
        status, result = self.settle(ident)
        self.assertEqual(status, "answered")
        self.assertTrue(result["reviewed"])
        self.assertEqual(len(result["reviews"]), 2)
        self.assertEqual(len(result["evidence"]), 2)
        catalog = json.loads(self.row(ident)["catalog"])
        self.assertIn("network-status", catalog)
        for item in result["evidence"]:
            self.assertIn(item["quote"], catalog[item["source_id"]]["excerpt"])
        self.assertTrue(outreach.eligible(self.swarm.db_path, ident))
        self.assertIsNone(self.row(ident)["editorial_parent"])
        other = self.start()
        self.swarm.tick()
        self.assertNotEqual(other, ident)
        prior = self.calls[-1][1]["prior_work"][0]
        self.assertEqual(prior["limit"], result["limit"])
        self.assertNotIn("answer", prior)
        self.assertNotIn("evidence", prior)

    def test_reviewers_are_blind_and_disagreements_require_a_new_check(self):
        self.objections = ["Name the network.", None]
        status, result = self.settle(self.start())
        self.assertEqual(status, "answered")
        self.assertEqual([r["verdict"] for r in result["reviews"]], ["approve"] * 2)
        checks = [c for r, c in self.calls if r == "reviewer"]
        self.assertEqual(len(checks), 4)
        self.assertTrue(all(not c["objections"] for c in checks))
        self.assertEqual(checks[0]["draft"], checks[1]["draft"])
        self.assertEqual(checks[2]["evidence"], checks[3]["evidence"])
        revision = next(c for r, c in self.calls if r == "revision_analyst")
        self.assertEqual(revision["objections"][0]["note"], "Name the network.")

    def test_repeated_objection_stops_early_and_blocks_outreach(self):
        self.objections = ["Missing the limit.", None] * 4
        run = self.start()
        status, result = self.settle(run)
        self.assertEqual(status, "unresolved")
        self.assertIn("Missing the limit.", result["limit"])
        self.assertFalse(outreach.eligible(self.swarm.db_path, run))
        self.assertEqual(sum(r == "revision_analyst" for r, _ in self.calls), 1)
        self.start()
        self.swarm.tick()
        lead = self.calls[-1][1]["prior_work"][0]
        self.assertEqual(set(lead), {"question", "limit", "next_check"})
        self.assertIn("Missing the limit.", lead["limit"])

    def test_approved_open_question_is_still_not_a_public_answer(self):
        self.outcome = "open"
        run = self.start()
        status, result = self.settle(run)
        self.assertEqual(status, "unresolved")
        self.assertTrue(result["reviewed"])
        self.assertFalse(outreach.eligible(self.swarm.db_path, run))

    def test_an_answer_must_reference_the_requested_snapshot(self):
        _, result = self.settle(self.start())
        records = result["evidence"]
        for kind in ("pull-", "observation-"):
            context = {"evidence": [*records, {"id": "P100.1", "source_id": kind + "specific"}]}
            with self.assertRaises(StepError):
                investigation.validate("analyst", context, result)
        result["steps"][0]["evidence_ids"] = ["unknown"]
        with self.assertRaises(StepError):
            investigation.validate("analyst", {"evidence": records}, result)

    def test_frozen_network_reading_excludes_local_operator_report(self):
        sample = {"status": "warning", "observed_at": int(time.time()), "head": 123}
        with patch.object(operations, "state", return_value={
            "enabled": True, "checked_at": int(time.time()), "checks": [
                {**sample, "id": "bridge_routes", "detail": "USDC paused."},
                {**sample, "id": "validators", "detail": "Private observation."}]}):
            ident = self.start("Investigate why the Syscoin bridge is paused.")
        catalog = self.row(ident)["catalog"]
        self.assertIn("USDC paused.", catalog)
        self.assertNotIn("Private observation", catalog)
        self.swarm.tick()
        self.assertIn("observation-bridge-routes", self.calls[0][1]["catalog"])

    def test_queued_investigation_with_an_archived_pause_observation_stops_before_provider_call(self):
        ident = self.start("Investigate why the Syscoin bridge is paused.")
        catalog = json.loads(self.row(ident)["catalog"])
        sid = "observation-bridge-routes"
        catalog[sid] = {"id": sid, "title": "Sepolia to Tanenbaum pause flags", "summary": "USDC paused."}
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE runs SET catalog=? WHERE id=?", (json.dumps(catalog), ident))
        self.assertTrue(self.swarm.tick())
        run = self.row(ident)
        self.assertEqual((run["status"], run["api_calls"]), ("failed", 0))
        self.assertIn("older bridge controls", run["error"])
        self.assertEqual(json.loads(run["catalog"])[sid], catalog[sid])
        self.assertEqual(self.calls, [])

    def test_waiting_head_is_evidence_of_an_observation_not_an_outage(self):
        sample = {"observed_at": int(time.time()), "head": 12003}
        with patch.object(operations, "state", return_value={
            "enabled": True, "checked_at": sample["observed_at"], "checks": [
                {**sample, "id": "zksys_head", "detail": "block age 21h", "status": "waiting"},
                {**sample, "id": "zksys_rpc", "detail": "chain 57057", "status": "healthy"},
                {**sample, "id": "zksys_explorer", "detail": "Old reading", "status": "stale"},
                {**sample, "id": "bridge_routes", "detail": "USDC paused.", "status": "warning"},
                {**sample, "id": "sequencer", "detail": "Private observation.", "status": "warning"}]}):
            question = "Investigate why the zkSYS sequencer is not advancing."
            entries = investigation.scope_sources(self.swarm.db_path, question, {})
            wrong = investigation.scope_sources(self.swarm.db_path, "Why is the mainnet bridge paused?", {})
        self.assertEqual(set(entries), {"observation-zksys-head", "observation-zksys-rpc"})
        self.assertIn("21h", entries["observation-zksys-head"]["excerpt"])
        self.assertIn("idle testnet", entries["observation-zksys-head"]["excerpt"])
        self.assertFalse(wrong)

    def test_route_evidence_matches_direction_and_rejects_expired_observations(self):
        now = int(time.time())
        outbound = {"id": "bridge_reverse", "status": "stale", "observed_at": now,
                    "head": 111, "detail": "Stale Sepolia block. Current pause settings are unknown."}
        inbound = {"id": "bridge_routes", "status": "healthy", "observed_at": now,
                   "head": 222, "detail": "USDC unpaused."}
        with patch.object(operations, "state", return_value={
                "enabled": True, "checked_at": now, "checks": [inbound, outbound]}):
            def sources(question):
                return investigation.scope_sources(self.swarm.db_path, question, {})
            entries = sources("Why is the outbound Sepolia bridge stalled?")
            self.assertEqual(set(entries), {"observation-bridge-reverse"})
            self.assertIn("Current pause settings are unknown", entries["observation-bridge-reverse"]["excerpt"])
            self.assertEqual(set(sources("Why is the bridge from Sepolia paused?")), {"observation-bridge-routes"})
            self.assertEqual(len(sources("Is the bridge paused both ways?")), 2)
            outbound["observed_at"] = now - operations.STALE_AFTER - 1
            self.assertEqual(sources("Why is the bridge from Tanenbaum to Sepolia stalled?"), {})

    def test_genesis_is_not_a_gateway_signal(self):
        now = int(time.time())
        item = {"id": "zksys_head", "detail": "Block 90", "observed_at": now, "head": 90, "status": "healthy"}
        with patch.object(operations, "state", return_value={"enabled": True, "checked_at": now, "checks": [item]}):
            self.assertFalse(investigation.scope_sources(self.swarm.db_path, "Why is the Gateway sequencer down?", {}))
            mixed = investigation.scope_sources(self.swarm.db_path, "Are the Gateway and zkSYS sequencers healthy?", {})
            self.assertIn("Gateway health is unknown", mixed["observation-zksys-head"]["excerpt"])

    def test_cancel_during_lookup_and_cancel_before_result_are_final(self):
        for stage in ("preparation", "inference"):
            arrived, proceed = Event(), Event()
            ident = self.start()
            self.swarm.tick()
            calls = len(self.calls)
            def wait_then_resume(*args, **kwargs):
                arrived.set()
                self.assertTrue(proceed.wait(4))
                if stage == "preparation":
                    return {"status": "offline"}
                raw, usage = self.model(*args, **kwargs)
                raw["owner_handoff"] = {"question": "A late handoff", "reason": "No longer needed.", "category": "expert"}
                return raw, usage
            with ThreadPoolExecutor(max_workers=1) as pool, patch.object(
                    self.swarm, "_invoke" if stage == "preparation" else "_request", side_effect=wait_then_resume
                    ), patch("studio.attention.enqueue") as enqueue:
                running = pool.submit(self.swarm.tick)
                try:
                    self.assertTrue(arrived.wait(4))
                    self.swarm.stop_investigation(ident)
                finally:
                    proceed.set()
                self.assertTrue(running.result(4))
                enqueue.assert_not_called()
            self.assertEqual(self.row(ident)["status"], "cancelled")
            self.assertEqual(len(self.calls), calls + int(stage == "inference"))
            self.assertFalse(self.swarm.tick())
            with self.swarm._connection() as db:
                usage = db.execute("SELECT sum(input_tokens),sum(output_tokens) FROM tasks WHERE run_id=?",
                                   (ident,)).fetchone()
            self.assertEqual(tuple(usage), (42, 16) if stage == "inference" else (21, 8))

    def test_restarting_without_capacity_preserves_queue(self):
        ident = self.start()
        another = Studio(self.root, 1).swarm
        with patch.object(another, "model_available", return_value=False):
            self.assertFalse(another.tick())
            self.assertEqual(self.row(ident)["api_calls"], 0)
        self.assertEqual(self.settle(ident)[0], "answered")

    def test_http_local_answers_cannot_create_work_and_explicit_retry_is_idempotent(self):
        server = self.enterContext(ThreadingHTTPServer(("127.0.0.1", 0), Handler))
        server.app = self.app
        thread = Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        self.addCleanup(server.shutdown)
        def post(path, request):
            client = HTTPConnection("127.0.0.1", server.server_port, timeout=5)
            try:
                client.request("POST", path, json.dumps(request), {"Content-Type": "application/json"})
                response = client.getresponse()
                return response.status, json.loads(response.read())
            finally:
                client.close()
        for text, source in (("Is the zkSYS bridge paused?", "operations"), ("What is new upstream?", "research"),
                             ("Can you explain Syscoin merge mining?", None)):
            self.assertEqual(post("/api/ask", {"topic": text})[1]["source"], source)
        self.assertFalse(self.swarm.snapshot()["runs"])
        data = {"topic": QUESTION, "count": 4, "mode": "openai", "request_id": uuid4().hex,
                "presentation_format": INVESTIGATION}
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = {body["id"] for code, body in pool.map(lambda _: post("/api/runs", data), range(4)) if code == 201}
        self.assertEqual(len(ids), 1)
        self.assertEqual(post("/api/runs", {**data, "count": 8})[0], 400)
        self.assertEqual(len(self.swarm.snapshot()["runs"]), 1)
        self.assertFalse(self.calls)
