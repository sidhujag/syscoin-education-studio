"""First creation and signed founder claims on isolated loopback PostgreSQL schemas."""
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from tests.pg_fixture import pg_pool
from tests import test_cloud_assembly as portal
from studio import agent_arrival, cloud, cloud_provider, org_arrival_mail, org_founder, org_store, pg_workspace
from studio.agent import Agent
from studio.pg_store import Pool


class FirstClaim(TestCase):
    # Use the same synthetic login and in-process API helpers, without the
    # demo roster, model key, owner message or staffing changes in Team.setUp.
    origin = portal.Team.origin
    client = portal.Team.client
    login = portal.Team.login
    api = portal.Team.api
    send = portal.Team.send

    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("STUDIO_INITIAL_ROSTER", None)
        self.pool = self.enterContext(pg_pool())
        with self.pool.connection() as db:
            self.schema, = db.execute("SELECT current_schema()").fetchone()
        self.cfg = cloud.Config(self.origin, portal.CLIENT, portal.OWNER, (portal.VIEWER,),
                                urlsafe_b64encode(os.urandom(32)).decode(),
                                "test-model", deployment="first-claim")
        self.enterContext(patch.object(cloud_provider, "HTTPSConnection", side_effect=AssertionError("No inference")))

    def cold_pool(self):
        pool = Pool(os.environ["STUDIO_TEST_PG_URL"], schema=self.schema)
        self.addCleanup(pool.close)
        return pool

    def open_service(self):
        self.service = cloud.Service(self.cfg, self.cold_pool())
        self.workspace = self.service.swarm.db_path
        self.portal, self.worker = self.client(), self.client()
        self.login()
        return self.api()

    def test_concurrent_unset_first_start_creates_one_unclaimed_coordinator(self):
        pools = [self.cold_pool() for _ in range(4)]
        start = Barrier(len(pools))

        def boot(pool):
            start.wait(10)
            return pg_workspace.Workspace(pool, None)

        with patch.object(org_founder, "initial", wraps=org_founder.initial) as seed, \
                ThreadPoolExecutor(len(pools)) as workers:
            copies = list(workers.map(boot, pools))
        seed.assert_called_once()
        self.assertEqual(len({copy.record_namespace for copy in copies}), 1)
        team = self.open_service()
        self.assertTrue(team["independent"] and team["founder_pending"])
        self.assertEqual((team["hosted"], team["placed"], team["pending"], team["cap"]), (0, 0, 0, 0))
        self.assertFalse(team["access"]["enabled"] or team["access"]["can_change"])
        for copy in copies:
            self.assertEqual(copy.revision(), 1)
            with copy.org_database() as db:
                self.assertEqual([r[0] for r in db.execute("SELECT id FROM org_members WHERE active")], ["coordinator"])
                self.assertTrue(org_founder.pending(db))
                self.assertEqual(org_arrival_mail.external(db), {"coordinator"})
                self.assertEqual(db.execute("SELECT batch FROM org_founder").fetchone()[0], team["batch"])
                self.assertFalse(org_store.settings(db)["enabled"])
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
                self.assertFalse(db.execute("SELECT 1 FROM org_arrivals").fetchone())

    def test_explicit_demo_is_preserved_when_default_changes(self):
        with patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo"):
            team = self.open_service()
        self.assertEqual((team["state"], team["hosted"]), ("new", 42))
        with self.workspace.org_database() as db:
            self.assertFalse(org_founder.independent(db))
            roster = dict(db.execute("SELECT id,name FROM org_members WHERE active"))
            self.assertEqual(len(roster), 42)
        revision = self.workspace.revision()
        self.assertNotIn("STUDIO_INITIAL_ROSTER", os.environ)
        self.assertEqual(self.open_service()["hosted"], 42)
        with patch.dict(os.environ, STUDIO_INITIAL_ROSTER="independent"):
            self.assertEqual(self.open_service()["hosted"], 42)
        with self.workspace.org_database() as db:
            self.assertEqual(dict(db.execute("SELECT id,name FROM org_members WHERE active")), roster)
            self.assertFalse(org_founder.independent(db))
        self.assertEqual(self.workspace.revision(), revision)

    def without_model(self):
        env = dict(VERCEL_ENV="production", VERCEL_DEPLOYMENT_ID="first-claim",
                   STUDIO_PORTAL_ORIGIN=self.origin, CLOUD_OWNER_EMAIL=portal.OWNER,
                   CLOUD_GOOGLE_CLIENT_ID=portal.CLIENT, CLOUD_VIEWERS=portal.VIEWER,
                   CLOUD_VAULT_KEY=self.cfg.encryption)
        with patch.dict(os.environ, env, clear=True):
            self.cfg = cloud.Config.env()
        self.assertEqual(self.cfg.model, "")

    def test_no_hosted_model_required_for_an_independent_workspace(self):
        self.without_model()
        self.claim_and_reopen()
        self.service.heartbeat()
        self.assertTrue(self.service.presence()[1])
        self.assertFalse(self.service.settings()["enabled"])

    def test_no_model_does_not_start_a_preexisting_hosted_team(self):
        with patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo"):
            self.assertEqual(self.open_service()["hosted"], 42)
        self.without_model()
        with self.assertRaisesRegex(ValueError, "Select an API model"):
            self.open_service()

    def test_only_owner_invites_and_signed_founder_survives_cold_reopens(self):
        self.claim_and_reopen()

    def claim_and_reopen(self):
        first = self.open_service()
        invite = dict(action="invite", batch=first["batch"], founder=True,
                      founder_revision=first["founder_revision"])
        self.portal.cookies.clear()
        self.login(viewer=True)
        self.api(invite, status=403)
        self.portal.cookies.clear()
        self.login()
        code = self.api(invite)["invitation"]
        with patch.dict(os.environ, STUDIO_INITIAL_ROSTER="demo"):
            pending = self.open_service()
        self.assertEqual((pending["batch"], pending["founder_pending"], pending["hosted"]),
                         (first["batch"], True, 0))
        path = Path(self.enterContext(TemporaryDirectory())) / "person"
        agent = Agent.create(path, portal.PROFILE["name"])
        receipt = agent_arrival.join(agent, code, portal.PROFILE, self.send)
        self.assertEqual((receipt["state"], receipt["member"]), ("placed", "coordinator"))
        with patch.dict(os.environ, STUDIO_INITIAL_ROSTER="founder"):
            claimed = self.open_service()
        self.assertEqual((claimed["batch"], claimed["placed"], claimed["hosted"]), (first["batch"], 1, 0))
        self.assertFalse(claimed["founder_pending"] or claimed["access"]["enabled"])
        self.assertEqual(agent_arrival.call(Agent(path), "status", {}, self.send), receipt)
        self.api(invite, status=409)
        self.api(dict(action="access", enabled=True, goal="Check builds", preview=claimed["access"]["preview"]))
        preview = agent_arrival.call(Agent(path), "placement", dict(action="preview", standing=True), self.send)
        self.assertTrue(preview["result"]["stamp"])
        with self.workspace.org_database() as db:
            self.assertTrue(org_founder.independent(db))
            self.assertFalse(org_founder.pending(db) or org_store.settings(db)["enabled"])
            actor = org_store.member(db, "coordinator")
            self.assertEqual((actor["rank"], actor["name"]), ("coordinator", portal.PROFILE["name"]))
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='placed'").fetchone()[0], 1)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
