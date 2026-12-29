"""Real local engine tests of historical source-bound tool evidence."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import subprocess
from unittest import TestCase, skipUnless
from unittest.mock import patch

from tests import portable_history
from tests.tool_signatures import sign_release
from tests import historical_session_fixture as historical_sessions
from studio import agent_tools, agent_wasm, org_lineage, org_reference_sources as origins, org_store as store
from studio import org_portable_tools as registry, org_review_links
from studio.agent import Agent
from tests.portable_history import Studio
from tests import test_cloud_direct_review as archived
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

    def source(self):
        evidence=archived.DirectReview()
        self.addCleanup(evidence.doCleanups)
        evidence.setUp()
        with store.database(evidence.f.path,write=True) as db:
            historical_sessions.reference_proofs(db)
        if self.postgres:
            # The second lane explicitly starts from a cold same-schema
            # native workspace, rather than transferring an old SQLite image.
            evidence.f.restart()
        return evidence

    def relay(self,evidence,recipient,body):
        # Explicit archived handoff from the already completed source. No
        # retired research/quality/model workflow executes in this fixture.
        with store.database(evidence.f.path,write=True) as db:
            event=store.event(db,evidence.f.now,archived.ACTOR,"handoff","Reviewed evidence",
                              body,peer=recipient,notify=True)
            org_review_links.bind(db,event,{evidence.job})
        return dict(you=dict(id=recipient),messages=[dict(id=event,kind="handoff",body=body)])

    def synthesize(self,evidence,context,name,purpose,cases):
        # The actual author owns the tool and validates it locally. Transfer
        # only the selected exact tested artifact via the historical connector.
        if not hasattr(self,"author"):
            root=Path(self.enterContext(TemporaryDirectory()))
            self.author=Agent.create(root/"author","auxpow",actor="auxpow")
            host=Studio(evidence.f.path,"auxpow",clock=lambda:evidence.f.now)
            host.authorize(self.author,kinds=["tool"],expires=evidence.f.now+60)
            self.author.connect(host)
        local=self.author.synthesize(name,cases,purpose=purpose,objective="historical-fixture",
                                     request_id="local-"+name)
        self.assertTrue(local["ok"])
        with self.author.store() as db:
            artifact=agent_tools.publish(db,self.author.actor,local["id"],local["version"])
            # The extractor also retains one deterministic variation of the
            # first example. It is part of the exact private authored suite.
            marker="probe"+agent_wasm.digest(cases)[:8]
            variation=dict(input=cases[0]["input"].replace(cases[0]["output"],marker,1),output=marker)
            self.assertEqual(artifact["manifest"]["tests"],[*cases,variation])
        selected=portable_history.select(self.author, local["id"],version=local["version"])
        current,=self.author.sync(only=selected)
        self.assertEqual((current["state"],current["review"],current["digest"]),
                         ("shared","pending",artifact["digest"]))
        with store.database(evidence.f.path,write=True) as db:
            links=origins.copied(db,context,"wasm",None,name=name,purpose=purpose,
                                 source="",examples=store.compact(artifact["manifest"]["tests"]))
            origins.bind(db,"wasm",current["id"],current["version"],links)
        return current

    def check(self,db,reviewer,key,cases,now,request):
        self.assertTrue(portable_history.evaluate(db,reviewer,key,1,cases,objective="local",
                                          request_id=request,now=now)["ok"])
        sign_release(db,reviewer,key,1,now=now,reason="Both independent cases passed.",registry=registry)

    def test_reviewed_training_data_is_private_but_still_invalidates_reuse(self):
        popen=subprocess.Popen
        evidence=self.source()
        context=self.relay(evidence,"auxpow","Prepare a public example. "+archived.FACT)
        allow_engine(self,popen)
        cases=[dict(fixtures.TRAIN[0],input=archived.FACT+fixtures.TRAIN[0]["input"]),fixtures.TRAIN[1]]
        tool=self.synthesize(evidence,context,"extract","Read the first bracket.",cases)
        now=evidence.f.now
        inputs=org_lineage.Inputs()
        with store.database(evidence.f.path,write=True) as db:
            item,=registry.versions(db,"auxpow",now=now)
            key=item["id"]
            self.assertEqual((key,item["reviewer"]),(tool["id"],tool["reviewer"]))
            manifest=registry.implementation(db,"auxpow",key,1,now=now)["manifest"]
            self.assertIn(archived.FACT,str(manifest))
            self.assertNotIn("tests",registry.implementation(db,tool["reviewer"],key,1,now=now)["manifest"])
            self.assertTrue(origins.observe(db,inputs,"wasm",[dict(id=key,revision=1,name=manifest["name"],
                purpose=manifest["purpose"],source=manifest["source"],examples=store.compact(manifest["tests"]))]))
            self.assertTrue(inputs.reference_sources)
            self.check(db,tool["reviewer"],key,fixtures.BLIND,now,"test")
            release,=registry.discover(db,"marketing",now=now)
            self.assertNotIn(archived.FACT,str(release))
        evidence.withdraw()
        evidence.f.restart()
        with store.database(evidence.f.path) as db:
            self.assertFalse(inputs.current(db,now+5))
            self.assertFalse(registry.discover(db,"marketing",now=now+5))
            self.assertRaises(ValueError,registry.implementation,db,"auxpow",key,1,now=now+5)

    def test_withdrawal_retires_only_recommendations_derived_from_the_review(self):
        popen=subprocess.Popen
        evidence=self.source()
        context=self.relay(evidence,"auxpow",archived.FACT)
        allow_engine(self,popen)
        tool=self.synthesize(evidence,context,"red_lookup",archived.FACT,fixtures.TRAIN)
        other=self.author.synthesize("standalone",fixtures.TRAIN,objective="example",request_id="unrelated")
        self.assertTrue(other["ok"])
        now=evidence.f.now
        inputs=org_lineage.Inputs()
        with store.database(evidence.f.path,write=True) as db:
            key=tool["id"]
            self.check(db,tool["reviewer"],key,fixtures.BLIND,now,"independent")
            visible=registry.discover(db,"marketing","red",now=now)
            self.assertIn(archived.FACT,str(visible))
            self.assertTrue(origins.observe(db,inputs,"wasm",[dict(card,revision=card["version"]) for card in visible]))
            self.assertTrue(inputs.current(db,now))
            self.assertTrue(inputs.reference_sources)
            self.assertFalse(registry.discover(db,"marketing","standalone",now=now))
        evidence.withdraw()
        evidence.f.restart()
        with store.database(evidence.f.path) as db:
            self.assertFalse(inputs.current(db,now+5))
            self.assertFalse(registry.discover(db,"marketing","red",now=now+5))
            self.assertFalse(registry.discover(db,"marketing","standalone",now=now+5))
        with self.author.store() as db:
            self.assertEqual(agent_tools.discover(db,self.author.actor,"standalone")[0]["id"],other["id"])

    def test_withdrawal_of_reviewers_test_evidence_hides_the_release(self):
        popen=subprocess.Popen
        evidence=self.source()
        allow_engine(self,popen)
        tool=self.synthesize(evidence,{},"read-fields","Extract one value.",fixtures.TRAIN)
        key,reviewer=tool["id"],tool["reviewer"]
        cases=[dict(fixtures.BLIND[0],input=archived.FACT+fixtures.BLIND[0]["input"]),fixtures.BLIND[1]]
        context=self.relay(evidence,reviewer,archived.FACT)
        now=evidence.f.now
        with store.database(evidence.f.path,write=True) as db:
            offered=registry.versions(db,reviewer,review=True,now=now)
            self.assertIn(key,[item["id"] for item in offered])
            links=origins.copied(db,context,"wasm-check",None,cases=store.compact(cases))
            self.assertTrue(links)
            receipt=portable_history.evaluate(db,reviewer,key,1,cases,objective="historical-fixture",
                                      request_id="historical-check",now=now)
            self.assertTrue(receipt["ok"])
            origins.bind(db,"wasm-check",key,1,links)
            sign_release(db,reviewer,key,1,now=now,reason="The two independent tests passed.",registry=registry)
            release,=registry.discover(db,"marketing",now=now)
            self.assertNotIn(archived.FACT,str(release))
        evidence.withdraw()
        evidence.f.restart()
        with store.database(evidence.f.path) as db:
            self.assertFalse(registry.discover(db,"marketing",now=now+5))


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"),"Use isolated loopback PostgreSQL.")
class PostgresEvidence(Evidence):
    postgres = True
