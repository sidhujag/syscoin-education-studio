"""Explicit decision limits on cold workers and signed, in-process Studio exchanges."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_inference, agent_initiative, agent_peers, agent_placement
from studio.agent_store import encode
from tests import test_agent_initiative as actions, test_agent_initiative_revisit as follow
from tests import test_agent_participation as participation, test_peer_standing_roles as reviews


class Ongoing(TestCase):
    def worker(self, fixture):
        case = fixture()
        self.addCleanup(case.doCleanups)
        case.setUp()
        return case

    def test_renew_volunteer_preserves_previous_decision_and_scheduled_check(self):
        w = self.worker(follow.Revisit)
        w.schedule(actions.NEED, calls=2)
        before = w.status()
        for different in (dict(revisit=False), dict(allow_paid=True), dict(focus="Other focus"),
                          dict(objective="Other objective"), dict(operation="replacement")):
            with self.assertRaises(ValueError):
                w.approve(**(dict(calls=None, revisit=True) | different))
        self.assertEqual(w.status(), before)
        for _ in range(2):
            w.approve(calls=None, revisit=True)
            self.assertEqual(w.status(), dict(before, limit=None))
            self.assertEqual(w.wake(), "waiting")
        w.now = before["revisit_at"]
        w.answer(follow.choice())
        self.assertEqual([w.wake(), w.wake()], ["ready", "waiting"])
        self.assertEqual(w.status()["calls"], 2)
        self.assertEqual(len(w.b.sync()["records"]), 1)
        w.note()
        self.assertEqual(w.wake(), "ready")
        self.assertEqual(w.status()["calls"], 3)
        self.assertEqual(w.local.request.call_count, 3)

    def test_new_ongoing_volunteer_still_obeys_personal_grant_and_stop(self):
        w = self.worker(follow.Revisit)
        agent = w.w.reopen(0)
        with agent.store(write=True) as db:
            agent_inference.grant(db, agent.actor, route=actions.LOCAL, private=True, calls=1)
        agent.prefer(actions.LOCAL)
        w.approve(calls=None)
        w.answer(actions.SKIP)
        self.assertEqual(w.wake(), "ready")
        w.note()
        self.assertEqual(w.wake(), "held")
        self.assertEqual(w.status()["calls"], 1)
        self.assertIsNone(w.status(stop=True)["limit"])
        w.approve(calls=None)
        self.assertEqual(w.wake(), "idle")
        w.local.request.assert_called_once()

    def test_paused_pending_unknown_and_stopped_cannot_renew(self):
        w = self.worker(actions.Initiative)
        w.grant()
        w.approve()
        agent = w.w.reopen(0)
        agent.pause()
        self.assertRaises(ValueError, w.approve, calls=None)
        agent.resume()
        def during():
            self.assertRaises(ValueError, w.approve, calls=None)
            raise TimeoutError
        w.answer(actions.SKIP, during=during)
        self.assertEqual(w.wake(), "unknown")
        before = w.status()
        self.assertEqual((before["limit"], before["calls"], before["receipt"]), (2, 1, "unknown"))
        self.assertRaises(ValueError, w.approve, calls=None)
        self.assertEqual(w.wake(), "unknown")
        self.assertEqual(w.status(), before)
        w.status(stop=True)
        self.assertRaises(ValueError, w.approve, calls=None)
        w.local.request.assert_called_once()

    def test_changed_polling_cannot_renew_a_participation_or_rearm_it(self):
        w = self.worker(participation.Participation)
        w.private_model()
        self.assertEqual(w.wake(2), "ready")
        w.note()
        self.assertEqual(w.wake(None), "held")
        self.assertEqual(w.status()["limit"], 2)
        self.assertEqual(w.wake(2), "completed")
        self.assertEqual(w.wake(None), "idle")
        self.assertEqual(w.status()["calls"], 2)

    def test_finite_volunteer_cannot_reopen_a_completed_operation(self):
        w = self.worker(actions.Initiative)
        w.grant()
        w.approve(calls=1)
        w.answer(actions.SKIP)
        self.assertEqual(w.wake(), "completed")
        self.assertRaises(ValueError, w.approve, calls=None)
        self.assertEqual(w.wake(), "idle")
        w.local.request.assert_called_once()

    def test_new_ongoing_participation_requires_matching_opt_in_each_wake(self):
        w = self.worker(participation.Participation)
        w.private_model()
        self.assertEqual(w.wake(None), "ready")
        self.assertIsNone(w.status()["limit"])
        self.assertEqual(w.wake(None), "waiting")
        w.note()
        self.assertEqual(w.wake(0), "idle")
        self.assertEqual(w.wake(2), "held")
        self.assertEqual(w.wake(None, paid=True), "held")
        self.assertEqual(w.wake(None), "ready")
        self.assertEqual(w.status()["calls"], 2)

    def test_new_ongoing_intake_alone_does_not_authorize_recurring_reviews(self):
        w = self.worker(reviews.StandingRoles)
        for calls in (False, True, 0, 5001, "ongoing"):
            self.assertRaises(ValueError, w.p.approve, calls=calls)
        w.p.approve(calls=None)
        w.judgment("Another check.")
        self.assertEqual(w.wake(), "idle")
        w.model.assert_not_called()
        self.assertRaises(ValueError, w.p.approve, calls=None, review=True)
        status = agent_placement.status(w.p.agent, "review")
        self.assertEqual((status["state"], status["limit"], status["standing"]), ("active", None, False))

    def test_renewed_review_retains_seen_notices_and_spend(self):
        w = self.worker(reviews.StandingRoles)
        task = w.judgment("First result.")
        w.p.approve(calls=2, review=True)
        self.assertEqual(w.wake(), "ready")
        def status():
            return agent_placement.status(w.p.agent, "review")
        before = status()
        self.assertRaises(ValueError, w.p.approve, calls=None)
        self.assertRaises(ValueError, w.p.approve, calls=None, review=True, allow_paid=True)
        for _ in range(2):
            w.p.approve(calls=None, review=True)
            self.assertEqual(status(), dict(before, limit=None))
            self.assertEqual(w.wake(), "idle")
        w.judgment("First result.", target=task)
        self.assertEqual(w.wake(), "idle")
        for result in ("Second result.", "Third result."):
            w.judgment(result)
            self.assertEqual(w.wake(), "ready")
        self.assertEqual((status()["calls"], w.model.call_count), (3, 3))

    def test_renewal_during_preview_cancels_the_old_decision_without_a_charge(self):
        w = self.worker(reviews.StandingRoles)
        w.p.approve(calls=2, review=True)
        read = agent_peers.Client.placements
        def renew(client, **kwargs):
            result = read(client, **kwargs)
            # Interleave after the signed response passed serial verification.
            with patch.object(agent_peers.Client, "placements", read):
                w.p.approve(calls=None, review=True)
            return result
        with patch.object(agent_peers.Client, "placements", renew):
            self.assertEqual(w.wake(), "held")
        w.model.assert_not_called()
        self.assertEqual([w.wake(), w.wake()], ["ready", "idle"])
        w.model.assert_called_once()

    def test_revoked_review_does_not_follow_a_fresh_grant(self):
        w = self.worker(reviews.StandingRoles)
        w.p.approve(calls=2, review=True)
        w.p.share(False)
        self.assertRaises(ValueError, w.p.approve, calls=None, review=True)
        w.p.share(True)
        self.assertRaises(ValueError, w.p.approve, calls=None, review=True)
        self.assertEqual(w.wake(), "held")
        status = agent_placement.status(w.p.agent, "review")
        self.assertEqual((status["state"], status["limit"], status["calls"]), ("held", 2, 0))
        w.model.assert_not_called()

    def test_saved_decision_survives_lost_confirmation_before_renewal(self):
        w = self.worker(reviews.StandingRoles)
        w.p.approve(calls=2, review=True)
        def lose(request):
            result = w.p.exchange(request)
            if request["data"]["action"] == "apply":
                raise TimeoutError
            return result
        self.assertRaises(TimeoutError, w.wake, send=lose)
        self.assertRaises(ValueError, w.p.approve, calls=None, review=True)
        self.assertEqual(w.wake(), "ready")
        w.p.approve(calls=None, review=True)
        self.assertEqual(w.wake(), "idle")
        self.assertEqual(agent_placement.status(w.p.agent, "review")["calls"], 1)
        w.model.assert_called_once()

    def test_local_confirmation_does_not_renew_after_a_signed_departure(self):
        w = self.worker(participation.Participation)
        w.private_model()
        self.assertEqual(w.wake(2), "ready")
        agent_arrival.call(w.a, "leave", {}, w.exchange)
        with w.a.store(write=True) as db:
            old = db.execute("SELECT approval FROM peer_initiative").fetchone()[0]
            with self.assertRaises(ValueError):
                agent_initiative.renew(db, "volunteer", "participate", old)
        self.assertEqual(w.status()["limit"], 2)

    def test_incomplete_current_review_cannot_renew_standing_authority(self):
        w = self.worker(reviews.StandingRoles)
        w.p.approve(calls=2, review=True)
        with w.p.agent.store(write=True) as db:
            old = json.loads(db.execute("SELECT approval FROM peer_placement").fetchone()[0])
            del old["standing"]
            prior=encode(old)
            db.execute("UPDATE peer_placement SET approval=?", (prior,))
            with self.assertRaises(ValueError):
                agent_initiative.renew(db,"review","review",prior)
        with self.assertRaises(ValueError):
            w.p.approve(calls=None, review=True)
        packets=len(w.packets)
        self.assertEqual(w.wake(), "held")
        self.assertEqual(len(w.packets),packets)
        self.assertEqual(agent_placement.status(w.p.agent,"review")["calls"],0)
        with w.p.agent.store() as db:
            self.assertEqual(db.execute("SELECT approval FROM peer_placement").fetchone()[0],prior)

    def test_explicit_local_renewal_compares_the_exact_saved_terms(self):
        w = self.worker(participation.Participation)
        w.private_model()
        self.assertEqual(w.wake(2), "ready")
        with w.a.store(write=True) as db:
            old = db.execute("SELECT approval FROM peer_initiative").fetchone()[0]
            wrong = encode(dict(json.loads(old), allow_paid=True))
            renew = agent_initiative.renew
            self.assertRaises(ValueError, renew, db, "volunteer", "participate", wrong)
            renew(db, "volunteer", "participate", old)
            self.assertRaises(ValueError, renew, db, "volunteer", "participate", old)
        self.assertEqual(w.wake(None), "waiting")
        self.assertEqual(w.status()["calls"], 1)
        self.assertIsNone(w.status()["limit"])
