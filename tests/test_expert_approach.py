import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from studio import attention, capabilities, personas
from studio.expert_approach import public_reasoning_patterns
from studio.swarm import REASONING_ROLES, Swarm

ROOT = Path(__file__).resolve().parents[1]
OWNER_ONLY = "Privately approved owner phrasing 52505"
PUBLIC = {
    "title": "A public engineering discussion",
    "approach": "Compare rival explanations for one observation.",
    "url": "https://x.com/realSidhuJag/status/1960779799171199094",
    "context": "A historical design exchange.",
    "extra_private_field": OWNER_ONLY,
}


class ExpertApproachTests(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "studio.sqlite"
        self.swarm = Swarm(self.path, ROOT / "sources")
        capabilities.init(self.path)
        personas.init(self.path)
        attention.set_voice(self.path, OWNER_ONLY)
        saved = attention.enqueue(self.path, event_key="voice", title="Editorial preference", body="An owner-defined preference.")
        attention.act(self.path, saved, "resolve", note=OWNER_ONLY+" signed example", save_voice=True)
        self.addCleanup(patch.stopall)
        patch.dict("os.environ", {"OPENAI_API_KEY": "test-placeholder"}).start()

    def test_curated_resource_is_attributed_and_bounded_public_fields_only(self):
        real = public_reasoning_patterns()
        self.assertTrue(real, "The curated public resource is missing.")
        self.assertLessEqual(len(real), 6)
        for row in real:
            self.assertEqual(set(row), {"title","approach","url","context"})
            self.assertTrue(row["url"].startswith("https://"))
        with patch("studio.expert_approach.examples", return_value=[
            PUBLIC, {**PUBLIC, "url": "file:///private/example"}, {**PUBLIC,"url":"https://x.com/other/status/1960779799171199094"},
            {**PUBLIC,"url":PUBLIC["url"]+"?source=elsewhere"},
            *[{**PUBLIC, "context": "a"*700} for _ in range(9)],
        ]):
            exposed = public_reasoning_patterns()
            self.assertEqual(exposed, attention.get_voice(self.path)["public_reasoning_examples"])
        self.assertNotIn(OWNER_ONLY, json.dumps(exposed))
        self.assertLessEqual(len(exposed), 6)
        self.assertLessEqual(max(len(row["context"]) for row in exposed),360)
        self.assertTrue(all(row["url"]==PUBLIC["url"] for row in exposed))

    def test_live_education_stages_apply_methods_without_moving_them_into_evidence(self):
        inputs = {}
        def answer(name, model, context, schema, instructions, **kwargs):
            inputs[name] = (context,instructions)
            return self.swarm._local({"role":name},context),(6,2)
        with patch("studio.expert_approach.examples", return_value=[PUBLIC]), patch.object(self.swarm,"_request",side_effect=answer):
            self.swarm.create_run("How does Syscoin verify a parent header?",2,"openai")
            while self.swarm.tick():
                pass
        output=self.swarm.snapshot()["runs"][0]
        self.assertEqual(output["status"],"done",output["error"])
        for role in REASONING_ROLES:
            ctx,instructions=inputs[role]
            self.assertEqual(ctx["public_reasoning_patterns"][0]["url"],PUBLIC["url"])
            self.assertNotIn(OWNER_ONLY,json.dumps(ctx))
            self.assertIn(REASONING_ROLES[role],instructions)
            if "catalog" in ctx:self.assertNotIn(PUBLIC["url"],json.dumps(ctx["catalog"]))
            if "source" in ctx:self.assertNotIn(PUBLIC["url"],json.dumps(ctx["source"]))
        self.assertNotIn("public_reasoning_patterns",inputs["coordinator"][0])
        self.assertNotIn(PUBLIC["url"],json.dumps(output["result"]))

    def test_live_editors_keep_their_own_voices_and_refer_owner_judgment_privately(self):
        captures=[]
        def choose(ctx,schema,instructions):
            captures.append((ctx,instructions))
            return {"action":"idle","subject":"A personal judgment","reason":"The owner must decide this.",
                    "note":"","source_ids":[],"owner_handoff":{"category":"personal_voice",
                    "question":"What is the owner’s own view?","reason":"No consent or public evidence for an attributed position."}},5,2
        with patch.object(personas,"_public_json",side_effect=OSError("offline")), patch.object(self.swarm,"persona_decision",side_effect=choose), patch("studio.expert_approach.examples",return_value=[PUBLIC]):
            for persona_id in ("core-watch","tanenbaum-lab"):
                self.assertEqual(personas.check(self.swarm,persona_id,"openai")["action"],"idle")
        self.assertNotEqual(captures[0][0]["desk"]["voice"],captures[1][0]["desk"]["voice"])
        for ctx,instructions in captures:
            self.assertEqual(ctx["public_reasoning_patterns"][0]["approach"],PUBLIC["approach"])
            self.assertNotIn(OWNER_ONLY,json.dumps(ctx))
            self.assertNotIn(PUBLIC["url"],json.dumps(ctx["signals"]))
            self.assertIn("Never invent his personal position",instructions)
        self.assertTrue(any(item["origin"]=="swarm" for item in attention.list_items(self.path)))

    def test_offline_fixture_and_private_classifier_do_not_receive_the_public_style_guide(self):
        with patch("studio.expert_approach.examples",side_effect=AssertionError("Style resource should not be used here")):
            self.swarm.create_run("Explain a Syscoin transaction.",2,"demo")
            while self.swarm.tick():
                pass
            self.assertNotEqual(personas.check(self.swarm,"core-watch","demo")["action"],"error")
            with patch.object(self.swarm,"_request",return_value=({},(0,0))) as transport:
                self.swarm.persona_decision({"private-purpose":"routing"},{},"private classifier")
                self.assertNotIn("public_reasoning_patterns",transport.call_args.args[2])


if __name__=="__main__":
    unittest.main()
