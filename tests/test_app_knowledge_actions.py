"""Exercise private navigation through the owner API and original signed client."""
import json
from unittest import TestCase
from unittest.mock import patch

from studio import agent_apps, agent_models, agent_peers, agent_wasm, app_knowledge
from studio import org_apps, org_knowledge, org_library_view, org_peer_resources, org_peers, org_store
from studio.agent_store import digest, encode
from tests.borrowed_fixture import setup_fixture
from tests import peer_reviews
from tests import test_studio_apps
from tests.test_agent_peer_tools import echo
from tests.test_peer_records import need, recipe


class KnowledgeActions(TestCase):
    def setUp(self):
        f = self.f = setup_fixture(self,test_studio_apps.Apps())
        self.p, self.client = f.p, f.client
        f.service.apps = f.service.swarm.org_apps = org_apps.Hub(native=(app_knowledge.APP,))
        self.profile, = self.client.catalog()["items"]
        self.app = dict(app=self.profile["id"], revision=self.profile["revision"])
        self.owner_tools = {t["name"]: t for t in self.api("tools")["items"]}
        self.worker_tools = {t["name"]: t for t in self.client.tools(self.profile)["items"]}
        self.runner = agent_wasm.run
        for module, name in ((agent_models, "complete"), (org_peers.Board, "fetch"), (agent_wasm, "run")):
            self.enterContext(patch.object(module, name, side_effect=AssertionError("Read only")))

    def tearDown(self):
        self.f.discovery.assert_not_called()
        self.f.transport.assert_not_called()

    def api(self, action, **fields):
        return self.f.api(dict(action=action, **self.app, **fields))

    def owner(self, tool, args, request=None):
        return self.api("call", tool=tool["name"], version=tool["version"], arguments=args,
                        request_id=request or agent_apps.request_id())["item"]

    def worker(self, tool, args, request=None):
        client = agent_apps.Client(self.f.agent, self.p.exchange)
        current = client.describe(self.profile, tool)
        self.assertEqual(current["version"], tool["version"])
        return client.call(self.profile, tool, args, request_id=request or agent_apps.request_id())

    def notes(self, count, *, title="Orchard", shared=True):
        with self.p.db() as db:
            return [org_knowledge.remember(db, sector="studio", title=title, kind="note",
                    body=f"Check the fruit in row {n}.", source="Handbook", now=self.p.now,
                    shared=shared, member_id="" if shared else self.client.member) for n in range(count)]

    def assert_reference(self, result, action, tool, group):
        self.assertEqual((action["group"], action["tool"]["name"], action["tool"]["effect"]),
                         (group, tool, "read"))
        item = result["data"][group][action["row"]]
        self.assertEqual(action["arguments"], {"query": item["key"]})
        self.assertIn(item["title"], action["target"])
        self.assertIn(item["key"], action["target"])
        return item

    def test_owner_search_offers_one_category_for_writing_and_defaults_to_all(self):
        tool = self.owner_tools["search"]
        description = self.api("describe", tool="search", version=tool["version"])["item"]
        schema = description["inputSchema"]
        self.assertNotIn("kind", schema.get("required", []))
        self.assertEqual(schema["properties"]["kind"]["oneOf"], [
            {"const": "tool", "title": "Tools & skills"}, {"const": "writing", "title": "Notes"},
            {"const": "guide", "title": "Guides"}, {"const": "contested", "title": "Disputed"}])
        self.notes(1)
        self.assertEqual(self.owner(tool, {"query": "Orchard"})["data"]["total"], 1)

    def test_owner_selects_exact_row_and_pages_keep_every_filter(self):
        self.notes(14)
        self.notes(2, title="Unrelated")
        args = dict(query=" Orchard ", kind="writing")
        with self.p.db() as db:
            expected = org_library_view.page(db, self.p.now, search=args["query"], kind="writing")["items"]
        self.assertEqual(len(expected), 14)
        selected, pages, original = [], [], args.copy()
        with patch.object(org_library_view, "_detail", side_effect=AssertionError("No automatic read")):
            for offset in (0, 6, 12):
                page = self.owner(self.owner_tools["search"], args)
                pages.append(page)
                self.assertEqual(page["timestamps"], ["timestamp"])
                self.assertEqual(page["data"]["items"], expected[offset:offset+6])
                for action in page["actions"]:
                    if "row" in action:
                        selected.append(self.assert_reference(page, action, "open_reference", "items"))
                if offset < 12:
                    link, = [a for a in page["actions"] if "row" not in a]
                    self.assertEqual((link["label"], link["tool"]["name"]), ("Next page", "search"))
                    self.assertEqual(link["target"], "Knowledge · Notes · Orchard")
                    self.assertEqual(link["tool"]["version"], self.owner_tools["search"]["version"])
                    args = link["arguments"]
                    self.assertEqual(args, dict(original, before=page["data"]["before"]))
                else:
                    self.assertEqual(len(page["actions"]), 2)
        self.assertEqual(selected, expected)
        action = pages[1]["actions"][3]
        detail = self.owner(action["tool"], action["arguments"])["data"]
        self.assertEqual(detail["key"], expected[9]["key"])
        self.assertEqual(detail["body"], expected[9]["summary"])

    def test_stale_row_and_cursor_never_select_a_substitute(self):
        self.notes(8)
        page = self.owner(self.owner_tools["search"], dict(query="Orchard", kind="writing"))
        row, more = page["actions"][-2:]
        with self.p.db() as db:
            org_knowledge.withdraw(db, int(row["arguments"]["query"].split(":")[1]), now=self.p.now)
        for action in (row, more):
            self.assertRaises(org_store.Conflict, self.owner, action["tool"], action["arguments"])
        self.assertEqual(self.owner(self.owner_tools["search"], dict(query="Orchard"))["data"]["total"], 7)

    def test_owner_no_navigation_on_receipt_guest_or_disabled_installation(self):
        self.notes(1)
        request = agent_apps.request_id()
        args = dict(query="Orchard")
        page = self.owner(self.owner_tools["search"], args, request)
        choice, = page["actions"]
        receipt = self.api("receipt", request_id=request)["item"]
        self.assertEqual(receipt, self.owner(self.owner_tools["search"], args, request))
        self.assertFalse({"data", "actions", "timestamps"} & receipt.keys())
        self.assertNotIn("Orchard", encode(receipt))
        self.assertFalse(self.f.api(dict(action="catalog"), "guest")["items"])
        self.api("preferences", enabled=False)
        self.assertRaises(ValueError, self.owner, choice["tool"], choice["arguments"])

    def test_worker_follows_signed_group_keys_without_code_or_private_receipt_data(self):
        self.notes(1)
        self.notes(1, title="Orchard unpublished", shared=False)
        board = agent_peers.Client(self.f.agent, self.p.exchange)
        grant = board.sync()["grant"]
        target = board.publish(need(), grant=grant, operation="orchard")["id"]
        method = dict(recipe(target), title="Orchard")
        board.publish(method, grant=grant, operation="recipe")
        sent = board.publish(dict(method, format="tool", artifact=echo()), grant=grant, operation="tool")
        with self.p.db() as db, patch.object(agent_wasm, "run", self.runner):
            peer_reviews.review(db, self.p.now, sent["id"])
        with self.p.db() as db:
            knowledge = org_peer_resources.token(db, self.p.now, self.client.member, "knowledge")
        board.publish(dict(kind="lesson", title="Orchard", body="Inspect the final row."),
                      knowledge=digest(["reference_guides", dict(kind="guides", grant=knowledge)])[:16],
                      grant=grant, operation="report")
        page = self.worker(self.worker_tools["search"], {"query": "Orchard"})
        self.assertNotIn("unpublished", encode(page))
        self.assertNotIn("(module", encode(page))
        self.assertNotIn("open_reference", self.worker_tools)
        self.assertEqual({a["group"] for a in page["actions"]}, {"notes", "contributions", "tools", "lessons"})
        with self.p.db() as db:
            records = list(db.execute("SELECT request FROM org_peer_use"))
            self.assertEqual(len(records), 2)
            for request, in records:
                self.assertEqual(set(json.loads(request)["data"]), {"selector", "purpose"})
                self.assertNotIn("Orchard", request)
        for choice in page["actions"]:
            item = self.assert_reference(page, choice, "search", choice["group"])
            self.assertEqual(choice["tool"]["protocol"]["channel"], "reference-search")
            current = self.worker(choice["tool"], choice["arguments"])
            self.assertEqual(current["data"][choice["group"]], [item])
            self.assertNotIn("actions", current)
        saved = self.client.receipt(self.profile, page["request_id"])
        self.assertFalse({"data", "actions", "timestamps"} & saved.keys())

    def test_board_and_studio_notes_can_share_a_number(self):
        board = agent_peers.Client(self.f.agent, self.p.exchange)
        grant = board.sync()["grant"]
        target = board.publish(need(), grant=grant, operation="request")["id"]
        note = dict(recipe(target), format="note", title="Packing instructions")
        ref = board.publish(note, grant=grant, operation="board-note")["id"]
        self.assertIn(ref, self.notes(2))
        for key, group, title in ((f"note:{ref}", "contributions", note["title"]),
                                  (f"knowledge:{ref}", "notes", "Orchard")):
            args = dict(query=key)
            owner = self.owner(self.owner_tools["open_reference"], args)["data"]
            worker, = self.worker(self.worker_tools["search"], args)["data"][group]
            find, = self.client.discover(key, kinds=["note"])["items"]
            self.assertEqual((owner["key"], worker["key"], find["id"]), (key, key, key))
            self.assertEqual((owner["title"], worker["title"], find["title"]), (title, title, title))

    def test_worker_checks_current_revision_and_access_on_selection(self):
        note, = self.notes(1)
        page = self.worker(self.worker_tools["search"], dict(query="Orchard"))
        action, = page["actions"]
        with self.p.db() as db:
            org_knowledge.supersede(db, note, title="Orchard", body="Check only row two.",
                                     source="Handbook", now=self.p.now)
        self.assertEqual(self.worker(action["tool"], action["arguments"])["data"]["notes"], [])
        current = self.worker(self.worker_tools["search"], dict(query="Orchard"))
        second, = current["actions"]
        self.assertNotEqual(second["arguments"], action["arguments"])
        self.client.preferences(self.profile, enabled=False)
        self.assertRaises(ValueError, self.worker, second["tool"], second["arguments"])
        self.client.preferences(self.profile, enabled=True)
        self.p.share(False)
        self.assertRaises(ValueError, self.worker, second["tool"], second["arguments"])

    def test_guide_choices_keep_the_exact_key_and_do_not_follow_the_source(self):
        owner = self.owner(self.owner_tools["search"], {"kind": "guide"})
        guide = self.assert_reference(owner, owner["actions"][0], "open_reference", "items")
        page = self.worker(self.worker_tools["search"], {"query": "@guides:" + guide["title"]})
        link = next(a for a in page["actions"] if a["arguments"]["query"] == guide["key"])
        row = self.assert_reference(page, link, "search", "guides")
        self.assertNotIn(row["url"], encode(link))
        current = self.worker(link["tool"], link["arguments"])
        self.assertEqual(current["data"]["guides"], [row])
        self.assertNotIn("actions", current)

    def test_worker_empty_filtered_request_page_continues_without_claiming(self):
        board = agent_peers.Client(self.f.agent, self.p.exchange)
        grant = board.sync()["grant"]
        first = board.publish(need(exclusive=True), grant=grant, operation="older")["id"]
        other = board.publish(need(), grant=grant, operation="parent")["id"]
        for n in range(16):
            board.publish(dict(recipe(other), title=f"Report {n}"), grant=grant, operation=f"method-{n}")
        page = self.worker(self.worker_tools["opportunities"], {})
        self.assertEqual(page["data"]["items"], [])
        more, = page["actions"]
        self.assertEqual(more["label"], "Next page")
        self.assertEqual(more["arguments"], dict(before=page["data"]["before"]))
        self.assertEqual(more["tool"]["protocol"]["command"], "sync")
        last = self.worker(more["tool"], more["arguments"])
        self.assertEqual([r["id"] for r in last["data"]["items"]], [other, first])
        self.assertNotIn("actions", last)
        with self.p.db() as db:
            self.assertFalse(db.execute("SELECT 1 FROM org_peer_claims").fetchone())

    def test_signed_reference_search_reuses_one_current_scope_for_page_and_usage(self):
        from studio import org_agent_library as library
        note,=self.notes(1)
        self.notes(1,title="Orchard unpublished",shared=False)
        client=agent_apps.Client(self.f.agent,self.p.exchange)
        tool=client.describe(self.profile,self.worker_tools["search"],source_check=True)
        original=app_knowledge._search
        inspected=[]

        def search(c,args):
            with patch.object(library,"_access",wraps=library._access) as opened, \
                    patch.object(library,"_page",wraps=library._page) as read, \
                    patch.object(library,"_record",wraps=library._record) as used:
                result=original(c,args)
            opened.assert_called_once()
            read.assert_called_once()
            used.assert_called_once()
            self.assertIs(read.call_args.args[4],used.call_args.args[4])
            self.assertEqual(read.call_args.args[5],used.call_args.args[5])
            inspected.append(args["query"])
            return result

        key=f"knowledge:{note}"
        queries=["Orchard",key,"zzxqnnonyx"]
        with patch.object(app_knowledge,"_search",search):
            pages={query:client.call(self.profile,tool,dict(query=query),request_id=agent_apps.request_id(),
                                     source_check=True) for query in queries}
        self.assertEqual(inspected,queries)
        self.assertNotIn("unpublished",encode(pages))
        self.assertEqual([r["key"] for r in pages["Orchard"]["data"]["notes"]],[key])
        self.assertEqual(pages[key]["data"]["notes"],pages["Orchard"]["data"]["notes"])
        for group in ("notes","tools","contributions"):
            self.assertEqual(pages[queries[-1]]["data"][group],[])

        def ledger():
            with self.p.db() as db:
                return [dict(row) for row in db.execute("SELECT id,resource,request,result_digest,operation FROM org_peer_use ORDER BY id")]
        receipts=ledger()
        self.assertEqual(len(receipts),2*len(queries))
        self.assertEqual({row["resource"] for row in receipts},{"knowledge","tools"})
        for row in receipts:
            signed=json.loads(row["request"])
            self.assertEqual(signed["action"],"reference-search")
            self.assertEqual(set(signed["data"]),{"selector","purpose"})
            self.assertNotIn("Orchard",row["request"])
        for query,item in pages.items():
            self.assertTrue(client.check_source(self.profile,item["request_id"],item["source_stamp"],query=query))
            receipt=client.receipt(self.profile,item["request_id"])
            self.assertEqual(receipt,client.call(self.profile,tool,dict(query=query),request_id=item["request_id"],
                                                  source_check=True))
            self.assertFalse({"data","actions"} & receipt.keys())
        self.assertEqual(ledger(),receipts)
