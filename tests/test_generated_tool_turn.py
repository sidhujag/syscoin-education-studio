"""Real local engine tests of historical source-bound tool evidence."""
import os
from pathlib import Path
import subprocess
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests.tool_signatures import sign_release
from studio import agent_tools, agent_wasm, org_lineage, org_reference_sources as origins, org_store as store
from tests import test_agent_tools as fixtures


def allow_engine(self, popen):
    # Permit just the local WebAssembly process in the existing offline harness.
    def isolated(command, **kwargs):
        self.assertEqual(command[1:5], ["-I", "-S", "-B", str(Path(agent_wasm.__file__).resolve())])
        self.assertEqual(kwargs["env"], {})
        return popen(command, **kwargs)
    self.enterContext(patch.object(subprocess, "Popen", side_effect=isolated))


class Evidence(TestCase):
    postgres = False

    def store_history(self, fixture):
        if self.postgres:
            from studio import pg_workspace
            from tests.pg_fixture import pg_pool
            pool = self._history_pool = self.enterContext(pg_pool())
            with patch.object(pg_workspace,"_initial_image",return_value=fixture.path.read_bytes()):
                fixture.path=pg_workspace.Workspace(pool,None)
            self.assertIsInstance(fixture.path,pg_workspace.Workspace)
            fixture.restart()

    def restart_history(self, fixture):
        if self.postgres:
            from studio import pg_workspace
            fixture.path=pg_workspace.Workspace(self._history_pool,None)
        fixture.restart()

    def synthesize(self, fixture, context, name, purpose, cases):
        # Explicit historical test preparation uses the real registry and
        # source-copy binding, never a centrally hosted model turn.
        with store.database(fixture.f.path,write=True) as db:
            links=origins.copied(db,context,"wasm",None,name=name,purpose=purpose,
                                 source="",examples=store.compact(cases))
            result=agent_tools.synthesize(db,"auxpow",name,cases,purpose=purpose,
                                           objective="historical-fixture",request_id="historical-"+name,
                                           now=fixture.f.now)
            self.assertTrue(result["ok"])
            origins.bind(db,"wasm",result["id"],result["version"],links)

    def test_reviewed_training_data_is_private_but_still_invalidates_reuse(self):
        from tests import test_org_guide_sources as sources, test_org_review_memory as reviews
        popen = subprocess.Popen
        evidence = sources.GuideSources()
        self.addCleanup(evidence.doCleanups)
        evidence.setUp()
        self.store_history(evidence.f)
        allow_engine(self, popen)
        cases = [dict(fixtures.TRAIN[0], input=reviews.FACT + fixtures.TRAIN[0]["input"]), fixtures.TRAIN[1]]
        self.synthesize(evidence.t,evidence.context,"extract","Read the first bracket.",cases)
        now = evidence.f.now
        inputs = org_lineage.Inputs()
        with store.database(evidence.f.path, write=True) as db:
            item, = agent_tools.versions(db, "auxpow")
            key = item["id"]
            info=agent_tools.implementation(db,"auxpow",key,1,now=now)
            manifest=info["manifest"]
            self.assertIn(reviews.FACT,str(manifest))
            self.assertTrue(origins.observe(db,inputs,"wasm",[dict(id=key,revision=1,name=manifest["name"],
                purpose=manifest["purpose"],source=manifest["source"],examples=store.compact(manifest["tests"]))]))
            self.assertTrue(inputs.reference_sources)
            agent_tools.submit(db, "auxpow", key, 1, now=now)
            agent_tools.evaluate(db, "protocol", key, 1, fixtures.BLIND, objective="local",
                                 request_id="test", now=now)
            sign_release(db, "protocol", key, 1, now=now, reason="Both cases matched.")
            release, = agent_tools.discover(db, "marketing")
            self.assertNotIn(reviews.FACT, str(release))
        evidence.t.withdraw(evidence.note)
        self.restart_history(evidence.f)
        with store.database(evidence.f.path) as db:
            self.assertFalse(inputs.current(db, now+5))
            self.assertFalse(agent_tools.discover(db, "marketing"))
            self.assertRaises(ValueError,agent_tools.implementation,db,"auxpow",key,1,now=now+5)

    def test_withdrawal_retires_only_recommendations_derived_from_the_review(self):
        from tests import test_org_guide_sources as sources, test_org_review_memory as reviews
        popen = subprocess.Popen
        evidence = sources.GuideSources()
        self.addCleanup(evidence.doCleanups)
        evidence.setUp()
        self.store_history(evidence.f)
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
            visible=agent_tools.discover(db,"marketing","red",now=now)
            self.assertIn(reviews.FACT,str(visible))
            self.assertTrue(origins.observe(db,inputs,"wasm",[dict(card,revision=card["version"]) for card in visible]))
            self.assertTrue(inputs.current(db, now))
            self.assertTrue(inputs.reference_sources)
        evidence.t.withdraw(evidence.note)
        self.restart_history(evidence.f)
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
        self.store_history(evidence.f)
        allow_engine(self, popen)
        job, note = evidence.result()
        context=evidence.reviewed(job)
        self.synthesize(evidence,{},"read-fields","Extract one value.",fixtures.TRAIN)
        with store.database(evidence.f.path, write=True) as db:
            card, = agent_tools.versions(db, "auxpow")
            key = card["id"]
            reviewer = agent_tools.submit(db, "auxpow", key, 1, now=evidence.f.now)
        cases = [dict(fixtures.BLIND[0], input=reviews.FACT + fixtures.BLIND[0]["input"]), fixtures.BLIND[1]]
        # Exact historical reviewer receipt binds the shown evidence to its
        # own independent check, without leaking training cases to the release.
        event=evidence.handoff(job,reviewer,reviews.FACT,context=context)
        seen=evidence.message(event,reviews.FACT)
        with store.database(evidence.f.path,write=True) as db:
            offered=agent_tools.versions(db,reviewer,review=True,now=evidence.f.now)
            self.assertIn(key,[item["id"] for item in offered])
            links=origins.copied(db,seen,"wasm-check",None,cases=store.compact(cases))
            self.assertTrue(links)
            receipt=agent_tools.evaluate(db,reviewer,key,1,cases,objective="historical-fixture",
                                          request_id="historical-check",now=evidence.f.now)
            self.assertTrue(receipt["ok"])
            origins.bind(db,"wasm-check",key,1,links)
            sign_release(db,reviewer,key,1,now=evidence.f.now,reason="The two independent tests passed.")
            release, = agent_tools.discover(db,"marketing")
            self.assertNotIn(reviews.FACT,str(release))
        evidence.withdraw(note)
        self.restart_history(evidence.f)
        with store.database(evidence.f.path) as db:
            self.assertFalse(agent_tools.discover(db, "marketing"))


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresEvidence(Evidence):
    postgres = True
