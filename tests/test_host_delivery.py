"""A heartbeat determines who can take new work. It is not the result receipt."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_host, agent_resources, org_shared_work
from studio.agent import Agent
from studio.agent_store import digest
from tests import test_agent_host, test_peer_hosts


class Delivery(TestCase):
    def setUp(self):
        self.h = h = test_agent_host.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.addCleanup(h.f.request.assert_not_called)
        h.second_host()
        self.clock = test_agent_host.fixture
        self.start = self.clock.NOW
        self.enterContext(patch.object(self.clock, "NOW", self.start))
        self.assertEqual(h.sweep(), "idle")
        self.ref = h.request(method="capacity", args={})
        self.receipts = []
        self.calls = []
        execute = agent_host._Job._execute

        def count(job, progress):
            self.calls.append(job.key)
            return execute(job, progress)

        self.enterContext(patch.object(agent_host._Job, "_execute", count))

    def finish(self, second, *, lost=None, withdraw=False):
        def send(packet):
            action = packet["data"].get("action")
            if action == "host_check":
                self.clock.NOW = self.start + 179
            if action == "host_finish":
                self.receipts.append(packet["data"])
                self.clock.NOW = self.start + second
                if withdraw:
                    self.access(False)
                if lost == "before":
                    raise TimeoutError
                receipt = self.h.send(packet)
                if lost == "after":
                    raise TimeoutError
                return receipt
            return self.h.send(packet)

        send.studio_origin = self.h.cfg.origin
        return self.h.sweep(send=send)

    def access(self, enabled):
        with self.h.f.db() as db:
            org_shared_work.change(db, self.clock.NOW, "Verify the build", enabled)

    def cold(self):
        h = self.h
        return agent_resources.Client(Agent(h.f.fleet.slot("initial")), h.send)

    def pending(self):
        with self.h.provider.store() as db:
            return db.execute("SELECT count(*) FROM operator_jobs WHERE result!=''").fetchone()[0]

    def assert_delivered(self):
        result = self.h.result(self.ref, self.cold())
        self.assertEqual(result["state"], "succeeded")
        self.assertEqual(result["response"], dict(mode="private",max_agents=2,used=0,remaining=2))
        self.assertEqual(len(self.calls), 1)
        with self.h.f.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_host_jobs").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_peer_use WHERE resource='services'").fetchone()[0], 1)

    def boundary(self, second):
        self.assertEqual(self.finish(second), "completed")
        self.assert_delivered()
        if second >= 180:
            self.assertFalse(self.h.hosts())
            with self.assertRaises(ValueError):
                self.cold().resource(dict(self.ref, action="host_request", method="capacity",
                                          purpose="An unrelated request", arguments={}, operation="other"))
        self.assertEqual(self.h.sweep(), "idle")
        self.assert_delivered()
        self.assertEqual(self.pending(), 0)

    def test_before_expiry(self):
        self.boundary(179)

    def test_expiry(self):
        self.boundary(180)

    def test_after_expiry(self):
        self.boundary(182)

    def test_missing_ack_reconciles_only_the_digest(self):
        self.assertEqual(self.finish(182, lost="after"), "held")
        self.assert_delivered()
        self.assertEqual(self.pending(), 1)
        self.assertEqual(self.h.sweep(), "completed")
        self.assertEqual(self.pending(), 0)
        self.assert_delivered()
        first, retry = (r["data"] for r in self.h.f.sent if r["data"].get("action") == "host_finish")
        expected = {k:v for k,v in first.items() if k != "response"}
        self.assertEqual(retry, dict(expected, outcome=digest([first["state"], first["response"]])))

    def test_lost_before_commit_retries_only_original_answer(self):
        self.assertEqual(self.finish(182, lost="before"), "held")
        self.assertEqual(self.pending(), 1)
        self.assertEqual(self.h.sweep(), "completed")
        self.assert_delivered()
        self.assertEqual(self.pending(), 0)

    def test_withdrawal_during_work_only_acknowledges_status(self):
        self.assertEqual(self.finish(182, withdraw=True), "withheld")
        self.assertEqual(self.pending(), 0)
        self.access(True)
        self.assertEqual(self.h.sweep(), "idle")
        with self.assertRaises(ValueError):
            self.h.result(self.ref, self.cold())
        with self.h.f.db() as db:
            state, outcome, response = db.execute("SELECT state,outcome,response FROM org_peer_host_jobs").fetchone()
            self.assertEqual(state, "succeeded")
            self.assertTrue(outcome)
            self.assertIsNone(response)

    def test_lost_before_commit_then_withdrawn_does_not_republish(self):
        self.assertEqual(self.finish(182, lost="before"), "held")
        self.access(False)
        self.access(True)
        self.assertEqual(self.h.sweep(), "withheld")
        self.assertEqual(self.pending(), 0)
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.h.sweep(), "idle")
        with self.h.f.db() as db:
            row = db.execute("SELECT outcome,response FROM org_peer_host_jobs").fetchone()
            self.assertTrue(row[0])
            self.assertIsNone(row[1])
        self.assertFalse(any("response" in p["data"] for p in self.h.f.sent
                             if p["data"].get("action") == "host_finish"))


class Authority(TestCase):
    def test_unchecked_job_cannot_start_late_or_settle_with_digest(self):
        h = test_peer_hosts.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.addCleanup(h.tearDown)
        h.offer()
        offer, = h.listed(h.manager)
        job = h.request(h.manager, offer)
        target = dict(host=offer["host"],id=job["id"])
        key = digest(["succeeded", {"ok":True}])
        pending = h.call(h.reader,"host_finish", **target, state="succeeded", outcome=key)
        self.assertEqual(pending, dict(id=job["id"],state="unconfirmed"))
        h.f.now += 180
        self.assertFalse(h.call(h.reader,"host_check", **target)["current"])
        for params in (dict(response={"ok":True}), dict(outcome=key)):
            with self.assertRaises(ValueError):
                h.call(h.reader,"host_finish", **target, state="succeeded", **params)
        h.offer()
        self.assertEqual(h.result(h.manager, offer), job)
        h.call(h.reader,"host_finish", **target,state="succeeded",response={"ok":True})
        for params in (dict(state="succeeded",outcome="b"*64),dict(state="failed",outcome=key)):
            with self.assertRaises(ValueError):
                h.call(h.reader,"host_finish", **target, **params)
        with h.f.db(True) as db:
            db.execute("DELETE FROM org_peer_use WHERE resource='services' AND reference=%s", (-job["id"],))
        with self.assertRaises(ValueError):
            h.result(h.manager, offer)
