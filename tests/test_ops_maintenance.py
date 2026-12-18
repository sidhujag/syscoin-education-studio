"""A single testnet mandate. Exercise real local processes and offline refusal paths."""
from dataclasses import asdict
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import ops_pilot
from studio import cloud_daemon, cloud_learning, cloud_operations, org_fleet, org_grants, org_operations
from studio import org_rpc_runbook as rpc, org_store as store
from tests import test_operations


class LocalAutomatic(TestCase):
    def test_two_outages_one_grant_and_independent_retry(self):
        objective = "Keep the developer sample's block lookup working."
        with TemporaryDirectory() as tmp:
            result = ops_pilot.run_autonomous(tmp, objective=objective)
            self.assertEqual(result["objective"],objective)
            self.assertEqual(result["human_interventions"]+result["model_calls"]+result["cost_micros"],0)
            self.assertEqual(len(result["grants"]),1)
            self.assertEqual({row["grant_id"] for row in result["claims"]},{result["grants"][0]["id"]})
            self.assertEqual([r["outcome"] for r in result["claims"]],["succeeded","failed","succeeded","succeeded"])
            rejected, accepted = result["attempts"]
            self.assertEqual((rejected["reason"],rejected["canary"]["mismatches"]),("errors",100))
            self.assertEqual(result["method_change"]["selected"],accepted["canary"]["version"])
            self.assertLess(result["optimization"]["after"],result["optimization"]["before"])
            pre, post = result["recoveries"]
            self.assertNotEqual(pre["incident"],post["incident"])
            self.assertEqual(pre["restored"]["version"],result["baseline"]["version"])
            self.assertEqual(post["restored"]["version"],accepted["primary"]["version"])
            self.assertEqual(post["restored"]["results_sha256"],result["baseline"]["results_sha256"])
            with store.database(result["evidence"]["workspace"]) as db:
                self.assertEqual(store.settings(db)["goal"],objective)
                self.assertFalse(store.settings(db)["enabled"])
                self.assertEqual([r[0] for r in db.execute("SELECT state FROM org_operations ORDER BY id")],
                                 ["recovered","rolled_back","verified","recovered"])
                self.assertEqual(db.execute("SELECT count(DISTINCT scope) FROM org_operations").fetchone()[0],1)
                for record in (pre, post):
                    self.assertTrue(db.execute("SELECT resolved_at FROM org_events WHERE id=?",
                                               (record["incident"],)).fetchone()[0])
            lines = Path(result["evidence"]["journal"]).read_text().splitlines()
            requests = [json.loads(line)["request"] for line in lines]
            self.assertEqual(len({r["request_id"] for r in requests}),26)
            for record in (pre, post):
                steps = [r for r in requests if r["plan"]["job_id"]==record["job"]]
                self.assertEqual([s["step"] for s in steps],["preflight","restart","reverted","recover","recovered"])
                self.assertEqual(steps[1]["action"],"start_previous_isolated")
                self.assertEqual(steps[1]["plan"]["previous"],record["restored"]["version"])


class Refusals(TestCase):
    def setUp(self):
        f = self.f = test_operations.Rollouts()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.plan = f.registered()
        self.policy = dict(operator="operations",alternate_id="revision-two",alternate_digest="e"*64)
        self.manifest()

    def manifest(self, **options):
        body = dict(asdict(self.plan),maintenance={**self.policy,**options})
        os.environ["STUDIO_RPC_ROLLOUTS"] = json.dumps(dict(enabled=True,plans=[body]))

    def approve(self, **changes):
        with self.f.write() as db:
            board = cloud_learning._scope(db,self.f.runner.now)
            target, = board["targets"]
            self.assertIn("Automatic",target["label"])
            data = dict(action="grant",scope=board["scope"],actor="operations",team=False,
                        operation="rpc_rollout",target=target["target"],request_id="standing-approval",
                        day_limit=5,expires_at=self.f.runner.now+3600,max_micros=100,limit_micros=500,
                        evidence="Measured standby",remedy="Restore the pinned release",confirm=True)
            data.update(changes)
            answer = cloud_learning.decide(db,self.f.runner.now,data)
            self.assertEqual(cloud_learning.decide(db,self.f.runner.now,data),answer)
            return answer["result"]

    def offline(self):
        self.f.sample(self.plan.target,"failed")
        self.assertFalse(self.f.tick())
        self.f.runner.now += 26
        with self.f.write() as db:
            org_fleet.watch(db,self.f.runner.now)

    def test_no_authority_from_operator_or_older_permit(self):
        self.assertFalse(self.f.tick())
        self.f.permit(actor="operations",plan=self.plan)
        self.manifest()
        self.assertFalse(self.f.tick())
        self.f.bridge.assert_not_called()

    def test_grant_is_visible_to_scheduler_only(self):
        with self.assertRaises(ValueError):
            self.approve(actor="visual")
        self.approve()
        self.assertFalse(self.f.offer("operations"))
        with self.f.write() as db:
            self.assertIn(cloud_operations.tick,list(cloud_daemon._external(db,self.f.service.swarm,self.f.runner.now)))
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.state()[0]["state"],"verified")
        self.assertFalse(self.f.tick())

    def test_policy_edit_expiry_and_registration_change(self):
        self.approve()
        for change in (dict(alternate_digest="f"*64),dict(alternate_id="new"),
                       dict(alternate_digest=self.plan.previous),dict(operator="visual"),
                       dict(alternate_id=self.plan.job_id),dict(label="unsupported")):
            self.manifest(**change)
            self.assertFalse(self.f.tick())
        self.manifest()
        self.f.runner.now = self.plan.expires_at
        self.assertFalse(self.f.tick())
        self.f.runner.now -= 280
        self.f.sample(self.plan.peer,revision=2)
        self.assertFalse(self.f.tick())
        self.f.bridge.assert_not_called()

    def test_stop_or_revocation_prevents_work(self):
        grant = self.approve()
        with self.f.write() as db:
            db.execute("UPDATE org_control SET enabled=0")
        self.assertFalse(self.f.tick())
        with self.f.write() as db:
            db.execute("UPDATE org_control SET enabled=1")
            cloud_learning.suspend(db,self.f.runner.now,"revoke",grant["id"],grant["revision"])
        self.assertFalse(self.f.tick())
        self.f.bridge.assert_not_called()

    def test_rollout_and_retry_share_the_daily_budget(self):
        self.approve(day_limit=1)
        self.f.runner.edits["candidate"] = dict(target=dict(error_bps=1500))
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.state()[0]["state"],"rolled_back")
        self.assertFalse(self.f.tick())

    def test_remaining_lifetime_budget_must_cover_retry(self):
        self.approve(limit_micros=100)
        self.f.runner.edits["candidate"] = dict(target=dict(error_bps=1000))
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.state()[2],(9,0))
        self.assertFalse(self.f.tick())

    def test_different_failure_does_not_select_alternate(self):
        self.approve()
        self.f.runner.edits["candidate"] = dict(target=dict(peers=1))
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.state()[0]["reason"],"peers")
        self.assertFalse(self.f.tick())

    def test_lost_change_receipt_holds_pair_and_funds(self):
        self.approve()
        def lose(step,reply):
            if step=="apply":
                raise TimeoutError
        self.f.runner.fault = lose
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.state()[0]["state"],"unknown")
        self.assertEqual(self.f.state()[2],(3,97))
        store.init(self.f.path,self.f.runner.now)
        self.offline()
        self.assertFalse(self.f.tick())
        self.assertEqual(self.f.runner.log,["preflight","drain","drained","apply"])

    def test_unknown_or_stale_telemetry_is_not_a_crash(self):
        self.approve()
        self.f.sample(self.plan.target,"unknown")
        self.f.runner.now += 26
        with self.f.write() as db:
            org_fleet.watch(db,self.f.runner.now)
        self.assertFalse(self.f.tick())
        self.f.sample(self.plan.target)
        self.offline()
        self.f.runner.now += 90
        self.f.sample(self.plan.peer)
        self.assertFalse(self.f.tick())
        self.f.bridge.assert_not_called()

    def test_failure_of_both_services_never_triggers_recovery(self):
        self.approve()
        self.offline()
        self.f.sample(self.plan.peer,"failed")
        self.assertFalse(self.f.tick())
        self.f.bridge.assert_not_called()

    def stopped(self, *, during=None, wrong=False):
        """Use separate controller observations, including a confirmed stopped process."""
        f = self.f
        steps = []
        def reply(request):
            step = request.step
            steps.append(step)
            plan = request.plan
            payload = request.payload()
            result = dict(request_id=payload["request_id"],cost_micros=1,status="ok")
            if payload["action"]=="observe":
                if step=="preflight":
                    target = dict(slot=plan.target,network="testnet",role="rpc",domain="zone-one",stopped=not wrong,
                                  incident=plan.incident,serving=False,in_flight=0,version=plan.previous,genesis=plan.genesis)
                else:
                    target = dict(f.runner.node(False),serving=step=="recovered")
                result["observation"] = dict(target=target,peer=f.runner.node(True),sequence=request.sequence+1,
                    at=f.runner.now,revision=plan.revision,data_compatible=True,rollback_ready=True)
            if during:
                during(step)
            return result
        with patch.object(f.runner,"exchange",reply):
            self.assertTrue(f.tick())
        return steps

    def test_restart_requires_independent_offline_evidence(self):
        self.approve()
        self.offline()
        self.assertEqual(self.stopped(wrong=True),["preflight"])
        self.assertEqual(self.f.state()[0]["state"],"held")
        self.assertFalse(self.f.tick())

    def test_unknown_becomes_confirmed_failure_on_an_existing_incident(self):
        self.approve()
        self.f.sample(self.plan.target,"unknown")
        self.f.runner.now += 26
        with self.f.write() as db:
            org_fleet.watch(db,self.f.runner.now)
        self.assertFalse(self.f.tick())
        self.f.sample(self.plan.target,"failed")
        self.assertEqual(self.stopped(wrong=True),["preflight"])
        self.assertFalse(self.f.tick())

    def test_coincident_recovery_prevents_restart(self):
        self.approve()
        self.offline()
        def restored(step):
            if step=="preflight":
                self.f.sample(self.plan.target)
        self.assertEqual(self.stopped(during=restored),["preflight"])
        self.assertEqual(self.f.state()[0]["reason"],"authorization")

    def test_edited_mandate_after_preflight_leaves_primary_untouched(self):
        self.approve()
        self.offline()
        def edit(step):
            if step=="preflight":
                self.manifest(alternate_id="revised-plan")
        self.assertEqual(self.stopped(during=edit),["preflight"])
        self.assertEqual(self.f.state()[0]["state"],"held")

    def test_lost_restart_receipt_does_not_restore_traffic_or_relaunch(self):
        self.approve()
        self.offline()
        def lose(step):
            if step=="restart":
                raise TimeoutError
        self.assertEqual(self.stopped(during=lose),["preflight","restart"])
        row, claim, spend = self.f.state()
        self.assertEqual((row["state"],claim["outcome"],spend),("unknown","unknown",(1,99)))
        store.init(self.f.path,self.f.runner.now)
        self.assertFalse(self.f.tick())
        with self.f.write() as db, self.assertRaises(store.Conflict):
            org_operations.reconcile(db,self.f.runner.now,claim=claim["id"],reference=row["reference"],
                                     serving="candidate",spent_micros=1,journal_digest="f"*64)

    def test_manifest_change_after_drain_blocks_application_and_retry(self):
        self.approve()
        def change(step,reply):
            if step=="drain":
                self.manifest(alternate_digest="f"*64)
        self.f.runner.fault = change
        self.assertTrue(self.f.tick())
        self.assertEqual(self.f.runner.log,["preflight","drain"])
        self.assertEqual(self.f.state()[0]["state"],"attention")
        self.manifest()
        self.assertFalse(self.f.tick())

    def test_new_notice_after_recovery_and_hard_stop_after_two(self):
        self.approve()
        for _ in range(2):
            self.offline()
            self.assertEqual(self.stopped(),["preflight","restart","reverted","recover","recovered"])
            self.assertFalse(self.f.tick())
            self.f.sample(self.plan.target)
            self.f.sample(self.plan.peer)
            store.init(self.f.path,self.f.runner.now)
        self.offline()
        self.assertFalse(self.f.tick())
        with self.f.write() as db:
            self.assertEqual(tuple(org_grants._usage(db,self.f.runner.now,1)),(10,0,2))
