"""Personal decisions on SQLite, real Wasm, synthetic Responses and llama transports."""
from tests.provide_fixture import current_question
from tests.agent_fixture import operator_directory
from tests import seeded_roster
from importlib.util import find_spec
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, skipUnless
from unittest.mock import patch

from studio import agent_decisions as decisions, agent_local, agent_inference as ai, agent_models, agent_relay, client_provider
from studio import source_ref
from studio.agent import Agent
from studio.agent_connector import Studio
from tests import provider_fixtures as http
from tests.native_work_fixture import NativeMemoryFixture


LLAMA, OPENAI = "llama:local-test", "openai:test-chat"
OBJECTIVE = "Which package failed?"
CASES = [dict(input="a crate[zip] @1", output="zip"), dict(input="b crate[second]!2", output="second")]
LOG = "Build 1 passed.\nBuild failed on crate[stdio] source.rs"
ENGINE = skipUnless(find_spec("wasmtime"), "Install the local tools extra")


class Decisions(TestCase):
    def setUp(self, *, path=None):
        for target in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(target, side_effect=AssertionError("Offline only.")))
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.a = Agent.create(path or self.root / "builder", "Builder")
        self.llama = self.enterContext(patch.object(agent_models, "HTTPConnection")).return_value
        self.remote = self.enterContext(patch.object(client_provider, "HTTPSConnection")).return_value
        self.grant()

    def grant(self, **changes):
        with self.a.store(write=True) as db:
            ai.grant(db, self.a.actor, **dict(dict(route=LLAMA, private=True), **changes))

    def reply(self, action, body="Ready.", during=None, **fields):
        payload = dict(dict(action=action, text=body, next="keep"), **fields)
        def response():
            if during:
                during()
            if not json.loads(self.llama.request.call_args.kwargs["body"]).get("tools"):
                message=dict(role="assistant",content=json.dumps(payload));finish="stop"
            else:
                message=dict(role="assistant",content=""); finish="tool_calls"
                if action in ("answer","propose"):
                    message["content"]=body
                    if payload.get("next","keep")!="keep":
                        name,args="prefer_next_model",dict(route_effort=payload["next"])
                    else:
                        name,args=None,None;finish="stop"
                elif action in ("clarify","decline"):
                    name,key=("request_input","question") if action=="clarify" else ("stop_goal","reason")
                    args={key:body}
                else:
                    name,args="work_tool",dict(choice=action,**{k:v for k,v in payload.items() if k!="action"})
                if name:
                    message["tool_calls"]=[dict(id="fixture-call",type="function",function=dict(name=name,arguments=json.dumps(args)))]
            return http.reply(dict(model="local-test",choices=[dict(finish_reason=finish,message=message)],
                usage=dict(prompt_tokens=27,completion_tokens=12)))
        self.llama.getresponse.side_effect = response

    def decide(self, goal, **kw):
        return decisions.decide(self.a, goal, route=LLAMA, **kw)

    def test_scheduled_decision_uses_ordinary_prompt_for_pinned_context(self):
        self.grant(payer="personal", calls=2)
        self.a.prefer(LLAMA, effort="low")
        selected = self.a.remember("Inspect the upload first.")
        self.a.remember("Unrelated private note.")
        for context, notes in (("minimal", []), ("private", [selected])):
            goal = self.a.goal(OBJECTIVE, text=LOG, context=context, memories=notes)
            with patch.object(agent_models, "complete", new_callable=NativeMemoryFixture, return_value=("stdio", (10, 4))) as model:
                result = Agent(self.a.path).run(decide=True)
                self.assertEqual((result["state"], result["goal"]), ("completed", goal))
                self.assertEqual(self.a.run()["state"], "idle")
                self.assertEqual(Agent(self.a.path).run(goal=goal, decide=True), result)
            model.assert_called_once()
            route, prompt = model.call_args.args
            self.assertEqual((route, model.call_args.kwargs["effort"]), (LLAMA, "low"))
            self.assertIsNone(model.call_args.kwargs["schema"])
            self.assertEqual("Inspect the upload first." in prompt, bool(notes))
            self.assertNotIn("Unrelated private note.", prompt)
            with self.a.store() as db:
                run = db.execute("SELECT payer,scope FROM agent_model_runs WHERE usage_ref=?",
                                 (result["receipt"]["usage_ref"],)).fetchone()
                self.assertEqual(tuple(run), ("personal", context))
        self.a.goal("Another build", text=LOG, context="minimal")
        self.assertEqual(self.a.run(decide=True)["state"], "held")
        self.llama.request.assert_not_called()

    def test_ordinary_preference_needs_its_original_permission(self):
        self.grant(private=False)
        self.a.prefer(LLAMA)
        self.a.goal(OBJECTIVE, memories=[self.a.remember("Private build error.")])
        self.assertEqual(self.a.run(decide=True)["state"], "held")
        self.llama.request.assert_not_called()
        goal = self.a.goal(OBJECTIVE, text=LOG, context="minimal")
        self.llama.getresponse.side_effect = TimeoutError("late")
        result = self.a.run(decide=True)
        self.assertEqual(result["state"], "unknown")
        reopened = Agent(self.a.path)
        self.assertEqual(reopened.run(decide=True)["state"], "idle")
        retry = reopened.run(goal=goal, decide=True)
        self.assertEqual((retry["state"], retry["request_id"]), ("unknown", result["request_id"]))
        self.llama.request.assert_called_once()

    def test_decision_override_does_not_authorize_a_notebook_prompt(self):
        self.a.prefer(LLAMA)
        goal = self.a.goal(OBJECTIVE, text=LOG, memories=[self.a.remember("Selected note.")])
        result = self.a.run(decide=True, route=LLAMA)
        self.assertEqual(result["state"], "held")
        self.assertIn(f"run --goal {goal}", result["reason"])
        self.assertEqual(Agent(self.a.path).run(decide=True)["state"], "idle")
        self.assertEqual(self.a.run(goal=goal, decide=True)["state"], "held")
        self.llama.request.assert_not_called()

    def test_separate_decision_respects_the_same_context_boundary(self):
        self.a.memory(enabled=True, profile="Unrelated personal profile.")
        self.a.prefer(LLAMA)
        selected = self.a.remember("Selected note.")
        def complete(*args, **kwargs):
            answer = agent_models.NativeTurn("stdio") if kwargs.get("functions") else "stdio"
            return answer, (10, 4)

        for options in (dict(context="minimal"), dict(memories=[selected])):
            goal = self.a.goal(OBJECTIVE, text=LOG, **options)
            with patch.object(agent_models, "complete", side_effect=complete) as model:
                held = self.decide(goal)
                self.assertEqual(held["state"], "held")
                self.assertIn(f"run --goal {goal}", held["reason"])
                model.assert_not_called()
                # The separate decision API does not change the queue; an
                # ordinary automatic run still honors the original context.
                result = self.a.run(decide=True)
                self.assertEqual((result["state"], result["goal"]), ("completed", goal))
                model.assert_called_once()
                self.assertNotIn("Unrelated personal profile.", str(model.call_args))
                self.assertEqual("Selected note." in model.call_args.args[1], "memories" in options)
                self.assertEqual([f["name"] for f in model.call_args.kwargs.get("functions", ())],
                                 ["write_notepad","local_file"] if "memories" in options else [])

    def test_automatic_fallback_does_not_resume_a_new_hold(self):
        self.a.prefer(LLAMA)
        goal = self.a.goal(OBJECTIVE, text=LOG, context="minimal")
        ordinary = decisions.agent_local.run

        def changed(*args, **kwargs):
            with self.a.store(write=True) as db:
                db.execute("UPDATE goals SET state='held',reason='Review first.' WHERE id=?", (goal,))
            return ordinary(*args, **kwargs)

        with patch.object(decisions.agent_local, "run", side_effect=changed), \
                patch.object(agent_models, "complete") as model:
            self.assertEqual(self.a.run(decide=True)["state"], "held")
            model.assert_not_called()
        self.assertEqual(self.a.run(decide=True)["state"], "idle")

    @ENGINE
    def test_choose_verbatim_input_and_restore_without_a_second_decision(self):
        from studio import source_ref
        self.a.synthesize("Decode artifact", CASES, objective=OBJECTIVE)
        brief = "Au début crate[wrong].\nΩ — maintenant crate[revised]."
        goal = self.a.goal("Quelle version ?", text=brief, tool="auto", exact=True)
        self.reply("select:1", body="crate[revised]", line=2)
        decision = self.decide(goal)
        self.assertEqual(decision["state"], "ready", decision)
        self.assertEqual(source_ref.read(brief, decision["selection"]), "crate[revised]")
        self.assertEqual(self.decide(goal), decision)
        with self.a.store() as db:
            row = db.execute("SELECT * FROM goals WHERE id=?", (goal,)).fetchone()
            self.assertEqual((row["brief"], row["arguments"]), (brief, "null"))
            self.assertEqual(decisions.agent_discovery.argument(db, row), "crate[revised]")
        reopened = Agent(self.a.path)
        result = reopened.run(goal=goal, steps=2)
        self.assertEqual(result.get("text"), "revised", result)
        self.assertEqual(result.get("decision"), decision)
        self.assertEqual(Agent(self.a.path).run(goal=goal), result)
        self.assertEqual(self.llama.request.call_count, 1)

    @ENGINE
    def test_restored_proposal_is_not_a_saved_decision(self):
        self.a.synthesize("reader", CASES, objective=OBJECTIVE)
        answer = self.a.goal(OBJECTIVE, text=LOG)
        plan = self.a.goal(OBJECTIVE, text=LOG, tool="auto", exact=True)
        with patch.object(decisions, "_save", side_effect=OSError("lost checkpoint")):
            self.reply("answer", "Proposed answer.")
            with self.assertRaises(OSError):
                self.a.run(goal=answer, decide=True, route=LLAMA)
            self.reply("select:1", body="crate[stdio]", line=2)
            with self.assertRaises(OSError):
                self.a.run(goal=plan, decide=True, route=LLAMA)
        self.a.export(self.root / "archive")
        for renew in (False, True):
            restored = Agent.restore(self.root / str(renew), self.root / "archive")
            if renew:
                with restored.store(write=True) as db:
                    ai.grant(db, restored.actor, route=LLAMA, private=True)
            restored.resume()
            before = restored.inspect()["goals"]
            for item in before:
                self.assertEqual(item["state"], "held")
                self.assertIn("new goal", item["reason"])
                self.assertNotIn("continue locally", item["reason"])
                for decide in (False, True):
                    result = Agent(restored.path).run(goal=item["id"], decide=decide)
                    self.assertEqual((result["state"], result["reason"], result["request_id"]),
                                     ("held", item["reason"], item["request_id"]))
            self.assertEqual(restored.inspect()["goals"], before)
            explicit = restored.run(goal=answer, route="local:extractive")
            self.assertEqual(explicit["state"], "held" if renew else "completed")
            self.assertNotEqual(explicit.get("text"), "Proposed answer.")
        self.assertEqual(self.llama.request.call_count, 2)

    @ENGINE
    def test_summary_retries_preserve_the_underlying_choice(self):
        from studio.model import StepError
        self.a.synthesize("Artifact", CASES, objective=OBJECTIVE)
        goal = self.a.goal(OBJECTIVE, text="Release crate[home]", tool="Artifact")
        self.reply("select:1", body="crate[home]")
        choice = self.a.run(goal=goal, decide=True, route=LLAMA)
        self.assertEqual(self.a.run(goal=goal)["state"], "ready")
        with patch.object(agent_models, "complete", side_effect=StepError("Unavailable", usage=(5, 1))):
            for _ in range(2):
                self.assertEqual(self.a.run(goal=goal)["state"], "failed")
                self.a.retry(goal)
        result = Agent(self.a.path).run(goal=goal)
        self.assertEqual(result["state"], "completed")
        self.assertEqual(result["decision"], choice)
        self.assertEqual(Agent(self.a.path).run(goal=goal, decide=True), result)
        self.assertEqual(self.llama.request.call_count, 1)

    @ENGINE
    def test_the_same_completed_goal_reports_the_same_decision(self):
        from studio import source_ref
        self.a.synthesize("Decode artifact", CASES, objective=OBJECTIVE)
        brief = "crate[home] crate[away]"
        for action, body in (("select:1", "crate[away]"), ("answer", "I have both."), ("clarify", "Which?")):
            goal = self.a.goal("Which?", text=brief, tool="auto", exact=action != "answer")
            self.reply(action, body=body)
            result = self.a.run(goal=goal, route=LLAMA, steps=3, decide=True)
            if action == "clarify":
                self.assertEqual(result.get("state"), "help")
                self.a.replan(goal, tool="Decode artifact", selection=source_ref.locate(brief, "crate[away]"))
                result = self.a.run(goal=goal, steps=3)
                self.assertNotIn("decision", result)
            self.assertEqual(result.get("text"), body if action == "answer" else "away", result)
            for mode in (False, True):
                self.assertEqual(Agent(self.a.path).run(goal=goal, decide=mode), result)
        self.assertEqual(self.llama.request.call_count, 3)

    @ENGINE
    def test_the_same_line_twice_has_two_distinct_references_after_reopening(self):
        from studio import source_ref
        self.a.synthesize("Artifact", CASES, objective=OBJECTIVE)
        for action in ("use:1", "select:1"):
            row = "Ω crate[second]"
            doc = "one\r\n" + row + "\u2028" + row + "\n"
            goal = self.a.goal(OBJECTIVE, text=doc, tool="auto", exact=True)
            self.reply(action, body="crate[second]", line=3)
            decision = self.decide(goal)
            ref = decision["selection"]
            expected = row if action=="use:1" else "crate[second]"
            self.assertEqual(source_ref.read(doc, ref), expected)
            self.assertEqual(ref["start"], doc.rindex(expected))
            with self.a.store() as db:
                saved = db.execute("SELECT brief,arguments FROM goals WHERE id=?", (goal,)).fetchone()
                self.assertEqual(tuple(saved), (doc, "null"))
            reopened = Agent(self.a.path)
            self.assertEqual(reopened.run(goal=goal, steps=2)["text"], "second")
            self.assertEqual(reopened.run(goal=goal, steps=2)["text"], "second")
        self.assertEqual(self.llama.request.call_count, 2)

    @ENGINE
    def test_select_a_repeated_excerpt_by_its_surroundings_after_a_restart(self):
        self.a.synthesize("Read", CASES, objective=OBJECTIVE)
        source = "Ω crate[two]\r\nα crate[two]. β crate[two]."
        expected = source_ref.locate(source, "crate[two]", within="β crate[two].")
        goal = self.a.goal(OBJECTIVE, tool="auto", text=source, exact=True)
        for choice in ("crate[two]", {"quote":"crate[two]", "within":"Ω crate[two]"},
                       {"quote":"crate[two]", "within":"crate[two]."},
                       {"quote":"crate[one]", "within":"β crate[two]."}):
            self.reply("select:1", body=choice, line=2)
            self.assertEqual(self.decide(goal)["state"], "help", choice)
            self.a = Agent(self.a.path)
            self.a.replan(goal, tool="auto")
        self.reply("select:1", body={"quote":"crate[two]", "within":"β crate[two]."}, line=2)
        good = self.decide(goal)
        self.assertEqual(good.get("selection"), expected, good)
        self.assertEqual(Agent(self.a.path).run(goal=goal, steps=2)["text"], "two")
        self.assertEqual([c["value"] for c in self.a.inspect()["checkpoints"]
                          if c["phase"] == "tool"], ["two"])

    @ENGINE
    def test_a_quote_cannot_create_a_new_field_by_trimming_its_key(self):
        self.a.synthesize("Read", CASES, objective=OBJECTIVE)
        for prefix in ("old_", "journal.", "prior-", "前", "cafe\u0301", "text\u200c", "单位\u203f"):
            source = prefix + "crate[old] crate[new]"
            goal = self.a.goal(OBJECTIVE, tool="auto", text=source, exact=True)
            self.reply("select:1", body="crate[old]")
            with self.subTest(prefix=prefix):
                self.assertEqual(self.decide(goal)["state"], "help")
                self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["state"], "help")
                self.a.replan(goal, tool="auto")
                self.reply("select:1", body="crate[new]")
                self.decide(goal)
                self.assertEqual(Agent(self.a.path).run(goal=goal, steps=2)["text"], "new")

    @ENGINE
    def test_reference_helps_copy_a_passage_but_cannot_choose_it(self):
        self.a.synthesize("Decode artifact", CASES, objective=OBJECTIVE)
        brief = 'Q17 crate[old]. memo=“crate[earlier]”.\nQ34 crate[new]. Q17 crate[new].'
        goal = self.a.goal(OBJECTIVE, text=brief, tool="auto", exact=True)
        self.reply("select:1", body=dict(quote="crate[new]", within="Q17 crate[new]"), line=2)
        choice = self.decide(goal)
        self.assertEqual(choice["selection"]["start"], brief.rindex("crate["))
        self.assertEqual(Agent(self.a.path).run(goal=goal, steps=3)["text"], "new")
        self.assertEqual(self.llama.request.call_count, 1)
        offered = json.loads(self.llama.request.call_args.kwargs["body"])["messages"][-1]
        self.assertEqual(json.loads(offered["content"])["passages"], [
            dict(method="select:1", line=1, start=brief.index("crate[old]"), quote="crate[old]"),
            dict(method="select:1", line=2, start=brief.index("crate[new]"), quote="crate[new]"),
            dict(method="select:1", line=2, start=brief.rindex("crate[new]"), quote="crate[new]"),
        ])

    @ENGINE
    def test_suggested_passages_use_the_same_lines_as_selections(self):
        self.a.synthesize("Decode artifact", CASES, objective=OBJECTIVE)
        for separator in ("\n", "\r\n", "\u2028"):
            brief = separator.join(["archive[", "crate[inset]]", "", "β crate[ready]", "crate[", "partial]"])
            goal = self.a.goal(OBJECTIVE, text=brief, tool="auto", exact=True)
            self.reply("select:1", body="crate[ready]", line=4)
            choice = self.decide(goal)
            offered = json.loads(self.llama.request.call_args.kwargs["body"])["messages"][-1]
            menu = json.loads(offered["content"])
            self.assertEqual(menu["passages"], [dict(method="select:1", line=4,
                                                     start=brief.index("crate[ready]"), quote="crate[ready]")])
            self.assertEqual(menu["brief"]["4"], "β crate[ready]")
            self.assertEqual(choice["selection"], source_ref.locate(brief, "crate[ready]"))

    def test_optional_references_cannot_crowd_out_the_original_or_skip_validation(self):
        card = dict(name="Reader", purpose="Extract", contract={}, version=1)
        options = decisions.Choices({"use:1": card}, {}, {}, 0, 1, "")
        row = dict(objective="Read", brief="λ" * 20000)
        with patch.object(decisions.agent_discovery, "passages", return_value=[dict(quote=row["brief"])]):
            rendered = json.loads(decisions._prompt(row, options))
            self.assertEqual(rendered["brief"], row["brief"])
            self.assertNotIn("passages", rendered)
        with patch.object(decisions.agent_discovery, "passages", return_value=[dict(quote="data")]):
            with patch.object(decisions, "text", side_effect=ValueError("validation")):
                with self.assertRaisesRegex(ValueError, "validation"):
                    decisions._prompt(row, options)

    @ENGINE
    def test_selection_requires_original_evidence_and_is_never_offered_for_private_arguments(self):
        self.a.synthesize("Decode artifact", CASES, objective=OBJECTIVE)
        for brief, quote in (("crate[a] crate[a]", "crate[a]"), ("crate[a]", "crate[b]")):
            goal = self.a.goal(OBJECTIVE, text=brief, tool="auto", exact=True)
            self.reply("select:1", body=quote)
            result = self.decide(goal)
            self.assertEqual(result["state"], "help", result)
            with self.a.store() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM checkpoints WHERE goal=? AND phase='tool'", (goal,)).fetchone())
        goal = self.a.goal(OBJECTIVE, text="Use the local input.", args="secret crate[private]", tool="auto", exact=True)
        self.reply("clarify")
        self.decide(goal)
        wire = str(self.llama.request.call_args)
        self.assertNotIn("secret crate", wire)
        self.assertNotIn("select:1", wire)
        offered = json.loads(self.llama.request.call_args.kwargs["body"])["messages"][-1]
        self.assertNotIn("passages", json.loads(offered["content"]))

    @ENGINE
    def test_ask_the_agent_after_a_local_miss_without_replacing_the_source(self):
        self.a.synthesize("Decode artifact", CASES, objective=OBJECTIVE)
        source = "crate[first]. Updated crate[second]."
        goal = self.a.goal("Which label applies now?", text=source, tool="auto", exact=True)
        self.assertEqual(self.a.run(goal=goal, steps=3)["state"], "help")
        self.reply("select:1", body="crate[second]")
        self.a = Agent(self.a.path)
        self.assertEqual(self.a.run(decide=True, route=LLAMA)["state"], "idle")
        self.llama.request.assert_not_called()
        for agent in (self.a, Agent(self.a.path)):
            answer = agent.run(goal=goal, decide=True, route=LLAMA, steps=3)
            self.assertEqual(answer.get("text"), "second", answer)
        self.llama.request.assert_called_once()

    @ENGINE
    def test_plain_resume_cannot_replace_a_clarification_with_an_unselected_answer(self):
        self.a.synthesize("Decode artifact", CASES, objective=OBJECTIVE)
        source = "crate[first]. Updated CRATE[second]."
        for choice, text in (("select:1", "CRATE[second]"), ("clarify", "Which record?")):
            goal = self.a.goal(OBJECTIVE, text=source, tool="auto", exact=True)
            self.reply(choice, body=text)
            prior = self.decide(goal)
            self.assertEqual((prior["action"], prior["state"]), ("clarify", "help"))
            self.a = Agent(self.a.path)
            self.assertEqual(self.a.run(goal=goal, steps=3), prior)
            self.assertEqual(self.a.run(goal=goal, steps=3, decide=True), prior)
            with self.a.store() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM checkpoints WHERE goal=? AND phase='tool'", (goal,)).fetchone())
                from studio import agent_recall
                record=agent_recall.exact_record(db,f"work:{goal}:0")
                if choice=="clarify":
                    self.assertEqual(record["source_kind"],"clarification")
                    self.assertIn(text,record["text"])
                else:
                    # The runtime rejected the method input and substituted a
                    # help message. It is not the model's authored clarification.
                    self.assertIsNone(record)
        self.assertEqual(self.llama.request.call_count, 2)

    @ENGINE
    def test_invalid_decision_cannot_fall_back_to_retrieval_on_reopen(self):
        self.a.synthesize("Read", CASES, objective=OBJECTIVE)
        brief = "crate[left]\r\ncrate[right]"
        for line, quote in ((1, "crate[right]"), (2, "missing"), (3, "crate[left]")):
            with self.subTest(line=line):
                goal = self.a.goal("Read", tool="Read", text=brief, exact=True, selection=source_ref.records(brief))
                self.reply("select:1", body=quote, line=line)
                first = self.decide(goal)
                self.assertEqual(first["state"], "help", first)
                self.a = Agent(self.a.path)
                for deciding in (False, True, False):
                    self.assertEqual(self.a.run(goal=goal, steps=3, decide=deciding), first)
                self.a.replan(goal, tool="Read", selection=source_ref.line(brief, 2))
                self.assertEqual(self.a.run(goal=goal, steps=3)["text"], "right")
        self.assertEqual(self.llama.request.call_count, 3)

    @ENGINE
    def test_malformed_choice_cannot_restart_as_an_ordinary_tool_plan(self):
        self.a.synthesize("Read", CASES, objective=OBJECTIVE)
        source = "A crate[left]\nB crate[right]"
        goal = self.a.goal("B", text=source, tool="Read", exact=True, selection=source_ref.records(source))
        self.reply("select:1", body={"quote": "crate[right]"}, line=2)
        self.assertEqual(self.decide(goal)["state"], "failed")
        self.a = Agent(self.a.path)
        for deciding in (False, True, False):
            self.assertEqual(self.a.run(goal=goal, steps=3, decide=deciding)["state"], "failed")
        self.assertEqual(self.llama.request.call_count, 1)
        self.a.retry(goal)
        self.reply("select:1", body="crate[right]", line=2)
        self.assertEqual(self.a.run(goal=goal, route=LLAMA, decide=True, steps=3)["text"], "right")

    @ENGINE
    def test_reconsider_unchanged_evidence_only_after_an_explicit_replan(self):
        self.a.synthesize("Local extraction", CASES, objective=OBJECTIVE)
        source = "lot α: crate[first]. lot β: crate[second]. Revision to α → crate[third]."
        goal = self.a.goal("What was α finally called?", text=source, tool="auto", exact=True)
        self.reply("clarify", body="Which revision should I read?")
        first = self.decide(goal)
        self.assertEqual(first["state"], "help")
        self.assertEqual(self.decide(goal), first)
        self.a = Agent(self.a.path)
        self.a.replan(goal, tool="auto")
        self.reply("select:1", body="crate[third]")
        updated = self.decide(goal)
        self.assertEqual(updated["state"], "ready", updated)
        self.assertEqual(self.decide(goal), updated)
        self.assertNotEqual(updated["receipt"]["usage_ref"], first["receipt"]["usage_ref"])
        self.assertEqual(self.llama.request.call_count, 2)
        self.assertIn("crate[first]", str(self.llama.request.call_args))
        reopened = Agent(self.a.path)
        self.assertEqual(reopened.run(goal=goal,steps=2).get("text"), "third")
        self.assertEqual(reopened.run(goal=goal).get("text"), "third")
        self.assertEqual(self.llama.request.call_count, 2)

    @ENGINE
    def test_recover_a_held_goal_with_the_original_passage(self):
        from studio import source_ref
        self.a.synthesize("Decode artifact", CASES, objective=OBJECTIVE)
        doc = "build 7: crate[old]. build 8: crate[b]. Log 4: for build 7 replace with crate[new]."
        goal = self.a.goal("Read crate for build 7.", args=doc, tool="auto", exact=True)
        self.assertEqual(self.a.run(goal=goal,steps=3)["state"], "help")
        span = source_ref.locate(doc, "crate[new]")
        for bad in (dict(span, start=True), dict(span, source="other"), dict(span, end=len(doc)+1)):
            with self.assertRaises(ValueError):
                self.a.replan(goal, tool="Decode artifact", selection=bad)
        self.a.replan(goal, tool="Decode artifact", selection=span)
        final = Agent(self.a.path).run(goal=goal, steps=3)
        self.assertEqual(final.get("text"), "new", final)
        self.llama.request.assert_not_called()
        with self.a.store() as db:
            saved, = db.execute("SELECT receipt FROM checkpoints WHERE goal=? AND phase='replan'", (goal,)).fetchone()
            self.assertEqual(json.loads(saved)["selection"], span)

    @ENGINE
    def test_reselect_after_a_miss_without_retyping_or_exposing_private_input(self):
        from studio import source_ref
        self.a.synthesize("Parse a token", CASES, objective=OBJECTIVE)
        document = "confidential ID[3]. partial. crate[final]."
        goal = self.a.goal("Find the token.", args=document, tool="auto", exact=True)
        self.assertEqual(self.a.run(goal=goal)["state"], "help")
        # Selecting an incomplete passage or changing methods cannot disclose a wider input.
        wrong = source_ref.locate(document, "partial")
        self.a.replan(goal, tool="Parse a token", selection=wrong)
        self.assertEqual(self.a.run(goal=goal, steps=3)["state"], "help")
        self.a = Agent(self.a.path)
        self.a.replan(goal, tool="Parse a token")
        self.assertEqual(self.a.run(goal=goal, steps=3)["state"], "help")
        final = source_ref.locate(document, "crate[final]")
        self.a.replan(goal, tool="auto", selection=final)
        self.reply("use:1")
        self.assertEqual(self.decide(goal)["state"], "ready")
        self.assertNotIn("confidential ID", str(self.llama.request.call_args))
        self.assertNotIn("crate[final]", str(self.llama.request.call_args))
        with self.a.store() as db:
            self.assertEqual(json.loads(db.execute("SELECT arguments FROM goals WHERE id=?", (goal,)).fetchone()[0]),
                             document)
        reopened = Agent(self.a.path)
        with patch("studio.agent_tools.execute", wraps=decisions.agent_local.agent_tools.execute) as run:
            self.assertEqual(reopened.run(goal=goal,steps=3).get("text"), "final")
            self.assertEqual(Agent(self.a.path).run(goal=goal).get("text"), "final")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[4], "crate[final]")
        self.assertEqual(self.llama.request.call_count, 1)

    @ENGINE
    def test_first_pass_source_binding_pins_the_document_argument_and_operation(self):
        from studio import source_ref
        self.a.synthesize("Parse", CASES, objective=OBJECTIVE)
        packet = "λ7 → crate[old]. λ77 → crate[other]. ABC 42: crate[new]."
        goal = dict(tool="Parse", exact=True, operation="reading:one", args=packet)
        part = source_ref.locate(packet, "ABC 42: crate[new].")
        with self.assertRaises(ValueError):
            self.a.goal(OBJECTIVE, selection=part, **dict(goal, args=packet + "!"))
        first = self.a.goal(OBJECTIVE, selection=part, **goal)
        with self.assertRaises(ValueError):
            self.a.goal(OBJECTIVE, selection=source_ref.locate(packet, "crate[old]"), **goal)
        reopened = Agent(self.a.path)
        self.assertEqual(reopened.goal(OBJECTIVE, selection=part, **goal), first)
        use = decisions.agent_local.agent_tools.execute
        with patch("studio.agent_tools.execute", wraps=use) as run:
            result = reopened.run(goal=first, steps=3)
            self.assertEqual(result.get("text"), "new", result)
            self.assertEqual(Agent(self.a.path).run(goal=first).get("text"), "new")
            run.assert_called_once()
            self.assertEqual(run.call_args.args[4], source_ref.read(packet, part))
        self.llama.request.assert_not_called()

    @ENGINE
    def test_private_input_menu_counts_only_methods_that_can_read_it(self):
        from tests.test_agent_tools import copy_tool
        for i in range(6):
            reader = self.a.synthesize(f"Package reader {i}", CASES, purpose=OBJECTIVE, objective=OBJECTIVE)
            self.assertTrue(reader["ok"])
        echo = self.a.author(dict(copy_tool(), tests=[dict(input=s, output=s) for s in ("one", "two")]),
                             objective=OBJECTIVE)
        self.assertTrue(echo["ok"])
        value = "Package name without a crate field."
        goal = self.a.goal(OBJECTIVE, tool="auto", exact=True, args=value)
        self.reply("use:1")
        decision = self.decide(goal)
        self.assertEqual(decision["state"], "ready", decision)
        self.assertEqual(decision["tool"]["id"], echo["id"])
        self.assertNotIn(value, str(self.llama.request.call_args))
        self.assertEqual(Agent(self.a.path).run(goal=goal, steps=2)["text"], value)
        self.llama.request.assert_called_once()

    @ENGINE
    def test_first_pass_selection_honors_a_private_argument_on_a_model_decision(self):
        from studio import source_ref
        self.a.synthesize("Parser", CASES, objective=OBJECTIVE)
        packet = "crate[one] or crate[two]"
        span = source_ref.locate(packet, "crate[two]")
        goal = self.a.goal(OBJECTIVE, tool="auto", exact=True, args=packet, selection=span)
        self.reply("use:1")
        self.assertEqual(self.decide(goal)["state"], "ready")
        self.assertNotIn("crate[", str(self.llama.request.call_args))
        self.assertEqual(Agent(self.a.path).run(goal=goal, steps=2).get("text"), "two")

    @ENGINE
    def test_reconsider_an_observation_before_delivery_without_rewriting_the_source(self):
        from studio import source_ref
        self.a.synthesize("Read", CASES, objective=OBJECTIVE)
        source = "Lot 5 crate[old].\nLot 5 crate[new]."
        goal = self.a.goal(OBJECTIVE, tool="auto", text=source, exact=True)
        self.reply("select:1", body="crate[old]", line=1)
        first = self.a.run(goal=goal, decide=True, steps=2, route=LLAMA)
        self.assertEqual(first["state"], "ready")
        worker = Agent(self.a.path)
        old = worker.inspect()["checkpoints"][-1]
        self.assertEqual((old["phase"], old["value"]), ("tool", "old"))
        ref = old["receipt"]["usage_ref"]
        for wrong in (None, "not-the-current-observation"):
            with self.assertRaises(ValueError):
                worker.replan(goal, observed=wrong, tool="auto")
        with self.assertRaises(ValueError):
            worker.replan(goal, observed=ref, tool="Read", args="changed",
                          selection=source_ref.locate(source, "crate[new]"))
        worker.replan(goal, observed=ref, tool="auto")
        self.reply("select:1", body="crate[new]", line=2)
        self.assertEqual(worker.run(goal=goal, decide=True, route=LLAMA, steps=2)["state"], "ready")
        self.assertIn("crate[old]", str(self.llama.request.call_args))
        with self.assertRaises(ValueError):
            worker.replan(goal, observed=ref, tool="auto")
        self.assertEqual(Agent(worker.path).run(goal=goal)["text"], "new")
        self.assertEqual(worker.run(goal=goal)["text"], "new")
        history = worker.inspect()["checkpoints"]
        self.assertEqual([r["value"] for r in history if r["phase"] == "tool"], ["old", "new"])
        self.assertEqual([r["receipt"]["observed"] for r in history if r["phase"] == "replan"], [ref])
        self.assertEqual(self.llama.request.call_count, 2)
        with self.assertRaises(ValueError):
            worker.replan(goal, observed=history[-2]["receipt"]["usage_ref"], tool="auto")

    @ENGINE
    def test_reconsider_a_model_passage_from_the_original_after_an_unusable_result(self):
        from studio import source_ref
        from studio.agent_wasm import LIMITS
        self.a.synthesize("Parse", CASES, objective=OBJECTIVE)
        too_long = "crate[" + "x" * (LIMITS["output_bytes"] + 1) + "]"
        doc = too_long + "\nShort form crate[ok]."
        goal = self.a.goal(OBJECTIVE, tool="auto", text=doc, exact=True)
        self.reply("select:1", body=too_long, line=1)
        self.assertEqual(self.decide(goal)["state"], "ready")
        self.assertEqual(self.a.run(goal=goal)["state"], "failed")
        new = source_ref.locate(doc, "crate[ok]")
        self.a = Agent(self.a.path)
        self.a.replan(goal, tool="Parse", selection=new)
        result = self.a.run(goal=goal, steps=3)
        self.assertEqual(result.get("text"), "ok", result)
        self.llama.request.assert_called_once()

    def test_openai_keeps_selected_scope_and_receipts(self):
        self.enterContext(patch.dict(os.environ, {"DECISION_MODEL": "synthetic-private-key-12345"}))
        self.grant(route=OPENAI, key_env="DECISION_MODEL", payer="separate-pool",
                   budget_micros=100000, input_rate=10, output_rate=5, efforts=["low"])
        self.grant(route="llama:public", payer="separate-pool", private=False)
        self.a.remember("Personal notebook only.")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.remote.getresponse.return_value = http.reply(http.response(output=[dict(type="message",role="assistant",status="completed",phase="final_answer",content=[dict(type="output_text",text="stdio")])]))
        result = decisions.decide(self.a, goal, route=OPENAI)
        self.assertEqual(result["state"], "completed", result)
        self.assertEqual(result["receipt"]["tokens"], http.USAGE)
        self.assertIsNone(result["receipt"]["cost_micros"])
        packet = json.loads(self.remote.request.call_args.kwargs["body"])
        preference=next(t for t in packet["tools"] if t["name"]=="prefer_next_model")
        self.assertIn(OPENAI+"/low",preference["description"])
        self.assertNotIn("text",packet)
        for hidden in ("synthetic-private", "DECISION_MODEL", "separate-pool", "Personal notebook", "llama:public"):
            self.assertNotIn(hidden, str(packet))
        self.assertEqual(Agent(self.a.path).run(goal=goal)["text"], "stdio")
        self.assertEqual(result, self.decide(goal))
        self.remote.request.assert_called_once()

    def test_proposals_declines_and_requests_are_not_finished_answers(self):
        for action in ("clarify", "decline"):
            self.reply(action, "I need a test log.")
            goal = self.a.goal(OBJECTIVE)
            result = self.decide(goal)
            self.assertEqual((result["action"], result["state"]), (action, "help"))
            self.assertEqual(self.a.run()["state"], "idle")
            if action=="decline":
                self.assertNotIn("question_id",result)
                with self.assertRaises(ValueError):
                    self.a.provide(goal,LOG,question_id=current_question(self.a,goal))
                self.assertEqual(self.a.run(goal=goal)["state"],"help")
            else:
                self.assertEqual(result["question_id"],current_question(self.a,goal))
                self.a.provide(goal,LOG,question_id=result["question_id"])
                self.assertIn("stdio",self.a.run(goal=goal)["text"])

    def test_cpu_and_unapproved_data_do_not_trigger_a_paid_fallback(self):
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(decisions.decide(self.a, goal)["state"], "held")
        self.grant(private=False)
        self.assertEqual(self.decide(goal)["state"], "held")
        self.assertIn("stdio", self.a.run(goal=goal)["text"])
        self.llama.request.assert_not_called()

    def test_preference_is_objective_scoped_and_reversible(self):
        self.reply("answer", "stdio", next="bm25:passages/medium")
        self.decide(self.a.goal(OBJECTIVE, text=LOG))
        b = Agent(self.a.path)
        def chosen(q):
            return b.run(goal=b.goal(q, text=LOG))["receipt"]
        saved = chosen(OBJECTIVE)
        self.assertEqual((saved["route"], saved["effort"]), ("bm25:passages", "medium"))
        self.assertEqual(chosen("Other question")["route"], "local:extractive")
        self.assertTrue(b.undo_preference(objective=OBJECTIVE))
        self.assertEqual(chosen(OBJECTIVE)["route"], "local:extractive")
        self.llama.request.assert_called_once()

    def test_current_preference_and_anchor_seek_retained_choices(self):
        from studio import client_expenses
        target=client_expenses.objective_id(OBJECTIVE)
        self.a.prefer("local:extractive",effort="high")
        self.reply("answer","stdio",next="bm25:passages/medium")
        self.decide(self.a.goal(OBJECTIVE,text=LOG))

        def read(objective=target):
            with self.a.store() as db:
                ticks=[]
                db.set_progress_handler(lambda:ticks.append(1) or 0,100)
                try:
                    value=(tuple(ai.preference(db,self.a.actor,objective)),
                           ai.preference_id(db,self.a.actor,objective),
                           tuple(ai.preference_anchor(db,self.a.actor,objective)),
                           ai.choose(db,self.a.actor,objective=objective,input_bound=200,output_limit=32,now=10))
                finally:
                    db.set_progress_handler(None,0)
                return value,len(ticks)

        def installed():
            with self.a.store() as db:
                return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_preference_current'").fetchone())

        original,small=read()
        fallback,_=read("goal:unrelated")
        self.assertEqual(original[0][:2],("bm25:passages","medium"))
        self.assertEqual(fallback[0][:2],("local:extractive","high"))
        with self.a.store(write=True) as db:
            self.assertTrue(db.execute("SELECT 1 FROM sqlite_master WHERE name='agent_model_preference_current'").fetchone())
            db.execute("DROP INDEX agent_model_preference_current")
            db.executemany("""INSERT INTO agent_model_preferences(actor,objective,route,effort,policy,at)
                VALUES(?,?,?,?,?,?)""",((self.a.actor,client_expenses.objective_id(f"Older goal {i}"),
                "local:extractive","low","fixed",i) for i in range(12000)))
            db.execute("""INSERT INTO agent_model_preferences(actor,objective,route,effort,policy,at)
                VALUES('another-actor',?,'local:extractive','low','fixed',1)""",(target,))
        old,archive=read()
        self.assertEqual(old,original)
        self.assertGreater(archive,1000)
        self.assertFalse(installed())
        with self.a.store(write=True) as db:
            db.execute(ai._PREFERENCE_INDEX)
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            with self.a.store(write=True) as db:
                ai.prefer(db,self.a.actor,route="local:extractive",objective="goal:rolled-back",now=1)
                raise RuntimeError("rollback")
        self.assertTrue(installed())
        with self.a.store() as db:
            self.assertIsNone(db.execute("SELECT 1 FROM agent_model_preferences WHERE objective='goal:rolled-back'").fetchone())
        self.a.prefer("local:extractive",objective="New preference")
        self.assertTrue(installed())
        current,work=read()
        self.assertEqual(current,original)
        self.assertLess(work,small+20)
        self.assertEqual(read("goal:unrelated")[0],fallback)
        with self.a.store(write=True) as db:
            db.executemany("""INSERT INTO agent_model_preferences(actor,objective,route,effort,policy,at)
                VALUES(?,?,?,?,?,?)""",((self.a.actor,target,"bm25:passages" if i%2 else "local:extractive",
                "medium" if i%2 else "low","fixed",i) for i in range(12000)))
        latest,dense=read()
        self.assertEqual(latest[0],original[0])
        self.assertGreater(latest[1],original[1])
        self.assertLess(dense,small+20)
        with self.assertRaisesRegex(RuntimeError,"rollback"):
            with self.a.store(write=True) as db:
                self.assertTrue(ai.undo(db,self.a.actor,objective=target,now=1))
                raise RuntimeError("rollback")
        self.assertTrue(installed())
        self.assertEqual(read()[0],latest)
        self.assertTrue(self.a.undo_preference(objective=OBJECTIVE))
        self.assertTrue(installed())
        previous,_=read()
        self.assertEqual(previous[1],latest[1]-1)
        self.assertEqual(previous[0][:2],("local:extractive","low"))
        # Grant replacement/retirement changes the exact parallel anchor,
        # not the saved preference ID or its objective precedence.
        with self.a.store(write=True) as db:
            ai.revoke(db,self.a.actor,"local:extractive")
            self.assertEqual(tuple(ai.preference_anchor(db,self.a.actor,target)),(previous[1],None))
            ai.grant(db,self.a.actor,route="local:extractive")
            self.assertNotEqual(tuple(ai.preference_anchor(db,self.a.actor,target)),previous[2])
            db.execute("UPDATE agent_model_preferences SET undone=1 WHERE actor=? AND objective=?",(self.a.actor,target))
        self.assertEqual(read()[0][:2],fallback[:2])
        self.llama.request.assert_called_once()

    def test_unsupported_next_route_never_switches_or_resends(self):
        self.grant(route="llama:other", payer="someone-else")
        self.reply("answer", "stdio", next="llama:other/low")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        for _ in range(2):
            result = self.decide(goal)
            self.assertEqual((result["state"], result["text"]), ("completed", "stdio"))
            self.assertTrue(result["preference_held"])
            self.assertNotIn("next", result)
            self.a = Agent(self.a.path)
        self.llama.request.assert_called_once()
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 1)
        fresh = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.a.run(goal=fresh)["receipt"]["route"], "local:extractive")

    @ENGINE
    def test_build_check_consume_and_reuse_after_restart(self):
        self.reply("practice", next="bm25:passages/low", line=2)
        goal = self.a.goal(OBJECTIVE, text=LOG, examples=CASES)
        first = self.decide(goal)
        self.assertEqual(first["method"], "author", first)
        self.assertEqual(first["state"], "ready")
        self.assertNotIn("crate[zip]", str(self.llama.request.call_args))
        self.assertEqual(self.a.inspect()["costs"][OBJECTIVE]["attempts"], 2)
        self.a = Agent(self.a.path)
        self.assertEqual(self.decide(goal), first)
        self.a.export(self.root / "archive")
        clone = Agent.restore(self.root / "copy", self.root / "archive")
        self.assertEqual(decisions.decide(clone, goal), first)
        for person in (clone, self.a):
            final = person.run(goal=goal, steps=2)
            self.assertEqual(final["text"], "stdio", final)
            self.assertEqual(final["receipt"]["route"], "bm25:passages")
        self.reply("use:1")
        another = self.a.goal(OBJECTIVE, text="Read the supplied log.", **source_ref.record("test crate[encoding]!"))
        selected = self.decide(another)
        self.assertEqual(selected["tool"], first["tool"])
        self.assertEqual(self.a.run(goal=another, steps=2)["text"], "encoding")
        self.assertEqual(self.llama.request.call_count, 2)

    @ENGINE
    def test_pin_changed_before_tool(self):
        tool = self.a.synthesize("crate", CASES, objective=OBJECTIVE)
        self.reply("use:1")
        goal = self.a.goal(OBJECTIVE, text=LOG.splitlines()[1])
        self.assertEqual(self.decide(goal)["state"], "ready")
        self.a.rollback_tool(tool["id"], 1, reason="Retest first.")
        self.assertEqual(Agent(self.a.path).run(goal=goal)["state"], "help")

    @ENGINE
    def test_pin_changed_mid_decision(self):
        tool = self.a.synthesize("crate", CASES, objective=OBJECTIVE)
        self.reply("use:1", during=lambda: self.a.rollback_tool(tool["id"], 1, reason="Retest."))
        result = self.decide(self.a.goal(OBJECTIVE, text=LOG.splitlines()[1]))
        self.assertEqual(result["state"], "interrupted")
        self.assertFalse(self.a.inspect()["checkpoints"])

    def test_competing_claim_then_pause_and_receipt_recovery(self):
        goal = self.a.goal(OBJECTIVE, text=LOG)
        nested = []
        def overlap():
            nested.append(self.decide(goal)["state"])
            self.a.pause()
        self.reply("answer", "stdio", during=overlap)
        self.assertEqual(self.decide(goal)["state"], "interrupted")
        self.assertEqual(nested, ["busy"])
        self.assertEqual(self.decide(goal)["state"], "paused")
        self.a.resume()
        self.a = Agent(self.a.path)
        self.assertEqual(self.decide(goal)["text"], "stdio")
        self.llama.request.assert_called_once()

    def test_grant_renewal_invalidates_answer_and_preserves_usage(self):
        self.reply("answer", "stdio", during=self.grant)
        result = self.decide(self.a.goal(OBJECTIVE, text=LOG))
        self.assertEqual(result["state"], "failed")
        with self.a.store() as db:
            receipt = ai.receipt(db, self.a.actor, result["request_id"])
            self.assertEqual(receipt["tokens"]["input_tokens"], 27)
        self.assertFalse(self.a.inspect()["checkpoints"])

    def test_unknown_receipt_no_blind_retry_even_after_reopen(self):
        self.llama.getresponse.side_effect = TimeoutError("late")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.decide(goal)["state"], "unknown")
        self.a = Agent(self.a.path)
        self.assertEqual(self.decide(goal)["state"], "unknown")
        self.llama.request.assert_called_once()

    def test_unknown_receipt_status_survives_route_retirement_and_new_choice(self):
        self.llama.getresponse.side_effect=TimeoutError("late response")
        goal=self.a.goal(OBJECTIVE,text=LOG)
        original=self.decide(goal)
        self.assertEqual(original["state"],"unknown")
        with self.a.store(write=True) as db:
            ai.revoke(db,self.a.actor,LLAMA)
        self.a=Agent(self.a.path)
        self.assertEqual(self.decide(goal),original)
        self.assertEqual(self.a.run(goal=goal,decide=True),original)
        self.grant(route="llama:alternate",payer="another-payer")
        self.assertEqual(decisions.decide(self.a,goal,route="llama:alternate"),original)
        self.grant()
        self.assertEqual(self.decide(goal),original)
        # The uncertain request has no runnable automatic step. A different
        # local objective can still proceed under its existing own grant.
        self.assertEqual(self.a.run(decide=True)["state"],"idle")
        other=self.a.goal(OBJECTIVE,text=LOG,local_only=True)
        self.assertEqual(self.a.run(decide=True,route="local:extractive")["goal"],other)
        with self.a.store() as db:
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],"unknown")
            receipt=ai.receipt(db,self.a.actor,original["request_id"])
            self.assertEqual(receipt["state"],"unknown")
            self.assertEqual(agent_local.decision_usage(receipt),original["receipt"])
        self.llama.request.assert_called_once()
        self.remote.request.assert_not_called()

    def test_interrupted_automatic_decision_reports_original_unknown_after_route_revoke(self):
        self.a.prefer(LLAMA)
        goal=self.a.goal(OBJECTIVE,text=LOG)
        self.llama.getresponse.side_effect=KeyboardInterrupt
        with self.assertRaises(KeyboardInterrupt):
            self.a.run(decide=True)
        with self.a.store(write=True) as db:
            key=agent_local.decision_key(self.a.identity,goal)
            prior=ai.receipt(db,self.a.actor,key)
            self.assertEqual(prior["state"],"unknown")
            self.assertEqual(db.execute("SELECT state FROM goals WHERE id=?",(goal,)).fetchone()[0],"deciding")
            ai.revoke(db,self.a.actor,LLAMA)
        self.a=Agent(self.a.path)
        result=self.a.run(decide=True)
        self.assertEqual(result,dict(goal=goal,state="unknown",reason=prior["reason"],
            request_id=key,receipt=agent_local.decision_usage(prior)))
        self.assertEqual(self.a.run(decide=True)["state"],"idle")
        self.llama.request.assert_called_once()
        self.remote.request.assert_not_called()

    def test_unknown_paid_decision_status_survives_credential_rotation(self):
        self.enterContext(patch.dict(os.environ,{"DECISION_MODEL":"synthetic-private-key-12345"}))
        self.grant(route=OPENAI,key_env="DECISION_MODEL",payer="fixture-paid",
                   budget_micros=100000,input_rate=10,output_rate=5,efforts=["low"])
        self.remote.getresponse.side_effect=TimeoutError("late response")
        goal=self.a.goal(OBJECTIVE,text=LOG)
        original=decisions.decide(self.a,goal,route=OPENAI)
        self.assertEqual(original["state"],"unknown")
        self.assertIsNone(original["receipt"]["cost_micros"])
        with self.a.store() as db:
            window=tuple(ai._window(db,"fixture-paid",agent_local.now()))
        self.assertEqual((window[0],window[2]),(1,1))
        self.assertGreater(window[1],0)
        os.environ["DECISION_MODEL"]="synthetic-replacement-key-67890"
        self.a=Agent(self.a.path)
        self.assertEqual(decisions.decide(self.a,goal,route=OPENAI),original)
        self.grant(route=OPENAI,key_env="DECISION_MODEL",payer="fixture-paid",
                   budget_micros=100000,input_rate=10,output_rate=5,efforts=["low"])
        self.assertEqual(decisions.decide(self.a,goal,route=OPENAI),original)
        with self.a.store() as db:
            self.assertEqual(tuple(ai._window(db,"fixture-paid",agent_local.now())),window)
        self.remote.request.assert_called_once()
        self.llama.request.assert_not_called()

    def test_call_cap_and_inherited_goal(self):
        self.grant(calls=1)
        self.reply("answer", "stdio")
        self.assertEqual(self.decide(self.a.goal(OBJECTIVE, text=LOG))["state"], "completed")
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.decide(goal)["state"], "held")
        self.a.export(self.root / "saved")
        self.a = Agent.restore(self.root / "other", self.root / "saved")
        self.grant()
        self.assertEqual(self.decide(goal)["state"], "held")
        self.assertIn("stdio", self.a.run(goal=goal)["text"])
        self.llama.request.assert_called_once()

    def connect(self, *, delegate=True):
        from studio import org_store
        self.grant(delegate=delegate)
        self.workspace=seeded_roster.init(self,1800000000)
        self.studio = Studio(self.workspace, "engineering", clock=lambda: 1800000000)
        peer = Agent.create(self.root / "relay-coordinator", "Coordinator")
        Studio(self.workspace,"coordinator",clock=lambda:1800000000).authorize(
            peer,kinds=["relay"],peers=["engineering"],expires=1800000060)
        self.studio.authorize(self.a, kinds=["relay"], peers=["coordinator"], expires=1800000060)
        self.a.connect(self.studio, reconcile=False)
        return {"coordinator": "Which example may I share?", "marketing": "Alternate contact."}

    def test_available_peer_does_not_remove_private_actor_context(self):
        contacts = self.connect()
        self.a.memory(enabled=True, profile="Fictional local preferences for this agent.")
        observed = []
        profile = "Fictional local preferences for this agent."

        def packet():
            return json.loads(self.llama.request.call_args.kwargs["body"])

        for offered in ({}, contacts):
            goal = self.a.goal(OBJECTIVE, text=LOG)
            self.reply("answer", "The package was stdio.")
            result = self.decide(goal, contacts=offered)
            self.assertEqual(result["state"], "completed", result)
            body = packet()
            visible = json.dumps(body, ensure_ascii=False)
            functions = [item["function"]["name"] for item in body.get("tools", ())]
            observed.append((profile in visible, "actor_local_activity" in visible,
                             "remaining_calls" in visible, "write_notepad" in functions))
            self.assertEqual("ask:coordinator" in visible, bool(offered))
            self.assertNotIn("Which example may I share?", visible)
            self.assertNotIn("ask:marketing", visible)
            self.assertFalse(self.a.outbox())

        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.reply("ask:coordinator", "Fictional private commentary, never the approved question.")
        with patch.object(agent_relay, "send", side_effect=AssertionError("No automatic send.")):
            result = self.decide(goal, contacts=contacts)
            self.assertEqual(result["state"], "queued", result)
            body = packet()
            visible = json.dumps(body, ensure_ascii=False)
            functions = [item["function"]["name"] for item in body.get("tools", ())]
            observed.append((profile in visible, "actor_local_activity" in visible,
                             "remaining_calls" in visible, "write_notepad" in functions))
            entry, = self.a.outbox()
            self.assertEqual((entry["text"], entry["state"]), (contacts["coordinator"], "queued"))
            self.assertNotIn(profile, entry["text"])
            self.assertEqual(self.decide(goal, contacts=contacts), result)
        self.assertEqual(self.llama.request.call_count, 3)
        self.assertEqual(observed, [(True, True, True, True)] * 3)

    def test_private_authored_plan_survives_selected_approved_peer_question(self):
        from studio import agent_recall, org_store
        contacts=self.connect()
        self.a.memory(enabled=True,profile="Fictional private work preferences.")
        goal=self.a.goal(OBJECTIVE,text=LOG)
        authored="Zircon inspection: compare the two original dependency reports before deciding."
        def response():
            arguments=json.dumps(dict(choice="ask:coordinator",text="Use the approved question.",next="keep"))
            return http.reply(dict(model="local-test",choices=[dict(finish_reason="tool_calls",message=dict(
                role="assistant",content=authored,tool_calls=[dict(id="fictional-peer-call",type="function",
                function=dict(name="work_tool",arguments=arguments))]))],usage=dict(prompt_tokens=27,completion_tokens=12)))
        self.llama.getresponse.side_effect=response
        with patch.object(agent_relay,"send",side_effect=AssertionError("No automatic send.")):
            result=self.decide(goal,contacts=contacts)
            self.assertEqual(result["state"],"queued",result)
            self.assertEqual(result["assistant_text"],authored)
            entry,=self.a.outbox()
            self.assertEqual((entry["text"],entry["state"]),(contacts["coordinator"],"queued"))
            self.assertNotIn(authored,entry["text"])
            self.assertEqual(self.decide(goal,contacts=contacts),result)
        with org_store.database(self.workspace) as db:
            self.assertFalse(db.execute("SELECT * FROM org_portable_relay").fetchall())
        ident=agent_recall.work_observation_id(goal,0)
        cold=Agent(self.a.path)
        page=cold.history("Zircon inspection")["personal"]
        found=any(item["id"]==ident and authored in json.dumps(item,ensure_ascii=False) for item in page["items"])
        with cold.store() as db:
            exact=agent_recall.exact_record(db,ident,cold,current_work=True)
            opened=agent_recall.model_page(db,cold,dict(query="",cursor="",open=[ident]))
        source=bool(exact and exact["source_kind"]=="authored_text" and authored in json.dumps(exact,ensure_ascii=False)
                    and len(opened["items"])==1 and opened["items"][0]["id"]==ident)
        later=cold.goal("Continue the private build review.")
        self.reply("answer","The next private turn is done.")
        subsequent=self.decide(later)
        self.assertEqual(subsequent["state"],"completed",subsequent)
        visible=json.dumps(json.loads(self.llama.request.call_args.kwargs["body"]),ensure_ascii=False)
        self.assertEqual(self.llama.request.call_count,2)
        self.assertEqual(len(self.a.outbox()),1)
        self.assertEqual((found,source,authored in visible),(True,True,True))

    def test_available_peer_does_not_hide_local_clarification(self):
        from studio import agent_recall
        contacts=self.connect()
        self.a.memory(enabled=True,profile="Fictional private work preferences.")
        observed=[]
        for label,offered in (("Amber",{}),("Cobalt",contacts)):
            goal=self.a.goal(OBJECTIVE,text=LOG)
            question=label+" review: which exact dependency report is current?"
            self.reply("clarify",question)
            result=self.decide(goal,contacts=offered)
            self.assertEqual((result["state"],result["text"]),("help",question),result)
            ident=agent_recall.work_observation_id(goal,0)
            with self.a.store() as db:
                exact=agent_recall.exact_record(db,ident,self.a,current_work=True)
            found=any(item["id"]==ident and question in json.dumps(item,ensure_ascii=False)
                      for item in self.a.history(label+" review")["personal"]["items"])
            observed.append((found,bool(exact and exact["source_kind"]=="clarification" and question in json.dumps(exact,ensure_ascii=False))))
            self.assertFalse(self.a.outbox())
        self.assertEqual(self.llama.request.call_count,2)
        self.assertEqual(observed,[(True,True),(True,True)])

    def test_exact_approved_question_only_no_sync_and_lost_checkpoint(self):
        from studio import org_store
        contacts = self.connect()
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.reply("ask:coordinator", "I also attached the private log.")
        with patch.object(agent_relay, "send", side_effect=AssertionError("No automatic send.")):
            real = agent_relay._queue
            def interrupted(*args, **kwargs):
                real(*args, **kwargs)
                raise OSError("Interrupted before local commit")
            with patch.object(agent_relay, "_queue", side_effect=interrupted):
                with self.assertRaises(OSError):
                    self.decide(goal, contacts=contacts)
            self.assertFalse(self.a.outbox())
            result = self.decide(goal, contacts=contacts)
            self.assertEqual(result["state"], "queued", result)
            self.assertEqual(decisions.decide(Agent(self.a.path), goal), result)
        entry, = self.a.outbox()
        self.assertEqual((entry["text"], entry["state"]), (contacts["coordinator"], "queued"))
        self.assertNotIn("marketing", str(self.llama.request.call_args))
        self.assertNotIn("Which example", str(self.llama.request.call_args))
        with org_store.database(self.workspace) as db:
            self.assertFalse(db.execute("SELECT * FROM org_portable_relay").fetchall())
        self.llama.request.assert_called_once()

    def test_contact_no_longer_permitted(self):
        contacts = self.connect()
        self.reply("ask:coordinator", during=lambda: self.studio.revoke(self.a))
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.decide(goal, contacts=contacts)["state"], "interrupted")
        self.assertFalse(self.a.outbox())

    def test_no_delegation_and_absent_contact(self):
        contacts = self.connect(delegate=False)
        self.reply("ask:coordinator")
        result = self.decide(self.a.goal(OBJECTIVE), contacts=contacts)
        self.assertEqual(result["state"], "failed")
        self.assertNotIn("ask:coordinator", str(self.llama.request.call_args))
        self.grant(delegate=True)
        self.reply("ask:marketing")
        result = self.decide(self.a.goal(OBJECTIVE), contacts=contacts)
        self.assertEqual(result["state"], "failed")
        self.assertFalse(self.a.outbox())

    def test_lost_receipt_cannot_be_rebound_to_another_question(self):
        contacts = self.connect()
        self.reply("ask:coordinator")
        goal = self.a.goal(OBJECTIVE)
        with patch.object(decisions, "_save", side_effect=OSError("Synthetic power loss")):
            with self.assertRaises(OSError):
                self.decide(goal, contacts=contacts)
        denied = self.decide(goal, contacts={"coordinator": "What about the next release?"})
        self.assertEqual(denied["state"], "help")
        self.assertFalse(self.a.outbox())
        self.assertEqual(self.decide(goal, contacts=contacts)["state"], "queued")
        self.llama.request.assert_called_once()

    def test_underdetermined_examples_do_not_install_a_preference(self):
        self.reply("practice", next="bm25:passages/low")
        cases = [dict(input="x", output="abc"), dict(input="y", output="abc")]
        goal = self.a.goal(OBJECTIVE, text="unknown", examples=cases)
        failure = self.decide(goal)
        self.assertEqual(failure["state"], "help")
        self.assertNotIn("next", failure)
        self.assertFalse(self.a.inspect()["tools"])
        self.assertEqual(self.decide(goal), failure)
        with self.a.store() as db:
            self.assertFalse(db.execute("SELECT * FROM agent_model_preferences").fetchall())

    def test_no_preference_minimal_action(self):
        self.llama.getresponse.return_value = http.reply(dict(model="local-test",
            choices=[dict(finish_reason="stop", message=dict(role="assistant", content="stdio"))],
            usage=dict(prompt_tokens=21, completion_tokens=11)))
        result = self.decide(self.a.goal(OBJECTIVE, text=LOG), allow_preference=False)
        self.assertEqual(result["state"], "completed")
        self.assertNotIn("next", result)
        self.assertEqual(result["receipt"]["tokens"]["output_tokens"], 11)

    def test_preference_change_during_call_wins(self):
        self.reply("answer", "stdio", next="bm25:passages/high",
                   during=lambda: self.a.prefer("local:extractive", objective=OBJECTIVE))
        goal = self.a.goal(OBJECTIVE, text=LOG)
        self.assertEqual(self.decide(goal)["state"], "interrupted")
        self.assertEqual(self.a.run(goal=goal)["receipt"]["route"], "local:extractive")


@ENGINE
class AutomaticHandoffs(TestCase):
    def fixture(self, kind):
        f=kind()
        self.addCleanup(f.doCleanups)
        f.setUp()
        return f

    def cold(self, agent):
        return Agent(agent.path)

    def _summary_hold(self, *, selected):
        f=self.fixture(Decisions)
        agent=f.a
        agent.synthesize("Artifact",CASES,objective=OBJECTIVE)
        if selected:
            goal=agent.goal(OBJECTIVE,text="Release crate[home]",tool="Artifact")
            f.reply("select:1",body="crate[home]")
            choice=agent.run(goal=goal,decide=True,route=LLAMA)
            self.assertEqual(choice["state"],"ready")
            self.assertEqual(self.cold(agent).run(goal=goal)["state"],"ready")
        else:
            goal=agent.goal(OBJECTIVE,tool="Artifact",**source_ref.record("Release crate[home]"))
            self.assertEqual(agent.run(goal=goal,route="bm25:passages",steps=2)["state"],"ready")
            choice=None
        # A priced but entirely synthetic grant makes a stale automatic
        # summary observably reserve more work. No real endpoint is used.
        self.enterContext(patch.dict(os.environ,{"DECISION_HANDOFF_TEST":"synthetic-ordinary-handoff-test"}))
        f.grant(route=OPENAI,key_env="DECISION_HANDOFF_TEST",payer="fixture-paid",
                budget_micros=100000,input_rate=1000,output_rate=1000,efforts=["low"])
        agent.prefer(OPENAI)
        with agent.store() as db:
            original=db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0]
            self.assertEqual(tuple(db.execute("SELECT state,phase FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("ready","summarize"))
        ordinary=decisions.agent_local.run
        held=[]
        def overlap(*args,**kwargs):
            # A distinct cold named worker attempts an unavailable route.
            # The hold is a real runtime result, not an edited database row.
            held.append(ordinary(self.cold(agent),goal=goal,route="llama:not-granted",effort="",steps=1))
            self.assertEqual(held[-1]["state"],"held")
            return ordinary(*args,**kwargs)
        with patch.object(decisions.agent_local,"run",side_effect=overlap), \
                patch.object(agent_models,"complete",return_value=("home",(10,4))) as model:
            result=self.cold(agent).run(decide=True)
            self.assertEqual(result["state"],"held")
            model.assert_not_called()
        with agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,phase,reason FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("held","summarize",held[0]["reason"]))
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],original)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
        self.assertEqual(self.cold(agent).run(decide=True)["state"],"idle")
        with patch.object(agent_models,"complete",return_value=("home",(10,4))) as model:
            result=self.cold(agent).run(goal=goal)
            self.assertEqual((result["text"],result["receipt"]["route"]),("home",OPENAI))
            self.assertEqual(result.get("decision"),choice)
            self.assertEqual(self.cold(agent).run(goal=goal,decide=True),result)
            model.assert_called_once()
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],original+1)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)

    def test_selected_summary_does_not_override_a_new_named_hold(self):
        self._summary_hold(selected=True)

    def test_regular_summary_does_not_override_a_new_named_hold(self):
        self._summary_hold(selected=False)

    def test_unstructured_initial_handoff_does_not_override_a_new_named_hold(self):
        f=self.fixture(Decisions)
        agent=f.a
        agent.prefer("local:extractive")
        goal=agent.goal(OBJECTIVE,text=LOG)
        original=decisions.agent_local.run
        held=[]
        def overlap(*args,**kwargs):
            with agent.store() as db:
                state,step,marker,deadline=db.execute("SELECT state,step,lease,deadline FROM goals WHERE id=?",
                                                     (goal,)).fetchone()
                self.assertEqual((state,step,deadline),("routing",0,0))
                self.assertTrue(marker)
                self.assertEqual(marker,kwargs["preclaim"])
            held.append(original(self.cold(agent),goal=goal,route="llama:not-granted",effort="",steps=1))
            self.assertEqual(held[-1]["state"],"held")
            return original(*args,**kwargs)
        with patch.object(decisions.agent_local,"run",side_effect=overlap), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            self.assertEqual(self.cold(agent).run(decide=True)["state"],"held")
            model.assert_not_called()
        with agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,reason,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("held",held[0]["reason"],"",0))
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        self.assertEqual(self.cold(agent).run(decide=True)["state"],"idle")
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            result=self.cold(agent).run(goal=goal,route="local:extractive")
            self.assertEqual(result["state"],"completed")
            self.assertEqual(self.cold(agent).run(goal=goal,decide=True),result)
            model.assert_called_once()
        # An actual fresh routing handoff is still eligible before its lease.
        other=agent.goal("Which item failed?",text=LOG)
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            result=self.cold(agent).run(decide=True)
            self.assertEqual((result["state"],result["goal"]),("completed",other))
            model.assert_called_once()


    def _saved_ordinary_plan(self):
        f=self.fixture(Decisions)
        agent=f.a
        agent.synthesize("Artifact",CASES,objective=OBJECTIVE)
        goal=agent.goal(OBJECTIVE,tool="Artifact",**source_ref.record("Release crate[home]"))
        self.enterContext(patch.dict(os.environ,{"DECISION_HANDOFF_TEST":"synthetic-ordinary-handoff-test"}))
        f.grant(route=OPENAI,key_env="DECISION_HANDOFF_TEST",payer="fixture-paid",
                budget_micros=100000,input_rate=1000,output_rate=1000,efforts=["low"])
        agent.prefer(OPENAI)
        # Lose the ordinary local plan checkpoint after its actual model receipt.
        with patch.object(decisions.agent_local.Personal,"_save",side_effect=OSError("Lost checkpoint")), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            with self.assertRaises(OSError):
                self.cold(agent).run(goal=goal,route="bm25:passages")
            model.assert_called_once()
        with agent.store() as db:
            row=db.execute("SELECT * FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertEqual((row["state"],row["phase"],row["lease"],row["deadline"]),("routing","plan","",0))
            receipt=ai.receipt(db,agent.actor,decisions.agent_local._step(agent.identity,row).key)
            self.assertEqual((receipt["state"],receipt["route"]),("completed","bm25:passages"))
        return agent,goal,receipt["usage_ref"]

    def _saved_plan_race(self, *, hold):
        agent,goal,receipt=self._saved_ordinary_plan()
        actual=decisions._decide
        selected,proceed=Event(),Event()
        def overlap(*args,**kwargs):
            handoff=actual(*args,**kwargs)
            self.assertIsInstance(handoff,decisions._Ordinary)
            self.assertEqual(handoff.goal,goal)
            selected.set()
            self.assertTrue(proceed.wait(15))
            return handoff
        with patch.object(decisions,"_decide",side_effect=overlap), \
                patch.object(agent_models,"complete",return_value=("home",(10,4))) as model, \
                ThreadPoolExecutor(max_workers=1) as pool:
            automatic=pool.submit(self.cold(agent).run,decide=True)
            try:
                self.assertTrue(selected.wait(15))
                self.assertEqual(self.cold(agent).run(goal=goal,steps=2 if hold else 1)["state"],"ready")
                if hold:
                    stopped=self.cold(agent).run(goal=goal,route="llama:not-granted")
                    self.assertEqual(stopped["state"],"held")
            finally:
                proceed.set()
            self.assertEqual(automatic.result(15)["state"],"held" if hold else "ready")
            model.assert_not_called()
        with agent.store() as db:
            row=db.execute("SELECT state,phase,reason FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertEqual(tuple(row),("held","summarize",stopped["reason"]) if hold else ("ready","tool",""))
            self.assertEqual([r[0] for r in db.execute("SELECT usage_ref FROM agent_model_runs")],[receipt])
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],int(hold))
        if hold:
            self.assertEqual(self.cold(agent).run(decide=True)["state"],"idle")
        else:
            self.assertEqual(self.cold(agent).run(decide=True)["state"],"ready")
        with patch.object(agent_models,"complete",return_value=("home",(10,4))) as model:
            recovered=self.cold(agent).run(goal=goal)
            self.assertEqual((recovered["state"],recovered["text"]),("completed","home"))
            self.assertEqual(self.cold(agent).run(goal=goal,decide=True),recovered)
            model.assert_called_once()
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],2)
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)

    def test_saved_ordinary_plan_preserves_newer_named_hold(self):
        self._saved_plan_race(hold=True)

    def test_saved_ordinary_plan_does_not_advance_a_newer_ready_step(self):
        self._saved_plan_race(hold=False)

    def test_saved_ordinary_plan_automatic_recovery_still_works(self):
        agent,goal,receipt=self._saved_ordinary_plan()
        with patch.object(agent_models,"complete",return_value=("home",(10,4))) as model:
            self.assertEqual(self.cold(agent).run(decide=True)["state"],"ready")
            model.assert_not_called()
        with agent.store() as db:
            self.assertEqual(tuple(db.execute("SELECT state,phase FROM goals WHERE id=?",(goal,)).fetchone()),
                             ("ready","tool"))
            self.assertEqual([r[0] for r in db.execute("SELECT usage_ref FROM agent_model_runs")],[receipt])
        self.assertEqual(self.cold(agent).run(decide=True)["state"],"ready")
        with patch.object(agent_models,"complete",return_value=("home",(10,4))) as model:
            self.assertEqual(self.cold(agent).run(decide=True)["text"],"home")
            model.assert_called_once()
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)

    def _fresh_ordinary(self, **options):
        agent=self.fixture(Decisions).a
        agent.prefer("local:extractive")
        return agent,agent.goal(OBJECTIVE,text=LOG,**options)

    def _handoff_row(self,agent,goal):
        with agent.store() as db:
            return tuple(db.execute("SELECT state,phase,step,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone())

    def _pause_after_ordinary_selection(self,agent,goal,*,state,steps=None,synthetic=False,pause=True,named=False):
        original=decisions._decide
        selected,release=Event(),Event()
        def overlap(*args,**kwargs):
            handoff=original(*args,**kwargs)
            self.assertIsInstance(handoff,decisions._Ordinary)
            self.assertTrue(handoff.preclaim)
            self.assertEqual(self._handoff_row(agent,goal)[3:],(handoff.preclaim,0))
            selected.set(); self.assertTrue(release.wait(15))
            return handoff
        completion=dict(return_value=("home",(10,4))) if synthetic else dict(wraps=agent_models.complete)
        with patch.object(decisions,"_decide",side_effect=overlap), \
                patch.object(agent_models,"complete",**completion) as model,ThreadPoolExecutor(1) as pool:
            stale=pool.submit(self.cold(agent).run,decide=True,steps=steps,
                              **({"goal":goal} if named else {}))
            try:
                self.assertTrue(selected.wait(15))
                if pause:
                    self.cold(agent).pause()
                self.cold(agent).resume(recover=True)
            finally:
                release.set()
            self.assertEqual(stale.result(15)["state"],state)
            model.assert_not_called()
        self.assertEqual(self._handoff_row(agent,goal)[3:],("",0))

    def test_pause_or_explicit_recovery_invalidates_fresh_ordinary_selection(self):
        for pause in (True,False):
            with self.subTest(pause=pause):
                if pause:
                    agent,goal=self._fresh_ordinary()
                else:
                    goal=agent.goal(OBJECTIVE,text=LOG)
                self._pause_after_ordinary_selection(agent,goal,state="interrupted",pause=pause)
                self.assertEqual(self.cold(agent).run(decide=True)["state"],"held")
                with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
                    done=self.cold(agent).run(goal=goal,route="bm25:passages")
                    self.assertEqual((done["state"],done["receipt"]["route"]),("completed","bm25:passages"))
                    model.assert_called_once()

    def test_newer_named_selection_with_same_checkpoint_cannot_be_replaced(self):
        agent,goal=self._fresh_ordinary()
        first=decisions._decide(agent,"","","",None,True,scheduled=True)
        old=self._handoff_row(agent,goal)
        newer=decisions._decide(self.cold(agent),goal,"bm25:passages","",None,True,scheduled=True)
        live=self._handoff_row(agent,goal)
        self.assertEqual(old[:3],live[:3])
        self.assertNotEqual(first.preclaim,newer.preclaim)
        self.assertEqual(live[3:],(newer.preclaim,0))
        with patch.object(decisions,"_decide",return_value=first), \
                patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            self.assertEqual(self.cold(agent).run(decide=True)["state"],"interrupted")
            model.assert_not_called()
        self.assertEqual(self._handoff_row(agent,goal),live)
        # The newer process may also die before adopting its marker. A cold
        # automatic poll holds the unspent override; the operator may name it.
        self.assertEqual(self.cold(agent).run(decide=True)["state"],"held")
        self.assertEqual(self._handoff_row(agent,goal)[3:],("",0))
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            done=self.cold(agent).run(goal=goal,route="bm25:passages",decide=True)
            self.assertEqual((done["state"],done["receipt"]["route"]),("completed","bm25:passages"))
            model.assert_called_once()

    def test_restricted_automatic_ready_selection_does_not_survive_pause(self):
        agent,goal=self._fresh_ordinary(context="minimal")
        self._pause_after_ordinary_selection(agent,goal,state="ready")
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            self.assertEqual(self.cold(agent).run(decide=True)["state"],"completed")
            model.assert_called_once()

    def test_saved_ordinary_plan_selection_does_not_survive_pause(self):
        agent,goal,receipt=self._saved_ordinary_plan()
        self._pause_after_ordinary_selection(agent,goal,state="interrupted",steps=3,synthetic=True)
        with agent.store() as db:
            self.assertEqual([r[0] for r in db.execute("SELECT usage_ref FROM agent_model_runs")],[receipt])
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='run'").fetchone())
        with patch.object(agent_models,"complete",return_value=("home",(10,4))) as model:
            self.assertEqual(self.cold(agent).run(decide=True,steps=1)["state"],"ready")
            model.assert_not_called()
            self.assertEqual(self.cold(agent).run(decide=True,steps=2)["text"],"home")
            model.assert_called_once()
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)

    def test_named_ready_restricted_answer_selection_does_not_survive_recovery(self):
        agent,goal=self._fresh_ordinary(context="minimal")
        self._pause_after_ordinary_selection(agent,goal,state="ready",named=True,pause=False)
        with agent.store() as db:
            self.assertFalse(db.execute("SELECT 1 FROM agent_model_runs").fetchone())
        with patch.object(agent_models,"complete",wraps=agent_models.complete) as model:
            self.assertEqual(self.cold(agent).run(goal=goal,decide=True)["state"],"completed")
            model.assert_called_once()

    def test_named_ready_saved_tool_selection_does_not_survive_recovery(self):
        f=self.fixture(Decisions)
        agent=f.a
        agent.synthesize("Artifact",CASES,objective=OBJECTIVE)
        agent.prefer(LLAMA)
        goal=agent.goal(OBJECTIVE,text="Release crate[home]",tool="Artifact")
        f.reply("select:1",body="crate[home]")
        original=self.cold(agent).run(goal=goal,decide=True)
        self.assertEqual(original["state"],"ready")
        self._pause_after_ordinary_selection(agent,goal,state="ready",steps=2,
                                             synthetic=True,named=True,pause=False)
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='run'").fetchone())
        with patch.object(agent_models,"complete",return_value=("home",(10,4))) as model:
            done=self.cold(agent).run(goal=goal,decide=True,steps=2)
            self.assertEqual((done["text"],done.get("decision")),("home",original))
            model.assert_called_once()
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_tool_runs WHERE phase='run'").fetchone()[0],1)
        f.llama.request.assert_called_once()

    def _structured_tail_after_recovery(self, *, named, pause):
        f=self.fixture(Decisions)
        agent=f.a
        agent.synthesize("Artifact",CASES,objective=OBJECTIVE)
        agent.prefer(LLAMA)
        goal=agent.goal(OBJECTIVE,text="Release crate[home]",tool="Artifact")
        f.reply("select:1",body="crate[home]")
        ordinary,complete=decisions.agent_local.run,agent_models.complete
        selected,release=Event(),Event()
        claims=[]
        def overlap(*args,**kwargs):
            row=self._handoff_row(agent,goal)
            self.assertEqual(row[:3],("ready","tool",1))
            claim=kwargs.get("preclaim","")
            claims.append(claim)
            self.assertEqual(row[3:],(claim,0))
            selected.set(); self.assertTrue(release.wait(15))
            return ordinary(*args,**kwargs)
        def answer(route,prompt,**kwargs):
            return complete(route,prompt,**kwargs) if kwargs.get("schema") or kwargs.get("functions") else ("home",(10,4))
        with patch.object(decisions.agent_local,"run",side_effect=overlap), \
                patch.object(agent_models,"complete",side_effect=answer) as model,ThreadPoolExecutor(1) as pool:
            stale=pool.submit(self.cold(agent).run,decide=True,steps=3,
                              **({"goal":goal} if named else {}))
            try:
                self.assertTrue(selected.wait(15))
                if pause:
                    self.cold(agent).pause()
                self.cold(agent).resume(recover=True)
            finally:
                release.set()
            stopped=stale.result(15)
            self.assertEqual(stopped["state"],"ready")
            self.assertEqual(stopped["decision"]["state"],"ready")
            self.assertTrue(claims[0])
            model.assert_called_once()
        with agent.store() as db:
            self.assertEqual(db.execute("SELECT count(*) FROM agent_model_runs").fetchone()[0],1)
            self.assertFalse(db.execute("SELECT 1 FROM agent_tool_runs WHERE phase='run'").fetchone())
        with patch.object(agent_models,"complete",return_value=("home",(10,4))) as model:
            done=self.cold(agent).run(goal=goal,steps=2)
            self.assertEqual((done["text"],done["decision"]),("home",stopped["decision"]))
            model.assert_called_once()
        f.llama.request.assert_called_once()

    def test_automatic_structured_tail_does_not_survive_pause(self):
        self._structured_tail_after_recovery(named=False,pause=True)

    def test_named_structured_tail_does_not_survive_pause(self):
        self._structured_tail_after_recovery(named=True,pause=True)

    def test_named_structured_tail_does_not_survive_explicit_recovery(self):
        self._structured_tail_after_recovery(named=True,pause=False)

    def test_named_structured_tail_adopts_the_current_marker(self):
        f=self.fixture(Decisions)
        agent=f.a
        agent.synthesize("Artifact",CASES,objective=OBJECTIVE)
        agent.prefer(LLAMA)
        goal=agent.goal(OBJECTIVE,text="Release crate[home]",tool="Artifact")
        f.reply("select:1",body="crate[home]")
        complete=agent_models.complete
        def answer(route,prompt,**kwargs):
            return complete(route,prompt,**kwargs) if kwargs.get("schema") or kwargs.get("functions") else ("home",(10,4))
        with patch.object(agent_models,"complete",side_effect=answer) as model:
            done=self.cold(agent).run(goal=goal,decide=True,steps=3)
            self.assertEqual((done["state"],done["text"],model.call_count),("completed","home",2))
            self.assertEqual(done["decision"]["state"],"ready")
        self.assertEqual(self._handoff_row(agent,goal)[3:],("",0))
        f.llama.request.assert_called_once()

    def test_preclaim_rollback_and_duplicate_cannot_release_adopted_lease(self):
        agent,goal=self._fresh_ordinary()
        handoff=decisions._decide(agent,"","","",None,True,scheduled=True)
        self.assertTrue(handoff.preclaim)
        initial=self._handoff_row(agent,goal)
        def rollback(*args):
            raise RuntimeError("Before claim commit")
        with self.assertRaisesRegex(RuntimeError,"Before claim commit"):
            decisions.agent_local.run(self.cold(agent),goal=goal,route=handoff.route,effort=handoff.effort,
                                      steps=1,selection=rollback,preclaim=handoff.preclaim)
        self.assertEqual(self._handoff_row(agent,goal),initial)
        with self.assertRaises(ValueError):
            self.cold(agent).reply_policy(goal,recover=False)
        self.assertEqual(self._handoff_row(agent,goal),initial)
        entered,release=Event(),Event()
        complete=agent_models.complete
        def answer(*args,**kwargs):
            row=self._handoff_row(agent,goal)
            self.assertEqual(row[3],handoff.preclaim)
            self.assertGreater(row[4],decisions.agent_local.now())
            entered.set(); self.assertTrue(release.wait(15))
            return complete(*args,**kwargs)
        with patch.object(decisions,"_decide",return_value=handoff), \
                patch.object(agent_models,"complete",side_effect=answer) as model,ThreadPoolExecutor(1) as pool:
            running=pool.submit(self.cold(agent).run,decide=True)
            try:
                self.assertTrue(entered.wait(15))
                active=self._handoff_row(agent,goal)
                self.assertEqual(self.cold(agent).run(decide=True)["state"],"busy")
                self.assertEqual(self._handoff_row(agent,goal),active)
            finally:
                release.set()
            done=running.result(15)
            self.assertEqual(done["state"],"completed")
            self.assertEqual(self.cold(agent).run(decide=True),done)
            model.assert_called_once()
        self.assertEqual(self._handoff_row(agent,goal)[3:],("",0))

    def test_manual_reconsideration_supersedes_unclaimed_summary(self):
        agent=self.fixture(Decisions).a
        tool=agent.synthesize("Artifact",CASES,objective=OBJECTIVE)
        goal=agent.goal(OBJECTIVE,tool="Artifact",**source_ref.record("Release crate[home]"))
        self.assertEqual(agent.run(goal=goal,route="bm25:passages",steps=2)["state"],"ready")
        with agent.store() as db:
            step,raw=db.execute("SELECT step,receipt FROM checkpoints WHERE goal=? AND phase='tool'",(goal,)).fetchone()
            observed=json.loads(raw)["usage_ref"]
        handoff=decisions._decide(agent,"","","",None,True,scheduled=True)
        initial=self._handoff_row(agent,goal)
        self.assertEqual(initial[3:],(handoff.preclaim,0))
        cold=self.cold(agent)
        with self.assertRaises(ValueError):
            cold.replan(goal,tool=tool["id"],observed="not-this-observation")
        self.assertEqual(self._handoff_row(agent,goal),initial)
        cold.replan(goal,tool=tool["id"],observed=observed)
        live=self._handoff_row(agent,goal)
        self.assertEqual(live,("ready","plan",step+2,"",0))
        with patch.object(decisions,"_decide",return_value=handoff),patch.object(agent_models,"complete") as model:
            self.assertEqual(self.cold(agent).run(decide=True)["state"],"ready")
            model.assert_not_called()
        self.assertEqual(self._handoff_row(agent,goal),live)
        self.assertEqual(self.cold(agent).run(goal=goal,steps=3)["text"],"home")

    def test_manual_peer_cancellation_supersedes_unclaimed_tool(self):
        from tests.test_agent_reply_recovery import Recovery, discovery
        from studio import agent_wasm
        f=self.fixture(Recovery)
        agent=f.agent
        goal,question=f.ask()
        f.answer(question)
        agent.synthesize(discovery.NAME,discovery.fixture.CASES,objective=discovery.NAME)
        agent.sync()
        self.assertEqual(f.reopen().run()["next"],"tool")
        handoff=decisions._decide(f.reopen(),"","","",None,True,scheduled=True)
        self.assertEqual(self._handoff_row(agent,goal)[3:],(handoff.preclaim,0))
        self.assertEqual(self.cold(agent).reply_policy(goal,recover=False)["reply_policy"],"manual")
        with agent.store() as db:
            row=db.execute("SELECT state,phase,lease,deadline FROM goals WHERE id=?",(goal,)).fetchone()
            self.assertEqual(tuple(row),("help","tool","",0))
        with patch.object(decisions,"_decide",return_value=handoff), \
                patch.object(agent_wasm,"run",side_effect=AssertionError("No retired tool")):
            self.assertEqual(self.cold(agent).run(decide=True)["state"],"help")
        f.t.h.llama.request.assert_called_once()


class HostedAutomaticHandoffs(AutomaticHandoffs):
    def setUp(self):
        self.directory=operator_directory(self)
        self.secret=os.urandom(32)

    def fixture(self, kind):
        from studio.agent_store import Slot
        create=Agent.create
        slots=[]
        def independent(path,name,**kw):
            slot="handoff" if not slots else f"handoff-{len(slots)}"
            slots.append(slot)
            return create(Slot(self.directory,slot,self.secret),name,**kw)
        with patch.object(Agent,"create",side_effect=independent):
            return super().fixture(kind)

    def cold(self, agent):
        from studio.agent_store import Slot
        return Agent(Slot(self.directory,"handoff",self.secret))


class HostedPreferences(TestCase):
    def _decision_status(self, method):
        from studio.agent_store import Slot
        fixture = Decisions(method)
        self.addCleanup(fixture.doCleanups)
        fixture.setUp(path=Slot(operator_directory(self), "decision-status", os.urandom(32)))
        getattr(fixture, method)()

    def test_unknown_receipt_status_survives_route_retirement_and_new_choice(self):
        self._decision_status("test_unknown_receipt_status_survives_route_retirement_and_new_choice")

    def test_interrupted_automatic_decision_reports_original_unknown_after_route_revoke(self):
        self._decision_status("test_interrupted_automatic_decision_reports_original_unknown_after_route_revoke")

    def test_unknown_paid_decision_status_survives_credential_rotation(self):
        self._decision_status("test_unknown_paid_decision_status_survives_credential_rotation")

    def test_current_preference_and_anchor_seek_retained_choices(self):
        self._decision_status("test_current_preference_and_anchor_seek_retained_choices")
