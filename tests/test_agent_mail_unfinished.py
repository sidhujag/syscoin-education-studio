"""A private poll may explain a cutoff without altering the signed inbox."""
from contextlib import redirect_stdout
from io import StringIO
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_arrival as wire, agent_arrival_mail as mail, agent_models, cloud_usage, model, agent_inference as ai
from studio.agent import Agent
from tests.borrowed_fixture import setup_fixture
from tests import test_agent_mail_memory_accounting as fixtures


class UnfinishedReplies(TestCase):
    def setUp(self):
        self.f = setup_fixture(self, fixtures.LocalHistoryAccounting())
        self.f.ask()
        self.grant(16099)

    def grant(self, amount):
        with self.f.a.store(write=True) as db:
            for route in fixtures.ROUTES:
                ai.grant(db, self.f.a.actor, route=route, key_env="FIXTURE_MODEL_KEY", private=True,
                         calls=100, input_rate=1, output_rate=100000, budget_micros=amount)

    def poll(self):
        f = self.f
        with patch.object(wire, "https", return_value=f.send), redirect_stdout(StringIO()) as output:
            self.assertEqual(wire.main(["--db", str(f.a.path), "--studio", f.origin, "poll"]), 0)
        return json.loads(output.getvalue())

    def cutoff(self, *, plain=False, **selection):
        usage = cloud_usage.Usage((11, 3), {}, cost_micros=10)
        error = model.StepError("private provider message", usage=usage, output_limited=True)
        with patch.object(agent_models, "complete", side_effect=error) as provider:
            if plain:
                result = mail.run_one(self.f.a, self.f.send, automatic=True, **selection)["state"]
            else:
                result = self.f.wake()
            self.assertEqual(result, "failed" if plain else "held")
            provider.assert_called_once()
            self.assertGreaterEqual(provider.call_args.kwargs["limit"], 16)
            self.assertLess(provider.call_args.kwargs["limit"], 1024)
            if selection:
                self.assertEqual(provider.call_args.args[0], fixtures.ROUTES[1])
        self.assertFalse(self.f.delivered)

    def test_cold_operator_poll_separates_local_cutoff_from_signed_inbox(self):
        f = self.f
        f.ready(1)
        self.cutoff()
        fresh = Agent(f.a.path)
        raw = mail.poll(fresh, f.send)
        self.assertNotIn("unfinished_replies", raw)
        with patch.object(agent_models, "complete") as provider:
            for _ in range(2):
                page = self.poll()
                self.assertEqual(page.pop("unfinished_replies"),
                    [dict(event=f.event, reason=model.OUTPUT_LIMIT_REACHED)])
                self.assertEqual(page, raw)
            mail.deliver(fresh, f.event, "Checked.", f.send, source=f.queue[0]["source"])
            self.assertNotIn("unfinished_replies", self.poll())
            provider.assert_not_called()

    def test_ordinary_reply_and_revised_message(self):
        self.cutoff(plain=True)
        goal, = Agent(self.f.a.path).inspect()["goals"]
        self.assertEqual(goal["reason"], model.OUTPUT_LIMIT_REACHED)
        self.assertEqual(self.poll()["unfinished_replies"],
            [dict(event=self.f.event, reason=model.OUTPUT_LIMIT_REACHED)])
        self.f.queue[0]["source"] = "b"*64
        self.assertNotIn("unfinished_replies", self.poll())
        self.grant(110000)
        with patch.object(agent_models, "complete") as provider:
            self.assertEqual(self.scheduled(plain=True), ("ready", 1))
            provider.assert_not_called()
        self.assertFalse(self.f.delivered)

    def test_first_decision_cutoff_does_not_follow_an_identical_question(self):
        f = self.f
        self.cutoff()
        first = f.event
        f.ask()
        self.assertEqual(self.poll()["unfinished_replies"],
            [dict(event=first, reason=model.OUTPUT_LIMIT_REACHED)])
        f.queue.pop(0)
        self.assertNotIn("unfinished_replies", self.poll())

    def test_staged_delivery_takes_precedence_over_a_cutoff(self):
        from studio import agent_mail_outbox
        self.cutoff()
        f = self.f
        payload = dict(event=f.event, source=f.queue[0]["source"], body="Private pending answer.")
        with f.a.store(write=True) as db:
            agent_mail_outbox.stage(db, f.reference, payload)
        page = self.poll()
        self.assertNotIn("unfinished_replies", page)
        self.assertNotIn(payload["body"], str(page))

    def test_other_failure_and_unknown_usage_do_not_imply_a_cutoff(self):
        for mode in ("fail", "unknown"):
            with self.subTest(mode=mode):
                self.f.queue.clear()
                self.f.ask(steps=1, mode=mode)
                self.assertEqual(self.f.wake(), "failed" if mode == "fail" else "unknown")
                self.assertNotIn("unfinished_replies", self.poll())

    def test_pending_retry_and_later_mail_keep_only_the_first_event_visible(self):
        self.cutoff()
        f = self.f
        first = f.event
        expected = [dict(event=first, reason=model.OUTPUT_LIMIT_REACHED)]
        for _ in range(3):
            self.assertEqual(f.wake(), "held")
            self.assertEqual(self.poll()["unfinished_replies"], expected)
        f.ask(steps=1)
        self.assertEqual(f.wake(), "delivered")
        self.assertEqual(list(f.delivered), [f.event])
        self.assertEqual(self.poll()["unfinished_replies"], expected)
        self.grant(110000)
        with patch.object(agent_models, "complete") as provider:
            self.assertEqual(f.wake(), "held")
            self.assertEqual(self.poll()["unfinished_replies"], expected)
            provider.assert_not_called()

    def test_explicit_ordinary_retry_remains_visible_until_a_new_receipt(self):
        f = self.f
        self.cutoff(plain=True)
        goal, = f.a.inspect()["goals"]
        f.a.retry(goal["id"])
        for _ in range(2):
            self.assertEqual(mail.run_one(Agent(f.a.path), f.send, automatic=True)["state"], "held")
            self.assertEqual(self.poll()["unfinished_replies"],
                [dict(event=f.event, reason=model.OUTPUT_LIMIT_REACHED)])
        self.grant(110000)
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Checked."), (10, 3))) as provider:
            self.assertEqual(mail.run_one(Agent(f.a.path), f.send, automatic=True)["state"], "delivered")
            self.assertEqual(provider.call_args.kwargs["limit"], 1024)
        self.assertNotIn("unfinished_replies", self.poll())

    def rolling_allowance(self):
        from studio import agent_local
        f = self.f
        clock = self.enterContext(patch.object(agent_local, "now", return_value=1800000000))
        self.grant(110000)
        # Only the old charge will expire. The signed grant stays identical.
        with f.a.store(write=True) as db:
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,payer,started,ended,state,cost)
                SELECT actor,'earlier',payer,?,?, 'completed',93901 FROM agent_model_grants
                WHERE actor=? AND route=?""", (clock.return_value-86000, clock.return_value-86000,
                                               f.a.actor, f.route))
        return clock

    def rolling_cutoff(self, lookups, **options):
        clock = self.rolling_allowance()
        self.f.ready(lookups)
        self.cutoff(**options)
        return clock

    def tick(self, *, plain=False):
        from studio import agent_cloud
        f = self.f
        agent = Agent(f.a.path)
        def wake():
            return mail.idle(agent, f.send, mail_tools=not plain, decide=not plain, distinguish_wait=True)
        return agent_cloud._studio_turn(agent, (0, 0, False), f.send, wake)

    def scheduled(self, *, plain=False):
        from studio import agent_peer_work
        with patch.object(agent_peer_work, "advance", return_value="ready") as work:
            return self.tick(plain=plain), work.call_count

    def failed_mail_then_study(self, *, plain, reconcile):
        from studio import agent_peer_work
        f = self.f
        clock = self.rolling_allowance()
        agent_peer_work.approve(f.a, operation="study", objective="Repeat this value", topic="Independent work",
            cases=[dict(input="kiwi-91", output="kiwi-91")], calls=1, batches=0, share=False,
            choose=True, allow_paid=True)
        usage = cloud_usage.Usage((10, 3), {}, cost_micros=10)
        error = TimeoutError() if reconcile else model.StepError("declined", usage=usage)
        with patch.object(agent_models, "complete", side_effect=error) as provider:
            self.assertEqual(self.tick(plain=plain), "unknown" if reconcile else "failed")
            self.assertLess(provider.call_args.kwargs["limit"], 1024)
            clock.return_value += 400
            if reconcile:
                self.assertEqual(self.tick(plain=plain), "unknown")
                with f.a.store(write=True) as db:
                    request, = db.execute("SELECT request_id FROM agent_model_runs WHERE state='unknown'").fetchone()
                    ai.reconcile(db, f.a.actor, request, now=clock.return_value, evidence="mock-receipt", spent_micros=10)
                self.assertEqual(self.tick(plain=plain), "failed")
            provider.assert_called_once()
        answer = agent_models.NativeTurn("kiwi-91"), cloud_usage.Usage((10, 3), {}, cost_micros=33)
        with patch.object(agent_models, "complete", return_value=answer) as provider:
            self.assertEqual([self.tick(plain=plain) for _ in range(3)], ["ready", "completed", "held"])
            provider.assert_called_once()
            self.assertIn("kiwi-91", provider.call_args.args[1])
        with f.a.store() as db:
            bills = db.execute("""SELECT state,cost,dispatches FROM agent_model_runs
                WHERE request_id!='earlier' ORDER BY rowid""")
            self.assertEqual(list(map(tuple, bills)), [("failed", 10, 1), ("completed", 33, 1)])
        self.assertFalse(f.delivered)

    def test_billed_plain_failure_releases_study_without_retrying_mail(self):
        self.failed_mail_then_study(plain=True, reconcile=False)

    def test_unknown_choice_releases_study_only_after_reconciliation(self):
        self.failed_mail_then_study(plain=False, reconcile=True)

    def test_billed_failure_after_two_lookups_releases_other_work(self):
        self.grant(110000)
        self.f.ready(2)
        usage = cloud_usage.Usage((10, 3), {}, cost_micros=10)
        with patch.object(agent_models, "complete", side_effect=model.StepError("failed", usage=usage)) as provider:
            self.assertEqual(self.scheduled(), ("failed", 0))
            self.assertEqual(self.scheduled(), ("ready", 1))
            provider.assert_called_once()
        self.assertFalse(self.f.delivered)

    def reconciled_plain(self, *, changed_source, answer=""):
        f = self.f
        self.grant(110000)
        with patch.object(agent_models, "complete", side_effect=TimeoutError()) as provider:
            first = mail.run_one(Agent(f.a.path), f.send, automatic=True, route=f.route)
            self.assertEqual(first["state"], "unknown")
            if changed_source:
                f.queue[0]["source"] = "b"*64
            else:
                self.grant(110000)
            self.assertEqual(self.scheduled(plain=True), ("held", 0))
            with f.a.store(write=True) as db:
                request, started = db.execute("SELECT request_id,started FROM agent_model_runs").fetchone()
                ai.reconcile(db, f.a.actor, request, now=started+1, evidence="bill", spent_micros=10, text=answer)
            self.assertEqual([self.scheduled(plain=True) for _ in range(2)], [("ready", 1),("ready", 1)])
            provider.assert_called_once()
        self.assertFalse(f.delivered)

    def test_changed_audience_yields_only_after_unknown_charge_is_settled(self):
        self.reconciled_plain(changed_source=True)

    def test_changed_audience_never_gets_a_recovered_answer(self):
        self.reconciled_plain(changed_source=True,answer="Checked.")

    def test_replaced_grant_yields_only_after_unknown_charge_is_settled(self):
        self.reconciled_plain(changed_source=False)

    def test_active_plain_lease_stays_pinned_if_a_receipt_arrives_during_dispatch(self):
        f = self.f
        self.grant(110000)
        def in_flight(*args, **kwargs):
            f.queue[0]["source"] = "b"*64
            self.assertEqual(self.scheduled(plain=True), ("held", 0))
            with f.a.store(write=True) as db:
                request, started = db.execute("SELECT request_id,started FROM agent_model_runs").fetchone()
                ai.reconcile(db, f.a.actor, request, now=started+1, evidence="bill", spent_micros=10)
            self.assertEqual(self.scheduled(plain=True), ("held", 0))
            raise TimeoutError()
        with patch.object(agent_models, "complete", side_effect=in_flight) as provider:
            self.assertEqual(self.scheduled(plain=True), ("failed", 0))
            self.assertEqual(self.scheduled(plain=True), ("ready", 1))
            provider.assert_called_once()
        self.assertFalse(f.delivered)

    def test_changed_audience_after_explicit_retry_does_not_resend_or_block(self):
        self.cutoff(plain=True)
        goal, = Agent(self.f.a.path).inspect()["goals"]
        Agent(self.f.a.path).retry(goal["id"])
        self.f.queue[0]["source"] = "b"*64
        with patch.object(agent_models, "complete") as provider:
            self.assertEqual(self.scheduled(plain=True), ("ready", 1))
            provider.assert_not_called()
        self.assertFalse(self.f.delivered)

    def test_plain_reconciled_failure_leaves_later_mail_eligible(self):
        f = self.f
        first = f.event
        with patch.object(agent_models, "complete", side_effect=TimeoutError()) as provider:
            self.assertEqual(self.scheduled(plain=True), ("unknown", 0))
            f.ask(body="What changed in the other manifest?")
            self.assertEqual(self.scheduled(plain=True), ("unknown", 0))
            provider.assert_called_once()
        with f.a.store(write=True) as db:
            request, started = db.execute("SELECT request_id,started FROM agent_model_runs").fetchone()
            ai.reconcile(db, f.a.actor, request, now=started+1, evidence="mock-receipt", spent_micros=10)
        usage = cloud_usage.Usage((10, 3), {}, cost_micros=10)
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Checked."), usage)) as provider:
            self.assertEqual(self.scheduled(plain=True), ("failed", 0))
            self.assertEqual(self.scheduled(plain=True), ("completed", 0))
            self.assertEqual(list(f.delivered), [f.event])
            self.assertEqual([row["id"] for row in f.queue], [first])
            self.assertIn("other manifest", provider.call_args.args[1])
            provider.assert_called_once()

    def test_plain_failed_answer_waits_for_explicit_retry_without_blocking_new_mail(self):
        f = self.f
        first = f.event
        usage = cloud_usage.Usage((10, 3), {}, cost_micros=10)
        with patch.object(agent_models, "complete", side_effect=model.StepError("failed", usage=usage)):
            self.assertEqual(self.scheduled(plain=True), ("failed", 0))
        goal, = Agent(f.a.path).inspect()["goals"]
        f.ask(body="Check this week's other shipment.")
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Checked."), usage)) as provider:
            self.assertEqual(self.scheduled(plain=True), ("completed", 0))
            self.assertEqual(list(f.delivered), [f.event])
            self.assertEqual(mail.idle(Agent(f.a.path), f.send), "held")
            self.assertEqual(self.scheduled(plain=True), ("ready", 1))
            provider.assert_called_once()
            self.assertEqual(Agent(f.a.path).retry(goal["id"])["state"], "ready")
            self.grant(110000)
            self.assertEqual(mail.run_one(Agent(f.a.path), f.send)["state"], "delivered")
            self.assertEqual(list(f.delivered), [f.event, first])
            self.assertEqual(provider.call_count, 2)
            self.assertEqual(provider.call_args.kwargs["limit"], 1024)

    def test_unfunded_lookup_allows_private_study_then_resumes_on_same_grant(self):
        from studio import agent_cloud, agent_local, agent_peer_work
        f = self.f
        clock = self.enterContext(patch.object(agent_local, "now", return_value=1800000000))
        note = f.a.remember("Private test number 42. " * 400)
        with f.a.store(write=True) as db:
            for route in fixtures.ROUTES:
                ai.grant(db, f.a.actor, route=route, key_env="FIXTURE_MODEL_KEY", private=True,
                         calls=100, input_rate=250, output_rate=1000, budget_micros=9000)
            # The selected page cannot fit the 4000 left today. A shorter study can.
            db.execute("""INSERT INTO agent_model_runs(actor,request_id,payer,started,ended,state,cost)
                SELECT actor,'earlier',payer,?,?, 'completed',5000 FROM agent_model_grants
                WHERE actor=? AND route=?""", (clock.return_value-86000, clock.return_value-86000,
                                               f.a.actor, f.route))

        def tick():
            agent = Agent(f.a.path)
            def wake():
                return mail.idle(agent, f.send, mail_tools=True, decide=True, distinguish_wait=True)
            return agent_cloud._studio_turn(agent, None, f.send, wake)

        lookup = agent_models.NativeTurn("", dict(id="page", name="local_recall",
            arguments=dict(query="", cursor="", open=[note])))
        usage = cloud_usage.Usage((50, 20), {}, cost_micros=33)
        responses = [lookup, agent_models.NativeTurn("kiwi-91"), agent_models.NativeTurn("Checked.")]
        with patch.object(agent_models, "complete", side_effect=[(reply, usage) for reply in responses]) as provider:
            self.assertEqual((tick(), provider.call_count), ("ready", 1))
            agent_peer_work.approve(f.a, operation="study", objective="Repeat this value", topic="Independent work",
                cases=[dict(input="kiwi-91", output="kiwi-91")], calls=1, batches=0, share=False,
                choose=True, allow_paid=True)
            self.assertEqual((tick(), provider.call_count), ("ready", 2))
            self.assertIn("kiwi-91", provider.call_args.args[1])
            self.assertEqual((tick(), provider.call_count), ("completed", 2))
            study = agent_peer_work.report(f.a, "study")
            self.assertEqual((study["passed"], study["model_calls"], study["cost_micros"]), (1, 1, 33))
            self.assertEqual((tick(), provider.call_count), ("held", 2))
            self.assertFalse(f.delivered)
            clock.return_value += 500
            self.assertEqual((tick(), provider.call_count), ("completed", 3))
            page = json.loads(provider.call_args.args[1])["local_history"]
            self.assertEqual([item["id"] for item in page["items"]], [note])
            self.assertEqual(list(f.delivered), [f.event])

    def test_waiting_full_retry_releases_work_then_full_cutoff_is_terminal(self):
        clock = self.rolling_cutoff(0)
        with patch.object(agent_models, "complete") as provider:
            self.assertEqual(self.scheduled(), ("ready", 1))
            provider.assert_not_called()
            clock.return_value += 500
            usage = cloud_usage.Usage((11, 3), {}, cost_micros=10)
            provider.side_effect = model.StepError("stop", usage=usage, output_limited=True)
            self.assertEqual(self.f.wake(), "failed")
            self.assertEqual(provider.call_args.kwargs["limit"], 1024)
            for _ in range(2):
                self.assertEqual(self.scheduled(), ("ready", 1))
                self.assertEqual(self.poll()["unfinished_replies"],
                    [dict(event=self.f.event, reason=model.FULL_OUTPUT_LIMIT_REACHED)])
            provider.assert_called_once()
        self.assertFalse(self.f.delivered)

    def test_waiting_child_releases_work_but_an_uncertain_retry_keeps_its_slot(self):
        clock = self.rolling_cutoff(1)
        with patch.object(agent_models, "complete", side_effect=TimeoutError()) as provider:
            self.assertEqual(self.scheduled(), ("ready", 1))
            provider.assert_not_called()
            clock.return_value += 500
            self.assertEqual(self.f.wake(), "unknown")
            self.assertEqual(provider.call_args.kwargs["limit"], 1024)
            self.assertEqual(self.scheduled(), ("unknown", 0))
            self.assertNotIn("unfinished_replies", self.poll())
            provider.assert_called_once()
        self.assertFalse(self.f.delivered)

    def test_first_full_cutoff_is_visible_without_a_retry(self):
        self.grant(110000)
        usage = cloud_usage.Usage((11, 3), {}, cost_micros=10)
        error = model.StepError("stop", usage=usage, output_limited=True)
        with patch.object(agent_models, "complete", side_effect=error) as provider:
            self.assertEqual(self.f.wake(), "failed")
            self.assertEqual(provider.call_args.kwargs["limit"], 1024)
            self.assertEqual(self.scheduled(), ("ready", 1))
            self.assertEqual(self.poll()["unfinished_replies"],
                [dict(event=self.f.event, reason=model.FULL_OUTPUT_LIMIT_REACHED)])
            provider.assert_called_once()
        self.assertFalse(self.f.delivered)

    def assert_plain_progress(self, reason):
        f = self.f
        first = f.event
        held = [dict(event=first, reason=reason)]
        usage = cloud_usage.Usage((10, 3), {}, cost_micros=10)
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Checked."), usage)) as provider:
            self.assertEqual(self.scheduled(plain=True), ("ready", 1))
            provider.assert_not_called()
            f.ask(body="Compare the two new shipping manifests.")
            self.assertEqual(self.scheduled(plain=True), ("completed", 0))
            self.assertEqual(list(f.delivered), [f.event])
            self.assertEqual(self.scheduled(plain=True), ("ready", 1))
            self.assertEqual(self.poll()["unfinished_replies"], held)
            provider.assert_called_once()
            self.assertEqual([row["id"] for row in f.queue], [first])
            self.assertIn("shipping manifests", provider.call_args.args[1])

    def test_plain_first_full_cutoff_yields_to_work_and_an_unrelated_question(self):
        self.grant(110000)
        usage = cloud_usage.Usage((11, 3), {}, cost_micros=10)
        error = model.StepError("stop", usage=usage, output_limited=True)
        with patch.object(agent_models, "complete", side_effect=error) as provider:
            self.assertEqual(mail.run_one(self.f.a, self.f.send, automatic=True)["state"], "failed")
            self.assertEqual(provider.call_args.kwargs["limit"], 1024)
            provider.assert_called_once()
        self.assert_plain_progress(model.FULL_OUTPUT_LIMIT_REACHED)

    def test_plain_pinned_retry_after_changed_grant_yields_without_switching(self):
        f = self.f
        first = f.event
        self.cutoff(plain=True, route=fixtures.ROUTES[1])
        self.grant(110000)
        self.assert_plain_progress(model.OUTPUT_LIMIT_REACHED)
        # The old paid attempt stays pinned. An operator can choose the
        # replacement grant after explicitly opening a new attempt.
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Checked."), (10, 3))) as provider:
            held = mail.run_one(Agent(f.a.path), f.send, automatic=True)
            self.assertEqual((held["state"], held["event"], held["inactive"]), ("held", first, True))
            self.assertEqual(f.a.retry(held["goal"])["state"], "ready")
            self.assertEqual(self.scheduled(plain=True), ("ready", 1))
            provider.assert_not_called()
            result = mail.run_one(Agent(f.a.path), f.send, route=fixtures.ROUTES[1])
            self.assertEqual((result["state"], result["goal"]), ("delivered", held["goal"]))
            self.assertEqual(list(f.delivered), [f.event, first])
            provider.assert_called_once()
            self.assertEqual(provider.call_args.kwargs["limit"], 1024)
            self.assertNotIn("unfinished_replies", self.poll())

    def test_plain_policy_retry_after_changed_grant_yields_without_switching(self):
        self.cutoff(plain=True, mail_policy=lambda *_: (fixtures.ROUTES[1], "low"))
        self.grant(110000)
        self.assert_plain_progress(model.OUTPUT_LIMIT_REACHED)

    def test_plain_policy_retry_resumes_on_same_grant_after_an_unrelated_question(self):
        f = self.f
        first = f.event
        clock = self.rolling_cutoff(0, plain=True, mail_policy=lambda *_: (fixtures.ROUTES[1], "low"))
        self.assert_plain_progress(model.OUTPUT_LIMIT_REACHED)
        clock.return_value += 500
        usage = cloud_usage.Usage((10, 3), {}, cost_micros=10)
        with patch.object(agent_models, "complete", return_value=(agent_models.NativeTurn("Checked."), usage)) as provider:
            self.assertEqual(self.scheduled(plain=True), ("completed", 0))
            self.assertEqual(list(f.delivered), [f.event, first])
            self.assertEqual(self.scheduled(plain=True), ("ready", 1))
            provider.assert_called_once()
            self.assertEqual(provider.call_args.args[0], fixtures.ROUTES[1])
            self.assertEqual(provider.call_args.kwargs["limit"], 1024)
            self.assertNotIn("unfinished_replies", self.poll())
