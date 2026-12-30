"""Operator-only memory controls on disposable personal stores and synthetic model replies."""
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from studio import agent, agent_cloud, agent_inference, client_provider
from studio.agent import Agent
from tests.agent_fixture import operator_directory
from tests import provider_fixtures as http


PROFILE = "I check the failing build before recommending a fix."
DEFAULT = dict(enabled=False, profile="", core=[], reflections=0)


class Setup(TestCase):
    def setUp(self):
        for method in ("socket.socket.connect", "socket.getaddrinfo"):
            self.enterContext(patch(method, side_effect=AssertionError("Stay offline.")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "personal"
        self.person = Agent.create(self.path, "Rowan Dale")
        self.remote = self.enterContext(patch.object(client_provider, "HTTPSConnection")).return_value

    def cli(self, *args, slot=None, status=0):
        backend = ["--cloud", slot] if slot else ["--db", str(self.path)]
        with redirect_stdout(StringIO()) as out, redirect_stderr(StringIO()) as err:
            code = agent.main([*backend, *args])
        self.assertEqual(code, status, err.getvalue())
        self.assertFalse(out.getvalue() if status else err.getvalue())
        return json.loads((err if status else out).getvalue())

    def test_default_and_review_are_read_only(self):
        before = self.path.read_bytes()
        with patch.object(self.person, "store", wraps=self.person.store) as opened:
            self.assertEqual(self.person.memory(), DEFAULT)
            self.assertEqual(self.person.reflections(), [])
            self.assertEqual(opened.call_count, 2)
            self.assertFalse(any(c.kwargs.get("write") for c in opened.call_args_list))
        self.assertEqual(self.cli("memory"), DEFAULT)
        self.assertEqual(self.cli("reflections"), {"reflections": []})
        self.assertEqual(self.path.read_bytes(), before)
        self.remote.request.assert_not_called()

    def test_change_only_supplied_settings_and_clear_core_without_deleting_notes(self):
        first = self.cli("remember", "Compare the exact revisions.")["memory"]
        second = self.person.remember("Check for missing packages.")
        settings = self.cli("memory", "--enable", "--profile", PROFILE, "--core", first, "--core", second)
        self.assertEqual(settings, dict(enabled=True, profile=PROFILE, core=[first, second], reflections=0))
        self.assertEqual(Agent(self.path).memory(), settings)
        self.assertEqual(self.cli("memory", "--core", second), dict(settings, core=[second]))
        self.assertEqual(self.cli("memory", "--disable"), dict(settings, enabled=False, core=[second]))
        self.assertEqual(self.person.memory(enabled=True), dict(settings, core=[second]))
        self.assertEqual(self.cli("memory", "--clear-core"), dict(settings, core=[]))
        self.assertEqual(self.cli("memory", "--profile", ""), dict(DEFAULT, enabled=True))
        self.assertEqual({r["id"] for r in self.person.inspect()["memories"]}, {first, second})
        self.remote.request.assert_not_called()

    def test_conflicting_options_do_not_change_the_slot(self):
        for options in (("--enable", "--disable"), ("--clear-core", "--core", "note")):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as error:
                agent.main(["--db", str(self.path), "memory", *options])
            self.assertEqual(error.exception.code, 2)
        self.assertEqual(self.person.memory(), DEFAULT)

    def test_invalid_update_rolls_back_and_does_not_echo_sensitive_text(self):
        note = self.person.remember("Keep the build number.")
        original = self.person.memory(enabled=True, profile=PROFILE, core=[note])
        secret = "sk-" + "example" * 5
        for options in (("--profile", secret), ("--profile", "I prefer " + "é" * 600),
                        ("--core", note, "--core", "missing")):
            error = self.cli("memory", "--disable", *options, status=2)
            self.assertEqual(error["state"], "error")
            self.assertNotIn(secret, str(error))
            self.assertEqual(Agent(self.path).memory(), original)

    def test_hosted_slot_api_and_cli_use_only_the_selected_identity(self):
        directory = operator_directory(self)
        fleet = agent_cloud.Fleet(directory, b"a" * 32)
        a = Agent.create(fleet.slot("build-1"), "Rowan Dale")
        b = Agent.create(fleet.slot("build-2"), "Eli Park")
        note = a.remember("Use an isolated build.")
        a.memory(enabled=True, core=[note])
        with patch.object(agent_cloud, "deployment", return_value=nullcontext(fleet)):
            self.cli("memory", "--profile", PROFILE, slot="build-1")
            self.assertEqual(self.cli("memory", slot="build-1"),
                             dict(enabled=True, profile=PROFILE, core=[note], reflections=0))
            self.cli("memory", "--core", note, slot="build-2", status=2)
            self.assertEqual(self.cli("reflections", slot="build-2"), {"reflections": []})
        self.assertEqual(b.memory(), DEFAULT)
        self.assertEqual(self.person.memory(), DEFAULT)
        self.remote.request.assert_not_called()

    def test_review_and_forget_a_real_personal_decision_after_restart(self):
        self.enterContext(patch.dict(os.environ, {"DECISION_MODEL": "synthetic-private-key-12345"}))
        route = "openai:test-chat"
        with self.person.store(write=True) as db:
            agent_inference.grant(db, self.person.actor, route=route, private=True, key_env="DECISION_MODEL",
                                  budget_micros=100000, input_rate=10, output_rate=5, efforts=["low"])
        note = self.person.remember("Record the failed artifact.")
        self.person.remember("A separate notebook entry.")
        self.cli("memory", "--enable", "--profile", PROFILE, "--core", note)
        reflection = dict(topic="Canary builds", insight="Check the artifact before retrying.",
                          importance="normal", used=[])
        def respond():
            packet=json.loads(self.remote.request.call_args.kwargs["body"])
            spec=next(t for t in packet["tools"] if t["name"]=="remember_reflection")
            args=dict(summary="",feeling="",performance=None,replaces=0) | reflection
            return http.reply(http.response(output=[
                dict(type="message",role="assistant",content=[dict(type="output_text",text="The package failed.")]),
                dict(type="function_call",call_id="canary",name="remember_reflection",
                     arguments=json.dumps({k:args[k] for k in spec["parameters"]["properties"]}))]))
        self.remote.getresponse.side_effect=respond
        goal = self.person.goal("Which step failed?", text="The Canary package failed.")
        answer = self.cli("run", "--goal", goal, "--route", route, "--decide")
        self.assertEqual(answer["text"], "The package failed.")
        self.assertNotIn(reflection["insight"], str(answer))
        packet = json.loads(self.remote.request.call_args.kwargs["body"])
        self.assertIn(PROFILE, str(packet))
        self.assertIn("Record the failed artifact.", str(packet))
        self.assertNotIn("A separate notebook entry.", str(packet))
        self.assertEqual(self.cli("memory")["reflections"], 1)
        records = Agent(self.path).reflections("Canary", limit=1)
        self.assertEqual(self.cli("reflections", "Canary", "--limit", "1"), {"reflections": records})
        self.assertEqual([r["insight"] for r in records], [reflection["insight"]])
        self.assertEqual(self.cli("reflections", "Alpine"), {"reflections": []})
        from studio import agent_memory, agent_store
        # An old derived term may not describe the retained original lesson.
        # A cold reader uses the original text, and a writer refreshes only tags.
        with self.person.store(write=True) as db:
            db.execute("PRAGMA user_version=0")
            db.execute("UPDATE agent_insights SET terms=?", (agent_store.encode([agent_store.digest("mining")[:16]]),))
        self.assertFalse(Agent(self.path).reflections("mining"))
        self.assertEqual(Agent(self.path).reflections("Canary"), records)
        with self.person.store(write=True) as db:
            agent_memory._refresh_terms(db)
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0],1)
        self.assertEqual(Agent(self.path).reflections("Canary"),records)
        self.assertEqual(self.cli("forget-reflection", records[0]["id"]), {"retired": 1})
        self.assertEqual(Agent(self.path).reflections(), [])
        self.assertEqual(self.cli("memory"), dict(enabled=True, profile=PROFILE, core=[note], reflections=0))
        self.remote.request.assert_called_once()
