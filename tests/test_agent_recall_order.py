"""Generic exact source packing; the former owner-only remote merge is retired."""
from unittest import TestCase
from studio import agent_memory,agent_store


class SourcePacking(TestCase):
    @staticmethod
    def page(*ids):
        page=dict(source="mixed",scope=["workspace","reference","actor"],
                  items=[dict(id=ident,stamp="stamp-"+ident) for ident in ids])
        return {agent_store.digest(page):page}

    def test_same_source_once_in_both_rank_orders(self):
        first=self.page("a","b")
        second=self.page("b","c")
        for left,right in ((first,second),(second,first)):
            merged=agent_memory._merge_observations(left,right)
            page,=merged.values()
            self.assertEqual([i["id"] for i in page["items"]],["a","b","c"])

    def test_inconsistent_source_is_not_replaced_by_later_page(self):
        first=self.page("a")
        page=dict(next(iter(first.values())),items=[dict(id="a",stamp="changed")])
        second={agent_store.digest(page):page}
        self.assertEqual(agent_memory._merge_observations(first,second),{**first,**second})
