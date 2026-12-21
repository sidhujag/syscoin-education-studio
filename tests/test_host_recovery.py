"""Signed invitation recovery with two operators, cold client handles and no provider."""
from dataclasses import replace
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail, agent_hiring, agent_host, agent_local, agent_models
from studio import agent_resources, org_arrivals, org_formation
from studio.agent import Agent
from studio.agent_store import digest
from tests import test_agent_host as host, test_agent_hiring as clock
from tests.test_agent_arrival import PROFILE


class Recovery(TestCase):
    def setUp(self):
        self.h = h = host.Host()
        self.addCleanup(h.doCleanups)
        h.setUp()
        h.second_host()
        self.addCleanup(h.f.request.assert_not_called)
        self.lease = clock.NOW
        self.enterContext(patch.object(clock, "NOW", self.lease))
        self.enterContext(patch.object(agent_local, "now", side_effect=lambda: clock.NOW))
        self.enterContext(patch.object(agent_host, "time", SimpleNamespace(time=lambda: self.lease)))
        self.people = [PROFILE, clock.OTHER]

    def begin(self):
        h = self.h
        self.assertEqual(h.sweep(), "idle")
        self.ref = h.request(args=dict(people=self.people))

    def info(self):
        return agent_hiring.summary(self.h.provider, self.h.cfg)

    def drop(self, *, commit=True, joining=False, index=1):
        self.begin()
        h = self.h
        def lose(msg):
            hit = (msg["action"] == "join" and msg["data"] == self.people[index] if joining else
                   msg["data"].get("action") == "fulfill" and msg["data"]["index"] == index)
            if hit:
                if commit:
                    h.send(msg)
                raise TimeoutError
            return h.send(msg)

        lose.studio_origin = h.cfg.origin
        self.assertEqual(h.sweep(send=lose), "held")
        self.assertEqual(h.result(self.ref)["state"], "queued")
        self.original = self.info()["slots"]
        self.assertEqual(self.original[index]["state"], "ready")

    def check(self, expired=None):
        h = self.h
        result = h.result(self.ref)
        self.assertEqual(result["state"], "succeeded")
        with h.f.db() as db:
            submissions = db.execute("SELECT id,name FROM org_arrivals WHERE state='submitted' ORDER BY id").fetchall()
        people = [dict(name=row["name"], application=row["id"]) for row in submissions]
        self.assertEqual(len(people), len(self.people) - (expired is not None))
        expected = dict(people=people)
        if expired is not None:
            expected["state"] = "partial" if people else "expired"
            people.insert(expired, dict(name=self.people[expired]["name"], state="expired"))
        self.assertEqual(result["response"], expected)
        self.assertEqual([p["name"] for p in people], [p["name"] for p in self.people])
        self.assertEqual(h.sweep(), "idle")
        self.assertEqual(h.result(self.ref), result)
        self.assertEqual([s["slot"] for s in self.info()["slots"]], [s["slot"] for s in self.original])
        self.assertEqual(self.info()["used"], len(submissions))
        self.assertEqual(agent_hiring.run_team(h.fleet, h.cfg, transport=h.send), ["submitted"] * len(submissions))
        with h.provider.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM operator_jobs").fetchone())

    def competing(self, index, *, commit=True):
        h = self.h
        if index:
            self.people.append(dict(PROFILE, name="Rory Lee"))
        h.cfg = replace(h.cfg, max_agents=len(self.people), grants=(clock.LOCAL,))
        with h.f.db() as db:
            for _ in range(org_formation._MAX_ACTIVE - 2 - len(self.people)):
                org_arrivals.invite(db, clock.NOW, batch=h.f.batch)
        self.drop(index=index, joining=commit, commit=commit)
        with h.f.db() as db:
            org_arrivals.invite(db, clock.NOW, batch=h.f.batch)
            submitted = list(db.execute("SELECT id,name FROM org_arrivals WHERE state='submitted' ORDER BY id"))
        return [dict(name=r["name"], application=r["id"]) for r in submitted]

    def test_lost_first_join_survives_a_full_batch_and_works_once_after_placement(self):
        [submitted] = self.competing(0)
        h = self.h
        self.assertEqual(h.sweep(), "completed")
        before = h.result(self.ref)
        self.assertEqual(before["response"], dict(state="partial", people=[
            submitted, dict(name=clock.OTHER["name"], state="unavailable")]))
        self.assertEqual(self.info()["remaining"], 1)
        self.assertEqual([s["state"] for s in self.info()["slots"]], ["invited", "unused"])
        clock.NOW += org_arrivals.TTL + 1
        h.f.place()
        def team():
            return agent_hiring.run_team(h.fleet, h.cfg, transport=h.send)
        self.assertEqual(team(), ["idle"])
        child = Agent(h.fleet.slot(self.original[0]["slot"]))
        agent_arrival_mail.post(h.f.agent, agent_arrival.receipt(child)["member"], "Which build passed?",
                                h.send, operation="check", needs_reply=True)
        with patch.object(agent_models, "complete", return_value=("Build 17 passed.", (8, 2))) as model:
            self.assertEqual(team(), ["completed"])
            self.assertEqual(team(), ["idle"])
            model.assert_called_once()
        self.assertEqual([p["data"]["body"] for p in h.f.sent if p["action"] == "deliver"], ["Build 17 passed."])
        self.assertEqual(h.sweep(), "idle")  # renew the listing after the elapsed TTL
        replacement = h.request("replacement", args=dict(people=[dict(PROFILE, name="Cole Ray")]))
        self.assertEqual(h.sweep(), "completed")
        self.assertEqual(h.result(replacement)["state"], "succeeded")
        self.assertEqual(h.result(self.ref), before)
        self.assertEqual(self.info()["remaining"], 0)

    def test_middle_commit_is_checkpointed_before_reporting_the_last_unissued_slot(self):
        submitted = self.competing(1)
        self.assertEqual(len(submitted), 2)
        h = self.h
        def lose(packet):
            result = h.send(packet)
            if packet["data"].get("action") == "eligible" and packet["data"].get("completed") == 2:
                raise TimeoutError
            return result
        lose.studio_origin = h.cfg.origin
        self.assertEqual(h.sweep(send=lose), "held")
        self.assertEqual([s["state"] for s in self.info()["slots"]], ["invited", "invited", "draft"])
        self.assertEqual(h.sweep(), "completed")
        self.assertEqual(h.result(self.ref)["response"], dict(state="partial", people=[
            *submitted, dict(name="Rory Lee", state="unavailable")]))
        self.assertEqual(self.info()["remaining"], 1)
        self.assertEqual([p["data"] for p in h.f.sent if p["action"] == "join" and p["data"] in self.people],
                         self.people[:2])

    def test_no_commit_releases_only_the_unissued_reservations(self):
        self.assertEqual(self.competing(0, commit=False), [])
        self.assertEqual(self.h.sweep(), "failed")
        self.assertEqual(self.info()["remaining"], 2)
        self.assertEqual(self.h.sweep(), "idle")

    def test_confirmed_expiry_restores_only_unused_capacity(self):
        self.drop()
        clock.NOW += org_arrivals.TTL + 1
        self.assertEqual(self.h.sweep(), "completed")
        self.check(expired=1)
        self.assertEqual([s["state"] for s in self.info()["slots"]], ["submitted", "expired"])
        first = self.h.result(self.ref)
        later = self.h.request("next", args=dict(people=[dict(PROFILE, name="Rory Lee")]))
        self.assertEqual(self.h.sweep(), "completed")
        self.assertEqual(self.h.result(later)["state"], "succeeded")
        self.assertEqual(self.h.result(self.ref), first)
        self.assertEqual(self.info()["remaining"], 0)
        self.assertEqual(len({s["slot"] for s in self.info()["slots"]}), 3)

    def test_expiry_at_first_position_does_not_skip_sibling(self):
        self.drop(index=0)
        clock.NOW += org_arrivals.TTL
        self.assertEqual(self.h.sweep(), "completed")
        self.check(expired=0)

    def test_expired_single_is_not_an_application(self):
        self.people = [PROFILE]
        self.drop(index=0)
        clock.NOW += org_arrivals.TTL
        self.assertEqual(self.h.sweep(), "completed")
        self.check(expired=0)

    def test_before_workspace_commit_is_retryable_after_deadline(self):
        self.drop(commit=False)
        clock.NOW += org_arrivals.TTL + 1
        self.assertEqual(self.h.sweep(), "completed")
        self.check()

    def test_still_live_at_last_second(self):
        self.drop()
        clock.NOW += org_arrivals.TTL - 1
        self.assertEqual(self.h.sweep(), "completed")
        self.check()

    def test_submitted_before_lost_join_is_never_expired(self):
        self.drop(joining=True)
        clock.NOW += org_arrivals.TTL + 1
        self.assertEqual(self.h.sweep(), "completed")
        self.check()
        self.assertEqual(len([p for p in self.h.f.sent if p["action"] == "join" and p["data"] == clock.OTHER]), 1)

    def test_expiry_response_lost_then_result_ack_lost(self):
        self.drop(joining=True, commit=False)
        h = self.h
        clock.NOW += org_arrivals.TTL + 1
        def drop_after(action):
            def lose(msg):
                result = h.send(msg)
                if msg["data"].get("action") == action:
                    raise TimeoutError
                return result
            lose.studio_origin = h.cfg.origin
            self.assertEqual(h.sweep(send=lose), "held")
        drop_after("eligible")
        self.assertEqual(self.info()["remaining"], 0)
        drop_after("host_finish")
        self.assertEqual(h.sweep(), "completed")
        self.check(expired=1)
        finish, confirm = [p["data"] for p in h.f.sent if p["data"].get("action") == "host_finish"]
        self.assertEqual(confirm["outcome"], digest([finish["state"], finish["response"]]))
        self.assertNotIn("response", confirm)

    def test_stale_process_cannot_join_after_lease_takeover(self):
        self.begin()
        h = self.h
        outcomes = []
        request = agent_resources.Client.resource
        def around(client, data):
            response = request(client, data)
            if (not outcomes and data["action"] == "host_check" and
                    any(p["data"].get("action") == "fulfill" for p in h.f.sent)):
                outcomes.append("waiting")
                self.lease += 179
                outcomes.append(h.sweep())
                self.lease += 2
                outcomes.append(h.sweep())
            return response
        with patch.object(agent_resources.Client, "resource", around):
            self.assertEqual(h.sweep(), "held")
        self.assertEqual(outcomes, ["waiting", "busy", "completed"])
        joins = [p["identity"] for p in h.f.sent if p["action"] == "join" and p["data"] in self.people]
        self.assertEqual(len(joins), 2)
        self.assertEqual(len(set(joins)), 2)
        self.assertEqual(h.result(self.ref)["state"], "succeeded")

    def test_staffing_revocation_reports_only_saved_receipts(self):
        self.drop()
        h = self.h
        with h.f.db() as db:
            db.execute("UPDATE org_control SET staffing=0")
            db.execute("UPDATE org_control SET staffing=1")
            first, = db.execute("SELECT id FROM org_arrivals WHERE state='submitted'").fetchone()
        self.assertEqual(h.sweep(), "completed")
        self.assertEqual(h.result(self.ref)["response"], dict(state="partial", people=[
            dict(name=PROFILE["name"], application=first), dict(name=clock.OTHER["name"], state="unavailable")]))
        self.assertEqual(self.info()["remaining"], 0)
        self.assertEqual(h.sweep(), "idle")
        self.assertEqual([p["data"]["index"] for p in h.f.sent if p["data"].get("action") == "fulfill"], [0, 1])

    def test_expiry_is_bound_to_unfinished_index_and_signer(self):
        self.drop()
        clock.NOW += org_arrivals.TTL
        h = self.h
        provider = agent_resources.Client(h.provider, h.send)
        agent_host._offer(provider, h.cfg)
        job = dict(host=self.ref["host"], id=h.result(self.ref)["id"], action="eligible", mode="private")
        def check(**params):
            return provider._send(dict(job, **params), channel="recruit")
        with h.provider.store() as db:
            a, b = [digest([r["identity"], r["public_key"]]) for r in agent_hiring._slots(db)]
        self.assertEqual(check(completed=1), dict(current=False))
        self.assertEqual(check(completed=1, recover=a), dict(current=False))
        self.assertEqual(check(index=1, recover=b), dict(current=False))
        self.assertEqual(check(completed=1, recover=b), dict(current=False, expired=True))
        self.assertEqual(self.info()["remaining"], 0)
        self.assertEqual(h.sweep(), "completed")
        self.check(expired=1)

    def test_crash_after_expiry_checkpoint_preserves_outcome(self):
        self.drop()
        clock.NOW += org_arrivals.TTL
        execute = agent_host._Job._execute
        def after(job, completed):
            execute(job, completed)
            raise TimeoutError
        with patch.object(agent_host._Job, "_execute", after):
            self.assertEqual(self.h.sweep(), "held")
        self.assertEqual(self.info()["remaining"], 1)
        self.assertEqual(self.h.sweep(), "completed")
        self.check(expired=1)

    def test_unactivated_self_start_lost_invitation_releases_capacity(self):
        self.h.cfg = replace(self.h.cfg, self_start=True, grants=(clock.LOCAL,))
        self.people = [PROFILE]
        self.drop(index=0)
        clock.NOW += org_arrivals.TTL
        self.assertEqual(self.h.sweep(), "completed")
        self.check(expired=0)

    def test_expired_saved_self_start_offer_is_cleared_before_releasing_capacity(self):
        self.h.cfg = replace(self.h.cfg, self_start=True, grants=(clock.LOCAL,))
        self.people = [PROFILE]
        self.begin()
        with patch.object(agent_hiring, "_activate", side_effect=TimeoutError):
            self.assertEqual(self.h.sweep(), "held")
        self.original = self.info()["slots"]
        child = Agent(self.h.fleet.slot(self.original[0]["slot"]))
        with child.store() as db:
            self.assertTrue(db.execute("SELECT invitation FROM operator_offer").fetchone()[0])
        clock.NOW += org_arrivals.TTL
        self.assertEqual(self.h.sweep(), "completed")
        self.check(expired=0)
        with child.store() as db:
            self.assertEqual(tuple(db.execute("SELECT length(invitation),outcome FROM operator_offer").fetchone()),
                             (0, "expired"))
            self.assertTrue(db.execute("SELECT paused FROM person").fetchone()[0])
