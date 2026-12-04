import concurrent.futures
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio.swarm import Swarm


class SwarmTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        self.database = self.directory / "studio.db"
        self.sources = self.directory / "sources"
        self.sources.mkdir()
        self.catalog = []
        for index in range(4):
            source_id = f"source-{index}"
            excerpt = (
                f"Source {index} documents an explicitly limited mechanism.\n"
                f"Finding {index} can be checked against the selected reference.\n"
            )
            path = f"{source_id}.md"
            (self.sources / path).write_text(excerpt, encoding="utf-8")
            self.catalog.append({
                "id": source_id,
                "title": f"Mechanism {index}",
                "status": "released" if index < 2 else "research proposal",
                "summary": f"Finding {index} describes a scoped property.",
                "url": f"https://example.test/{source_id}",
                "path": path,
            })
        self.write_catalog()
        self.swarm = Swarm(self.database, self.sources)

    def write_catalog(self):
        (self.sources / "catalog.json").write_text(json.dumps(self.catalog), encoding="utf-8")

    def drain(self, swarm=None):
        swarm = swarm or self.swarm
        for _ in range(150):
            if not swarm.tick():
                return
        self.fail("Queue did not drain.")

    def test_parallel_hundred_assignment_offline_run(self):
        run_id = self.swarm.create_run("One hash, two networks", 100, "demo")

        def worker():
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                if not self.swarm.tick():
                    with self.swarm._connection() as db:
                        state = db.execute("SELECT status FROM runs WHERE id=?", (run_id,)).fetchone()[0]
                    if state in ("done", "failed"):
                        return
                    time.sleep(0.004)
            self.fail("Concurrent demo did not finish.")

        with patch("urllib.request.OpenerDirector.open", side_effect=AssertionError("Demo hit the network.")):
            with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
                for future in [pool.submit(worker) for _ in range(8)]:
                    future.result()
        state = self.swarm.snapshot()
        run = state["runs"][0]
        self.assertEqual(run["id"], run_id)
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["api_calls"], 0)
        self.assertEqual(run["done"], 106)
        self.assertEqual(run["total"], 106)
        researchers = [row for row in state["tasks"] if row["role"] == "researcher"]
        self.assertEqual(len(researchers), 100)
        self.assertEqual(len({row["title"] for row in researchers}), 100)
        self.assertEqual({row["attempts"] for row in state["tasks"]}, {1})
        self.assertTrue(all(row["result"]["tool_receipt"]["status"] == "offline" for row in researchers))
        result = run["result"]
        self.assertEqual(result["title"], "One hash, two networks")
        self.assertEqual(set(result["social"]), {"x", "instagram"})
        self.assertTrue(result["next_question"].endswith("?"))
        self.assertEqual({source["id"] for source in result["sources"]}, {source["id"] for source in self.catalog})
        self.assertTrue(all("Source status:" in scene["explanation"] for scene in result["slides"]))
        self.assertEqual({scene["interaction"]["kind"] for scene in result["slides"]}, {"sequence", "compare", "checkpoint"})
        self.assertTrue(all(len(scene["interaction"]["states"]) == 2 for scene in result["slides"]))
        self.assertEqual([row["role"] for row in state["tasks"][-4:]], ["critic", "revision", "critic", "delivery"])

    def test_restart_recovers_expired_lease_and_frozen_sources(self):
        self.swarm.create_run("Queue recovery", 3, "demo")
        abandoned = self.swarm._claim()
        with self.swarm._connection(write=True) as db:
            db.execute("UPDATE tasks SET lease_until=0 WHERE id=?", (abandoned["id"],))
        self.catalog[0]["summary"] = "Changed later."
        self.write_catalog()
        restored = Swarm(self.database, self.sources)
        self.drain(restored)
        state = restored.snapshot()
        self.assertEqual(state["runs"][0]["status"], "done")
        self.assertEqual(state["tasks"][0]["attempts"], 2)
        self.assertIn("Source status", state["runs"][0]["result"]["slides"][0]["explanation"])
        self.assertNotIn("Changed later", json.dumps(state["runs"][0]["result"]))
        self.assertTrue(any("lease expired" in event["message"] for event in state["events"]))

    def test_unknown_source_and_unmatched_quotes_fail_delivery(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "local-test-credential"}):
            self.swarm.create_run("Unverifiable result", 2, "openai")

            def mocked_provider(task, context):
                result = self.swarm._local(task, context)
                if task["role"] == "researcher":
                    if context["payload"]["assignment"] == 1:
                        result["source_ids"] = ["invented-source"]
                    else:
                        result["evidence_quote"] = "This quote does not occur anywhere."
                return result, (50, 13)

            with patch.object(self.swarm, "_openai", side_effect=mocked_provider):
                self.drain()
        run = self.swarm.snapshot()["runs"][0]
        self.assertEqual(run["status"], "failed")
        self.assertEqual(run["failed"], 2)
        self.assertEqual(run["input_tokens"], 150)
        self.assertIsNone(run["result"])
        self.assertNotIn("local-test-credential", json.dumps(self.swarm.snapshot()))

    def test_live_mode_routes_dynamic_tools_and_records_usage(self):
        seen = []
        fake_capabilities = SimpleNamespace(
            planning_context=lambda db, mode, topic: {
                "feedback": "Check source status",
                "tools": {"source_lookup": {}, "git_refs": {}},
            },
            manifest=lambda: {"source_lookup": {}, "git_refs": {}},
            invoke=lambda tool, topic, question, sources: {
                "observed_url": "https://example.test/tool",
                "status": "ok",
                "access_token": "must-not-appear",
            },
        )

        def mocked_provider(task, context):
            seen.append(task["role"])
            result = self.swarm._local(task, context)
            if task["role"] == "coordinator":
                self.assertEqual(context["planning"]["feedback"], "Check source status")
                for lens in result["lenses"]:
                    lens["tool"] = "git_refs"
            if task["role"] == "critic":
                self.assertEqual(context["planning"]["feedback"], "Check source status")
                self.assertTrue(all("tool_receipt" not in report for report in context["evidence"]))
            if task["role"] == "researcher":
                self.assertEqual(context["tool_receipt"]["tool"], "git_refs")
            return result, (22, 9)

        with patch.dict(os.environ, {"OPENAI_API_KEY": "fake"}):
            with patch.dict("sys.modules", {"studio.capabilities": fake_capabilities}):
                with patch.object(self.swarm, "_openai", side_effect=mocked_provider):
                    self.swarm.create_run("Use a specifically scoped capability", 4, "openai")
                    self.drain()
        state = self.swarm.snapshot()
        run = state["runs"][0]
        self.assertEqual(run["status"], "done", run["error"])
        self.assertEqual(run["api_calls"], len(seen))
        self.assertEqual(run["input_tokens"], len(seen) * 22)
        researchers = [row for row in state["tasks"] if row["role"] == "researcher"]
        self.assertTrue(all(row["result"]["tool_receipt"]["status"] == "ok" for row in researchers))
        self.assertTrue(all(row["model"] == self.swarm.models["worker"] for row in researchers))
        self.assertNotIn("must-not-appear", json.dumps(state))

    def test_catalog_cannot_read_an_out_of_scope_source(self):
        (self.directory / "private.md").write_text("Do not include this file in a run.")
        self.catalog[0]["path"] = "../private.md"
        self.write_catalog()
        with self.assertRaises(ValueError):
            Swarm(self.database, self.sources)

    def test_slide_interactions_must_use_verified_source_links(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": "fake"}):
            self.swarm.create_run("Check a generated diagram", 3, "openai")

            def mocked_provider(task, context):
                result = self.swarm._local(task, context)
                if task["role"] == "synthesis":
                    result["slides"][0]["interaction"]["states"][0]["detail"] = (
                        "Additional evidence at https://example.test/fabricated."
                    )
                return result, (5, 5)

            with patch.object(self.swarm, "_openai", side_effect=mocked_provider):
                self.drain()
        run = self.swarm.snapshot()["runs"][0]
        self.assertEqual(run["status"], "failed")
        self.assertIn("outside its verified source catalog", run["error"])
        self.assertIsNone(run["result"])

    def test_persona_remains_frozen_across_the_entire_run(self):
        persona = {
            "id": "core-watch",
            "name": "Core Watch",
            "voice": "Candid and specific",
            "beat": "Syscoin releases",
            "decision": "field notes",
            "reason": "A new source qualifies an earlier claim.",
        }
        self.swarm.create_run("Watch the release boundary", 3, "demo", persona=persona)
        persona["voice"] = "Changed after the run started"
        with patch.object(self.swarm, "_local", wraps=self.swarm._local) as local:
            self.drain()
        run = self.swarm.snapshot()["runs"][0]
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["persona"]["voice"], "Candid and specific")
        self.assertTrue(all(call.args[1]["persona"] == run["persona"] for call in local.call_args_list))

    def test_persona_decisions_use_the_bounded_analyst_transport(self):
        with patch.object(self.swarm, "_request", return_value=({"decision": "idle"}, (6, 2))) as request:
            decision = self.swarm.persona_decision({"beat": "Core"}, {"type": "object"}, "Choose a topic.")
        self.assertEqual(decision, ({"decision": "idle"}, 6, 2))
        self.assertEqual(request.call_args.args[1], self.swarm.models["analyst"])
        self.assertEqual(request.call_args.kwargs["output_tokens"], 1600)
        self.assertEqual(request.call_args.kwargs["effort"], "low")
        self.assertEqual(self.swarm.snapshot()["runs"], [])

    def test_run_scoped_release_evidence_is_frozen_and_citeable(self):
        release = {
            "id": "core-release-receipt",
            "title": "Core release 9.9.9",
            "url": "https://github.com/syscoin/syscoin/releases/tag/v9.9.9",
            "status": "official release fixture",
            "summary": "The release fixture documents an explicit operational constraint.",
            "excerpt": "The release fixture documents an explicit operational constraint.",
        }
        self.swarm.create_run("Core release 9.9.9 findings", 12, "demo", extra_sources=[release])
        frozen = release["excerpt"]
        release["excerpt"] = "Changed after the campaign was created."
        self.drain()
        run = self.swarm.snapshot()["runs"][0]
        self.assertEqual(run["status"], "done")
        self.assertEqual(run["extra_sources"][0]["excerpt"], frozen)
        self.assertIn(release["id"], {item["id"] for item in run["result"]["sources"]})
        with self.assertRaises(ValueError):
            self.swarm.create_run(
                "Invalid release", 1, "demo",
                extra_sources=[{**release, "url": "https://github.com/external/syscoin/releases/tag/v9.9.9"}],
            )
        with self.assertRaises(ValueError):
            self.swarm.create_run("Too many sources", 1, "demo", extra_sources=[release] * 3)
        with self.assertRaises(ValueError):
            self.swarm.create_run(
                "Traversal source", 1, "demo",
                extra_sources=[{**release, "url": "https://github.com/syscoin/syscoin/%2e%2e/%2e%2e/external"}],
            )

    def test_snapshot_includes_an_older_deep_link_and_its_records(self):
        first = self.swarm.create_run("First research episode", 1, "demo")
        self.drain()
        for index in range(8):
            recent = self.swarm.create_run(f"Recent research episode {index}", 1, "demo")
            self.drain()
        with self.swarm._connection(write=True) as db:
            for _ in range(160):
                self.swarm._event(db, recent, None, "Test a busy recent campaign.")
        self.assertNotIn(first, {run["id"] for run in self.swarm.snapshot()["runs"]})
        state = self.swarm.snapshot(run_id=first)
        self.assertIn(first, {run["id"] for run in state["runs"]})
        self.assertIn(first, {task["run_id"] for task in state["tasks"]})
        self.assertIn(first, {event["run_id"] for event in state["events"]})


if __name__ == "__main__":
    unittest.main()
