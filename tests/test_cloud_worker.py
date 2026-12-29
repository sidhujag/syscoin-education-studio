"""Two services and a real temporary database, no requests leave this process."""
import base64
import json
import os
import secrets
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import cloud_worker as worker

ORIGIN = "https://studio.example.net"
ALIAS = "https://second.example.net"
BUILD = "dpl_workertest"
PATH = "/api/studio?op=worker"


def bundle(vault, operator=None):
    return base64.b64encode(json.dumps(dict(vault=vault, operator=operator)).encode()).decode()


class Pair(TestCase):
    def test_retired_settings_do_not_affect_pairing(self):
        with patch.dict(os.environ, clear=True):
            expected = worker._environment()
            for name in ("STUDIO_RPC_ROLLOUTS", "STUDIO_PUBLIC_READINGS",
                         "CLOUD_REPOSITORIES", "CLOUD_ENGINEERING_PROFILES"):
                with self.subTest(name=name), patch.dict(os.environ, {name: "1"}):
                    self.assertEqual(worker._environment(), expected)
            for name in ("CLOUD_VIEWERS", "CLOUD_SERVICE_CONNECTIONS", "STUDIO_PGVECTOR"):
                with self.subTest(name=name), patch.dict(os.environ, {name: "1"}):
                    self.assertNotEqual(worker._environment(), expected)

    def test_explicit_invalid_never_selects_rollback(self):
        key = secrets.token_urlsafe(32)
        for bad in ("", "not a pair", bundle("bad"), bundle(key, {})):
            with patch.dict(os.environ, STUDIO_WORKER_PAIR=bad, CLOUD_VAULT_KEY=key):
                with self.assertRaises(ValueError):
                    worker.credentials()

    def test_optional_pair_is_atomic(self):
        key = secrets.token_urlsafe(32)
        with patch.dict(os.environ, STUDIO_WORKER_PAIR=bundle(key), STUDIO_LIVE_OPERATOR="invalid"):
            worker.credentials()
            self.assertEqual(os.environ["CLOUD_VAULT_KEY"], key)
            self.assertEqual(os.environ["STUDIO_LIVE_OPERATOR"], "")

    def test_misplaced_worker_does_not_open_database(self):
        for paired, hosted in (("0", "0"), ("1", "1")):
            with patch.dict(os.environ, STUDIO_REMOTE_WORKER=paired, VERCEL=hosted):
                with self.assertRaisesRegex(ValueError, "paired host"):
                    worker.connect()


@skipUnless(os.environ.get("STUDIO_TEST_PG_URL"), "Requires a disposable local Postgres database.")
class Pairing(TestCase):
    def setUp(self):
        from fastapi.testclient import TestClient
        from studio import cloud, pg_tls
        from tests.pg_fixture import pg_pool
        self.key = secrets.token_urlsafe(32)
        # Select and pin the disposable endpoint with the original libpq
        # defaults before isolating the simulated service environment.
        self.pool = self.enterContext(pg_pool(shared=True))
        self.enterContext(patch.dict(os.environ, clear=True, STUDIO_WORKER_PAIR=bundle(self.key),
                    VERCEL_DEPLOYMENT_ID=BUILD, VERCEL_GIT_COMMIT_SHA="a"*40,
                    STUDIO_REMOTE_WORKER="1", STUDIO_PGVECTOR="1",
                    STUDIO_TEST_PG_URL=os.environ["STUDIO_TEST_PG_URL"],
                    STUDIO_PORTAL_ORIGIN=ORIGIN, STUDIO_PORTAL_ALIAS=ALIAS,
                    CLOUD_OWNER_EMAIL="owner@example.org", VERCEL_ENV="production",
                    CLOUD_GOOGLE_CLIENT_ID="fixture.apps.googleusercontent.com"))
        with self.pool.connection() as pg:
            self.schema, = pg.execute("SELECT current_schema()").fetchone()
        self.enterContext(patch.object(pg_tls, "settings", return_value="synthetic"))
        self.enterContext(patch.object(cloud, "Pool", return_value=self.pool))
        self.api = cloud.configured_service()
        self.http = self.enterContext(TestClient(cloud.routes(self.api), base_url=ORIGIN))
        self.request = worker.Channel(self.pool, ORIGIN, BUILD)
        self.history = []
        self.target = self.relay
        self.enterContext(patch("requests.Session.post", autospec=True, side_effect=self.send))

    def send(self, session, url, **kwargs):
        import requests
        self.assertFalse(session.trust_env)
        self.assertFalse(kwargs["allow_redirects"])
        self.assertTrue(kwargs["stream"])
        self.assertEqual(url, ORIGIN+PATH)
        self.history.append(kwargs["headers"])
        response = self.target(kwargs["headers"])
        result = requests.Response()
        result.status_code = response.status_code
        result._content, result._content_consumed = response.content, True
        return result

    def relay(self, headers):
        result = self.http.post(PATH, headers=headers)
        self.assertIn("no-store", result.headers["Cache-Control"])
        return result

    def test_remote_client_and_separate_worker(self):
        from studio import cloud, pg_encoder, pg_store
        self.assertIsInstance(self.api.swarm.org_index.encoder, pg_encoder.Client)
        other = pg_store.Pool(self.pool.fixture_dsn, schema=self.schema, shared=True)
        self.addCleanup(other.close)
        del os.environ["CLOUD_OWNER_EMAIL"], os.environ["CLOUD_GOOGLE_CLIENT_ID"]
        with patch.object(cloud, "Pool", return_value=other):
            service = worker.connect()
        self.assertEqual(self.api.config, service.config)
        self.assertEqual(self.api.swarm.db_path.record_namespace, service.swarm.db_path.record_namespace)
        self.assertIsNone(getattr(service.swarm, "org_index", None))
        self.assertEqual(len(self.history), 1)

    def test_retired_environment_does_not_block_existing_signed_team(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from fastapi.testclient import TestClient
        from studio import cloud, cloud_assembly, org_founder, org_store, pg_store, sdk
        # Establish a real signed founder and collaboration scope before either
        # process reopens this database under stale, unrelated hosted settings.
        home = Path(self.enterContext(TemporaryDirectory()))
        founder = sdk.Client.create(home/"founder", lambda packet: cloud_assembly.exchange(self.api, packet))
        team = cloud_assembly.status(self.api)
        invitation = cloud_assembly.change(self.api, dict(action="invite", batch=team["batch"],
            founder=True, founder_revision=team["founder_revision"]), authorize=lambda:True)["invitation"]
        self.assertEqual(founder.join(invitation, dict(name="Fixture Lead", role="Coordinator",
            region="Global", qualifications="Synthetic test", introduction="Test signed scope."))["member"], "coordinator")
        access = cloud_assembly.status(self.api)["access"]
        cloud_assembly.change(self.api, dict(action="access", preview=access["preview"], enabled=True,
            goal="Retain signed team"), authorize=lambda:True)
        original = founder.status()
        namespace = self.api.swarm.db_path.record_namespace

        api_pool = pg_store.Pool(self.pool.fixture_dsn, schema=self.schema, shared=True)
        self.addCleanup(api_pool.close)
        api_env = dict(CLOUD_API_MODEL="old-hosted-api", CLOUD_INFERENCE_ROUTES="unused-api-routes",
                       CLOUD_REPOSITORIES="old-repository", CLOUD_ENGINEERING_PROFILES="old-profile",
                       STUDIO_RPC_ROLLOUTS="old-rollout")
        with patch.dict(os.environ, api_env):
            api = cloud.Service(cloud.Config.env(), api_pool)
            self.assertEqual(api.config.model, "")
        self.http = self.enterContext(TestClient(cloud.routes(api), base_url=ORIGIN))

        def api_relay(headers):
            with patch.dict(os.environ, api_env):
                return self.relay(headers)
        self.target = api_relay
        other = pg_store.Pool(self.pool.fixture_dsn, schema=self.schema, shared=True)
        self.addCleanup(other.close)
        with patch.dict(os.environ, CLOUD_API_MODEL="old-hosted-worker", CLOUD_INFERENCE_ROUTES="unused-worker-routes"):
            # Retired settings are unrelated on the two processes. No obsolete
            # value may become a model choice, a credential, or a request.
            profile = self.request("profile")
            self.assertEqual(profile["model"], "")
            self.assertNotIn("old-hosted", json.dumps(profile))
            with patch.object(cloud, "Pool", return_value=other):
                service = worker.connect()
            self.assertEqual(os.environ["CLOUD_API_MODEL"], "old-hosted-worker")
        self.assertEqual(api.config, service.config)
        self.assertEqual(service.swarm.db_path.record_namespace, namespace)
        self.assertFalse(hasattr(service.swarm, "org_api_request"))
        self.assertEqual(founder.status(), original)
        state = cloud_assembly.status(service)
        self.assertEqual(state["placed"], 1)
        self.assertTrue(state["access"]["enabled"])
        with org_store.database(service.swarm.db_path) as db:
            self.assertFalse(org_founder.pending(db))
            self.assertFalse(org_store.settings(db)["enabled"])
            self.assertFalse(db.execute("SELECT 1 FROM org_turns").fetchone())

    def test_nonblank_profile_model_does_not_configure_worker(self):
        from studio import cloud
        original = worker._profile
        def changed(service):
            return dict(original(service), model="unexpected-hosted-model")
        with patch.object(worker, "_profile", side_effect=changed):
            with patch.object(self.pool, "close") as closed, patch.object(cloud, "Service") as start:
                with self.assertRaisesRegex(ValueError, "settings do not match"):
                    worker.connect()
                closed.assert_called_once()
                start.assert_not_called()

    def test_one_use_and_no_credential_transfer(self):
        data = self.request("profile")
        self.assertEqual(data["alias"], ALIAS)
        self.assertNotIn(self.key, json.dumps([data, self.history]))
        self.assertEqual(self.relay(self.history[-1]).status_code, 403)
        with self.pool.connection() as pg:
            self.assertEqual(pg.execute("SELECT count(*) FROM studio_worker_tickets").fetchone(), (0,))

    def test_origin_purpose_and_release(self):
        def intercept(headers):
            value = headers["Authorization"]
            for attempt in (
                self.http.post(ALIAS+PATH, headers=headers),
                self.http.post(PATH, headers={**headers, "Origin": ORIGIN}),
                self.http.post(PATH, headers=headers, json={}),
                self.http.post(PATH+"&op=worker", headers=headers),
                self.http.get(PATH, headers=headers),
                self.http.post(PATH, headers={"Authorization":value.replace("profile.", "meet.")}),
            ):
                self.assertEqual(attempt.status_code, 403)
            for name, replacement in (("VERCEL_GIT_COMMIT_SHA", "b"*40), ("VERCEL_ENV", "preview"),
                                      ("STUDIO_REMOTE_WORKER", "0")):
                with patch.dict(os.environ, {name: replacement}):
                    self.assertEqual(self.relay(headers).status_code, 403)
            return self.relay(headers)
        self.target = intercept
        self.assertEqual(self.request("profile")["origin"], ORIGIN)

    def test_expired_or_different_workspace(self):
        def expired(headers):
            with self.pool.connection() as pg:
                pg.execute("UPDATE studio_worker_tickets SET expires=clock_timestamp()")
            return self.relay(headers)
        self.target = expired
        with self.assertRaises(PermissionError):
            self.request("profile")
        self.target = self.relay
        for name in ("namespace", "deployment"):
            with patch.object(self.request, name, "different"):
                with self.assertRaises(PermissionError):
                    self.request("profile")
        with patch.dict(os.environ, CLOUD_VAULT_KEY=secrets.token_urlsafe(32)):
            with self.assertRaises(PermissionError):
                self.request("profile")
        self.assertEqual(self.request("profile")["origin"], ORIGIN)

    def test_connection_restrictions_and_no_calendar_fallback(self):
        for url in ("http://localhost", ORIGIN+"/", "https://name@example.net", ORIGIN+"\n"):
            with self.assertRaises(ValueError):
                worker.Channel(self.pool, url, BUILD)
        with self.assertRaises(ValueError):
            self.request("invoke")
        self.assertEqual(self.history, [])
        with self.assertRaises(PermissionError):
            self.request("invitations")
        with self.assertRaises(PermissionError):
            self.request("meet")

    def test_mismatched_settings_do_not_configure_a_worker(self):
        from studio import cloud
        for name, value in (("CLOUD_VIEWERS", "another@example.org"),
                            ("CLOUD_SERVICE_CONNECTIONS", "[]"), ("STUDIO_PGVECTOR", "0")):
            with self.subTest(name=name):
                def changed(headers):
                    with patch.dict(os.environ, {name: value}):
                        return self.relay(headers)
                self.target = changed
                with patch.object(self.pool, "close") as closed, patch.object(cloud, "Service") as start:
                    with self.assertRaisesRegex(ValueError, "settings do not match"):
                        worker.connect()
                    closed.assert_called_once()
                    start.assert_not_called()

    def test_probe_without_worker_uses_no_local_model(self):
        with patch("studio.org_semantic.hosted_index", side_effect=AssertionError()):
            report = self.request("probe")
        self.assertFalse(report["encoder"])
        self.assertFalse(report["matched"])
        self.assertTrue(report["pgvector"])
