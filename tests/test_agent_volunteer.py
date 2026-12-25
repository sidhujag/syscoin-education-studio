"""A volunteer's allowance reflects the board's exact, durable dispositions."""
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_models
from studio.agent_cooperation import Challenge, Problem
from studio.agent_volunteer import Volunteer
from tests import seeded_roster
from tests.test_agent_cooperation import charter, OBJECTIVE


class VolunteerAllowance(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.terms = dict(include_update=False, caps=(1, 1))
        self.prepare()
        charter(self.root, create=True, **self.terms)

    def prepare(self):
        pass

    def reopen(self):
        original = charter(self.root, **self.terms)
        return Challenge(original.board.coordinator, "unused-reservation", objective=OBJECTIVE,
                         problems={"retired": Problem("oldcheck", "oldcheck", []),
                                   "remaining": Problem("freshcheck", "freshcheck", [])},
                         volunteers=[Volunteer(original.people["auxpow"].agent, 1)], limit=2)

    def reserve(self, challenge):
        plan = challenge.board.inspect()
        offer, = (x for x in challenge._offers(plan) if x.need == "retired:auxpow")
        return challenge.board.select([offer], version=plan["version"])

    def test_unused_withdrawn_reservation_leaves_call_for_other_approved_goal(self):
        challenge = self.reopen()
        first = self.reserve(challenge)
        self.assertEqual((first["state"], first["peak"]), ("reserved", 1))
        challenge.board.withdraw(first["operation"], "Withdraw unstarted check.")
        saved = challenge.board.inspect()
        self.assertEqual((saved["jobs"][0]["state"], saved["jobs"][0]["measured_peak"], saved["available"]),
                         ("withdrawn", 0, 2))
        person = challenge.people["auxpow"].agent
        self.assertEqual(person.inspect()["goals"], [])
        with person.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 0)

        with patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            result = self.reopen().tick()
            self.assertEqual((result["state"], result.get("need")), ("verified", "remaining:auxpow"))
            self.assertEqual(self.reopen().tick()["state"], "held")
            model.assert_called_once()
        final = self.reopen().board.inspect()
        self.assertEqual(final["jobs"][0], saved["jobs"][0])
        self.assertEqual((final["missing"], final["available"]), (["retired:auxpow"], 1))
        self.assertEqual(len(final["jobs"]), 2)
        self.assertEqual(final["jobs"][1]["calls"], 1)

    def test_spent_call_still_blocks_other_goal_even_after_withdrawal(self):
        challenge = self.reopen()
        first = self.reserve(challenge)
        with patch.object(agent_models, "complete", wraps=agent_models.complete) as model:
            self.assertEqual(challenge.tick()["state"], "verified")
            self.assertEqual(self.reopen().tick()["state"], "held")
            challenge.board.withdraw(first["operation"], "Retire checked answer.")
            self.assertEqual(self.reopen().tick()["state"], "held")
            model.assert_called_once()
        final = self.reopen().board.inspect()
        self.assertEqual(len(final["jobs"]), 1)
        self.assertEqual((final["jobs"][0]["operation"], final["jobs"][0]["calls"], final["available"]),
                         (first["operation"], 1, 1))
        self.assertEqual(final["jobs"][0]["state"], "withdrawn")

    def test_running_withdrawal_keeps_unresolved_reservation(self):
        challenge = self.reopen()
        first = self.reserve(challenge)
        self.assertTrue(challenge.board.begin(first["operation"]))
        challenge.board.withdraw(first["operation"], "Stop while running.")
        cold = self.reopen()
        saved = cold.board.inspect()
        self.assertEqual((saved["active"]["state"], saved["available"]), ("running", 1))
        with patch.object(agent_models, "complete", side_effect=AssertionError("No new call.")):
            self.assertEqual(cold.tick()["state"], "held")
        self.assertEqual(self.reopen().board.inspect()["active"], saved["active"])


@skipUnless(os.getenv("STUDIO_TEST_PG_URL"), "Requires disposable PostgreSQL")
class PostgresVolunteerAllowance(VolunteerAllowance):
    def prepare(self):
        from studio.agent_cloud import Fleet
        from studio.pg_workspace import Workspace
        from tests.pg_fixture import pg_pool

        personal = self.enterContext(pg_pool())
        shared = self.enterContext(pg_pool())
        self.enterContext(seeded_roster.workspace())
        self.terms.update(workspace=Workspace(shared, Path(__file__).resolve().parents[1] / "sources"),
                          slots=Fleet(personal, os.urandom(32)))
