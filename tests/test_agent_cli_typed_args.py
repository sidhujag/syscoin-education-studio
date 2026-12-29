"""Explicit CLI JSON must not silently replace typed values."""
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_cli, agent_cloud, agent_models, source_ref
from studio.agent import Agent


class TypedArguments(TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(TemporaryDirectory())) / "worker"
        self.agent = Agent.create(self.path, "Exact input reader")
        model = self.enterContext(patch.object(
            agent_models, "complete", side_effect=AssertionError("No inference needed")))
        self.addCleanup(model.assert_not_called)

    def command(self, *args, factory=Agent, backend=None):
        out, err = StringIO(), StringIO()
        backend = ["--db", str(self.path)] if backend is None else backend
        with redirect_stdout(out), redirect_stderr(err):
            try:
                code = agent_cli.main(factory, [*backend, *args])
            except SystemExit as error:
                code = error.code
        return code, out.getvalue(), err.getvalue()

    def held(self):
        goal = self.agent.goal("Count items.", tool="auto", args={"count": 1}, local_only=True)
        self.assertEqual(self.agent.run(goal=goal)["state"], "help")
        return goal

    def input(self, command, raw):
        if command == "goal":
            query = ["goal", "Count items.", "--tool", "auto", "--local-only"]
        else:
            query = ["replan", self.held(), "--tool", "auto"]
        return [*query, "--args", raw]

    def snapshot(self):
        with self.agent.store() as db:
            return [list(map(tuple, db.execute("SELECT * FROM " + table + " ORDER BY rowid")))
                    for table in ("goals", "checkpoints", "agent_model_runs")]

    def accepted(self, command, raw):
        code, out, err = self.command(*self.input(command, raw))
        self.assertEqual((code, err), (0, ""))
        result = json.loads(out)
        with self.agent.store() as db:
            state, args = db.execute("SELECT state,arguments FROM goals WHERE id=?",
                                     (result["goal"],)).fetchone()
        self.assertEqual(state, "ready")
        return json.loads(args)

    def refused(self, command, raw, reason):
        request = self.input(command, raw)
        before = self.snapshot()
        factory = Mock(wraps=Agent)
        code, out, err = self.command(*request, factory=factory)
        self.assertEqual(code, 2, (out, err))
        self.assertEqual(out, "")
        self.assertIn("argument --args:", err)
        self.assertIn(reason, err)
        factory.assert_not_called()
        self.assertEqual(self.snapshot(), before)

    def test_large_integral_decimal_tokens_keep_exact_integer_value(self):
        for command in ("goal", "replan"):
            for raw, expected in (("9007199254740993.0", 9007199254740993),
                                  ("-9.007199254740993e15", -9007199254740993)):
                with self.subTest(command=command, raw=raw):
                    value = self.accepted(command, '{"count":' + raw + '}')["count"]
                    self.assertIs(type(value), int)
                    self.assertEqual(value, expected)

    def test_rounded_fraction_and_repeated_fields_cannot_mutate_a_goal(self):
        cases = [('{"ratio":0.1234567890123456789}', "Use exact JSON numbers."),
                 ('{"ratio":9007199254740992.5}', "Use exact JSON numbers."),
                 ('{"count":2,"count":3}', "Repeated JSON field."),
                 ('{"items":[{"count":2,"count":3}]}', "Repeated JSON field.")]
        for command in ("goal", "replan"):
            for raw, reason in cases:
                with self.subTest(command=command, raw=raw):
                    self.refused(command, raw, reason)

    def test_nonfinite_values_are_refused_before_opening_state(self):
        for command in ("goal", "replan"):
            for raw in ("NaN", '{"count":Infinity}', "[-Infinity]"):
                with self.subTest(command=command, raw=raw):
                    self.refused(command, raw, "Use exact JSON numbers.")

    def test_explicit_choices_are_checked_before_opening_state(self):
        renderer = ["grant-anam", "--label", "local", "--organization", "Studio"]
        commands = [
            ["goal", "Read.", "--selection"], ["provide", "item", "text", "--selection"],
            ["replan", "item", "--tool", "auto", "--selection"],
            ["goal", "Read.", "--loop"], ["continuation", "--approve"],
            [*renderer, "--media"], [*renderer, "--creation"],
        ]
        for command in commands:
            for raw in ('{"nested":[{"limit":1,"limit":2}]}', '{"x":0.1234567890123456789}', '[NaN]'):
                with self.subTest(command=command, raw=raw):
                    factory = Mock(side_effect=AssertionError("Opened state"))
                    code, out, err = self.command(*command, raw, factory=factory)
                    self.assertEqual((code, out), (2, ""))
                    self.assertIn(f"argument {command[-1]}:", err)
                    factory.assert_not_called()

    def test_conflicting_source_starts_do_not_choose_a_different_passage(self):
        text = "orchard dates"
        choice = json.dumps(source_ref.locate(text, "dates"))
        args = ["goal", "Read.", "--tool", "auto", "--text", text, "--selection"]
        before = self.snapshot()
        self.assertEqual(self.command(*args, '{"start":0,' + choice[1:])[0], 2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(self.command(*args, choice)[0], 0)

    def test_both_examples_files_are_checked_before_opening_state(self):
        path = self.path.parent / "pairs.json"
        for command in (["goal", "Read."], ["synthesize", "reader", "--objective", "Read."]):
            args = [*command, "--examples", str(path)]
            for raw in ('[{"input":"ax","output":"a","output":"x"},{"input":"by","output":"y"}]',
                        '[{"input":"ax","output":Infinity}]'):
                with self.subTest(command=command, raw=raw):
                    path.write_text(raw, encoding="utf-8")
                    factory = Mock(side_effect=AssertionError("Opened state"))
                    code, out, err = self.command(*args, factory=factory)
                    self.assertEqual((code, out, json.loads(err)["state"]), (2, "", "error"))
                    factory.assert_not_called()
            path.write_text(json.dumps([dict(input="pkg[zip]", output="zip"),
                                        dict(input="pkg[test]", output="test")]), encoding="utf-8")
            self.assertEqual(self.command(*args)[0], 0)

    def test_recursive_typed_arguments_refuse_cleanly_before_opening_state(self):
        import sys
        for command in ("goal", "replan"):
            for depth in (sys.getrecursionlimit()+100, max(11000,sys.getrecursionlimit()*11)):
                raw="["*depth+"0"+"]"*depth
                args=self.input(command,raw)
                before=self.snapshot()
                for backend in (None,["--cloud","worker"]):
                    with self.subTest(command=command,depth=depth,backend=backend):
                        factory=Mock(side_effect=AssertionError("Opened state"))
                        with patch.object(agent_cloud,"deployment",side_effect=AssertionError("Opened cloud")) as deploy:
                            code,out,err=self.command(*args,factory=factory,backend=backend)
                        self.assertEqual((code,out),(2,""))
                        self.assertIn("JSON value is nested too deeply.",err)
                        factory.assert_not_called()
                        deploy.assert_not_called()
                        self.assertEqual(self.snapshot(),before)
            # Keep a deep but supported ordinary input exact, not a new
            # arbitrary JSON depth allowance or a domain-specific rewrite.
            depth=min(768,max(1,sys.getrecursionlimit()-160))
            value=self.accepted(command,"["*depth+"0"+"]"*depth)
            for _ in range(depth):
                self.assertIs(type(value),list)
                self.assertEqual(len(value),1)
                value=value[0]
            self.assertEqual(value,0)

    def test_recursive_example_files_refuse_before_either_backend(self):
        import sys
        depth=max(11000,sys.getrecursionlimit()*11)
        path=self.path.parent/"nested.json"
        path.write_text("["*depth+"0"+"]"*depth,encoding="utf-8")
        before=self.snapshot()
        for command in (["goal","Read."],["synthesize","reader","--objective","Read."]):
            for backend in (None,["--cloud","worker"]):
                with self.subTest(command=command,backend=backend):
                    factory=Mock(side_effect=AssertionError("Opened state"))
                    with patch.object(agent_cloud,"deployment",side_effect=AssertionError("Opened cloud")) as deploy:
                        code,out,err=self.command(*command,"--examples",str(path),factory=factory,backend=backend)
                    self.assertEqual((code,out),(2,""))
                    self.assertEqual(json.loads(err),dict(state="error",reason="JSON value is nested too deeply."))
                    factory.assert_not_called()
                    deploy.assert_not_called()
                    self.assertEqual(self.snapshot(),before)
                    # Some decoders (including CPython 3.14) accept this
                    # depth. Qualify the decoded-value path independently.
                    nested = 0
                    for _ in range(depth):
                        nested = [nested]
                    with patch.object(agent_cli,"_typed_args",return_value=nested), \
                         patch.object(agent_cloud,"deployment",side_effect=AssertionError("Opened cloud")) as deploy:
                        code,out,err=self.command(*command,"--examples",str(path),factory=factory,backend=backend)
                    self.assertEqual((code,out),(2,""))
                    self.assertEqual(json.loads(err),dict(state="error",reason="JSON value is nested too deeply."))
                    factory.assert_not_called()
                    deploy.assert_not_called()
                    self.assertEqual(self.snapshot(),before)

    def test_exact_ordinary_values_and_existing_cli_syntax_error(self):
        valid = '{"count":9007199254740993,"ratio":0.125,"items":[true,null,"résumé"]}'
        for command in ("goal", "replan"):
            with self.subTest(command=command):
                self.assertEqual(self.accepted(command, valid), dict(
                    count=9007199254740993, ratio=0.125, items=[True, None, "résumé"]))
                self.assertEqual(self.accepted(command, '"résumé"'), "résumé")
                self.refused(command, '{"count":', "argument --args:")
        # Keep the existing null/omitted argument meaning, rather than
        # turning an optional selector into a replacement typed input.
        self.assertIsNone(self.accepted("goal", "null"))
        self.assertEqual(self.accepted("replan", "null"), {"count": 1})
