"""A signed request for attention never grants the sender a model allowance."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext, redirect_stdout
from io import StringIO
from threading import Barrier
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival, agent_arrival_mail as mail, agent_chat, agent_cloud
from studio import agent_cli, agent_hiring, agent_inference as ai, agent_models, cloud_usage
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_inference as personal, test_agent_worker_mail as worker
from tests import test_agent_operator_accounts as accounts, test_agent_push as push
from tests.native_work_fixture import NativeMemoryFixture, actual_functions


ROUTE = "openai:test-chat"
RESULT = "Checked.", cloud_usage.Usage((32, 11), {}, cost_micros=10)


class SignedMail(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self, worker.IndependentMail())
        f.place()
        self.send = f.p.exchange
        agent_arrival.call(f.a, "status", {}, self.send)
        self.model = self.enterContext(patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=RESULT))
        self.grant(value="synthetic-offline-mail-key")
        f.a.prefer(ROUTE)

    def grant(self, **settings):
        agent_cloud.grant_model(self.f.a, "mail-fixture", ROUTE, **(dict(
            calls=2, input_rate=5, output_rate=5, private=True, budget_micros=10000) | settings))

    def reopen(self):
        f = self.f
        f.activity.drain()
        f.fleet = agent_cloud.Fleet(f.fleet.directory, f.fleet._key)
        f.a = Agent(f.fleet.slot("agent"))

    def group(self):
        sender = agent_chat.Client(self.f.p.agent, self.send)
        receiver = agent_chat.Client(self.f.a, self.send)
        contact = next(c for c in sender.contacts()["items"] if c["id"] == self.f.member)
        room = sender.create("Review", operation="room")["group_id"]
        sender.invite(sender.get(room), contact, operation="invite")
        receiver.accept(receiver.invitations()["items"][0], operation="join")
        return sender, room

    def ask(self, number):
        return mail.post(self.f.p.agent, self.f.member, f"Check release {number}?", self.send,
                         operation=f"ask-{number}", needs_reply=True)["result"]["event"]

    def operator_grant(self, *limits):
        with patch.object(agent_cloud, "deployment", return_value=nullcontext(self.f.fleet)), redirect_stdout(StringIO()):
            self.assertEqual(agent_cli.main(Agent, [
                "--cloud", "agent", "grant-model", ROUTE, "--private", "--label", "mail-fixture",
                "--calls", "2", "--budget-micros", "10000", "--input-rate", "5", "--output-rate", "5",
                *limits]), 0)

    def test_one_call_grant_can_answer_a_manager_once(self):
        self.grant(calls=1)
        event = self.ask(1)
        request, = mail.poll(self.f.a, self.send)["result"]["messages"]
        with self.f.p.db() as db:
            manager, = db.execute("SELECT parent_id FROM org_members WHERE id=%s", (self.f.member,)).fetchone()
        self.assertEqual((request["id"], request["sender"]), (event, manager))
        self.assertEqual(self.f.wake(), "completed")
        self.reopen()
        self.f.owner()
        self.assertEqual(self.f.wake(), "held")
        self.model.assert_called_once()
        self.assertEqual([(r["peer_reply"], r["cost"]) for r in self.f.runs()], [(1, 10)])

    def test_ordinary_explicit_dm_and_automatic_group_share_the_grant(self):
        self.operator_grant()
        self.ask(1)
        self.assertEqual(mail.run_one(self.f.a, self.send, route=ROUTE)["state"], "delivered")
        sender, room = self.group()
        sender.post(sender.get(room), "Review the figures.", mentions=[self.f.member], operation="review")
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual(self.f.wake(), "idle")
        self.assertEqual([(r["peer_reply"], r["cost"]) for r in self.f.runs()], [(1, 10), (1, 10)])

    def test_mentions_explicitly_off_plain_and_decide_with_manual_read(self):
        self.grant(peer_calls=0)
        sender, room = self.group()
        for number, decide in enumerate((False, True)):
            event = sender.post(sender.get(room), f"Weekly update {number}.", mentions=[self.f.member],
                                operation=f"post-{number}")["event_id"]
            self.assertEqual(self.f.wake(decide=decide), "held")
            self.reopen()
            msg, = mail.poll(self.f.a, self.send)["result"]["messages"]
            self.assertEqual((msg["id"], msg["can_acknowledge"]), (event, True))
            self.assertEqual(mail.deliver(self.f.a, event, "", self.send, source=msg["source"])["result"]["state"], "read")
        self.model.assert_not_called()
        self.f.owner()
        self.assertEqual(self.f.wake(), "completed")
        self.model.assert_called_once()

    def test_explicit_zero_then_positive_limit_reserves_last_call(self):
        self.operator_grant("--peer-calls", "0")
        self.ask(1)
        self.ask(2)
        self.assertEqual(self.f.wake(mail_tools=True), "held")
        refused = mail.run_one(self.f.a, self.send, route=ROUTE)
        self.assertEqual(refused["state"], "held")
        self.assertIn("off", refused["reason"])
        def status():
            return next(g["peer_replies"] for g in self.f.a.inspect()["models"] if g["route"] == ROUTE)
        self.assertEqual(status(), refused["reason"])
        self.model.assert_not_called()
        self.operator_grant("--peer-calls", "2", "--peer-budget-micros", "4000")
        self.assertIn("approved", status())
        self.assertEqual(self.f.wake(), "completed")
        self.reopen()
        self.assertEqual(self.f.wake(), "held")
        self.assertIn("reserved", status())
        self.f.owner()
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual([(r["peer_reply"], r["cost"]) for r in self.f.runs()], [(1, 10), (0, 10)])

    def test_owner_group_message_keeps_its_existing_permission(self):
        self.f.group_question()
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual([r["peer_reply"] for r in self.f.runs()], [0])

    def test_group_read_decision_and_dm_share_one_allowance_across_restart(self):
        self.grant(peer_calls=0)
        sender, room = self.group()
        event = sender.post(sender.get(room), "New totals available.", mentions=[self.f.member],
                            operation="notes")["event_id"]
        self.assertEqual(self.f.wake(), "held")
        self.model.assert_not_called()
        self.grant(peer_calls=1)
        self.model.return_value = agent_models.NativeTurn("", dict(
            id="read", name="listen", arguments={})), (12, 5)
        self.assertEqual(self.f.wake(decide=True), "completed")
        self.assertIn("listen", actual_functions(self.model.call_args.kwargs))
        delivered, = [p["data"] for p in self.f.p.sent if p["action"] == "deliver"]
        self.assertEqual((delivered["event"], delivered["body"]), (event, ""))
        self.assertEqual(mail.poll(self.f.a, self.send)["result"]["messages"], [])
        self.reopen()
        self.ask(1)
        self.assertEqual(self.f.wake(), "held")
        self.model.assert_called_once()
        self.f.owner()
        self.model.return_value = RESULT
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual(self.model.call_count, 2)

    def test_completed_peer_answer_can_recover_delivery_after_last_peer_slot(self):
        self.grant(peer_calls=1)
        self.ask(1)
        def lost(packet):
            if packet["action"] == "deliver":
                raise OSError("offline before delivery")
            return self.send(packet)
        self.assertEqual(self.f.wake(send=lost), "check slot")
        self.reopen()
        self.assertEqual(self.f.wake(), "completed")
        self.assertEqual(self.f.wake(), "idle")
        self.model.assert_called_once()


class PushedMail(TestCase):
    def test_signed_push_and_poll_obey_the_same_operator_choice(self):
        fixture = setup_fixture(self, push.Push())
        host = fixture.f
        child = host.invite(host.load())
        host.place()
        agent_arrival.call(child, "status", {}, host.send)
        terms = dict(calls=2, input_rate=5, output_rate=5, private=True, budget_micros=10000)
        agent_cloud.grant_model(fixture.agent, "mail", ROUTE, value="synthetic-push-key", peer_calls=0, **terms)
        fixture.agent.prefer(ROUTE)
        peer = fixture.connect("inbox")
        mail.post(child, "coordinator", "Which build?", host.send, operation="request", needs_reply=True)
        fixture.push(peer, fixture.frame(peer, 1))
        bundle = fixture.take()
        self.assertTrue(bundle.current())
        with patch.object(agent_models, "complete", return_value=RESULT) as model:
            self.assertEqual(mail.idle(fixture.agent, host.send, pushed=bundle), "held")
            model.assert_not_called()
            agent_cloud.grant_model(fixture.agent, "mail", ROUTE, peer_calls=1, **terms)
            self.assertEqual(mail.idle(fixture.agent, host.send), "completed")
            model.assert_called_once()


class Accounting(TestCase):
    def setUp(self):
        self.f = setup_fixture(self, personal.Personal())
        self.model = self.enterContext(patch.object(agent_models, "complete", return_value=RESULT))

    def grant(self, route=ROUTE, **changes):
        self.f.authorize(route, **(dict(private=True, calls=4, peer_calls=1,
                                       input_rate=5, output_rate=5, budget_micros=10000) | changes))

    def invoke(self, request, route=ROUTE, peer=True, now=10):
        return self.f.invoke(request, route=route, context="private", peer_reply=peer, now=now)

    def test_shared_payer_across_grants_reapproval_and_expiry(self):
        self.grant()
        other = "openai:second"
        self.grant(other)
        first = self.invoke("one")
        self.assertEqual(first["state"], "completed")
        self.grant()
        self.assertEqual(self.invoke("one"), first)
        self.assertEqual(self.invoke("two", other)["state"], "held")
        self.assertEqual(self.invoke("owner", peer=False)["state"], "completed")
        self.assertEqual(self.invoke("two", other, now=86410)["state"], "completed")
        self.assertEqual(self.model.call_count, 3)

    def test_provider_managed_respects_optional_limits_without_a_local_ceiling(self):
        terms = dict(calls=None, budget_micros=None, provider_managed=True)
        self.grant(**terms, peer_calls=0)
        self.assertEqual(self.invoke("one")["state"], "held")
        self.grant(**terms, peer_calls=1)
        self.assertEqual(self.invoke("one")["state"], "completed")
        self.assertEqual(self.invoke("two")["state"], "held")
        self.assertEqual(self.invoke("owner", peer=False)["state"], "completed")

    def test_restore_requires_new_approval_and_preserves_paid_peer_usage(self):
        self.grant()
        self.assertEqual(self.invoke("first")["state"], "completed")
        history = ai.export_state(self.f.db, "alice")
        self.f.db = self.f.open("restored")
        ai.restore_state(self.f.db, "alice", history)
        self.f.db.commit()
        self.assertEqual(self.invoke("second")["state"], "held")
        self.grant()
        self.assertEqual(self.invoke("second")["state"], "held")
        self.assertEqual(self.invoke("owner", peer=False)["state"], "completed")
        self.assertEqual(self.model.call_count, 2)

    def test_automatic_alternative_cannot_expand_the_peer_grant(self):
        self.grant(input_rate=100, output_rate=100, peer_budget_micros=20)
        ai.prefer(self.f.db, "alice", objective="build", route=ROUTE, now=2)
        other = "openai:alternative"
        for terms in (dict(peer_calls=None), dict(peer_calls=0), dict(peer_calls=2, peer_budget_micros=20),
                      dict(peer_budget_micros=40)):
            self.grant(other, **terms)
            self.assertEqual(self.invoke("first", route="")["state"], "held")
            self.model.assert_not_called()
        self.grant(other, peer_budget_micros=20)
        reply = self.invoke("first", route="")
        self.assertEqual((reply["state"], reply["route"]), ("completed", other))
        self.model.assert_called_once()

    def test_ordinary_route_cannot_use_a_cheaper_route_with_replies_disabled(self):
        self.grant(input_rate=100, output_rate=100, budget_micros=20, peer_calls=None)
        ai.prefer(self.f.db, "alice", objective="build", route=ROUTE, now=2)
        other = "openai:alternative"
        self.grant(other, budget_micros=20, peer_calls=0)
        self.assertEqual(self.invoke("first", route="")["state"], "held")
        self.model.assert_not_called()
        self.grant(other, budget_micros=20, peer_calls=None)
        reply = self.invoke("first", route="")
        self.assertEqual((reply["state"], reply["route"]), ("completed", other))
        self.model.assert_called_once()

    def test_single_call_grant_cannot_be_spent_by_a_peer(self):
        self.grant(calls=1, peer_budget_micros=2000)
        self.assertEqual(self.invoke("peer")["state"], "held")
        self.assertEqual(self.invoke("owner", peer=False)["state"], "completed")
        self.model.assert_called_once()

    def test_finite_budget_preserves_owner_share_against_an_expensive_peer(self):
        self.grant(calls=2, budget_micros=20, input_rate=8, output_rate=8)
        self.assertEqual(self.invoke("one")["state"], "held")
        self.model.assert_not_called()
        self.assertEqual(self.invoke("owner", peer=False)["state"], "completed")

    def test_explicit_peer_budget_compares_remaining_micros_with_reservation(self):
        self.grant(peer_calls=3, peer_budget_micros=20, input_rate=8, output_rate=8)
        self.assertEqual(self.invoke("one")["state"], "completed")
        self.assertEqual(self.invoke("two")["state"], "held")
        self.assertEqual(self.invoke("owner", peer=False)["state"], "completed")

    def legacy_slot(self):
        self.grant(peer_calls=0)
        db = self.f.db
        db.execute("ALTER TABLE agent_model_runs DROP COLUMN peer_reply")
        db.execute("ALTER TABLE agent_model_grants DROP COLUMN peer_calls")
        db.execute("ALTER TABLE agent_model_grants DROP COLUMN peer_budget")
        return db

    def test_old_slots_keep_their_existing_grant_and_regrant_keeps_history(self):
        db = self.legacy_slot()
        self.assertEqual(self.invoke("peer")["state"], "completed")
        self.assertEqual(self.invoke("owner", peer=False)["state"], "completed")
        self.grant()
        self.assertEqual(self.invoke("peer")["state"], "completed")
        self.assertEqual(self.invoke("another")["state"], "held")
        self.assertEqual([r[0] for r in db.execute("SELECT peer_reply FROM agent_model_runs ORDER BY rowid")], [1, 0])

    def upgrade_during_owner_request(self, *, before_post):
        self.legacy_slot()

        def provider(*args, **kwargs):
            if before_post:
                self.grant("openai:second")
            kwargs["before_post"]()
            if not before_post:
                self.grant("openai:second")
            return RESULT

        self.model.side_effect = provider
        reply = self.invoke("owner", peer=False)
        self.assertEqual((reply["state"], reply["text"], reply["cost_micros"]), ("completed", "Checked.", 10))
        self.assertEqual(self.invoke("owner", peer=False), reply)
        self.model.assert_called_once()
        self.model.side_effect = None
        self.assertEqual(self.invoke("peer")["state"], "completed")

    def test_another_grant_upgrades_schema_before_owner_dispatch(self):
        self.upgrade_during_owner_request(before_post=True)

    def test_another_grant_upgrades_schema_while_owner_answer_is_in_flight(self):
        self.upgrade_during_owner_request(before_post=False)

    def test_changed_terms_without_new_generation_still_withhold_the_answer(self):
        db = self.legacy_slot()

        def provider(*args, **kwargs):
            self.grant("openai:second")
            db.execute("UPDATE agent_model_grants SET peer_calls=1 WHERE route=?", (ROUTE,))
            db.commit()
            return RESULT

        self.model.side_effect = provider
        reply = self.invoke("owner", peer=False)
        self.assertEqual((reply["state"], reply["text"], reply["cost_micros"]), ("failed", "", 10))

    def test_unknown_stays_reserved_after_expiry_even_when_another_route_is_selected(self):
        self.grant()
        self.grant("openai:alternative")
        self.model.side_effect = TimeoutError("lost")
        self.assertEqual(self.invoke("first")["state"], "unknown")
        self.assertEqual(self.invoke("first", now=86420)["state"], "unknown")
        self.assertEqual(self.invoke("second", "openai:alternative", now=86420)["state"], "held")
        self.model.assert_called_once()

    def test_hiring_grants_validate_positive_explicit_choice(self):
        terms = dict(route=ROUTE, pool="worker", calls=2, input_rate=5, output_rate=5, budget_micros=1000)
        approved = agent_hiring._grant(dict(terms, peer_calls=1, peer_budget_micros=200))
        self.assertEqual((approved["peer_calls"], approved["peer_budget_micros"]), (1, 200))
        for invalid in (dict(peer_calls=True), dict(peer_calls=-1), dict(peer_budget_micros=20),
                        dict(peer_calls=1, peer_budget_micros=1000)):
            with self.assertRaises(ValueError):
                agent_hiring._grant(terms | invalid)


class AccountGroup(TestCase):
    def test_default_retry_can_use_the_last_approved_call(self):
        f = setup_fixture(self, accounts.Accounts())
        f.client.getresponse.side_effect = [accounts.reply(accounts.BUSY, 503), accounts.success()]
        f.f.grant(f.a, private=True, calls=2)
        first = f.send("peer", context="private", peer_reply=True)
        self.assertEqual((first["state"], first["dispatches"], first["cost_micros"]), ("completed", 2, 7))
        self.assertEqual(f.send("more", context="private", peer_reply=True)["state"], "held")
        self.assertEqual(len(f.auth()), 2)

    def test_retry_uses_two_peer_slots_but_one_charge(self):
        f = setup_fixture(self, accounts.Accounts())
        f.client.getresponse.side_effect = [accounts.reply(accounts.BUSY, 503), accounts.success(), accounts.success()]
        f.f.grant(f.a, private=True, calls=4, peer_calls=2)
        first = f.send("peer", context="private", peer_reply=True)
        self.assertEqual((first["state"], first["dispatches"], first["cost_micros"]), ("completed", 2, 7))
        self.assertEqual(f.send("other", context="private", peer_reply=True)["state"], "held")
        self.assertEqual(f.send("owner", context="private")["state"], "completed")
        self.assertEqual(len(f.auth()), 3)

    def test_declined_dispatch_cannot_retry_using_the_last_peer_or_owner_slot(self):
        f = setup_fixture(self, accounts.Accounts())
        f.client.getresponse.side_effect = [accounts.reply(accounts.BUSY, 503), accounts.success()]
        f.f.grant(f.a, private=True, calls=2, peer_calls=1)
        f.send("peer", context="private", peer_reply=True)
        self.assertEqual(len(f.auth()), 1)
        self.assertEqual(f.send("owner", context="private")["state"], "completed")
        self.assertEqual(len(f.auth()), 2)

    def test_concurrent_claims_share_the_last_approved_peer_dispatch(self):
        f = setup_fixture(self, accounts.Accounts())
        f.f.grant(f.a, private=True, calls=4, peer_calls=1)
        barrier = Barrier(2)
        def answer(i):
            barrier.wait(timeout=5)
            return f.send(f"peer-{i}", context="private", peer_reply=True)["state"]
        with patch.object(agent_models, "complete", return_value=RESULT) as provider:
            with ThreadPoolExecutor(2) as workers:
                self.assertCountEqual(workers.map(answer, (1, 2)), ["completed", "held"])
            self.assertEqual(f.send("owner", context="private")["state"], "completed")
            self.assertEqual(provider.call_count, 2)
