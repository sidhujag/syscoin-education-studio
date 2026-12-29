"""Offline skill composition, independent local assessment and cold reuse."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_peer_choice, agent_peer_tools as peer, agent_peer_work
from studio import agent_skill as skill, agent_store as store, agent_tools, agent_wasm as wasm
from tests.test_agent_peer_tools import GOAL, echo, request
from tests.test_agent_tools import module


def fetched(key, artifact, **changes):
    record = dict(id=key, version=1, kind="contribution", format="tool", audience="studio",
                  state="active", fingerprint=peer.fingerprint(artifact))
    return dict(record=dict(record, **changes), artifact=artifact, validation="")


def suffix(mark):
    body = ("(memory.copy (i32.const 32768) (i32.const 0) (local.get 0)) "
            f"(i32.store8 offset=32768 (local.get 0) (i32.const {ord(mark)})) "
            "(i32.add (local.get 0) (i32.const 1))")
    return dict(echo(), source=module(body))


def compose(*components):
    return skill.compose(name="Proofreading", purpose="Check punctuation.",
                         instructions="Annotate each sentence.", components=components)


def examples():
    return [dict(input="Sunrise", output="Morning", observed="Morning"),
            dict(input="Lune", output="Moon", observed="Moon")]


class Skills(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only.")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "worker"
        store.create(self.path, "Reader", "sam")
        self.items = {7: fetched(7, suffix("!")), 8: fetched(8, suffix("?"))}
        self.skill = compose(*self.items.values())
        self.parts = skill.resolve(self.skill, self.items.__getitem__)
        self.cases = [dict(input=value, output=value+"!?") for value in ("Café", "北")]

    def test_only_public_ordered_pins_survive_composition(self):
        fetch = Mock(side_effect=self.items.__getitem__)
        with patch.object(wasm, "run", side_effect=AssertionError("Browsing cannot execute.")):
            self.assertEqual(skill.resolve(self.skill, fetch), self.parts)
            self.assertEqual([call.args[0] for call in fetch.call_args_list], [7, 8])
            self.assertEqual(skill.resolve(compose(), None), ())
        self.assertNotIn("source", json.dumps(self.skill))
        self.assertEqual(set(self.skill["steps"][0]), {"id", "version", "fingerprint"})
        identity = peer.fingerprint(self.skill)
        self.assertEqual(identity, peer.fingerprint(dict(self.skill, name="New", instructions="Edited")))
        other = compose(fetched(12, self.parts[0], version=2), fetched(25, self.parts[1]))
        self.assertEqual(identity, peer.fingerprint(other))
        self.assertNotEqual(wasm.digest(self.skill), wasm.digest(other))
        self.assertNotEqual(identity, peer.fingerprint(compose(*reversed(self.items.values()))))
        self.assertNotEqual(peer.fingerprint(compose()), peer.fingerprint(dict(compose(), instructions="Revised")))
        copy = peer.validate(self.skill)
        copy["steps"][0]["version"] = 2
        self.assertEqual(peer.fingerprint(self.skill), identity)

    def test_bad_pins_contracts_and_extra_fields_fail_before_loading(self):
        pin, _ = self.skill["steps"]
        for changes in (dict(id=True), dict(version=0), dict(version=1.0), dict(fingerprint="X"*64),
                        dict(source="unreviewed"), dict(id=2**53)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                peer.validate(dict(self.skill, steps=[dict(pin, **changes)]))
        for invalid in (dict(self.skill, steps=[pin]*(skill.MAX_STEPS+1)),
                        dict(self.skill, instructions=" "), dict(self.skill, abi="unknown"),
                        dict(self.skill, capabilities=["send"]), dict(self.skill, contract={"input":"integer"}),
                        dict(compose(), contract=dict(input="integer", output="string"))):
            with self.assertRaises(ValueError):
                peer.validate(invalid)
        with self.assertRaises(ValueError):
            compose(self.items[7], fetched(9, echo("integer")))
        with self.assertRaises(ValueError):
            compose(fetched(9, self.skill))

    def test_reopen_requires_live_exact_primitive_every_time(self):
        for change in (dict(id=8), dict(version=2), dict(state="superseded"), dict(state="pending"),
                       dict(state="withdrawn"), dict(audience="team"), dict(oversight=True),
                       dict(historical=True), dict(skill=True), dict(format="recipe"), dict(kind="evidence"),
                       dict(fingerprint="a"*64)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                skill.resolve(self.skill, lambda n: fetched(n, self.items[n]["artifact"], **change))
        with self.assertRaises(PermissionError):
            skill.resolve(self.skill, Mock(side_effect=PermissionError))
        with patch.object(wasm, "run") as runner:
            for parts in ((), self.parts[::-1], (self.parts[0], self.skill)):
                with self.assertRaises(ValueError):
                    peer.measure(self.skill, self.cases, components=parts)
            runner.assert_not_called()

    def test_real_chain_receipts_and_unseen_inputs_survive_cold_reopen(self):
        def check(db, **kw):
            return peer.evaluate(db, "sam", self.skill, self.cases, pin=True, **request("check"), **kw)

        def use(db, **kw):
            return peer.run(db, "sam", self.skill, "Blue", **request("use"), **kw)

        with store.database(self.path, write=True) as db:
            agent_tools.install(db)
            with self.assertRaises(ValueError):
                use(db, components=self.parts)
            with patch.object(wasm, "run", wraps=wasm.run) as runner:
                checked = check(db, components=self.parts)
            self.assertEqual([c.args[2] for c in runner.call_args_list], [["Café","北"],["Café!","北!"]])
            self.assertEqual((checked["ok"], checked["calls"], checked["executions"]), (True, 2, 4))
            self.assertEqual(peer.pinned(db, "sam", objective=GOAL), [self.skill])
        with store.database(self.path, write=True) as db:
            used = use(db, components=self.parts)
            self.assertEqual((used["value"], used["calls"], used["executions"], used["fresh"]), ("Blue!?", 2, 2, True))
            self.assertEqual(used["validation_ref"], checked["receipt_id"])
            self.assertEqual(used["module_sha256"], checked["module_sha256"])
            self.assertGreater(used["fuel"], 0)
            self.assertGreater(used["elapsed_ns"], 0)
        with store.database(self.path, write=True) as db, patch.object(wasm, "run") as runner:
            self.assertEqual(check(db), checked)
            self.assertEqual(use(db), used)
            with self.assertRaises(ValueError):
                peer.run(db, "sam", self.skill, "Changed", **request("use"), components=self.parts)
            with self.assertRaises(ValueError):
                peer.evaluate(db, "sam", dict(self.skill, name="New"), self.cases,
                              **request("repeat"), components=self.parts)
            peer.suspend(db, "sam", self.skill, reason="Check the examples again.", **request("pause"))
            self.assertFalse(peer.pinned(db, "sam", objective=GOAL))
            with self.assertRaises(ValueError):
                peer.run(db, "sam", self.skill, "After", **request("after"), components=self.parts)
            self.assertEqual(peer.receipt(db, "sam", used["receipt_id"]), used)
            self.assertEqual(db.execute("SELECT count(*) FROM org_cost_usage").fetchone()[0], 2)
            runner.assert_not_called()

    def test_non_string_intermediate_excludes_failed_cases(self):
        parse = dict(echo(), contract=dict(input="string", output="integer"))
        annotate = dict(suffix("!"), contract=dict(input="integer", output="string"))
        chain = compose(fetched(1, parse), fetched(2, annotate))
        cases = [dict(input="123",output="123!"), dict(input="no number",output="bad!")]
        _, result = peer.measure(chain, cases, components=(parse, annotate))
        self.assertEqual((result["ok"],result["passed"],result["calls"],result["executions"]), (False,1,2,3))

    def test_failed_sandbox_cannot_create_a_usable_pin(self):
        with store.database(self.path, write=True) as db, patch.object(wasm, "engine_path", return_value=None):
            bad = peer.evaluate(db, "sam", self.skill, self.cases, pin=True, **request("fail"), components=self.parts)
            self.assertEqual((bad["calls"], bad["executions"], bad["error"]), (1, 0, wasm.UNAVAILABLE))
            self.assertFalse(bad["module_sha256"])
            self.assertFalse(peer.pinned(db, "sam", objective=GOAL))
        with store.database(self.path, write=True) as db:
            good = peer.evaluate(db, "sam", self.skill, self.cases, **request("recover"), components=self.parts)
            self.assertTrue(good["ok"])

    def test_worked_examples_are_explicit_private_observations_without_a_run(self):
        guide = dict(compose(), instructions="Read this. A tool named Echo could help.")
        with store.database(self.path, write=True) as db, patch.object(wasm, "run") as runner:
            kwargs = dict(**request("example"), pin=True)
            signed = peer.evaluate(db, "sam", guide, examples(), **kwargs)
            self.assertEqual((signed["ok"], signed["assessment"], signed["passed"]), (True, "examples", 2))
            self.assertEqual([signed[k] for k in ("fuel", "elapsed_ns", "calls", "executions")], [0]*4)
            self.assertNotIn("module_sha256", signed)
            self.assertNotIn("usage_ref", signed)
            self.assertEqual(peer.evaluate(db, "sam", guide, examples(), **kwargs), signed)
            self.assertEqual(peer.pinned(db, "sam", objective=GOAL), [guide])
            with self.assertRaises(ValueError):
                peer.run(db, "sam", guide, "Echo", components=self.parts, **request("use"))
            with self.assertRaises(ValueError):
                peer.evaluate(db, "sam", guide, examples(), **request("repeat"))
            failed = examples()
            failed[0]["observed"] = "Different"
            _, measured = peer.measure(guide, failed)
            self.assertEqual((measured["ok"], measured["passed"]), (False, 1))
            for bad in ([failed[0]]*2, failed[:1], self.cases, [dict(failed[0], observed=""), failed[1]]):
                with self.assertRaises(ValueError):
                    peer.measure(guide, bad)
            runner.assert_not_called()

    def test_text_study_offers_only_a_primitive_even_with_identical_titles(self):
        from studio.agent import Agent
        row = dict(operation="study", version=1, approval="local",
                   assignment=json.dumps(dict(share=False, objective="Review", topic="Proofreading",
                                              cases=self.cases, calls=2, examples=[], checks=self.cases)),
                   binding=json.dumps(dict(goal=GOAL, member="sam", grant="current")),
                   progress=json.dumps(dict(authored=None, posted=None, answers={}, seen=[], attempts=[])))
        study = agent_peer_work.Study(Agent(self.path), row, 1, None)
        records = [dict(self.items[7]["record"], actor="other", title="Proofreading", body="Test", source="Example",
                        checks=0, uses=0, recommended=False)]
        for key, card in enumerate([compose(), self.skill], 8):
            records.append(dict(records[0], id=key, skill=True, fingerprint=peer.fingerprint(card)))
        study.client = Mock()
        study.client.pages.return_value = [dict(actor="sam", goal=GOAL, records=records)]
        with patch.object(study, "checked", return_value={8, 9}):
            _, prompt, _, _ = agent_peer_choice._menu(study, [0], 1)
        self.assertEqual(list(json.loads(prompt)["candidates"]), ["try_7"])
        self.assertEqual(study.match()[1], [records[0]])
        study.client.fetch.assert_not_called()
        # Even if a stale selection points to a skill, it cannot acquire step grants.
        study.client.fetch.return_value = dict(record=records[1], artifact=compose(), validation="")
        with patch.object(study, "finish", return_value="ready"), patch.object(wasm, "run") as runner:
            self.assertEqual(study.consider(records[1], 0), "ready")
            self.assertEqual(study.progress["seen"], [8])
            runner.assert_not_called()
