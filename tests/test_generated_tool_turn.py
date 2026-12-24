"""Real local engine tests of historical source-bound tool evidence."""
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from tests.tool_signatures import sign_release
from studio import agent_tools, agent_wasm, org_store as store
from tests import test_agent_tools as fixtures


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


class Evidence(TestCase):
    def synthesize(self, fixture, context, name, purpose, cases):
        from studio import org_generated_tools as generated, org_lineage
        with store.database(fixture.f.path,write=True) as db:
            who=store.member(db,"auxpow")
            result=generated.apply(db,who,context,
                dict(agent_tool=action("synthesize",name=name,purpose=purpose,cases=cases)),
                fixture.f.now,1,org_lineage.Inputs())
            self.assertIn("All local examples passed",result)
    def test_reviewed_training_data_is_private_but_still_invalidates_reuse(self):
        from studio import org_lineage, org_generated_tools as generated
        from tests import test_org_guide_sources as sources, test_org_review_memory as reviews
        popen = subprocess.Popen
        evidence = sources.GuideSources()
        self.addCleanup(evidence.doCleanups)
        evidence.setUp()
        allow_engine(self, popen)
        cases = [dict(fixtures.TRAIN[0], input=reviews.FACT + fixtures.TRAIN[0]["input"]), fixtures.TRAIN[1]]
        self.synthesize(evidence.t,evidence.context,"extract","Read the first bracket.",cases)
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
        self.synthesize(evidence.t,evidence.context,"red_lookup",reviews.FACT,fixtures.TRAIN)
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
        context=evidence.reviewed(job)
        self.synthesize(evidence,{},"read-fields","Extract one value.",fixtures.TRAIN)
        with store.database(evidence.f.path, write=True) as db:
            card, = agent_tools.versions(db, "auxpow")
            key = card["id"]
            reviewer = agent_tools.submit(db, "auxpow", key, 1, now=evidence.f.now)
        cases = [dict(fixtures.BLIND[0], input=reviews.FACT + fixtures.BLIND[0]["input"]), fixtures.BLIND[1]]
        from studio import org_generated_tools as generated, org_lineage
        # Exact historical reviewer receipt binds the shown evidence to its
        # own independent check, without leaking training cases to the release.
        event=evidence.handoff(job,reviewer,reviews.FACT,context=context)
        seen=evidence.message(event,reviews.FACT)
        with store.database(evidence.f.path,write=True) as db:
            who=store.member(db,reviewer)
            inputs=org_lineage.Inputs()
            offered=generated.lookup(db,who,"@tools:review",seen,inputs,evidence.f.now)
            self.assertTrue(offered["tool_versions"])
            receipt=generated.apply(db,who,seen,dict(agent_tool=action("evaluate",id=key,version=1,
                                    cases=cases)),evidence.f.now,2,inputs)
            self.assertIn("passed independent testing",receipt)
            sign_release(db,reviewer,key,1,now=evidence.f.now,reason="The two independent tests passed.")
            release, = agent_tools.discover(db,"marketing")
            self.assertNotIn(reviews.FACT,str(release))
        evidence.withdraw(note)
        evidence.f.restart()
        with store.database(evidence.f.path) as db:
            self.assertFalse(agent_tools.discover(db, "marketing"))
