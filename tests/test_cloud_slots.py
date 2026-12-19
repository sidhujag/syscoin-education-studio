"""Production HTTP contract for team credentials, using a disposable local PG schema."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from importlib.util import find_spec
import os
import secrets
from threading import Barrier
import time
from unittest import SkipTest, TestCase
from unittest.mock import patch

if (not os.getenv("STUDIO_TEST_PG_URL")
        or not all(find_spec(name) for name in ("fastapi", "cryptography", "psycopg", "psycopg_pool"))
        or not any(find_spec(name) for name in ("httpx2", "httpx"))):
    raise SkipTest("Requires a disposable STUDIO_TEST_PG_URL, cloud dependencies and httpx2 or httpx.")

from fastapi.testclient import TestClient
from studio import cloud, cloud_identity, org_runtime, org_store
from tests.pg_fixture import pg_pool


API = "/api/studio?op="
SLOTS = ("openai", "engineering", "marketing", "developers", "community")


class CloudSlots(TestCase):
    def setUp(self):
        self.pool = self.enterContext(pg_pool())
        self.enterContext(patch.dict(os.environ, {"STUDIO_MODEL_PROVIDER": "api",
                                                 "STUDIO_INITIAL_ROSTER": "demo"}, clear=True))
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("offline")))
        self.enterContext(patch("socket.getaddrinfo", side_effect=AssertionError("offline")))
        self.enterContext(patch.object(cloud_identity, "_verify", side_effect=self.identity))
        scheduler = self.enterContext(patch.object(org_runtime, "process_one", return_value=False))
        self.addCleanup(scheduler.assert_not_called)
        self.config = cloud.Config("https://studio.example.org", "synthetic.apps.googleusercontent.com",
                                   "owner@example.org", ("reader@example.org",), secrets.token_urlsafe(32),
                                   "hosted-model", workers=2, deployment="dpl_fixture")
        self.keys = {slot: "sk-fixture-" + secrets.token_urlsafe(32) for slot in SLOTS}
        self.service = cloud.Service(self.config, self.pool)
        self.service.heartbeat()
        self.owner = self.open(self.service)
        self.login(self.owner, "owner")

    def open(self, service, cookies=None):
        return self.enterContext(TestClient(cloud.routes(service), base_url=self.config.origin,
            headers={"X-Studio-Request": "1", "Origin": self.config.origin}, cookies=cookies))

    def cold(self):
        return self.open(cloud.Service(self.config, self.pool), self.owner.cookies)

    @staticmethod
    def identity(credential, client):
        name, nonce = credential.split("/")
        now = int(time.time())
        return dict(email=name+"@example.org", iss="accounts.google.com", aud=client, nonce=nonce,
                    sub="synthetic-"+name, hd="example.org", email_verified=True, iat=now-1, exp=now+3600)

    def login(self, client, name):
        nonce = self.post("nonce", {}, client=client)["nonce"]
        self.post("login", {"credential": name+"/"+nonce}, client=client)

    def masked(self, response):
        self.assertNotIn("sk-fixture-", response.text)
        for key in self.keys.values():
            self.assertNotIn(key[11:27], response.text)

    def post(self, op, body, status=200, client=None):
        reply = (client or self.owner).post(API+op, json=body)
        self.assertEqual(reply.status_code, status, op)
        self.assertIn("no-store", reply.headers["cache-control"])
        if op != "reveal-key" or status != 200:
            self.masked(reply)
        return reply.json()

    def settings(self, revision, configured, client=None):
        response = (client or self.owner).get(API+"settings")
        self.assertEqual(response.status_code, 200)
        self.masked(response)
        state = response.json()
        self.assertEqual(set(state["routes"]), set(SLOTS))
        self.assertEqual(state["key"], state["routes"]["openai"])
        for slot, item in state["routes"].items():
            self.assertEqual(item["revision"], revision, slot)
            self.assertIs(item["configured"], slot in configured, slot)
        return state

    def start(self, revision, **overrides):
        return dict(action="start", budget=24, goal="Review status", version=1, request_id="start01",
                    key_revision=revision, model=self.config.model, confirm_spend=True) | overrides

    def save(self, slot, revision, status=200):
        return self.post("save-key", dict(slot=slot, value=self.keys[slot], revision=revision), status)

    def reveal(self, slot, revision, client=None):
        return self.post("reveal-key", dict(slot=slot, revision=revision), client=client)["value"]

    def test_global_revision_all_routes_and_legacy_default(self):
        self.settings(0, ())
        self.post("save-key", dict(value=self.keys["openai"], revision=0))
        for revision, slot in enumerate(SLOTS[1:], 1):
            self.save(slot, revision)
            self.settings(revision+1, SLOTS[:revision+1])
        cold = self.cold()
        self.settings(5, SLOTS, cold)
        for slot in SLOTS:
            self.assertEqual(self.reveal(slot, 5, cold), self.keys[slot])
        self.assertEqual(self.post("reveal-key", {}, client=cold), {"value": self.keys["openai"]})
        self.post("save-key", dict(slot="developers", revision=5, value=None))
        self.settings(6, set(SLOTS)-{"developers"}, cold)
        self.assertIsNone(self.reveal("developers", 6, cold))
        self.assertEqual(self.reveal("openai", 6), self.keys["openai"])
        self.assertEqual(self.reveal("community", 6), self.keys["community"])

    def test_start_requires_default_even_with_team_key(self):
        self.save("marketing", 0)
        self.settings(1, {"marketing"})
        self.assertIsNone(self.post("reveal-key", {})["value"])
        self.post("control", self.start(1), 409)
        self.save("openai", 1)
        self.post("control", self.start(2))
        state = self.settings(2, {"openai", "marketing"}, self.cold())
        self.assertTrue(state["enabled"] and state["authorized"])
        self.save("engineering", 2, 409)
        self.post("save-key", dict(slot="marketing", value=None, revision=2), 409)
        self.assertEqual(self.reveal("marketing", 2), self.keys["marketing"])
        self.post("control", dict(action="stop", version=state["version"], request_id="stop01"))
        self.post("save-key", dict(value=None, revision=2))
        self.settings(3, {"marketing"})
        self.post("control", self.start(3, version=3, request_id="start02"), 409)

    def test_stale_route_revision_blocks_save_reveal_and_start(self):
        self.save("openai", 0)
        self.save("engineering", 1)
        other = self.cold()
        old = self.settings(2, {"openai", "engineering"}, other)
        self.save("community", 2)
        for slot in ("openai", "engineering"):
            self.post("save-key", dict(slot=slot, value=None, revision=2), 409, other)
            self.post("reveal-key", dict(slot=slot, revision=2), 409, other)
        self.post("control", self.start(old["key"]["revision"]), 409, other)
        self.assertFalse(self.settings(3, {"openai", "engineering", "community"}, other)["enabled"])

    def test_slot_and_revision_are_checked_before_reveal_or_write(self):
        self.save("openai", 0)
        for slot in ("unknown", "", None, "Engineering", "engineering "):
            with self.subTest(slot=slot):
                self.post("reveal-key", dict(slot=slot, revision=1), 400)
                self.post("save-key", dict(slot=slot, value=self.keys["marketing"], revision=1), 400)
        for revision in ({}, {"revision": True}, {"revision": "1"}, {"revision": None}):
            with self.subTest(revision=revision):
                self.post("reveal-key", dict(slot="engineering", **revision), 400)
                self.post("save-key", dict(slot="engineering", value=self.keys["engineering"], **revision), 400)
        self.settings(1, {"openai"})

    def test_duplicate_key_not_copied_between_slots(self):
        self.save("openai", 0)
        self.save("engineering", 1)
        for source, target in (("openai", "developers"), ("engineering", "marketing"), ("engineering", "openai")):
            reply = self.owner.post(API+"save-key", json=dict(value=self.keys[source], revision=2, slot=target))
            self.assertIn(reply.status_code, (400, 409))
            self.masked(reply)
        self.settings(2, {"openai", "engineering"})
        self.assertEqual(self.reveal("openai", 2), self.keys["openai"])

    def test_only_fresh_owner_can_change_or_reveal_team_key(self):
        self.save("engineering", 0)
        viewer = self.open(cloud.Service(self.config, self.pool))
        self.login(viewer, "reader")
        self.assertEqual(viewer.get(API+"settings").status_code, 403)
        snapshot = viewer.get(API+"snapshot")
        self.assertEqual(snapshot.status_code, 200)
        self.masked(snapshot)
        self.assertNotIn("routes", snapshot.json())
        self.assertNotIn("key", snapshot.json())
        actions = (("reveal-key", dict(slot="engineering", revision=1)),
                   ("save-key", dict(slot="engineering", revision=1, value=None)))
        for op, data in actions:
            self.post(op, data, 403, viewer)
        with patch.object(self.service.identity, "_clock", return_value=int(time.time())+301):
            for op, data in actions:
                self.post(op, data, 428)
            self.settings(1, {"engineering"})
        self.assertEqual(self.reveal("engineering", 1), self.keys["engineering"])

    def test_stopped_but_outstanding_turn_blocks_team_credentials(self):
        self.save("engineering", 0)
        now = int(time.time())
        with org_store.database(self.service.swarm.db_path, write=True) as db:
            db.execute("""INSERT INTO org_turns(member_id,epoch,started_at,deadline,model,status,charged)
                          VALUES('engineering',0,?,?,?,'interrupted',1)""", (now, now+120, self.config.model))
        state = self.settings(1, {"engineering"})
        self.assertFalse(state["enabled"])
        self.assertEqual(state["active"], 1)
        self.save("marketing", 1, 409)
        self.assertEqual(self.reveal("engineering", 1), self.keys["engineering"])

    def test_start_concurrency_uses_positive_integers_within_worker_limit(self):
        self.save("openai", 0)
        for value in (0, -1, 3, "2", 1.0, True, None):
            with self.subTest(concurrency=value):
                self.post("control", self.start(1, concurrency=value), 400)
        self.assertFalse(self.settings(1, {"openai"})["enabled"])
        for n, value in enumerate((1, self.config.workers)):
            request = self.start(1, version=1+2*n, request_id=f"start-{n}", concurrency=value)
            receipt = self.post("control", request)
            cold = self.cold()
            self.assertEqual(self.post("control", request, client=cold), receipt)
            capacity = self.settings(1, {"openai"}, cold)["capacity"]
            self.assertEqual(set(capacity), {"limit", "effective", "retry_at", "reason"})
            self.assertEqual(capacity["limit"], value)
            self.assertEqual(capacity["effective"], value)
            self.post("control", dict(action="stop", version=receipt["version"], request_id=f"stop-{n}"))

    def test_deployment_maximum_eight_workers(self):
        with self.assertRaises(ValueError):
            cloud.Service(replace(self.config, workers=9), self.pool)
        service = cloud.Service(replace(self.config, workers=8), self.pool)
        service.heartbeat()
        other = self.open(service, self.owner.cookies)
        self.save("openai", 0)
        self.post("control", self.start(1, concurrency=9), 400, other)
        self.post("control", self.start(1, concurrency=8), client=other)
        self.assertEqual(self.settings(1, {"openai"}, other)["capacity"]["limit"], 8)

    def parallel(self, first, second):
        other = self.cold()
        ready = Barrier(2, timeout=5)

        def submit(client, op, data):
            ready.wait()
            return client.post(API+op, json=data)

        with ThreadPoolExecutor(max_workers=2) as executor:
            a = executor.submit(submit, self.owner, *first)
            b = executor.submit(submit, other, *second)
        return a.result(), b.result()

    def race(self, first, second):
        replies = self.parallel(first, second)
        self.assertCountEqual([r.status_code for r in replies], [200, 409])
        for reply in replies:
            self.masked(reply)
        return replies[0].status_code == 200

    def test_reveal_never_returns_a_concurrent_replacement(self):
        self.save("marketing", 0)
        replacement = self.keys["developers"]
        read, write = self.parallel(("reveal-key", dict(slot="marketing", revision=1)),
                                    ("save-key", dict(slot="marketing", revision=1, value=replacement)))
        self.assertEqual(write.status_code, 200)
        self.masked(write)
        self.assertIn(read.status_code, (200, 409))
        if read.status_code == 200:
            self.assertEqual(read.json()["value"], self.keys["marketing"])
        else:
            self.masked(read)
        self.assertEqual(self.reveal("marketing", 2), replacement)

    def test_parallel_team_saves_use_one_revision(self):
        a, b = "engineering", "developers"
        first = self.race(("save-key", dict(slot=a, value=self.keys[a], revision=0)),
                          ("save-key", dict(slot=b, value=self.keys[b], revision=0)))
        winner, loser = (a, b) if first else (b, a)
        self.settings(1, {winner}, self.cold())
        self.assertEqual(self.reveal(winner, 1), self.keys[winner])
        self.assertIsNone(self.reveal(loser, 1))

    def test_parallel_start_and_team_edit_cannot_both_commit(self):
        self.save("openai", 0)
        started = self.race(("control", self.start(1, concurrency=1)),
                            ("save-key", dict(slot="community", value=self.keys["community"], revision=1)))
        state = self.settings(1 if started else 2, {"openai"} if started else {"openai", "community"}, self.cold())
        self.assertIs(state["enabled"], started)
        self.assertIs(state["authorized"], started)
        self.assertEqual(self.owner.get(API+"snapshot").json()["usage"]["calls"], 0)
