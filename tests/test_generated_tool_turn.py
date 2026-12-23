"""Hosted structured actions and discovery, real engine and scripted transport."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import replay_agent_tools as demo
from tests.tool_signatures import sign_release
from studio import agent_tools, agent_wasm, org_store as store
from tests import test_cloud_context as hosted, test_agent_tools as fixtures


def action(op, **fields):
    choice = dict(action=op, id="", version=0, name="", purpose="", input_type="", output_type="",
                  source="", cases=[], value="", reason="")
    return dict(choice, **fields)


def allow_engine(self, popen):
    # Permit just the local WebAssembly process in the existing offline harness.
    def isolated(command, **kwargs):
        self.assertEqual(command[1:5], ["-I", "-S", "-B", str(Path(agent_wasm.__file__).resolve())])
        self.assertEqual(kwargs["env"], {})
        return popen(command, **kwargs)
    self.enterContext(patch.object(subprocess, "Popen", side_effect=isolated))


class Hosted(TestCase):
    def setUp(self):
        popen = subprocess.Popen
        self.p = hosted.Packet()
        self.addCleanup(self.p.doCleanups)
        self.p.setUp()
        self.f = self.p.f
        allow_engine(self, popen)

    def respond(self, choose):
        base = hosted.wire.response
        def reply(result=None, **kwargs):
            if result is None:
                return base(**kwargs)
            return base(dict(result, agent_tool=choose(self.p.packets[-1])), **kwargs)
        self.enterContext(patch.object(hosted.wire, "response", reply))

    def release(self, *, publish=True):
        def request(name):
            return dict(objective="local-test", now=self.f.now, request_id=name)
        with store.database(self.f.path, write=True) as db:
            result = agent_tools.synthesize(db, "auxpow", "debug-tools", fixtures.TRAIN,
                                            purpose="Locate diagnostics", **request("new"))
            key = result["id"]
            agent_tools.submit(db, "auxpow", key, 1, now=self.f.now)
            agent_tools.evaluate(db, "protocol", key, 1, fixtures.BLIND, **request("test"))
            if publish:
                sign_release(db, "protocol", key, 1, now=self.f.now, reason="Both tests passed.")
            return key

    def lookup(self, query="@tools:diagnostics"):
        self.p.lookup = query
        def run(packet):
            cards = json.loads(packet["input"][-1]["output"]).get("agent_tools")
            if cards:
                tool, = cards
                self.assertEqual(tool["capabilities"], [])
                self.assertFalse({"source", "tests", "value", "examples"} & set(tool))
                return action("run", id=tool["id"], version=tool["version"], value="first{new value}")
        self.respond(run)

    def test_large_output_receipt_bound_to_caller_and_withdrawal(self):
        from studio import org_generated_tools as generated, org_lineage
        key = self.release()
        body = "label" * 400
        self.p.lookup = "@tools:diagnostics"
        self.respond(lambda packet: action("run", id=key, version=1, value="first{"+body+"}"))
        self.p.turn("marketing", question="Return the result")
        with store.database(self.f.path, write=True) as db:
            ref, = db.execute("SELECT ref FROM agent_tool_runs WHERE actor='marketing'").fetchone()
            path = "@tools:result:" + ref
            self.assertTrue(db.execute("SELECT 1 FROM org_events WHERE instr(body,?)>0", (path,)).fetchone())
            inputs = org_lineage.Inputs()
            author = store.member(db, "auxpow")
            client = store.member(db, "marketing")
            self.assertEqual(generated.lookup(db, author, path, {}, inputs, self.f.now), {})
            response = generated.lookup(db, client, path, {}, inputs, self.f.now)
            self.assertEqual(response["tool_result"]["value"], body)
            self.assertTrue(generated.current(db, inputs.generated_tools, self.f.now))
            agent_tools.withdraw(db, "protocol", key, 1, now=self.f.now, reason="Retest required.")
            self.assertFalse(generated.current(db, inputs.generated_tools, self.f.now))
            self.assertEqual(generated.lookup(db, client, path, {}, inputs, self.f.now), {})

    def test_hosted_lookup_and_exact_revision_without_author_test_cases(self):
        key = self.release()
        self.lookup()
        initial = self.p.turn("marketing", question="What did you find?")
        self.assertIn("agent_tool", initial["text"]["format"]["schema"]["properties"])
        self.assertNotIn("agent_tools", hosted.content(initial))
        self.assertEqual(len(self.p.packets), 2)
        self.assertNotIn("alpha", json.dumps(self.p.packets[1]["input"][-1]))
        row = self.f.one("SELECT actor,tool,version FROM agent_tool_runs WHERE phase='run'")
        self.assertEqual(tuple(row), ("marketing", key, 1))
        self.assertEqual(self.f.one("SELECT sum(charged) FROM org_turns")[0], 2)
        self.assertTrue(self.f.rows("SELECT 1 FROM org_events WHERE member_id='marketing' AND body LIKE '%new value%'"))

    def test_upstream_manager_inspects_source_and_requests_revision(self):
        from studio import org_generated_tools as generated, org_lineage
        key = self.release(publish=False)
        query = "@tools:source:" + key + ":1"
        pins = org_lineage.Inputs()
        with store.database(self.f.path) as db:
            for other in ("marketing", "engineering", "coordinator"):
                self.assertFalse(generated.lookup(db, store.member(db, other), query, {}, pins, self.f.now))
            review = generated.lookup(db, store.member(db, "protocol"), query, {}, pins, self.f.now)
            self.assertIn("source", review["review_source"])
            self.assertNotIn("tests", review["review_source"])
            self.assertTrue(generated.current(db, pins.generated_tools, self.f.now))

        self.p.lookup = query
        votes = iter(("approve", "reject"))
        self.respond(lambda _: action(next(votes), id=key, version=1, reason="Clarify the return type."))
        self.p.turn("protocol", question="Review the exact program.")
        with store.database(self.f.path) as db:
            self.assertFalse(generated.current(db, pins.generated_tools, self.f.now))
            self.assertFalse(agent_tools.discover(db, "marketing"))
            card, = agent_tools.versions(db, "engineering", review=True)
            self.assertEqual(card["reviews_left"], 2)
        self.p.turn("engineering", question="Review this candidate.")
        with store.database(self.f.path) as db:
            own, = agent_tools.versions(db, "auxpow")
            self.assertEqual((own["state"], own["revision_request"]), ("rejected", "Clarify the return type."))
            self.assertFalse(agent_tools.versions(db, "coordinator", review=True))
            self.assertFalse(agent_tools.discover(db, "marketing"))

    def test_no_unoffered_or_cross_member_source_access(self):
        key = self.release()
        self.p.lookup = "@tools:source:" + key + ":1"
        self.respond(lambda packet: action("run", id=key, version=1, value="first{denied}"))
        self.p.turn("marketing", question="Which recipe?")
        self.assertNotIn("own_tool", json.loads(self.p.packets[-1]["input"][-1]["output"]))
        self.assertFalse(self.f.rows("SELECT 1 FROM agent_tool_runs WHERE phase='run'"))
        self.assertTrue(self.f.rows("SELECT 1 FROM org_events WHERE body LIKE '%Tool held.%'"))

    def test_withdrawal_at_paid_second_call_drops_stale_use(self):
        key = self.release()
        self.lookup()
        def revoke():
            if len(self.p.packets) == 2:
                with store.database(self.f.path, write=True) as db:
                    agent_tools.withdraw(db, "protocol", key, 1, now=self.f.now, reason="Retest required.")
        self.p.during = revoke
        message = self.f.ask("marketing", "What did you find?")
        self.assertTrue(self.f.tick())
        self.assertEqual(len(self.p.packets), 2)
        self.assertEqual(self.f.one("SELECT status FROM org_turns ORDER BY id DESC LIMIT 1")[0], "interrupted")
        self.assertFalse(self.f.rows("SELECT 1 FROM agent_tool_runs WHERE phase='run'"))
        self.assertEqual(self.f.one("SELECT unread FROM org_events WHERE id=?", message)[0], 1)

    def test_authored_wat_and_tests_go_through_actual_worker_schema(self):
        example = fixtures.copy_tool()
        self.respond(lambda packet: action("author", name="mirror", purpose="Mirror local text",
                     input_type="string", output_type="string", source=example["source"],
                     cases=[{"input": "sample", "output": "sample"}]))
        self.p.turn("auxpow", question="Write a mirror tool")
        with store.database(self.f.path) as db:
            item, = agent_tools.discover(db, "auxpow", "mirror")
            self.assertFalse(item["shared"])
            self.assertFalse(agent_tools.discover(db, "marketing", "mirror"))
            self.assertEqual(agent_tools.publish(db, "auxpow", item["id"], 1)["manifest"]["source"], example["source"])

    def test_group_turn_does_not_disclose_private_or_authoring_material(self):
        with store.database(self.f.path, write=True) as db:
            agent_tools.synthesize(db, "coordinator", "diagnostics", fixtures.TRAIN,
                                   now=self.f.now, objective="test", request_id="private")
        initial = self.p.turn("coordinator", question="Which diagnostics?", group=True)
        self.assertNotIn("agent_tool", initial["text"]["format"]["schema"]["properties"])
        self.assertNotIn("my_tools", hosted.content(initial))


class Demonstration(TestCase):
    def test_run_repairs_by_keeping_release_after_negative_revision(self):
        location = Path(self.enterContext(TemporaryDirectory()))
        report = demo.replay(location)
        original, negative = report["evaluations"]
        self.assertEqual((original["passed"], negative["passed"], negative["baseline"]["passed"]), (2, 0, 2))
        for idx in (6, 10):
            self.assertNotEqual(report["trace"][idx]["worker_pid"], report["author_pid"])
        self.assertEqual([step["action"] for step in report["trace"]],
                         ["synthesize", "submit", "evaluate", "approve", "approve", "approve", "run",
                          "synthesize", "submit", "evaluate", "run"])
        artifacts = [json.loads((location / f"generated-v{i}.json").read_text()) for i in (1, 2)]
        self.assertNotEqual(artifacts[0]["manifest"]["source"], artifacts[1]["manifest"]["source"])
        self.assertTrue(all(not a["manifest"]["capabilities"] for a in artifacts))
        self.assertEqual(report["cold_use"]["digest"], artifacts[0]["digest"])
        self.assertEqual(report["cold_use"]["digest"], report["after_rejection"]["digest"])
        self.assertEqual(report["trace"][0]["available"], 0)
        self.assertEqual(len(artifacts[0]["manifest"]["tests"]), 3)


class Evidence(TestCase):
    def test_reviewed_training_data_is_private_but_still_invalidates_reuse(self):
        from studio import org_lineage, org_generated_tools as generated
        from tests import test_org_guide_sources as sources, test_org_review_memory as reviews
        popen = subprocess.Popen
        evidence = sources.GuideSources()
        self.addCleanup(evidence.doCleanups)
        evidence.setUp()
        allow_engine(self, popen)
        cases = [dict(fixtures.TRAIN[0], input=reviews.FACT + fixtures.TRAIN[0]["input"]), fixtures.TRAIN[1]]
        evidence.t.turn("auxpow", "Make a tool", agent_tool=action("synthesize", name="extract",
                           purpose="Read the first bracket.", cases=cases))
        now = evidence.f.now
        inputs = org_lineage.Inputs()
        with store.database(evidence.f.path, write=True) as db:
            item, = agent_tools.versions(db, "auxpow")
            key = item["id"]
            info = generated.lookup(db, store.member(db, "auxpow"), f"@tools:source:{key}:1", {}, inputs, now)
            self.assertIn(reviews.FACT, str(info))
            self.assertTrue(inputs.reference_sources)
            agent_tools.submit(db, "auxpow", key, 1, now=now)
            agent_tools.evaluate(db, "protocol", key, 1, fixtures.BLIND, objective="local",
                                 request_id="test", now=now)
            sign_release(db, "protocol", key, 1, now=now, reason="Both cases matched.")
            release, = agent_tools.discover(db, "marketing")
            self.assertNotIn(reviews.FACT, str(release))
        evidence.t.withdraw(evidence.note)
        evidence.f.restart()
        with store.database(evidence.f.path) as db:
            self.assertFalse(inputs.current(db, now+5))
            self.assertFalse(agent_tools.discover(db, "marketing"))

    def test_withdrawal_retires_only_recommendations_derived_from_the_review(self):
        from studio import org_lineage, org_generated_tools
        from tests import test_org_guide_sources as sources, test_org_review_memory as reviews
        popen = subprocess.Popen
        evidence = sources.GuideSources()
        self.addCleanup(evidence.doCleanups)
        evidence.setUp()
        allow_engine(self, popen)
        evidence.t.turn("auxpow", "Make a tool", agent_tool=action("synthesize", name="red_lookup",
                           purpose=reviews.FACT, cases=fixtures.TRAIN))
        now = evidence.f.now
        inputs = org_lineage.Inputs()
        with store.database(evidence.f.path, write=True) as db:
            item, = agent_tools.versions(db, "auxpow")
            other = agent_tools.synthesize(db, "auxpow", "standalone", fixtures.TRAIN,
                                           objective="example", request_id="unrelated", now=now)
            key = item["id"]
            agent_tools.submit(db, "auxpow", key, 1, now=now)
            agent_tools.evaluate(db, "protocol", key, 1, fixtures.BLIND,
                                 objective="example", request_id="independent", now=now)
            sign_release(db, "protocol", key, 1, now=now, reason="Matches.")
            visible = org_generated_tools.lookup(db, store.member(db, "marketing"), "@tools:red", {}, inputs, now)
            self.assertIn(reviews.FACT, str(visible))
            self.assertTrue(inputs.current(db, now))
            self.assertTrue(inputs.reference_sources)
        evidence.t.withdraw(evidence.note)
        evidence.f.restart()
        with store.database(evidence.f.path) as db:
            self.assertFalse(inputs.current(db, now+5))
            self.assertFalse(agent_tools.discover(db, "marketing", "red"))
            self.assertEqual(agent_tools.discover(db, "auxpow")[0]["id"], other["id"])

    def test_withdrawal_of_reviewers_test_evidence_hides_the_release(self):
        from tests import test_org_review_memory as reviews
        popen = subprocess.Popen
        evidence = reviews.ReviewMemory()
        self.addCleanup(evidence.doCleanups)
        evidence.setUp()
        allow_engine(self, popen)
        job, note = evidence.result()
        evidence.turn(evidence.boss, quality=reviews.q.vote(job), memory=reviews.NOTE)
        evidence.turn("auxpow", "Make a tool", agent_tool=action("synthesize", name="read-fields",
                           purpose="Extract one value.", cases=fixtures.TRAIN))
        with store.database(evidence.f.path, write=True) as db:
            card, = agent_tools.versions(db, "auxpow")
            key = card["id"]
            reviewer = agent_tools.submit(db, "auxpow", key, 1, now=evidence.f.now)
        cases = [dict(fixtures.BLIND[0], input=reviews.FACT + fixtures.BLIND[0]["input"]), fixtures.BLIND[1]]
        packet = evidence.turn(reviewer, "Check the tool for Red v12 compatibility.", agent_tool=action("evaluate",
                                 id=key, version=1, cases=cases))
        self.assertIn(reviews.FACT, str(packet))
        for manager in (reviewer, "engineering", "coordinator"):
            evidence.turn(manager, "Review the candidate", agent_tool=action("approve", id=key, version=1,
                            reason="The two independent tests passed."))
        with store.database(evidence.f.path) as db:
            release, = agent_tools.discover(db, "marketing")
            self.assertNotIn(reviews.FACT, str(release))
        evidence.withdraw(note)
        evidence.f.restart()
        with store.database(evidence.f.path) as db:
            self.assertFalse(agent_tools.discover(db, "marketing"))
