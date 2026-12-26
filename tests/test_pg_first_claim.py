"""First creation and signed founder claims on isolated loopback PostgreSQL schemas."""
from base64 import urlsafe_b64encode
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier, Event
from unittest import TestCase
from unittest.mock import patch

from tests.pg_fixture import pg_pool
from fastapi.testclient import TestClient
from studio import cloud_identity
import time
from tests.test_cloud_identity import CLIENT, OWNER, VIEWER, CREDENTIAL, claims
from tests.test_agent_arrival import PROFILE
from studio import agent_arrival, cloud, org_arrival_mail, org_founder, org_store, pg_workspace
from studio.agent import Agent
from studio.pg_store import Pool
from tests import seeded_roster


class FirstClaim(TestCase):
    origin="https://workspace.example.invalid"

    def client(self):
        return self.enterContext(TestClient(cloud.routes(self.service),base_url=self.origin))

    def login(self,*,viewer=False,age=0):
        nonce=self.service.identity.nonce()
        extra=dict(email=VIEWER,hd="example.org",sub="second") if viewer else {}
        verified=claims(int(time.time())-age,nonce,**extra)
        with patch.object(cloud_identity,"_verify",return_value=verified):
            token,_=self.service.identity.login(CREDENTIAL,nonce)
        self.portal.cookies.set(cloud.SESSION,token)

    def api(self,body=None,status=200):
        path="/api/studio?op=assembly"
        headers={"X-Studio-Request":"1","Origin":self.origin}
        response=(self.portal.get(path,headers=headers) if body is None
                  else self.portal.post(path,headers=headers,json=body))
        self.assertEqual(response.status_code,status,response.text[:160] if status!=response.status_code else "")
        return response.json()

    def send(self,message):
        op=self.worker.post("/api/studio?op=arrival",json=message)
        self.assertEqual(op.status_code,200)
        return op.json()

    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("STUDIO_INITIAL_ROSTER", None)
        self.pool = self.enterContext(pg_pool(shared=True))
        with self.pool.connection() as db:
            self.schema, = db.execute("SELECT current_schema()").fetchone()
        self.cfg = cloud.Config(self.origin, CLIENT, OWNER, (VIEWER,),
                                urlsafe_b64encode(os.urandom(32)).decode(),
                                "", deployment="first-claim")

    def cold_pool(self):
        pool = Pool(self.pool.fixture_dsn, schema=self.schema, shared=True)
        self.addCleanup(pool.close)
        return pool

    def open_service(self):
        self.service = cloud.Service(self.cfg, self.cold_pool())
        self.workspace = self.service.swarm.db_path
        self.portal, self.worker = self.client(), self.client()
        self.login()
        return self.api()

    def _pending_invitation(self):
        team = self.open_service()
        return dict(action="invite", batch=team["batch"], founder=True,
                    founder_revision=team["founder_revision"])

    def assert_staged_invitation(self,pg,data,revision):
        batch,ref,expires,staged,claimed=pg.execute("SELECT batch,reference,expires,revision,claimed FROM org_founder WHERE singleton=1").fetchone()
        self.assertEqual((batch,staged,claimed),(data["batch"],data["founder_revision"]+1,None))
        self.assertTrue(ref)
        self.assertGreater(expires,0)
        self.assertEqual(pg.execute("SELECT revision FROM studio_workspace WHERE id=1").fetchone()[0],revision)
        self.assertTrue(pg.execute("SELECT 1 FROM org_arrivals WHERE batch=%s AND reference=%s AND expires=%s",(batch,ref,expires)).fetchone())

    def test_assembly_final_confirmation_checks_freshness_after_persistence(self):
        data = self._pending_invitation()
        session = self.portal.cookies.get(cloud.SESSION)
        principal = self.service.identity.validate(session, fresh=True)
        revision = self.workspace.revision()
        confirm = self.service.identity.confirm_owner_commit
        # Stage the actual native invitation, then expire freshness before the
        # current outer transaction's exact owner confirmation.
        with patch.object(self.service.identity, "_clock", return_value=principal.fresh_until-1) as clock:
            def elapsed(token, expected, pg, **kwargs):
                self.assert_staged_invitation(pg,data,revision)
                clock.return_value = principal.fresh_until
                return confirm(token,expected,pg,**kwargs)
            with patch.object(self.service.identity, "confirm_owner_commit", side_effect=elapsed) as checked:
                self.api(data, status=428)
                checked.assert_called_once()
        self.assertEqual(self.workspace.revision(), revision)
        self.assertEqual(self.api()["founder_manual_expires"], 0)
        self.assertEqual(pg_workspace.Workspace(self.cold_pool(), None).revision(), revision)
        self.login()
        self.assertIn("invitation", self.api(data))

    def test_assembly_serializes_confirmation_with_session_end(self):
        data = self._pending_invitation()
        session = self.portal.cookies.get(cloud.SESSION)
        identity = self.service.identity
        other = cloud_identity.Identity(CLIENT, OWNER, (VIEWER,), pool=self.cold_pool())
        revision = self.workspace.revision()
        checked = identity.confirm_owner_commit
        attempted = Event()
        other_db = other._db

        @contextmanager
        def observe_end(*, write=False):
            if write:
                attempted.set()
            with other_db(write=write) as db:
                yield db

        with ThreadPoolExecutor(max_workers=1) as workers, patch.object(other, "_db", observe_end):
            pending = []
            def confirm(token, expected, pg):
                self.assertTrue(checked(token, expected, pg))
                pending.append(workers.submit(other.logout, session))
                self.assertTrue(attempted.wait(5))
                self.assertFalse(pending[0].done())
                # The same transaction owns the auth lock as well as the
                # workspace row; a separate checkout cannot acquire it now.
                with self.cold_pool().connection() as observer:
                    self.assertFalse(observer.execute("""SELECT pg_try_advisory_xact_lock(
                        hashtext(current_schema()::text), hashtext('studio_auth'))""").fetchone()[0])
                return True
            with patch.object(identity, "confirm_owner_commit", side_effect=confirm):
                self.assertIn("invitation", self.api(data))
            pending[0].result(5)
        self.assertIsNone(identity.validate(session))
        self.assertGreater(self.workspace.revision(), revision)
        self.login()
        self.assertGreater(self.api()["founder_manual_expires"], 0)

    def test_assembly_does_not_commit_after_exact_session_ended(self):
        data = self._pending_invitation()
        session = self.portal.cookies.get(cloud.SESSION)
        other = cloud_identity.Identity(CLIENT, OWNER, (VIEWER,), pool=self.cold_pool())
        revision = self.workspace.revision()
        confirm = self.service.identity.confirm_owner_commit
        def finish_session(token, expected, pg, **kwargs):
            self.assert_staged_invitation(pg,data,revision)
            other.logout(session)
            self.assertIsNone(other.validate(session))
            return confirm(token,expected,pg,**kwargs)
        with patch.object(self.service.identity, "confirm_owner_commit", side_effect=finish_session) as checked:
            self.api(data, status=428)
            checked.assert_called_once()
        self.assertIsNone(self.service.identity.validate(session))
        self.assertEqual(self.workspace.revision(), revision)
        self.assertEqual(pg_workspace.Workspace(self.cold_pool(), None).revision(), revision)
        self.login()
        self.assertEqual(self.api()["founder_manual_expires"], 0)
        self.assertIn("invitation", self.api(data))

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
                self.assertEqual([r[0] for r in db.execute("SELECT id FROM org_members WHERE active=1")], ["coordinator"])
                self.assertTrue(org_founder.pending(db))
                self.assertEqual(org_arrival_mail.external(db), {"coordinator"})
                self.assertEqual(db.execute("SELECT batch FROM org_founder").fetchone()[0], team["batch"])
                self.assertFalse(org_store.settings(db)["enabled"])
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
                self.assertFalse(db.execute("SELECT 1 FROM org_arrivals").fetchone())

    def test_existing_roster_preserved_but_not_admitted_to_new_runtime(self):
        with seeded_roster.workspace():
            image=pg_workspace.Workspace(self.cold_pool(),None)
        with image.org_database() as db:
            self.assertFalse(org_founder.independent(db))
            roster=dict(db.execute("SELECT id,name FROM org_members WHERE active=1"))
            self.assertEqual(len(roster),42)
        revision=image.revision()
        self.assertNotIn("STUDIO_INITIAL_ROSTER",os.environ)
        for mode in (None,"independent","demo"):
            context=patch.dict(os.environ,STUDIO_INITIAL_ROSTER=mode) if mode else patch.dict(os.environ)
            with context:
                with self.assertRaisesRegex(ValueError,"independent signed team"):
                    self.open_service()
            self.assertEqual(image.revision(),revision)
            with image.org_database() as db:
                self.assertEqual(dict(db.execute("SELECT id,name FROM org_members WHERE active=1")),roster)
                self.assertFalse(org_founder.independent(db))
                self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def without_model(self):
        env = dict(VERCEL_ENV="production", VERCEL_DEPLOYMENT_ID="first-claim",
                   STUDIO_PORTAL_ORIGIN=self.origin, CLOUD_OWNER_EMAIL=OWNER,
                   CLOUD_GOOGLE_CLIENT_ID=CLIENT, CLOUD_VIEWERS=VIEWER,
                   CLOUD_VAULT_KEY=self.cfg.encryption)
        with patch.dict(os.environ, env, clear=True):
            self.cfg = cloud.Config.env()
        self.assertEqual(self.cfg.model, "")

    def test_no_hosted_model_required_for_an_independent_workspace(self):
        self.without_model()
        self.claim_and_reopen()
        self.service.heartbeat()
        self.assertTrue(self.service.presence()[1])
        self.assertFalse(self.service.settings().get("enabled",False))

    def test_no_model_does_not_start_a_preexisting_hosted_team(self):
        with seeded_roster.workspace():
            image=pg_workspace.Workspace(self.cold_pool(),None)
        self.without_model()
        before=image.revision()
        with self.assertRaisesRegex(ValueError,"independent signed team"):
            self.open_service()
        self.assertEqual(image.revision(),before)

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
        agent = Agent.create(path, PROFILE["name"])
        receipt = agent_arrival.join(agent, code, PROFILE, self.send)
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
            self.assertEqual((actor["rank"], actor["name"]), ("coordinator", PROFILE["name"]))
            self.assertEqual(db.execute("SELECT count(*) FROM org_arrivals WHERE state='placed'").fetchone()[0], 1)
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())
