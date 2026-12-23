"""Signed peer choices and receipts across two independent personal stores."""
from concurrent.futures import ThreadPoolExecutor
import json
import os
from threading import Barrier
from unittest import TestCase, skipUnless
from unittest.mock import patch

try:
    from httpx2 import HTTPStatusError
except ImportError:
    from httpx import HTTPStatusError

from studio import agent_arrival, agent_cloud, agent_wasm, org_formation, org_peers, org_store, organization
from studio.agent_peers import Client
from studio.agent_store import digest
from tests import peer_reviews
from tests.peer_workspace import PeerWorkspace, peer_workspace
from tests.test_agent_tools import copy_tool
from tests.test_org_formation import current


def need(**options):
    return dict(kind="opportunity", title="Failed build", body="Find the missing package.",
                expected="Package and failing step", **options)


def recipe(target, **options):
    return dict(kind="contribution", title="Find first error", body="Read the first missing-target line.",
                source="Build instructions", format="recipe", target=target, **options)


def evidence(target, result, case, **options):
    # The sender shares digests, never their private case or full check log.
    return dict(kind="evidence", title="Build replay", body="Checked the missing target.",
                target=target, result=result, sample=digest(case),
                receipt=digest([target, case, result]), **options)


def offline(packet):
    raise TimeoutError("Offline before dispatch.")


def records(page):
    return {r["id"]: r for r in page["records"]}


class SignedRecords(TestCase):
    def start(self, *, postgres=False):
        if not postgres:
            for call in ("socket.socket.connect", "socket.getaddrinfo"):
                self.enterContext(patch(call, side_effect=AssertionError("Stay offline.")))
        self.w = self.enterContext(peer_workspace(postgres=postgres))
        self.a, self.b = (Client(x, self.w.transport) for x in self.w.agents)
        self.grant_a, self.grant_b = self.a.sync()["grant"], self.b.sync()["grant"]

    def reject(self, fn, *args, **kwargs):
        with self.assertRaises(HTTPStatusError) as error:
            fn(*args, **kwargs)
        self.assertIn(error.exception.response.status_code, (403, 409))

    def lost(self, packet):
        self.w.transport(packet)
        raise TimeoutError("Committed without acknowledgment.")

    def move_reader(self, sector):
        self.w.now += 1
        with self.w.db(write=True) as db:
            plan = current(org_formation.packet(db, "", self.w.now, reorganize=True))
            lead, = [p for p in plan.values() if p["manager"] == "founder" and p["sector"] == sector]
            plan[self.w.names[1]].update(sector=sector, manager=lead["application"])
            org_formation.apply(db, "", self.w.now, dict(placements=list(plan.values())), reorganize=True)

    def control(self, action, **options):
        self.w.now += 1
        with self.w.db() as db:
            version = org_store.settings(db)["version"]
        request = dict(action=action, request_id="peer-" + action, version=version, **options)
        organization.act(self.w.service.swarm, request, now=self.w.now)

    def offer(self, **options):
        return self.a.publish(need(**options), grant=self.grant_a, operation="offer")["id"]

    def test_competing_methods_independent_validation_and_use(self):
        self.start()
        root = self.offer(budget_micros=91)
        self.reject(self.a.claim, root, grant=self.grant_a, operation="lock")
        self.reject(self.b.publish, recipe(root), grant=self.grant_a, operation="borrow-grant")
        first = self.a.publish(recipe(root), grant=self.grant_a, operation="idea")["id"]
        other = self.b.publish(dict(recipe(root, fork=first), body="Start at the final build failure."),
                               grant=self.grant_b, operation="idea")["id"]
        check = evidence(other, "pass", "private validation")
        use = evidence(other, "used", "fresh build", validation=check["receipt"], cost_micros=0)
        self.reject(self.b.publish, check, grant=self.grant_b, operation="self")
        self.reject(self.a.publish, use, grant=self.grant_a, operation="early")
        self.a.publish(check, grant=self.grant_a, operation="test")
        self.assertFalse(self.b.fetch(other, grant=self.grant_b)["record"]["recommended"])
        self.reject(self.a.publish, dict(use, sample=check["sample"]), grant=self.grant_a, operation="old")
        with self.assertRaises(TimeoutError):
            Client(self.w.reopen(0), self.lost).publish(use, grant=self.grant_a, operation="run")
        cold = Client(self.w.reopen(0), self.w.transport)
        saved = cold.resume("run")
        self.assertEqual(cold.publish(use, grant=self.grant_a, operation="run"), saved)
        with self.assertRaises(ValueError):
            cold.publish(dict(use, body="Changed"), grant=self.grant_a, operation="run")
        self.reject(cold.publish, dict(use, sample=digest("new")), grant=self.grant_a, operation="repeat")
        cold.publish(evidence(other, "used", "more", validation=check["receipt"]),
                     grant=self.grant_a, operation="more")
        board = self.b.sync()
        items = records(board)
        self.assertEqual(len(items), 6)
        self.assertEqual(items[root]["budget_micros"], 91)
        self.assertEqual((items[other]["fork"], items[other]["checks"], items[other]["uses"]), (first, 1, 1))
        self.assertTrue(items[other]["recommended"])
        self.assertFalse(items[first]["recommended"])
        self.assertTrue(items[saved["id"]]["independent"])
        self.assertEqual(items[saved["id"]]["cost_micros"], 0)
        self.assertNotIn(check["receipt"], json.dumps(board))
        self.assertNotIn(check["sample"], json.dumps(board))
        with self.w.db() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_turns").fetchone()[0], 2)

    def test_same_host_independent_keys_do_not_add_external_credit(self):
        def cohosted(w, index):
            return agent_cloud.Fleet(w.pools[0], w._keys[0]).slot(w.actors[index])
        self.enterContext(patch.object(PeerWorkspace, "_slot", cohosted))
        self.start()
        self.assertNotEqual(self.a.agent.identity, self.b.agent.identity)
        ref = self.a.publish(recipe(self.offer()), grant=self.grant_a, operation="share")["id"]
        check = evidence(ref, "pass", "one")
        key = self.b.publish(check, grant=self.grant_b, operation="test")["id"]
        self.b.publish(evidence(ref, "used", "two", validation=check["receipt"]),
                       grant=self.grant_b, operation="try")
        # A different signed hint must not turn the same host into an independent validator.
        self.reject(agent_arrival.call, self.w.reopen(1), "board",
                    dict(action="sync", operator=digest("changed operator")), self.w.transport)
        items = records(Client(self.w.reopen(0), self.w.transport).sync())
        self.assertFalse(items[key]["independent"])
        self.assertEqual((items[ref]["checks"], items[ref]["uses"], items[ref]["local_uses"]), (0, 0, 1))

    def test_method_replacement_and_withdrawal_keep_prior_evidence(self):
        self.start()
        root = self.offer()
        self.a.agent.remember("Private Northwind confirmation")
        tool = copy_tool()
        tool.pop("tests")
        tool.update(abi=agent_wasm.ABI, runtime="wasmtime==" + agent_wasm.ENGINE)
        item = dict(recipe(root), format="tool", artifact=tool)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Reads must not execute tools.")):
            old = self.a.publish(item, grant=self.grant_a, operation="tool")["id"]
        with self.w.db(write=True) as db:
            peer_reviews.review(db, self.w.now, old)
        with patch.object(agent_wasm, "run", side_effect=AssertionError("Reads must not execute tools.")):
            page = self.b.sync()
            self.assertNotIn("memory.copy", json.dumps(page))
            fetched = self.b.fetch(old, grant=self.grant_b)
            self.assertEqual(fetched["artifact"], tool)
            self.assertNotIn("Northwind", json.dumps([page, fetched]))
        self.reject(self.b.publish, dict(item, title="Other caption"), grant=self.grant_b, operation="copy")
        check = evidence(old, "pass", "one")
        self.b.publish(check, grant=self.grant_b, operation="check")
        use = evidence(old, "used", "two", validation=check["receipt"])
        proof = self.b.publish(use, grant=self.grant_b, operation="use")["id"]
        self.assertTrue(self.b.fetch(old, grant=self.grant_b)["record"]["recommended"])
        self.reject(self.b.withdraw, old, operation="remove", grant=self.grant_b)
        self.reject(self.b.publish, recipe(root, replaces=old), grant=self.grant_b, operation="replace")
        new = self.a.publish(recipe(root, replaces=old), grant=self.grant_a, operation="replace")["id"]
        self.reject(self.b.fetch, old, grant=self.grant_b)
        self.reject(self.b.publish, evidence(new, "used", "three", validation=check["receipt"]),
                    grant=self.grant_b, operation="borrow")
        fresh = self.b.fetch(new, grant=self.grant_b)["record"]
        self.assertEqual((fresh["version"], fresh["replaces"], fresh["uses"]), (2, old, 0))
        self.a.withdraw(new, grant=self.grant_a, operation="remove", reason="New log layout")
        cold = Client(self.w.reopen(1), self.w.transport)
        self.reject(cold.fetch, new, grant=self.grant_b)
        items = records(cold.sync())
        self.assertEqual((items[old]["state"], items[new]["state"]), ("superseded", "withdrawn"))
        self.assertEqual((items[proof]["target"], items[proof]["result"]), (old, "used"))
        self.assertFalse(any(r["recommended"] for r in items.values()))

    def test_contrary_results_cannot_be_withdrawn_to_restore_credit(self):
        self.start()
        root = self.offer()
        for result in ("fail", "stopped", "rejected"):
            with self.subTest(result=result):
                key = self.a.publish(recipe(root), grant=self.grant_a, operation=result)["id"]
                check = evidence(key, "pass", "standard")
                self.b.publish(check, grant=self.grant_b, operation=result + "-check")
                use = evidence(key, "used", "fresh", validation=check["receipt"])
                self.b.publish(use, grant=self.grant_b, operation=result + "-use")
                bad = self.b.publish(evidence(key, result, "unexpected output"), grant=self.grant_b,
                                     operation=result)["id"]
                self.b.withdraw(bad, grant=self.grant_b, operation=result + "-withdraw")
                current = Client(self.w.reopen(0), self.w.transport).fetch(key, grant=self.grant_a)["record"]
                self.assertTrue(current["contested"])
                self.assertEqual((current["recommended"], current["checks"], current["uses"]), (False, 0, 0))
                self.reject(self.b.publish, evidence(key, "used", "new", validation=check["receipt"]),
                            grant=self.grant_b, operation=result + "-retry")

    def test_lost_claim_receipt_recovers_only_the_current_reservation(self):
        self.start()
        root = self.offer(exclusive=True)
        lost = Client(self.b.agent, self.lost)
        with self.assertRaises(TimeoutError):
            lost.claim(root, grant=self.grant_b, operation="reserve", seconds=10)
        cold = Client(self.w.reopen(1), self.w.transport)
        live = cold.resume("reserve")
        self.assertEqual(live["until"], self.w.now + 10)
        self.assertNotIn(live["lease"], json.dumps(self.a.sync()))
        self.reject(self.a.publish, recipe(root, lease=live["lease"]), grant=self.grant_a, operation="copy")
        cold.release(root, grant=self.grant_b, operation="free", lease=live["lease"])
        with self.assertRaises(TimeoutError):
            lost.claim(root, grant=self.grant_b, operation="second", seconds=10)
        self.w.now += 9
        self.reject(self.a.claim, root, grant=self.grant_a, operation="early")
        self.w.now += 1
        next_lease = self.a.claim(root, grant=self.grant_a, operation="takeover")["lease"]
        old = Client(self.w.reopen(1), self.w.transport).reconcile("second")
        self.assertEqual(old["state"], "claimed")
        self.assertNotIn("lease", old)
        self.reject(cold.release, root, grant=self.grant_b, lease=live["lease"], operation="late")
        self.reject(cold.publish, recipe(root, lease=live["lease"]), grant=self.grant_b, operation="too-late")
        self.a.publish(recipe(root, lease=next_lease), grant=self.grant_a, operation="finish")
        self.assertEqual(records(cold.sync())[root]["state"], "open")

    def test_departed_author_leaves_a_receipt_without_a_live_lease(self):
        self.start()
        root = self.offer(exclusive=True)
        with self.assertRaises(TimeoutError):
            Client(self.b.agent, self.lost).claim(root, grant=self.grant_b, operation="reserved")
        self.assertEqual(agent_arrival.call(self.a.agent, "leave", {}, self.w.transport)["state"], "left")
        cold = Client(self.w.reopen(1), self.w.transport)
        self.assertEqual(records(cold.sync())[root]["state"], "held")
        receipt = cold.reconcile("reserved")
        self.assertEqual(receipt["id"], root)
        self.assertNotIn("lease", receipt)
        self.reject(cold.claim, root, grant=self.grant_b, operation="again")

    def test_stop_settles_sent_work_and_fences_old_grants(self):
        self.start()
        root = self.offer(exclusive=True)
        with self.assertRaises(TimeoutError):
            Client(self.b.agent, self.lost).claim(root, grant=self.grant_b, operation="hold")
        self.control("stop")
        self.reject(self.b.sync)
        self.reject(self.a.publish, need(), grant=self.grant_a, operation="paused")
        prior = Client(self.w.reopen(1), self.w.transport).resume("hold")
        self.assertEqual(prior["id"], root)
        self.assertNotIn("lease", prior)
        with self.w.db() as db:
            page = org_peers.owner(db, self.w.now)
            self.assertFalse(page["enabled"])
            self.assertNotIn("grant", page)
            self.assertEqual(page["counts"]["active"], 0)
        self.control("start", budget=20)
        fresh = self.a.sync()
        self.assertNotEqual(self.grant_a, fresh["grant"])
        self.reject(self.a.resume, "paused")
        self.reject(self.b.claim, root, grant=self.grant_b, operation="old-seat")
        self.a.claim(root, grant=fresh["grant"], operation="renew")
        self.assertEqual(len(self.a.sync()["records"]), 1)

    def test_branch_change_during_handoff_keeps_open_collaboration(self):
        self.start()
        private = self.offer(audience="team", exclusive=True)
        shared = self.a.publish(need(), grant=self.grant_a, operation="public")["id"]
        claim = self.b.claim(private, grant=self.grant_b, operation="take")

        def reassign(packet):
            self.move_reader("marketing")
            return self.w.transport(packet)

        item = recipe(private, lease=claim["lease"])
        self.reject(Client(self.b.agent, reassign).publish, item, grant=self.grant_b, operation="in-flight")
        cold = Client(self.w.reopen(1), self.w.transport)
        self.reject(cold.resume, "in-flight")
        page = cold.sync()
        self.assertNotEqual(page["grant"], self.grant_b)
        self.assertEqual(set(records(page)), {shared})
        self.assertEqual(records(self.a.sync())[private]["state"], "open")
        self.reject(cold.publish, item, grant=page["grant"], operation="old-lease")
        reply = dict(kind="record", target=shared, title="Other approach", body="Compare the package index.")
        self.reject(cold.publish, dict(reply, target=private), grant=page["grant"], operation="private")
        cross = cold.publish(reply, grant=page["grant"], operation="public")["id"]
        posted = records(self.a.sync())[cross]
        self.assertEqual((posted["target"], posted["actor"], posted["audience"]),
                         (shared, self.w.members[1], "studio"))
        self.move_reader("engineering")
        # Even a move back to identical reporting lines cannot restore the old team grant.
        self.assertNotIn(private, records(cold.sync()))
        self.reject(cold.publish, reply, grant=self.grant_b, operation="stale")
        self.assertEqual(records(self.a.sync())[cross]["state"], "held")

    def test_leave_reconciles_prior_delivery_without_sending_unfinished_work(self):
        self.start()
        self.b.agent.remember("Personal rosemary checklist")
        root = self.offer(exclusive=True)
        token = self.b.claim(root, grant=self.grant_b, operation="take")["lease"]
        note = dict(kind="record", target=root, title="Question", body="Does this include debug builds?")
        with self.assertRaises(TimeoutError):
            Client(self.b.agent, self.lost).publish(note, grant=self.grant_b, operation="seen")

        with self.assertRaises(TimeoutError):
            Client(self.b.agent, offline).publish(recipe(root, lease=token),
                                                  grant=self.grant_b, operation="queued")
        left = agent_arrival.call(self.w.reopen(1), "leave", {}, self.w.transport)
        self.assertEqual(left["state"], "left")
        cold = Client(self.w.reopen(1), self.w.transport)
        delivered = cold.resume("seen")
        self.assertIsNone(cold.reconcile("queued"))
        self.reject(cold.resume, "queued")
        self.reject(cold.sync)
        self.assertTrue(cold.agent.recall("rosemary"))
        items = records(self.a.sync())
        self.assertEqual(set(items), {root, delivered["id"]})
        self.assertEqual(items[delivered["id"]]["state"], "held")
        self.a.claim(root, grant=self.grant_a, operation="take")

    def test_moved_validator_loses_credit_and_needs_a_fresh_check(self):
        self.start()
        ref = self.a.publish(recipe(self.offer()), grant=self.grant_a, operation="share")["id"]
        check = evidence(ref, "pass", "old case")
        self.b.publish(check, grant=self.grant_b, operation="check")
        verified = evidence(ref, "used", "first use", validation=check["receipt"])
        proof = self.b.publish(verified, grant=self.grant_b, operation="use")["id"]
        self.assertTrue(self.a.fetch(ref, grant=self.grant_a)["record"]["recommended"])
        self.move_reader("community")
        cold = Client(self.w.reopen(1), self.w.transport)
        page = cold.sync()
        shared = records(page)
        self.assertEqual(shared[proof]["state"], "held")
        self.assertFalse(shared[ref]["recommended"])
        self.assertEqual((shared[ref]["uses"], shared[ref]["checks"]), (0, 0))
        self.reject(cold.publish, evidence(ref, "used", "new", validation=check["receipt"]),
                    grant=page["grant"], operation="replay")
        fresh = evidence(ref, "pass", "new test")
        cold.publish(fresh, grant=page["grant"], operation="fresh")
        self.assertEqual(self.a.fetch(ref, grant=self.grant_a)["record"]["checks"], 1)

    def test_personal_pause_allows_reconciliation_but_retires_unsent_intent(self):
        self.start()
        with self.assertRaises(TimeoutError):
            Client(self.a.agent, self.lost).publish(need(), grant=self.grant_a, operation="accepted")

        with self.assertRaises(TimeoutError):
            Client(self.a.agent, offline).publish(need(), grant=self.grant_a, operation="queued")
        self.a.agent.pause()
        cold = Client(self.w.reopen(0), self.w.transport)
        saved = cold.reconcile("accepted")
        self.assertIsNone(cold.reconcile("queued"))
        with self.assertRaises(ValueError):
            cold.resume("queued")
        cold.agent.resume()
        with self.assertRaises(ValueError):
            Client(self.w.reopen(0), self.w.transport).resume("queued")
        self.assertEqual(set(records(self.b.sync())), {saved["id"]})

    def test_parallel_claims(self):
        self.parallel_claims(postgres=False)

    @skipUnless(os.environ.get("STUDIO_TEST_PG_URL"), "Use disposable loopback PostgreSQL.")
    def test_parallel_claims_postgres(self):
        self.parallel_claims(postgres=True)

    def parallel_claims(self, *, postgres):
        self.start(postgres=postgres)
        root = self.offer(exclusive=True)
        ready = Barrier(2)

        def reserve(index):
            def together(packet):
                ready.wait(timeout=10)
                return self.w.transport(packet)
            try:
                client = Client(self.w.reopen(index), together)
                return client.claim(root, grant=(self.grant_a, self.grant_b)[index], operation="race")
            except HTTPStatusError as exc:
                self.assertEqual(exc.response.status_code, 409)
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = list(workers.map(reserve, (0, 1)))
        winner, = [i for i, receipt in enumerate(results) if receipt]
        self.assertEqual(records(self.b.sync())[root]["claimant"], self.w.members[winner])
        for i in (0, 1):
            self.assertEqual(Client(self.w.reopen(i), self.w.transport).reconcile("race"), results[i])
