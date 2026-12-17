"""Hosted worker bursts through independent PostgreSQL pools and scripted HTTPS."""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
import json
from queue import Queue, Empty
import secrets
from threading import Event
import time
from unittest import TestCase

from tests import test_pg_dispatch as dispatch
from tests.test_cloud_provider import reply
from studio import cloud, cloud_view, org_store


SLOTS = ("openai", "engineering", "marketing", "developers", "community")
CONTACTS = ("coordinator", "engineering", "marketing", "developers", "community",
            "design", "developer-products", "community-spanish")


class ParallelDispatch(TestCase):
    def setUp(self):
        # Reuse SharedDispatch's disposable pg_pool schema and network guards.
        f = self.f = dispatch.SharedDispatch()
        self.addCleanup(f.doCleanups)
        self.routes = {}
        self.sent = []
        self.retries = {}
        self.missing_usage = False
        self.arrivals = Queue()
        self.limit = 0
        f.transport = self.transport
        f.setUp()
        f.config = replace(f.config, workers=8)
        f.owner = cloud.Service(f.config, f.pool)
        f.worker = f.cold()
        f.worker.heartbeat()
        self.revision = 1  # SharedDispatch creates a default credential.
        for slot in SLOTS:
            key = "sk-fixture-" + secrets.token_urlsafe(32)
            self.routes["Bearer " + key] = slot
            self.save(slot, key)
        self.sectors = dict(f.rows(f.owner, "SELECT id,sector FROM org_members"))

    def save(self, slot, value):
        result = self.f.action("save-key", slot=slot, value=value, revision=self.revision)
        self.revision += 1
        self.assertEqual(result["revision"], self.revision)

    def start(self, *, budget=96, concurrency=8):
        f = self.f
        version = f.owner.settings()["version"]
        return f.action("control", action="start", version=version, request_id=f"burst-{version}",
                        key_revision=self.revision, model=f.config.model, confirm_spend=True,
                        budget=budget, concurrency=concurrency, goal="Compare the two scales.")

    def transport(self, *args, **kwargs):
        conn = dispatch.SharedDispatch.transport(self.f, *args, **kwargs)
        send = conn.request.side_effect

        def request(method, path, *, body, headers):
            packet = json.loads(body)
            who = json.loads(packet["input"])["you"]["id"]
            slot = self.routes.get(headers.get("Authorization"))
            # Capture only the slot name, never a credential, in diagnostics.
            self.sent.append((who, slot))
            self.assertLessEqual(len(self.sent), self.limit, "Extra provider send")
            send(method, path, body=body, headers=headers)
            if who in self.retries:
                conn.getresponse.return_value = reply(
                    {"error": {"code": "rate_limit_exceeded"}}, status=429,
                    **{"Retry-After": str(self.retries[who])})
            elif self.missing_usage:
                result = json.loads(conn.getresponse.return_value.getvalue())
                del result["usage"]
                conn.getresponse.return_value = reply(result, **{
                    "x-ratelimit-remaining-requests": "0", "x-ratelimit-reset-requests": "5m"})
            self.arrivals.put(who)
            self.assertTrue(self.release[who].wait(15), "Worker remained blocked")

        conn.request.side_effect = request
        return conn

    @contextmanager
    def batch(self, count, *, after=0):
        f = self.f
        self.limit = len(self.sent)+count
        self.release = {who: Event() for who in self.sectors}
        with ThreadPoolExecutor(max_workers=count) as pool:
            futures = [pool.submit(f.tick, f.worker if i%2 else f.owner, after) for i in range(count)]
            names = []
            try:
                deadline = time.monotonic()+10
                while len(names) < count:
                    try:
                        names.append(self.arrivals.get(timeout=.05))
                    except Empty:
                        for future in futures:
                            if future.done():
                                self.fail(f"Turn ended before the burst arrived: {future.result()}, sent {names}")
                        self.assertLess(time.monotonic(), deadline, f"Only {names} sent")
                self.assertEqual(len(set(names)), count)
                yield names
            finally:
                for event in self.release.values():
                    event.set()
            for future in futures:
                self.assertTrue(future.result(timeout=5))

    def assert_routes(self, names, *, fallback=()):
        expected = [(who, "openai" if self.sectors[who] in ("studio", *fallback) else self.sectors[who])
                    for who in names]
        self.assertCountEqual(self.sent, expected)
        self.assertEqual(len(self.f.calls), len(expected))

    def test_eight_in_flight_with_five_credentials_and_no_ninth_reservation(self):
        f = self.f
        self.start()
        fresh = f.cold()
        with self.batch(8) as names:
            self.assertEqual(set(slot for _, slot in self.sent), set(SLOTS))
            self.assert_routes(names)
            self.assertEqual(fresh.settings()["active"], 8)
            self.assertFalse(f.tick(fresh))
            view = cloud_view.snapshot(fresh.swarm, f.now)
            self.assertEqual(view["usage"]["calls"], 8)
            self.assertEqual({m["id"] for m in view["members"] if m["working"]}, set(names))
        self.assertEqual(f.rows(f.cold(), """SELECT count(*),sum(charged),sum(input_tokens),sum(output_tokens)
                         FROM org_turns WHERE status='completed'"""), [(8, 8, 1000, 272)])

    def test_eight_owner_dms_share_exact_budget_and_inherit_only_unset_slot(self):
        f = self.f
        self.save("developers", None)
        for i, member in enumerate(CONTACTS):
            f.action("message", member_id=member, body="Please review the diagram.",
                     version=1, request_id=f"diagram-{i}")
        self.start(budget=8)
        with self.batch(8) as names:
            self.assertCountEqual(names, CONTACTS)
            self.assert_routes(names, fallback=("developers",))
        fresh = f.cold()
        self.assertFalse(f.tick(fresh, 3601))
        self.assertEqual(f.rows(fresh, "SELECT count(*) FROM org_events WHERE kind='message' AND unread=1"), [(0,)])
        self.assertEqual(f.rows(fresh, "SELECT count(*) FROM org_turns WHERE status='completed'"), [(8,)])

    def test_owner_lower_limit_caps_all_pools_even_before_send(self):
        f = self.f
        self.start(concurrency=3)
        ready, resume = Event(), Event()

        def pause_first():
            if not ready.is_set():
                ready.set()
                self.assertTrue(resume.wait(15))

        f.before = pause_first
        with ThreadPoolExecutor(max_workers=1) as pool:
            preparer = pool.submit(f.tick, f.worker)
            try:
                self.assertTrue(ready.wait(5))
                with self.batch(2):
                    self.assertFalse(f.tick(f.cold()))
                    self.assertEqual(f.owner.settings()["active"], 3)
                    self.assertFalse(f.stop()["enabled"])
                    f.action("save-key", slot="engineering", revision=self.revision, value=None, status=409)
            finally:
                resume.set()
            self.assertTrue(preparer.result(timeout=5))
        self.assertEqual(len(self.sent), 2)
        self.assertCountEqual(f.rows(f.cold(), "SELECT status,charged,input_tokens FROM org_turns"),
                              [("interrupted", 0, None), ("interrupted", 1, 125), ("interrupted", 1, 125)])
        self.save("engineering", None)

    def test_stale_epoch_cannot_send_after_lower_concurrency_restart(self):
        f = self.f
        self.start()

        def restart():
            f.stop()
            self.start(concurrency=1)

        f.before = restart
        self.assertTrue(f.tick(f.worker))
        self.assertFalse(self.sent)
        f.before = None
        with self.batch(1, after=5):
            self.assertFalse(f.tick(f.cold(), after=5))
        self.assertEqual(f.rows(f.cold(), "SELECT status,charged FROM org_turns ORDER BY id"),
                         [("interrupted", 0), ("completed", 1)])

    def test_stop_start_preserves_global_throttle_and_floor_requires_two_successes(self):
        f = self.f
        self.start(concurrency=2)
        self.retries["coordinator"] = 120
        with self.batch(1):
            pass
        f.stop()
        self.start(concurrency=2)
        fresh = f.cold()
        self.assertEqual(fresh.settings()["capacity"]["retry_at"], f.now+120)
        self.assertFalse(f.tick(fresh, 119))
        self.retries.clear()
        with self.batch(1, after=120):
            self.assertFalse(f.tick(fresh, 120))
        self.assertEqual(fresh.settings()["capacity"]["effective"], 1)
        with self.batch(1, after=125):
            self.assertFalse(f.tick(fresh, 125))
        self.assertEqual(fresh.settings()["capacity"]["effective"], 2)
        self.assertEqual(len(self.sent), 3)

    def test_old_plan_without_capacity_waits_for_new_start_then_honors_429(self):
        f = self.f
        self.start(concurrency=2)
        # An older running deployment pinned the model, epoch and budget but
        # had no persistent place to record a provider hold.
        with org_store.database(f.owner.swarm.db_path, write=True) as db:
            db.execute("DROP TABLE org_api_capacity")
        cold = f.cold()
        self.assertTrue(cold.settings()["enabled"])
        self.assertFalse(cold.settings()["authorized"])
        self.assertFalse(f.tick(cold))
        self.assertFalse(self.sent)
        f.stop()
        self.start(concurrency=2)
        self.assertTrue(cold.settings()["authorized"])
        self.retries["coordinator"] = 240
        with self.batch(1):
            pass
        capacity = cold.settings()["capacity"]
        self.assertEqual((capacity["effective"], capacity["retry_at"]), (1, f.now+240))
        self.assertFalse(f.tick(cold, 5))
        self.assertFalse(f.tick(f.worker, 239))
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(f.rows(cold, "SELECT status,charged,input_tokens FROM org_turns"),
                         [("failed", 1, None)])

    def test_exhausted_headers_survive_missing_usage(self):
        f = self.f
        self.start(concurrency=2)
        self.missing_usage = True
        with self.batch(1):
            pass
        cold = f.cold()
        capacity = cold.settings()["capacity"]
        self.assertEqual((capacity["effective"], capacity["retry_at"]), (1, f.now+300))
        self.assertFalse(f.tick(cold, 60))
        self.assertFalse(f.tick(f.worker, 299))
        self.assertEqual(f.rows(cold, "SELECT status,charged,input_tokens FROM org_turns"),
                         [("failed", 1, None)])
        self.assertEqual(len(self.sent), 1)

    def test_overlapping_rate_limits_cool_once_preserve_longest_wait_and_recover_gradually(self):
        f = self.f
        self.start(budget=240)
        self.retries = {"coordinator": 75, "engineering": 145, "marketing": 93}
        ready, resume = Event(), Event()

        def pause():
            ready.set()
            self.assertTrue(resume.wait(15))

        with self.batch(4) as names:
            self.assertTrue(set(self.retries).issubset(names))
            with ThreadPoolExecutor(max_workers=1) as pool:
                f.before = pause
                waiting = pool.submit(f.tick, f.worker)
                try:
                    self.assertTrue(ready.wait(5))
                    for n, who in enumerate(self.retries, 1):
                        self.release[who].set()
                        deadline = time.monotonic()+5
                        while f.rows(f.owner, "SELECT count(*) FROM org_turns WHERE finished_at IS NOT NULL") != [(n,)]:
                            self.assertLess(time.monotonic(), deadline)
                            time.sleep(.01)
                        self.assertEqual(f.owner.settings()["capacity"]["effective"], 4)
                finally:
                    resume.set()
                self.assertTrue(waiting.result(timeout=5))
        # Even the successful in-flight sibling cannot lift the provider hold.
        self.assert_routes(names)
        self.assertEqual(f.rows(f.owner, "SELECT count(*) FROM org_turns WHERE charged=0"), [(1,)])
        self.assertEqual(f.rows(f.owner, "SELECT count(*) FROM org_turns WHERE charged=1 AND input_tokens IS NULL"),
                         [(3,)])
        f.before = None
        self.retries.clear()
        cold = f.cold()
        state = cold.settings()
        self.assertTrue(state["enabled"])
        self.assertEqual(state["capacity"]["retry_at"], f.now+145)
        self.assertEqual(state["capacity"]["effective"], 4)
        self.assertFalse(f.tick(cold, 144))
        with self.batch(4, after=145):
            self.assertFalse(f.tick(cold, 145))
        self.assertEqual(f.cold().settings()["capacity"]["effective"], 5)
        self.assertEqual(len(self.sent), 8)
