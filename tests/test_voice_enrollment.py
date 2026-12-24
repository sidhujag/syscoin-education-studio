"""Explicit outbound private calls and optional paired Meet. In-process signatures, no provider."""
from contextlib import redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import os
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_hiring as hiring, agent_host, agent_resources
from studio import cloud_calendar_tags as tags, cloud_operator_live as paired, cloud_voice
from studio import org_store as store, org_voice_access as access
from tests import test_agent_live as live, test_calendar_tags as calendar, test_independent_voice as setup


class Enrollment(TestCase):
    def setUp(self):
        f = self.f = setup.IndependentVoice()
        self.addCleanup(f.doCleanups)
        f.setUp()
        self.t, self.service = f.team, f.service
        self.deployment = self.service.config.deployment
        self.enterContext(patch.dict(os.environ, STUDIO_LIVE_OPERATOR=""))

    def pair(self):
        self.enterContext(patch.dict(os.environ, STUDIO_LIVE_OPERATOR="test"))
        self.route = self.enterContext(patch.object(paired, "route", return_value="approved-host"))
        self.enterContext(patch.object(paired, "operator", return_value=wire.public_key(self.t.agent)))

    def worker(self, actor=setup.ACTOR):
        with self.t.db() as db:
            return access.worker(db, actor, self.deployment)

    def funding(self, actor=setup.ACTOR):
        with self.t.db() as db:
            return (access.funding(db, actor, self.service),
                    access.funding(db, actor, self.service, meeting=True))

    def test_explicit_studio_payer_coexists_with_paired_operator_and_invites(self):
        self.pair()
        with patch.object(paired,"available",return_value=True):
            original=self.f.consent(True)
            self.assertEqual(self.funding(),("operator","operator"))
            staff=self.t.submit("Studio-funded staff")
            self.t.call(self.t.decision())
            actor=wire.call(staff,"status",{},self.t.exchange)["member"]
            # Existing unmarked operator scope is not usable for a different payer.
            old=wire.call(staff,"voice",{},self.t.exchange)["result"]
            with self.assertRaises(store.Conflict):
                wire.call(staff,"voice",dict(studio=True,meet=False,enabled=True,
                    scope=old["scope"],revision=0),self.t.exchange)
            self.assertEqual(self.f.consent(True,staff,studio=True)["state"],"unavailable")
            self.assertEqual(self.funding(actor),("",""))
            self.enterContext(patch.dict(os.environ,STUDIO_SHARED_VOICE_PAYER="1"))
            consent=self.f.consent(True,staff,studio=True)
            self.assertTrue(consent["studio"])
            self.assertEqual(self.funding(actor),("studio",""))
            self.assertFalse(self.worker(actor))
            self.assertEqual(self.f.consent(agent=staff),consent)
            self.assertEqual(self.f.consent(),original)
            self.assertEqual(self.funding(),("operator","operator"))
            # A second explicit decision allows Studio-funded Meet; it is not
            # implicitly borrowed from the configured paired operator.
            both=self.f.consent(True,staff,studio=True,meet=True)
            self.assertEqual(self.funding(actor),("studio","studio"))
            self.assertTrue(both["meet"])
            self.assertGreater(both["revision"],consent["revision"])
            self.assertEqual(self.funding(),("operator","operator"))
            self.route.return_value="different-pair"
            self.assertEqual(self.funding(actor),("studio","studio"))
            self.assertEqual(self.funding(),("",""))
            with patch.dict(os.environ,STUDIO_SHARED_VOICE_PAYER="0"):
                self.assertEqual(self.funding(actor),("",""))
            # No implicit re-enable/fallback, including a plain old-client withdrawal.
            self.f.consent(False,staff)
            self.assertEqual(self.funding(actor),("",""))
            self.assertFalse(self.f.consent(agent=staff)["enabled"])

    def test_existing_founder_may_explicitly_change_payer_and_reauthorize_meet(self):
        self.pair()
        self.enterContext(patch.dict(os.environ,STUDIO_SHARED_VOICE_PAYER="1"))
        with patch.object(paired,"available",return_value=True):
            old=self.f.consent(True)
            original=wire.call(self.t.agent,"status",{},self.t.exchange)
            self.assertEqual(self.funding(),("operator","operator"))
            cloud_voice.reserve(self.service,setup.ACTOR,setup.PRIVATE)
            chosen=self.f.consent(True,studio=True,meet=True)
            self.assertGreater(chosen["revision"],old["revision"])
            self.assertEqual(self.funding(),("studio","studio"))
            self.assertFalse(self.worker())
            self.assertEqual(wire.call(self.t.agent,"status",{},self.t.exchange)["member"],original["member"])
            with self.t.db() as db:
                self.assertFalse(access.connected(db,setup.PRIVATE,self.deployment))
            # Neither the old paired payer nor another local route becomes
            # an implicit fallback if the new owner's payer approval is off.
            with patch.dict(os.environ,STUDIO_SHARED_VOICE_PAYER="0"):
                self.assertEqual(self.funding(),("",""))
            self.assertEqual(self.f.consent(agent=self.t.agent),chosen)

    def test_independent_worker_without_vault_or_paired_host(self):
        self.service.config.model = ""
        self.f.configured = False
        other = self.t.submit("Jordan")
        self.assertEqual(self.f.consent(True, other, worker=True)["state"], "pending")
        self.t.call(self.t.decision())
        actor = wire.call(other, "status", {}, self.t.exchange)["member"]
        self.assertFalse(self.worker(actor))
        with patch.object(paired, "available", side_effect=AssertionError("No paired account")):
            result = self.f.consent(True, other, worker=True)
            self.assertEqual(result, dict(available=True, enabled=True, revision=1, state="enabled",
                                          worker=True, meet=False))
            self.assertEqual(self.f.consent(agent=other), result)
            self.assertTrue(self.worker(actor))
            self.assertFalse(self.worker())
            self.assertTrue(self.f.messages(actor)["voice"])
            self.assertEqual(self.funding(actor), ("operator", ""))
            cloud_voice.reserve(self.service, actor, setup.PRIVATE)
            binding = cloud_voice.preflight(self.service, setup.PRIVATE)
            self.assertEqual((binding.route, binding.actor), (paired.WORKER, actor))
        self.service.vault.for_sector.assert_not_called()
        self.assertFalse(self.f.consent(False, other)["enabled"])
        with self.t.db() as db:
            self.assertFalse(access.connected(db, setup.PRIVATE, self.deployment))
        self.assertFalse(self.worker(actor))

    def test_worker_only_disallows_even_valid_existing_mailbox_invitation(self):
        self.pair()
        self.f.consent(True, worker=True)
        visit = self.f.account()
        with self.t.db() as db:
            self.assertIsNone(access._grant(db, setup.ACTOR, self.deployment, meeting=True))
            self.assertFalse(access.permitted(db, setup.ACTOR, self.deployment, meeting=True))
            with self.assertRaises(ValueError):
                access.require(db, setup.ACTOR, self.deployment, meeting=True)
        with self.assertRaises(ValueError):
            cloud_voice.reserve(self.service, setup.ACTOR, visit.ticket, room=visit.room,
                                expiry=visit.end, invitation=visit)
        self.assertEqual(self.funding(), ("operator", ""))

    def test_combined_consent_routes_admitted_meet_to_the_pair_and_downgrade_closes_it(self):
        self.pair()
        self.assertTrue(self.f.consent(True, worker=True, meet=True)["enabled"])
        visit, _ = self.f.admitted()
        with self.t.db() as db:
            call, who = cloud_voice.current(db, self.service, visit.ticket, self.t.now)
            bound = paired.binding(db, call, who, self.service, address=visit.address)
            self.assertEqual((bound.route, bound.channel), ("approved-host", "Meet"))
            self.assertTrue(access.connected(db, visit.ticket, self.deployment))
        self.f.consent(True, worker=True)
        self.assertEqual(self.funding(), ("operator", ""))
        with self.t.db() as db:
            self.assertFalse(access.connected(db, visit.ticket, self.deployment))
        self.service.vault.for_sector.assert_not_called()

    def test_distinct_scopes_revisions_and_no_implicit_change(self):
        self.pair()
        agent, send = self.t.agent, self.t.exchange
        def read(**options):
            return wire.call(agent, "voice", options, send)["result"]
        legacy, only, both = read(), read(worker=True, meet=False), read(worker=True, meet=True)
        self.assertEqual(len({r["scope"] for r in (legacy, only, both)}), 3)
        for scope in (legacy["scope"], only["scope"]):
            with self.assertRaises(store.Conflict):
                wire.call(agent, "voice", dict(worker=True, meet=True, enabled=True,
                                               revision=0, scope=scope), send)
        self.f.consent(True)
        self.assertFalse(self.worker())
        self.f.consent(True, initial=True, worker=True)
        self.assertFalse(self.worker())
        self.assertEqual(self.f.consent(True, worker=True)["revision"], 2)
        self.assertEqual(self.funding(), ("operator", ""))
        self.assertEqual(self.f.consent(True, worker=True, meet=True)["revision"], 3)
        self.assertEqual(self.funding(), ("operator", "operator"))
        self.assertTrue(self.worker())
        self.assertEqual(self.f.consent(False)["revision"], 4)
        self.assertFalse(self.f.consent(True, initial=True, worker=True, meet=True)["enabled"])
        self.assertEqual(self.funding(), ("", ""))

    def test_meet_requires_exact_operator_approval_for_this_worker(self):
        self.pair()
        other = self.t.submit("Jordan")
        self.t.call(self.t.decision())
        actor = wire.call(other, "status", {}, self.t.exchange)["member"]
        self.assertTrue(self.f.consent(True, other, worker=True)["enabled"])
        self.assertFalse(self.t.sent[-1]["data"].get("approval"))
        with self.assertRaises(ValueError):
            self.f.consent(True, other, worker=True, meet=True)
        both = self.f.consent(True, other, worker=True, meet=True, approver=self.t.agent)
        payload = self.t.sent[-1]["data"]
        self.assertTrue(payload["approval"]["worker"] and payload["approval"]["meet"])
        self.assertEqual(payload["approval"]["identity"], other.identity)
        self.assertTrue(both["meet"])
        self.assertEqual(self.funding(actor), ("operator", "operator"))
        self.route.return_value = "changed-host"
        self.assertFalse(self.worker(actor))
        self.assertEqual(self.funding(actor), ("", ""))
        self.assertEqual(self.f.consent(agent=other)["state"], "stale")
        self.assertTrue(self.f.consent(True, other, worker=True)["enabled"])
        self.assertEqual(self.funding(actor), ("operator", ""))
        with self.assertRaises(store.Conflict):
            wire.call(other, "voice", dict(payload, revision=3), self.t.exchange)

    def test_missing_meet_host_never_selects_vault_or_overwrites_private_choice(self):
        self.assertEqual(self.f.consent(True, worker=True, meet=True)["state"], "unavailable")
        self.assertFalse(self.worker())
        self.assertTrue(self.f.consent(True, worker=True)["enabled"])
        with patch.dict(os.environ, STUDIO_LIVE_OPERATOR="malformed"):
            self.assertEqual(self.f.consent(True, worker=True, meet=True)["state"], "unavailable")
            self.assertEqual(self.funding(), ("operator", ""))
        self.assertEqual(self.f.consent()["revision"], 1)
        with patch.dict(os.environ, STUDIO_SHARED_VOICE="0"):
            self.assertFalse(self.worker())
            self.assertEqual(self.funding(), ("", ""))
            self.assertFalse(self.f.consent(False)["enabled"])
        self.assertFalse(self.worker())

    def test_reassignment_rejects_prior_worker_grant_and_inflight_call(self):
        self.f.consent(True, worker=True)
        cloud_voice.reserve(self.service, setup.ACTOR, setup.PRIVATE)
        with self.t.db() as db:
            role = store.member(db, setup.ACTOR)["role"]
            db.execute("UPDATE org_members SET role='Another role' WHERE id=?", (setup.ACTOR,))
            db.execute("UPDATE org_members SET role=? WHERE id=?", (role, setup.ACTOR))
            self.assertFalse(access.connected(db, setup.PRIVATE, self.deployment))
        self.assertEqual(self.f.consent(True, worker=True, initial=True)["state"], "stale")
        self.assertFalse(self.worker())
        with self.assertRaises(ValueError):
            self.f.consent(True)
        self.assertEqual(self.f.consent(True, worker=True)["revision"], 2)
        with self.t.db() as db:
            self.assertFalse(access.connected(db, setup.PRIVATE, self.deployment))

    def test_worker_cli_and_invalid_combinations(self):
        def run(*flags):
            with patch.object(wire, "https", return_value=self.t.exchange), redirect_stdout(StringIO()) as out:
                code = wire.main(["--db", str(self.t.agent.path), "--studio", "https://studio.invalid",
                                  "voice", *flags])
                return code, json.loads(out.getvalue())
        self.assertEqual(run("--enable", "--worker")[0], 0)
        self.assertTrue(run()[1]["worker"])
        self.assertEqual(run("--enable", "--worker", "--meet")[0], 1)
        self.assertEqual(run("--disable")[0], 0)
        for options in (dict(meet=True), dict(worker="yes"), dict(worker=True, meet=1)):
            with self.assertRaises(ValueError):
                self.f.consent(True, **options)


class Invites(TestCase):
    def test_owner_meet_tag_depends_on_the_live_paired_route(self):
        t = calendar.CalendarTags()
        self.addCleanup(t.doCleanups)
        t.setUp()
        t.team.join(t.team.invite())
        agent = t.team.agent
        with patch.dict(os.environ, STUDIO_LIVE_OPERATOR="test"), \
             patch.object(paired, "route", return_value="allowed"), \
             patch.object(paired, "operator", return_value=wire.public_key(agent)):
            wire.voice(agent, t.team.send, enabled=True, worker=True)
            self.assertNotIn("calendar_tag", t.messages())
            wire.voice(agent, t.team.send, enabled=True, worker=True, meet=True)
            tag = t.messages()["calendar_tag"]
            wire.voice(agent, t.team.send, enabled=True, worker=True)
            self.assertNotIn("calendar_tag", t.messages())
            self.assertFalse(t.watch(calendar.event(tag)))


class OperatorChildren(TestCase):
    def setUp(self):
        t = self.t = live.Live()
        self.addCleanup(t.doCleanups)
        t.setUp()
        self.f = t.f
        self.cfg = self.f.load(voice=True, live_route=live.ROUTE, grants=[live.TERMS], voice_socket=True)

    def approvals(self):
        return [p["data"] for p in self.f.sent if "approval" in p["data"]]

    def test_reserved_worker_opts_into_both_channels_once(self):
        t = self.t
        child = self.f.invite(self.cfg)
        self.f.place()
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        with t.agent.store() as db:
            slot, = hiring._slots(db)
            self.assertEqual(slot["voice_socket"], 1)
        receipt = wire.voice(child, self.f.send)
        self.assertTrue(receipt["worker"] and receipt["meet"] and receipt["enabled"])
        approval, = self.approvals()
        self.assertTrue(approval["approval"]["worker"] and approval["approval"]["meet"])
        self.assertEqual(approval["approval"]["identity"], child.identity)
        withdrawn = wire.voice(child, self.f.send, enabled=False)
        for cfg in (t.cfg, self.cfg):
            self.assertEqual(self.f.sweep(cfg), ["idle"])
        self.assertEqual(wire.voice(child, self.f.send), withdrawn)
        self.assertEqual(len(self.approvals()), 1)

    def test_explicit_config_and_offer_preserve_old_work_approval(self):
        for data in (dict(voice_socket=True), dict(voice=True, voice_socket=True),
                     dict(voice=True, voice_socket=1, live_route=live.ROUTE)):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.f.load(**data)
        self.assertFalse(self.t.cfg.voice_socket)
        self.assertEqual(self.cfg, replace(self.t.cfg, voice_socket=True))
        self.assertEqual(hiring._terms(self.cfg), hiring._terms(self.t.cfg))
        client = agent_resources.Client(self.t.agent, self.f.send)
        old, _ = agent_host._offer(client, self.t.cfg)
        new, _ = agent_host._offer(client, self.cfg)
        self.assertNotEqual(old, new)
        self.assertEqual(new, agent_host._offer(client, self.cfg)[0])

    def test_older_reservation_and_schema_keep_text_without_a_new_socket(self):
        child = self.f.invite(self.t.cfg)
        with self.t.agent.store(write=True) as db:
            db.execute("ALTER TABLE operator_hires DROP COLUMN voice_socket")
        self.f.place()
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertFalse(wire.voice(child, self.f.send)["enabled"])
        original = self.t.rows("agent_model_grants", child)
        another = self.f.invite(self.cfg, op="second", profile=live.fixture.OTHER)
        self.f.place()
        self.assertEqual(self.f.sweep(self.cfg), ["idle", "idle"])
        self.assertEqual(self.t.rows("agent_model_grants", child), original)
        self.assertFalse(wire.voice(child, self.f.send)["enabled"])
        self.assertTrue(wire.voice(another, self.f.send)["worker"])
        with self.t.agent.store() as db:
            self.assertEqual([r["voice_socket"] for r in hiring._slots(db)], [0, 1])

    def test_switch_after_placement_cannot_silently_upgrade_a_prior_pairing(self):
        child = self.f.invite(self.t.cfg)
        self.f.place()
        self.assertEqual(self.f.sweep(self.t.cfg), ["idle"])
        legacy = wire.voice(child, self.f.send)
        self.assertTrue(legacy["enabled"])
        self.assertNotIn("worker", legacy)
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertEqual(wire.voice(child, self.f.send), legacy)
        self.assertEqual(len(self.approvals()), 1)

    def test_lost_socket_consent_followed_by_revocation_never_reenables(self):
        child = self.f.invite(self.cfg)
        self.f.place()

        def lose(packet):
            response = self.f.send(packet)
            if packet["action"] == "voice" and packet["data"].get("enabled"):
                raise OSError("lost acknowledgement")
            return response

        lose.studio_origin = self.cfg.origin
        self.assertEqual(self.f.sweep(self.cfg, send=lose), ["idle"])
        self.assertTrue(wire.voice(child, self.f.send)["meet"])
        withdrawn = wire.voice(child, self.f.send, enabled=False)
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertEqual(wire.voice(child, self.f.send), withdrawn)
        self.assertEqual(len(self.approvals()), 1)

    def test_pending_paired_consent_cannot_be_retried_as_worker(self):
        child = self.t._interrupt(before_write=True)
        self.assertEqual(self.f.sweep(self.cfg), ["idle"])
        self.assertFalse(wire.voice(child, self.f.send)["enabled"])
        self.assertFalse(self.approvals())
