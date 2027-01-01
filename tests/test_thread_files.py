"""Synthetic owner history, using the same media and link readers as chat."""
from unittest import TestCase
from uuid import uuid4

from studio import cloud_briefing, cloud_thread_files as library
from studio import org_chat, org_chat_cleanup, org_store as store
from tests import historical_workspace_fixture as runtime
from tests.native_pg_metrics import measure_reads
from tests.native_signed_checks import assert_read_only


class ThreadFiles(TestCase):
    def setUp(self):
        f = self.f = runtime.History()
        self.addCleanup(f.doCleanups)
        f.setUp()

    def page(self, thread="dm:engineering", category="links", before=0, *, swarm=None):
        return library.read(swarm or self.f.swarm, self.f.now, thread, category, before)

    def messages(self, texts):
        with store.database(self.f.path, write=True) as db:
            return [store.event(db, self.f.now, "owner", "message", "Question", body,
                                peer="engineering", notify=True) for body in texts]

    def hosted(self, files):
        # Synthetic native media rows; the real reader sees metadata only,
        # not these deliberately recognizable preview bytes.
        positions={}
        with self.f.path.pool.connection() as pg:
            for event, _, mime, size in files:
                slot=positions.get(event,0)
                positions[event]=slot+1
                pg.execute("""INSERT INTO studio_media(id,mime,size,preview,event_id,position)
                    VALUES(%s,%s,%s,%s,%s,%s)""",(uuid4(),mime,size,b"synthetic-private-preview",event,slot))
        return self.f.swarm

    def test_visible_urls_are_distinct_and_keep_balanced_paths(self):
        body = ("[details](https://a.test/wiki/Title_(part)). "
                "«HTTPS://b.test:8080/c?a=x&b=y#part» "
                "http://[::1]/ok! https://a.test/wiki/Title_(part) "
                "<https://例子.test/紹介> https://d.test/query?q=[test]].")
        key = self.f.ask("engineering", body)
        self.assertEqual(self.page(), dict(thread="dm:engineering", category="links", before=0,
            items=[dict(id=key, member_id="owner", created_at=self.f.now, links=[
                "https://a.test/wiki/Title_(part)", "HTTPS://b.test:8080/c?a=x&b=y#part",
                "http://[::1]/ok", "https://例子.test/紹介", "https://d.test/query?q=[test]"])]))

    def test_prose_links_match_chat_and_respect_explicit_destinations(self):
        root = "https://example.invalid/lesson"
        links = [root + "/" + str(i) for i in range(4)]
        exact = [root + "?q=ماذا" + mark for mark in "،؛؟۔.)"]
        body = "راجع " + " ثم ".join(url + mark for url, mark in zip(links, "،؛؟۔"))
        body += " " + " ".join("<" + url + ">،" for url in exact)
        body += " " + root + "/أ،ب " + root + "/%D8%9F <" + root + "؟"
        self.f.ask("engineering", body)
        self.assertEqual(self.page()["items"][0]["links"],
                         links + exact + [root + "/أ،ب", root + "/%D8%9F", root])

    def test_reject_non_web_malformed_overlong_and_account_urls(self):
        self.messages(["javascript:bad mailto:a@b.test ftp://x.test http:///bad http://[oops "
                       "https://a:b@x.test/ https://x.test:70000 https://x.test:abc "
                       "https://a.test\\@b.test https://b.test/p\u202eq https://a%20b.test "
                       "nothttps://x.test https://user@example.test",
                       "https://big.test/" + "x"*2048])
        self.assertEqual(self.page()["items"], [])

    def test_sparse_history_pages_and_continuation_during_new_messages(self):
        old, = self.messages(["First https://a.test"])
        self.messages(["No attachments"] * (library._SCAN + 1))
        self.f.restart()
        page = self.page()
        self.assertEqual(page["items"], [])
        self.assertGreater(page["before"], old)
        self.f.ask("engineering", "A newer one https://b.test")
        older = self.page(before=page["before"])
        self.assertEqual([r["id"] for r in older["items"]], [old])
        self.assertEqual(older["before"], 0)

    def test_dense_history_is_exhaustive_without_quoting_or_reading(self):
        ids = self.messages([f"See https://e.test/{i}" for i in range(3 * library._PAGE + 1)])
        with store.database(self.f.path, write=True) as db:
            store.event(db, self.f.now, "owner", "message", "https://title.test", "Repeat?",
                        peer="engineering", reply_to=ids[0])
        before, seen = 0, []
        while True:
            page = self.page(before=before)
            self.assertLessEqual(len(page["items"]), library._PAGE)
            seen.extend(item["id"] for item in page["items"])
            before = page["before"]
            if not before:
                break
            self.assertLessEqual(before, seen[-1])
        self.assertEqual(seen, ids[::-1])
        self.assertEqual(self.f.one("SELECT sum(unread) FROM org_events")[0], len(ids))
        self.assertEqual(self.f.rows("SELECT * FROM org_chat_seen"), [])

    def test_pair_group_dm_and_trash_are_separate(self):
        self.f.ask("rpc", "Private https://dm.test")
        with store.database(self.f.path, write=True) as db:
            pair = store.event(db, self.f.now, "rpc", "handoff", "Tip", "Go to https://pair.test",
                               peer="engineering", notify=True)
            group = org_chat.change(db, self.f.now, dict(action="create_group", title="Pilot",
                                     members=["rpc", "engineering"]))["group_id"]
            post = org_chat.post(db, self.f.now, dict(group_id=group, revision=1,
                                 body="Visit https://group.test"), actor="rpc")["event_id"]
        key = f"group:{group}"
        cursors = [tuple(r) for r in self.f.rows("SELECT * FROM org_chat_members")]
        self.assertEqual([r["id"] for r in self.page(key)["items"]], [post])
        self.assertEqual(self.page("pair:engineering:rpc")["items"], [
            dict(id=pair, created_at=self.f.now, member_id="rpc", links=["https://pair.test"])])
        self.assertEqual(self.page("dm:rpc")["items"][0]["links"], ["https://dm.test"])
        self.assertEqual(cursors, [tuple(r) for r in self.f.rows("SELECT * FROM org_chat_members")])
        with store.database(self.f.path, write=True) as db:
            org_chat_cleanup._trash(db, self.f.now, "gone", [group], [pair, post])
        self.assertEqual(self.page("pair:engineering:rpc")["items"], [])
        with self.assertRaises(store.Conflict):
            self.page(key)
        with self.assertRaises(ValueError):
            self.page("trash:"+key)

    def test_former_byline_only_for_returned_sources(self):
        from unittest.mock import patch
        from studio import org_people_view
        with store.database(self.f.path, write=True) as db:
            author = store.member(db, "rpc")["name"]
            event = store.event(db, self.f.now, "rpc", "handoff", "Tip", "See https://guide.test",
                                peer="engineering", notify=True)
            store.event(db, self.f.now, "engineering", "handoff", "Note", "Plain text", peer="rpc", notify=True)
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='rpc'", (self.f.now,))
        self.hosted([(event, "a", "image/png", 99)])
        thread = "pair:engineering:rpc"
        self.assertEqual(cloud_briefing.conversation(self.f.swarm, thread, None)["names"], {"rpc":author})
        for category in ("media", "links"):
            with patch.object(org_people_view, "former_names", wraps=org_people_view.former_names) as lookup:
                row, = self.page(thread, category)["items"]
            lookup.assert_not_called()  # Thread validation already loaded both members.
            self.assertEqual((row["id"], row["member_id"], row["byline"]), (event, "rpc", author))
            self.assertEqual(self.page(thread, category, before=event)["items"], [])

    def test_group_bylines_only_cover_returned_people_and_retired_members(self):
        from unittest.mock import ANY, patch
        from studio import org_people, org_people_chat, org_people_view
        now = self.f.now
        with store.database(self.f.path, write=True) as db:
            author = store.member(db, "rpc")["name"]
            room = org_chat.change(db, now, dict(action="create_group", title="Guide",
                                   members=["rpc", "engineering"]))["group_id"]
            guest = org_people.change(db, now, dict(action="add", group_id=room, revision=1,
                                      name="Sam Dale", email="sam@example.org"), owner="owner@example.org")
            person = guest["id"]
            group = dict(group_id=room, revision=guest["revision"])
            human = org_people_chat.post(db, now, person, dict(group, request_id="link",
                                         body="See https://guest.test"))["event_id"]
            past = org_chat.post(db, now, dict(group, body="See https://guide.test"), actor="rpc")["event_id"]
            org_chat.post(db, now, dict(group, body="Plain text"), actor="engineering")
            org_people.change(db, now, dict(group, action="remove", id=person), owner="owner@example.org")
            db.execute("UPDATE org_members SET active=0,retired_at=%s WHERE id='rpc'", (now,))
        thread = f"group:{room}"
        with patch.object(org_people, "names", wraps=org_people.names) as people, \
                patch.object(org_people_view, "former_names", wraps=org_people_view.former_names) as former:
            page = self.page(thread)
            people.assert_called_once_with(ANY, {person})
            former.assert_called_once_with(ANY, {"rpc"})
        self.assertEqual([(r["id"], r["byline"]) for r in page["items"]], [(past, author), (human, "Sam Dale")])
        self.assertNotIn("sam@example.org", str(page))
        self.assertEqual(self.page(thread, before=human)["items"], [])

    def test_group_media_and_links_keep_authors_without_restoring_membership(self):
        from studio import org_people, org_people_chat
        now = self.f.now
        with store.database(self.f.path, write=True) as db:
            rpc = store.member(db, "rpc")["name"]
            room = org_chat.change(db, now, dict(action="create_group", title="Reference",
                                   members=["rpc", "engineering"]))["group_id"]
            guest = org_people.change(db, now, dict(action="add", group_id=room, revision=1,
                                      name="Morgan Lake", email="morgan@example.org"), owner="owner@example.org")
            person = guest["id"]
            group = dict(group_id=room, revision=guest["revision"])
            shared = org_people_chat.post(db, now, person, dict(group, request_id="source",
                                          body="See https://participant.test"))["event_id"]
            past = org_chat.post(db, now, dict(group, body="See https://earlier.test"), actor="rpc")["event_id"]
            active = org_chat.post(db, now, dict(group, body="See https://current.test"), actor="engineering")["event_id"]
        self.hosted([(event, "a", "image/png", 99) for event in (shared, past, active)])
        thread = f"group:{room}"

        def check(expected):
            for category in ("media", "links"):
                with self.subTest(category=category, retired=bool(expected)):
                    page = self.page(thread, category)
                    self.assertEqual([(row["id"], row["member_id"], row.get("byline")) for row in page["items"]],
                                     [(active, "engineering", None), (past, "rpc", expected),
                                      (shared, person, "Morgan Lake")])
                    self.assertNotIn("byline", page["items"][0])
                    self.assertNotIn("morgan@example.org", str(page))
                    self.assertNotIn("synthetic-private-preview", str(page))
                    self.assertRaises(ValueError, self.page, "dm:" + person, category)

        check(None)
        with store.database(self.f.path, write=True) as db:
            org_people.change(db, now, dict(group, action="remove", id=person), owner="owner@example.org")
            store.retire(db, now, store.member(db, "rpc"), "Finished.", False, owner=True)
        self.f.restart()
        revision = self.f.path.revision()
        check(rpc)
        conversation = cloud_briefing.conversation(self.f.swarm, thread, None)
        self.assertEqual(conversation["names"], {person: "Morgan Lake", "rpc": rpc})
        self.assertEqual(conversation["group"]["members"], ["engineering"])
        self.assertFalse(conversation["group"].get("people"))
        self.assertEqual(self.f.path.revision(), revision)

    def test_dm_media_and_links_reuse_member_validation_after_retirement(self):
        from unittest.mock import patch
        from studio import org_people, org_people_view
        now = self.f.now
        question = self.f.ask("rpc", "Check https://owner.test")
        with store.database(self.f.path, write=True) as db:
            rpc = store.member(db, "rpc")["name"]
            answer = store.event(db, now, "rpc", "owner", "Guide", "See https://agent.test")
        self.hosted([(event, "a", "image/png", 99) for event in (question, answer)])

        def check(expected):
            for category in ("media", "links"):
                with self.subTest(category=category, byline=expected), \
                        patch.object(store, "member", wraps=store.member) as members, \
                        patch.object(org_people, "names", wraps=org_people.names) as people, \
                        patch.object(org_people_view, "former_names", wraps=org_people_view.former_names) as former:
                    reply, owner = self.page("dm:rpc", category)["items"]
                    self.assertEqual((reply["id"], reply["member_id"], reply.get("byline")), (answer, "rpc", expected))
                    self.assertEqual("byline" in reply, expected is not None)
                    self.assertEqual((owner["id"], owner["member_id"]), (question, "owner"))
                    self.assertNotIn("byline", owner)
                    members.assert_called_once()
                    people.assert_not_called()
                    former.assert_not_called()

        check(None)
        with store.database(self.f.path, write=True) as db:
            store.retire(db, now, store.member(db, "rpc"), "Finished.", False, owner=True)
        self.f.restart()
        check(rpc)
        self.assertEqual(cloud_briefing.conversation(self.f.swarm, "dm:rpc", None)["names"], {"rpc": rpc})
        # A private reading exercise must not provide a retained author's name.
        self.f.update("INSERT INTO org_reading(member_id) VALUES('rpc')")
        check(None)

    def test_open_dm_and_retained_history_use_only_the_current_page_author(self):
        import json
        from unittest.mock import patch
        from studio import cloud, org_people_view

        service = cloud.Service.__new__(cloud.Service)
        service.swarm, service.pool = self.f.swarm, self.f.path.pool

        def read(op, member="rpc", **data):
            target = member if op == "messages" else "dm:" + member
            response = service.owner_action(op, data, target)
            self.assertEqual(response.status_code, 200)
            return json.loads(response.body)

        question = self.f.ask("rpc", "Check https://owner.test")
        self.f.ask("engineering", "A separate conversation.")
        with store.database(self.f.path, write=True) as db:
            name = store.member(db, "rpc")["name"]
            answer = store.event(db, self.f.now, "rpc", "owner", "Source", "See https://guide.test")

        self.assertNotIn("names", read("messages"))
        with store.database(self.f.path, write=True) as db:
            store.retire(db, self.f.now, store.member(db, "rpc"), "Finished.", False, owner=True)
            self.assertNotIn("names", org_chat.history(db, self.f.now, "dm:rpc"))
        with patch.object(org_people_view, "former_names", side_effect=AssertionError("Reuse validation")):
            for op in ("messages", "conversation"):
                page = read(op)
                self.assertEqual(page["names"], {"rpc": name})
                self.assertEqual(page["items"][-1]["id"], answer)
                self.assertNotIn("names", read(op, before=str(answer)))
                self.assertNotIn("names", read(op, before=str(question)))
                self.assertNotIn("names", read(op, "engineering"))
        self.assertEqual(self.page("dm:rpc")["items"][0]["byline"], name)
        self.f.update("INSERT INTO org_reading(member_id) VALUES('rpc')")
        for op in ("messages", "conversation"):
            self.assertNotIn("names", read(op))
        self.assertNotIn("byline", self.page("dm:rpc")["items"][0])

    def test_original_media_metadata_only_beyond_first_page(self):
        key, removed = self.messages(["Clips", "Removed"])
        swarm = self.hosted([(key, "a", "image/png", 100), (key, "b", "video/mp4", 200),
                             (removed, "c", "audio/wav", 0)])
        page = cloud_briefing.conversation(swarm, "dm:engineering", None)
        media = next(i["media"] for i in page["items"] if i["id"] == key)
        self.assertEqual([(item["mime"],item["size"]) for item in media],
                         [("image/png",100),("video/mp4",200)])
        self.assertTrue(all(set(item)=={"id","mime","size"} for item in media))
        self.assertNotIn("synthetic-private-preview",str(media))
        self.messages(["Plain"] * (org_chat.PAGE+2))
        self.assertEqual(self.page(category="media", swarm=swarm)["items"],
                         [dict(id=key, member_id="owner", created_at=self.f.now, media=media)])
        self.assertEqual(self.page(category="media")["items"],
                         [dict(id=key,member_id="owner",created_at=self.f.now,media=media)])

    def test_history_omits_simulated_and_inferred_rows(self):
        ids = self.messages(["See https://e.test"] * 3)
        self.f.update("INSERT INTO org_simulated_events VALUES(%s)", ids[0])
        self.f.update("INSERT INTO org_simulated_events VALUES(%s)", ids[1])
        self.f.update("UPDATE org_chat_log SET inferred=1 WHERE event_id=%s", ids[2])
        swarm = self.hosted([(eid, "a", "image/png", 99) for eid in ids])
        for category in ("links", "media"):
            self.assertEqual(self.page(category=category, swarm=swarm)["items"], [])

    def test_only_actual_media_and_links_appear_after_sparse_history(self):
        event, = self.messages(["Review Work #1 at https://e.test/guide"])
        self.hosted([(event, "a", "image/png", 99)])
        self.messages(["Plain local history"] * (library._SCAN + 1))
        self.f.restart()
        revision = self.f.path.revision()
        with measure_reads() as metric:
            for category in ("media", "links"):
                page = self.page(category=category)
                self.assertEqual(page["items"], [])
                self.assertGreater(page["before"], event)
                older = self.page(category=category, before=page["before"])
                self.assertEqual(older["before"], 0)
                item, = older["items"]
                self.assertEqual(item["id"], event)
                self.assertEqual(set(item), {"id","member_id","created_at",category})
                if category == "links":
                    self.assertEqual(item["links"], ["https://e.test/guide"])
                else:
                    self.assertEqual(item["media"][0]["mime"], "image/png")
        assert_read_only(metric.statements)
        self.assertEqual(self.f.path.revision(), revision)
        self.assertLessEqual(len(metric.statements), 75)
        # Count rows returned by each history query, including cursor lookahead.
        from tests.native_pg_metrics import is_pure_read
        reads = (q for q in metric.statements if is_pure_read(q))
        windows = [plan["Actual Rows"] for q, plan in zip(reads, metric.plans)
                   if "org_chat_log" in q and "org_events" in q]
        self.assertEqual(windows, [library._SCAN + 1, 2] * 2)

    def test_invalid_selectors_rejected(self):
        for thread in ("", "trash:dm:engineering", "dm:Engineering", "pair:rpc:engineering",
                       "pair:rpc:rpc", "group:01", "dm:rpc:engineering", None, []):
            with self.subTest(thread=thread), self.assertRaises(ValueError):
                self.page(thread)
        for category in ("", "work", "file", "files", None, []):
            with self.subTest(category=category), self.assertRaises(ValueError):
                self.page(category=category)
        for cursor in (-1, True, None, "3", 2**63):
            with self.subTest(cursor=cursor), self.assertRaises(ValueError):
                self.page(before=cursor)
