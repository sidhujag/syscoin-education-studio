import unittest
from urllib.parse import urlencode

from studio import attention, triage
from tests.test_owner_workflow import OwnerWorkflowTests as _Owner


class InboxPages(unittest.TestCase):
    setUp = _Owner.setUp
    api = _Owner.api

    def seed(self):
        with triage._connection(self.path) as db, db:
            db.executemany("""INSERT INTO owner_attention
                (event_key,title,body,origin,speaker,source_ids,refs,mode,status,category,unread,created_at,updated_at)
                VALUES (?, ?, ?, 'community:github', 'Jürg', '[]','[]','openai','open','owner_question',1,?,?)""",
                ((str(n), f"Reader {n}", "Private 50%_off" if n == 14 else "Reading", n, n)
                 for n in range(159)))
        self.network = attention.enqueue(self.path, event_key="network:123:bridge", title="Route paused",
                                         body="Check the route.", origin="system", require_owner=True)
        self.review = attention.enqueue(self.path, event_key="preview-review:old", title="Review",
                                        body="Check the lesson.", origin="operator", require_owner=True)
        self.decision = attention.enqueue(self.path, event_key="old", title="Should we launch?",
                                          body="When should we publish?", origin="operator", require_owner=True)
        # Make the request old enough to have fallen out of the original 120-entry list.
        with triage._connection(self.path) as db, db:
            db.execute("UPDATE owner_attention SET updated_at=0 WHERE id=?", (self.decision,))

    def page(self, **kwargs):
        query = {"view": "open", **kwargs}
        status, result = self.api("/api/private/attention?" + urlencode(query), owner=True)
        self.assertEqual(status, 200, result)
        return result

    def test_all_items_reachable_and_priority_surfaces_among_discussions(self):
        self.seed()
        initial = attention.summary(self.path)
        self.assertEqual(initial["open"], 162)
        first = self.page()
        self.assertEqual(first["page"]["total"], 162)
        self.assertEqual(first["page"]["counts"]["priority"], 3)
        self.assertEqual(first["page"]["counts"]["discussion"], 159)
        self.assertEqual({entry["group"] for entry in first["items"][:3]}, {"network", "review", "decision"})
        self.assertEqual(len(self.page(view="priority")["items"]), 3)
        ids = [entry["id"] for start in range(0, 162, first["page"]["limit"])
               for entry in self.page(offset=start)["items"]]
        self.assertEqual(len(ids), 162)
        self.assertEqual(len(set(ids)), 162)
        self.assertEqual(initial, attention.summary(self.path))
        self.assertEqual(self.page(offset=500)["page"]["offset"], 144)
        self.assertNotIn("body", first["items"][0])
        self.assertNotIn("event_key", first["items"][0])

    def test_changes_in_other_tabs_cannot_skip_a_row(self):
        self.seed()
        first = self.page()
        query = {"view": "open", "offset": first["page"]["limit"], "snapshot": first["page"]["snapshot"]}
        second = self.page(**query)
        self.assertEqual(second["page"]["snapshot"], first["page"]["snapshot"])
        attention.act(self.path, self.network, "acknowledge")
        self.assertEqual(self.api("/api/private/attention?" + urlencode(query), owner=True)[0], 409)
        updated = self.page()
        self.assertEqual(updated["page"]["total"], first["page"]["total"])
        self.assertNotEqual(updated["page"]["snapshot"], first["page"]["snapshot"])

    def test_literal_private_search_and_bookmarks(self):
        self.seed()
        self.assertEqual(self.page(view="discussion", q="JÜRG")["page"]["total"], 159)
        self.assertEqual(self.page(q="50%_")["page"]["total"], 1)
        self.assertEqual(self.page(q="50%_")["items"][0]["title"], "Reader 14")
        self.assertEqual(self.page(q="%' or 1=1 --")["page"]["total"], 0)
        page = self.page(selected=1)
        self.assertGreater(page["page"]["offset"], 0)
        self.assertIn(1, [entry["id"] for entry in page["items"]])
        attention.act(self.path, self.decision, "resolve")
        page = self.page(view="discussion", q="nomatch", selected=self.decision)
        self.assertEqual((page["page"]["view"], page["page"]["q"]), ("all", ""))
        self.assertIn(self.decision, [entry["id"] for entry in page["items"]])
        self.assertEqual(self.page(view="resolved")["page"]["total"], 1)
        self.assertEqual(self.page(view="unread")["page"]["total"], 161)

    def test_anonymous_counters_only_and_query_validation(self):
        self.seed()
        for query in ("view=open&view=all", "view=hidden", "offset=-1", "selected=0", "q=" + "q" * 101):
            route = "/api/private/attention?" + query
            self.assertEqual(self.api(route)[0], 403)
            self.assertEqual(self.api(route, manager_client=True)[0], 403)
            self.assertEqual(self.api(route, owner=True)[0], 400)
        public = self.api("/api/state")[1]["attention"]
        self.assertEqual(set(public), {"revision", "open", "unread"})
        self.assertEqual(self.api("/api/private/attention", owner=True)[0], 200)


del _Owner
