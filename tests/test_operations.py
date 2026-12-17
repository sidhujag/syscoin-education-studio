"""The real permission ledger and runbook, with an offline two-node controller."""
from dataclasses import asdict, replace
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import cloud_briefing, cloud_operations as worker, cloud_rpc_runner, cloud_view, model, org_fleet
from studio import org_grants, org_operations as operations, org_projects, org_store as store
from tests.hosted_fixture import authorize
from tests.test_rpc_runbook import Controller, NOW, PLAN


class PowerLoss(BaseException):
    pass


class Rollouts(TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {}, clear=True))
        for method in ("socket.socket.connect", "socket.getaddrinfo", "subprocess.Popen"):
            guard = self.enterContext(patch(method, side_effect=AssertionError("Keep this test offline.")))
            self.addCleanup(guard.assert_not_called)
        self.path = Path(self.enterContext(TemporaryDirectory()))/"workspace.db"
        self.runner = Controller()
        self.bridge = self.enterContext(patch.object(cloud_rpc_runner, "LocalRunner", return_value=self.runner))
        swarm = SimpleNamespace(db_path=self.path, org_shutdown=Event())
        self.service = SimpleNamespace(swarm=swarm)
        store.init(self.path, NOW)
        authorize(swarm, NOW, lambda *a, **kw: self.fail("No model call"))
        self.addCleanup(swarm.org_api_request.assert_not_called)
        with self.write() as db:
            db.execute("UPDATE org_control SET enabled=1")

    def write(self):
        return store.database(self.path, write=True)

    def tick(self):
        return worker.tick(self.service, clock=lambda: self.runner.now)

    def configure(self, *plans):
        os.environ["STUDIO_RPC_ROLLOUTS"] = json.dumps(dict(enabled=True, plans=[asdict(p) for p in plans]))

    def permit(self, actor="visual", team=False, plan=PLAN, **changes):
        self.configure(plan)
        with self.write() as db:
            targets = operations.targets(db, NOW)
            request = dict(action="grant", operation="rpc_rollout", actor=actor, team=team,
                           target=targets[0]["target"], day_limit=2, expires_at=NOW+3600,
                           max_micros=100, limit_micros=140, evidence="Independent peer",
                           remedy="Restore the tested version", confirm=True)
            request.update(changes)
            self.grant = org_grants.manage(db, NOW, request, targets)
            return self.grant

    def offer(self, actor="visual", **context):
        with store.database(self.path) as db:
            db.execute("PRAGMA query_only=ON")
            schema = dict(type="object", properties={}, required=[], additionalProperties=False)
            instructions = operations.offer(db, store.member(db, actor), context, schema, self.runner.now)
            if not instructions:
                self.assertFalse(schema["required"])
                return {}
            self.assertTrue(model._matches({"rpc_rollout": ""}, schema))
            self.assertFalse(model._matches({"rpc_rollout": {"candidate": "anything"}}, schema))
            self.assertNotIn(PLAN.genesis, json.dumps(context))
            return context

    def apply(self, context, actor="visual", **changes):
        choice = {"rpc_rollout": context["rpc_rollouts"][0]["reference"]}
        choice.update(changes)
        with self.write() as db:
            return operations.apply(db, store.member(db, actor), context, choice, self.runner.now)

    def queue(self, **kwargs):
        self.permit(**kwargs)
        context = self.offer()
        self.assertIn("queued", self.apply(context))
        return context

    def state(self):
        with store.database(self.path) as db:
            row = dict(db.execute("SELECT * FROM org_operations ORDER BY id DESC").fetchone())
            claim = dict(db.execute("SELECT * FROM org_grant_claims WHERE id=?", (row["claim"],)).fetchone())
            grant = org_grants.view(db, self.runner.now)[0]
            return row, claim, (grant["spent_micros"], grant["held_micros"])

    def test_disabled_and_invalid_deployments_never_expose_or_touch_nodes(self):
        with self.write() as db:
            org_fleet.configure(db, "server-"+"b"*16, 1, "Monitoring", NOW)
            self.assertFalse(operations.targets(db, NOW))
        valid = asdict(PLAN)
        for raw in ("", "not json", "[]" , '{"enabled":true,"enabled":false,"plans":[]}',
                    json.dumps(dict(enabled=False, plans=[valid])),
                    json.dumps(dict(enabled=True, plans=[dict(valid, command="not supported")]))):
            os.environ["STUDIO_RPC_ROLLOUTS"] = raw
            with store.database(self.path) as db:
                self.assertFalse(operations.targets(db, NOW))
        for plan in (replace(PLAN, target="mainnet-rpc"), replace(PLAN, expires_at=NOW),
                     replace(PLAN, peer=PLAN.target), replace(PLAN, rollback_tested=False),
                     replace(PLAN, data_compatible=False), replace(PLAN, candidate="latest")):
            self.configure(plan)
            with store.database(self.path) as db:
                self.assertFalse(operations.targets(db, NOW))
        self.configure(PLAN, replace(PLAN, job_id="another"))
        with store.database(self.path) as db:
            self.assertFalse(operations.targets(db, NOW))
            self.assertFalse(operations.installed(db))
        self.configure(PLAN)
        self.assertFalse(self.offer())
        self.assertFalse(self.tick())
        self.bridge.assert_not_called()

    def test_exact_non_engineering_member_can_choose_or_decline_without_editing_the_plan(self):
        self.permit()
        self.assertFalse(self.offer("engineering"))
        for field in ("huddle", "group_request", "simulation", "voice_request", "voice_followup", "reading_project"):
            self.assertFalse(self.offer(**{field: True}))
        context = self.offer()
        self.assertIsNone(self.apply(context, rpc_rollout=""))
        self.assertIn("held", self.apply(context, actor="marketing"))
        self.assertIn("held", self.apply(context, rpc_rollout={"target": "testnet-rpc-c"}))
        self.assertIn("held", self.apply(context, rpc_rollout="not-offered"))
        self.assertIn("queued", self.apply(context))
        self.assertIn("held", self.apply(context))
        self.assertFalse(self.offer())
        self.assertEqual(self.state()[2], (0, 100))
        self.bridge.assert_not_called()

    def registered(self):
        pair = replace(PLAN, target="server-"+"a"*16, peer="server-"+"b"*16)
        self.enterContext(patch("tests.test_rpc_runbook.PLAN", pair))
        for slot in (pair.target, pair.peer):
            self.sample(slot)
        return pair

    def sample(self, slot, service="active", *, disk=30000, revision=1):
        with self.write() as db:
            org_fleet.sample(db, slot, revision, "Private", self.runner.now,
                             {"disk_free_mib":disk, "disk_total_mib":90000}, service=service)

    def test_exact_scope_survives_only_the_approved_registrations(self):
        pair = replace(PLAN, target="server-"+"a"*16, peer="server-"+"b"*16)
        self.configure(pair)
        with self.write() as db:
            self.assertFalse(operations.targets(db, NOW))
            org_fleet.configure(db, pair.target, 1, "Primary", NOW)
            self.assertFalse(operations.targets(db, NOW))
            org_fleet.configure(db, pair.peer, 1, "Spare", NOW)
            self.assertFalse(operations.targets(db, NOW))
        self.queue(plan=self.registered())
        self.sample(pair.peer, revision=2)
        self.assertTrue(self.tick())
        self.assertEqual(self.state()[0]["state"], "held")
        self.assertFalse(self.offer())
        self.bridge.assert_not_called()

    def test_either_unhealthy_slot_blocks_fresh_and_stale_decisions_without_a_claim(self):
        pair = self.registered()
        self.permit(plan=pair)
        original = self.offer()
        def held():
            self.assertFalse(self.offer())
            self.assertIn("held", self.apply(original))
            with store.database(self.path) as db:
                self.assertFalse(operations.targets(db, self.runner.now))
                self.assertEqual(tuple(org_grants._usage(db, self.runner.now, self.grant["id"])), (0,0,0))
        for slot in (pair.target, pair.peer):
            for state, disk in (("failed",30000), ("activating",30000), ("active",100)):
                with self.subTest(slot=slot, service=state, disk=disk):
                    self.sample(slot, state, disk=disk)
                    held()
                    self.sample(slot)
                    self.assertEqual(self.offer(), original)
        self.runner.now = NOW+89
        self.assertEqual(self.offer(), original)
        self.runner.now += 1
        self.sample(pair.target)
        held()
        self.sample(pair.peer)
        self.assertIn("queued", self.apply(self.offer()))
        self.assertTrue(self.tick())
        self.assertEqual(self.state()[0]["state"], "verified")

    def test_queued_rollout_rechecks_health_before_starting_the_controller(self):
        pair = self.registered()
        self.queue(plan=pair)
        self.sample(pair.peer, "failed")
        self.assertTrue(self.tick())
        row, claim, spend = self.state()
        self.assertEqual((row["state"],claim["outcome"],spend), ("held","failed",(0,0)))
        self.bridge.assert_not_called()

    def test_health_expiring_after_preflight_blocks_drain(self):
        self.queue(plan=self.registered())
        self.runner.now = NOW+89
        def expire(step, reply):
            if step == "preflight":
                self.runner.now += 1
        self.runner.fault = expire
        self.assertTrue(self.tick())
        self.assertEqual(self.runner.log, ["preflight"])
        self.assertEqual(self.state()[0]["state"], "held")
        self.assertEqual(self.state()[2], (1,0))

    def test_fleet_gap_during_isolation_does_not_block_checked_rollback(self):
        pair = self.registered()
        self.queue(plan=pair)
        self.runner.now = NOW+89
        self.runner.edits["served"] = dict(target=dict(peers=0))
        def isolated(step, reply):
            if step == "drain":
                self.sample(pair.target, "activating")
            if step == "isolated":
                self.runner.now += 1
        self.runner.fault = isolated
        self.assertTrue(self.tick())
        self.assertEqual(self.runner.log[-4:], ["rollback","reverted","recover","recovered"])
        self.assertEqual(self.state()[0]["state"], "rolled_back")
        self.assertEqual(self.runner.version, pair.previous)

    def test_replacement_after_drain_still_blocks_a_change(self):
        pair = self.registered()
        self.queue(plan=pair)
        def replace_peer(step, reply):
            if step == "drain":
                self.sample(pair.peer, revision=2)
        self.runner.fault = replace_peer
        self.assertTrue(self.tick())
        self.assertEqual(self.runner.log, ["preflight","drain"])
        self.assertEqual(self.state()[0]["state"], "attention")

    def test_candidate_change_during_decision_or_after_queue_cannot_cross_the_pin(self):
        self.permit()
        offered = self.offer()
        for changes in (dict(candidate="f"*64),dict(previous="f"*64),dict(job_id="new"),
                        dict(expires_at=PLAN.expires_at+60),dict(max_cost_micros=98)):
            with self.subTest(changes=changes):
                self.configure(replace(PLAN, **changes))
                self.assertIn("held", self.apply(offered))
                self.assertFalse(self.offer())
        self.configure(PLAN)
        self.assertIn("queued", self.apply(offered))
        self.configure(replace(PLAN, expires_at=PLAN.expires_at+60))
        self.assertTrue(self.tick())
        row, claim, spend = self.state()
        self.assertEqual((row["state"], claim["outcome"], spend), ("held", "failed", (0, 0)))
        self.bridge.assert_not_called()

    def test_standby_cannot_hold_a_valid_rollout(self):
        self.queue()
        before = self.state()
        with patch.object(self.service.swarm, "org_deployment", "old", create=True):
            self.assertFalse(self.tick())
            self.assertEqual(self.state(), before)
            self.bridge.assert_not_called()
        self.assertTrue(self.tick())
        self.assertEqual(self.state()[0]["state"], "verified")

    def test_success_is_verified_after_traffic_and_no_second_worker_can_launch(self):
        self.queue()
        def concurrent(step, reply):
            self.assertFalse(self.tick())
        self.runner.fault = concurrent
        self.assertTrue(self.tick())
        row, claim, spend = self.state()
        self.assertEqual((row["state"], claim["outcome"], spend), ("verified", "succeeded", (7, 0)))
        self.assertNotIn("zone-one", row["receipt"])
        self.assertEqual([s["step"] for s in json.loads(row["receipt"])["stages"]], self.runner.log)
        self.assertEqual(self.runner.log[-1], "served")
        self.assertFalse(self.offer())
        self.assertFalse(self.tick())
        self.bridge.assert_called_once_with(enabled=True)
        with store.database(self.path) as db:
            event = db.execute("SELECT * FROM org_events WHERE kind='infrastructure'").fetchone()
            self.assertEqual((event["peer_id"], event["unread"]), ("visual", 1))
            self.assertIn("Candidate serving verified", event["body"])

    def test_verified_rollback_records_real_cost_and_failed_candidate(self):
        self.queue()
        self.runner.edits["candidate"] = dict(target=dict(peers=0))
        self.assertTrue(self.tick())
        row, claim, spend = self.state()
        self.assertEqual((row["state"], row["reason"], claim["outcome"]), ("rolled_back", "peers", "failed"))
        self.assertEqual(spend, (len(self.runner.log), 0))
        self.assertEqual(self.runner.log[-1], "recovered")
        self.assertEqual(self.runner.version, PLAN.previous)

    def test_shutdown_and_pinned_api_epoch_are_rechecked(self):
        self.queue()
        with self.write() as db:
            db.execute("UPDATE org_control SET epoch=epoch+1")
            db.execute("UPDATE org_api_start SET epoch=epoch+1")
        self.assertTrue(self.tick())
        self.assertEqual(self.state()[0]["state"], "held")
        self.assertEqual(self.state()[2], (0, 0))
        self.bridge.assert_not_called()

    def test_stop_after_preflight_prevents_drain(self):
        self.queue()
        def stop(step, reply):
            with self.write() as db:
                db.execute("UPDATE org_control SET enabled=0,epoch=epoch+1")
        self.runner.fault = stop
        self.assertTrue(self.tick())
        self.assertEqual(self.runner.log, ["preflight"])
        self.assertEqual(self.state()[0]["state"], "held")
        self.assertEqual(self.state()[2], (1, 0))

    def test_revocation_after_drain_holds_pair_instead_of_applying(self):
        self.queue()
        def pause(step, reply):
            if step == "drain":
                with self.write() as db:
                    org_grants.manage(db, NOW, dict(action="pause", **self.grant), [])
        self.runner.fault = pause
        self.assertTrue(self.tick())
        row, claim, spend = self.state()
        self.assertEqual((row["state"], claim["outcome"], spend), ("attention", "unknown", (2, 98)))
        self.assertEqual(self.runner.log, ["preflight", "drain"])

    def test_manager_change_does_not_transfer_a_queued_rollout(self):
        self.queue(actor="marketing", team=True)
        with self.write() as db:
            successor = store.retire(db, NOW, store.member(db, "design"), "Role change", True, owner=True)
        self.assertTrue(self.tick())
        self.assertEqual(self.state()[0]["state"], "held")
        self.configure(replace(PLAN, job_id="fresh"))
        self.assertFalse(self.offer(successor))
        self.assertFalse(self.offer())
        self.bridge.assert_not_called()

    def retire_actor(self, replace=True):
        with self.write() as db:
            return store.retire(db, self.runner.now, store.member(db, "visual"), "Role change", replace)

    def notices(self):
        items = cloud_briefing.read(self.service.swarm, self.runner.now)["items"]
        return [item for item in items if item["category"] == "RPC rollout"]

    def test_retirement_during_drain_surfaces_owner_notice_without_transferring_access(self):
        self.queue()
        def retire(step, reply):
            if step == "drain":
                self.successor = self.retire_actor()
        self.runner.fault = retire
        self.assertTrue(self.tick())
        self.assertEqual(self.runner.log, ["preflight", "drain"])
        self.assertFalse(self.runner.serving)
        row, claim, spend = self.state()
        self.assertEqual((row["actor"],claim["actor"],row["state"],spend), ("visual","visual","attention",(2,98)))
        notice, = self.notices()
        self.assertEqual((notice["id"],notice["lead_id"],notice["status"]), (row["id"],"visual","blocked"))
        self.assertIn("Operator review required", notice["title"])
        self.assertIn("Do not repeat", notice["title"])
        for private in (PLAN.job_id, PLAN.target, PLAN.peer, PLAN.genesis, PLAN.candidate, row["reference"]):
            self.assertNotIn(private, str(notice))
        self.assertNotIn("Operator review required", str(cloud_view.snapshot(self.service.swarm, NOW)))
        with store.database(self.path) as db:
            self.assertIsNone(org_grants.find(db, NOW, self.successor, "rpc_rollout", row["scope"]))
        self.assertFalse(self.offer(self.successor))
        self.assertFalse(self.tick())

    def test_retirement_after_rollback_refusal_keeps_single_notice_until_reconciliation(self):
        self.queue()
        self.runner.edits["served"] = dict(target=dict(p95_ms=600))
        self.runner.declined.add("rollback")
        self.assertTrue(self.tick())
        self.assertFalse(self.notices())  # The original member still receives the alert.
        row, _, _ = self.state()
        self.assertEqual(row["reason"], "rollback_declined")
        self.runner.now += 10
        self.retire_actor(replace=False)
        store.init(self.path, self.runner.now)
        notice, = self.notices()
        self.assertEqual(notice["updated_at"], self.runner.now)
        self.assertEqual(self.notices(), [notice])
        with self.write() as db:
            operations.reconcile(db, self.runner.now, claim=row["claim"], reference=row["reference"],
                                 serving="previous", spent_micros=12, journal_digest="e"*64)
        self.assertFalse(self.notices())
        self.assertEqual(self.state()[2], (12,0))

    def test_expired_dispatch_after_replacement_reports_unconfirmed_outcome_to_owner(self):
        self.queue()
        self.runner.edits["served"] = dict(target=dict(p95_ms=600))
        def interrupt(step, reply):
            if step == "rollback":
                raise PowerLoss
        self.runner.fault = interrupt
        with self.assertRaises(PowerLoss):
            self.tick()
        self.retire_actor()
        self.runner.now += worker._LEASE
        store.init(self.path, self.runner.now)
        self.assertTrue(self.tick())
        notice, = self.notices()
        self.assertIn("Outcome unconfirmed", notice["title"])
        self.assertEqual(self.state()[2], (9,91))
        self.assertFalse(self.tick())
        self.assertEqual(self.runner.log.count("rollback"), 1)

    def test_retirement_after_verified_rollout_needs_no_owner_notice(self):
        self.queue()
        self.assertTrue(self.tick())
        self.retire_actor()
        self.assertFalse(self.notices())

    def test_unresolved_notice_stays_visible_ahead_of_newer_projects_after_plan_removal(self):
        self.queue()
        self.runner.declined.update(("apply", "recover"))
        self.assertTrue(self.tick())
        self.assertEqual(self.state()[0]["reason"], "recovery_declined")
        self.retire_actor()
        os.environ.pop("STUDIO_RPC_ROLLOUTS")
        self.runner.now += store.DAY
        with self.write() as db:
            manager = store.member(db, "engineering")
            for n in range(7):
                org_projects.apply(db, manager, self.runner.now, dict(action="create", id=0,
                    title=f"Project {n}", body="Waiting for review", status="blocked", lead_id=""))
        cards = cloud_briefing.read(self.service.swarm, self.runner.now)["items"]
        self.assertEqual([card["category"] for card in cards], ["RPC rollout"] + ["Project"]*7)

    def test_unknown_delivery_is_not_retried_and_needs_operator_proof_to_release_pair(self):
        self.queue()
        def lose(step, reply):
            if step == "apply":
                raise TimeoutError("private operator diagnostics")
        self.runner.fault = lose
        self.assertTrue(self.tick())
        row, claim, spend = self.state()
        self.assertEqual((row["state"], claim["outcome"], spend), ("unknown", "unknown", (3, 97)))
        self.assertNotIn("diagnostics", row["receipt"])
        fresh = replace(PLAN, job_id="fresh")
        self.configure(fresh)
        self.assertFalse(self.offer())
        self.assertFalse(self.tick())
        settlement = dict(claim=row["claim"], reference=row["reference"], journal_digest="f"*64,
                          spent_micros=5, serving="previous")
        with self.write() as db:
            for invalid in (dict(claim=123), dict(reference="other"), dict(serving="pending"),
                            dict(journal_digest=""), dict(spent_micros=2)):
                with self.assertRaises(ValueError):
                    operations.reconcile(db, NOW+1, **dict(settlement, **invalid))
            operations.reconcile(db, NOW+1, **settlement)
            with self.assertRaises(store.Conflict):
                operations.reconcile(db, NOW+1, **settlement)
        final, claim, spend = self.state()
        self.assertEqual(final["receipt"], row["receipt"])
        self.assertEqual((final["state"], claim["outcome"], spend), ("reconciled", "failed", (5, 0)))
        self.assertFalse(self.offer())
        self.permit(plan=fresh)
        self.assertTrue(self.offer())
        self.bridge.assert_called_once_with(enabled=True)

    def test_crash_retains_confirmed_stages_and_expired_lease_never_redispatches(self):
        self.queue()
        def crash(step, reply):
            if step == "apply":
                raise PowerLoss
        self.runner.fault = crash
        with self.assertRaises(PowerLoss):
            self.tick()
        self.assertEqual(self.state()[0]["state"], "dispatch")
        self.assertFalse(self.tick())
        self.runner.now += worker._LEASE
        self.assertTrue(self.tick())
        row, claim, spend = self.state()
        self.assertEqual((row["state"], claim["outcome"], spend), ("unknown", "unknown", (3, 97)))
        self.assertEqual(len(json.loads(row["receipt"])["stages"]), 3)
        self.assertFalse(self.tick())
        self.assertEqual(self.runner.log.count("apply"), 1)
        self.bridge.assert_called_once_with(enabled=True)

    def test_exhausted_budget_offers_no_more_changes_for_the_pair(self):
        self.permit(day_limit=1)
        before = self.offer()
        with self.write() as db:
            target = operations.targets(db, NOW)[0]["target"]
            claim = org_grants.claim(db, NOW, "visual", "rpc_rollout", target,
                                     "prior", max_micros=100, evidence="previous attempt")
            self.assertTrue(org_grants.finish(db, NOW, claim, "failed", spent_micros=0))
        self.assertFalse(self.offer())
        self.assertIn("held", self.apply(before))
        self.assertFalse(self.tick())

    def test_uncertain_primary_holds_the_standby_even_for_a_separate_permission(self):
        spare = replace(PLAN, job_id="change-spare", target=PLAN.peer, peer="testnet-rpc-c")
        self.permit(plan=spare)
        self.queue()
        def lose(step, reply):
            if step == "restore":
                reply["request_id"] = "unrelated"
        self.runner.fault = lose
        self.assertTrue(self.tick())
        old, _, spend = self.state()
        self.assertEqual((old["state"], spend), ("unknown", (5, 95)))
        self.configure(spare)
        self.assertFalse(self.offer())
        self.assertFalse(self.tick())
        self.bridge.assert_called_once_with(enabled=True)

    def test_plan_withdrawal_between_preflight_and_drain_prevents_launch(self):
        self.queue()
        def remove(step, reply):
            os.environ.pop("STUDIO_RPC_ROLLOUTS")
        self.runner.fault = remove
        self.assertTrue(self.tick())
        self.assertEqual(self.runner.log, ["preflight"])
        self.assertEqual(self.state()[0]["reason"], "authorization")
        self.assertFalse(self.tick())

    def test_shutdown_during_lease_cannot_start_a_change(self):
        self.queue()
        self.service.swarm.org_shutdown.set()
        self.assertTrue(self.tick())
        self.assertEqual(self.state()[0]["state"], "held")
        self.bridge.assert_not_called()

    def test_controller_declared_unknown_is_charged_without_inventing_success(self):
        self.queue()
        def uncertain(step, reply):
            if step == "drain":
                reply["status"] = "unconfirmed"
        self.runner.fault = uncertain
        self.assertTrue(self.tick())
        row, claim, spend = self.state()
        self.assertEqual((row["state"], claim["outcome"], spend), ("unknown", "unknown", (2, 98)))
        self.assertEqual(json.loads(row["receipt"])["known_cost_micros"], 2)
        self.assertEqual(self.runner.log, ["preflight", "drain"])
