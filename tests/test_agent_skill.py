"""The catalog shares data, and the worker chooses how to use it."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from studio import agent_peer_choice, agent_peer_tools as peer, agent_peer_work
from studio import agent_skill as skill, agent_store as store, agent_wasm as wasm
from studio.agent_release import release_parts, release_key
from tests.test_agent_peer_tools import GOAL, echo


def compose(*keys):
    return skill.compose(name="Proofreading", purpose="Check punctuation.",
                         instructions="Review each sentence and report omitted punctuation.", references=keys)


class Skills(TestCase):
    def setUp(self):
        self.enterContext(patch("socket.socket.connect", side_effect=AssertionError("Offline only.")))
        self.path = Path(self.enterContext(TemporaryDirectory())) / "worker"
        store.create(self.path, "Reader", "sam")
        self.items = {7: dict(record=dict(id=7, version=1, kind="contribution", format="tool", audience="studio",
                                          state="active", fingerprint=peer.fingerprint(echo())))}
        self.skill = compose("peer:7:1")
        self.cases = [dict(input=value, output=value) for value in ("Café", "北")]

    def test_references_are_inert_and_cross_runtime(self):
        keys = ["peer:1:2", "peer:2:1", "peer:3:1", "peer:4:1", "peer:5:1"]
        with patch.object(wasm, "run", side_effect=AssertionError("No execution on a read")):
            procedure = compose(*keys)
            self.assertEqual(procedure["references"], keys)
            self.assertEqual(set(procedure), {"abi","name","purpose","instructions","references"})
            self.assertEqual(skill.validate(json.loads(json.dumps(procedure))), procedure)
            self.assertEqual(compose()["references"], [])
            for key in keys:
                self.assertEqual(release_key(*release_parts(key)), key)
            self.assertEqual(peer.fingerprint(procedure), peer.fingerprint(compose(*reversed(keys))))
            self.assertNotEqual(store.digest(procedure), store.digest(compose(*reversed(keys))))

    def test_ambiguous_keys_or_old_executable_fields_are_rejected(self):
        for bad in ("", "peer:0:1", "peer:7", "peer:7:01", "unknown:1:1", "peer:7:1\n", "skill:7:1", "wasm:"+"a"*32+":1",
                    "wasm:abcdef:1", "peer:7:9007199254740992", "peer:9007199254740992:1", 7, None, {}):
            with self.subTest(bad=bad):
                self.assertRaises(ValueError, compose, bad)
        for extra in (dict(steps=[]), dict(references=["peer:7:1","peer:7:2"]), dict(references=None),
                      dict(instructions=""), dict(source="not a program"), dict(contract={"input": "string"})):
            self.assertRaises(ValueError, peer.validate, dict(self.skill, **extra))

    def test_source_is_inspectable_but_does_not_select_a_runner(self):
        program = dict(name="Read a report", purpose="Count its lines", runtime="Python 3",
                       abi=peer.TOOL_ABI, contract=dict(input="Report text", output="Line count"),
                       source="def count(text): return len(text.splitlines())")
        with patch.object(wasm, "run", side_effect=AssertionError("No implicit fallback")):
            self.assertEqual(peer.validate(program), program)
            self.assertEqual(peer.fingerprint(program), peer.fingerprint(dict(program, name="Alternate title")))
            self.assertNotEqual(peer.fingerprint(program), peer.fingerprint(dict(program, source="return 0")))
            for invalid in (dict(runtime=""), dict(source=""), dict(contract=dict(input="text")),
                            dict(abi=""), dict(private="unexpected")):
                self.assertRaises(ValueError, peer.validate, dict(program, **invalid))
            for item in (program, self.skill):
                self.assertRaises(ValueError, peer.run, None,"sam",item,"document",
                                  objective=GOAL,request_id="private",now=5)
                self.assertRaises(ValueError, peer.evaluate, None,"sam",item,self.cases,
                                  objective=GOAL,request_id="private",now=5)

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
            records.append(dict(records[0], id=key, skill=True, abi=card["abi"], fingerprint=peer.fingerprint(card)))
        records.append(dict(records[0], id=10, abi=peer.TOOL_ABI))
        records.append(dict(records[0], id=11))
        records[0]["abi"] = wasm.ABI
        study.client = Mock()
        study.client.pages.return_value = [dict(actor="sam", goal=GOAL, records=records)]
        with patch.object(study, "checked", return_value={8, 9, 10, 11}):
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
