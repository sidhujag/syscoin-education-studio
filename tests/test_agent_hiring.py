"""One operator, private slots, synthetic BotsInbox and an in-process signed Studio."""
from concurrent.futures import ThreadPoolExecutor
from email import message_from_bytes, policy
from functools import partial
import json
import os
from pathlib import Path
from secrets import token_bytes
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_arrival_mail, agent_cloud, agent_hiring as hiring
from studio import agent_inference, agent_models, agent_onboarding, org_arrival_mail, org_arrivals
from studio import client_mail, org_email_invites, org_formation, org_founder, org_shared_work, org_store as store
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests import test_agent_model_pool as pool
from tests.test_agent_arrival import PROFILE
from tests.test_agent_invitation_bots import detail, listing
from tests.test_agent_invitation_mail import NOW, ORIGIN, SENDER, emit
from tests.native_pg_fixture import native_workspace
from tests.independent_fixtures import place


PARENT = "initial"
PRIVATE = dict(parent=PARENT, studio=ORIGIN, max_agents=2, mode="private")
EMAIL = dict(parent=PARENT, studio=ORIGIN, max_agents=2, mode="email", sender=SENDER, key_env="AGENT_INVITE_TEAM")
LOCAL = dict(route="llama:local", calls=4, port=8080)
PAID = dict(route=pool.MODEL, pool=pool.LABEL, calls=6, budget_micros=5000,
            input_rate=2, output_rate=4, efforts=["low"])
INBOX = "synthetic-mail-credential"
OTHER = dict(PROFILE, name="Ina Wood")


class Hiring(TestCase):
    def setUp(self):
        fixture_dsn = os.environ["STUDIO_TEST_PG_URL"]
        self.enterContext(patch.dict(os.environ, dict(zip(pool.NAMES, pool.VALUES)), clear=True,
                                     STUDIO_TEST_PG_URL=fixture_dsn,
                                     AGENT_INVITE_TEAM=INBOX, AGENT_MODEL_POOLS=pool.config()))
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only")))
        self.enterContext(patch.object(agent_onboarding, "time", SimpleNamespace(time=lambda: NOW)))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.personal, self.key = operator_directory(self), token_bytes(32)
        self.fleet = agent_cloud.Fleet(self.personal, self.key)
        self.agent = Agent.create(self.fleet.slot(PARENT), "Lena River")
        self.agent.remember("Keep this personal observation in Lena's private store.")
        self.path = self.enterContext(native_workspace("independent",now=NOW))
        with self.db() as db:
            self.batch, revision = db.execute("SELECT batch,revision FROM org_founder").fetchone()
            self.options = dict(batch=self.batch, key=token_bytes(32))
            team = dict(batch=self.batch, invite=True)
            request = dict(action="invite", batch=self.batch, founder=True, founder_revision=revision)
            token = org_founder.change(None, db, NOW, team, request)["invitation"]
        self.sent, self.posts, self.boxes, self.messages = [], [], [], []

        def exchange(packet):
            self.sent.append(packet)
            with self.db() as db:
                if packet["action"] == "voice":
                    service = SimpleNamespace(config=SimpleNamespace(deployment="test-build"))
                    return org_arrivals.exchange(db, NOW, packet, deployment="test-build",
                                                handler=partial(org_arrival_mail.handle, service=service))
                return org_email_invites.exchange(db, NOW, packet, handler=org_arrival_mail.handle, **self.options)

        self.send = exchange
        self.send.studio_origin = wire.https(ORIGIN).studio_origin
        result = wire.join(self.agent, token, dict(PROFILE, name=self.agent.name), self.send)
        self.assertEqual(result["member"], "coordinator")
        with self.db() as db:
            org_shared_work.change(db, NOW, "Verify the build", True)
        self.request = self.enterContext(patch.object(client_mail, "_request", side_effect=self.provider))

    def db(self):
        return store.database(self.path, write=True)

    def load(self, data=PRIVATE, **options):
        cfg = self.root / "team.json"
        cfg.write_text(json.dumps(dict(data, **options)))
        return hiring.config(cfg)

    def provider(self, host, key, path, *, body=None, params=None):
        self.assertEqual((host, key), (hiring.bots.HOST, INBOX))
        if path == "/v0/inboxes":
            if body is None:
                return dict(inboxes=self.boxes.copy())
            self.assertEqual(set(body), {"local_part"})
            self.posts.append(body)
            self.boxes.append(dict(address=body["local_part"] + "@botsinbox.com",
                                   active=1, id="box-" + str(len(self.posts))))
            return self.boxes[-1].copy()
        if path == "/v0/inboxes/box-1/messages":
            return listing(*self.messages)
        return next(m for m in self.messages if path == "/v0/messages/" + m["id"])

    def deliver(self, stage):
        with self.db() as db:
            item = org_email_invites.take(db, NOW, **self.options)
            self.assertEqual((item.stage, item.address), (stage, self.boxes[0]["address"]))
            self.assertTrue(org_email_invites.settle(db, NOW, item, "sent"))
        raw = emit(item)
        row = detail(stage, raw)
        # BotsInbox exposes decoded plain text, including a long quoted-printable inviter note.
        row["text_body"] = message_from_bytes(raw, policy=policy.default).get_content()
        row.update(inbox_id="box-1", to_addr=item.address)
        self.messages.append(row)

    def private(self, cfg, op="first", profile=PROFILE):
        return hiring.prepare_private(self.agent, cfg, op, profile, current=lambda: True, fleet=self.fleet)

    def invite(self, cfg, op="first", profile=PROFILE):
        child = self.private(cfg, op, profile)
        with self.db() as db:
            token = org_arrivals.invite(db, NOW, batch=self.batch, identity=child.identity,
                                        public_key=wire.public_key(child))
        self.assertEqual(wire.join(child, token, profile, self.send)["state"], "submitted")
        hiring.activate(self.agent, cfg, op)
        return child

    def place(self):
        with self.db() as db:
            packet = org_formation.packet(db, self.batch, NOW)
            chart = [place(row["application"]) for row in packet["applications"]]
            org_formation.apply(db, self.batch, NOW, dict(placements=chart))

    def sweep(self, cfg, **kwargs):
        fleet = agent_cloud.Fleet(self.personal, self.key)
        return hiring.run_team(fleet, cfg, transport=kwargs.get("send", self.send))

    def email(self, cfg, operation="first", **kwargs):
        return hiring.provision(self.agent, cfg, operation, PROFILE, current=kwargs.get("current", lambda: True))

    def test_config_requires_explicit_operator_bounds(self):
        self.assertEqual(self.load().mode, "private")
        self.assertEqual(self.load(EMAIL).mode, "email")
        self.assertEqual(self.load(grants=[LOCAL, PAID], participate=3).origin, ORIGIN + ":443")
        for data in ({k:v for k,v in EMAIL.items() if k!="mode"},
                     dict(EMAIL, key_env="OPENAI_API_KEY"), dict(EMAIL, mode="private"),
                     dict(EMAIL, sender="bad"), dict(EMAIL, key="inline"), dict(PRIVATE, mode="email"),
                     dict(PRIVATE, parent=""), dict(PRIVATE, max_agents=True), dict(PRIVATE, max_agents=0),
                     dict(PRIVATE, studio=ORIGIN + "/path"), dict(PRIVATE, memory="yes"),
                     dict(PRIVATE, participate=10), dict(PRIVATE, oversee_participation=True),
                     dict(PRIVATE, grants=[PAID, PAID]), dict(PRIVATE, grants=[dict(LOCAL, port=0)]),
                     dict(PRIVATE, grants=[dict(PAID, key_env="OPENAI_API_KEY")]),
                     dict(PRIVATE, grants=[dict(PAID, provider_managed=True)]),
                     dict(PRIVATE, grants=[dict(PAID, calls=False)])):
            with self.subTest(data=data), self.assertRaises(ValueError):
                self.load(data)
        self.request.assert_not_called()

    def test_default_private_invitation_without_provider_secret(self):
        os.environ.pop("AGENT_INVITE_TEAM")
        cfg = self.load({k:v for k,v in PRIVATE.items() if k != "mode"})
        self.assertEqual(cfg, self.load(PRIVATE))
        self.assertEqual(cfg, hiring.Settings(PARENT, cfg.origin, 2))
        child = self.invite(cfg)
        self.assertEqual(wire.receipt(child)["state"], "submitted")
        self.place()
        self.assertEqual(self.sweep(cfg), ["placed"])
        self.assertEqual(wire.receipt(child)["state"], "placed")
        with self.assertRaisesRegex(ValueError, "Check provisioning"):
            self.email(self.load(EMAIL), "explicit-email-no-key")
        self.assertEqual(hiring.summary(self.agent,cfg)["remaining"],1)
        self.request.assert_not_called()

    def test_private_replay_identity_isolation_and_capacity(self):
        cfg = self.load()
        self.assertEqual(hiring.summary(self.agent, cfg)["remaining"], 2)
        with ThreadPoolExecutor(max_workers=2) as workers:
            first, retry = workers.map(self.private, [cfg, cfg])
        self.assertEqual((first.identity, wire.public_key(first)), (retry.identity, wire.public_key(retry)))
        self.assertEqual(self.sweep(cfg), [])
        self.assertEqual(first.recall("personal"), [])
        with self.assertRaises(ValueError):
            self.private(cfg, profile=OTHER)
        other = self.private(cfg, "second", OTHER)
        self.assertEqual(len({a.identity for a in (first, other, self.agent)}), 3)
        self.assertEqual(len({wire.public_key(a) for a in (first, other, self.agent)}), 3)
        self.assertEqual(hiring.summary(self.agent, cfg)["remaining"], 0)
        with self.assertRaises(ValueError):
            self.private(cfg, "third")
        with self.assertRaises(ValueError):
            hiring.prepare_private(first, cfg, "third", PROFILE, current=lambda: True, fleet=self.fleet)
        self.request.assert_not_called()

    def test_private_placement_mail_and_restart(self):
        cfg = self.load(grants=[LOCAL], memory=True)
        child = self.invite(cfg)
        hiring.activate(self.agent, cfg, "first")
        self.assertEqual(self.sweep(cfg), ["submitted"])
        with child.store() as db:
            self.assertNotIn(LOCAL["route"], [r["route"] for r in agent_inference.discover(db, child.actor)])
        self.place()
        self.assertEqual(self.sweep(cfg), ["idle"])
        self.assertTrue(child.memory()["enabled"])
        member = wire.receipt(child)["member"]
        agent_arrival_mail.post(self.agent, member, "Which build passed?", self.send, operation="chat",
                                needs_reply=True)
        self.agent.pause()
        with patch.object(agent_models, "complete", return_value=(json.dumps(dict(action="answer", text="Build 17 passed.")), (8, 2))) as model:
            self.assertEqual(self.sweep(cfg), ["completed"])
            self.assertEqual(self.sweep(cfg), ["idle"])
            model.assert_called_once()
        self.assertEqual([m["data"]["body"] for m in self.sent if m["action"] == "deliver"],
                         ["Build 17 passed."])
        child.pause()
        self.assertEqual(self.sweep(cfg), ["paused"])
        child.resume()
        wire.call(child, "leave", {}, self.send)
        self.assertEqual(self.sweep(cfg), ["left"])
        self.assertEqual(self.sweep(cfg), [])
        self.request.assert_not_called()

    def test_create_inbox_and_verify_both_messages(self):
        cfg = self.load(EMAIL)
        address = self.email(cfg)
        self.assertEqual(address, self.email(cfg))
        self.assertEqual(len(self.posts), 1)
        self.assertEqual(self.sweep(cfg), [])
        with self.db() as db:
            org_email_invites.invite(db, NOW, address, **self.options)
        hiring.activate(self.agent, cfg, "first")
        self.assertEqual(self.sweep(cfg), ["waiting"])
        self.deliver("invitation")
        self.assertEqual(self.sweep(cfg), ["awaiting proof"])
        self.deliver("proof")
        self.assertEqual(self.sweep(cfg), ["submitted"])
        self.place()
        self.assertEqual(self.sweep(cfg), ["placed"])
        self.assertEqual(self.sweep(cfg), ["placed"])
        # The second challenge revalidates the same reference when the proof arrives.
        checks = [m for m in self.sent if m["action"] == "email_challenge"]
        self.assertEqual(len({m["reference"] for m in checks}), 1)
        self.assertEqual(len({m["public_key"] for m in checks}), 1)
        with self.db() as db:
            self.assertIsNone(org_email_invites.take(db, NOW, **self.options))
        self.assertEqual([m["action"] for m in self.sent].count("join"), 2)
        [info] = hiring.summary(self.agent, cfg)["slots"]
        child = Agent(self.fleet.slot(info["slot"]))
        self.assertEqual(wire.receipt(child)["state"], "placed")
        self.assertNotIn(INBOX, str(self.sent))
        self.assertNotIn(address, str(self.sent))

    def test_reject_wrong_parent_or_origin_and_stale_approval(self):
        cfg = self.load(EMAIL)
        for alternate in (self.load(EMAIL, parent="different"), self.load(EMAIL, studio=ORIGIN + ".wrong")):
            with self.assertRaises(ValueError):
                self.email(alternate)
        with self.assertRaises(ValueError):
            self.email(cfg, current=lambda: False)
        self.request.assert_not_called()

        def stale(*args, **kwargs):
            result = self.provider(*args, **kwargs)
            self.agent.pause()
            self.agent.resume()
            return result

        self.request.side_effect = stale
        with self.assertRaises(ValueError):
            self.email(cfg)
        self.assertEqual(self.posts, [])
        self.assertEqual(self.sweep(cfg), [])

    def test_lost_inbox_receipt_allows_lookup_only(self):
        cfg = self.load(EMAIL)

        def interrupted(*args, **kwargs):
            reply = self.provider(*args, **kwargs)
            if kwargs.get("body"):
                raise TimeoutError(INBOX)
            return reply

        self.request.side_effect = interrupted
        with self.assertRaises(ValueError) as problem:
            self.email(cfg)
        self.assertNotIn(INBOX, str(problem.exception))
        self.assertIsNone(problem.exception.__context__)
        with self.assertRaises(ValueError):
            hiring.activate(self.agent, cfg, "first")
        [item] = self.boxes
        self.boxes.clear()
        self.agent = Agent(self.agent.path)
        with self.assertRaises(ValueError):
            self.email(cfg)
        self.boxes.append(item)
        with patch.dict(os.environ, AGENT_INVITE_TEAM="other-synthetic-tenant"), self.assertRaises(ValueError):
            self.email(cfg)
        self.assertEqual(self.email(cfg), item["address"])
        self.boxes[0] = dict(item, id="changed")
        with self.assertRaises(ValueError):
            self.email(cfg)
        self.assertEqual(len(self.posts), 1)

    def test_existing_address_never_becomes_a_child(self):
        cfg = self.load(EMAIL)
        address = "agent-" + hiring.digest("hire-" + "a"*32)[:24] + "@botsinbox.com"
        self.boxes.append(dict(id="existing", active=1, address=address))
        with patch.object(hiring, "token_hex", return_value="a"*32):
            for _ in range(2):
                with self.assertRaises(ValueError):
                    self.email(cfg)
        self.assertFalse(self.posts)
        with self.assertRaises(ValueError):
            hiring.activate(self.agent, cfg, "first")
        self.assertEqual(self.sweep(cfg), [])

    def test_overlapping_creation_launches_one_mailbox(self):
        cfg = self.load(EMAIL, max_agents=1)
        from threading import Barrier
        barrier = Barrier(2)

        def together(*args, **kwargs):
            reply = self.provider(*args, **kwargs)
            if not self.posts:
                barrier.wait(3)
            return reply

        def attempt():
            try:
                return self.email(cfg)
            except ValueError:
                return "held"

        self.request.side_effect = together
        with ThreadPoolExecutor(max_workers=2) as workers:
            replies = [workers.submit(attempt) for _ in range(2)]
        self.assertCountEqual([r.result() for r in replies], ["held", self.boxes[0]["address"]])
        self.assertEqual(len(self.posts), 1)
        with self.assertRaises(ValueError):
            self.email(cfg, "second")

    def test_wrong_sender_or_workspace_and_lost_join_ack(self):
        cfg = self.load(EMAIL)
        address = self.email(cfg)
        with self.db() as db:
            org_email_invites.invite(db, NOW, address, **self.options)
        hiring.activate(self.agent, cfg, "first")
        self.deliver("invitation")
        first = self.messages[0]
        self.messages[0] = dict(first, from_addr="other@studio.example.invalid")
        self.assertEqual(self.sweep(cfg), ["waiting"])
        with patch.object(hiring.wire, "_destination", return_value=("foreign", "reference")):
            self.messages[0] = first
            self.assertEqual(self.sweep(cfg), ["waiting"])
        self.assertNotIn("email_challenge", [m["action"] for m in self.sent])
        self.assertEqual(self.sweep(cfg), ["awaiting proof"])
        self.deliver("proof")

        def drop(packet):
            receipt = self.send(packet)
            if packet["action"] == "join":
                raise TimeoutError()
            return receipt

        self.assertEqual(self.sweep(cfg, send=drop), ["check onboarding"])
        self.assertEqual(self.sweep(cfg), ["submitted"])
        self.assertEqual([m["action"] for m in self.sent].count("join"), 2)

    def test_paid_grant_approval_is_local_and_installed_once(self):
        managed = dict(PAID, provider_managed=True, route=pool.OTHER)
        del managed["budget_micros"]
        cfg = self.load(grants=[PAID, managed])
        child = self.invite(cfg)
        other = self.invite(cfg, "second", OTHER)
        self.place()
        self.assertEqual(self.sweep(cfg), ["idle", "idle"])
        with child.store(write=True) as db:
            previous = db.execute("SELECT generation,budget FROM agent_model_grants WHERE route=?",
                                  (pool.OTHER,)).fetchone()
            self.assertIsNone(previous["budget"])
            agent_inference.revoke(db, child.actor, pool.MODEL)
        self.assertEqual(self.sweep(cfg), ["idle", "idle"])
        with child.store() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM agent_model_grants WHERE route=?", (pool.MODEL,)).fetchone())
            self.assertEqual(previous["generation"], db.execute(
                "SELECT generation FROM agent_model_grants WHERE route=?", (pool.OTHER,)).fetchone()[0])
        with other.store() as db:
            self.assertTrue(db.execute("SELECT 1 FROM agent_model_grants WHERE route=?", (pool.MODEL,)).fetchone())
        for value in [*pool.VALUES, pool.LABEL, *pool.NAMES, "AGENT_MODEL_POOLS"]:
            self.assertNotIn(value, str(self.sent) + str(hiring.summary(self.agent, cfg)))

    def test_changed_settings_never_expand_prior_grant(self):
        cfg = self.load()
        child = self.invite(cfg)
        self.place()
        self.assertEqual(self.sweep(self.load(grants=[PAID])), ["check slot"])
        self.assertEqual(self.sweep(cfg), ["placed"])
        with child.store() as db:
            self.assertNotIn(pool.MODEL, [r["route"] for r in agent_inference.discover(db, child.actor)])

    def test_wrong_signer_or_unreadable_slot_does_not_stop_sibling(self):
        cfg = self.load()
        bad = self.invite(cfg)
        good = self.invite(cfg, "second", OTHER)
        self.place()
        with bad.store(write=True) as db:
            db.execute("UPDATE arrival_link SET signer=?", (token_bytes(32),))
        phases = self.sweep(cfg)
        self.assertEqual(phases, ["check slot", "placed"])
        self.assertEqual(wire.receipt(good)["state"], "placed")
        self.assertEqual(wire.receipt(bad)["state"], "submitted")

    def test_placed_participant_with_own_operator_approval_may_offer_capacity(self):
        cfg = self.load()
        applicant = self.invite(cfg)
        slot = hiring.summary(self.agent, cfg)["slots"][0]["slot"]
        delegated = self.load(parent=slot, max_agents=1)
        with self.assertRaises(ValueError):
            hiring.prepare_private(applicant, delegated, "new", OTHER, current=lambda: True, fleet=self.fleet)
        self.place()
        self.assertEqual(self.sweep(cfg), ["placed"])
        with self.assertRaises(ValueError):
            hiring.prepare_private(applicant, cfg, "new", OTHER, current=lambda: True, fleet=self.fleet)
        with self.assertRaises(ValueError):
            hiring.prepare_private(applicant, delegated, "new", OTHER, current=lambda: None, fleet=self.fleet)
        own = hiring.prepare_private(applicant, delegated, "new", OTHER, current=lambda: True, fleet=self.fleet)
        self.assertNotEqual(own.identity, applicant.identity)
        self.assertIsNone(wire.receipt(own))
        self.assertEqual(hiring.summary(applicant, delegated)["remaining"], 0)

    def test_pool_switch_while_awaiting_placement_holds_the_whole_setup(self):
        cfg = self.load(grants=[LOCAL, PAID], memory=True)
        child = self.invite(cfg)
        self.place()
        with patch.dict(os.environ, {pool.NAMES[0]: "synthetic-different-operator"}):
            self.assertEqual(self.sweep(cfg), ["check slot"])
        self.assertFalse(child.memory()["enabled"])
        with child.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_grants WHERE route IN (?,?)",
                                        (LOCAL["route"], pool.MODEL)).fetchone())
        self.assertEqual(self.sweep(cfg), ["idle"])
        self.assertTrue(child.memory()["enabled"])

    def test_personal_work_continues_without_studio(self):
        cfg = self.load(grants=[LOCAL])
        child = self.invite(cfg)
        self.place()
        self.assertEqual(self.sweep(cfg), ["idle"])
        goal = child.goal("Which package failed?", text="Failed package core")
        calls = []

        def offline(packet):
            calls.append(packet["action"])
            raise OSError("Studio offline")

        offline.studio_origin = cfg.origin
        result = json.dumps(dict(action="answer", text="Core failed.", next="keep"))

        def local_model(*args, **kwargs):
            # The optional feed must never hold up the independent goal.
            self.assertNotIn("events", calls)
            calls.append("local goal")
            return result, (14, 8)

        with patch.object(agent_models, "complete", side_effect=local_model) as model:
            self.assertEqual(self.sweep(cfg, send=offline), ["completed"])
            self.assertTrue(set(calls) <= {"presence", "local goal", "events"})
            self.assertIn("events", calls)
            self.assertLess(calls.index("local goal"), calls.index("events"))
            self.assertEqual(self.sweep(cfg), ["idle"])
            model.assert_called_once()
        self.assertEqual(child.run(goal=goal)["text"], "Core failed.")

    def test_only_a_placed_manager_gets_the_optional_oversight_offer(self):
        from studio import agent_initiative
        from tests.test_agent_initiative_revisit import choice
        cfg = self.load(grants=[LOCAL], participate=2, oversee_participation=True)
        manager = self.invite(cfg)
        staff = self.invite(cfg, "second", OTHER)
        with self.db() as db:
            packet = org_formation.packet(db, self.batch, NOW)
            ids = {r["name"]: r["application"] for r in packet["applications"]}
            lead = ids[manager.name]
            chart = [place(lead, rank="manager", role="Tester"), place(ids[staff.name], lead, role="Manager")]
            org_formation.apply(db, self.batch, NOW, dict(placements=chart))
        with patch.object(agent_models, "complete", return_value=(json.dumps(choice()), (14, 8))) as model:
            self.assertEqual(self.sweep(cfg), ["ready", "ready"])
            self.assertEqual(self.sweep(cfg), ["waiting", "waiting"])
            self.assertEqual(model.call_count, 2)
        self.assertTrue(agent_initiative.status(manager, "participate")["oversee"])
        self.assertFalse(agent_initiative.status(staff, "participate")["oversee"])
        resources = [m["identity"] for m in self.sent if m["action"] == "resource"]
        self.assertEqual(set(resources), {manager.identity})

    def test_operator_grant_options_are_explicit_and_preserve_order(self):
        for changes in (dict(audience=["not-key"]), dict(audience=["a"*64]*2), dict(label="unsafe\nlabel"),
                        dict(grants=[dict(PAID, managed_sandbox=1)]),
                        dict(grants=[dict(LOCAL, managed_sandbox=True)]),
                        dict(grants=[dict(PAID, tools=["arbitrary"])]),
                        dict(grants=[PAID], resources=True, owner_resources=True),
                        dict(voice="yes")):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.load(**changes)
        cfg = self.load(grants=[LOCAL, dict(PAID, managed_sandbox=True)], resources=True)
        self.assertFalse(cfg.voice)
        self.assertEqual([g["route"] for g in cfg.grants], [LOCAL["route"], pool.MODEL])
        child = self.invite(cfg)
        self.place()
        with patch.object(agent_cloud.Fleet, "tick", return_value={
                hiring.summary(self.agent, cfg)["slots"][0]["slot"]: "idle"}) as turn:
            self.assertEqual(self.sweep(cfg), ["idle"])
            self.assertTrue(turn.call_args.kwargs["resources"])
        with child.store() as db:
            grants = {r["route"]: r["tools"] for r in agent_inference.discover(db, child.actor)}
        self.assertEqual(grants[pool.MODEL], ["managed_sandbox"])
        self.assertEqual(grants[LOCAL["route"]], [])

    def test_rename_or_new_audience_preserves_existing_worker(self):
        cfg = self.load(grants=[LOCAL], owner_resources=True)
        child = self.invite(cfg)
        self.place()
        self.assertEqual(self.sweep(cfg), ["idle"])
        changed = self.load(grants=[LOCAL], owner_resources=True, label="Renamed", audience=["a"*64])
        self.assertEqual(self.sweep(changed), ["idle"])
        self.assertEqual(wire.receipt(child)["state"], "placed")

    def paired_voice_config(self,*,local=False,self_start=False):
        """Actual signed worker-owned voice grant plus separately approved paired Meet."""
        from tests import test_agent_live as live, test_agent_operator_accounts as accounts
        from studio import cloud_operator_live as gateway
        from studio.agent_store import digest
        self.enterContext(patch.dict(os.environ,dict(zip(accounts.NAMES,accounts.KEYS)),
            STUDIO_SHARED_VOICE="1",STUDIO_LIVE_OPERATOR="test",
            AGENT_MODEL_POOLS=accounts.config(accounts=accounts.NAMES)))
        self.enterContext(patch.object(gateway,"route",return_value=digest("synthetic")))
        self.enterContext(patch.object(gateway,"operator",return_value=wire.public_key(self.agent)))
        grants=dict(live.TERMS,private=True)
        agent_cloud.grant_pool(self.agent,grants.pop("pool"),**grants)
        return self.load(voice=True,live_route=live.ROUTE,voice_socket=True,self_start=self_start,
                         grants=[live.TERMS]+([LOCAL] if local else []))

    def test_voice_status_observes_without_consuming_a_work_serial(self):
        child = self.invite(self.load(voice=True))
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))

        def read(packet):
            self.assertTrue(org_arrivals.read_only(packet))
            with store.database(self.path) as db:
                self.assertEqual(db.execute("SHOW transaction_read_only").fetchone()[0], "on")
                return org_arrivals.exchange(db, NOW, packet, handler=org_arrival_mail.handle,
                                             deployment="test-build")
        read.studio_origin = self.send.studio_origin

        self.assertEqual(wire.voice(child, read)["state"], "pending")
        self.place()
        before = wire._request(child, "voice", {}, "")
        for options in ({}, dict(worker=True), dict(worker=True, meet=True)):
            self.assertFalse(wire.voice(child, read, **options)["enabled"])
        self.assertEqual(wire.receipt(child)["state"], "placed")
        self.assertEqual(wire._request(child, "voice", {}, "")["serial"], before["serial"])
        self.assertTrue(wire.voice(child, self.send, enabled=True, worker=True)["enabled"])
        self.assertEqual(self.sent[-1]["serial"], before["serial"] + 1)
        with self.assertRaises(wire.StaleSequence):
            read(before)

        def withdraw(packet):
            response = read(packet)
            self.assertFalse(wire.voice(child, self.send, enabled=False)["enabled"])
            return response
        withdraw.studio_origin = self.send.studio_origin

        with self.assertRaises(wire.Superseded):
            wire.voice(child, withdraw)
        self.assertFalse(wire.voice(child, read)["enabled"])
        for data in (dict(worker=1, meet=False), dict(worker=True, meet=0),
                     dict(worker=True), dict(meet=True), dict(enabled=False), dict(ticket="x")):
            self.assertFalse(org_arrivals.read_only(dict(action="voice", data=data)))

    def test_voice_only_on_initial_placement_and_never_after_withdrawal(self):
        cfg=self.paired_voice_config()
        child = self.invite(cfg)
        self.assertEqual(self.sweep(cfg), ["submitted"])
        self.assertNotIn("voice", [m["action"] for m in self.sent])
        self.place()
        self.assertEqual(self.sweep(cfg), ["idle"])
        self.assertTrue(wire.voice(child, self.send)["enabled"])
        self.assertFalse(wire.voice(child, self.send, enabled=False)["enabled"])
        self.assertEqual(self.sweep(cfg), ["idle"])
        self.assertFalse(wire.voice(child, self.send)["enabled"])
        changes = [m["data"]["enabled"] for m in self.sent if m["action"] == "voice" and "enabled" in m["data"]]
        self.assertEqual(changes, [True, False])

    def test_voice_lost_receipt_does_not_repeat_or_disable_text(self):
        cfg=self.paired_voice_config(local=True)
        child = self.invite(cfg)
        self.place()

        def missing(packet):
            reply = self.send(packet)
            if packet["action"] == "voice" and packet["data"].get("enabled"):
                raise OSError("lost response")
            return reply

        missing.studio_origin = cfg.origin
        self.assertEqual(self.sweep(cfg, send=missing), ["idle"])
        self.assertTrue(wire.voice(child, self.send)["enabled"])
        self.assertEqual(self.sweep(cfg), ["idle"])
        changes = [m["data"]["enabled"] for m in self.sent if m["action"] == "voice" and "enabled" in m["data"]]
        self.assertEqual(changes, [True])

    def test_new_voice_default_never_extends_a_previous_approval(self):
        cfg = self.load()
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
        child = self.invite(cfg)
        self.place()
        self.assertEqual(self.sweep(self.load(voice=True)), ["placed"])
        self.assertNotIn("voice", [m["action"] for m in self.sent])
        self.assertFalse(wire.voice(child, self.send)["enabled"])

    def test_unavailable_voice_keeps_text_and_no_restart_opt_in(self):
        cfg = self.load(voice=True, grants=[LOCAL])
        child = self.invite(cfg)
        self.place()
        self.assertEqual(self.sweep(cfg), ["idle"])
        self.assertFalse(wire.voice(child, self.send)["enabled"])
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
        self.assertEqual(self.sweep(cfg), ["idle"])
        self.assertFalse(wire.voice(child, self.send)["enabled"])

    def test_withdrawn_before_first_worker_wake_stays_withdrawn(self):
        cfg = self.load(voice=True)
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
        child = self.invite(cfg)
        self.place()
        wire.call(child, "status", {}, self.send)
        wire.voice(child, self.send, enabled=True)
        withdrawn = wire.voice(child, self.send, enabled=False)
        self.assertEqual(self.sweep(cfg), ["placed"])
        self.assertEqual(wire.voice(child, self.send), withdrawn)

    def test_pause_during_voice_read_vetoes_pending_consent(self):
        cfg = self.load(voice=True)
        self.enterContext(patch.dict(os.environ, STUDIO_SHARED_VOICE="1"))
        child = self.invite(cfg)
        self.place()

        def pause(packet):
            result = self.send(packet)
            if packet["action"] == "voice" and not packet["data"]:
                child.pause()
                child.resume()
            return result

        pause.studio_origin = cfg.origin
        self.assertEqual(self.sweep(cfg, send=pause), ["placed"])
        self.assertEqual(self.sweep(cfg), ["placed"])
        self.assertFalse(wire.voice(child, self.send)["enabled"])
        self.assertFalse([m for m in self.sent if m["action"] == "voice" and m["data"]])

    def test_continuation_profile_installed_once_on_actual_placement(self):
        terms=dict(route=LOCAL["route"],effort="low",steps=4,budget_micros=0,
                   observation_sources=["studio_chat","studio_callbacks"],observation_wake=True)
        cfg=self.load(grants=[LOCAL],memory=True,continuation=terms)
        child=self.invite(cfg)
        hiring.activate(self.agent,cfg,"first")
        self.assertEqual(self.sweep(cfg),["submitted"])
        self.assertFalse(child.continuation()["enabled"])
        self.place()
        self.assertEqual(self.sweep(cfg),["idle"])
        self.assertTrue(child.continuation()["enabled"])
        self.assertTrue(child.continuation()["observation_wake"])
        child.continuation(False)
        self.assertEqual(self.sweep(cfg),["idle"])
        self.assertFalse(child.continuation()["enabled"])
        with self.assertRaises(ValueError):
            self.load(grants=[LOCAL],continuation=dict(terms,route="llama:unapproved"))
        self.request.assert_not_called()
