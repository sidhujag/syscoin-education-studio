"""The direct owner reminder and an explicit lookup may point at the same DM."""
from copy import deepcopy
from unittest import TestCase

from studio import agent_memory as memory


class RecallOrder(TestCase):
    def setUp(self):
        self.bare = {"id": 2, "body": "Check the print run."}
        self.full = dict(self.bare, speech=["25 pages"], earlier_check="earlier", live_refs=[1])
        self.pointer = self.card("Lookup", self.bare, lookup=True)
        self.direct = self.card("Direct", self.full)

    @staticmethod
    def card(label, item, *, lookup=False):
        key = str(item["id"])
        return dict(view={"topic": label}, origins={"events": {key: memory.stamp(item)}},
                    lookups=[key] if lookup else [])

    def reopen(self, *cards, source=None):
        plan = memory.Context(1, "owner", "", cards=cards, event=4, recall=(4, 2))
        saved = deepcopy(plan)
        result = memory.opened(plan, [{"id": 4}, self.full if source is None else source], "proof")
        self.assertEqual(plan, saved)
        self.assertEqual((result.recall, result.check), ((4, 2), "proof"))
        return {c["view"]["topic"]: c["view"].get("sources", []) for c in result.cards}

    def test_accepted_direct_context_is_included_once_in_both_rank_orders(self):
        for cards in ((self.direct, self.pointer), (self.pointer, self.direct)):
            with self.subTest(first=cards[0]["view"]["topic"]):
                self.assertEqual(self.reopen(*cards), {"Lookup": [], "Direct": [self.full]})

    def test_a_lookup_alone_never_imports_speech_or_earlier_lines(self):
        self.assertEqual(self.reopen(self.pointer), {"Lookup": [self.bare]})

    def test_an_outdated_direct_lesson_cannot_enrich_a_still_valid_lookup(self):
        new = dict(self.full, speech=["29 pages"])
        self.assertEqual(self.reopen(self.direct, self.pointer, source=new), {"Lookup": [self.bare]})
        self.assertEqual(self.reopen(self.pointer, self.direct, source=dict(new, body="Changed")), {})
        self.assertEqual(self.reopen(self.pointer, self.direct, source={"id": 7}), {})

    def test_an_oversized_direct_reminder_does_not_evict_the_smaller_source(self):
        large = dict(self.full, speech=["é" * 3300])
        direct = self.card("Too large", large)
        self.assertEqual(self.reopen(self.pointer, direct, source=large), {"Lookup": [self.bare]})

    def test_partially_withdrawn_multi_source_lesson_cannot_enrich_a_lookup(self):
        self.direct["origins"]["events"]["1"] = memory.stamp({"id": 1, "body": "Withdrawn"})
        self.assertEqual(self.reopen(self.pointer, self.direct), {"Lookup": [self.bare]})
