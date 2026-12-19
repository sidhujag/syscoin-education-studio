"""A worker invitation can finish before another worker in the job even receives one."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_hiring as hiring
from tests import test_agent_host_introductions as workers
from tests.test_agent_arrival import PROFILE
from tests.test_agent_hiring import OTHER
from tests.test_org_formation import defer


class Overlap(TestCase):
    def setUp(self):
        t = self.t = workers.Personal()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.assertEqual(t.h.sweep(), "idle")
        self.ref = t.h.request(args=dict(people=[PROFILE, OTHER]))

    def interrupt(self, after):
        t = self.t
        def drop(packet):
            if packet["data"].get("action") == "fulfill" and packet["data"]["index"] == 1:
                if after:
                    t.h.send(packet)
                raise TimeoutError
            return t.h.send(packet)

        drop.studio_origin = t.h.cfg.origin
        self.assertEqual(t.h.sweep(send=drop), "held")
        self.assertEqual(t.h.result(self.ref)["state"], "queued")
        self.assertEqual(t.team(), ["submitted"])
        self.assertEqual([s["state"] for s in t.info()["slots"]], ["submitted", "ready"])
        self.ids = [t.child(i).identity for i in range(2)]

    def defer_first(self):
        t = self.t
        def review(**data):
            return wire.call(t.f.agent, "placement", dict(standing=True, **data), t.h.send)["result"]

        view = review(action="preview")
        applicant, = view["packet"]["applications"]
        result = review(action="apply", grant=view["grant"], stamp=view["stamp"], operation="review-first",
                        plan=dict(placements=[defer(applicant["application"])]))
        self.assertEqual(result["declined"], 1)

    def recover(self, outcome, observed=False):
        t = self.t
        prior = [s["slot"] for s in t.info()["slots"]]
        self.assertEqual(t.h.sweep(), "completed")
        self.assertEqual(t.h.result(self.ref)["state"], "succeeded")
        self.assertEqual(t.team(), ["submitted"] if observed else [outcome, "submitted"])
        t.f.place()
        self.assertEqual(t.team(), ["placed"])
        self.assertEqual(t.h.sweep(), "idle")
        self.assertEqual([s["slot"] for s in t.info()["slots"]], prior)
        self.assertEqual([s["state"] for s in t.info()["slots"]], [outcome, "placed"])
        self.assertEqual([p["identity"] for p in t.actions("join")], self.ids)
        self.assertEqual(t.model.call_count, 2)
        issued = [p["data"]["index"] for p in t.f.sent if p["data"].get("action") == "fulfill"]
        self.assertEqual(issued.count(0), 1)
        with t.f.db() as db:
            seats = db.execute("SELECT identity,state FROM org_arrivals WHERE identity IN (?,?) ORDER BY id",
                               self.ids).fetchall()
            self.assertEqual([tuple(s) for s in seats], list(zip(self.ids, [outcome, "placed"])))

    def test_review_before_second_issue(self):
        self.interrupt(after=False)
        self.defer_first()
        self.recover("declined")

    def test_review_after_lost_second_receipt(self):
        self.interrupt(after=True)
        self.defer_first()
        self.recover("declined")

    def test_first_activation_committed_just_before_interruption(self):
        t = self.t
        activate = hiring._activate

        def interrupt(*args, **kwargs):
            activate(*args, **kwargs)
            raise TimeoutError

        with patch.object(hiring, "_activate", side_effect=interrupt):
            self.assertEqual(t.h.sweep(), "held")
        self.assertEqual(t.team(), ["submitted"])
        self.defer_first()
        self.assertEqual(t.h.sweep(), "completed")
        self.assertEqual(t.team(), ["declined", "submitted"])
        t.f.place()
        self.assertEqual(t.team(), ["placed"])
        self.assertEqual([p["data"]["index"] for p in t.f.sent if p["data"].get("action") == "fulfill"],
                         [0, 1])

    def test_checkpoint_failure_cannot_start_the_worker_early(self):
        t = self.t
        activate = hiring._activate

        def interrupt(*args, checkpoint, **kwargs):
            def fail(db):
                checkpoint(db)
                raise TimeoutError
            activate(*args, checkpoint=fail, **kwargs)

        with patch.object(hiring, "_activate", side_effect=interrupt):
            self.assertEqual(t.h.sweep(), "held")
        self.assertEqual(t.team(), [])
        self.assertEqual([s["state"] for s in t.info()["slots"]], ["ready", "draft"])
        self.assertEqual(t.h.sweep(), "completed")
        self.assertEqual(t.team(), ["submitted", "submitted"])
        self.assertEqual([p["data"]["index"] for p in t.f.sent if p["data"].get("action") == "fulfill"],
                         [0, 1])

    def test_first_left_and_worker_observed_it_before_retry(self):
        self.interrupt(after=True)
        t = self.t
        self.assertEqual(wire.call(t.child(), "leave", {}, t.h.send)["state"], "left")
        self.assertEqual(t.team(), ["left"])
        self.recover("left", observed=True)

    def test_preflight_cannot_skip_an_unissued_or_wrong_mode_position(self):
        t = self.t
        target = dict(host=self.ref["host"], id=t.h.result(self.ref)["id"])
        def eligible(**params):
            data = dict(target, action="eligible", mode="private", completed=1)
            return t.h.client._send(dict(data, **params), channel="recruit")["current"]

        self.assertFalse(eligible())
        self.interrupt(after=False)
        self.defer_first()
        self.assertTrue(eligible())
        self.assertFalse(eligible(mode="email"))
        self.assertFalse(eligible(mode=""))
        self.assertFalse(eligible(index=0))
        for count in (True, 1.0, -1, 2, None):
            self.assertFalse(eligible(completed=count))
        data = dict(target, action="eligible", mode="private", index=0)
        self.assertFalse(t.h.client._send(data, channel="recruit")["current"])
        data.update(index=1)
        self.assertTrue(t.h.client._send(data, channel="recruit")["current"])
