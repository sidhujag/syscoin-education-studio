"""Primary routes through real organization turns, scoped owner Start and isolated adapters."""
from dataclasses import replace
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_models, cloud_anthropic, org_dispatch, org_primary, org_routes
from studio import org_runtime, org_sessions, org_store as store
from tests import test_cloud_routes as fixtures, test_cloud_infer as worker
from tests import test_cloud_anthropic as messages


BASE = "openai:" + worker.MODEL
ALT = replace(fixtures.LAB, private=True, primary=True, initial=True)


def choice(route, **fields):
    return dict(dict(route=route, context="current", effort="low", lookup=False, delegate=False,
                     scope="objective"), **fields)


class Primary(TestCase):
    def setUp(self):
        self.j = fixtures.RouteTests()
        self.addCleanup(self.j.doCleanups)
        self.j.setUp()
        self.f, self.s = self.j.f, self.j.swarm
        self.s.org_routes = (ALT,)
        self.calls = []
        self.answer = worker.END
        self.change = None
        self.counts = dict(input_tokens=47, output_tokens=32)
        self.s.org_inference_adapters = {"lab": replace(self.j.driver, primary=self.respond)}
        self.f.replies = [worker.http.response(worker.END)]*5

    def respond(self, **fields):
        self.calls.append(fields)
        if self.change:
            self.change()
        return json.dumps(self.answer), self.counts

    def open(self, write=False):
        return store.database(self.f.path, write=write)

    def send(self, member="coordinator"):
        self.f.f.now += 6
        return self.f.send(6, member=member)[-1]

    def inspect(self, member="coordinator"):
        with self.open() as db:
            return org_routes.inspect_primary(db, self.s, member, self.f.f.now)

    def prefer(self, route, **fields):
        with self.open(True) as db:
            org_primary.prefer(db, self.s, "coordinator", self.f.f.now, route=route, **fields)

    def test_private_calendar_uses_current_primary_without_advancing_agenda(self):
        from studio import org_calendar_updates

        self.j.start(ALT, budget=6)
        self.send()
        now = self.f.f.now + 30
        changes = [dict(change="cancelled", title="Release call")]
        self.s.org_calendar = lambda db, actor, at: dict(state="checked", invitations=[], recent_changes=changes)
        self.answer = dict(messages=[dict(to="owner", subject="Release call", body="The release call was cancelled.")])
        with self.open(True) as db:
            db.execute("UPDATE org_minds SET next_at=?,review_at=0", (now + 3600,))
            org_calendar_updates.queue(db, "coordinator", now)
        self.f.f.now = now + 1
        self.assertTrue(org_runtime.process_one(self.s, clock=lambda: self.f.f.now))
        self.assertEqual(len(self.calls), 2)
        self.assertEqual(self.f.routes, [])
        request = self.calls[-1]
        self.assertEqual((request["model"], request["effort"]), (ALT.model, "low"))
        self.assertEqual(json.loads(request["prompt"])["calendar_changes"], changes)
        self.assertEqual(self.f.rows()[-1]["status"], "completed")
        with self.open() as db:
            self.assertEqual(db.execute("SELECT next_at FROM org_minds WHERE id='coordinator'").fetchone()[0],
                             now + 3600)
            self.assertEqual([r[0] for r in db.execute("SELECT body FROM org_events WHERE kind='owner_update'")],
                             [self.answer["messages"][0]["body"]])

    def test_full_alternate_before_any_award_then_next_turn_and_restart(self):
        self.j.start(ALT, budget=6)
        self.assertEqual(self.inspect()["route"], ALT.id)
        self.assertEqual(self.inspect("engineering")["route"], BASE)
        self.answer = dict(worker.END, next_inference=choice(BASE, effort="medium", scope="next"))
        first = self.send()
        self.assertEqual((first["status"], first["model"], first["input_tokens"]), ("completed", ALT.model, 47))
        self.assertEqual(self.f.routes, [])
        self.assertEqual(self.calls[0]["sector"], "studio")
        self.assertIn("Check this private draft", self.calls[0]["prompt"])
        self.assertGreater(len(self.calls[0]["prompt"]), 3000)
        store.init(self.f.path, self.f.f.now)
        self.assertEqual(self.inspect()["route"], BASE)
        second = self.send()
        self.assertEqual((second["status"], second["model"], second["effort"]), ("completed", worker.MODEL, "medium"))
        self.assertNotIn("tools", self.f.wire()[0])
        self.assertNotIn("last_moves", json.dumps(self.f.wire()[0]["input"]))
        self.assertEqual(self.inspect()["route"], ALT.id)
        self.answer = worker.END
        self.assertEqual(self.send()["model"], ALT.model)
        self.assertEqual(self.send("engineering")["model"], worker.MODEL)
        self.assertEqual(self.f.routes, ["studio", "engineering"])
        self.assertEqual([r["route"] for r in self.inspect()["recent"]], [ALT.id, BASE, ALT.id])
        with self.open() as db:
            self.assertEqual(org_runtime.allowance(db, self.f.f.now)["calls"], 4)
            self.assertIsNone(org_routes.reviewed(db, self.s, "coordinator", self.f.f.now))

    def test_policy_before_first_call_lookup_without_child_then_restore(self):
        self.j.start(ALT, budget=6)
        self.prefer(BASE, effort="high", lookup=True)
        self.assertEqual(self.send()["model"], worker.MODEL)
        tools = [r["name"] for r in self.f.wire()[0]["tools"] if "name" in r]
        self.assertIn("search_studio", tools)
        self.assertNotIn("infer", tools)
        self.assertEqual(self.f.reserved, [(1, 1)])
        with self.open(True) as db:
            self.assertTrue(org_primary.undo(db, "coordinator", self.f.f.now))
        self.assertEqual(self.send()["model"], ALT.model)

    def test_opt_in_delegate_uses_separate_grant_and_only_three_calls(self):
        self.j.start(ALT, budget=3)
        self.prefer(BASE, effort="medium", lookup=True, delegate=True)
        rows = self.j.send(ALT)
        self.assertEqual([r["status"] for r in rows], ["completed"] * 3, rows)
        self.assertEqual([r["route"] for r in self.inspect()["recent"]], [BASE, ALT.id, BASE])
        self.assertEqual(self.calls, [])
        self.assertEqual(len(self.j.local), 1)
        self.assertNotIn("messages", self.j.local[0])
        self.assertEqual(self.f.reserved, [(1, 2), (3, 0)])
        self.assertEqual(self.j.reserved, [(2, 1)])
        self.assertFalse(org_runtime.process_one(self.s, clock=lambda: self.f.f.now + 120))
        self.assertEqual(len(self.f.wire()), 2)

    def test_child_cannot_widen_inherited_openai_effort(self):
        limited = replace(ALT, provider="openai", model="limited", efforts=("low",))
        self.s.org_routes = (limited,)
        self.j.start(limited, budget=3)
        self.f.replies = [worker.invocation(dict(worker.PROMPT, route="", effort="high"))]
        rows = self.f.send()
        self.assertEqual([r["charged"] for r in rows], [1, 0])
        self.assertEqual(len(self.f.wire()), 1)
        self.assertEqual(self.f.wire()[0]["reasoning"]["effort"], "low")

    def test_rejected_preference_preserves_one_turn_override(self):
        self.j.start(ALT, budget=6)
        self.prefer(BASE, scope="next")
        with self.open(True) as db:
            for invalid in (dict(scope="measured"), dict(effort="high"), dict(lookup=True), dict(delegate=True)):
                with self.assertRaises(ValueError):
                    org_primary.prefer(db, self.s, "coordinator", self.f.f.now, route=ALT.id, **invalid)
        self.assertEqual(self.send()["model"], worker.MODEL)
        self.assertEqual(self.inspect()["route"], ALT.id)

    def test_no_free_promotion_or_implicit_private_grant(self):
        for key in ("primary", "initial", "private"):
            with self.assertRaises(ValueError):
                replace(fixtures.LAB, **{key: True})
        self.s.org_inference_adapters = {"lab": self.j.driver}
        self.assertIsNone(self.j.settings())
        self.s.org_routes = (fixtures.LAB,)
        self.j.start(fixtures.LAB, budget=6)
        with self.assertRaises(ValueError):
            self.prefer(ALT.id)
        self.assertEqual(self.send()["model"], worker.MODEL)
        self.assertNotIn("next_inference", self.f.wire()[0]["text"]["format"]["schema"]["properties"])

    def test_owner_did_not_approve_and_stop_then_new_start(self):
        self.j.control("start", budget=6)
        self.assertEqual(self.send()["model"], worker.MODEL)
        self.j.control("stop")
        self.j.start(ALT, budget=6)
        self.assertEqual(self.send()["model"], ALT.model)
        self.j.control("stop")
        self.assertEqual(self.inspect()["route"], BASE)
        self.j.control("start", budget=6)
        self.assertEqual(self.send()["model"], worker.MODEL)
        self.assertEqual(len(self.calls), 1)

    def test_pin_prevents_changed_provider_stale_reply_or_automatic_fallback(self):
        self.j.start(ALT, budget=6)
        self.answer = dict(worker.END, next_inference=choice(BASE))
        self.change = lambda: setattr(self.j, "online", False)
        result = self.send()
        self.assertEqual((result["status"], result["output_tokens"]), ("interrupted", 32))
        self.assertFalse(self.inspect()["available"])
        with self.open() as db:
            self.assertEqual(org_routes.effective(db, self.s, "coordinator", self.f.f.now), ("", ""))
            self.assertIn("coordinator", org_primary.unavailable(db, self.s, self.f.f.now))
        self.assertEqual(self.f.routes, [])
        self.j.online = True
        self.assertEqual(self.inspect()["route"], ALT.id)

    def test_lost_response_is_held_across_restart(self):
        self.j.start(ALT, budget=6)

        def timeout():
            raise TimeoutError("Do not expose provider error text.")

        self.change = timeout
        row = self.send()
        self.assertEqual((row["status"], row["charged"]), ("failed", 1))
        store.init(self.f.path, self.f.f.now)
        with self.open() as db:
            self.assertIn("coordinator", org_dispatch.blocked(db))
            self.assertNotIn("Do not expose", " ".join(db.iterdump()))
        self.assertFalse(self.f.routes)
        self.assertEqual(len(self.calls), 1)

    def test_malformed_payload_with_receipt_is_measured(self):
        self.j.start(ALT, budget=6)
        self.answer = {"title": "Looks fine"}
        row = self.send()
        self.assertEqual((row["status"], row["input_tokens"]), ("failed", 47))
        self.assertFalse(self.f.routes)

    def test_objective_costs_distinguish_zero_and_late_price(self):
        from studio import org_expenses
        self.j.start(ALT, budget=6)
        self.counts.update(cost_micros=0)
        self.send()
        self.counts.pop("cost_micros")
        late = self.send()
        stats, = self.inspect()["measurements"]
        self.assertEqual((stats["attempts"], stats["known_micros"], stats["missing_prices"]), (2, 0, 1))
        with self.open(True) as db:
            for _ in range(2):
                org_expenses.settle(db, self.f.f.now, "turn:" + str(late["id"]), 210)
        recent = self.inspect()
        self.assertEqual(recent["measurements"][0]["known_micros"], 210)
        self.assertEqual([row["cost_micros"] for row in recent["recent"]], [210, 0])

    def test_blind_score_drives_preference_until_withdrawn(self):
        self.j.start(ALT, budget=6)
        self.prefer(BASE)
        self.prefer(ALT.id, scope="next")
        with self.open(True) as db:
            question = store.event(db, self.f.f.now, "owner", "message", "Check", "What is 17 times 4?",
                                   peer="coordinator", notify=True)
            with self.assertRaises(ValueError):
                org_primary.benchmark(db, "coordinator", question, expected="68", reviewer="coordinator")
            org_primary.benchmark(db, "coordinator", question, expected=worker.END["report"])
        self.assertEqual(self.f.send(6, urgent=False)[-1]["status"], "completed")
        self.assertNotIn(worker.END["report"], self.calls[0]["prompt"])
        score, = self.inspect()["measurements"]
        self.assertEqual((score["checked"], score["passed"], score["route"]), (1, 1, ALT.id))
        self.assertEqual(self.inspect()["route"], BASE)
        self.f.replies[0] = worker.http.response(dict(worker.END, next_inference=choice(ALT.id, scope="measured")))
        self.assertEqual(self.send()["status"], "completed")
        self.assertIn("recent_primary_calls", json.dumps(self.f.wire()[0]["input"]))
        self.assertEqual(self.inspect()["route"], ALT.id)
        with self.open(True) as db:
            org_primary.withdraw(db, question)
        store.init(self.f.path, self.f.f.now)
        self.assertEqual(self.inspect()["route"], BASE)
        self.assertFalse(any(row["checked"] for row in self.inspect()["measurements"]))

    def test_primary_anthropic_never_uses_a_studio_key(self):
        entry = replace(messages.ROUTE, primary=True, private=True, initial=True)
        self.s.org_routes = (entry,)
        self.s.org_inference_adapters = {"anthropic": cloud_anthropic.adapter((entry,), messages.ENV)}
        self.j.start(entry, budget=6)
        data = messages.message(content=[dict(type="thinking", thinking="hidden-test"),
                                        dict(type="text", text=json.dumps(worker.END))])
        with patch.object(agent_models, "HTTPSConnection") as connection:
            http = connection.return_value
            http.getresponse.return_value = worker.http.reply(data)
            outcome = self.send()
            self.assertEqual((outcome["status"], outcome["input_tokens"]), ("completed", 12))
            http.request.assert_called_once()
            self.assertEqual(http.request.call_args.args, ("POST", "/v1/messages"))
            headers = http.request.call_args.kwargs["headers"]
            self.assertEqual(headers["Authorization"], "Bearer "+messages.KEY)
            payload = json.loads(http.request.call_args.kwargs["body"])
            self.assertIn("next_inference", payload["system"])
            self.assertEqual(payload["model"], messages.MODEL)
            self.assertEqual(payload["max_tokens"], 3400)
            self.assertEqual(len(payload["messages"]), 1)
            self.assertNotIn("tools", payload)
        self.assertFalse(self.f.routes)
        with self.open() as db:
            saved = " ".join(db.iterdump())
            self.assertNotIn("hidden-test", saved)
            self.assertNotIn(messages.KEY, saved)

    def test_managed_evaluation_preserves_its_own_authorized_model(self):
        self.j.start(ALT, budget=6)
        with self.open(True) as db:
            org_sessions.configure(db, self.f.f.now, dict(revision=0, daily=100, model=worker.MODEL,
                key_revision=self.j.rev, confirm_spend=True), model=worker.MODEL, key_revision=self.j.rev)
        self.answer = dict(worker.END, task=dict(kind="check", title="Local guide test", helpers=0, cents=5,
                              brief="Test the public example.", effort="", verify="", targets=[]))
        row = self.send()
        self.assertEqual(row["status"], "completed", row)
        self.assertEqual(json.loads(self.calls[0]["prompt"])["session_offer"]["remaining_cents"], 100)
        with self.open() as db:
            job = db.execute("SELECT * FROM org_sessions").fetchone()
            self.assertIsNotNone(job)
            self.assertEqual((job["model"], job["state"], job["cents"]), (worker.MODEL, "queued", 5))
        self.assertFalse(self.f.routes)

    def test_loopback_requires_explicit_port_alias_and_low_effort(self):
        route = replace(ALT, provider="llama", efforts=("low",))
        self.s.org_routes = (route,)
        env = {"CLOUD_LLAMA_MODEL": route.model, "CLOUD_LLAMA_PORT": "8081"}
        self.assertIsNone(org_primary.llama((route,), {}))
        self.assertIsNone(org_primary.llama((replace(route, efforts=("high",)),), env))
        self.s.org_inference_adapters = {"llama": org_primary.llama((route,), env)}
        self.j.start(route, budget=6)
        with patch.object(agent_models, "HTTPConnection") as connection:
            http = connection.return_value
            answer = dict(role="assistant", content=json.dumps(worker.END))
            doc = dict(model=route.model, choices=[dict(finish_reason="stop", message=answer)],
                       usage=dict(prompt_tokens=17, completion_tokens=27))
            http.getresponse.return_value = worker.http.reply(doc)
            self.assertEqual(self.send()["status"], "completed")
            connection.assert_called_once_with("127.0.0.1", 8081, timeout=230)
            self.assertNotIn("Authorization", http.request.call_args.kwargs["headers"])
            env["CLOUD_LLAMA_PORT"] = "8082"
            self.assertFalse(self.inspect()["available"])
        self.assertFalse(self.f.routes)
