"""Two Studio instances, one disposable PostgreSQL schema, synthetic HTTPS only."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib.util import find_spec
import json
import os
import secrets
from threading import Barrier, Event
import time
from unittest import SkipTest, TestCase
from unittest.mock import Mock, patch

if not os.getenv("STUDIO_TEST_PG_URL") or not all(find_spec(name) for name in
                                                 ("psycopg", "psycopg_pool", "cryptography", "fastapi")):
    raise SkipTest("Requires a disposable STUDIO_TEST_PG_URL and the cloud dependencies.")

from studio import cloud, cloud_daemon, cloud_provider, cloud_view, org_runtime, org_store
from studio.pg_store import Pool
from tests.pg_fixture import pg_pool
from tests.test_cloud_provider import reply, response


class SharedDispatch(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())
        with self.pool.connection() as pg:
            self.schema, = pg.execute("SELECT current_schema()").fetchone()
        self.config = cloud.Config("https://portal.example.org", "fixture.apps.googleusercontent.com",
                                   "owner@example.org", ("reader@example.org",),
                                   secrets.token_urlsafe(32), "test-hosted-model", workers=2)
        self.calls = []
        self.before = self.during = None
        self.enterContext(patch.object(cloud_provider, "HTTPSConnection", side_effect=self.transport))
        for target in ("studio.codex_runner.request", "studio.swarm.Swarm._request", "urllib.request.urlopen"):
            guard = self.enterContext(patch(target, side_effect=AssertionError("Local fixtures only")))
            self.addCleanup(guard.assert_not_called)
        self.owner = cloud.Service(self.config, self.pool)
        self.worker = self.cold()
        self.worker.heartbeat()
        self.action("save-key", value="sk-test-"+secrets.token_urlsafe(32), revision=0)
        self.now = int(time.time())

    def cold(self, config=None):
        pool = Pool(os.environ["STUDIO_TEST_PG_URL"], schema=self.schema)
        self.addCleanup(pool.close)
        return cloud.Service(config or self.config, pool)

    def action(self, op, *, status=200, **data):
        result = self.owner.owner_action(op, data, "")
        self.assertEqual(result.status_code, status)
        return json.loads(result.body)

    def start(self, budget):
        version = self.owner.settings()["version"]
        return self.action("control", action="start", version=version, request_id=f"start-{version}",
                           model=self.config.model, key_revision=1, confirm_spend=True,
                           goal="Check the scale in the diagram.", budget=budget)

    def stop(self):
        version = self.owner.settings()["version"]
        return self.action("control", action="stop", version=version, request_id=f"stop-{version}")

    def rows(self, service, sql):
        with org_store.database(service.swarm.db_path) as db:
            return list(map(tuple, db.execute(sql)))

    def tick(self, service, after=0):
        return org_runtime.process_one(service.swarm, clock=lambda: self.now + after)

    def transport(self, *args, **options):
        # The service uses the actual provider, including vault read and final
        # authorization. Pause either side of that gate without network I/O.
        conn = Mock()
        if self.before:
            self.before()

        def send(method, path, *, body, headers):
            request = json.loads(body)
            actor = json.loads(request["input"])["you"]["id"]
            self.calls.append((actor, request["model"], request["reasoning"]["effort"]))
            if self.during:
                self.during()
            result = dict(title="Scale comparison", report="Review the second scale.", signal="progress",
                          focus="Confirm both scales for " + actor, outlook="", memory="", revisit_minutes=60,
                          messages=[], read="", reference="", team_lesson="",
                          management=dict(action="", member_id="", rank="", role="", region="", reason=""),
                          project=dict(action="", id=0, title="", body="", status="", lead_id=""),
                          deliverable=dict(kind="", title="", body="", code="", fixture="", revision_of=0))
            conn.getresponse.return_value = reply(response(result))

        conn.request.side_effect = send
        return conn

    def test_daemon_heartbeat_shutdown_and_restart_honor_one_call(self):
        def pulse():
            with self.pool.connection() as pg:
                return pg.execute("SELECT seen FROM studio_presence WHERE id=1").fetchone()[0]

        def wait_for(check):
            deadline = time.monotonic() + 6
            while not check():
                self.assertLess(time.monotonic(), deadline, "Daemon did not advance")
                time.sleep(.01)

        # Remove the fixture heartbeat so only the daemon can make Start available.
        with self.pool.connection() as pg:
            pg.execute("DELETE FROM studio_presence")
        self.assertFalse(self.owner.presence()[1])
        with ThreadPoolExecutor(max_workers=1) as thread:
            for restart in (False, True):
                service = self.cold() if restart else self.worker
                previous = pulse() if restart else None
                daemon = thread.submit(cloud_daemon.run, service, interval=.02, heartbeat=.05)
                try:
                    wait_for(lambda: self.owner.presence()[1] and pulse() != previous)
                    if not restart:
                        self.start(1)
                        wait_for(lambda: self.rows(self.owner, "SELECT status FROM org_turns") == [("completed",)])
                    # Wait through another heartbeat and multiple live scheduler polls.
                    seen = pulse()
                    wait_for(lambda: pulse() > seen)
                finally:
                    service.swarm.org_shutdown.set()
                    daemon.result(timeout=5)
                self.assertTrue(self.owner.settings()["authorized"])
                self.assertEqual(self.owner.settings()["active"], 0)
                self.assertEqual([c[0] for c in self.calls], ["coordinator"])
                self.assertEqual(self.rows(self.owner, "SELECT status,charged,input_tokens,output_tokens FROM org_turns"),
                                 [("completed", 1, 125, 34)])

    def test_two_concurrent_sends_share_charges_and_reopen_role_state(self):
        self.start(2)
        gate = Barrier(3, timeout=8)
        release = Event()

        def wait_for_both():
            gate.wait()
            self.assertTrue(release.wait(10))

        self.during = wait_for_both
        with ThreadPoolExecutor(max_workers=2) as threads:
            steps = [threads.submit(self.tick, svc) for svc in (self.owner, self.worker)]
            try:
                gate.wait()
                view = cloud_view.snapshot(self.cold().swarm, self.now)
                self.assertEqual(view["usage"]["calls"], 2)
                self.assertEqual({m["id"] for m in view["members"] if m["working"]},
                                 {"coordinator", "engineering"})
            finally:
                release.set()
            self.assertTrue(all(f.result() for f in steps))
        self.during = None
        fresh = self.cold()
        self.assertTrue(fresh.settings()["authorized"])
        self.assertFalse(self.tick(fresh, 10))
        self.assertEqual(len(self.calls), 2)
        for svc in (self.owner, self.worker, fresh):
            self.assertCountEqual(self.rows(svc, """SELECT member_id,model,effort FROM org_turns t
                    JOIN org_reasoning r ON t.id=r.turn_id WHERE status='completed' AND charged=1
                    AND input_tokens=125 AND output_tokens=34"""), self.calls)
            self.assertCountEqual(self.rows(svc, "SELECT id,focus FROM org_minds WHERE turns=1"),
                                  [(actor, "Confirm both scales for " + actor) for actor, _, _ in self.calls])

    def test_first_preparing_dm_holds_final_call_across_pools_and_restart(self):
        self.action("message", member_id="coordinator", body="Check the next scale.",
                    request_id="owner-message", version=1)
        self.start(1)
        ready, release = Event(), Event()

        def pause_first():
            if not ready.is_set():
                ready.set()
                self.assertTrue(release.wait(10))

        self.before = pause_first
        with ThreadPoolExecutor(max_workers=1) as threads:
            first = threads.submit(self.tick, self.worker)
            try:
                self.assertTrue(ready.wait(8))
                self.assertEqual(self.owner.settings()["active"], 1)
                self.assertFalse(self.tick(self.owner))
                self.assertFalse(self.calls)
            finally:
                release.set()
            self.assertTrue(first.result())
        self.assertEqual([c[0] for c in self.calls], ["coordinator"])
        self.assertEqual(self.rows(self.owner, "SELECT status,charged FROM org_turns"), [("completed", 1)])
        self.stop()
        self.start(1)
        fresh = self.cold()
        self.assertFalse(self.tick(fresh, 86399))
        self.assertTrue(self.tick(fresh, 86400))
        self.assertEqual(len(self.calls), 2)

    def stop_across_pools(self, *, paid):
        self.start(1)
        ready, release = Event(), Event()

        def pause():
            ready.set()
            self.assertTrue(release.wait(10))

        if paid:
            self.during = pause
        else:
            self.before = pause
        with ThreadPoolExecutor(max_workers=1) as threads:
            work = threads.submit(self.tick, self.worker)
            try:
                self.assertTrue(ready.wait(8))
                self.assertFalse(self.stop()["enabled"])
                self.assertFalse(self.cold().settings()["authorized"])
                if paid:
                    self.action("save-key", status=409, value=None, revision=1)
            finally:
                release.set()
            self.assertTrue(work.result())
        fresh = self.cold()
        self.assertFalse(self.tick(fresh, 60))
        self.assertEqual(len(self.calls), int(paid))
        self.assertEqual(self.rows(fresh, "SELECT status,charged,input_tokens,output_tokens FROM org_turns"),
                         [("interrupted", 1, 125, 34) if paid else ("interrupted", 0, None, None)])
        self.assertEqual(self.rows(fresh, "SELECT sum(turns) FROM org_minds"), [(0,)])
        self.assertEqual(self.rows(fresh, "SELECT count(*) FROM org_events WHERE title='Scale comparison'"), [(0,)])
        self.assertEqual(fresh.settings()["active"], 0)

    def test_stop_before_send(self):
        self.stop_across_pools(paid=False)

    def test_stop_after_send_keeps_usage_only(self):
        self.stop_across_pools(paid=True)

    def test_expired_preparation_cannot_spend_after_the_other_pool_reclaims_it(self):
        self.start(1)

        def delay_until_reclaimed():
            # The first provider has loaded the key but cannot charge until
            # its own before_send runs. A second worker reaches lease expiry.
            self.before = None
            self.assertTrue(self.tick(self.owner, org_runtime.LEASE))

        self.before = delay_until_reclaimed
        self.assertTrue(self.tick(self.worker))
        fresh = self.cold()
        self.assertEqual([c[0] for c in self.calls], ["coordinator"])
        self.assertEqual(self.rows(fresh, "SELECT status,charged FROM org_turns ORDER BY id"),
                         [("expired", 0), ("completed", 1)])
        self.assertFalse(self.tick(fresh, org_runtime.LEASE + 5))

    def test_wrong_model_and_replaced_epoch_cannot_send(self):
        self.start(1)
        changed = self.cold(replace(self.config, model="other-model"))
        self.assertFalse(changed.settings()["authorized"])
        self.assertFalse(self.tick(changed))
        self.assertFalse(self.calls)

        def replace_epoch():
            self.stop()
            self.start(1)

        self.before = replace_epoch
        self.assertTrue(self.tick(self.worker))
        self.assertFalse(self.calls)
        self.before = None
        self.assertTrue(self.tick(self.cold(), 5))
        self.assertEqual(self.rows(self.owner, "SELECT status,charged FROM org_turns ORDER BY id"),
                         [("interrupted", 0), ("completed", 1)])
