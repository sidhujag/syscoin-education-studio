"""No centrally hosted model or credential admission; real signed founder and service boundary."""
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, SkipTest
from unittest.mock import patch, Mock
from secrets import token_urlsafe
from importlib.util import find_spec

from studio import cloud, cloud_assembly, cloud_identity, org_store, org_founder, agent_arrival, sdk
from studio.agent import Agent
from tests.test_agent_arrival import PROFILE


class Retirement(TestCase):
    def test_central_model_keys_and_routes_not_admitted(self):
        config=cloud.Config("https://studio.example.org","123-test.apps.googleusercontent.com","owner@example.org",(),
                            token_urlsafe(32),"old-hosted-mode",deployment="fixture")
        with self.assertRaises(ValueError):
            config.check()
        for op in ("save-key","reveal-key","control","reply","assignment","sessions","maintenance",
                   "member-preferences","prepare-profiles","personal-profiles","browser"):
            self.assertNotIn(op,cloud.READS|cloud.WRITES)

    def test_environment_never_selects_a_retired_model(self):
        settings = dict(VERCEL_ENV="production", VERCEL_DEPLOYMENT_ID="fixture",
                        STUDIO_PORTAL_ORIGIN="https://studio.example.org",
                        CLOUD_GOOGLE_CLIENT_ID="123-test.apps.googleusercontent.com",
                        CLOUD_OWNER_EMAIL="owner@example.org", CLOUD_VAULT_KEY=token_urlsafe(32),
                        CLOUD_API_MODEL="old-hosted-mode", CLOUD_INFERENCE_ROUTES="unused")
        with patch.dict(os.environ, settings, clear=True):
            config = cloud.Config.env()
            self.assertEqual(config.model, "")
            config.check()


class PostgresRetirement(TestCase):
    def setUp(self):
        if not os.getenv("STUDIO_TEST_PG_URL"):
            raise SkipTest("Requires isolated local PostgreSQL")
        from tests.pg_fixture import pg_pool
        from fastapi.testclient import TestClient
        self.pool=self.enterContext(pg_pool(shared=True))
        self.enterContext(patch.object(cloud_identity,"_verify",side_effect=self.verify))
        self.config=cloud.Config("https://studio.example.org","123-test.apps.googleusercontent.com","owner@example.org",(),
                                token_urlsafe(32),"",deployment="fixture")
        self.service=cloud.Service(self.config,self.pool)
        self.client=self.enterContext(TestClient(cloud.routes(self.service),base_url=self.config.origin,
                        headers={"X-Studio-Request":"1","Origin":self.config.origin}))
        self.temp=Path(self.enterContext(TemporaryDirectory()))

    def verify(self,credential,client):
        nonce=credential
        now=int(time.time())
        return dict(email="owner@example.org",iss="accounts.google.com",aud=client,nonce=nonce,
                    sub="synthetic",hd="example.org",email_verified=True,iat=now-1,exp=now+3600)

    def post(self,op,data):
        return self.client.post("/api/studio?op="+op,json=data)

    def read(self,op):
        response=self.client.get("/api/studio?op="+op)
        self.assertEqual(response.status_code,200,response.text)
        return response.json()

    def login(self):
        nonce=self.post("nonce",{}).json()["nonce"]
        self.assertEqual(self.post("login",{"credential":nonce}).status_code,200)

    def test_no_hosted_start_still_enrolls_signed_founder_and_opens_shared_work(self):
        self.login()
        self.assertFalse(hasattr(self.service.swarm,"org_api_request"))
        self.assertFalse(hasattr(self.service.swarm,"catalog"))
        state=self.read("settings")
        self.assertTrue(state["independent"] and state["founder_pending"])
        self.assertTrue({"key","routes","model","authorized","active"}.isdisjoint(state))
        for action in ("save-key","reveal-key","control","reply","assignment","sessions","maintenance",
                       "member-preferences","prepare-profiles","browser"):
            self.assertIn(self.post(action,{}).status_code,(400,404))
        team=self.read("assembly")
        self.assertTrue(team["founder_pending"])
        self.assertIn(self.post("assembly",dict(action="form",preview="retired")).status_code,(400,409))
        payload=dict(action="invite",batch=team["batch"],founder=True,founder_revision=team["founder_revision"])
        token=self.post("assembly",payload)
        self.assertEqual(token.status_code,200,token.text)
        person=Agent.create(self.temp/"personal","Tala")
        # Existing signed independent SDK transport, no provider or shared model account.
        send=lambda packet:cloud_assembly.exchange(self.service,packet)
        agent_arrival.join(person,token.json()["invitation"],PROFILE,send)
        team=self.read("assembly")
        self.assertFalse(team["founder_pending"])
        self.assertEqual(team["placed"],1)
        result=self.post("assembly",dict(action="access",preview=team["access"]["preview"],enabled=True,goal="Share evidence."))
        self.assertEqual(result.status_code,200,result.text)
        with org_store.database(self.service.swarm.db_path) as db:
            self.assertTrue(org_founder.independent(db))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
            self.assertFalse(org_store.settings(db)["enabled"])
        self.assertTrue(self.read("settings")["shared_work"]["enabled"])
        # The retired special hosted research workflow has no fresh admission,
        # even under a real owner session and a live signed coordinator.
        state=self.read("settings")
        terms=dict(decision="assign",title="Old workflow",brief="Compare samples.",
                   criterion="A result per sample",trial_rule=None)
        self.assertEqual(self.post("research-preview",terms).status_code,400)
        submit=dict(terms,member_id="coordinator",subjects=["A","B"],version=state["version"],
                    request_id="retired-old-assignment")
        self.assertEqual(self.post("research-scope",submit).status_code,400)
        with org_store.database(self.service.swarm.db_path) as db:
            from tests.native_signed_checks import relations
            self.assertFalse(any(name.startswith("org_research_") for name,_ in relations(db)))
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
