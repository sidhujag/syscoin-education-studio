"""Offline quotes for one fixed, fully priced candidate body."""
from unittest import TestCase
from unittest.mock import patch

from studio import agent_inference as ai, agent_models
from tests import test_agent_inference as fixture
from tests.borrowed_fixture import setup_fixture


BASE, OTHER = "openai:original", "openai:alternate"


class OutputAllowance(TestCase):
    def setUp(self):
        self.f = setup_fixture(self, fixture.Personal())
        self.db = self.f.db

    def grant(self, route=BASE, **terms):
        self.f.authorize(route, **(dict(private=True, payer="team", calls=4,
            budget_micros=500, input_rate=1000, output_rate=1000) | terms))
        return next(g for g in ai.discover(self.db, "alice") if g["route"] == route)

    def fit(self, inputs, limit=1024, *, route=BASE, minimum=16, **terms):
        choice = ai.choose(self.db, "alice", route=route, now=10, context="private", input_bound=inputs,
                           output_limit=limit, minimum_output=minimum, **terms)
        return choice.get("output_limit", 0)

    def test_maximal_combined_rounding_and_monotonicity(self):
        for ir, out in ((1, 1), (999, 49), (333, 667), (1999, 501), (1000, 1000), (1001, 2999)):
            grant = self.grant(input_rate=ir, output_rate=out)
            for inputs in (1, 13, 50):
                prices = [ai._price(grant, inputs, n) for n in range(16, 96)]
                previous = 0
                for budget in range(0, prices[-1] + 2):
                    fit = self.fit(inputs, 95, remaining_micros=budget)
                    expected = max((n for n, cost in enumerate(prices, 16) if cost <= budget), default=0)
                    self.assertEqual(fit, expected)
                    self.assertGreaterEqual(fit, previous)
                    previous = fit
        # Avoid a floating-point shortcut at the grant's largest legal rate.
        self.grant(input_rate=10**12 - 1, output_rate=1, budget_micros=10**12)
        self.assertEqual(self.fit(1000, 8192), 1000)

    def test_maximum_matches_fixed_selector_for_each_peer_and_owner_limit(self):
        for limit in (None, 0, 1, 4):
            self.grant(calls=3, peer_calls=limit, budget_micros=94)
            for peer in (False, True):
                fit = self.fit(10, 100, peer_reply=peer)
                offered = [n for n in range(16, 101) if ai.choose(
                    self.db, "alice", route=BASE, context="private", now=10,
                    input_bound=10, output_limit=n, peer_reply=peer)["available"]]
                self.assertEqual(offered, list(range(16, fit + 1)))

    def test_fallback_prices_candidate_but_preserves_original_payer_and_owner_share(self):
        self.grant(input_rate=100000, calls=3, budget_micros=600,
                   peer_calls=2, peer_budget_micros=140)
        self.grant("openai:cheap", payer="other", input_rate=1, output_rate=1)
        ai.prefer(self.db, "alice", route=BASE, now=10)
        self.db.execute("""INSERT INTO agent_model_runs(actor, request_id, payer, started, ended,
            state, cost, peer_reply) VALUES ('alice','past','team',5,5,'completed',320,0)""")

        def fit(**kwargs):
            return self.fit(5, route="", peer_reply=True, **kwargs)

        self.assertEqual(fit(), 0)  # The cheaper route has another payer.
        self.assertEqual(self.fit(5, peer_reply=True), 0)
        terms = dict(calls=4, budget_micros=900, peer_calls=2, peer_budget_micros=130)
        self.grant(OTHER, **terms)
        self.assertEqual(fit(match_structure=True), 0)
        self.assertEqual(fit(), 75)
        self.assertEqual(fit(remaining_micros=40), 35)

        def quote(n, route=""):
            return ai.choose(self.db, "alice", route=route, now=10, context="private",
                             input_bound=lambda name, original: 5 if name == OTHER else 100,
                             output_limit=n, peer_reply=True)
        self.assertEqual(quote(75)["route"], OTHER)
        self.assertTrue(quote(75)["available"])
        self.assertFalse(quote(76)["available"])
        self.assertFalse(quote(75, BASE)["available"])
        self.grant(OTHER, **dict(terms, peer_budget_micros=39))
        self.assertEqual(fit(), 34)
        self.grant(OTHER, **dict(terms, peer_calls=3))
        self.assertEqual(fit(), 0)
        for calls in (None, 0):
            self.grant(OTHER, **dict(terms, peer_calls=calls, peer_budget_micros=None))
            self.assertEqual(fit(), 0)

    def test_unknown_reservations_call_caps_and_task_caps(self):
        self.grant(calls=2, budget_micros=40)
        self.grant(OTHER, provider_managed=True, calls=None, budget_micros=None)
        ai.prefer(self.db, "alice", route=BASE, now=10)
        self.assertEqual(self.fit(10000, 8192, route=OTHER), 8192)
        size = lambda name, original: 20 if name == OTHER else 1000
        self.assertEqual(self.fit(size, 8192, route=""), 20)
        for window in ((2, 0, 0), (1, 0, 1), (1, 5, 0)):
            with patch.object(ai, "_window", return_value=window):
                self.assertEqual(self.fit(size, 8192, route=""), 0)
        self.assertEqual(self.fit(20, 8192, route=OTHER, remaining_micros=35), 0)
        self.assertEqual(self.fit(20, 8192, route=OTHER, remaining_micros=36), 16)
        self.assertEqual(self.fit(20, 8192, route=OTHER, remaining_micros=36, minimum=17), 0)
        self.assertEqual(self.fit(50, route=fixture.FIRST, remaining_micros=0), 1024)
        for bad in (True, 15, 8193, 1.5):
            with self.assertRaises(ValueError):
                self.fit(1, bad, route=OTHER)

    def test_fixed_requests_still_hold_without_reducing_the_requested_limit(self):
        self.grant(budget_micros=800)
        with patch.object(agent_models, "complete", return_value=("Checked.", (4, 2))) as send:
            self.assertEqual(self.f.invoke("one", route=BASE, output_limit=1024)["state"], "held")
            send.assert_not_called()
            first = self.f.invoke("one", route=BASE, output_limit=16)
            self.assertEqual(first["state"], "completed")
            self.assertEqual(send.call_args.kwargs["limit"], 16)
            self.assertEqual(self.f.invoke("one", route=BASE, output_limit=16), first)
            with self.assertRaises(ValueError):
                self.f.invoke("one", route=BASE, output_limit=17)
            send.assert_called_once()

    def test_flexible_quote_keeps_nominal_limits_and_prices_each_route_once(self):
        self.grant(budget_micros=100, output_rate=2000)
        self.grant(OTHER, budget_micros=500)
        self.grant("openai:cheap", payer="someone-else", input_rate=1, output_rate=1)
        ai.prefer(self.db, "alice", route=BASE, now=10)
        sizes = {BASE: 20, OTHER: 15}
        def quote(**extra):
            seen = []
            def size(name, original):
                self.assertEqual(original, BASE)
                seen.append(name)
                return sizes[name]
            chosen = ai.choose(self.db, "alice", now=10, input_bound=size, context="private", **extra)
            self.assertCountEqual(seen, sizes)
            return chosen

        fixed = quote()
        self.assertFalse(fixed["available"])
        automatic = quote(minimum_output=16)
        self.assertEqual((automatic["route"], automatic["output_limit"], automatic["reserve_micros"]),
                         (OTHER, 85, 100))
        self.assertFalse(quote(output_limit=86)["available"])
        same = quote(output_limit=85)
        self.assertEqual({**same, "output_limit": 85}, automatic)
        self.assertEqual(quote(), fixed)
        self.assertNotIn("output_limit", same)
        for constraint in (dict(route=BASE), dict(match_structure=True), dict(for_decision=True)):
            selected = quote(minimum_output=16, **constraint)
            self.assertEqual((selected["route"], selected["output_limit"]), (BASE, 40))
        self.assertEqual(quote(minimum_output=16, remaining_micros=36)["output_limit"], 21)
        self.assertFalse(quote(minimum_output=22, remaining_micros=36)["available"])
        self.assertFalse(quote(minimum_output=86)["available"])
        self.assertEqual(self.db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 0)

    def test_flexible_peer_quote_matches_fixed_choices_and_never_waives_a_receipt(self):
        self.grant(budget_micros=240, peer_calls=2, peer_budget_micros=66, output_rate=1500)
        self.grant(OTHER, budget_micros=220, peer_calls=1, peer_budget_micros=55)
        ai.prefer(self.db, "alice", route=BASE, now=10)
        def quote(limit, **extra):
            return ai.choose(self.db, "alice", context="private", peer_reply=True, now=10,
                             input_bound=10, output_limit=limit, **extra)
        affordable = [n for n in range(16, 97) if quote(n)["available"]]
        for maximum in range(16, 97):
            selected = quote(maximum, minimum_output=16)
            self.assertEqual(selected["output_limit"], min(maximum, max(affordable)))
            self.assertEqual(selected, dict(quote(selected["output_limit"]), output_limit=selected["output_limit"]))
        self.db.execute("""INSERT INTO agent_model_runs(actor, request_id, payer, started, state, reserve)
            VALUES ('alice','prior','team',1,'unknown',1)""")
        self.assertEqual(quote(96), quote(96, minimum_output=16))
        self.assertIn("Reconcile", quote(96, minimum_output=16)["reason"])
