"""Pure offline numeric-parser measurement and exact observation pinning."""
from copy import deepcopy
import json
from unittest import TestCase
from unittest.mock import patch

from scripts import engineering_search as search


EXAMPLES = [dict(input="0xdee1",expected=57057),dict(input="57057",expected=57057)]
PADDED = dict(input="057057",expected=57057)
HIDDEN = [PADDED,dict(input="00057057",expected=57057),dict(input="0XDEE1",expected=57057)]


def context(previous=None):
    return dict(files=[dict(path="sample.py",content=search.ORIGINAL,complete=True)],
                issue=dict(previous=previous))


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
                    search.Search(rows)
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
        first = dict(job=3,head="a"*40,compatibility=search._trial(source,HIDDEN+EXAMPLES),
                     patch_sha256=search.digest("first patch"))
        seal = search.digest(json.dumps(first["compatibility"],sort_keys=True))
        receipt = dict(head=first["head"],ci="failed",failed=["fixture-compatibility"],number=25,followup="recorded")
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

    def test_failing_observations_repair_and_passing_first_choice(self):
        candidate = search.Search(EXAMPLES)
        source, tests = candidate.propose(context())
        original = candidate.rounds[0]
        self.assertEqual(original["baseline"]["failed"], EXAMPLES[:1])
        self.assertEqual(original["selected"], "0")
        self.assertIn("test_input_", tests)
        compatibility = search._trial(source, HIDDEN+EXAMPLES)
        self.assertEqual(compatibility["failed"], HIDDEN[:2])
        first = dict(job=3,head="a"*40,compatibility=compatibility,
                     patch_sha256=search.digest("first patch"))
        receipt = dict(head=first["head"],ci="failed",failed=["fixture-compatibility"],
                       number=25,followup="recorded")
        candidate.observe(receipt,first,search.digest(json.dumps(compatibility,sort_keys=True)))
        previous = dict(id=3,head=receipt["head"],ci_failed=receipt["failed"],pull=25,patch="first patch")
        new,_ = candidate.propose(context(previous))
        second = candidate.rounds[1]
        self.assertEqual(second["baseline"]["failed"], HIDDEN[:2])
        self.assertEqual(second["baseline"]["source_sha256"], search.digest(source))
        self.assertNotIn(HIDDEN[-1],second["cases"])
        self.assertEqual(search._trial(new,HIDDEN+EXAMPLES)["status"],"success")
        initial = search.Search(EXAMPLES+[PADDED,dict(input="0b10101",expected=21)])
        ready,_ = initial.propose(context())
        self.assertIn("0b",initial.rounds[0]["selected"])
        self.assertIn("0x",initial.rounds[0]["selected"])
        self.assertEqual(search._trial(ready,HIDDEN+EXAMPLES)["status"],"success")
        self.assertIsNone(initial.ci)
