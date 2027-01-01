"""Actual offline model input at the final bounded private-context boundary."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent_context, agent_inference, agent_models, agent_recall
from studio.agent import Agent
from tests import test_agent_practice_history_provenance as practice
from tests.native_work_fixture import NativeMemoryFixture, actual_functions


class FinalContextBytes(TestCase):
    def setUp(self):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.agent = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "agent", "Reader")
        self.agent.memory(enabled=True, profile="Private working profile. " * 44)
        with self.agent.store(write=True) as db:
            agent_inference.grant(db, self.agent.actor, route=practice.ROUTE, payer="own", calls=12, private=True)
        self.incoming, self.outgoing = practice.seed_messages(self.agent)
        self.note = self.agent.remember("Selected original technical notes. " + "Detail item. " * 500)
        _, work = practice.seed_practice(self.agent)
        with self.agent.store() as db:
            step, = db.execute("SELECT step FROM checkpoints WHERE goal=? AND phase='tool'", (work,)).fetchone()
            self.tool = agent_recall.work_observation_id(work, step)
        self.earlier = self.agent.goal("Unrelated prior work")
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=practice.response("answer", "Actual earlier model text. " * 90)):
            self.assertEqual(self.agent.run(goal=self.earlier, route=practice.ROUTE, decide=True)["state"], "completed")

    def selected(self, size, *, raw=False, ambient=False, partial=False):
        a = self.agent
        ids = [self.note, self.incoming, self.outgoing, self.tool]
        selector = dict(query="", cursor="", open=ids)
        with a.store() as db:
            page, pin = agent_recall.capture_page(db, a, selector)
        goal = a.goal("Current investigation", text="Current work detail. " * (size // 21),
                      loop=dict(route=practice.ROUTE, effort="low", steps=3, budget_micros=0))
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=practice.response("reconsider", selector)) as model:
            self.assertEqual(a.run(goal=goal, steps=1)["state"], "ready")
            model.assert_called_once()

        def inspect(prompt, kw):
            self.assertLessEqual(len(prompt.encode()), 64000)
            body = json.loads(prompt)
            brief="Current work detail. " * (size // 21)
            if partial:
                start,end,total=body["brief"]["range"]
                self.assertEqual((start,total),(0,len(brief)))
                self.assertEqual(body["brief"]["text"],brief[:end])
                self.assertTrue(body["brief"]["excerpt"])
            else:
                self.assertEqual(body["brief"],brief)
            context = body.get("your_memory", {})
            if raw:
                self.assertEqual(body["local_history"], page)
                self.assertFalse(context)
                self.assertNotIn("remember_reflection", actual_functions(kw))
            else:
                cards = [card for card in context["reminders"] if card["kind"] == "history"]
                self.assertEqual([card["source_id"] for card in cards], ids)
                self.assertEqual([card["record"] for card in cards], page["items"])
                self.assertEqual(cards[-1]["source_kind"], "tool_result")
                self.assertEqual(cards[1]["direction"], "incoming")
                self.assertEqual(cards[2]["direction"], "outgoing")
            self.assertEqual(self.earlier in {row["id"] for row in context.get("recent_observations", ())}, ambient)
            if ambient:
                earlier,=[r for r in context["recent_observations"] if r["id"]==self.earlier]
                self.assertIs(earlier.get("excerpt"),True)
            self.assertEqual(kw.get("instructions","").count(agent_context.HISTORY_HINT),1)

        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=practice.response("answer", "Checked.")) as model:
            result = Agent(a.path).run(goal=goal, steps=1)
            self.assertEqual(result["state"], "completed")
            model.assert_called_once()
            inspect(model.call_args.args[1], model.call_args.kwargs)
        with Agent(a.path).store() as db:
            sources, = db.execute("SELECT sources FROM agent_iteration_context WHERE goal=? AND step=1", (goal,)).fetchone()
            self.assertTrue(set(ids) <= json.loads(sources)["local_records"].keys())
            self.assertTrue(agent_recall.iteration_receipt(db, goal))
            self.assertEqual(agent_recall.restore_page(db, a, selector, pin), page)
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          side_effect=AssertionError("No second provider call.")):
            self.assertEqual(Agent(a.path).run(goal=goal), result)

    def test_room_for_ambient_and_explicit_history(self):
        self.selected(52000, ambient=True)

    def test_explicit_history_precedes_ambient_at_final_byte_bound(self):
        self.selected(54000)

    def test_original_exact_page_survives_when_reminder_wrapper_cannot_fit(self):
        self.selected(56000, raw=True)

    def test_an_explicit_page_precedes_repeating_the_full_brief(self):
        self.selected(57000, raw=True, partial=True)

    def test_ordinary_work_keeps_actual_part_of_the_recent_window_and_marks_omission(self):
        for decide in (False, True):
            with self.subTest(decide=decide):
                objective = "Current investigation. " + "Detail. " * 400
                brief = "Brief detail. " * (59000 // 14)
                goal = self.agent.goal(objective, text=brief)
                with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                                  return_value=practice.response("answer", "Checked.")) as model:
                    result = self.agent.run(goal=goal, route=practice.ROUTE, decide=decide)
                    self.assertEqual(result["state"], "completed")
                    model.assert_called_once()
                    _, prompt = model.call_args.args[:2]
                    kwargs = model.call_args.kwargs
                self.assertLessEqual(len(prompt.encode()), 64000)
                body = json.loads(prompt)
                if decide:
                    self.assertEqual((body["objective"], body["brief"]), (objective, brief))
                else:
                    self.assertEqual(body["request"], objective.rstrip() + "\n" + brief)
                recent = body["your_memory"]["recent_observations"]
                self.assertTrue(recent)
                self.assertTrue(any(row["source"] == "work" for row in recent))
                self.assertIn(agent_context.HISTORY_HINT, kwargs["instructions"])

    def test_inherited_conversation_keeps_original_and_fits_available_recent_records(self):
        from types import SimpleNamespace
        from studio import agent_local, agent_reflection
        from studio.agent_store import encode
        body = dict(subject="Follow up", message="Current request",
                    page="Current requested material. " * 2250,
                    your_memory=dict(reminders=[], profile="Current profile"))
        with self.agent.store() as db:
            prompt, instructions, _, frame = agent_reflection.augment(
                db, agent_local.now(), encode(body), "guide", {}, goal="", frame=None,
                decision=SimpleNamespace(conversation=True), preview=True, route=practice.ROUTE)
            self.assertLessEqual(len(prompt.encode()), 64000)
            packet = json.loads(prompt)
            rows = packet["your_memory"].pop("recent_observations")
            self.assertEqual(packet, body)
            self.assertTrue(rows)
            self.assertIn(agent_context.HISTORY_HINT, instructions)
            self.assertEqual(tuple(rows), frame.recent_observations)
            self.assertEqual({row["id"] for row in rows}, frame.recent_pins.keys())
            for ident, pin in frame.recent_pins.items():
                self.assertEqual(agent_recall.record_pin(db, ident, self.agent), pin)

    def profile_decision(self, quotes, expected, *, discard=None, completion="completed"):
        from studio import agent_reflection
        objective = "Practice from supplied examples. " + "Detail. " * 490
        brief = "Documentation. " * (58000 // 15) + '"' * quotes
        goal = self.agent.goal(objective, text=brief, examples=practice.EXAMPLES)
        contexts = []
        original = agent_reflection.augment

        def capture(*args, **kwargs):
            result = original(*args, **kwargs)
            contexts.append(result)
            return result

        def respond(route, prompt, **kwargs):
            if discard:
                self.agent.consume_observations([discard], retain=False)
            return practice.response("answer", "Checked.")

        with patch.object(agent_reflection, "augment", side_effect=capture), \
             patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, side_effect=respond) as model:
            result = self.agent.run(goal=goal, route=practice.ROUTE, decide=True, steps=1)
            model.assert_called_once()
        self.assertEqual(result["state"], completion)
        if completion == "failed":
            self.assertEqual(result["reason"], "Personal context changed before completion.")
        actual = model.call_args.args[1]
        prompt, guide, _, frame = contexts[-1]
        self.assertEqual(actual, prompt)
        self.assertLessEqual(len(actual.encode()), 64000)
        packet = json.loads(actual)
        self.assertEqual((packet["objective"], packet["brief"]), (objective, brief))
        rows = packet.get("recent_observations", [])
        self.assertEqual([row["id"] for row in rows], expected)
        self.assertEqual(tuple(rows), frame.recent_observations)
        self.assertEqual(set(frame.recent_pins or {}), set(expected))
        self.assertEqual(agent_context.HISTORY_HINT in guide, len(expected) < 2)
        self.assertFalse(frame.source)
        self.assertNotIn("your_memory", packet)
        self.assertNotIn("Selected original technical notes.", actual)
        self.assertNotIn("Actual earlier model text.", actual)
        self.assertNotIn(self.tool, actual)
        if discard:
            with self.agent.store() as db:
                self.assertIsNone(agent_recall.record_pin(db, discard, self.agent))

    def test_profile_only_room_for_all_observations_does_not_open_the_notebook(self):
        self.profile_decision(600, [self.incoming, self.outgoing])

    def test_profile_only_discard_of_unshown_observation_does_not_revoke_paid_answer(self):
        self.profile_decision(800, [self.outgoing], discard=self.incoming)

    def test_profile_only_shown_source_withdrawal_still_revokes_answer(self):
        self.profile_decision(800, [self.outgoing], discard=self.outgoing, completion="failed")

    def test_profile_only_when_no_observations_fit_has_no_unseen_pins(self):
        self.profile_decision(900, [])

    def test_newest_nonfitting_record_does_not_hide_older_fitting_signed_source(self):
        from types import SimpleNamespace
        from studio import agent_local, agent_reflection
        from studio.agent_store import encode
        other = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "agent", "Reader")
        other.memory(enabled=True)
        with other.store(write=True) as db:
            agent_inference.grant(db, other.actor, route=practice.ROUTE, payer="own", calls=12, private=True)
        incoming, outgoing = practice.seed_messages(other, outgoing_text="Longer retained factual outcome. " * 40)
        body = dict(subject="Current", message="Current", page="",
                    your_memory=dict(reminders=[], profile="Existing"))
        body["page"] = "x" * (63600-len(encode(body).encode()))
        with other.store() as db:
            records, _, _ = agent_reflection._recent(db, practice.ROUTE)
            self.assertEqual([row["id"] for row in records], [incoming, outgoing])
            project = lambda rows: encode(dict(body, your_memory=dict(body["your_memory"], recent_observations=list(rows))))
            self.assertLessEqual(len(project(records[:1]).encode()), 64000)
            self.assertGreater(len(project(records[1:]).encode()), 64000)
            prompt, guide, _, frame = agent_reflection.augment(
                db, agent_local.now(), encode(body), "guide", {}, goal="", frame=None,
                decision=SimpleNamespace(conversation=True), preview=True, route=practice.ROUTE)
            self.assertEqual(prompt, project(records[:1]))
            self.assertEqual(tuple(records[:1]), frame.recent_observations)
            self.assertEqual(frame.recent_pins, {incoming: agent_recall.record_pin(db, incoming, other)})
            self.assertIn(agent_context.HISTORY_HINT, guide)

    def test_actual_last_call_forecast_fits_after_optional_context(self):
        self.last_call_forecast(implicit=False)

    def test_actual_replanned_last_call_forecast_fits_after_optional_context(self):
        self.last_call_forecast(implicit=True)

    def last_call_forecast(self,*,implicit):
        from studio import agent_reflection
        other = Agent.create(Path(self.enterContext(TemporaryDirectory())) / "agent", "Reader")
        other.memory(enabled=True, profile="Private working profile. " * 44)
        with other.store(write=True) as db:
            agent_inference.grant(db, other.actor, route=practice.ROUTE, payer="own", calls=1, private=True)
        if implicit:
            other.prefer(practice.ROUTE)
        route="" if implicit else practice.ROUTE
        practice.seed_messages(other)
        objective = ("Detail. " * 488)[:3900]
        brief = ("Brief. " * 9000)[:58500]
        goal = other.goal(objective, text=brief)
        frames = []
        original = agent_reflection.augment

        def capture(*args, **kwargs):
            result = original(*args, **kwargs)
            frames.append(result)
            return result

        with patch.object(agent_reflection, "augment", side_effect=capture), \
             patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          return_value=practice.response("answer", "Checked.")) as model:
            result = other.run(goal=goal, route=route, decide=True)
            self.assertEqual(result["state"], "completed")
            model.assert_called_once()
        actual = model.call_args.args[1]
        packet = json.loads(actual)
        self.assertEqual((packet["objective"], packet["brief"]), (objective, brief))
        self.assertLessEqual(len(actual.encode()), 64000)
        self.assertEqual(packet["last_call_now"], [practice.ROUTE])
        self.assertEqual(packet["affordable_now"], {practice.ROUTE: 1})
        self.assertIn(agent_context.HISTORY_HINT, model.call_args.kwargs["instructions"])
        self.assertEqual(len(frames), 2)
        final = frames[-1][3]
        rows = packet["your_memory"].get("recent_observations", [])
        self.assertEqual(tuple(rows), final.recent_observations)
        self.assertEqual({r["id"] for r in rows}, set(final.recent_pins or {}))
        with other.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0], 1)
        with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture,
                          side_effect=AssertionError("No duplicate reservation.")):
            self.assertEqual(Agent(other.path).run(goal=goal, route=route, decide=True), result)

    def test_raw_exact_page_never_offers_unshown_numbered_reflection_references(self):
        from types import SimpleNamespace
        from studio import agent_reflection
        contexts = []
        original = agent_reflection.augment

        def capture(*args, **kwargs):
            result = original(*args, **kwargs)
            contexts.append(result)
            return result

        with patch.object(agent_reflection, "augment", side_effect=capture):
            self.selected(56000, raw=True)
        prompt, instructions, schema, frame = contexts[-1]
        self.assertTrue(frame.source and frame.cards)
        self.assertNotIn("your_memory", json.loads(prompt))
        self.assertEqual([c["view"]["source_id"] for c in frame.cards],
                         [self.note, self.incoming, self.outgoing, self.tool])
        with self.agent.store() as db:
            _, _, functions = agent_inference._private_response(
                db, prompt, instructions, schema, (), frame, ordinary=False,
                personal=SimpleNamespace(remember_own_text=True), native=True)
        reflection, = functions
        self.assertEqual(reflection["name"], "remember_reflection")
        self.assertNotIn("used", reflection["parameters"]["properties"])
        self.assertNotIn("replaces", reflection["parameters"]["properties"])
