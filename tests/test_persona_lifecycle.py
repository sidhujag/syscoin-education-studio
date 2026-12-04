from contextlib import closing
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from studio import manager, manager_dispatch, personas
from studio.__main__ import Studio
from studio.capabilities import connect
from studio.swarm import StepError
from tests.test_persona_coordination import consult, decision
from tests.test_persona_formation import proposal


class PersonaLifecycleTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.swarm = Studio(Path(directory.name), 1).swarm
        self.path = self.swarm.db_path

    def profile(self, desk):
        with closing(connect(self.path)) as db:
            return personas._profile(db, desk)

    def configure(self, desk, **changes):
        profile = self.profile(desk)
        values = {key: profile[key] for key in ("mode", "enabled", "voice", "beat", "hours")}
        personas.configure(self.path, desk, values | changes)

    def demo(self, desk, chosen):
        with patch.object(personas, "_offline", return_value=chosen):
            return personas.check(self.swarm, desk, "demo")

    def live(self, desk, chosen):
        with patch.object(self.swarm, "model_available", return_value=True), \
                patch.object(personas, "_public_json", side_effect=OSError("offline")), \
                patch.object(self.swarm, "persona_decision", return_value=(chosen, 11, 6)) as model:
            outcome = personas.check(self.swarm, desk, "openai")
        model.assert_called_once()
        return outcome, model.call_args.args[0]

    @staticmethod
    def standby():
        return decision("idle", subject="Wait for new evidence") | {
            "action": "standby", "reason": "The standing mandate has no remaining work this cycle.",
        }

    def test_demo_grow_standby_skip_due_and_wake_for_peer_without_losing_history(self):
        self.configure("core-watch", mode="demo")
        self.configure("tanenbaum-lab", mode="demo")
        desk = self.demo("core-watch", proposal(repo=""))["formed_desk_id"]
        personas.add_note(self.path, desk, "Preserve this desk's supporting observations.", "demo")
        self.assertEqual("field_note", personas.check(self.swarm, desk, "demo")["action"])
        placed = personas.check(self.swarm, desk, "demo")
        self.assertEqual("standby", placed["action"])
        self.assertEqual("standby", placed["lifecycle"]["state"])
        self.assertEqual(placed["reason"], placed["lifecycle"]["reason"])

        personas.init(self.path)
        with closing(connect(self.path)) as db, db:
            db.execute("UPDATE personas SET next_due=0 WHERE id=?", (desk,))
        with patch.object(personas, "check", wraps=personas.check) as check:
            personas.check_due(self.swarm)
        check.assert_not_called()

        message = self.demo("core-watch", consult(desk))
        self.assertEqual("consult", message["action"])
        self.assertEqual("active", self.profile(desk)["lifecycle"]["state"])
        personas.check_due(self.swarm)
        after = self.profile(desk)
        self.assertEqual(["research", "standby", "field_note"], [row["action"] for row in after["decisions"]])
        self.assertEqual("accepted", after["messages"][0]["status"])
        self.assertEqual(message["message_id"], after["messages"][0]["id"])
        self.assertEqual("Preserve this desk's supporting observations.", after["notes"][0]["body"])
        self.assertEqual(desk, self.swarm.snapshot()["runs"][0]["persona"]["id"])

    def test_seeded_desk_and_desk_with_active_research_cannot_enter_standby(self):
        rejected = self.demo("core-watch", self.standby())
        self.assertEqual("idle", rejected["action"])
        self.assertIn("owner-configured cadence", rejected["reason"])
        desk = self.demo("core-watch", proposal(repo=""))["formed_desk_id"]
        self.assertTrue(self.demo(desk, decision("research"))["run_id"])
        rejected = self.demo(desk, self.standby())
        self.assertEqual("active", rejected["lifecycle"]["state"])
        self.assertIn("research campaign", rejected["reason"])

    def test_consultation_arriving_during_a_check_prevents_standby(self):
        desk = self.demo("core-watch", proposal(repo=""))["formed_desk_id"]
        def respond(profile, catalog):
            if profile["id"] == desk:
                self.assertTrue(profile["standby_available"])
                self.assertEqual("consult", personas.check(self.swarm, "core-watch", "demo")["action"])
                return self.standby()
            return consult(desk)
        with patch.object(personas, "_offline", side_effect=respond):
            refused = personas.check(self.swarm, desk, "demo")
        self.assertEqual("idle", refused["action"])
        self.assertIn("consultation to finish", refused["reason"])
        self.assertEqual("pending", self.profile(desk)["messages"][0]["status"])

    def test_queued_commission_prevents_standby_even_before_its_run_exists(self):
        formed, _ = self.live("core-watch", proposal(repo=""))
        desk = formed["formed_desk_id"]
        manager.dispatch(self.swarm, desk_id=desk, topic="Explain AuxPoW commitments to Syscoin users",
                         count=2, mode="openai", request_id="owner-new-standby-test")
        refused, context = self.live(desk, self.standby())
        self.assertFalse(context["standby_available"])
        self.assertEqual("idle", refused["action"])
        self.assertIn("owner assignment waiting", refused["reason"])

    def test_live_standby_wakes_only_for_new_same_mode_work_and_respects_owner_pause(self):
        formed, _ = self.live("core-watch", proposal(repo=""))
        desk = formed["formed_desk_id"]
        placed, context = self.live(desk, self.standby())
        self.assertTrue(context["standby_available"])
        self.assertEqual("standby", placed["lifecycle"]["state"])
        self.assertEqual("consult", self.demo("core-watch", consult(desk))["action"])
        self.assertEqual("standby", self.profile(desk)["lifecycle"]["state"])

        question = "How can Syscoin users trace an AuxPoW commitment to the parent chain?"
        def commission(reference):
            return manager_dispatch.dispatch_owner_commission(self.swarm, desk, question, 2, "openai", reference)
        with patch.object(self.swarm, "model_available", return_value=True), \
                patch.object(self.swarm, "model_configured", return_value=True):
            run = commission("desk-wake")
            active = self.profile(desk)
            self.assertEqual("active", active["lifecycle"]["state"])
            self.assertIn("owner commission", active["lifecycle"]["reason"])
            self.assertGreater(active["next_due"], active["lifecycle"]["updated_at"])
            self.configure(desk, enabled=False)
            self.assertEqual(run, commission("desk-wake"))
            with self.assertRaises(StepError):
                commission("desk-paused")
        refused, _ = self.live("tanenbaum-lab", consult(desk))
        self.assertEqual("error", refused["action"])
        profile = self.profile(desk)
        self.assertEqual("owner_paused", profile["lifecycle"]["state"])
        self.assertEqual("The owner paused this desk.", profile["lifecycle"]["reason"])
        self.assertEqual(["standby"], [row["action"] for row in profile["decisions"]])
        self.assertEqual(1, len(profile["messages"]))


if __name__ == "__main__":
    unittest.main()
