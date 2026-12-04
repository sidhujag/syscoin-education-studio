from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from studio import capabilities, interjections
from studio.swarm import MAX_RESEARCH, Swarm, StepError

ROOT=Path(__file__).resolve().parents[1]


class DynamicSwarmTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/"runs.sqlite"
        self.swarm=Swarm(self.path,ROOT/"sources");capabilities.init(self.path);interjections.init(self.path)
        self.key=patch.dict("os.environ",{"OPENAI_API_KEY":"unit-test-placeholder"})
        self.key.start();self.addCleanup(self.key.stop)

    def drain(self):
        for _ in range(170):
            if not self.swarm.tick():break
        else:self.fail("Queue exceeded hard budget")
        return self.swarm.snapshot()

    def test_demo_inclusion_gap_triggers_bounded_second_wave_with_parentage(self):
        ident=self.swarm.create_run("How does Syscoin merge-mining distinguish the parent target from Bitcoin inclusion?",10,"demo")
        with patch("urllib.request.OpenerDirector.open",side_effect=AssertionError("Demo contacted a provider")):
            state=self.drain()
        run=state["runs"][0];self.assertEqual((run["status"],run["api_calls"]),("done",0))
        workers=[t for t in state["tasks"] if t["role"]=="researcher"]
        followups=[t for t in workers if t["wave"]==2]
        replan=next(t for t in state["tasks"] if t["role"]=="replan")
        self.assertEqual(replan["result"]["decision"],"fanout");self.assertEqual(len(workers),10)
        self.assertEqual(len(followups),2)
        per_id={t["id"]:t for t in workers};self.assertEqual(len({t["question"] for t in followups}),2)
        for followup in followups:
            parent=per_id[followup["parent_id"]]
            self.assertEqual(parent["wave"],1)
            self.assertEqual(parent["result"]["followup"]["question"],followup["question"])
            self.assertEqual(followup["approved_by"],replan["id"]);self.assertTrue(followup["why"])
            self.assertIsNone(followup["result"]["followup"])
        self.assertTrue(any("fanout" in e["message"] for e in state["events"]))
        self.assertEqual(ident,run["id"])
        self.assertEqual((run["total"],run["done"]),(len(state["tasks"]),len(state["tasks"])))

    def test_live_planner_closes_unrelated_mission_without_worker_or_packet(self):
        def provider(task,ctx):
            self.assertEqual(task["role"],"coordinator")
            return {"mission":{"decision":"out_of_scope","reason":"A restaurant menu has no stated link to Syscoin education."},
                    "objective":"","lenses":[]},(10,8)
        self.swarm._openai=provider
        self.swarm.create_run("Write a restaurant menu",MAX_RESEARCH,"openai");state=self.drain()
        self.assertEqual([t["role"] for t in state["tasks"]],["coordinator"])
        run=state["runs"][0];self.assertEqual(run["status"],"closed");self.assertEqual(run["api_calls"],1)
        self.assertIsNone(run["result"]);self.assertIn("restaurant menu",run["error"])
        self.assertEqual((run["total"],run["done"]),(1,1))

    def test_one_live_replan_narrows_to_traced_gap_and_sees_operator_direction(self):
        seen=[];followup_notes=[]
        def provider(task,ctx):
            role=task["role"];seen.append(role);raw=self.swarm._local(task,ctx)
            if role=="researcher" and ctx["delegation"] and ctx["payload"]["wave"] == 1:
                index=ctx["payload"]["assignment"]
                raw["followup"]={"question":"Which Syscoin certificate authenticates roster view "+str(index)+"?",
                                 "reason":"The current source leaves the roster dependency open.","source_id":"pq-plan","tool":"source_lookup"}
            if role=="replan":
                self.assertEqual(ctx["remaining_slots"],2)
                self.assertEqual(ctx["operator_interjections"][-1]["body"],"Explain the testnet and mainnet distinction.")
                raw={"decision":"narrow","reason":"Only one source-backed roster gap matters for the Syscoin comparison.",
                     "parent_ids":[ctx["proposals"][0]["parent_id"]]}
            if role=="researcher" and ctx["payload"].get("wave")==2:
                followup_notes.extend(ctx["operator_interjections"])
            return raw,(8,3)
        self.swarm._openai=provider
        ident=self.swarm.create_run("Compare quantum-resistant signatures for Syscoin finality and agent coordination",11,"openai")
        self.assertTrue(self.swarm.tick());interjections.add(self.path,ident,"Explain the testnet and mainnet distinction.")
        state=self.drain();workers=[t for t in state["tasks"] if t["role"]=="researcher"]
        self.assertEqual(seen.count("replan"),1);self.assertEqual(len(workers),10);self.assertEqual(len(followup_notes),1)
        self.assertEqual(sum(t["wave"]==2 for t in workers),1);self.assertEqual(state["runs"][0]["status"],"done")

    def test_invalid_optional_proposal_is_ignored_and_replanner_can_stop(self):
        seen=[]
        def provider(task,ctx):
            role=task["role"];seen.append(role);raw=self.swarm._local(task,ctx)
            if role=="researcher":
                raw["followup"]={"question":"A new question","source_id":"nonexistent","tool":"external_scraper","reason":"Does not fit."}
            if role=="replan":
                self.assertEqual(ctx["proposals"],[])
                return {"decision":"stop","reason":"No distinct, eligible source-backed proposal.","parent_ids":[]},(7,1)
            return raw,(5,2)
        self.swarm._openai=provider
        self.swarm.create_run("How does the Syscoin wallet work?",5,"openai");state=self.drain()
        self.assertEqual(seen.count("researcher"),4);self.assertEqual(seen.count("replan"),1)
        self.assertEqual(state["runs"][0]["status"],"done")

    def test_new_evidence_can_call_another_coordinator_without_reusing_old_proposals(self):
        reviews = []
        def provider(task, context):
            raw = self.swarm._local(task, context)
            if task["role"] == "researcher" and context["delegation"]:
                wave = context["payload"]["wave"]
                raw["followup"] = {"question": f"Which Syscoin witness validates the field in stage {wave}?",
                                   "source_id": "pq-plan", "tool": "source_lookup",
                                   "reason": "The newly collected evidence exposes a different verification step."}
            if task["role"] == "replan":
                self.assertEqual(len(context["proposals"]), 1)
                self.assertEqual(set(range(1, len(reviews) + 2)),
                                 {finding["wave"] for finding in context["campaign_findings"]})
                self.assertTrue(all(finding["quote"] for finding in context["campaign_findings"]))
                proposal = context["proposals"][0]
                reviews.append(proposal["parent_id"])
                raw = {"decision": "narrow", "reason": "Investigate this newly identified verification step.",
                       "parent_ids": [proposal["parent_id"]]}
            return raw, (5, 2)
        self.swarm._openai = provider
        self.swarm.create_run("Explain how Syscoin finality votes are checked", 11, "openai")
        state = self.drain()
        workers = [task for task in state["tasks"] if task["role"] == "researcher"]
        self.assertEqual([9, 1, 1], [sum(task["wave"] == wave for task in workers) for wave in (1, 2, 3)])
        third = next(task for task in workers if task["wave"] == 3)
        self.assertEqual(reviews[-1], third["parent_id"])
        self.assertEqual(2, len(reviews))
        self.assertEqual("done", state["runs"][0]["status"])

    def test_ambiguous_replan_failure_resumes_synthesis_without_second_call(self):
        calls=[]
        def provider(task,ctx):
            calls.append(task["role"])
            if task["role"]=="replan":raise StepError("Incomplete group review",retryable=True)
            return self.swarm._local(task,ctx),(7,2)
        self.swarm._openai=provider
        self.swarm.create_run("Explore Syscoin proof and finality design",4,"openai");state=self.drain()
        self.assertEqual(calls.count("replan"),1);self.assertEqual(state["runs"][0]["status"],"done")
        self.assertTrue(any("Optional replanning failed" in e["message"] for e in state["events"]))

if __name__=="__main__":unittest.main()
