"""Hosted worker dispatch and cold chooser feedback using only synthetic transports."""
from dataclasses import replace
import json
from unittest import TestCase

from studio import cloud_inspection, model, org_chat, org_dispatch, org_expenses, org_primary, org_runtime
from studio import org_store as store
from tests import test_org_primary as fixture


ACTOR = "coordinator"
BASE, ALT, api = fixture.BASE, fixture.ALT, fixture.worker


class Attempts(TestCase):
    def setUp(self):
        self.h = h = fixture.Primary()
        self.addCleanup(h.doCleanups)
        h.setUp()
        self.f, self.clock = h.f, h.f.f
        self.open = h.open

    def reopen(self):
        store.init(self.f.path, self.clock.now)

    def benchmark(self, expected=api.END["report"]):
        with self.open(True) as db:
            question = store.event(db, self.clock.now, "owner", "message", "Check", "What is 17 times 4?",
                                   peer=ACTOR, notify=True)
            org_primary.benchmark(db, ACTOR, question, expected=expected)
        return question

    def settle(self, rows, prices):
        with self.open(True) as db:
            for row, price in zip(rows, prices, strict=True):
                if price is not None:
                    org_expenses.settle(db, self.clock.now, f"turn:{row['id']}", price)

    def check_delivery(self, n):
        self.reopen()
        with self.open() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM org_chat_answers").fetchone()[0], n)
            self.assertFalse(db.execute("""SELECT 1 FROM org_events WHERE member_id='owner'
                AND kind='message' AND unread""").fetchone())
            self.assertFalse(org_dispatch.blocked(db))

    def test_invalid_future_effort_does_not_lose_or_repeat_paid_answer(self):
        h = self.h
        h.j.start(ALT, budget=6)
        h.prefer(BASE)
        h.prefer(ALT.id, scope="next", effort="medium")
        h.answer = dict(api.END, next_inference=fixture.choice(ALT.id, effort="high"))
        row = h.send()
        self.assertEqual((row["status"], row["input_tokens"], row["output_tokens"]), ("completed", 47, 32))
        schema = h.calls[0]["schema"]
        self.assertFalse(model._matches(h.answer, schema))
        self.assertTrue(model._matches(dict(api.END, next_inference=fixture.choice(ALT.id)), schema))
        self.assertTrue(model._matches(dict(api.END, next_inference=fixture.choice(BASE, effort="high")), schema))
        self.check_delivery(1)
        self.assertEqual((h.inspect()["route"], h.inspect()["effort"]), (ALT.id, "medium"))
        with self.open() as db:
            self.assertEqual(org_runtime.allowance(db, self.clock.now)["calls"], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM org_events WHERE title='Model preference held'").fetchone()[0], 1)
        h.answer = api.END
        self.assertEqual(h.send()["model"], ALT.model)
        self.assertEqual(h.inspect()["route"], BASE)
        self.check_delivery(2)
        self.assertEqual(len(h.calls), 2)
        self.assertEqual(self.f.wire(), [])

    def test_failed_future_change_cannot_charge_one_question_three_times_and_stop_the_team(self):
        self.h.j.start(ALT, budget=6)
        with self.open(True) as db:
            store.event(db, self.clock.now, "owner", "message", "Arithmetic", "What is 17 times 4?",
                        peer=ACTOR, notify=True)
        self.h.answer = dict(api.END, next_inference=fixture.choice(ALT.id, effort="high"))
        self.f.send(6, urgent=False)
        for _ in range(2):
            self.clock.now += 960
            self.reopen()
            # Run the retry only if the original owner question is pending.
            # A new autonomous task can legitimately have its own charge.
            with self.open() as db:
                pending = db.execute("""SELECT 1 FROM org_events
                    WHERE member_id='owner' AND peer_id=? AND unread""", (ACTOR,)).fetchone()
            if pending:
                org_runtime.process_one(self.h.s, clock=lambda: self.clock.now)
        self.check_delivery(1)
        self.assertEqual(len(self.h.calls), 1)
        with self.open() as db:
            control = store.settings(db)
            self.assertEqual((control["enabled"], control["failures"]), (1, 0))
            self.assertEqual(db.execute("SELECT sum(charged) FROM org_turns WHERE member_id=?", (ACTOR,)).fetchone()[0], 1)

    def test_strict_responses_invalid_proposals_preserve_standing_choice(self):
        h = self.h
        h.j.start(ALT, budget=6)
        h.prefer(BASE, effort="medium")
        invalid = [fixture.choice(ALT.id, lookup=True), fixture.choice(BASE, delegate=True),
                   fixture.choice(ALT.id, scope="measured"), {"scope":"undo"}, "bad", {}]
        self.f.replies = [api.http.response(dict(api.END, next_inference=proposal)) for proposal in invalid]
        for i, proposal in enumerate(invalid, start=1):
            with self.subTest(proposal=proposal):
                self.assertEqual(h.send()["status"], "completed")
                spec = self.f.wire()[-1]["text"]["format"]["schema"]["properties"]["next_inference"]
                self.assertFalse(model._matches(proposal, spec))
                self.assertTrue(model._matches(fixture.choice(BASE, lookup=True, delegate=True), spec))
                self.assertEqual(h.inspect()["route"], BASE)
                self.check_delivery(i)
        self.assertEqual(len(self.f.wire()), len(invalid))

    def test_invalid_current_reply_still_fails_even_if_future_choice_is_valid(self):
        self.h.j.start(ALT, budget=6)
        self.h.answer = dict(title="Missing the report", next_inference=fixture.choice(BASE))
        self.assertEqual(self.h.send()["status"], "failed")
        with self.open() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_chat_answers").fetchone())
        self.assertEqual(self.h.inspect()["route"], ALT.id)

    def test_full_catalog_constrains_pairs_on_wire_and_on_commit(self):
        options = [("low",), ("medium",), ("high",), ("xhigh",), ("low","high"),
                   ("medium","high"), ("low","xhigh"), ("low","medium")]
        self.h.s.org_routes = tuple(replace(ALT, provider="openai", model=f"model-{idx}", initial=False,
                                    efforts=levels) for idx, levels in enumerate(options))
        self.h.j.start(*self.h.s.org_routes, budget=6)
        choice = dict(route_effort="openai:model-7/medium", lookup=True, delegate=False,
                      scope="objective", context="full")
        self.f.replies = [api.http.response(dict(api.END, next_inference=choice))]
        self.assertEqual(self.h.send()["status"], "completed")
        spec = self.f.wire()[0]["text"]["format"]["schema"]["properties"]["next_inference"]
        self.assertTrue(model._matches(choice, spec))
        self.assertFalse(model._matches(dict(choice, route_effort="openai:model-7/high"), spec))
        self.assertEqual((self.h.inspect()["route"], self.h.inspect()["effort"]), ("openai:model-7", "medium"))

    def helper(self, final):
        self.h.j.start(ALT, budget=6)
        self.h.prefer(BASE, effort="medium", lookup=True, delegate=True)
        self.f.replies = [api.invocation(dict(api.PROMPT, route=ALT.id)), api.http.response(final),
                          api.http.response(api.END)]
        return self.f.send(6)

    def test_failed_continuation_includes_all_spend_and_no_delivery_after_reopen(self):
        rows = self.helper({"title": "Missing answer"})
        self.assertEqual([r["status"] for r in rows], ["completed", "completed", "failed"])
        self.settle(rows, [100, 200, 300])
        self.reopen()
        with self.open(True) as db:
            held, = org_dispatch.held(db, self.clock.now)
            total, = org_expenses.totals(db, self.clock.now)
            self.assertEqual((total["charges"], total["failed"], total["reported_micros"]), (3, 1, 600))
            org_dispatch.resume(db, self.clock.now, dict(turn_id=held["turn_id"], confirm_spend=True))
        self.clock.now += 400
        second = self.f.send(6, urgent=False)[-1]
        self.assertEqual(second["status"], "completed")
        content = next(m["content"] for m in self.f.wire()[-1]["input"] if m["role"] == "user")
        packet = json.loads(content if isinstance(content, str) else content[0]["text"])
        stats, = packet["primary_inference"]["recent_primary_calls"]
        self.assertEqual((stats["route"], stats["effort"], stats["task"]), (BASE, "medium", "owner"))
        self.assertEqual((stats["attempts"], stats["completed"], stats["failed"]), (1, 0, 1))
        self.assertEqual((stats["charged_calls"], stats["completed_calls"], stats["known_micros"]), (3, 2, 600))
        self.assertIsNone(stats["per_delivery_micros"])
        self.check_delivery(1)
        self.settle([second], [75])
        combined, = self.h.inspect()["measurements"]
        self.assertEqual((combined["attempts"], combined["completed"], combined["per_delivery_micros"]), (2, 1, 675))

    def test_same_model_helper_and_unpriced_call_are_one_attempt(self):
        self.h.j.start(ALT, budget=6)
        self.h.prefer(BASE, effort="high", lookup=True, delegate=True)
        self.f.replies = [api.invocation(dict(api.PROMPT, route="")), api.answer(), api.http.response(api.END)]
        rows = self.f.send(6)
        self.settle(rows, [0, None, 80])
        self.check_delivery(1)
        stats, = self.h.inspect()["measurements"]
        self.assertEqual((stats["attempts"], stats["effort"], stats["charged_calls"]), (1, "high", 3))
        self.assertEqual((stats["known_micros"], stats["missing_prices"], stats["per_delivery_micros"]), (80, 1, None))
        self.settle(rows, [0, 25, 80])
        self.reopen()
        self.assertEqual(self.h.inspect()["measurements"][0]["per_delivery_micros"], 105)

    def test_multiple_in_turn_calculations_lose_credit_after_rollback_but_keep_spend(self):
        from studio import org_skills
        from tests import test_cloud_skill_tools as skill
        h = self.h
        h.j.start(ALT, budget=6)
        h.prefer(BASE, effort="medium", lookup=True)
        with self.open(True) as db:
            skill.approved(db)
            q = store.event(db, self.clock.now, "owner", "message", "Compare",
                            "Compare source word counts.", peer=ACTOR, notify=True)
            org_primary.benchmark(db, ACTOR, q, expected=skill.END["report"])
        first = [*skill.loaded(), skill.program(), skill.function(), skill.function(2)]
        self.f.replies = [api.http.response(output=first), api.http.response(output=[skill.function(3)]),
                          skill.final()]
        self.assertEqual(self.f.send(6, urgent=False)[-1]["status"], "completed")
        self.check_delivery(1)
        with self.open(True) as db:
            pins = json.loads(db.execute("SELECT receipts FROM org_primary_sources").fetchone()[0])
            self.assertEqual({ref for ref, proof in pins}, {"tool:3", "tool:4", "tool:5"})
            for ref, in db.execute("SELECT charge_ref FROM org_cost_usage WHERE actor=?", (ACTOR,)):
                org_expenses.settle(db, self.clock.now, ref, 15)
        before, = h.inspect()["measurements"]
        self.assertEqual((before["charged_calls"], before["charges"], before["passed"]), (3, 6, 1))
        with self.open(True) as db:
            org_skills.adopt(db, "protocol", self.clock.now, 1, 1, "rollback", "Inputs changed.")
        self.reopen()
        after, = h.inspect()["measurements"]
        self.assertEqual((after["checked"], after["per_delivery_micros"]), (0, 90))

    def test_unsent_final_reservation_never_adds_a_price_or_a_delivery(self):
        self.h.j.start(ALT, budget=6)
        self.h.prefer(BASE, effort="medium", lookup=True, delegate=True)
        self.f.replies = [api.invocation(dict(api.PROMPT, route="")), api.answer()]
        self.f.before = lambda n: self.f.stop() if n == 3 else None
        with self.open() as db:
            plan = org_primary.resolve(db, self.h.s, ACTOR, self.clock.now)
        rows = self.f.send(6)
        self.assertEqual([r["charged"] for r in rows], [1, 1, 0])
        self.settle(rows, [18, 23, None])
        self.reopen()
        with self.open() as db:
            summary, = org_primary.measurements(db, ACTOR, plan)
            self.assertEqual((summary["charged_calls"], summary["known_micros"], summary["missing_prices"]), (2, 41, 0))
            self.assertEqual((summary["completed"], summary["failed"]), (0, 1))

    def test_actual_whole_cost_orders_equally_successful_routes(self):
        rows = self.helper(api.END)
        self.settle(rows, [1, 200, 300])
        self.h.prefer(ALT.id, effort="medium")
        self.h.counts["cost_micros"] = 150
        self.h.send()
        self.check_delivery(2)
        self.assertEqual([(r["route"], r["per_delivery_micros"]) for r in self.h.inspect()["measurements"]],
                         [(ALT.id, 150), (BASE, 501)])

    def test_owner_and_group_deliveries_at_same_effort_stay_separate(self):
        h = self.h
        h.j.start(ALT, budget=6)
        h.prefer(ALT.id, effort="medium")
        self.benchmark()
        self.f.send(6, urgent=False)
        self.clock.now += 10
        with self.open(True) as db:
            room = org_chat.change(db, self.clock.now, dict(action="create_group", title="Study",
                                                             members=[ACTOR, "engineering"]))["group_id"]
            org_chat.post(db, self.clock.now, dict(group_id=room, revision=1, body="@Aster What is 8 times 7?"))
        h.answer = dict(api.END, group_reply="56")
        self.assertEqual(self.f.send(6, urgent=False)[-1]["status"], "completed")
        self.reopen()
        self.assertEqual(json.loads(h.calls[-1]["prompt"])["primary_inference"]["task"], "group")
        self.assertEqual([(r["task"], r["effort"], r["completed"], r["passed"]) for r in h.inspect()["measurements"]],
                         [("group", "medium", 1, 0), ("owner", "medium", 1, 1)])

    def test_identical_registration_replays_but_cannot_change_or_revive_a_check(self):
        self.h.j.start(ALT, budget=6)
        question = self.benchmark()
        self.f.send(6, urgent=False)
        self.reopen()
        with self.open(True) as db:
            org_primary.benchmark(db, ACTOR, question, expected=api.END["report"])
            with self.assertRaises(ValueError):
                org_primary.benchmark(db, ACTOR, question, expected="Another answer")
            self.assertEqual(db.execute("SELECT count(*) FROM org_primary_checks").fetchone()[0], 1)
            org_primary.withdraw(db, question)
            with self.assertRaises(ValueError):
                org_primary.benchmark(db, ACTOR, question, expected=api.END["report"])

    def test_cannot_add_a_rubric_after_a_failed_dispatch(self):
        self.helper({"title": "Missing answer"})
        self.reopen()
        with self.open(True) as db:
            question = db.execute("""SELECT id FROM org_events WHERE member_id='owner'
                                AND kind='message' AND unread""").fetchone()[0]
            with self.assertRaises(ValueError):
                org_primary.benchmark(db, ACTOR, question, expected=api.END["report"])
            self.assertFalse(db.execute("SELECT 1 FROM org_primary_checks").fetchone())

    def test_blind_worker_check_is_scoped_to_actual_effort_and_retracts(self):
        h = self.h
        h.j.start(ALT, budget=6)
        h.prefer(BASE)
        h.prefer(ALT.id, scope="next", effort="medium")
        question = self.benchmark()
        self.assertEqual(self.f.send(6, urgent=False)[-1]["status"], "completed")
        self.assertNotIn(api.END["report"], h.calls[0]["prompt"])
        self.clock.now += 8
        h.prefer(ALT.id, scope="next", effort="low")
        self.benchmark(expected="A different result")
        self.assertEqual(self.f.send(6, urgent=False)[-1]["status"], "completed")
        self.check_delivery(2)
        with self.open() as db:
            checks = cloud_inspection.view(db, h.s, ACTOR, self.clock.now)["model"]["checks"]
            self.assertEqual([(c["effort"], c["task"], c["checked"], c["passed"]) for c in checks],
                             [("medium", "owner", 1, 1), ("low", "owner", 1, 0)])
        with self.assertRaises(ValueError):
            h.prefer(ALT.id, scope="measured", effort="low")
        h.prefer(ALT.id, scope="measured")
        self.assertEqual((h.inspect()["route"], h.inspect()["effort"]), (ALT.id, "medium"))
        with self.open(True) as db:
            org_primary.withdraw(db, question)
        self.reopen()
        self.assertEqual(h.inspect()["route"], BASE)
        self.assertFalse(any(r["passed"] for r in h.inspect()["measurements"]))

    def test_late_withdrawal_only_invalidates_proposed_future_setting(self):
        h = self.h
        h.j.start(ALT, budget=6)
        question = self.benchmark()
        self.f.send(6, urgent=False)
        h.prefer(BASE, effort="medium")
        proposed = fixture.choice(ALT.id, scope="measured", effort="low")
        self.f.replies = [api.http.response(dict(api.END, next_inference=proposed))]

        def withdraw(n):
            with self.open(True) as db:
                org_primary.withdraw(db, question)

        self.f.after = withdraw
        self.assertEqual(h.send()["status"], "completed")
        spec = self.f.wire()[0]["text"]["format"]["schema"]["properties"]["next_inference"]
        self.assertTrue(model._matches(proposed, spec))
        self.assertFalse(model._matches(dict(proposed, effort="medium"), spec))
        self.check_delivery(2)
        self.assertEqual(h.inspect()["route"], BASE)

    def test_pre_upgrade_completion_without_output_proof_does_not_gain_quality(self):
        self.helper(api.END)
        with self.open(True) as db:
            db.execute("DROP TABLE org_primary_attempts")
        self.reopen()
        summary, = self.h.inspect()["measurements"]
        self.assertEqual((summary["task"], summary["unknown_delivery"], summary["completed"]), ("legacy", 1, 0))
        self.assertEqual((summary["charged_calls"], summary["checked"]), (3, 0))
