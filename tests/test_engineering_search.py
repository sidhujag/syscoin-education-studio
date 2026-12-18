"""Decision and provenance checks for the offline parser-repair pilot."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from scripts import engineering_pilot as pilot, engineering_search as search
from studio import org_patch


EXAMPLES = [dict(input="0xdee1",expected=57057),dict(input="57057",expected=57057)]
PADDED = dict(input="057057",expected=57057)
HIDDEN = [PADDED,dict(input="00057057",expected=57057),dict(input="0XDEE1",expected=57057)]


def context(previous=None):
    return dict(files=[dict(path="sample.py",content=search.ORIGINAL,complete=True)],
                issue=dict(previous=previous))


class AdaptivePilot(TestCase):
    def execute(self, examples):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        record = pilot.run_adaptive(root, objective=pilot.OBJECTIVE, observations=examples)
        self.assertEqual(record, json.loads((root/"engineering.json").read_text()))
        self.assertEqual(record["state"],"verified")
        self.assertEqual(record["human_interventions"],0)
        self.assertIsNone(record["cost_micros"])
        self.assertGreater(record["elapsed_ms"],0)
        self.assertEqual(sum(method=="POST" and url.endswith("/pulls")
                             for method,url in record["requests"]),1)
        self.assertEqual(record["adaptive"]["observations"],examples)
        self.assertLessEqual(record["calls"],record["call_limit"])
        counts = record["adaptive"]["decision_counts"]
        self.assertEqual(counts["live_model_calls"],0)
        self.assertEqual(counts["worker_calls"],record["calls"])
        self.assertEqual(counts["local_patch_selections"]+counts["scripted_coordination_turns"],record["calls"])
        self.assertEqual(counts["verified_phases"],5*len(record["builds"]))
        self.assertEqual(counts["compatibility_runs"],len(record["builds"]))
        self.assertEqual(counts["simulated_github_requests"],len(record["requests"]))
        self.assertEqual(counts["scripted_owner_actions"],len(record["setup"]))
        return root, record

    def test_real_negative_reproduction_and_repair_from_later_ci(self):
        examples = [dict(**EXAMPLES[0],source="offline-check",observed=None), EXAMPLES[1],
                    dict(input="5700",expected=5700),dict(input="0x1644",expected=5700)]
        root, record = self.execute(examples)
        initial, revision = record["builds"]
        self.assertEqual(record["draft"]["head"],initial["head"])
        self.assertEqual(record["draft"]["ci"],"failed")
        self.assertNotEqual(initial["head"],revision["head"])
        self.assertEqual(len(record["grants"]),2)
        review = record["private_review"]
        self.assertNotEqual(review["actor"],review["reviewer"])
        evidence = record["adaptive"]
        first, after = evidence["initial"],evidence["revision"]
        self.assertEqual(first["baseline"]["failed"],[EXAMPLES[0],examples[-1]])
        self.assertIn("AssertionError",first["baseline"]["log"])
        fixed, = (t for t in first["trials"] if t["expression"]=="16")
        self.assertIn("356439 != 57057",fixed["log"])
        self.assertEqual(fixed["status"],"failure")
        self.assertEqual(first["selected"],"0")
        self.assertNotIn(PADDED,first["cases"])
        self.assertEqual(evidence["ci_failure"]["examples"],HIDDEN[:2])
        self.assertEqual(evidence["ci_failure"]["head"],initial["head"])
        self.assertEqual(evidence["ci_failure"]["log_sha256"],search.digest(initial["compatibility"]["log"]))
        self.assertEqual(after["baseline"]["failed"],HIDDEN[:2])
        self.assertEqual(after["baseline"]["source_sha256"],initial["source_sha256"])
        self.assertNotEqual(after["selected"],first["selected"])
        self.assertEqual(after["cases"],first["cases"]+HIDDEN[:2])
        self.assertNotIn(HIDDEN[-1],after["cases"])
        self.assertEqual(evidence["decision_counts"]["local_trials"],7)
        self.assertEqual(evidence["decision_counts"]["failed_trials"],4)
        self.assertEqual(evidence["decision_counts"]["local_patch_selections"],2)

        # Restore both Git bundles after disposal and independently rerun the held-out inputs.
        repo = root/"recheck"
        repo.mkdir()
        pilot.git(repo,"init","--quiet","--template=")
        for build,stage,expected in ((initial,first,"failure"),(revision,after,"success")):
            bundle = str(root/build["bundle"])
            pilot.git(repo,"bundle","verify",bundle)
            head = pilot.git(repo,"bundle","unbundle",bundle).split()[0]
            self.assertEqual(head,build["head"])
            self.assertEqual(pilot.git(repo,"rev-parse",head+"^"),record["pin"])
            source = org_patch._git(repo,"show",head+":sample.py").decode()
            tests = org_patch._git(repo,"show",head+":"+pilot.TEST).decode()
            self.assertEqual(search.digest(source),stage["selected_sha256"])
            self.assertEqual(search.digest(tests),stage["tests_sha256"])
            self.assertEqual(pilot.compatibility(source)["status"],expected)
            self.assertEqual(build["compatibility"]["status"],expected)
            self.assertTrue(all(c["status"]=="passed" for c in build["checks"].values()))

    def test_visible_padded_input_changes_first_edit_and_avoids_unused_grant(self):
        root, record = self.execute(EXAMPLES+[PADDED,dict(input="0b10101",expected=21)])
        evidence = record["adaptive"]
        self.assertIn("0b",evidence["initial"]["selected"])
        self.assertIn("0x",evidence["initial"]["selected"])
        self.assertIsNone(evidence["revision"])
        self.assertIsNone(evidence["ci_failure"])
        self.assertEqual(len(record["builds"]),1)
        self.assertEqual(record["draft"]["ci"],"passed")
        self.assertNotIn("followup",record["draft"])
        self.assertIsNone(record["private_review"])
        self.assertEqual(len(record["grants"]),1)
        self.assertEqual(record["calls"],1)
        self.assertFalse((root/"private-repair.patch").exists())
        self.assertIn("0b",(root/"proposal.patch").read_text())


class SearchBoundary(TestCase):
    def test_synthetic_metadata_never_replaces_measurements(self):
        examples = [dict(**row,observed=57057,source="local-pilot") for row in EXAMPLES]
        candidate = search.Search(examples)
        _, tests = candidate.propose(context())
        self.assertEqual(candidate.rounds[0]["baseline"]["failed"],EXAMPLES[:1])
        self.assertNotIn("local-pilot",tests)
        with self.assertRaisesRegex(ValueError,"Duplicate"):
            candidate.propose(context())

    def test_rejects_invalid_observations_and_unknown_source_before_launch(self):
        with patch.object(search.subprocess,"run") as run:
            for rows in ([], EXAMPLES*9, EXAMPLES+EXAMPLES, EXAMPLES[:1],
                         [dict(input="5",expected=5),EXAMPLES[1]],
                         [dict(input="0xff",expected=True),EXAMPLES[1]],
                         [dict(input="0xff",expected=2**32),EXAMPLES[1]],
                         [dict(input="0xff",expected=255,code="other"),EXAMPLES[1]],
                         [dict(input="0xff\nother",expected=255),EXAMPLES[1]],
                         [dict(input="0xff",expected=255,source="\n"),EXAMPLES[1]]):
                with self.subTest(rows=rows), self.assertRaises(ValueError):
                    pilot.run_adaptive("unused",objective=pilot.OBJECTIVE,observations=rows)
            with self.assertRaises(ValueError):
                search._trial(search.ORIGINAL+"print('unexpected')",EXAMPLES)
            wrong = context()
            wrong["files"][0]["content"] += "\n"
            with self.assertRaises(ValueError):
                search.Search(EXAMPLES).propose(wrong)
            run.assert_not_called()

    def test_inconsistent_representation_abstains(self):
        planner = search.Search([dict(input="0xdee1",expected=5700),EXAMPLES[1]])
        with self.assertRaisesRegex(ValueError,"No permitted parser"):
            planner.propose(context())
        self.assertIsNone(planner.selected)
        self.assertFalse(planner.rounds)

    def test_unverified_ci_or_different_patch_cannot_supply_examples(self):
        candidate = search.Search(EXAMPLES)
        source,_ = candidate.propose(context())
        first = dict(job=3,head="a"*40,compatibility=pilot.compatibility(source),
                     patch_sha256=search.digest("first patch"))
        seal = search.digest(json.dumps(first["compatibility"],sort_keys=True))
        receipt = dict(head=first["head"],ci="failed",failed=[pilot.CI],number=25,followup="recorded")
        previous = dict(id=3,head=receipt["head"],ci_failed=receipt["failed"],pull=25,patch="first patch")
        with self.assertRaises(ValueError):
            candidate.propose(context(previous))
        edited = deepcopy(first)
        edited["compatibility"]["failed"][0]["expected"] = 100
        with self.assertRaises(ValueError):
            candidate.observe(receipt,edited,seal)
        with self.assertRaises(ValueError):
            candidate.observe(dict(receipt,head="b"*40),first,seal)
        with self.assertRaises(ValueError):
            candidate.observe(dict(receipt,followup=""),first,seal)
        candidate.observe(receipt,first,seal)
        for key,value in (("pull",30),("head","b"*40),("id",4),("ci_failed",["unrelated"]),("patch","changed")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                candidate.propose(context(dict(previous,**{key:value})))
        self.assertEqual(len(candidate.rounds),1)
        new,tests = candidate.propose(context(previous))
        self.assertNotEqual(new,source)
        self.assertIn("057057",tests)
        with self.assertRaises(ValueError):
            candidate.propose(context(previous))
